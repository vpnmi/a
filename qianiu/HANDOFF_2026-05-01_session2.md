# 千牛 AI 客服 — 接手交接(2026-05-01 晚段 session 2)

**前置阅读:** `HANDOFF_2026-05-01.md`(本文件之前的进度,FastGPT 接入完成那次)

本 session 在 5-01 那次基础上,把 sidebar 改成**纯气泡驱动 AI 自动回复**,并打通完整管道。还修了一堆 UI / 交互 bug。

---

## ✅ 本次会话主要产出

### A. AI 自动回复完整闭环(主要工作)

```
千牛冒气泡 → PopupListener 解析 (nick, content)
           → enqueue 到 BuyerQueue(同 buyer 去重)
           → worker 单线程串行 dequeue
           → _handle_popup_pipeline:
                ├─ 气泡 nick 不在接待列表 → skip
                ├─ ai_enabled / ai_paused 检查
                ├─ 切对话(aliim 协议优先,UIA TreeItem fallback)
                ├─ scan_once(读 ChatView 历史进 store)
                ├─ buyers_pending_reply 判定要不要回
                ├─ qn_ai_brain.respond(send=True, skip_switch=True)
                │     → call FastGPT → 拿 reply
                │     → send_text(SetValue + Click + verify)
                │     → record_outbound
                └─ release queue 项
```

**气泡 = 唯一任务源**:不在气泡里的 buyer 不处理。

#### 关键文件

| 文件 | 作用 |
|---|---|
| `tools/qn_sidebar_qt/popup_listener.py` | 气泡监听 QThread,500ms→100ms 轮询桌面 |
| `tools/qn_sidebar_qt/app.py` | sidebar 主窗,集成 popup + queue + worker |
| `tools/qn_outbound_uia.py` | send_text + ensure_chat_with(aliim 优先) |
| `tools/qn_inbound_uia_poll.py` | ChatViewPoller(scan_once 复用) |
| `tools/qn_ai_brain.py` | respond pipeline,gather→LLM→send |

### B. 关键 bug 修复(每个都坑了用户半天)

| Bug | 文件 | 修法 |
|---|---|---|
| `QMessageBox` 没 import → 粘 cookie 报错 | tabs/orders.py | 加 import |
| `CONFIG_FILE` 相对路径 → CWD 不对时配置写丢 | config.py | 改成基于 `__file__` 的绝对路径 |
| sidebar 选错千牛主窗(选了"工作台" / "接待中心") | seller.py | 同卖家**优先接待中心** |
| sidebar 不跟随千牛 X 关闭(SW_HIDE) | winhook.py | 加 `EVENT_OBJECT_SHOW/HIDE` |
| sidebar z-order 不跟千牛 | winhook.py + app.py | 全局 `EVENT_SYSTEM_FOREGROUND` 主动 sync `SetWindowPos` |
| 中文昵称买家 inbound 全丢 | qn_inbound_uia_poll.py:detect_direction | fallback "out" → "in" |
| 中文昵称买家无法 send_text | qn_outbound_uia.py:ensure_chat_with | 加 UIA 点 TreeItem fallback |
| HEADER_RE_E:中文 nick + ts 不匹配 | qn_inbound_uia_poll.py | 加新正则 |
| send_text PostMessage VK_RETURN 误报"已发送" | qn_outbound_uia.py | 改 `btn.Click(simulateMove=False)` |
| `chatview_active_buyer` 读主窗 title 拿到店名 | qn_outbound_uia.py | 改读 `titleWidget.titlename` TextControl |
| 速率限制 10s/同 buyer + 6/min/全店 太严 | qn_outbound_uia.py | 调 3s + 30/min |
| `SEND_LOCK` 普通 Lock → respond 内部 send_text 重入死锁 | qn_outbound_uia.py | 改 `threading.RLock()` |
| FastGPT 测试连接 / ping 被 Cloudflare 1010 拦 | dialogs/provider.py + tabs/knowledge.py + qn_ai_brain.py | 全加 `User-Agent: qn-sidebar/1.0` |

### C. per-shop AI Provider 绑定

之前 `ai_active` 是全局唯一 → 多店共享同一个 FastGPT App。改成 **per-shop**:

| 文件 | 改动 |
|---|---|
| `tools/qn_sidebar_qt/config.py` | 新增 `get_active_provider_for_shop(shop)` / `set_shop_provider(shop, name)` |
| `tools/qn_ai_brain.py` | `call_active_provider(messages, shop=...)` 用 per-shop resolve |
| `tools/qn_sidebar_qt/tabs/settings.py` | 加"本店使用 ▾"下拉 |
| `tools/qn_sidebar_qt/tabs/knowledge.py` | provider_summary 显示是"绑定" 还是"跟随全局" |

### D. FastGPT KB tab 改公网

`tools/qn_sidebar_qt/tabs/knowledge.py`:
- `FASTGPT_BASE = "https://kf.tejiaapi.com"`(原 localhost:3300)
- 直达 URL 模式:`/app/detail?appId=<id>&currentTab=publish`(直跳 API key 管理)

### E. UI 性能优化

| 优化 | 节省 |
|---|---|
| `find_input_and_send` 模块级 cache + 1 次 walk 找两个 aid | 6.7s → 2ms(命中后) |
| `chatview_active_buyer` cache titlename 节点 | 1.7s → 5ms |
| `_click_buyer_in_list` fast-path:已是 target 不切 | 3s → 0s |
| `find_by_aid_suffix` 加 `max_depth=12` | titlename walk 3s → 2.3s |
| send_text 删回读校验 + verify 100ms→30ms 轮询 | ~150ms |
| SetFocus 后 sleep 0.05s 删除 | 0.05s |
| `skip_switch=True` 跳过 send_text 内部重复切对话 | ~2s |
| popup 轮询 500ms → 100ms | 平均探测延迟 50ms |
| sidebar 启动 warmup 预热 titlename + input/btn + buyer 列表 cache | 首次气泡触发省 ~10s |

---

## 🚦 当前状态

```
单 buyer pipeline 总耗时(同步同一 buyer 第二次起):
  切对话 (aliim 优先)   ~0.5-3s     # 改名 buyer 走 UIA fallback ~5-7s
  scan_once             ~3.5s       # 🔴 UIA walk 1078 节点物理瓶颈
  LLM                   ~2-3s       # 🔴 DeepSeek 网络 + 推理
  send_text:
    ensure_chat[skip]   0s          # skip_switch
    find_input_btn      ~0.0s       # 缓存命中
    setvalue            ~0.5s       # Qt 内部异步
    click               ~0.1s
    verify              ~0.1s
  ─────────────
  总                   ~6-10s
```

**已通**(实测自动接管成功):
- 学位211 / 定义新局势 / 刘洁茹55 / tb191323453 等 buyer
- 完整对话历史在 `data/qn_sessions.db`(SessionStore)累积
- LLM 用 store 历史 + 最新 inbound 调 FastGPT

---

## ⚠️ 已知坑 / Pending

### 🔴 紧迫
1. **FastGPT root 默认密码仍是 `1234`**,公网 https://kf.tejiaapi.com 暴露,扫一次就进。**新窗口必须立刻提醒 user 改密码**。
2. **chat 历史泄露的 API key** 也该 rotate(DeepSeek / SiliconFlow / FastGPT App key)。

### 🟡 行为问题
3. **气泡 UIA 不暴露消息内容**(千牛 9.97 canvas 渲染 → UIA tree 看不到)。所以"用气泡 content 直接调 LLM 跳过 scan_once"那条快路径**实际不通**,必走 fallback scan_once 3s。除非千牛改 UI 或 RE 出反向遍历方案。
4. **改名 buyer aliim 协议失败**(用户改了千牛 nick,淘宝服务器索引未同步)。例如"定义新局势"老 nick 是"刘洁茹55",aliim 用新 nick 唤不起 → fallback UIA TreeItem 切。
5. **chatview_active_buyer cache 切对话后可能 stale**(titlename TextControl 引用稳定,但 .Name 有时仍返回旧值,需要 invalidate 重 walk)。当前在 ensure_chat_with aliim 路径已 invalidate。
6. **AI 偶尔返回 `[ACTION:invite_order:item=claude-pro,sku=月卡]`** 但 `claude-pro` 不是 int item_id → ValueError。当前只 log,不影响发送。要么 prompt 加约束(item 必须数字 ID),要么禁用 invite_order action,要么给 AI 喂商品 ID 表。

### 🟢 物理瓶颈(无解)
7. UIA walk 1078 节点每个 IPC ~3-4ms = ~3.5s,Windows COM IPC 物理速度。
8. LLM 2.5s 是 DeepSeek 推理 + Cloudflare tunnel 网络延迟。

---

## 🔑 重要架构决策

### 气泡 = 唯一任务源
- **不做** sweep 接待列表(违反 user 哲学)
- **不做** 启动 catchup 处理 store 积压(没气泡的 buyer 不碰)
- 显式 buyer 队列 + 单 worker 串行,同 buyer 去重

### 切对话靠 aliim 协议(快路径)
- `aliim:sendmsg?touid=cntaobao<nick>&siteid=cntaobao` → `webbrowser.open` / `subprocess Popen wwcmd`
- ~1s 切对话(vs UIA 点 TreeItem 3-7s)
- **改名 buyer 失败** → fallback UIA 点 TreeItem
- verify 用 `chatview_active_buyer` 读 titlename TextControl

### 发消息靠 UIA SetValue + button.Click()
- **不用 PostMessage VK_RETURN**(实测 9.97 有时输入框被清空但消息没真发,verify 误报)
- **不用 pyautogui Ctrl+V + Enter**(抢焦点 + 剪贴板冲突)
- `inp.SetFocus()` + `btn.Click(simulateMove=False, waitTime=0)` → 千牛业务层无歧义触发

---

## 📁 项目布局

```
c:/Users/li/Desktop/curosr/qianiu/
├── HANDOFF_2026-04-30.md            # 数据层基础
├── HANDOFF_2026-05-01.md            # FastGPT 接入完成
├── HANDOFF_2026-05-01_session2.md   # ← 本文件
├── tools/
│   ├── qn_sidebar.py                  # 入口 shim
│   ├── qn_sidebar_qt/
│   │   ├── app.py                     # ⭐ Sidebar 主类
│   │   ├── popup_listener.py          # ⭐ 气泡监听 + 解析
│   │   ├── config.py                  # cfg(per-shop provider 等)
│   │   ├── follow.py / winhook.py     # 跟随千牛 + z-order
│   │   ├── seller.py                  # 千牛主窗枚举(优先接待中心)
│   │   ├── tabs/
│   │   │   ├── pending.py             # 待回复 tab
│   │   │   ├── orders.py              # 订单 tab(粘 cookie)
│   │   │   ├── knowledge.py           # FastGPT 跳转
│   │   │   └── settings.py            # AI Provider + per-shop 绑定
│   │   ├── auto_reply.py              # 旧 AutoReplyWorker(已不启动)
│   │   ├── reception_scanner.py       # 旧 sweep(已不启动)
│   │   └── dialogs/provider.py        # AI Provider 编辑 + 测试连接
│   ├── qn_outbound_uia.py             # ⭐ send_text + ensure_chat_with
│   ├── qn_inbound_uia_poll.py         # ChatViewPoller(scan_once)
│   ├── qn_inbound_orchestrator.py     # 旧 InboundOrchestrator(已不启动)
│   ├── qn_ai_brain.py                 # ⭐ respond pipeline
│   ├── qn_session.py                  # SessionStore SQLite
│   └── qn_buyer_map.py                # tb_id ↔ nick 映射
└── data/
    ├── qn_sidebar_qt.json             # sidebar config(providers + per-shop)
    └── qn_sessions.db                 # 对话历史 + outbound 记录
```

---

## 🚀 接手第一件事

```bash
cd c:/Users/li/Desktop/curosr/qianiu
python tools/qn_sidebar.py
```

观察 console 启动:
```
[sidebar] 任务队列 worker 已启(气泡=任务源)
[sidebar] popup listener 已启动(shop=...)
[popup] 气泡监听启动(shop=...)
[warmup] titlename=Xs input/btn=Xs buyer列表=Xs buyers=N
```

让买家发消息,完整 trace 长这样:
```
[popup] 🔔 nick='学位211' tb_id='' content=''
[queue] +'学位211' 入队(当前队列长度=1)
[pipe:学位211] original_buyer='...'
[pipe:学位211] 等 SEND_LOCK... → 得 SEND_LOCK (0.0s)
[pipe:学位211] 气泡无 content,fallback 切对话+scan_once
[pipe:学位211] 切对话 OK (~3s)
[pipe:学位211] scan_once OK (~3.5s)
[pipe:学位211] 调 AI: msg='...'
[respond:学位211] gather=0.01s LLM=2.5s reply_len=N
[send:学位211] rate_limit_wait=0.00s
[send:学位211] ensure_chat[skip]=0.00s
[send:学位211] find_input_btn=0.00s
[send:学位211] setvalue=0.5s
[send:学位211] click_or_post[Click]=0.1s
[send:学位211] verify=0.1s
[ok] 已发送(via Click)  buyer=学位211 ...
[respond:学位211] send_text=0.7s ok=True
[pipe:学位211] respond 结束 (~7s) sent=True
[queue] -'学位211' 处理完(剩余 0)
```

**新窗口对接 user 第一句**:
> "看 5-01 session2 HANDOFF。气泡驱动 AI 自动回复已通,单条 6-10s。还有什么要做?
>  ⚠️ 顺便,FastGPT root 密码改了吗?默认 1234 公网暴露。"

---

## 性能优化 backlog(可选)

如果 user 还嫌慢,以下方向可挖:
1. **scan_once 反向 walk** — 只取 ChatView 末端最新 1-3 条消息(0.1s)。代价:需要 RE 千牛 ChatView UIA tree 找稳定的"消息容器"节点 + GetLastChildControl 反向遍历。1-2 小时调试。
2. **维护 buyer_map 新旧 nick 映射** — 改名 buyer 走 aliim 用旧 nick(快)。需要从 SAZ 抓包或 mtop 接口反查 tb_id。
3. **LLM stream 边收边发** — DeepSeek 支持 stream,完成第一句话立即 send_text。FastGPT 透传需要确认 OpenAI 兼容 stream 格式。
4. **system prompt 精简** — 减少 token 数 → DeepSeek 推理快。要 user 在 FastGPT 网页改。

---

## 📊 业务侧未完成(超出本次会话)

- 自动发货闭环(`qn_redeem.py` + `qn_shipper.py`):卡在 user 没回 Q1/Q2/Q3
- AI 触发 invite_order 的 item_id 给的是商品名而非 ID:需要喂真商品 ID 表给 AI
- 多店切换:已支持 per-shop provider,实测从玉店 work,新店没测

详见 `HANDOFF_2026-05-01.md` 的 P2/P3 部分。
