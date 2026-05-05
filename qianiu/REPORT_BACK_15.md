# Qianniu ACCS 协议层实测报告 (Round 15)

## A. 本轮目标
- 放弃 `string-xref`（在 `aim.dll` 上持续 `hooks installed=0`）
- 改走低风险、可运行方案：`libaccs.dll` 导出函数小范围 hook
- 验证“发送消息链路”是否可稳定观测，并尝试触发“入站回调链路”

## B. 执行命令
```powershell
cd c:\Users\li\Desktop\curosr\qianiu\tools
$env:PYTHONIOENCODING="utf-8"
powershell -ExecutionPolicy Bypass -File find_im_pid.ps1
frida -p 22320 -l probe_accs_exports.js
```

## C. 关键启动日志
```text
[+] libaccs.dll @ 0x7ffa922b0000 size=0x43000
[+] exports total=19 candidate=4
    ?bindApp@ACCSClient@@QEAAXPEAVBindCallback@@@Z
    ?registerConnectCb@ACCSClient@@QEAAXPEAVConnectCallback@@@Z
    ?registerPushCb@ACCSClient@@QEAAXPEBDPEAVMessageReceiveCallback@@@Z
    ?sendRequest@ACCSClient@@QEAA_JPEAVARequest@@@Z
[HOOKED] ...bindApp...
[HOOKED] ...registerConnectCb...
[HOOKED] ...registerPushCb...
[HOOKED] ...sendRequest...
[summary] hooks installed=4 (max=8)
```

## D. 用户触发后的命中结果

### D.1 命中数量
- 初始命中：`HIT #1`
- 用户多轮发送后：增长至 `HIT #79`
- 说明链路稳定、可重复触发

### D.2 命中函数分布
- 命中函数：**全部为** `?sendRequest@ACCSClient@@QEAA_JPEAVARequest@@@Z`
- 未命中函数：`registerPushCb`、`registerConnectCb`（当前轮未见回调触发）

### D.3 命中片段（脱敏）
```text
[HIT #6]  ?sendRequest@ACCSClient...
  asc: ... strLog=sendMessage msgId:211, ...

[HIT #68] ?sendRequest@ACCSClient...
  asc: ... sendMessage msgId:328, serviceId...

[HIT #75] ?sendRequest@ACCSClient...
  asc: ... __AccountType ...
```

## E. 结论
1. **发送链路已打通**：`ACCSClient::sendRequest` 在用户发消息时稳定命中（高置信度）。
2. **入站链路未打通**：本轮未抓到 `registerPushCb` 对应回调执行点。
3. 当前方案可作为生产 watcher 的“发送侧事件源”，但“接收侧事件源”还需补齐。

## F. 失败路线说明（供决策）
- `probe_onreceived.js`（aim.dll string-xref）结果：
  - `[summary] strings tried=13 hooks installed=0`
  - 字符串可见，但无可回溯 xref（LEA/MOV/IMM64 均无）
  - 在 9.96 版本上不适合作为主路径

## G. 下一步建议（技术动作）
1. 在 `registerPushCb` 命中时抓取并记录回调函数指针；
2. 动态 `Interceptor.attach(callback_ptr)`，直接 hook 入站回调地址；
3. 在入站回调里 dump 参数并做 UTF-8/UTF-16/JSON 提取；
4. 若仍无明文，转为“sendRequest + response 关联”解析。

---

## H. 交付状态
- 本轮可运行探针：`tools/probe_accs_exports.js`
- 证明有效：是（发送链路）
- 待补：接收链路（push callback 实际执行地址）
