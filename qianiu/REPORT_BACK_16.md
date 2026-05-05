# Qianniu ACCS Deep Probe 实测 (Round 16)

## A. 启动诊断段(★ 关键)
```text
[+] libaccs.dll @ 0x7ffa922b0000
[+] tracking pointers into 8 code modules:
    aim.dll @ 0x7ffa29890000  size=0x6ef000
    libaccs.dll @ 0x7ffa922b0000  size=0x43000
    MessageSDKBiz.dll @ 0x7ffa29f80000  size=0x9de000
    MessageSDKModel.dll @ 0x7ffa2a960000  size=0x76a000
    qnbiz.dll @ 0x7ffa29480000  size=0x40b000
    qnmodel.dll @ 0x7ffa26c60000  size=0x3c8000
    AppBiz.dll @ 0x7ffa275e0000  size=0x1e92000
    syncsdkbiz.dll @ 0x7ffa7ab00000  size=0x11e000
[+] hooked sendRequest @ 0x7ffa922b38a0

[+] ACCSClient instance: 0x22703430950
[+] scanning ACCSClient memory for callback function pointers...
[+] found 0 pointer(s) into user modules:
[+] callback hooks installed: 0
```

### A.1 关键判断
- ACCSClient 单例地址: `0x22703430950`
- 找到指向用户模块的指针候选数: `0`
- 主动 callback hook 装了几个: `0`
- 候选 callback 落在哪些模块(分布): 无（未发现候选）

| 模块 | 候选数 |
|---|---:|
| aim.dll | 0 |
| MessageSDKBiz.dll | 0 |
| MessageSDKModel.dll | 0 |
| 其他 | 0 |

## B. SEND 段(用户主动发消息触发)

### B.1 [SEND #N] 命中次数
- 总数: `25`（日志内 `SEND #1` 到 `SEND #25`）

### B.2 第一条 [SEND] 完整 dump(脱敏)
```text
[SEND #1] this=0x22703430950 ARequest*=0x227124863c0
  ARequest(384B):
    asc: ....vent.... '... 503' ...（结构体元数据）
  → field@+0x0 -> 0x76ad9fe4a0:
      asc: accs-impaas ...
  → field@+0x8 -> 0x22711acda40:
      asc: LWP /!.mid:005100b3 ...
  → field@+0x38 -> 0x227117fdcb0:
      asc: ... tcp://33.4.219.11:5911 ... select rowid, * from ...sql_tbl_delta_v1...
  → field@+0x48 -> 0x22711a18800:
      asc: ... __AccountType ... 2222***39233 ...
  → field@+0x60 -> 0x22712448f00:
      asc: ... server-timestamp:1777370869140.mid:005100ac ...
```

代表性样本（含业务字段）：
```text
[SEND #13] field@+0x8:
  asc: LWP /r/MessageSend/sendByReceiverScope.mid:005100be ...
       receiver_nick=cnta...obao  sender_nick=tb42...6229 ...

[SEND #16] field@+0x8:
  asc: {"accountId":2222***39233,"mainAccountId":2219***8529,"event":"busy_degree_change",...}

[SEND #17] ARequest asc:
  asc: ... sendMessage msgId:415, serviceId:accs-impaas msgType:1 command:100 ...
```

### B.3 关键判断
- ARequest 里有没有“看起来像接收者 ID”的字段: **是**
  - 证据：`receiver_nick`, `sender_nick`, `@cntaobao`, `conversationCode` 等
- 嵌套 dump 的 field@+0xXX 中，asc 出现明文消息文本的有几条: **未见完整中文正文；主要是业务元数据/JSON/路由字段**
- 哪个 offset 最像 payload 字段: **`+0x8` 与 `+0x38`（LWP 路由包 + 业务请求体）**

## C. PUSH 段(客户给你发消息触发)

### C.1 是否出现 [PUSH? CB@...] 行
- 出现: **否**
- 出现的 tag: 无

### C.2 完整 dump(脱敏同上)
```text
无（本轮未触发任何 [PUSH? CB@...] 命中）
```

### C.3 关键判断
- asc 行有没有出现真实客户消息文本: **否**
- 如果有,在哪个参数位置(a1/a2/a3): **无**

## D. [stat] 心跳段
```text
[stat 10:15:10.352] sendRequest hits=11  cb-hooks=0
```

## E. 异常 / 错误
- 首次 attach `probe_accs_deep.js` 报错：`cannot define variable 'hexdump'`（Frida 全局名冲突）
- 已修复（函数重命名），重挂后稳定运行
- 核心限制：`ACCSClient` 对象扫描到的回调候选数为 0，导致无法主动挂入站 callback

## F. 等待 Claude
