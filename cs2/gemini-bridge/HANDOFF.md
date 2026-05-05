# gemini-bridge 交接文档

**最后更新**：2026-04-27 (v3 — 真流式优化 + TTS endpoint 探索 + benchmark 工具)
**运行状态**：bridge 由 Windows Task `GeminiBridge` 管理。重启: `Stop-ScheduledTask -TaskName GeminiBridge; Start-ScheduledTask -TaskName GeminiBridge`

---

## ⭐ 2026-04-27 v3 大改动 (流式 + 性能)

### 流式打字效果修复 (跟 v2 真流式架构配合, 但之前实际是"伪一次性弹出")
- **问题**: bridge 拿到 Gemini 一次性 700 字 → 在毫秒级 emit 14 chunks → TCP Nagle 合并 + gateway aiter_raw buffer → 客户端看起来一次性弹出
- **修复 1** ([bridge.js streamingChatViaFetch callback](bridge.js)): `await onDelta(delta)` (之前没 await, async sleep fire-and-forget 不生效)
- **修复 2** ([bridge.js onDelta](bridge.js) chat handler): 块间加 `await new Promise(r => setTimeout(r, 12))` + `res.flush()` 强制刷 socket
- **修复 3** (gateway 端 [proxy.py stream_gen](../gateway/app/routers/proxy.py)): `aiter_raw()` 不指定 chunk_size (之前 `chunk_size=1024` 等够 1024 字节才 yield)
- **结果**: 14 chunks 平均 14-19ms 间隔 → UI 真渐进打字, 跟 grok 体验一致

### 新 endpoints
- **`POST /v1/audio/speech`** ([bridge.js](bridge.js)) — OpenAI 兼容 TTS endpoint, 走 gemini-2.5-flash-preview-tts. ⚠️ **不工作**: Gemini Web 没有公开 TTS 模型 hex (audios 字段实际给 Lyria/Veo 用), 502 'no audio'. 推 OpenWebUI 用 Web API (浏览器内置 SpeechSynthesis).
- **`GET /__benchmark/gemini`** ([bridge.js](bridge.js)) — admin 鉴权后访问. 在 page 内直接 fetch Gemini StreamGenerate, 报告 ttfb / firstWrb / totalMs. baseline 用来对比 chat 完整链路开销.
- **`GET /__dump/gemini-models`** (v2 加的) — admin 鉴权, 从 page 挖 WIZ_global_data 找未公开的 model id + hex. 上次结果证明 HanaokaYuzu 维护的 6 个核心 hex 已 100% 覆盖.

### 性能对比 (跟 gateway v7 联动)
| 路径 | min ms (200 字 gemini-2.5-flash) |
|---|---|
| 内部 page fetch (baseline) | 5,647 |
| 本地 bridge HTTP | 5,680 (+33ms = bridge.js 包装) |
| 公网 bridge (cloudflared) | 7,208 (+1528ms = 跨国隧道) |
| chat 站完整链路 | 7-12s (取决 Gemini 自身) |

**Bit 浏览器层只占 33ms** — 不是瓶颈. 主要慢源: bridge 在中国家用机 + cloudflared 跨国隧道 (~1500ms).

### 模型清单 (gateway 已 enabled 14 个 gemini)
- 3 virtual: `gemini` (自动路由 by intent), `gemini-fast` (=2.0-flash), `gemini-pro` (=advanced)
- 7 真实 text: `gemini-2.0-flash`, `gemini-2.5-flash`, `gemini-2.5-flash-preview-04-17/05-20/09-2025`, `gemini-3-flash-preview`, `gemini-advanced`
- 2 image: `gemini-2.5-flash-image-preview`, `gemini-3-pro-image-preview-11-2025`
- 1 audio: `gemini-2.5-flash-preview-tts` (实际 Gemini 不出音频)
- 1 兜底: `gemini-apps-while-signed-out`

### 跟 gateway 直连配置
gateway `chat.platforms.gemini`:
- `upstream_url = https://gemini-bridge.tejiaapi.com/v1`
- `upstream_key = sk-bridge-a1ae434c57fa9f265debd700349af5da904eaa2711e7fc5c66c353b87fe18069` (admin 后台"自己用的"那个 key, use_count 持续涨)

如果用户 admin 后台删掉这个 key 重新生成, 必须 SQL UPDATE chat.platforms SET upstream_key='新key' WHERE code='gemini', 否则 chat 调 gemini 全部 401.

### 待办
- bridge 部署到韩国 VPS 替代家用机 (-1.5s 跨国, 但要换 headless Chromium 替代 Bit Browser, 易被 Google 识破)
- TTS endpoint 删掉或改成 OpenAI/ElevenLabs 反代

---

## ⭐ 2026-04-27 v2 大改动

### 一句话:
bridge 不再只是 OpenAI 兼容代理 — 现在带**完整 admin 后台 + 事件驱动监控 + 自动池 + 用量统计**, URL: https://gemini-bridge.tejiaapi.com/admin/login (密码 `asd123asd`).

### 新增模块文件
| 文件 | 作用 |
|---|---|
| `store.js` | 单一 JSON 数据源 (`bridge-admin.json`)，accounts + sessions + profile_status |
| `monitor.js` | 事件驱动状态机: classifyError / record* / isAvailable / appendLog / triggerHeal / getDailyStats |
| `admin.js` | Admin 路由 + auth (cookie session) + Bit Browser CRUD + autoLogin (Playwright 填邮箱密码 + TOTP 2FA) + heal worker |
| `admin/admin.html` | SPA 管理界面 |
| `bridge-admin.json` | 运行时数据 (账号信息 / 会话 / profile 状态) **不入 git, 含密码明文** |
| `bridge-request-log.ndjson` | 一行一条 JSON 的请求日志 (用于聚合统计) **不入 git** |

### Admin 鉴权
- env `ADMIN_PASSWORD=asd123asd` (在 `.env`)
- POST /admin/login → cookie session 24h
- 中间件 `requireAdmin` 守 `/admin/*`, 还守了之前裸奔的 `/pool /debug-ui /scan-token /gemini/convs ...`
- 公开保留: `/health` `/v1/*` `/images/*` `/gemini/video-probe` (cloudflared / newapi 要用)

### 动态 profile 池 (替代静态 .env)
```js
PROFILE_IDS = ENV BIT_PROFILE_IDS ∪ store.accounts where platform=gemini
```
- 启动时同步 + `fs.watch(bridge-admin.json)` 文件变化 200ms debounce + 30s 兜底
- admin 在 UI 加账号 → bridge **立刻**接入轮询，无需重启
- pickSlot / borrowPageLoose 加 `monitor.isAvailable(id)` 跳过 broken/cooling 的

### 事件驱动监控 (零后台轮询 — 你 2026-04-27 拍板的设计)
- **不主动 ping Gemini / Bit** — 状态完全由真实使用结果驱动
- chat 成功 → `recordSuccess` (清 broken/cooldown, 累加 total_requests)
- chat 失败 → `classifyError` 归 5 类:
  - `quota_exceeded` (429) → 退避 1h / 4h / 24h, 第 4 次连续失败 `needs_manual`
  - `auth_lost` (cookie 失效, SNlM0e 拿不到) → 立即触发 heal (autoLogin)
  - `model_limit` (Pro 100/天) → 冷却到次日 UTC 0 点
  - `network` (timeout / 502) → 短退避 1m / 5m / 15m / 30m
  - `unknown` → 短退避，连续 8 次 → `needs_manual`
- 失败后**异步**触发 `triggerHeal(profile_id)` (不 await):
  1. Bit `/browser/list` 看 status (active probe to Bit API — 一次)
  2. 不在 → `/browser/open`
  3. 调 `autoLoginProfile` (Playwright + 存的 email/password/TOTP secret)
  4. 探活成功 → clearBroken
  5. 失败 → 累加 heal_attempts, 3 次失败 → needs_manual
- **Fail-fast retry**: 用户请求遇错 → 立即 pickSlot 选另一个 profile retry (最多 1 次), heal 后台异步不阻塞用户

### Auto-Login (Playwright 自动填表)
- 平台 selector 配了 Gemini / Claude / ChatGPT 三套
- TOTP 6 位码用手写 HMAC-SHA1 实现 (无外部依赖, base32 secret 解码)
- 已登录态自动跳过 (检 `WIZ_global_data.SNlM0e`)
- 注意: Google/Anthropic 反 bot, 第一次推荐手动登, 后续 cookie 持续, 自动登录主要给 cookie 过期 + 2FA 重输用

### 请求类型分类 + 用量统计
bridge.js 在 `/v1/chat/completions` 入口检测请求类型:
- `vision_in` — 用户传图分析 (有 imageUrls)
- `image_gen` — image 模型 / 文本里有画图意图 (`detectImageIntent`)
- `video_gen` — 模型名带 `video|imagine-video`
- `text` — 默认

每条 chat 完成时写 NDJSON 日志:
```json
{"ts":1777228718416,"profile_id":"f9e44d89...","status":"success","type":"image_gen","model":"...","latency_ms":28456,"out_text_chars":0,"out_images":1,"out_videos":0,"out_audios":0,"error_type":null}
```

`monitor.getDailyStats(profile_id?, date?)` 聚合当天统计:
- total / success / failed
- by_type (text / image_gen / video_gen / vision_in / other)
- out_images / out_videos / out_audios / out_text_chars
- by_error_type
- by_model

### Admin API 端点 (全部需 admin auth)
| 路径 | 方法 | 用途 |
|---|---|---|
| `/admin/api/me` | GET | 当前会话信息 |
| `/admin/api/browsers` | GET | 列 Bit 全部 + 我们 metadata + mon + today (分页, 支持 ?platform=gemini ?groupId=X ?name=foo) |
| `/admin/api/browsers` | POST | 创建 Bit profile + 注册账号 |
| `/admin/api/browsers/:id` | PUT | 改账号 (账号信息只存 store, 不写 Bit; name/remark 同步 Bit 用 detail+update) |
| `/admin/api/browsers/:id` | DELETE | 删 Bit + 清 store |
| `/admin/api/browsers/:id/open` | POST | Bit /browser/open + 乐观清 broken |
| `/admin/api/browsers/:id/close` | POST | Bit /browser/close |
| `/admin/api/browsers/:id/probe` | POST | Playwright 实际访问 Gemini, 验 SNlM0e (15-25s) |
| `/admin/api/browsers/:id/heal` | POST | 异步触发 heal worker (open + autoLogin + 探活) |
| `/admin/api/browsers/:id/auto-login` | POST | 同步 autoLogin (用户主动) |
| `/admin/api/browsers/:id/clear-broken` | POST | 手动清 broken 标记 |
| `/admin/api/browsers/:id/status` | GET | 单 profile mon 状态 |
| `/admin/api/browsers/:id/stats` | GET | 单 profile 当日统计 (?date=YYYY-MM-DD) |
| `/admin/api/browsers/poll-status` | POST | 增量轮询 body:{ids:[...]} (轻量) |
| `/admin/api/groups` | GET | Bit /group/list 透传 |
| `/admin/api/platforms-in-use` | GET | store 里 enum 出的 platform 值 + 计数 |
| `/admin/api/request-log` | GET | 最近 N 条请求日志 (?profile_id=X ?error_type=auth_lost ?limit=100) |
| `/admin/api/stats/today` | GET | 全局当日统计 |

### Admin UI 主要功能
- **顶部工具栏**: 总数 / 本页 / 分组下拉 / 名称搜索 / 平台筛选 (gemini/claude...) / 50/100/200 每页 / 自动刷新开关 (默认关) / 翻页
- **列表**: 跟 Bit 官方对齐 — 序号 / 分组 / 窗口名+状态圆点 (绿=开/灰=关) / 代理IP+国旗+协议角标 (S=橙SOCKS5/H=蓝HTTP/X=灰SSH/-=直连) / 标签+平台 / 备注+账号+🔑🔐 / 创建时间 / 配置 (Win32 etc.) / **状态徽章** (✓活跃 / ❄冷却X / ⚠故障 / 🔒需人工 / 🔄修复中) + 今日计数行 (📝N 🖼️M 🎬K 👁️V) / 操作 (启动/自动登录/测试/详情/修复/编辑/关闭/删)
- **详情弹窗**: 顶部 📊 今日统计 (4+4 大数字 + 按模型分布 + 错误类型分布) + ⚙️ 监控状态 (累计) + 最近 100 条请求日志 (色块 + 错误类型 + 延迟)
- **新建/编辑弹窗**: 名称/备注/平台/邮箱/密码/2FA secret/notes (账号信息**只存 store, 不写 Bit profile**)
- **背景点击**不关弹窗 (避免编辑中误触), 必须点取消/保存

### bridge.js 集成点
1. 顶部 `import * as monitor from './monitor.js'` + admin 暴露的 bitCall/autoLoginProfile
2. `app.use(express.json)` 之后**立即**装载 admin gate (Express 按源码顺序匹配)
3. `pickSlot` / `borrowPageLoose` 加 `if (!monitor.isAvailable(id)) continue;`
4. `openProfile` catch → recordError + triggerHeal (修了"SNlM0e 拿不到死循环"的 bug)
5. `/v1/chat/completions` 加 fail-fast retry + 类型分类 + monitor record + heal 异步
6. CDP `disconnected` 事件保留 (instances Map 即时清, 跟 monitor 解耦)
7. `app.listen` 前 `attachAdmin(app)`

---

## 🎯 是什么

把本机 Bit 浏览器里**真登录的 Gemini 账号**包装成 **OpenAI 兼容 HTTP API**，通过 Cloudflare Tunnel 暴露到 `https://gemini-bridge.tejiaapi.com`，tejiaapi.com 平台的 New API 作为渠道接入。

**和原始设计最大的不同（2026-04-23 突破）**：之前以为"带附件/工具标志的请求必须带 `!BIG_TOKEN` CSRF 签名"，这是误判。**真相是 Gemini 只验 payload 结构完整性**（69 字段 + `inner[30]=[4]` 工具标志），`inner[3]` 可以留 `null`。所以 vision-in / 画图 / 视频都能走**纯 fetch**，不再需要 UI 自动化。

---

## 🏗️ 当前架构

```
用户浏览器 (chat.tejiaapi.com / OpenWebUI)
  ↓ HTTPS
aizh-newapi (api.tejiaapi.com, 日本 VPS)
  ↓ 渠道 "Gemini-Web (server-local)" base URL = https://gemini-bridge.tejiaapi.com
  ↓ Cloudflare Edge
  ↓ Cloudflare Tunnel (出站 TCP, 用户家动态 IP, NAT 穿透)
用户本机:8080 (node bridge.js, PID 6108)
  ├─ 文本 fetch    → page.evaluate + StreamGenerate (5-10s)
  ├─ 画图 UI       → chatImageViaUI (点"制作图片"卡, 15-20s)
  ├─ 识图 fetch    → 上传 + chatViaFetch + attachments (25-30s)
  ├─ 视频 fetch    → chatViaFetch + 后台轮询 conv 3-5min 取真 URL
  └─ 侧栏管理 RPC  → batchexecute (aPya6c list / GzXR5e delete / ew4CFb nuke)
  ↓ Bit Browser API :54345
  ↓ Playwright connectOverCDP
Bit 浏览器 Chromium profile 池 (已登录 Gemini)
  ↓ page.evaluate / setInputFiles / CDP Network.loadNetworkResource
Google 后端
```

### 架构分层亮点
- **页面池 pool**：每账号 2 个基础 slot + 按需扩容到 5 个（`BRIDGE_SLOT_BASE=2 MAX=5 IDLE_MIN=30`）
- **借页面模式**（`borrowPageLoose`）：文本 fetch 不锁 slot，单 page 可并发 5+ 请求
- **独占锁**（`pickSlot`）：画图/识图独占一个 slot，不抢占
- **sessionKey 粘性绑定**：sessionKey→slot 映射，同一 OpenWebUI 聊天绑同一 page
- **Cloudflared 看门狗**：bridge 内嵌 setInterval，每 30s curl `/health`，连续 2 次失败自动 restart cloudflared

---

## 📂 关键文件

| 路径 | 说明 |
|---|---|
| `c:\Users\li\Desktop\curosr\cs2\gemini-bridge\bridge.js` | 本体，~2300 行 |
| `c:\Users\li\Desktop\curosr\cs2\gemini-bridge\.env` | profile ID / PUBLIC_BASE / 池参数 |
| `c:\Users\li\Desktop\curosr\cs2\gemini-bridge\bridge.log` | stdout 日志（PowerShell RedirectStandardOutput）|
| `c:\Users\li\Desktop\curosr\cs2\gemini-bridge\bridge.err.log` | stderr（错误+警告）|
| `c:\cloudflared\cloudflared.exe` | CF Tunnel 客户端 |
| `c:\Users\li\.cloudflared\config.yml` | Tunnel 配置（127.0.0.1:8080 → gemini-bridge.tejiaapi.com）|
| `c:\Users\li\.cloudflared\<UUID>.json` | Tunnel 凭据 |

---

## 🚀 启动方式

**2026-04-25 起由 Windows Task Scheduler 接管。开机登录后自动起，崩了自动重启，cloudflared 由 bridge 内嵌 watchdog 兜底**。日常**只用这两条命令**：

```powershell
# 重启
Stop-ScheduledTask -TaskName GeminiBridge
Start-ScheduledTask -TaskName GeminiBridge

# 看日志
Get-Content C:\Users\li\Desktop\curosr\cs2\gemini-bridge\bridge.log -Tail 50 -Wait
```

强行清干净再起（用于 task 状态卡死、僵尸进程残留等极端情况）：

```powershell
Stop-ScheduledTask -TaskName GeminiBridge -ErrorAction SilentlyContinue
Get-CimInstance Win32_Process -Filter "Name='node.exe'" | Where-Object { $_.CommandLine -like '*bridge.js*' } | Stop-Process -Force
Get-CimInstance Win32_Process -Filter "Name='cloudflared.exe'" | Stop-Process -Force
Get-CimInstance Win32_Process -Filter "Name='cmd.exe'" | Where-Object { $_.CommandLine -like '*start.cmd*' } | Stop-Process -Force
Start-ScheduledTask -TaskName GeminiBridge
```

### Task 配置详情（万一被删了重建用）

| 字段 | 值 |
|---|---|
| TaskName | `GeminiBridge` |
| Action | `cmd.exe /c "C:\Users\li\Desktop\curosr\cs2\gemini-bridge\start.cmd"` |
| WorkingDirectory | `C:\Users\li\Desktop\curosr\cs2\gemini-bridge` |
| Trigger | AtLogOn 用户 `li` |
| Principal | Interactive logon, RunLevel=Limited |
| RestartCount | 5（每次失败间隔 1 分钟） |
| ExecutionTimeLimit | 0（永不杀） |
| AllowStartIfOnBatteries / DontStopIfGoingOnBatteries | true |

### `start.cmd` wrapper（**必须**经此重定向，否则 Task 拉起的 bridge stdout 进黑洞，watchdog 输出和子 cloudflared 都看不到）

```cmd
@echo off
cd /d "%~dp0"
echo === GeminiBridge task starting at %DATE% %TIME% === >> bridge.log
node bridge.js >> bridge.log 2>> bridge.err.log
echo === GeminiBridge task exited with code %ERRORLEVEL% at %DATE% %TIME% === >> bridge.log
```

### Bit 浏览器前置条件

bridge 跑起来需要 Bit 浏览器在用户会话里**已经在跑**（CDP 端口可达）。Bit 不在自动管理范畴，关机重启后用户得手动开 Bit 一次。Bit 自启动是另一个独立配置，跟 GeminiBridge task 解耦。

### 旧的手动启动方式（已废弃，留作参考）

```powershell
# 不要再用. 用上面 Stop/Start-ScheduledTask 替代.
# Start-Process -FilePath "node" -ArgumentList "bridge.js" -WorkingDirectory "C:\Users\li\Desktop\curosr\cs2\gemini-bridge" -RedirectStandardOutput "...\bridge.log" -RedirectStandardError "...\bridge.err.log" -WindowStyle Hidden
```

---

## ✅ 已跑通的全部功能

| 场景 | 路径 | 速度 | 状态 |
|---|---|---|---|
| **文本聊天** | `chatViaFetch(page, prompt)` | 5-10s | ✅ |
| **续聊 (全历史打包)** | `buildPromptFromMessages` + `chatViaFetch` | 5-10s | ✅ |
| **画图** | `chatImageViaUI` (UI 点"制作图片") | 15-20s | ✅ |
| **识图 / vision-in** ★ | 上传 + `chatViaFetch` + attachments | 25-30s | ✅ **2026-04-23 破墙** |
| **视频** | `chatViaFetch` + `pollVideoCompletion` | 3-5 min | ✅ **2026-04-23 新增** |
| **音频 (Lyria)** | 同视频路径 | 看账号权限 | ⚠️ 需 Advanced 订阅 |
| **侧栏管理** | `batchexecute` (aPya6c / GzXR5e / ew4CFb) | - | ✅ |
| **并发 (单 page N 路)** | `borrowPageLoose` + HTTP/2 多路复用 | - | ✅ |
| **账号弹性池** | BASE=2 常驻 / MAX=5 扩容 / IDLE=30min 回收 | - | ✅ |
| **元任务短路** (title/tags/follow-up) | `detectOpenWebUIMetaTask` + 空回复 stub | 1ms | ✅ |
| **图片代理绕 CORS** | CDP `Network.loadNetworkResource` | - | ✅ |
| **崩溃兜底** | `process.on('unhandledRejection')` + `uncaughtException` | - | ✅ |
| **Cloudflared 看门狗** | bridge 内嵌 setInterval 30s 自检 + 自救 | - | ✅ **2026-04-23 新增** |

---

## 🌐 HTTP 端点清单

### 业务端点
| 端点 | 方法 | 用途 |
|---|---|---|
| `/v1/chat/completions` | POST | OpenAI 兼容聊天（文本/画图/识图/视频全路由）|
| `/v1/models` | GET | 返回支持的模型列表 |
| `/images/:id` | GET | 图片代理（Gemini CDN → 用户，带 cookie 绕 CORS）|
| `/health` | GET | 健康检查（profiles/active/cached images）|
| `/pool` | GET | 账号池详细状态（每 slot busy/idle/URL）|

### Gemini 侧栏管理
| 端点 | 方法 | 用途 |
|---|---|---|
| `/gemini/convs?profileId=xxx` | GET | 扫 page 抽取所有 conv IDs（不用 RPC）|
| `/gemini/conv/delete` | POST | body `{convId, profileId}` 删单个 conv（rpcid GzXR5e）|
| `/gemini/cleanup-mine?confirm=yes&olderThanMin=60` | POST | 删 convMap 里超 60min 的绑定 |
| `/gemini/cleanup?confirm=yes&keep=5` | POST | 删侧栏对话（保留最新 N 条）|
| `/gemini/nuke-all?confirm=yes` | POST | ★ 核弹：清 MyActivity 全部 Gemini 历史（含训练数据）|
| `/gemini/video-probe/:convId` | GET | 诊断某 conv 视频是否生成完毕 |

### 诊断 / 开发调试
| 端点 | 用途 |
|---|---|
| `/scan-token/:profileId` | 扫页面找 `!BIG_TOKEN` 字符串（证伪 BIG_TOKEN 是动态生成的）|
| `/install-fetch-hook/:profileId` | 装 fetch 钩子捕获真实请求里的 token |
| `/stolen-tokens/:profileId` | 取偷到的 tokens |
| `/debug-ui/:profileId` | 扫页面按钮 aria-label 方便更新 selector |
| `/debug/:profileId` | 页面基础状态（URL/title/has SNlM0e/...）|

---

## 🔑 关键逆向知识

### StreamGenerate payload (69 字段, inner)
```js
inner[0] = [prompt, 0, null, attachments_array||null, null, null, 0]
  // attachments: [[[filePath, 1, null, mime], fileName], ...]
inner[1] = ['zh-CN']
inner[2] = [cid, rid, rcid, null×6, contToken]    // 续聊; 新对话全空
inner[3] = null                                    // ★ 不需要 BIG_TOKEN
inner[4] = sessionUuid
inner[6] = [1]
inner[10] = 1; inner[11] = 0
inner[17] = [[0]]
inner[18] = 0; inner[27] = 1
inner[30] = [4]                                    // ★ 工具启用 (多模态 / 画图 / 识图 / 视频)
inner[41] = [1]
inner[59] = sessionUuid
inner[61] = []
inner[68] = 2
// 其他 null
```

### 模型 hex IDs (HanaokaYuzu 常量)
```
gemini-2.5-flash:          56fdd199312815e2
gemini-2.5-pro:            9d8ca3786ebdfbea
gemini-2.5-thinking:       5bf011840784117a
gemini-2.5-pro-plus:       e6fa609c3fa255c0
gemini-2.5-thinking-plus:  e051ce1aa80aa576
```

通过 `x-goog-ext-525001261-jspb` header 带：
```js
[1, null, null, null, "<hex>", null, null, 0, [4], null, null, 2, null, null, 1, 1]
```

### 视频 URL 定位（2026-04-23 抓包）
- **真视频 URL** 在 `<video src="...">` 元素或 HTML 里
- 格式：`https://contribution.usercontent.google.com/download?c=<base64>&filename=video.mp4&opi=...`
- HTML 里 `&` 被转义 `&amp;`，读取后要 `.replace(/&amp;/g, '&')`

### batchexecute rpcids
| rpcid | 功能 | params |
|---|---|---|
| `aPya6c` | 列对话（但返空数组，扫 page 更稳）| `[]` |
| `GzXR5e` | 删对话 | `[cid_with_prefix]` |
| `ew4CFb` | 删 MyActivity 全部 Gemini 历史（核弹）| `[null,null,null,1,null,"zh-CN",bl,57]` |
| `ESY5D` | 读 bard_activity_enabled 设置 | `[["bard_activity_enabled"]]` |

---

## 🗂️ bridge.js 代码地图（~2300 行）

```
L1-50     依赖 + 配置 (BIT_API_URL / PROFILE_IDS / PORT / 池参数)
L52-140   downloadImageToFile / uploadImageSameOrigin (Phase 1+2 + 重试)
L150-230  convMap (sessionKey → {convId, cid, rid, rcid, profileId})
L240-360  Bit 客户端 + createSlot / spawnSlot / closeSlot / openProfile
L370-430  pickSlot (粘性绑定 + cap) / borrowPageLoose (不锁 slot)
L440-530  IMAGE_MODELS / detectImageIntent/Video/Audio + MODEL_HEX
L540-590  chatImageViaUI (UI 点"制作图片"卡)
L600-700  pollVideoCompletion (3-5min 轮询 + 进度日志) + extractVideoURLs/extractAudioURLs
L700-830  chatViaFetch ★ 统一文本/识图/视频的 fetch
L830-900  chatNewConvViaUI / chatInExistingConv (UI 路径, 兜底)
L900-990  chatNewConvViaFetch / chatWithToolsViaFetch / chatContinueViaFetch (legacy)
L1000-1200 chatViaPage ★ 主路由: vision-in → image UI → video/audio fetch+poll → text fetch → UI fallback
L1230-1350 parseGeminiResponse + extractCardContent + extractImagesRobust
L1450-1560 ImageProxy + registerImage + /images/:id (CDP loadNetworkResource)
L1600-1900 HTTP 端点 (health / pool / gemini/* / debug-*)
L2040-2100 cloudflared 看门狗
L2100-2260 主 chat handler (/v1/chat/completions)
L2260-2290 /v1/models + app.listen
```

---

## ❌ 已知限制 / 未搞定

### 1. 视频生成只有 3-5 分钟延迟
Gemini Veo 天生异步。bridge 已加轮询但这是**物理极限**。OpenWebUI 用户界面会转 3-5 分钟圈，体验上可以接受但不理想。

**潜在优化**：改流式 SSE，边轮询边发进度 → 用户看到"生成中 30% / 60% / done"。工作量 ~30min。

### 2. 音频 (Lyria) 未真测到 URL
路由能跑，但账号需要 Gemini Advanced 订阅才有 Lyria 权限。未见真实音频返回案例。

### 3. `/gemini/convs` RPC 模式返空
用户抓到 `aPya6c` 是对的 rpcid 但返 `[false, 0, []]`。切换到"**扫 page innerHTML 抽 c_xxx**"模式 workaround，能抓 34 条真 conv。

### 4. 旧 `chatContinueViaFetch` / `chatNewConvViaFetch` 没用了
代码保留但未被主路由调用。以后 cleanup 可删。

### 5. 数据卡片（天气/股票）提取粗糙
`extractCardContent` 用深度扫 + 黑名单过滤，准确性 70%。要更好需要对每种卡片写专项 extractor。当前用户觉得够用。

---

## 🔮 下一步规划（按优先级）

### P0 — 立刻能做
1. **多账号实装** 把 50-100 个 Bit profile ID 填进 `.env` `BIT_PROFILE_IDS`
2. **画图迁 fetch**（已证明 vision-in 能走 fetch，画图同理但需要 UI 激活模式，不一定能省）
3. **视频轮询改流式 SSE** 用户看实时进度
4. **账号健康检查** profile 挂了自动剔除 + 告警

### P1 — 运维稳定性
5. **Windows 服务化** Bit / cloudflared / bridge 三个进程开机自启 + 服务守护
6. **convMap 持久化** 到磁盘，bridge 重启不丢 session 绑定
7. **定时 cleanup cron**（每天 3 点自动清 cleanup-mine）
8. **关闭 Gemini Activity 记录** 每个 profile 一键操作（reverse myactivity 的 toggle API）

### P2 — 体验优化
9. **Gemini 风主题** OpenWebUI CSS 套一层，80% 视觉近似 Gemini 原生
10. **OCR 降级层** 纯文字截图先 OCR，跳过 vision-in 慢路径（1-3s vs 25-30s）
11. **PWA → Android APK** PWABuilder 一键出包
12. **用户侧品牌化** 改 manifest.json

### P3 — 观测 / 监控
13. **请求统计** `/stats` 每账号/模型/路径计数 + 成功率
14. **Grafana 仪表** `/metrics` Prometheus 格式
15. **Slot 健康心跳** 每 page 定期 ping Gemini，挂了自动剔除

### P4 — 成本 / 商业化
16. **API Key 鉴权** NewAPI 已做, bridge 自己也加一层
17. **速率限制** 每用户/账号 QPS 限
18. **Docker 化** 整条链路 compose 一键起

---

## 🛠️ 运维命令速查

```powershell
# 健康检查
curl http://127.0.0.1:8080/health
curl https://gemini-bridge.tejiaapi.com/health
curl http://127.0.0.1:8080/pool

# 查日志
Get-Content C:\Users\li\Desktop\curosr\cs2\gemini-bridge\bridge.log -Tail 30 -Wait
Get-Content C:\Users\li\Desktop\curosr\cs2\gemini-bridge\bridge.err.log -Tail 30

# 看进程
Get-Process node, cloudflared

# 重启
Get-CimInstance Win32_Process -Filter "Name='node.exe'" | Where-Object { $_.CommandLine -like '*bridge.js*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }
# (然后 Start-Process ...)

# 侧栏 dry-run 清理
curl -X POST "http://127.0.0.1:8080/gemini/cleanup?keep=5" -H 'Content-Type: application/json' -d '{}'

# 视频探测某 conv
curl "http://127.0.0.1:8080/gemini/video-probe/c_xxx"
```

---

## 🆘 常见问题排查

### OpenWebUI 返 `openai_error`
1. `curl http://127.0.0.1:8080/health` 本地通吗？否 → bridge 崩了，重启
2. `curl https://gemini-bridge.tejiaapi.com/health` 公网通吗？否 → cloudflared 挂了（看门狗 30s 内自救，或手动 `Stop-Process -Name cloudflared; Start-Process cloudflared.exe tunnel run gemini-bridge`）
3. bridge.err.log 看最近错误，若是 `ERR_SOCKS_CONNECTION_FAILED` → 用户 Bit profile 的代理断了（检查 Clash/V2Ray/Bit 自身代理配置）

### 图片识别不到（返错答或占位符）
- 看 bridge.log 有没有 `→ vision fetch with N attachment(s)` 日志
- 没 → 路由没进 vision 分支 → 检查请求 content 是否是 OpenAI vision 格式（`[{type:'text',...},{type:'image_url',...}]`）
- 有但 `error [13]` → CSRF 墙突然变严（罕见, 上次是误判 ）

### 视频生成"正在生成"但没结果
- 看 `[video-poll] poll #N` 日志有没有
- 没 → 路由可能去了 image UI 分支 (model 设为 image-preview 会触发)。改成选文本模型 (gemini-2.5-flash-web)
- 有但 5 分钟超时 → 账号没 Veo 权限 / Gemini 后端慢。用户去 Gemini Web 直接看那个 conv

### 并发卡
`curl http://127.0.0.1:8080/pool` 看每 slot busy 状态。如果文本请求也锁 slot → 意味着 borrowPageLoose 没生效，检查 `needsExclusive` 判断

---

## 🔗 相关文档

- **平台主 HANDOFF**: [`../../claudefandai/aizhenghe/HANDOFF.md`](../../claudefandai/aizhenghe/HANDOFF.md)
- **Memory**: `C:\Users\li\.claude\projects\c--Users-li-Desktop-curosr-cs2-claudefandai\memory\tejiaapi_platform.md`
- Bit 浏览器 API: `http://127.0.0.1:54345/doc`
- HanaokaYuzu/Gemini-API: https://github.com/HanaokaYuzu/Gemini-API（参考其 payload/constants，但他们的代码 vision 会 error 13）
- Playwright CDP: https://playwright.dev/docs/api/class-browsertype#browser-type-connect-over-cdp

---

## 🎖️ 2026-04-23 当日重大突破

1. **BIG_TOKEN 墙是假墙**  
   此前 HANDOFF 里写着"vision-in / 续聊 / 工具调用都要 `!BIG_TOKEN` 1700 字符 CSRF 签名才能过"。今天实测：用完整 69 字段 payload + `inner[30]=[4]` 工具标志，`inner[3]` 可以留 null 直接通过。所有"卡在 CSRF 的功能"全部解锁。

2. **Vision-in 从 0 到端到端完美运行**  
   3 色测试图 100% 正确识别（蓝左绿右红中）。响应 25-30s。

3. **视频生成 + 异步轮询**  
   识别 `video_gen_chip` 占位符，后台每 15s goto conv 扫真 URL（`contribution.usercontent.google.com/download?c=...&filename=video.mp4`），5 分钟内取回。

4. **MyActivity 核弹 `/gemini/nuke-all`**  
   一键清账号下所有 Gemini 历史（含训练数据），RPC `ew4CFb`，product_id 57。

5. **Cloudflared 看门狗**  
   bridge 内置自动重启 cloudflared（30s 轮询 + 2 次失败触发）。昨天 24h 长跑后 tunnel 挂的坑再也不用人工救。

6. **bridge 崩溃兜底**  
   `process.on('unhandledRejection' / 'uncaughtException')` 防止单个 page.evaluate 失败炸掉整个进程。

7. **统一 fetch 函数 `chatViaFetch`**  
   文本 / 识图 / 视频 / 音频共用一条代码路径（差别只在是否带 attachments 和 prompt 语义），代码量大减。

---

**如果下一个 Claude 能看到这行，HANDOFF 成功 ✅**
