// Package providers - ImageProxy: Gemini Web 生成的图片 URL 带 Google 认证,
// 浏览器直连不了. 这里缓存 {id -> 原 URL + accountID}, 暴露 /images/:id
// 端点, 用该 account 的 HTTP client (带 SOCKS5 + cookies) 代抓 Google 图流, 原样透传.
//
// TTL 30 分钟 (Google 图片 URL 本来有时效), 过期自动 GC.
package providers

import (
	"fmt"
	"net/http"
	"strings"
	"sync"
	"time"

	"github.com/gofiber/fiber/v3"
	"go.uber.org/zap"
)

type ImageEntry struct {
	URL       string
	AccountID string
	CreatedAt time.Time
}

type ImageProxy struct {
	mu    sync.RWMutex
	cache map[string]*ImageEntry
	ttl   time.Duration
	pool  *AccountPool
	log   *zap.Logger
	// Counter 给 id 做单调递增, 不用依赖 uuid (避免再引一个包; 项目里已有 uuid 但短 id 够用)
	counter uint64
	counterMu sync.Mutex
}

func NewImageProxy(pool *AccountPool, log *zap.Logger) *ImageProxy {
	ip := &ImageProxy{
		cache: make(map[string]*ImageEntry),
		ttl:   30 * time.Minute,
		pool:  pool,
		log:   log.With(zap.String("component", "image_proxy")),
	}
	go ip.gcLoop()
	return ip
}

// Register 登记图片 URL, 返回短 id.
func (ip *ImageProxy) Register(url, accountID string) string {
	ip.counterMu.Lock()
	ip.counter++
	// 6 位 36 进制编号 + 时间戳末 4 位, 碰撞概率低够用
	id := fmt.Sprintf("%x-%d", time.Now().UnixNano()&0xffff, ip.counter)
	ip.counterMu.Unlock()

	ip.mu.Lock()
	ip.cache[id] = &ImageEntry{
		URL:       url,
		AccountID: accountID,
		CreatedAt: time.Now(),
	}
	ip.mu.Unlock()

	ip.log.Info("registered image",
		zap.String("id", id),
		zap.String("account", accountID),
		zap.String("url_preview", truncate(url, 100)),
	)
	return id
}

// Handle /images/:id endpoint
func (ip *ImageProxy) Handle(c fiber.Ctx) error {
	id := c.Params("id")
	ip.mu.RLock()
	entry, ok := ip.cache[id]
	ip.mu.RUnlock()
	if !ok {
		return c.Status(fiber.StatusNotFound).SendString("image not found or expired")
	}

	if time.Since(entry.CreatedAt) > ip.ttl {
		ip.mu.Lock()
		delete(ip.cache, id)
		ip.mu.Unlock()
		return c.Status(fiber.StatusGone).SendString("image expired")
	}

	// 找对应 account 的 Client 拿它的 httpClient (已带 SOCKS5 + cookies)
	acc := ip.pool.Get(entry.AccountID)
	if acc == nil {
		return c.Status(fiber.StatusServiceUnavailable).SendString("account no longer available")
	}
	client := acc.client
	if client == nil {
		return c.Status(fiber.StatusServiceUnavailable).SendString("account client not initialized")
	}

	// Google image URL 在 lh3.googleusercontent.com 域, 和主账号 cookies (.google.com)
	// 不同域, 不会自动发. 手动拼 Cookie 头 + Referer 让 Google 认定这是 Gemini 来源请求.
	client.cookies.mu.RLock()
	cookieParts := []string{}
	if client.cookies.Secure1PSID != "" {
		cookieParts = append(cookieParts, "__Secure-1PSID="+client.cookies.Secure1PSID)
	}
	if client.cookies.Secure1PSIDTS != "" {
		cookieParts = append(cookieParts, "__Secure-1PSIDTS="+client.cookies.Secure1PSIDTS)
	}
	client.cookies.mu.RUnlock()
	cookieHeader := strings.Join(cookieParts, "; ")

	resp, err := client.httpClient.R().
		SetHeader("User-Agent", "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36").
		SetHeader("Referer", "https://gemini.google.com/").
		SetHeader("Cookie", cookieHeader).
		Get(entry.URL)
	if err != nil {
		ip.log.Warn("fetch image failed",
			zap.String("id", id),
			zap.String("url_preview", truncate(entry.URL, 80)),
			zap.Error(err),
		)
		return c.Status(fiber.StatusBadGateway).SendString("fetch failed: " + err.Error())
	}

	body := resp.Bytes()
	if resp.StatusCode != http.StatusOK {
		ip.log.Warn("upstream non-200",
			zap.String("id", id),
			zap.Int("status", resp.StatusCode),
			zap.String("body_preview", truncate(string(body), 200)),
		)
		return c.Status(resp.StatusCode).Send(body)
	}

	// 透传 Content-Type
	ct := resp.Header.Get("Content-Type")
	if ct == "" {
		ct = "image/png"
	}
	c.Set("Content-Type", ct)
	c.Set("Cache-Control", "public, max-age=3600")
	return c.Send(body)
}

// RegisterRoutes 注册到 Fiber 应用
func (ip *ImageProxy) RegisterRoutes(app *fiber.App) {
	app.Get("/images/:id", ip.Handle)
}

// gcLoop 5 分钟扫一次过期项
func (ip *ImageProxy) gcLoop() {
	t := time.NewTicker(5 * time.Minute)
	defer t.Stop()
	for range t.C {
		now := time.Now()
		ip.mu.Lock()
		n := 0
		for id, e := range ip.cache {
			if now.Sub(e.CreatedAt) > ip.ttl {
				delete(ip.cache, id)
				n++
			}
		}
		total := len(ip.cache)
		ip.mu.Unlock()
		if n > 0 {
			ip.log.Info("gc", zap.Int("expired", n), zap.Int("remaining", total))
		}
	}
}

// RewriteImageURLs 把 Gemini 返回文本里 Google 图片 URL 替换成本机代理 URL
// publicBase 示例: "https://webapi.tejiaapi.com"
// 如果 publicBase 为空, 用相对路径 /images/:id (同源能打到即可)
func (ip *ImageProxy) RewriteImageURLs(text, accountID, publicBase string) string {
	// Gemini 响应里图片 URL 典型形式 (可能多种, 先覆盖常见):
	//  - http://googleusercontent.com/image_generation_content/N  (占位符, 真 URL 在 JSON 别处)
	//  - https://lh3.googleusercontent.com/...
	//  - https://ci3.googleusercontent.com/...
	// 这里先只处理"真 URL" 形式; 占位符需在 parseResponse 层面做 payload 结构定位后映射.
	if !strings.Contains(text, "googleusercontent.com") {
		return text
	}
	// 简化: 逐行扫描 Markdown 图片语法 ![](url) 和 bare URL, 替换 url 为代理 id
	// TODO: 根据实际 Gemini 响应结构调优
	return text
}

func truncate(s string, n int) string {
	if len(s) <= n {
		return s
	}
	return s[:n] + "..."
}
