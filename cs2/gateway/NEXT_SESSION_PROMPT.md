# 给下一个对话的接手 prompt

## 🚀 直接复制下面整段给新对话:

```
我在继续 tejiaapi.com AI 平台 + gemini-bridge 开发. 上一会话做了大量优化 (P0~P7), 全部生产已生效, 详见 3 份交接文档.

请按顺序读完整上下文:
1. memory 自动加载的 tejiaapi_platform.md (顶部 2026-04-27 v7 摘要)
2. c:\Users\li\Desktop\curosr\cs2\gateway\HANDOFF.md (顶部 v7 大段, 含完整改动 + 性能数据 + 部署方式)
3. c:\Users\li\Desktop\curosr\cs2\gemini-bridge\HANDOFF.md (顶部 v3 流式优化大段)

读完后告诉我"已读完, 当前架构清楚: ...", 简洁陈述即可, 不要复述细节.

然后直接开始下一项工作 (待办见下方).
```

## 🎯 上次会话核心成就

| 项 | 简述 | 状态 |
|---|---|---|
| **P0** gateway list_models 按 user 激活过滤 | 没买的平台 dropdown 不显示 | ✅ 生产生效 |
| **P1** 平台直连上游 | gemini → bridge 直连跳 newapi (-1.5s) | ✅ 生产生效 |
| **P2** admin "模型管理" tab + 套餐管理简化 | 47 模型按平台分组管理 | ✅ |
| **P3** Claude 平台 15 模型 enabled | 用户充值 claude 后 dropdown 真出现 | ✅ |
| **P4** TTS endpoint | 加了但 Gemini Web 不支持, 推 Web API | ⚠️ 探索 |
| **P5** gateway 性能优化 | HTTP/2 + httpx 全局复用 + TLS 预热 (-5s gateway 自身开销) | ✅ |
| **P6** bridge 真流式修复 | onDelta await + 12ms sleep + flush + gateway aiter_raw | ✅ |
| **P7** 多个 bug 修 | savePlatform/saveModel 双引号 / Chrome 自动填充 / modal backdrop / URL 校验 | ✅ |

**实测**: chat → gemini-2.5-flash 200 字回复 first_byte 763ms, 14 chunks 间隔 14-19ms (真渐进打字), 总 6-12s.
**gateway 自身开销 5183ms → 10ms** (HTTP/2 + TLS keep-alive 关键).

## 🔑 关键凭据 / URL (本地 cs2 文件夹 / VPS 已写入)

| 资源 | 值 |
|---|---|
| VPS | root@130.94.30.195 / Vpn@070809 |
| MySQL `chat` 库 | user=chat / pwd=cahttejiaapi |
| MySQL `aiapi` 库 (newapi) | user=root / pwd=2eaff668ccc5c05e |
| gateway trust token | oA78FKM-GviDeRnOoauaShRZNWnNkljpRUYK8KskPYA |
| newapi master key | sk-f8cWs4JllRv29tSkwjEsPttDyqjDYR5Qhynt0btLeuuh6k3G |
| **gateway admin** UI | https://admin.tejiaapi.com/static/admin.html (注意不是 api.tejiaapi.com — 那是 newapi!) |
| **bridge admin** UI | https://gemini-bridge.tejiaapi.com/admin/login (密码 asd123asd) |
| **bridge sk-key** | sk-bridge-a1ae434c57fa9f265debd700349af5da904eaa2711e7fc5c66c353b87fe18069 (admin 后台"自己用的", platforms.gemini.upstream_key 已配) |

## ⚠️ 待办 (按优先级)

### P0 (用户授权后立即做)
1. **rebuild gateway 镜像持久化** v7 改动
   - 当前: docker cp 进容器 + restart, 容器一旦 stop+rm 会丢全部 v7 改动
   - 命令: `cd /opt/gateway-tj && docker build -t gateway:p11-modelsfilter . && docker stop aizh-gateway && docker rm aizh-gateway && docker run -d --name aizh-gateway --restart unless-stopped --network aizhenghe-net -p 127.0.0.1:9000:9000 --env-file /opt/ai-platform/aizhenghe/.env.gateway gateway:p11-modelsfilter`
   - **沙盒之前挡了"重建生产容器", 用户单独授权后再做**

### P1 (建议下一会话讨论)
2. **OpenWebUI 关掉第 2、3 条多余外部连接** (用户操作 5 秒): 只留 `http://aizh-gateway:9000/v1`, 关 `https://gemini-bridge.tejiaapi.com/v1` 和 `https://api.tejiaapi.com/v1` (那两条绕过 gateway 鉴权 + 跟 gateway 模型重复)
3. **newapi 那边 gemini channel 5/6/8 全禁用** — 现在没流量了 (gemini 走 bridge 直连), 还偶尔报错污染日志
4. **bridge 部署到 VPS** 替代中国家用机 — 节省 1.5-2s, 但要换 headless Chromium 替代 Bit Browser, 易被 Google 识破封号 (trade-off 大, 谨慎)

### P2 (低优先)
5. **TTS endpoint** — 删掉 (Gemini Web 不支持) 或改成 OpenAI/ElevenLabs 反代
6. **bridge 加 syncModels 后端** — admin "🔄 从上游同步" 按钮当前只调 newapi, 应按 platform.upstream_url 分别拉对应上游
7. **OpenAI / Mistral / 其他平台接入** — 模式跟 gemini 一样: chat.platforms 加一行 + upstream_url + admin enable 模型

## 🛠️ 部署脚本模板 (本地 → VPS)

paramiko 模式 (跟现有 `_vps_*.py` 一致):
```python
import paramiko
ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect("130.94.30.195", username="root", password="Vpn@070809", timeout=30)
sftp = ssh.open_sftp()
sftp.put("c:/Users/li/Desktop/curosr/cs2/gateway/app/xxx.py",
         "/opt/gateway-tj/app/xxx.py")
sftp.close()
# 容器没 bind-mount, 必须 docker cp 进容器
ssh.exec_command("docker cp /opt/gateway-tj/app/xxx.py aizh-gateway:/app/app/xxx.py && docker restart aizh-gateway")
```

bridge (Windows 本地):
```powershell
Get-CimInstance Win32_Process -Filter "Name='node.exe'" | Where-Object { $_.CommandLine -like '*bridge.js*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }
Start-Sleep -Seconds 3
Start-ScheduledTask -TaskName GeminiBridge
```

## 📋 当次新建文件清单 (cs2/gateway/)

部署脚本 (`_vps_*.py` 系列):
- `_vps_deploy_2026-04-27_models_filter_and_upstream.py` — P0+P1 主部署
- `_vps_fix_2026-04-27_dockercp.py` — docker cp 救急
- `_vps_finish_2026-04-27_route_test.py` — gemini 直连验证
- `_vps_fix_2026-04-27_correct_key.py` — sk-bridge key 修正
- `_vps_deploy_2026-04-27_perf_optim.py` — P5 HTTP/2
- `_vps_benchmark_2026-04-27_after_perf.py` — 性能 benchmark
- `_vps_seed_2026-04-27_full_gemini_models.py` — gemini 11 模型
- `_vps_seed_2026-04-27_enable_claude.py` — claude 15 模型
- `_vps_deploy_2026-04-27_models_tab.py` — admin 模型 tab
- `_vps_redeploy_streaming_fix2.py` — P6 流式
- `_vps_test_2026-04-27_streaming.py`, `_vps_verify_streaming.py` — 流式时间分布验证
- `_vps_fix_grok_upstream.py` — grok 'admin' 脏数据清理
- 一些 `_diag_*.py` 诊断脚本

代码改动:
- `app/models.py` — Platform 加 upstream_url + upstream_key
- `app/services/upstream.py` (新) — 直连任意 OpenAI 兼容上游 + HTTP/2
- `app/services/newapi.py` — HTTP/2 + 全局 client
- `app/routers/proxy.py` — list_models 过滤 + _handle_completion 路由 + perf 日志 + aiter_raw
- `app/routers/admin.py` — Platform CRUD 含 upstream + URL 校验
- `app/routers/user_self.py` — `/user/activated-platforms` endpoint (前端 dropdown 过滤备用)
- `app/static/admin.html` — 模型管理 tab + 套餐简化 + bug 修
- `app/main.py` — TLS 预热 lifespan
- `migrations/2026-04-27_platforms_upstream.sql` — ALTER TABLE
- `DEPLOY_2026-04-27.md` — 部署清单

bridge 改动 (`cs2/gemini-bridge/bridge.js`):
- `/v1/audio/speech` endpoint (TTS, Gemini 不支持)
- `/__benchmark/gemini` endpoint (admin 鉴权后, baseline 测速)
- `streamingChatViaFetch` callback `await onDelta(delta)` 修复
- chat handler `onDelta` 块间 `setTimeout(12)` + `res.flush()`
- `__videoAccepted` 标记让"视频已发起"也计 1 次

## ⚡ 当次会话经验教训

1. **gateway 容器没 bind-mount** — 即使 SCP 改 host /opt/gateway-tj 没用, 必须 `docker cp` 进容器 + restart. 容器 stop+rm 就丢, 必须 rebuild 镜像才持久化.
2. **httpx streaming 每次 new client = TLS handshake 重做** = 1-3s 浪费 — v6 之前一直没人发现, 是性能 5s 黑洞
3. **savePlatform/saveModel 保存按钮失效** 是双引号嵌套, 之前编辑平台/模型从来没真正保存成功 (但因为没人发现就没暴露, 我修 P5 配 upstream_url 时才碰到)
4. **bridge 模拟流式块间不 sleep 不行**: TCP Nagle 把毫秒级 res.write 合并成一个包, 中间层 (gateway/cloudflare) 一次拿到全部 → UI 看起来一次性. 12ms sleep + await + flush 是关键
5. **Chrome 自动填充把"text input + password input"识别为登录表单** → 自动填上次某登录账号. 防御: `autocomplete="new-password"` + 动态 name
6. **api.tejiaapi.com ≠ gateway admin** — 是 newapi! gateway admin 在 admin.tejiaapi.com (不同子域名)

## 💡 给下个会话的友好提醒

- 改 gateway 后: SCP → docker cp → restart, 别忘 rebuild (沙盒挡 = 让用户授权)
- 改 bridge 后: Stop-ScheduledTask + Start-ScheduledTask
- 改 admin.html 后: 浏览器硬刷 Ctrl+Shift+R (静态文件别动 restart)
- Chrome 密码管理器 + admin 表单字段 = 容易冲突, 加防御
- gateway 各阶段时间看 `[perf]` 日志 (`docker logs aizh-gateway --since 1m | grep perf`)
- 流式调试用本地 Python httpx 测时间分布 (`_test_stream_chunks.py`)
