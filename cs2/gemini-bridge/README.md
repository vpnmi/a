# gemini-bridge

把 Bit 浏览器里真登录的 Gemini 账号（浏览器 cookie+指纹+TLS 全真）暴露成 **OpenAI 兼容 HTTP API**。文本对话 + 画图全通。

## 架构

```
OpenAI SDK/客户端 → http://127.0.0.1:8080 (本 bridge)
                     ├── 文本模型 → page.evaluate fetch() 走浏览器会话
                     └── 画图模型 → Playwright UI 自动化 ("工具→制作图片") + CDP 抓响应
                       → Bit Browser API (127.0.0.1:54345) 启动 profile
                       → Playwright CDP 附到真浏览器
                       → gemini.google.com (真 session 真指纹)
```

## 环境要求

- Node.js 18+ (已验证 24.14)
- Bit 浏览器 (开 API, 默认 54345 端口)
- 至少一个登录好 Gemini 的 profile

## 启动

```bash
npm install
cp .env.example .env
# 编辑 .env, 填入你的 BIT_PROFILE_IDS (逗号分隔多个)
node bridge.js
```

## 接口

- `POST /v1/chat/completions` - OpenAI 兼容, 支持 `gemini-2.5-flash`, `gemini-2.5-flash-image-preview` 等
- `GET /images/:id` - 图片代理 (真图自动从 Gemini 拉, 带 cookie 绕 CORS)
- `GET /v1/models` - 列模型
- `GET /health` - 健康
- `GET /debug/:profileId` - 诊断页面状态
- `GET /debug-ui/:profileId` - 扫描按钮 (找选择器用)

## 暴露到公网 (Cloudflare Tunnel)

### 装 cloudflared (Windows)

方法 1: 下载 exe (不用装, 一个文件)
```bash
# 下载到 C:\cloudflared\cloudflared.exe
# URL: https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-windows-amd64.exe
```

方法 2: winget
```powershell
winget install --id Cloudflare.cloudflared
```

### 配置 tunnel

```powershell
# 1. 登录 CF (浏览器会弹授权)
cloudflared tunnel login

# 2. 建隧道 (会生成 credentials json)
cloudflared tunnel create gemini-bridge

# 3. 绑域名 (替换成你的 CF 管理的域名)
cloudflared tunnel route dns gemini-bridge gemini-bridge.tejiaapi.com

# 4. 写配置 %USERPROFILE%\.cloudflared\config.yml
```

`config.yml` 内容:
```yaml
tunnel: <上一步 create 返回的 UUID>
credentials-file: C:\Users\li\.cloudflared\<UUID>.json

ingress:
  - hostname: gemini-bridge.tejiaapi.com
    service: http://127.0.0.1:8080
  - service: http_status:404
```

启动:
```powershell
cloudflared tunnel --config %USERPROFILE%\.cloudflared\config.yml run gemini-bridge
```

### 装成 Windows 服务 (开机自启)

```powershell
# 管理员 PowerShell
cloudflared.exe --config %USERPROFILE%\.cloudflared\config.yml service install
```

### bridge.js 改 PUBLIC_BASE

```env
# .env
PUBLIC_BASE=https://gemini-bridge.tejiaapi.com
```
改完重启 node bridge.js, 后续画图的 markdown URL 就直接用公网域名, OpenWebUI 任何地方打开都能渲染。

## 服务器 New API 接入

在 `api.tejiaapi.com/console/channel` 新建渠道:
- 类型: OpenAI
- Base URL: `https://gemini-bridge.tejiaapi.com`
- Key: 随便填, bridge 不校验 (或者后期加 token)
- 模型列表: `gemini-2.5-flash,gemini-2.0-flash,gemini-2.5-flash-image-preview,...`

保存 → 测试 → 成功。

## 已验证

- [x] 文本聊天 (gemini-2.5-flash) 响应正常, 无 token 过期
- [x] 画图 (gemini-2.5-flash-image-preview) UI 自动化触发 + 真图下载 242KB PNG
- [x] 同一个浏览器 session, cookie 永不变旧 (浏览器自己续)
- [x] Playwright context.request 拉 Google CDN 图, 带 cookie 绕 CORS, 成功

## TODO

- [ ] 多 profile 负载均衡 + 健康检查 (活号优先)
- [ ] headless 模式稳定性验证 (现用 HEADLESS=false 调试)
- [ ] 画图生成进度 SSE (当前非流式一次性返回)
- [ ] Bearer token 认证 (暴露公网时防滥用)
- [ ] 图缓存落磁盘 (当前 Map 内存, 重启丢)
