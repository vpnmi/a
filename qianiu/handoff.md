# 📦 千牛 AI 客服 RE — 项目交接文档

## 1. 目标与硬约束

| 项 | 内容 |
|---|---|
| 业务目标 | 自建千牛 AI 客服(无官方 API 资质),自动接待客户消息 |
| 千牛版本 | 9.96.00N(install: `D:\软件安装\千牛\9.96.00N\`) |
| 数据目录 | `%APPDATA%\aliwangwangData\` |
| 工程目录 | `c:\Users\li\Desktop\curosr\qianiu\` |
| 平台 | Windows 11,Frida 17.9.1,Python 3.11 |
| 硬约束 | Cursor 跑工具(沙箱拦 Claude 直跑),AlibabaProtect 会杀千牛 |

## 2. 架构(已 RE 出来)

```
[千牛 9.96]
├── AliWorkbench.exe (Qt 5.15 主壳)
│   ├── aim.dll  (alibaba::ark IM 核心,7MB)
│   ├── libaccs.dll  (ACCS 协议层,274KB)
│   ├── MessageSDKBiz.dll (IM 业务调度)
│   ├── MessageSDKModel.dll (DB 执行层,import sqlite3)
│   ├── wtnet.dll  (Tnet 网络栈,含 slightssl TLS)
│   ├── windmill.dll  (阿里小程序框架)
│   └── libcef.dll  (CEF 200MB,部分 UI 用)
└── AlibabaProtect.exe  (反 hook 守护进程)
```

数据流:

```
[发送] aim.dll → libaccs::sendRequest → wtnet::NAL_session_SendFrame
       → slightssl 加密 → ws2_32::send → fd=7512 (TLS 1.2 0x17 0x0303)

[接收] fd=7512 → ws2_32::recv → wtnet 内部 (slightssl 解密)
       → wtnet callback (向上回调) → libaccs::registerPushCb 注册的 cb
       → aim.dll 处理 (在 std::map<serviceId, MessageReceiveCallback*>)
       → MessageSDKBiz → UI 渲染 (Chrome_RenderWidgetHostHWND)
```

## 3. 全链路打通(2026-04-29 v40 闭环)

| 数据 | 工具 | 状态 |
|---|---|---|
| 出站消息正文 | `probe_accs_deep_v2.js`(hook `libaccs+0x38a0` sendRequest) | ✅ LWP body 2KB,含 receiver_nick / sender_nick / mid / 路径 / 正文 |
| 客户输入指示(typing) | 同上 | ✅ `/r/Typing/send` 抓到 |
| 已读回执 | 同上 | ✅ `/r/MessageStatus/read` |
| **入站消息正文** | `probe_v40_pushhandler.js`(hook `libaccs+0x143f0`) | ✅ **arg5 是 LWP 入站帧**——含 receiver_nick / sender_nick / mid / @cntaobao / accs-impaas / 正文 marker |

### 入站咽喉链路(实证)

```
socket recv (wtnet)
    ↓ slightssl decrypt
wtnet+0x1ca00 (LAB_1aeb event dispatcher) — v39 fire 120 次,recv Δ=51
    ↓ session_ctx → +0x1a8 → cb_table[5]
libaccs+0x143f0 (上层 push handler) — v40 fire 108 次,accs_hits=108,marker_hits=3
    ↓ arg5
LWP 文本帧(入站消息明文)
```

### 关键 hook 点(production 用)

| 方向 | hook 点 | 入参拿什么 |
|---|---|---|
| **出站** | `libaccs+0x38a0` sendRequest | `args[1]` = ARequest*,`+0x8` 是 LWP 文本 |
| **入站** | `libaccs+0x143f0` push handler | `args[5]` = LWP 入站帧字节(直接含正文) |

## 4. 已尝试失败的入站路径(避免重复踩坑)

| 方法 | 失败原因 |
|---|---|
| SQLCipher DB 解密 | 9.96 消息不持久化本地(fs_monitor 5min 0 写入) |
| aim.dll RTTI string-xref(`AIMMsgServiceImpl::OnReceived` 等) | release build 字符串无 LEA/MOV/IMM64 xref(13 候选 0 命中) |
| ACCSClient 单例 0x800 内存扫 | 全是 syncsdkbiz/AppBiz 噪声(send completion / 心跳),不是 recv cb |
| libaccs.dll RW 段扫 callback ptr | 0 cross-module 指针(扫错对象,callback 不在 libaccs 全局) |
| libaccs Print log filter "recv/onMsg/push" | 0 命中(libaccs 内部不 log recv,只 send) |
| aim.dll logger 候选 hook | 全 0 fire |
| SChannel `DecryptMessage` hook | 0 命中(千牛不用 Windows TLS) |
| `ws2_32!recv` 直接看 | 数据是 `170303xxxx` TLS 密文 |
| wtnet.dll 标准 `SSL_*` exports | strings 在但符号 stripped(SSL_read etc 不导出) |
| `NAL_session_SendFrame` 全 args dump | a5=heap ptr 但是 ciphertext(a7=libaccs+0x5f2c 之前误判为 hash helper,2026-04-28 已推翻 — 见下文 P0) |
| Frida Stalker(post-recv 流) | Stalker.parse/onReceive Frida 17 API 不工作(traces=4 但 unique-fns=0) |
| `libaccs+0x5f2c` hook | 稳定可 hook **不崩**(round 17 归因撤销),但**不是 dispatcher**——v18 prologue 反查实证它是热点数学 helper(`mov rax, 0x431bde82d7b634db; imul; sar 18` = 64 位除法 reciprocal;`imul ×0xf4240` = ns→ms)。a4 是 saved RIP 不是函数指针,不能直接 hook a4 RVA(那是中段指令,patch 即崩)。**这条整路放弃** |
| 直接 hook v18 a4 桶里的 RVA(0xbe91/0xbedc/0xbf2a/0xbfcb 等) | prologue 反查全是中段指令(`mov rcx,[rsp+0x50]` / `cmp rbp,rax` 等),不是函数入口。0xbe..0xbf 簇 recv-skew 1.5x 是因为入站路径在某层用了更多次时间戳计算,**不是入站咽喉本身** |

## 5. 没真正试过 / 最有希望 的入站方向(留给下一窗口攻)

### 🎯 P0(2026-04-28 实测中):libaccs+0x5f2c dispatcher 吃透 ⭐⭐ 当前主路线

v17 探针实证 — round 17 对该地址的"AlibabaProtect 杀"归因错了,这个地址是稳定且高价值的 callback dispatcher。

**已知事实:**
- 9.3 Hz 持续触发(`a7-hits=278` / 30s)
- 入参形态稳定:`a0=0`、`a2=0x83`(常数)、`a3=0x7ffeb000`(固定页指针)、`a4` 在 libaccs 内不同代码地址间切换
- `a4` 切换 = **dispatcher 模式**,a4 是下一跳处理函数
- `a3` 固定页 = 共享状态/缓冲区(可能持有解密后明文)

**下一步 v18 任务清单:**
1. **a4 函数指针频次分布** — 分桶统计 30s 内出现的所有 a4 唯一值,每个桶记录命中次数 + 模块内 RVA
2. **a3 页 dump** — 每次回调 dump a3 指向页前 256B,寻找 LWP / 入站消息特征字节
3. **打标实验** — 用户做受控动作(发"recon-ABC123"、收客户消息、心跳间隙),反向标定 a4 桶 + a3 内容映射到事件类型
4. 拿到入站桶后,加 narrow filter 把出站/心跳过滤掉,只 dump 入站事件 → 直接接 watcher

### 🎯 优先级 1:扫 wtnet.dll 的 RW 段找 callback

之前扫了 libaccs.dll 的 RW(0 命中),没扫 wtnet.dll 的。callback 大概率在 wtnet 全局变量里(因为 `NAL_session_Create` 注册的 cb 由 wtnet 持有)。

```js
// 关键代码骨架
const wtnet = Process.findModuleByName('wtnet.dll');
const ranges = wtnet.enumerateRanges('rw-');
// 扫每个 8 字节对齐位置,找指向 aim.dll/libaccs.dll 的函数指针
// 找到后 hook 这些指针,看哪个 fire 在客户消息到达时
```

### 🎯 优先级 2:Frida -f spawn 模式 + hook NAL_session_Create

attach 时机问题。每次都是 late attach,session 已 created,callback 已注册。改用 spawn 模式从启动 hook `NAL_session_Create`,抓注册时刻的 callback ptr。

```bash
# 杀千牛后
frida -f "D:\软件安装\千牛\AliWorkbench.exe" -l hook_create.js
# hook_create.js:hook NAL_session_Create,onEnter 时把 args 中的函数指针都扫一遍
```

但 9.93 round 试过,千牛 launcher 复杂(launcher 启动 worker 进程),`-f` 失败。需要用 `enableSpawnGating` + `child-added` 事件跟到 worker。

### 🎯 优先级 3:mitmproxy + slightssl cert pinning 绕过 ⭐ 推荐

**最干净后台路径。**

1. 装 mitmproxy + 自签 CA 到系统受信
2. Hook `NAL_set_slightssl_get_publicKey_cb`(是 wtnet 的导出,RVA `0x1ccb`)— 这是 slightssl 公钥 pinning 注册函数,我们让它返回我们的公钥
3. 系统代理指向 mitmproxy → 拿到 ACCS 全部明文流量

### 🎯 优先级 4:wtnet.dll 内部 OpenSSL 字节模式扫描

wtnet 是 OpenSSL 派生(strings 里 `SSL_read`/`write`/`connect`/`new` 都有)。OpenSSL `SSL_read` 函数有相对稳定的开头字节模式。可以用 IDA / Ghidra 静态找,或 Frida `Memory.scanSync` 扫特征字节。

### 🎯 优先级 5:aim.dll MessageReceiveCallback vtable 扫

RTTI 字符串 string-xref 失败,但 vtable 物理结构还在。`MessageReceiveCallback` 是 polymorphic 类,vtable 在 `.rdata` 段。

- 扫 aim.dll `.rdata` 找 vtable 模式(连续 8 字节函数指针指向 `.text`)
- 第一个 vtable slot = first virtual method
- 千牛的 `MessageReceiveCallback` vtable 第 0 项就是 `onMessage(serviceId, data, len)`
- 难点:识别哪个 vtable 是 `MessageReceiveCallback`(没 RTTI 名字 xref)

## 6. 已写好的工具清单(`c:\Users\li\Desktop\curosr\qianiu\tools\`)

**发送侧(已 work,可继续用作生产):**

- `probe_accs_deep_v2.js` — sendRequest 2KB body dump
- `find_im_pid.ps1` — 找 IM 业务 PID

**入站尝试(全部失败,留作参考):**

- `probe_v6_all_exports.js` — libaccs 全部 19 导出 hook
- `probe_v9_aim_handlers.js` — aim.dll 接收类导出 filter
- `probe_v10_tls_decrypt.js` — SChannel hook(确认千牛不用)
- `probe_v11_socket.js` — `ws2_32!recv`(确认是密文)
- `probe_v12_find_tls.js` — TLS 库识别(找到 wtnet.dll = OpenSSL 派生)
- `probe_v13_stalker.js` — Frida Stalker(API 不 work)
- `probe_v14_nal_all.js` — wtnet 全 31 导出
- `probe_v15_nal_session.js` — NALSession 扫(找到 a7 callback,误判)
- `probe_v16_a7_callback.js` — hook `libaccs+0x5f2c`(被 AlibabaProtect 杀)

**RPA 路(用户拒绝):**

- `qn_chat_watcher.py`,`popup_listener.py`,`reply_sender.py` — UIA 路(注释掉的 fallback)

## 7. 关键参数(立即可用)

```
libaccs.dll RVA:
  init               0x1cc0
  getClient          0x2620
  registerPushCb     0x2750
  bindApp            0x2b40
  registerConnectCb  0x2af0
  bindUser           0x2e40
  sendRequest        0x38a0    ← 已 hook,出站完整

wtnet.dll RVA(31 个 NAL_*):
  NAL_init_Tnet                          0x12f8
  NAL_session_Create                     0x1398   ← 优先级 2 入口
  NAL_session_SendFrame                  0x1113
  NAL_session_SendData                   0x12e9
  NAL_session_SubmitRequest              0x1bc7
  NAL_set_slightssl_get_publicKey_cb     0x1ccb   ← 优先级 3 入口

ACCS 协议:
  socket fd=7512 (TLS 1.2 app data 17 03 03)
  服务名: "accs-impaas"
  常见 LWP 路径:
    /r/MessageSend/sendByReceiverScope (店铺发消息)
    /r/Typing/send (typing)
    /r/MessageStatus/read (已读)
    /! (心跳)

ARequest 字段(从 sendRequest hook 已知):
  field@+0x0  → "accs-impaas"
  field@+0x8  → LWP 协议头 + body (★ 出站正文在这)
  field@+0x38 → tcp routing
  field@+0x48 → __AccountType + 主账号 ID
  field@+0x60 → server-timestamp + mid
```

## 8. AlibabaProtect 风险记录

- hook 数量 < 5 时通常安全
- hook 数量 > 8 累计触发,会杀千牛进程
- 不要 hook kernel32 / ws2_32 大面积函数(round 10 崩过)
- 不要 hook `libaccs+0x5f2c` 这种 inline helper(round 17 崩)
- Stalker 长时间跟踪也会触发
- schannel/wtnet 的 hook 通常安全

## 9. 给下一个窗口的 prompt 模板

```
我在做千牛 9.96 AI 客服 RE,出站已完整(libaccs::sendRequest hook 拿到 LWP body),
入站缺一格(知道有消息进来但拿不到正文)。前 18 轮已尝试的路径在 handoff.md 里,
全部失败原因记录了。

接下来想攻 [优先级 1/2/3/4/5 之一]。

关键约束:
- 沙箱不让 Claude 直跑 RE 工具,Cursor 帮跑
- AlibabaProtect 限 hook 数 < 5
- 千牛进程 PID 每次重启变,find_im_pid.ps1 重新找

参考工具在 c:\Users\li\Desktop\curosr\qianiu\tools\
最新 work 探针:probe_accs_deep_v2.js (出站)
失败探针清单(避免重复):probe_v6 ~ v16

请帮我设计 [选定优先级路径] 的探针,要求:
- 单文件 frida JS
- hook 数 ≤ 5
- 启动时打印诊断,出错有兜底
- 输出格式适合 production 接 watcher
```

## 10. 下一窗口推荐路线(2026-04-29 闭环后)

**RE 阶段已完成。** 入站(`libaccs+0x143f0` arg5)+ 出站(`libaccs+0x38a0` ARequest+0x8)双向都有可用 hook 点。下一窗口的工作是 **production 化集成**,不是再 RE。

### Production 路线图

1. **入站 watcher**(基于 `probe_v40_pushhandler.js`)
   - hook `libaccs+0x143f0`,onEnter 时 dump arg5
   - parse LWP 帧:pipe 分隔字段(`accs-impaas|...|sender_nick=xxx|receiver_nick=yyy|mid=zzz|正文`)
   - 把 (sender_nick, receiver_nick, mid, body) 通过 send() 上报给 Python wrapper
   - Python 收到后写消息队列 / IPC 给 AI 进程

2. **AI 处理层**
   - 接收 watcher 消息
   - 调用 LLM 生成回复
   - 落地决策(直接发 / 转人工 / 等等)

3. **出站注入**(基于 `probe_accs_deep_v2.js`)
   - **不要**在原 sendRequest 上做修改(会影响业务流)
   - **构造一个新的 ARequest 对象** + 调用 `libaccs+0x38a0` 的导出符号 `?sendRequest@ACCSClient@@QEAA...`
   - LWP 出站帧格式照抄 `/r/MessageSend/sendByReceiverScope` 模板,填入回复正文
   - 用 `Module.findExportByName` + `NativeFunction` 主动调用即可

4. **PID 选择(每次重启重选)**
   - 出站承载者 = sendRequest 高频 fire 的 PID(用 `find_winner_pid.py` 验证)
   - 入站承载者 = pushHandler fire 的 PID(同 `find_winner_pid.py` 思路,把 hook 点换成 `libaccs+0x143f0`)
   - **实证一致**:v40 在 PID 49964 上同时拿到出站和入站,所以**出入站在同一 PID**(简化集成)

### 闭环可用判据

| 项 | 验证方法 |
|---|---|
| 出站可注入 | 出站 hook 已成熟,sendRequest fire 50+/分钟 |
| 入站可拿正文 | v40 实证 marker_hits=3,accs_hits=108 |
| 时序匹配 | 客户发 → ~1s 内入站 hook fire → 上报 → AI 生成 → 出站注入 |

### 历史失败探针清单(避免重复)

probe_v6 ~ v39 → 全部走过弯路,沉淀在 handoff 第 4 节。
**只有 `probe_accs_deep_v2.js`(出站)和 `probe_v40_pushhandler.js`(入站)是有用产物。**
