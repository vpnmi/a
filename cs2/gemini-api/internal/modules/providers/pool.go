// Package providers - AccountPool 多账户池
//
// 单进程多 Gemini 账号管理。每个 Account 持有自己的 *Client (懒加载),
// Client 里独立维护 cookies + per-account proxy + session refresh goroutine。
//
// 调用者通过 Pool.Pick() 获取一个 active Account, 发请求, 然后 Report 结果。
// 失败一定次数会标 dead (可手动 reset), 成功正常。
//
// 持久化: accounts.json 在 ${DATA_DIR}/accounts.json
package providers

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"strings"
	"sync"
	"sync/atomic"
	"time"

	"gemini-web-to-api/internal/commons/configs"

	"github.com/google/uuid"
	"github.com/imroc/req/v3"
	"go.uber.org/zap"
)

type AccountStatus string

const (
	AccountStatusActive   AccountStatus = "active"
	AccountStatusDead     AccountStatus = "dead"
	AccountStatusCooldown AccountStatus = "cooldown"
	AccountStatusDisabled AccountStatus = "disabled"
)

const (
	// 连续失败超过这个数量标 dead
	defaultFailThreshold = 5
	// Cooldown 默认持续时长
	defaultCooldownDur = 10 * time.Minute
)

// Account 账户数据
// JSON 持久化字段大写, 其他 (client/mu) 不序列化
type Account struct {
	ID            string        `json:"id"`
	Name          string        `json:"name"`
	Psid          string        `json:"psid"`
	Psidts        string        `json:"psidts"`
	ProxyURL      string        `json:"proxy_url,omitempty"`
	Status        AccountStatus `json:"status"`
	FailCount     int           `json:"fail_count"`
	UseCount      int64         `json:"use_count"`
	LastUsedAt    int64         `json:"last_used_at,omitempty"`
	LastError     string        `json:"last_error,omitempty"`
	CooldownUntil int64         `json:"cooldown_until,omitempty"`
	CreatedAt     int64         `json:"created_at"`
	UpdatedAt     int64         `json:"updated_at"`

	// 运行时状态 (不序列化)
	client *Client    `json:"-"`
	mu     sync.Mutex `json:"-"`
}

// GetOrCreateClient 懒加载 Client (每个 Account 独立)
func (a *Account) GetOrCreateClient(baseCfg *configs.Config, log *zap.Logger) *Client {
	a.mu.Lock()
	defer a.mu.Unlock()
	if a.client != nil {
		return a.client
	}
	// 复制 config, 覆盖 cookies, 用 per-account proxy via ENV hack
	// 但为了干净, 直接构造 Client
	cookies := &CookieStore{
		Secure1PSID:   a.Psid,
		Secure1PSIDTS: a.Psidts,
		UpdatedAt:     time.Now(),
	}

	// 临时设置 env (让 applyProxyToReqClient 读到), 构造完立刻恢复
	// 注意: 这有竞态, 但是 _locked state 下 OK (同 Account 不会并发 getOrCreateClient)
	prev := os.Getenv("GEMINI_PROXY_URL")
	if a.ProxyURL != "" {
		_ = os.Setenv("GEMINI_PROXY_URL", a.ProxyURL)
	} else {
		_ = os.Unsetenv("GEMINI_PROXY_URL")
	}
	defer func() { _ = os.Setenv("GEMINI_PROXY_URL", prev) }()

	httpClient := req.NewClient().
		SetTimeout(10 * time.Minute).
		SetCommonHeaders(DefaultHeaders)
	applyProxyToReqClient(httpClient)

	refreshMinutes := baseCfg.Gemini.RefreshInterval
	if refreshMinutes <= 0 {
		refreshMinutes = defaultRefreshIntervalMinutes
	}
	a.client = &Client{
		httpClient:      httpClient,
		cookies:         cookies,
		autoRefresh:     true,
		refreshInterval: time.Duration(refreshMinutes) * time.Minute,
		stopRefresh:     make(chan struct{}),
		maxRetries:      baseCfg.Gemini.MaxRetries,
		log:             log.With(zap.String("account", a.ID), zap.String("name", a.Name)),
	}
	// 同步 Init (获取 at token + 列模型); 失败也返回 client 但后续请求会再试
	initCtx, cancel := context.WithTimeout(context.Background(), 60*time.Second)
	defer cancel()
	if err := a.client.Init(initCtx); err != nil {
		log.Warn("account client init failed (will retry on request)",
			zap.String("account", a.ID), zap.Error(err))
	}
	return a.client
}

// closeClient 停止该 account 的 Client (stops refresh goroutine)
func (a *Account) closeClient() {
	a.mu.Lock()
	defer a.mu.Unlock()
	if a.client == nil {
		return
	}
	select {
	case <-a.client.stopRefresh:
		// already closed
	default:
		close(a.client.stopRefresh)
	}
	a.client = nil
}

// AccountPool 账户池
type AccountPool struct {
	accounts  map[string]*Account
	order     []string
	cursor    uint64
	mu        sync.RWMutex
	dataFile  string
	log       *zap.Logger
	baseCfg   *configs.Config
	saveMu    sync.Mutex
}

// NewAccountPool 创建 pool; 从 dataFile 恢复
// 数据目录取 env GEMINI_DATA_DIR / DATA_DIR, 默认 ./data
func NewAccountPool(cfg *configs.Config, log *zap.Logger) *AccountPool {
	dataDir := os.Getenv("GEMINI_DATA_DIR")
	if dataDir == "" {
		dataDir = os.Getenv("DATA_DIR")
	}
	if dataDir == "" {
		dataDir = "./data"
	}
	p := &AccountPool{
		accounts: make(map[string]*Account),
		order:    []string{},
		dataFile: filepath.Join(dataDir, "accounts.json"),
		log:      log.With(zap.String("component", "accountpool")),
		baseCfg:  cfg,
	}
	if err := p.load(); err != nil {
		p.log.Warn("accounts.json load failed (starting empty)", zap.Error(err))
	}
	return p
}

// Add 添加 Account (auto-gen ID / created_at / status=active)
func (p *AccountPool) Add(acc *Account) (*Account, error) {
	if acc.Psid == "" || acc.Psidts == "" {
		return nil, errors.New("psid and psidts required")
	}
	p.mu.Lock()
	defer p.mu.Unlock()

	// 查重 (同 psid 不重复加)
	for _, existing := range p.accounts {
		if existing.Psid == acc.Psid {
			return nil, fmt.Errorf("account with this psid already exists (id=%s)", existing.ID)
		}
	}

	if acc.ID == "" {
		acc.ID = uuid.NewString()
	}
	now := time.Now().Unix()
	if acc.CreatedAt == 0 {
		acc.CreatedAt = now
	}
	acc.UpdatedAt = now
	if acc.Status == "" {
		acc.Status = AccountStatusActive
	}

	p.accounts[acc.ID] = acc
	p.order = append(p.order, acc.ID)

	if err := p.save(); err != nil {
		p.log.Warn("accounts save failed", zap.Error(err))
	}
	return acc, nil
}

// Update 更新 Account; patch 回调里修改字段
// 如 cookie 变化, 会自动关闭旧 Client 强制重建
func (p *AccountPool) Update(id string, patch func(*Account) error) (*Account, error) {
	p.mu.Lock()
	defer p.mu.Unlock()

	acc, ok := p.accounts[id]
	if !ok {
		return nil, fmt.Errorf("account %s not found", id)
	}
	oldPsid, oldPsidts, oldProxy := acc.Psid, acc.Psidts, acc.ProxyURL
	if err := patch(acc); err != nil {
		return nil, err
	}
	acc.UpdatedAt = time.Now().Unix()

	// cookie 或 proxy 变了 -> 重建 client
	if acc.Psid != oldPsid || acc.Psidts != oldPsidts || acc.ProxyURL != oldProxy {
		acc.closeClient()
	}

	if err := p.save(); err != nil {
		p.log.Warn("accounts save failed", zap.Error(err))
	}
	return acc, nil
}

// Remove 删除 Account (stops client first)
func (p *AccountPool) Remove(id string) error {
	p.mu.Lock()
	defer p.mu.Unlock()
	acc, ok := p.accounts[id]
	if !ok {
		return fmt.Errorf("account %s not found", id)
	}
	acc.closeClient()
	delete(p.accounts, id)
	// 从 order 里移除
	for i, x := range p.order {
		if x == id {
			p.order = append(p.order[:i], p.order[i+1:]...)
			break
		}
	}
	return p.save()
}

// Get 按 ID 取
func (p *AccountPool) Get(id string) *Account {
	p.mu.RLock()
	defer p.mu.RUnlock()
	return p.accounts[id]
}

// List 列出全部 (浅拷贝)
func (p *AccountPool) List() []*Account {
	p.mu.RLock()
	defer p.mu.RUnlock()
	out := make([]*Account, 0, len(p.order))
	for _, id := range p.order {
		if a, ok := p.accounts[id]; ok {
			out = append(out, a)
		}
	}
	return out
}

// Pick 选一个 active 账户 (round-robin, 跳过 dead/cooldown)
// 失败时返回错误
func (p *AccountPool) Pick() (*Account, error) {
	p.mu.RLock()
	defer p.mu.RUnlock()
	if len(p.order) == 0 {
		return nil, errors.New("account pool is empty")
	}
	now := time.Now().Unix()

	// 先从 cursor 轮询 active 账户
	n := len(p.order)
	for i := 0; i < n; i++ {
		idx := (atomic.AddUint64(&p.cursor, 1) - 1) % uint64(n)
		acc := p.accounts[p.order[idx]]
		if acc == nil {
			continue
		}
		// cooldown 到期自动恢复
		if acc.Status == AccountStatusCooldown && acc.CooldownUntil > 0 && acc.CooldownUntil <= now {
			acc.Status = AccountStatusActive
			acc.CooldownUntil = 0
		}
		if acc.Status == AccountStatusActive {
			return acc, nil
		}
	}
	return nil, errors.New("no active accounts available (all dead/cooldown/disabled)")
}

// ReportSuccess 调用成功; 重置 fail_count
func (p *AccountPool) ReportSuccess(id string) {
	p.mu.Lock()
	defer p.mu.Unlock()
	if a, ok := p.accounts[id]; ok {
		a.FailCount = 0
		a.UseCount++
		a.LastUsedAt = time.Now().Unix()
		a.LastError = ""
		_ = p.save()
	}
}

// ReportFailure 调用失败; 累计 fail_count, 超过阈值标 dead
func (p *AccountPool) ReportFailure(id string, err error) {
	p.mu.Lock()
	defer p.mu.Unlock()
	a, ok := p.accounts[id]
	if !ok {
		return
	}
	a.FailCount++
	a.LastUsedAt = time.Now().Unix()
	if err != nil {
		msg := err.Error()
		if len(msg) > 500 {
			msg = msg[:500]
		}
		a.LastError = msg
	}
	if a.FailCount >= defaultFailThreshold {
		// 1060 等严重错误直接 dead; 其他冷却
		if err != nil && (strings.Contains(err.Error(), "1060") || strings.Contains(err.Error(), "Unauthorized")) {
			a.Status = AccountStatusDead
		} else {
			a.Status = AccountStatusCooldown
			a.CooldownUntil = time.Now().Add(defaultCooldownDur).Unix()
		}
	}
	_ = p.save()
}

// PickClient 从 pool 选 active account + 返回对应 Client + accountID
// 调用者成功后要 ReportSuccess, 失败要 ReportFailure
func (p *AccountPool) PickClient() (*Client, string, error) {
	acc, err := p.Pick()
	if err != nil {
		return nil, "", err
	}
	c := acc.GetOrCreateClient(p.baseCfg, p.log)
	return c, acc.ID, nil
}

// IsEmpty 便捷方法: pool 是否没账户 (让 Service 层决定走 pool 还是 fallback)
func (p *AccountPool) IsEmpty() bool {
	p.mu.RLock()
	defer p.mu.RUnlock()
	return len(p.order) == 0
}

// ResetStatus 手动把账户恢复到 active (管理接口调用)
func (p *AccountPool) ResetStatus(id string) error {
	p.mu.Lock()
	defer p.mu.Unlock()
	a, ok := p.accounts[id]
	if !ok {
		return fmt.Errorf("account %s not found", id)
	}
	a.Status = AccountStatusActive
	a.FailCount = 0
	a.CooldownUntil = 0
	a.LastError = ""
	return p.save()
}

// save 持久化到文件 (持有 saveMu 串行化)
func (p *AccountPool) save() error {
	p.saveMu.Lock()
	defer p.saveMu.Unlock()

	if err := os.MkdirAll(filepath.Dir(p.dataFile), 0755); err != nil {
		return err
	}
	out := struct {
		Order    []string   `json:"order"`
		Accounts []*Account `json:"accounts"`
	}{
		Order:    append([]string{}, p.order...),
		Accounts: make([]*Account, 0, len(p.accounts)),
	}
	for _, id := range p.order {
		if a, ok := p.accounts[id]; ok {
			out.Accounts = append(out.Accounts, a)
		}
	}
	data, err := json.MarshalIndent(out, "", "  ")
	if err != nil {
		return err
	}
	tmp := p.dataFile + ".tmp"
	if err := os.WriteFile(tmp, data, 0644); err != nil {
		return err
	}
	return os.Rename(tmp, p.dataFile)
}

// load 从文件加载
func (p *AccountPool) load() error {
	data, err := os.ReadFile(p.dataFile)
	if err != nil {
		if os.IsNotExist(err) {
			return nil // 首次启动, 空 pool
		}
		return err
	}
	var in struct {
		Order    []string   `json:"order"`
		Accounts []*Account `json:"accounts"`
	}
	if err := json.Unmarshal(data, &in); err != nil {
		return err
	}
	p.accounts = make(map[string]*Account, len(in.Accounts))
	for _, a := range in.Accounts {
		p.accounts[a.ID] = a
	}
	p.order = in.Order
	p.log.Info("accounts loaded", zap.Int("count", len(p.accounts)))
	return nil
}

