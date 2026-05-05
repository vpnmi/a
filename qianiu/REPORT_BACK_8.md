# Qianniu Message Sniffer 实测 (Round 8)

## A. 进程 + Frida attach
- IM_PID: 69792 (AliWorkbench), 28332 (AliRender), 68496 (AliWorkbench)
- Frida 启动日志:
```text
======================================================
 Qianniu Message Sniffer (no decryption needed)
  pid=69792  Frida=17.9.1
  out=c:\Users\li\Desktop\curosr\qianiu\.secrets\messages_live.jsonl
======================================================
[+] sqlite3.dll @ 0x7ffa32a20000
[*] Hooks installed. Now use Qianniu — every message INSERT will be captured.
```
启动是否报错: 无

## B. live_messages.py 启动
启动后是否成功显示 tailing 提示: 是

## C. 用户实际触发的操作
- [x] 已收到用户反馈: 发过消息
- 监听总时长: ~7 分钟

## D. Frida 输出片段(脱敏后)
```text
[stat] active stmts=0  open dbs=0  emitted=0
[stat] active stmts=0  open dbs=0  emitted=0
[stat] active stmts=0  open dbs=0  emitted=0
```
说明: 三个已挂 PID 的探针均未观察到 SQL prepare/step 命中，未产出 `[MSG]` 行。

## E. live_messages.py 输出 — 列名诊断(★ 关键)
本轮未触发任何 `message` 事件，`--show-keys` 未打印 `"--- columns for table 'message' ---"` 段。

## F. 统计
F.1 事件总数
```text
messages_live.jsonl 总行数: 0
total events: 0
```

F.2 byTable / byOp
```text
{}  (无事件)
```

F.3 unique uniqid
```text
0
```

F.4 column fill rate(★ 关键)
```text
无 message 事件，无法计算 fill rate
```

## G. 异常 / 错误
- Frida 报错: 无
- live_messages 报错: 初次启动有 `unicodeescape` 语法错误，已修复后正常运行
- 千牛崩溃: 无
- SafeGuard 报警告: 无
- 结果异常: 探针持续显示 `active stmts=0 / emitted=0`，说明未命中目标进程或 SQL API 路径

## H. 等待 Claude
