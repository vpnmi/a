# Gateway 交接文档

**最后更新**: 2026-04-27 (v7 — 用户级模型可见性 + 平台直连上游 + gateway 性能极致优化)
**状态**: 生产稳定. gateway:p10 镜像 + docker cp v7 改动 (待 rebuild 持久化, 容器 stop+rm 会丢).
**接口**: chat.tejiaapi.com (OpenWebUI) → gateway:9000 (内网) → 各平台 (gemini 直连 bridge / 其他走 newapi)
**Admin**: https://admin.tejiaapi.com/static/admin.html (不是 api.tejiaapi.com — 那是 newapi)

---

## ⭐ 2026-04-27 v7 大改动 (本次会话)

### 后端 schema 变更
| 表 | 改动 | 迁移 |
|---|---|---|
| `platforms` | 加 `upstream_url` VARCHAR(255), `upstream_key` VARCHAR(255) (NULL=走 newapi, 非空=直连指定 URL) | `migrations/2026-04-27_platforms_upstream.sql` (幂等) |
| `model_pricing` | INSERT 11 个 gemini 模型 (含 virtual `gemini`/`gemini-fast`/`gemini-pro`) + UPDATE 15 个 claude enabled | `_seed_gemini_models_2026-04-27.sql` + `_seed_claude_2026-04-27.sql` |

### 业务功能
- **`/v1/models` 按 user 激活过滤** ([proxy.py:131](app/routers/proxy.py#L131) `list_models`): 只返回 `user_platform_balance.total_recharged_cents > 0` 的平台模型. 完全没激活 → `[]` (chat 站新用户引导走 my.tejiaapi.com)
- **平台直连上游路由** ([proxy.py:215](app/routers/proxy.py#L215) `_handle_completion`): 看 `platforms.upstream_url` 决定 `upstream_svc.forward()` 还是 `newapi_svc.forward()`. **gemini 配 https://gemini-bridge.tejiaapi.com/v1 + sk-bridge-... 直连**, 节省 1.5s 跨国 newapi 绕路.
- **`POST /admin/api/keys` /v1 API key 管理** (后端在 admin.js 里, 给客户端直连 bridge 用 — 当前 bridge admin 后台 UI 已实现)

### 前端 (admin.tejiaapi.com)
- **新 tab "模型管理"** ([admin.html nav line 81](app/static/admin.html#L81)): 47 模型按平台分组 + 启用切换 + 编辑显示名 + "上游来源"列 (🔗 直连 host / → newapi 转发) + "🔄 从上游同步" 按钮
- **套餐管理 tab 简化**: 平台卡片只显示元信息 + 跳转链接, 不再嵌入模型表 (避免与"模型管理"重复)
- **平台编辑弹窗加"直连上游"区**: upstream_url + upstream_key 输入框 (autocomplete=off + 防 Chrome 自动填充)

### 性能优化 (gateway 自身开销 5183ms → 10ms)
- **httpx 全局复用 + HTTP/2** ([upstream.py](app/services/upstream.py), [newapi.py](app/services/newapi.py)): streaming 改用全局 `_streaming_client`, TLS handshake 复用. **关键**: 之前 streaming 每次 new client → 跨国 TLS 重做浪费 1-3s.
- **启动 TLS 预热** ([main.py lifespan](app/main.py#L75)): 启动时后台 HEAD 一次所有 `platforms.upstream_url`, 第一次真请求不付握手成本.
- **`[perf]` 性能日志** ([proxy.py 在 _handle_completion](app/routers/proxy.py)): 打印 parse/quota/commit/forward 各阶段毫秒数. 实测 pre-forward 总 7-18ms.
- **stream_gen 改 `aiter_raw()` 不指定 chunk_size**: 之前 `chunk_size=1024` 等够 1024 字节才 yield, 把上游流式 chunks buffer 成一次性. 改回 unlimited 让 httpx 按 socket yield.

### Bug 修
- **savePlatform/saveModel 保存失效** (双引号嵌套): `onclick="...JSON.stringify(...)..."` 双引号嵌套破坏 HTML 解析. 改外层用单引号 `onclick='...'`. **之前编辑平台/模型从来没真正保存过**.
- **modal 不再点 backdrop 自动关**: 删 `addEventListener('click', e => closeModal())` (line 139). 必须点取消/保存按钮才关.
- **upstream_url 格式校验** ([admin.py update_platform](app/routers/admin.py)): 必须 http:// 或 https:// 开头, 否则 400. 之前 grok 平台 `upstream_url='admin'` 脏数据导致 502, 现在写入时直接拒绝.
- **Chrome 自动填充防御**: 上游字段加 `autocomplete="off"` / `autocomplete="new-password"` + `name=tj-...-${Date.now()}` (动态 name 让 Chrome 不识别为登录表单).

### 实测性能数据
| 路径 | min ms (200 字 gemini-2.5-flash) | 说明 |
|---|---|---|
| 直接 bridge baseline (跳 gateway) | 6,636 | Gemini 自身时间 |
| gateway → bridge 直连 (P1+P5 后) | 6,465 | gateway 几乎零开销 (-171ms vs baseline 在样本误差内) |
| 之前 (P1+P5 前) | 12,145 | gateway 5+s 自身开销 (TLS handshake 重做) |
| chat 流式 first_byte | 763ms | onStart 占位 chunk 立即到达 |
| chunks 间隔 | ~14-19ms | 真渐进打字 (之前 0ms 全挤一起) |

### 部署方式
当次会话 4 个 paramiko 部署脚本 (本地 windows → 韩国 VPS, root@130.94.30.195 / Vpn@070809):
- `_vps_deploy_2026-04-27_models_filter_and_upstream.py` — P0+P1 主部署
- `_vps_deploy_2026-04-27_perf_optim.py` — P5 HTTP/2 + 预热
- `_vps_deploy_2026-04-27_models_tab.py` — admin "模型管理" tab
- `_vps_redeploy_streaming_fix2.py` — P6 流式修复
- `_vps_seed_2026-04-27_full_gemini_models.py` — 11 个 gemini 模型 seed
- `_vps_seed_2026-04-27_enable_claude.py` — 15 个 claude 模型 enable

**docker cp 模式** (容器没 bind-mount): 部署 = SCP host /opt/gateway-tj → docker cp 容器 /app → restart.
**未持久化** — 容器 stop+rm 会丢失 v7 改动. 需要 rebuild 镜像 (沙盒之前挡过, 用户单独授权): `cd /opt/gateway-tj && docker build -t gateway:p11-modelsfilter . && docker stop aizh-gateway && docker rm aizh-gateway && docker run -d --name aizh-gateway --restart unless-stopped --network aizhenghe-net -p 127.0.0.1:9000:9000 --env-file /opt/ai-platform/aizhenghe/.env.gateway gateway:p11-modelsfilter`

### 跟 v6 兼容
- 所有 v6 功能 (通用激活码 / per-model 限额 / 邀请链接 / 购买地址 / dash 导航) 全部保留, v7 是叠加.
- newapi 那边 gemini channel 5/6/8 现在闲置 (没流量), 可以禁用避免日志噪音.

---

## ⭐ 2026-04-27 v6 大改动

### 后端 schema 变更
| 表 | 改动 | 迁移 |
|---|---|---|
| `platforms` | 删 `daily_text_limit` (文本限额下沉到模型级) | `_migration_v2_per_model_text_limit.sql` |
| `model_pricing` | 加 `daily_text_limit` (NULL=不限), `sort_order`, `updated_at`; `platform_code` 改 nullable + FK ON DELETE SET NULL | 同上 |
| `activation_codes` | `platform` 改 nullable (NULL=通用码, UNIV-* 前缀); FK ON DELETE SET NULL | `_migration_v4_universal_codes.sql` (脚本里) |
| `user_profiles` (新) | `user_id (PK), email, last_seen_at, created_at` — 缓存 OpenWebUI 邮箱让 admin 可邮箱搜索 | `_vps_deploy_v3_user_profiles.py` 创建 + 一次性回填 PG |

### 通用激活码模式 (替代平台绑定)
- admin 批量生成只能生成通用码 (`UNIV-*`), 不再支持平台绑定生成
- 用户兑换时**自选平台**, 一码绑定后不可换
- 老的平台绑定码 (`GROK-*` / `GEMINI-*`) 仍能用 (兼容 redeem 路径)
- 数据流: `/admin/codes/batch` 不带 platform → 强制 universal → `platform=NULL, code=UNIV-XXXX`
- 兑换: `redeem.py` 检测 `is_universal=row.platform IS NULL` → 用 user 选的 platform 写入 row

### 文本限额按模型独立 (每个模型一天 N 条)
- 每个 `model_pricing` 行有自己的 `daily_text_limit` (NULL = 不限)
- 图片/视频限额仍在平台级 (平台共享池)
- gateway `_handle_completion` 检查时按 `model.daily_text_limit` 而不是 `platform.daily_text_limit`

### Gateway 路由新增
| 路径 | 用途 |
|---|---|
| `GET /signup` `/signup/{platform}` `/signup/{platform}/{code}` | 邀请链接注册页 (前端解析 path 自动填) |
| `GET /user/platforms` | 别名 of `/platforms` (Apache 反代要走 /user/* 前缀) |
| `GET /user/purchase-links` | 公开拿购买地址列表 (chat.tejiaapi.com 反代用) |
| `GET/PUT /admin/purchase-links` | admin 配置激活码购买地址 |
| `POST /admin/users/...` | 含 email 字段 (从 user_profiles JOIN) |
| `POST /admin/users/...` | 邮箱搜索 (`?q=gmail` 同时查 user_id 和 email) |

### Apache vhost 改动 (chat.tejiaapi.com.conf)
- `/signup` ProxyPass 从 `→ /static/signup.html` 改为 `→ gateway/signup` (catch-all 路由处理 path 参数)
- 备份在 `chat.tejiaapi.com.conf.bak.v5_signup_url`
- v3 时还加了 `/user/purchase-links` 路径 (经 /user/* 反代规则覆盖)

### my.html (用户余额页) 改动
- 顶部全局"兑换激活码"输入框删了
- 替换为"激活码购买地址"卡片 (从 `/user/purchase-links` 拉, admin 配的)
- 每个平台卡片底部加独立"激活"输入框 + 按钮 (传 platform 参数, 通用码必传)
- 文本模型每日额度按模型独立显示徽章 (从 `/me` 的 `models[]` 字段)

### admin.html 改动
- 用户列表加邮箱列 (放第一列), 搜索框改"user_id 或邮箱模糊"
- 详情弹窗加邮箱 + 最后见到时间
- 套餐管理按平台分卡片 (Bit 官方风格)
- 激活码批量生成: 删平台下拉, 固定生成通用码; 列表筛选只剩"所有/通用(未绑定)"; 表头删独立"平台"列, 改成"使用者/绑定平台"复合列
- Dashboard 快捷操作加"🔑 修改密码"按钮 (复用现有 /admin/change-password)
- 登录页密码框加眼睛切换显示
- nav 加"购买地址"tab + 编辑界面 (顺序↑↓ + name/url + 增删)

### dash.tejiaapi.com 站点导航
- vhost 早就存在 (`/www/wwwroot/dash` 静态目录 + SSL)
- 内容由我们写: `/www/wwwroot/dash/index.html` (本地源码 `gateway/_dash_index.html`)
- 紫色渐变背景 + 3 大类卡片: 用户面向 / 运营管理 / 系统基础设施
- 共 12 张卡 (chat / signup / my / admin / api newapi / xai grok2api / webapi token-mgr / claude-relay / relay备用 / erp / bt 宝塔 / db pgAdmin / gemini-bridge)

### 部署脚本 (新加, 在 c:\Users\li\Desktop\curosr\cs2\gateway\)
| 脚本 | 用途 |
|---|---|
| `_vps_deploy_v2_per_model_quota.py` | gateway:p9 部署 (per-model 文本限额) |
| `_vps_deploy_v3_user_profiles.py` | gateway:p10 部署 (user_profiles + PG 回填) |
| `_vps_deploy_v4_universal_codes.py` | 通用激活码部署 |
| `_migration_v2_per_model_text_limit.sql` | schema v2 迁移 |
| `_dash_index.html` | dash 主页源 |

---

## 🎯 是什么

`tejiaapi.com` 平台的**会员/计费/配额层 + 自定义品牌的 OpenWebUI fork**.

```
chat.tejiaapi.com (OpenWebUI 自定义 fork: openwebui-tj:v1)
   ├─ 数据库: PostgreSQL 16 (docker aizh-postgres, openwebui 库)
   ├─ 改动: 删 OpenWebUI 品牌 (Discord/Twitter/GitHub/marketplace) / 加 SSO /my 链接 / 改 signup 引导 / 视频图片代理
   ↓ trust_token (Bearer)
aizh-gateway:9000 (FastAPI Python, 镜像: gateway:p8)
   ├─ 数据库: MySQL chat 库 (宝塔)
   ├─ /v1/chat/completions: 配额检查 + 流式转发 + 视频/图片 URL rewrite
   ├─ /v1/files/image, /v1/files/video: 代理 grok2api 内网图/视频给浏览器
   ├─ /user/signup, /user/login, /user/exchange_owui_token (SSO): 用户中心
   ├─ /admin/*: gateway 后台
   ├─ /static/*: signup.html / my.html / admin.html / login.html
   ↓ master_key (sk-f8cWs4...)
aizh-newapi:3000 (LLM 路由)
   ├─ 数据库: MySQL aiapi 库
   ↓
真实上游 (claude-relay / clewdr / grok2api / gemini-bridge / token-manager)
```

---

## 🔑 全部凭据 (全部需要轮换!)

### 服务器
| 项 | 值 |
|---|---|
| VPS | Vultr 韩国首尔 II, Ubuntu 22.04 |
| **配置** | **4 vCPU / 8 GB RAM / 100 GB SSD + 4GB swap (临时)** |
| 公网 IP | `130.94.30.195` |
| SSH | `root` / `Vpn@070809` |
| 宝塔面板 | `bt.tejiaapi.com:35581` |

### 数据库
| 库 | 引擎 | 主机 | 用户 | 密码 |
|---|---|---|---|---|
| `chat` (gateway) | MySQL 9 | 宝塔本机 :3306 | `chat` | `cahttejiaapi` |
| `aiapi` (newapi) | MySQL 9 | 同上 | `root` | `2eaff668ccc5c05e` |
| `openwebui` (OpenWebUI) | **PostgreSQL 16** docker | `aizh-postgres:5432` | `openwebui` | `openwebui` |

### 应用 / Token
| 项 | 值 |
|---|---|
| Gateway admin 登录 | `admin` / `bYilG8alrj0HbP3qGLMYww` (登录 admin.tejiaapi.com) |
| Gateway admin api_token | `AxdgdxoF6bnnC_bv9dozmKf3bhCSgoMtvJiZtC5ZcQI` |
| Gateway trust_token | `oA78FKM-GviDeRnOoauaShRZNWnNkljpRUYK8KskPYA` (OpenWebUI→gateway Bearer) |
| Newapi master key | `sk-f8cWs4JllRv29tSkwjEsPttDyqjDYR5Qhynt0btLeuuh6k3G` |
| User session secret | env 文件里随机生成 |
| **grok2api admin** | 密码 `asd123asd` (URL: xai.tejiaapi.com/admin/login) |
| **pgAdmin** | `admin@admin.com` / `asd123asd` (URL: db.tejiaapi.com, 需先 CF 加 DNS) |
| OpenWebUI 测试 admin | `shenjiewang1@gmail.com` (PG user 表 id=1e862a5f-79f7-4872-901d-199f9b2a65c2) |

### 文件路径
- `/opt/ai-platform/aizhenghe/.env.gateway` (chmod 600, gateway 容器 env)
- `/opt/ai-platform/aizhenghe/.env` (compose env)
- `/opt/ai-platform/aizhenghe/docker-compose.yml`
- `/opt/ai-platform/aizhenghe/data/grok2api/data/config.toml` (grok2api app_url + image_format=local_md + video_format=local_html)
- `/opt/ai-platform/aizhenghe/data/postgres/` (PG 数据)
- `/opt/ai-platform/aizhenghe/data/pgadmin/` (pgadmin 数据)
- `/opt/owbuild/` (OpenWebUI fork 源码, git clone main, 改了 4 个文件)
- `/opt/gateway-tj/` (gateway 源码)
- `/tmp/build_owui.sh` (rebuild openwebui 一键脚本, setsid 后台跑)
- `/tmp/owbuild.log` (rebuild log)

---

## 🆕 本次 session 完成的所有改动 (2026-04-26)

### A. 基础设施
1. **VPS 升级**: 2 vCPU/4GB → **4 vCPU/8GB/100GB**
2. **加 4GB swap** 临时 (`/swapfile`, 防 docker build OOM, 系统重启失效)
3. **清理 11 个无用 docker 镜像** 回收 8GB (librechat / mongo / mysql:8 等)
4. **新装 PostgreSQL** docker `aizh-postgres` (postgres:16-alpine)
5. **OpenWebUI 数据库迁移**: SQLite → **PostgreSQL** (老 5 用户清空, fresh 安装)
   - `DATABASE_URL=postgresql://openwebui:openwebui@aizh-postgres:5432/openwebui`
6. **新装 pgAdmin** docker `aizh-pgadmin`, 公网 https://db.tejiaapi.com (需 CF 加 db DNS)
   - servers.json 预配置自动 import 1 个 PG server, .pgpass 自动密码

### B. Gateway 多版本迭代 (镜像 tag p1 → p8)
| Tag | 改动 |
|---|---|
| **p0fix3** (上一 session) | F1: /v1/models 不过滤余额 / F2: 余额提示带 my.tejiaapi.com 链接 |
| **p1** | F3: 流式请求遇 quota error 转 fake SSE markdown (用户看到带充值链接的 AI 回复) |
| **p2** | F6: 加 `/v1/files/image` proxy 转发 grok2api 内网图片 |
| **p3** | bug fix: 修 grok2api endpoint URL `/v1/v1/files/image` → `/v1/files/image` |
| **p4** | 放宽 `/v1/chat/completions` 不强制 expected_type=text (允许 video/image model 走 chat) |
| **p5** | F6 加 `/v1/files/video` proxy + 通用 `_proxy_grok_file()` |
| **p6** | F7: stream rewrite `<video controls src="URL"></video>` → `<video>URL</video>` |
| **p7** | rewrite 加换行: `\n\n<video>URL</video>\n\n` |
| **p8** (当前跑的) | rewrite 包 div: `\n\n<div><video>URL</video></div>\n\n` (marked.js block HTML 要求) |

### C. OpenWebUI Fork (镜像 openwebui-tj:v1, build 在 VPS /opt/owbuild)
本地源码 `c:/Users/li/Desktop/curosr/cs2/open-webui` git pull main → 0.9.2.

**改的文件 (其余 4959 个文件未动)**:
1. `src/routes/auth/+page.svelte`: 删 OpenWebUI 自带 signup tab, 改成"还没账号? [用激活码注册](/signup)"
2. `src/lib/components/layout/Sidebar/UserMenu.svelte`: 加"💰 我的余额 / 充值"链接 (href=`/my` 同域 SSO), 删"帮助文档/发行版"两个外链
3. `src/lib/components/chat/Settings/About.svelte`: 整个替换为"特价 API"自介绍, 删 Discord/Twitter/GitHub 徽章
4. `src/lib/components/layout/UpdateInfoToast.svelte`: stub 化, 不再显示 OpenWebUI 更新提示
5. `backend/open_webui/env.py`: 删 `WEBUI_NAME += ' (Open WebUI)'` 强制后缀; favicon URL 改本地

**Compose env 加的**:
- `BYPASS_MODEL_ACCESS_CONTROL=true` (绕过 OpenWebUI 模型权限, 让普通用户能选所有模型)
- `DEFAULT_MODELS=grok-4.20-0309` (新用户登录默认 model)
- `DEFAULT_USER_ROLE=user` (新用户直接可用, 不要 pending)
- `DATABASE_URL=postgresql://openwebui:openwebui@aizh-postgres:5432/openwebui`
- `ENABLE_COMMUNITY_SHARING=false` (隐藏 Workspace 3 个 marketplace)

### D. PostgreSQL config 强制改 (PG runtime 覆盖 env)
```sql
UPDATE config SET data = jsonb_set(data::jsonb, '{ui,enable_signup}', 'true'::jsonb) WHERE id=1;
```
原因: OpenWebUI 第一个 admin 注册后**自动**把 enable_signup 改 false. 我们的 gateway /user/signup 内网调 OpenWebUI signup, 需 enable_signup=true.

### E. grok2api 配置改 (`/app/data/config.toml`)
```toml
[app]
app_key = "asd123asd"        # admin 后台密码 (xai.tejiaapi.com/admin)
webui_enabled = true
app_url = "https://chat.tejiaapi.com"  # 让生成的图/视频 URL 用同域 (替代内网 aizh-grok2api:8000)

[features]
image_format = "local_md"    # grok2api 自动下载图存本地 + markdown 包装
video_format = "local_html"  # 同上, 视频用 <video> HTML 标签
```

### F. Apache vhost 改动
1. **新增 `db.tejiaapi.com`** vhost: 反代 → pgadmin:5050 (用 wildcard cert)
2. **`my.tejiaapi.com`** vhost 改成纯 301 redirect → `https://chat.tejiaapi.com/my` (SSO 同源)
3. **`chat.tejiaapi.com`** vhost 加 ProxyPass `/v1/files/` → gateway:9000 (grok 图/视频代理)

### G. Newapi
1. model_pricing 表加 6 个 gemini 模型 (3 个 flash 工作 / 3 个 pro 系列因上游账户失效已 disabled)
2. **当前 enabled 模型**: 14 grok + 3 gemini (2.0-flash, 2.5-flash, 2.5-flash-image) = 17 模型

---

## ⚠️ 已知未解决问题

### 1. Gemini Pro 系列上游账户失效
- `gemini-2.5-pro / gemini-3-pro-preview / gemini-3.1-pro-preview` 已 disable
- 上游 newapi channel 6 (谷歌官方授权) + channel 8 (webgemini2) 报"Gemini-Pro 无可用账户"
- 修法: 进 newapi admin (api.tejiaapi.com) 重新授权; 或 token-manager (webapi.tejiaapi.com) 加 cookie 池
- 修好后 SQL `UPDATE model_pricing SET enabled=1 WHERE model_code IN ('gemini-2.5-pro',...)`

### 2. swap 是临时的 (重启 VPS 失效)
- `/swapfile` 4GB 没写 fstab
- 想永久: `echo '/swapfile none swap sw 0 0' >> /etc/fstab`

### 3. 历史 chat 里的 video 用旧 URL 不能播
- p6 之前的 video chat 存的 raw markdown 是 `<video src="grok-cdn.url"></video>` (no div), OpenWebUI 不渲染
- 不影响新画的视频 (p8 的 div wrap 会 work)
- 用户可手动**编辑** assistant message 加 div, 重新渲染就 OK

### 4. db.tejiaapi.com DNS 待加
- 服务端 (pgadmin + Apache vhost) 准备好了
- 用户需在 Cloudflare DNS 加: `db` A 130.94.30.195

### 5. OpenWebUI 国际化文案里仍有 Open WebUI 残留
- `src/lib/i18n/locales/*/translation.json` 里多处 "Open WebUI"
- 如果想彻底中文化: 改 `zh-CN/translation.json` 把所有 "Open WebUI" → "特价 API"

### 6. assets.grok.com hotlink 问题部分模型还有
- `grok-4.20-推理` 等 chat 模型如果调内置 image tool 直接给 assets.grok.com URL
- grok2api `image_format=local_md` 只对 grok2api 自己生成的图有效, 对 chat 模型内置 tool 输出无效
- 解法: fork grok2api 改 `xai_chat.py` 检测 assets.grok.com URL → 改写成本地 file_id (复杂, 1-2hr)

---

## 🛠️ 部署工具脚本 (本机 c:\Users\li\Desktop\curosr\cs2\gateway\)

**所有 `_*.py` 都用 paramiko + 硬编码密码 SSH VPS, 改 SSH 密码后所有这些脚本要同步改密码!**

### 核心 (常用)
| 脚本 | 用途 |
|---|---|
| `_remote_deploy.py` | SCP + 跑 redeploy.sh (老的全镜像部署, 现已弃用 — 改用 VPS build) |
| `_vps_clone_owbuild.py` | 在 VPS 上 git clone open-webui main 到 /opt/owbuild |
| `_vps_apply_changes_and_build.py` | SCP svelte 文件到 VPS + 启 docker build (第一次用) |
| `_vps_start_build.py` | 重启 build 用 /tmp/build_owui.sh (后续 rebuild 都用这个) |
| `_vps_build_poll2.py` | 轮询 VPS docker build log, 完成 / 失败时通知 |
| `_vps_deploy_after_build.py` | build 完后自动: SCP gateway 源码, build gateway, 切 compose, 重启 |
| `_vps_finish_gateway_p1.py` | 类似上面但只 build/部署 gateway (不含 openwebui) |

### 一次性 fix
| 脚本 | 用途 |
|---|---|
| `_phase1_pg_fix.py` | OpenWebUI 切 PG 的 compose 改动 |
| `_phase1_pg_continue.py` | 续 phase1 (postgres 启 + recreate openwebui) |
| `_phase1_step1_review.py` | 检查 compose 改后效果 |
| `_phase1_rollback.py` | 紧急回滚 SQLite (如果 PG 切失败) |
| `_fix_signup_config.py` | SQL update PG enable_signup=true |
| `_fix_default_user_role.py` | 加 DEFAULT_USER_ROLE=user env |
| `_fix_grok2api_app_url.py` | 改 grok2api app_url 让图片 URL 公网可访问 |
| `_fix_grok2api_image_format.py` | 加 features.image_format=local_md |
| `_change_grok2api_pass.py` | 改 grok2api admin 密码 |
| `_clean_images.py` | 删 11 个无用 docker 镜像 |
| `_vps_add_swap_rebuild.py` | 加 4GB swap |
| `_vps_redirect_my_subdomain.py` + `_vps_apply_my_redirect.py` + `_vps_reload_apache.py` | my.tejiaapi.com 改 301 redirect |
| `_deploy_pgadmin.py` + `_finish_pgadmin.py` | 装 pgAdmin + 配 vhost |

### 诊断 / 检查 (read-only)
| 脚本 | 用途 |
|---|---|
| `_inspect_compose.py` | 看 compose 里 openwebui 节配置 |
| `_inspect_db.py` | 列各组件用什么数据库 |
| `_inspect_openwebui.py` | 看 OpenWebUI 容器 + 镜像版本 |
| `_audit_vps.py` | 列容器/镜像/磁盘/内存全景 |
| `_check_pg.py` | 检查 PG 状态 + user 表行数 |
| `_check_owui_config.py` | 看 OpenWebUI 持久化 config (PG 里) |
| `_check_signup_flow.py` | 诊断 signup 失败 |
| `_check_grok2api_*.py` | 各种 grok2api 诊断 |
| `_check_vps_resources.py` | CPU/内存/磁盘 + 网络速度 |
| `_post_upgrade_check.py` | VPS 升级后通用健康检查 |

### 测试用 (一次性, 可清)
- `_test_marked_video.mjs` (Node.js 在 VPS 测 marked.js 行为)
- `app/static/video-test.html` (浏览器测视频渲染)

### 已弃用 (本地 build 路径, 不再用 — VPS build 替代)
- `_phase1_step1_prepare.py`, `_phase1_step2_*.py`, `_phase2_step1_upload.py`, `_phase2_deploy_fork.py`
- `_gateway_p0fix3.tar.gz`, `_openwebui_tj_v1.tar.gz` (1.4GB, 删了节省磁盘)

---

## 🚀 下一步路线 (按优先级)

### P0 (业务影响)
1. **修 Gemini Pro 系列**: newapi 重授权 + UPDATE model_pricing enabled=1
2. **加 swap 到 fstab** (永久化)
3. **加 db.tejiaapi.com DNS** (Cloudflare A 记录, 1 分钟事)

### P1 (改进体验)
4. **加更多平台模型**: 现在只有 grok + gemini-flash 工作. claude/openai 看 newapi 上游有没有 channel
5. **OpenWebUI i18n 残留**: zh-CN translation.json 替换 "Open WebUI" → "特价 API"
6. **改密码轮换**: SSH / 宝塔 MySQL / gateway admin / pgAdmin / grok2api admin / newapi master key 全部换 (现在密码全 hardcode 在脚本里, 改完同步改脚本)

### P2 (架构升级)
7. **R2 / OSS 图片视频迁移**: grok2api 现存 ~/data/grok2api/data/files 本地存, 图视频量大后磁盘爆. 改成 R2/OSS
8. **OpenWebUI 模型菜单中文化**: model_pricing.display_name 已经中文了, 但模型组按品牌可能没分组
9. **加监控 / 报警**: gemini-bridge 通否, gateway 健康, PG 磁盘
10. **gemini-bridge 多账号池**: 现在 1 个 Bit profile, 想要 50-100 个池

### P3 (后期产品)
11. **支付集成**: 易支付 / epay 替代手动激活码
12. **企业用户**: 团队套餐 / 子账户分配
13. **统计报表**: admin dashboard 加 token 消耗 / 用户活跃 / 收入图表

---

## 🚨 重要雷点 / 注意事项

1. **VPS build openwebui 镜像必须 `USE_SLIM=true` + `NODE_OPTIONS="--max-old-space-size=4096"`** (Dockerfile L31 已改) 否则 OOM SIGKILL.

2. **`/tmp/build_owui.sh` 在 VPS 上, rebuild 必用 setsid 完全脱离 SSH session** 否则 SSH 断 build 死. 已封装成 `_vps_start_build.py`.

3. **Gateway 通过 master key sk-f8cWs4... 调 newapi**, 任何场景调用都用这个 key. 改 key 要同步改 gateway env.

4. **OpenWebUI 持久化 config 在 PG `config` 表里**, env 只是初始默认值. 改 env 不一定生效. 看 PG `SELECT data FROM config`.

5. **grok2api 自带 webui** (`xai.tejiaapi.com/webui/chat`) 用同样 grok session 跑, 用户能直接画图视频测试不消耗 chat.tejiaapi.com 的 newapi 余额 (但消耗 grok 上游 token 池).

6. **历史 chat 里旧 URL 不能改写**: gateway p1-p8 是流式 rewrite, 只影响新对话. 老 chat raw markdown 已存 PG, 不会重新 rewrite.

7. **数据库连接**:
   - OpenWebUI → PG (docker network `aizh-postgres:5432`)
   - gateway → MySQL (`host.docker.internal:3306`, 需 extra_hosts)
   - newapi → MySQL (`host.docker.internal:3306`, 同上)

8. **`my.tejiaapi.com` 不再服务 my.html**, 是 301 → `chat.tejiaapi.com/my`. 所有老 my.tejiaapi.com 收藏自动跳同源 (SSO 才能 work).

9. **生产数据修改要谨慎**: `_*.py` 脚本里很多直接改 PG / MySQL / docker 容器, sandbox 偶尔会拒, 拒了说明该 staged confirmation, 不要绕开.

---

## 🧪 快速诊断命令 (SSH 进 VPS 跑)

```bash
ssh root@130.94.30.195

# 全量健康
docker ps --filter name=aizh- --format 'table {{.Names}}\t{{.Status}}\t{{.Image}}'
free -h; df -h /

# OpenWebUI 状态
docker exec aizh-openwebui env | grep DATABASE
curl -s https://chat.tejiaapi.com/api/config | python3 -c 'import sys,json;d=json.load(sys.stdin);print(d["name"], d["features"])'

# Gateway 状态  
curl -s http://127.0.0.1:9000/health
curl -s http://127.0.0.1:9000/v1/models -H "Authorization: Bearer oA78FKM-GviDeRnOoauaShRZNWnNkljpRUYK8KskPYA" -H "X-OpenWebUI-User-Id: t" | python3 -m json.tool | head -30

# PG 用户/对话数量
docker exec aizh-postgres psql -U openwebui -d openwebui -c "SELECT COUNT(*) FROM \"user\""
docker exec aizh-postgres psql -U openwebui -d openwebui -c "SELECT COUNT(*) FROM chat"

# Gateway 数据
MYSQL_PWD=cahttejiaapi mysql -uchat chat -e "SELECT user_id, platform, balance_cents FROM user_platform_balance ORDER BY updated_at DESC LIMIT 10"
MYSQL_PWD=cahttejiaapi mysql -uchat chat -e "SELECT model_code, platform_code, enabled FROM model_pricing"

# 最近余额扣费
MYSQL_PWD=cahttejiaapi mysql -uchat chat -e "SELECT * FROM balance_transactions ORDER BY created_at DESC LIMIT 10"

# 重启 gateway (用当前 image gateway:p8)
docker restart aizh-gateway

# 重启 openwebui
cd /opt/ai-platform/aizhenghe && docker compose restart openwebui

# rebuild openwebui (如果改了 svelte)
# 1. SCP 改的 svelte 到 /opt/owbuild/src/...
# 2. 启 build:
rm -f /tmp/owbuild.log
setsid bash -c '/tmp/build_owui.sh > /tmp/owbuild.log 2>&1 < /dev/null' < /dev/null > /dev/null 2>&1 &
# 3. 等 ~5 min, 完成后:
cd /opt/ai-platform/aizhenghe && docker compose up -d --force-recreate openwebui

# rebuild gateway (改了 gateway 源码)
cd /opt/gateway-tj && docker build -t gateway:p9 . 
docker rm -f aizh-gateway
docker run -d --name aizh-gateway --restart unless-stopped --network aizhenghe-net -p 127.0.0.1:9000:9000 --env-file /opt/ai-platform/aizhenghe/.env.gateway --add-host=host.docker.internal:host-gateway gateway:p9
```

---

## 📑 跟其他文档关系

- 平台层 (旧): `c:\Users\li\Desktop\curosr\cs2\claudefandai\aizhenghe\HANDOFF.md`
- gemini-bridge 深度: `c:\Users\li\Desktop\curosr\cs2\gemini-bridge\HANDOFF.md`
- **本文件 (gateway 主交接)**: 当前看的
- PLAN.md: `c:\Users\li\Desktop\curosr\cs2\gateway\PLAN.md` (旧规划, 大部分已实施)
- memory: `C:\Users\li\.claude\projects\c--Users-li-Desktop-curosr-cs2-claudefandai\memory\MEMORY.md` 自动加载

新对话**先读这份 + memory + 平台层 + gemini-bridge 三份其他**.
