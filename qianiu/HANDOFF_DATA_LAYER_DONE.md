# 千牛 AI 客服 — 数据接口层完工交接(2026-04-29)

> 上一窗口结束。下一窗口看这一份就能接上。

## TL;DR

**入站 + 出站数据接口层完工**,AI 业务层(LLM 大脑)是下一步。
**Frida 路径在 9.97 + AlibabaProtect 升级后完全失效**,改用纯 UIA 方案,实证可用。

## 三件事新窗口必看

1. **看 memory**:`千牛 9.97 数据接口层` 那条索引,完整状态都在
2. **不要重做**:HANDOFF 第 5 节"弃案清单"里所有路径都试过失败,千万别再尝试
3. **下一步唯一任务**:AI 业务层(`ai_brain.py` + `qn_router.py` + `config.toml`)

## 核心架构(已完工部分)

```
[千牛 9.97 桌面客户端]
        ↓ 用户点开买家会话
[ChatView UIA tree(实时更新)]
        ↓
[qn_inbound_uia_poll.py] 500ms 轮询
        ↓ parse_messages:5 种 header 格式
        ↓ direction:in/out/system/recall
        ↓ classify:text/image/recall/system/product_card
        ↓ dedup:SHA1 hash → SQLite UNIQUE(mid)
        ↓
[SessionStore (qn_session.py)]    [out_queue (待 ai_brain 消费)]
        ↓                                ↓
   持久化 + 上下文检索            [ai_brain.py(待写)]
                                        ↓
                                 [qn_router.py(待写)]
                                        ↓
[qn_outbound_uia.py]
   ├─ ensure_chat_with(buyer)   aliim:sendmsg 切换 ChatView
   ├─ SetValue(input, text)      UIA 直接写输入框
   ├─ rate limit                 同买家≥10s,全店≤6/min
   ├─ SEND_LOCK                  全局串行
   ├─ Invoke(send button)        UIA QPushButton.Invoke
   └─ verify(input cleared)      千牛清空输入框 = 真发出
        ↓
[千牛 ChatView] → 阿里 IM 后端 → 买家收到
```

## 4 个必跑命令(数据层验收)

```powershell
cd c:\Users\li\Desktop\curosr\qianiu

# 验证依赖
pip install uiautomation psutil pywin32 pillow frida

# 1) 出站 dry-run
python tools\qn_outbound_uia.py --to tb9642709316 --msg "数据层验收 dry" --dry-run

# 2) 出站真发(替换为你买家号)
python tools\qn_outbound_uia.py --to tb9642709316 --msg "数据层验收 真发"

# 3) 入站编排
python tools\qn_inbound_orchestrator.py

# 4) 跟屁虫 UI(可选)
python tools\qn_sidebar.py
```

## 关键 AID 路径(千牛 UIA 控制)

```
输入框:  ...sendMsgWidget.chatInputArea.plainTextEdit  (TextRichEdit, ValuePattern)
发送按钮: ...sendMsgWidget.enterAreaKeyWidget.sendMsg   (QPushButton, InvokePattern)
截图按钮: ...leftToolBarWidget.screenshot
关闭按钮: ...enterAreaKeyWidget.closecon
```

ChatView class 实际是"接待中心"窗口,title 形如 `<buyer>:<nick>-接待中心`。
它**预加载 N 个交互过的买家完整对话**到 UIA 树,内容随用户在 WorkbenchView 列表里点谁更新。

## 5 种 Header 格式(全部支持)

```
A  <ts><nick>                  2026-4-28 22:53:41tb423108116229:乔峰     当前活跃聊天
B  <nick><ts>                  tb0548803202026-4-29 18:32:40           其他列表买家
C  <ts><店铺AI名>                2026-4-20 13:41:57AI省钱助手             店铺出站
D  <from> --> <to><ts>         tb9642709316 --> AI省钱助手2026-4-20...   方向标记
E  <from> --> <to>             (无 ts,跳过)
```

## 弃案清单(下次别再尝试)

- ❌ Frida hook libaccs+0x143f0(9.97 漂移)
- ❌ Frida hook wtnet+0x1ca00(args[4] 是路由 key 不是 LWP)
- ❌ Frida walker 找 cb_table(9.97 结构变)
- ❌ Frida Stalker(Frida 17 issue,totalCalls=0)
- ❌ Frida registerPushCb 0x2750(9.97 不走这 API)
- ❌ Frida internal_2ada0(是 CRT init helper)
- ❌ ACCSClient walk 后 hook aim 候选(0x56fd10 unable to intercept)
- ❌ LevelDB 直读(9.97 不缓存明文)
- ❌ UIA Click/Invoke 买家列表 TreeItem(CEF 不响应)
- ❌ aliim 协议 content/autosend(9.97 已砍)

## AlibabaProtect 9.97 升级后的硬事实

- 任何 frida.attach 4-5 秒内秒杀目标 PID(exit_code=0)
- 不是 hook 数问题,attach 行为本身被检测
- spawn 模式 ~12 秒后死,live attach ~4 秒后死
- 反 AP 对抗 out of scope,**Frida 路线整体放弃**

## 下一步(AI 业务层)— 6-8 小时工作量

### 必须做的(P0)

```
ai_brain.py
  ├─ Claude API 调用(claude-sonnet-4-6,memory 里有 model id)
  ├─ system prompt 拼装(店铺身份 + FAQ + 边界)
  ├─ recent_turns 上下文(SessionStore.recent_turns,k=20)
  └─ 输出 {action: 'reply|escalate|ignore', text: ...}

qn_router.py
  ├─ 关键词拦截(退款/投诉/纠纷/价格争议 → escalate,不调 AI)
  ├─ 速率限制(已在 qn_outbound_uia.py 实现)
  ├─ 多店铺路由(receiver_nick → shop config)
  └─ AI 暂停状态检查(SessionStore.session_state.ai_paused)

config.toml
  └─ 多店铺独立 prompt + KB + blacklist
```

### 集成 demo

```python
# 假设 ai_brain.py 写好了
from qn_inbound_orchestrator import InboundOrchestrator
from qn_outbound_uia import send_text
from ai_brain import generate_reply
import queue

q = queue.Queue()
orch = InboundOrchestrator(out_queue=q, default_shop="学位211")
orch.start()

while True:
    evt = q.get()                  # {shop, buyer, text, mid, ...}
    reply = generate_reply(evt)    # AI 决策
    if reply['action'] == 'reply':
        send_text(evt['buyer'], reply['text'])
    # else escalate / ignore
```

## 关键资产(已完成,不要重写)

| 文件 | 角色 | 状态 |
|---|---|---|
| `tools/qn_inbound_uia_poll.py` | 入站主 poller | ✅ 16/16 消息抽出 |
| `tools/qn_inbound_uia.py` | Toast 弹窗辅助 | ✅ |
| `tools/qn_inbound_orchestrator.py` | 入站编排 + 千牛监控 | ✅ |
| `tools/qn_outbound_uia.py` | 出站 UIA 直发 | ✅ SetValue 实证,Invoke 待真发实测 |
| `tools/qn_outbound.py` | 备用出站(aliim+SendInput) | ✅ 降级用 |
| `tools/qn_session.py` | SQLite store | ✅ UNIQUE(mid) 跨重启 dedup |
| `tools/qn_sidebar.py` | 跟屁虫 UI | ✅ 贴千牛左侧 |
| `tools/probe_runtime.js` | Frida 出站观察 | ⚠️ AP 杀前 5 秒可用 |
| `千牛客服插件/qianniu_engine_playwright.py` | mtop 拉历史 | ✅ 冷启动回填用 |

## 工作目录速览

- 项目根:`c:\Users\li\Desktop\curosr\qianiu\`
- 千牛安装:`D:\软件安装\千牛\AliWorkbench.exe` (主壳在根,9.97.00N 是版本子目录只放 DLL)
- 当前千牛版本:9.97.00N(自动升级,用户没主动升)
- DB:`data/qn_sessions.db`(自动创建)
- 旧 Frida 探针 + 反编译产物:`tools/out/`
- 用户老代码(部分复用):`千牛客服插件/`

## 用户偏好(memory feedback 已记)

- 中文沟通,Cursor 跑工具(Claude 沙箱限制)
- 不喜欢话太多,要直接给命令清单
- 反 RPA / UIA 主路径(但 UIA 已是唯一可行,所以已用,需要时声明清楚)
- 反 SQLCipher 解密路线
- 千牛重装/升级会改 PID,代码要自动检测

## 一句话给新窗口

**说"千牛"** → memory 自动加载 → 看本文件 → AI 业务层从 `ai_brain.py` 开始。
