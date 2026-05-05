# Qianniu Message Sniffer v2 实测 (Round 9)

## A. attach 自检
```text
[diag] aim.dll: loaded @ 0x7ffa29890000
[diag] libaccs.dll: loaded @ 0x7ffa922b0000
[diag] MessageSDKBiz.dll: loaded @ 0x7ffa29f80000
[+] sqlite3.dll @ 0x7ffa32a20000  size=0x100000
[+] sqlite3_sql @ 0x7ffa32a30fa0  (will use for retroactive SQL recovery)
[+] sqlite3_expanded_sql @ 0x7ffa32a30fb0  (will use for full SQL with values)
[+] hooked sqlite3_prepare_v2 / v3
[+] hooked sqlite3_bind_*
```
是否所有 IM 模块都 loaded: 是

## B. 诊断窗口(前 60 秒)行为分类
情况 A(prep > 0,step.recover > 0): 否  
情况 B(全 0,hook 没命中): 否  
情况 C(部分命中): 是

最后一次 [stat] 输出:
```text
[stat] tracked stmts=0  open dbs=0  emit=0  prep=1026  step.unknown=1063  step.recovered=0
```

## C. 用户操作 + 触发结果
- [x] 打开有未读的客户聊天 (用户反馈已发消息)
- [x] 另一账号发测试消息 (用户反馈“已发消息”)
- [ ] 千牛里手动回复 (未收到明确确认)

操作后有没有出现 [MSG] / [CONV] 行: 否

如有,贴前 5 条(脱敏): 无

## D. all_sql.log 分析
```text
SQL by (op, table):
  SELECT  sql_tbl_delta_v1                5
  SELECT  sql_tbl_full_v1                 5
```

### D.1 关键判断
- message 表是否出现在 SQL 流: 否
- 哪些表 op 频次最高: `sql_tbl_delta_v1`、`sql_tbl_full_v1`
- 是否能确认千牛走 sqlite3.dll: 是(prepare_v2/v3 与 sqlite3_sql 符号均命中并有 SQL 流)

## E. messages_live.jsonl 分析
```text
messages_live events: 0
by (table, op): {}
message events: 0
```

## F. 异常 / 错误
- 步骤 0 清空旧 `messages_live.jsonl` 时文件被占用(已有旧监听残留句柄)。
- 已重新 attach v2 并完成诊断窗口,无 Frida 崩溃。
- v2 命中 prepare/step 诊断流,但未命中 message/conversation 相关 SQL。

## G. 等待 Claude
