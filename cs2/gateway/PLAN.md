# Gateway / OpenWebUI 改造规划 (待用户确认)

**日期**: 2026-04-26
**当前状态**: gateway P0 修复完成 (模型菜单显示 / 横幅删除 / BYPASS_MODEL_ACCESS_CONTROL 生效 / 余额拦截已生效)

---

## 0. 已确定的大方向 (用户拍板)

- ✅ **OpenWebUI DB 迁 SQLite → MySQL** (跟 gateway 同库或同实例独立 schema)
- ✅ **本地完整改完所有功能再一次性上传** (省得每次 build/scp/部署 round-trip)
- ✅ **OpenWebUI 走 fork + 自建 docker 镜像路径** (本地 已升到 0.9.2)

后续决策仍在第 4/5 节, **回答后才动代码**.

---

## 1. 已知痛点 (按用户提到的顺序)

| ID | 痛点 | 用户原话 | 性质 |
|----|------|---------|------|
| P-A | 余额不足时聊天被拦, 提示不够"显眼" | "如果不是付费用户 直接拒绝 发送消息 并且提示" | UX |
| P-B | 默认模型选择功能"不见了" | "原先官方功能有一个选择默认模型 功能怎么没有看到了" | UX/功能 |
| P-C | 注册页面要走 chat.tejiaapi.com/signup, OpenWebUI 自带 /auth 没激活码字段 | (HANDOFF P2 旧账) | UX |
| P-D | OpenWebUI 用户组功能没接入鉴权 | "系统有用户组 可以使用用户组 鉴权吗" | 架构 |
| P-E | 用户得自己去 my.tejiaapi.com 看余额 / 充值, chat 页没入口 | (推测) | UX |

---

## 2. 每个痛点的方案选项 + 成本

### P-A: 余额不足提示美化

| 方案 | 改动 | 成本 | 体验效果 |
|------|------|------|---------|
| **A1** gateway 把 402 转成 200 + fake SSE 流, content 是 markdown 错误 | proxy.py 加 ~30 行 | 10 分钟 | AI 回复样式弹出错误, 含 [链接](url), 用户必看到 |
| **A2** OpenWebUI 改源码, 402 时弹 modal | fork svelte 改 errorhandler | 1-2 小时 | 弹窗 + 跳转按钮, 最"应用化" |
| **A3** OpenWebUI Function (filter/pipe) 拦截 402 转 toast | 写一个 OpenWebUI Function | 30 分钟 | toast 通知, 但 OpenWebUI 0.9 Function 文档不全 |
| **A4** my.html 主动检查"哪个平台快没钱"主动通知 | my.html JS | 20 分钟 | 仅 my 页生效, chat 页看不到 |

**推荐**: A1 优先, 几乎零成本拿到 80% 效果. 如果不够再上 A2.

---

### P-B: 默认模型选择恢复

需要先**确认问题真存在** — 当前不知道:
- 是 BYPASS_MODEL_ACCESS_CONTROL 副作用 (有可能, 它会绕过用户偏好)
- 还是 compose 里 `DEFAULT_MODELS=claude-sonnet-4-5` 指向不存在模型 (大概率)
- 还是 UI 按钮位置变了

**必须先调查**, 不能瞎改:
- 让用户进 设置 → 通用 → Default Model 看选项还在不在
- 把 compose `DEFAULT_MODELS` 改成 `grok-4.20-0309` 试是否恢复
- 关掉 BYPASS 看是否恢复 (如果是, 跟 BYPASS 冲突, 要换方案)

**成本**: 调查 10 分钟 + 修复 5-30 分钟看根因.

---

### P-C: signup 页面加激活码字段

| 方案 | 改动 | 成本 | 副作用 |
|------|------|------|--------|
| **C1** 当前的 JS 注入 hack (auth-inject.js) | 已部署, 但有 bug | 0 (已做) | 用户截图反馈不可靠, 升级易坏 |
| **C2** 改 OpenWebUI 源码, signup tab 加字段 | fork svelte | 1 小时 | 永久解决, 但每次升级要 rebase |
| **C3** 完全弃用 OpenWebUI signup, 强制走 chat.tejiaapi.com/signup, /auth signup tab 隐藏 | docker compose env (`ENABLE_SIGNUP=false`) + 屏蔽 | 5 分钟 | 用户必须知道去 /signup, 但已经在 banner 提示 |

**推荐**: C3 (5 分钟搞定, 不依赖 OpenWebUI 源码), 然后把 auth-inject.js 删掉简化系统. 之前用户已经在用 chat.tejiaapi.com/signup, JS 注入只是 fallback.

---

### P-D: 用户组接入鉴权

(已经详细讨论过) 三种思路:

- **D-保持现状 Y**: 用户组是 admin 标签, 不影响实际权限. **零成本**.
- **D-同步标签 X-lite**: gateway 兑换码后调 OpenWebUI API 把用户加进对应组. 仅作 admin 视图. **30 分钟**.
- **D-完全切换 X**: 关掉 BYPASS, OpenWebUI 用户组控制可见性 + gateway 余额扣费. **2 小时**.

**推荐**: D-保持现状, 现在没必要做, 等真有 ≥3 个差异套餐再说.

---

### P-E: chat 页加充值入口

| 方案 | 改动 | 成本 |
|------|------|------|
| **E1** WEBUI_BANNERS env 加常驻顶部条 "余额查询/充值: my.tejiaapi.com" | docker compose env | 2 分钟 |
| **E2** OpenWebUI 头像菜单加"我的余额"链接 | fork svelte | 1 小时 |
| **E3** 在 my.tejiaapi.com 页做"返回 chat"链接, 双向 | my.html | 10 分钟 |

**推荐**: E1 + E3 (12 分钟), 不动 OpenWebUI.

---

## 3. 综合推荐执行顺序

### 第一轮 (轻改 + 不 fork OpenWebUI, 总计 ~ 1 小时)

1. **A1** — gateway 402 → fake SSE markdown 错误 (10 min)
2. **B 调查** — 弄清"默认模型"功能真实状态, 决定具体修法 (10 min)
3. **B 修复** — 估计就是改 compose `DEFAULT_MODELS=grok-4.20-0309` + 重启 (5 min)
4. **E1** — `WEBUI_BANNERS` 常驻"充值/余额: my.tejiaapi.com" (5 min)
5. **C3** — `ENABLE_SIGNUP=false`, 删 auth-inject.js, 删 OpenWebUI bind-mount index.html, 简化系统 (15 min)
6. 验证整套流程 (15 min)

### 第二轮 (如果第一轮还不够, 再考虑 fork OpenWebUI)

7. **A2** modal 弹窗 (vs A1 的 markdown)
8. **E2** 头像菜单 + 模型菜单旁充值按钮
9. **D-X-lite** 用户组同步标签 (admin 视图增强)

### 永远不做 (除非业务变化)

- D-X 完全切换 (保 BYPASS 简单)
- C2 fork signup (C3 已等效)

---

## 3.5. 本地开发环境 (新增)

### 目标
本地能跑通完整链路: OpenWebUI → gateway → newapi (mock) → 假回复. 这样所有改动都在本地验证, 上线时只是镜像替换.

### 需要的本地服务
| 服务 | 怎么跑 | 端口 |
|---|---|---|
| MySQL 8 | docker run mysql:8 (新容器, 不动 VPS) | 本机 3306 |
| OpenWebUI | docker build 自定义镜像 + run, 接本地 MySQL | 本机 8080 |
| gateway | docker build 现有 + run, 接本地 MySQL | 本机 9000 |
| newapi mock | 简易 FastAPI 假上游 (返回固定 chat completion) | 本机 3001 |

用 docker-compose 一键起, 文件放 `c:\Users\li\Desktop\curosr\cs2\local-dev\compose.yml`.

### 本地 DB 数据准备
两个选项:
- **D1**: 从 VPS dump 真实数据回本地 (有真实用户/激活码/余额, 测试更真实)
- **D2**: 跑 schema 后手插几条假数据 (干净, 但跟生产环境差异大)

推荐 **D1**, 一次性 mysqldump + scp + import, 后续 VPS 数据变化也能再同步.

---

## 3.6. OpenWebUI DB 迁移 SQLite → MySQL (新增)

### 关键决策点 (必须先确定)

**M-1: 迁不迁老数据?**
- 选 a: **保留** 现有 5 个 OpenWebUI 用户 + chat 历史 (用 sqlite3-to-mysql 工具转, 风险: 部分字段类型不兼容)
- 选 b: **不要** 老数据, 重头开始 (5 个用户重新注册, 历史聊天作废)

**M-2: 用哪个 MySQL schema?**
- 选 a: 新建独立库 `openwebui` (跟 gateway 的 `chat` 隔离, 推荐)
- 选 b: 跟 gateway 同一个 `chat` 库 (共表空间, 风险: 表名冲突可能性)
- 选 c: 单独建 MySQL 用户/库, 用同一 MySQL 实例

**M-3: 数据库连接配置怎么传给 OpenWebUI?**
- 用 env: `DATABASE_URL=mysql+pymysql://user:pwd@host:3306/openwebui` — 标准做法

### 迁移方案 (以 M-1 选 a + M-2 选 a 为例)

1. VPS: `sqlite3 /opt/.../openwebui/webui.db .dump > webui.sql`
2. 本机: 装 `sqlite3-to-mysql` (pip), 或手转 SQL 语法差异
3. 在 MySQL 建 `openwebui` 库 + 必要 user
4. import 转换后的 SQL
5. OpenWebUI 启动加 `DATABASE_URL` env, 自动建任何缺少的表 (alembic)
6. 验证: 登录原账号, 查历史

### 兼容性风险
- OpenWebUI 0.9.2 SQLAlchemy ORM 对 MySQL 的支持**不如 SQLite/Postgres 验证充分**
- 需要本地测一遍: 创建用户, 收发消息, 切换模型, 看 admin 面板, 改设置
- 如果发现 bug, 走 Postgres 是更稳的备选 (但宝塔要加装)

---

## 3.7. 上线部署 (新增)

本地跑通后, 一次性上线:

1. **DB**: VPS MySQL 建 `openwebui` 库, import 本机 dump (或直接迁 VPS 上 SQLite)
2. **OpenWebUI 镜像**:
   - 本机 `docker build -t aizh-openwebui-custom:v1 .` (基于本地 0.9.2 + 我们的 patch)
   - `docker save | gzip` → 70MB? (实际可能 1GB+, OpenWebUI 镜像很大) 用 paramiko SCP
   - VPS 改 compose `image:` 字段 + `docker compose up -d openwebui`
3. **gateway 镜像**: 复用之前的 redeploy.sh 流程
4. **回滚预案**: 老 SQLite 文件保留 (VPS 上 mv 备份), 老 docker image 不删 (`docker tag` 备份). 出问题 30 秒回滚.

---

## 4. 需要你决策的事 (这次大改)

### A. 数据迁移
- **M-1**: 老数据 (a 保留 / b 不要)
- **M-2**: MySQL schema (a 独立 openwebui 库 / b 同 chat 库 / c 同 instance 不同库+用户)

### B. 本地开发环境
- **L-1**: docker-compose 一键起 (a 是 / b 不要, 各自 docker run 手动)
- **L-2**: 本地 MySQL 数据 (D1 从 VPS dump 拉回 / D2 干净环境)

### C. OpenWebUI 改动范围 (这次一并做)
列出你**这次想加进来的 UX 改动**, 我估算时间, 然后一次性 build:
- [ ] **A2** 余额不足时弹 modal (带"立即充值"跳 my.tejiaapi.com 的按钮)
- [ ] **C2** 删除 OpenWebUI 自带 signup tab, 替换为"激活码注册"统一表单
- [ ] **E2** 头像菜单加"我的余额 / 充值"链接
- [ ] **E2.5** 模型选择菜单旁加"⚡充值"小图标
- [ ] **B-fix** 默认模型选择 UI 修复 (前提: 先调查根因, 见 3.2)
- [ ] **品牌**: 改 logo / favicon / 标题"特价API" (当前 WEBUI_NAME env 已经改了, 但 logo 还是 OpenWebUI 默认?)
- [ ] **去中心化**: 删除 OpenWebUI 默认的"邀请加入 OpenWebUI Discord"等横幅
- [ ] 其他你想到的 (告诉我)

### D. 旧的轻改方案是否同时做
- [ ] **A1** gateway 402 → fake markdown 错误 (10 min, 跟 A2 二选一; 如果做了 A2, A1 可不做)
- [ ] **E1** WEBUI_BANNERS 顶部条 (跟 E2 二选一)
- [ ] **C3** ENABLE_SIGNUP=false (跟 C2 二选一; 如果做了 C2, 不需要 C3)

### E. 时间窗口
- 这次改造一次性做完估计 **4-8 小时** (含 DB 迁移 + 本地开发环境 + fork 改 + 测试 + 部署)
- 你能接受多长的 VPS 服务中断窗口? 部署期间 OpenWebUI 重启大概 30 秒-2 分钟.

---

## 5. 还需澄清的问题

1. **M-1 必答**: VPS 现在 5 个 OpenWebUI 用户, 其中 555/admin 是真实测试账号, 还有用户花钱了? (决定能不能丢老数据)
2. **C-B-fix 必答**: "原先有的默认模型功能"具体是啥? 是"用户自己设默认模型"还是"admin 设全局默认模型" (回忆位置)
3. **平台规划**: gemini/claude/openai 这次要不要一起在 model_pricing 加好, 还是后续慢慢加 (不影响 OpenWebUI 改造)
4. **品牌**: logo / favicon 你有自己的设计稿吗? 还是用现有的 "特价API" 文字, 我配个简单的图
5. **本机 docker 资源**: build OpenWebUI 镜像要 4GB+ 内存 + 10GB 磁盘空间, 你 Docker Desktop 能给到吗?

---

确认前我**不动任何代码**. 把上面 4-A/B/C/D/E 的勾选 + 5 的问题答完, 我就动手.

---

## 5. 还需澄清的问题

1. P-C: 你想不想保留 OpenWebUI 自带 signup, 还是统一走 chat.tejiaapi.com/signup?
2. P-B: "原先有的默认模型功能"具体长啥样? (回忆 / 截图 / 描述按钮位置)
3. 你打算给"非付费/未充值"用户多少功能? 完全拒绝调用 (现状) 还是给试用额度?
4. 平台数量: 现在只有 grok 真接通, gemini/claude/openai 什么时候上? 这影响是否要做 D-X.
