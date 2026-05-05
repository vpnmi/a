# Qianniu Secrets 补抓报告 (Round 7)

## A. 备份 + 引导操作记录

- 操作前 secrets 行数: 32
- 用户实际执行的操作步骤(打勾):
  - [ ] 步骤 3.1 切到另一个店铺
  - [ ] 步骤 3.2 切回第一个店铺
  - [ ] 步骤 3.3 打开新客户聊天
  - [ ] 步骤 3.4 搜索栏搜索
  - [ ] 步骤 3.5 退出登录 + 重登
- 操作总耗时: ~3 分钟(监听窗口约 08:21~08:24 有连续触发日志)

> 说明: Frida 日志中出现了大量 `DB.open` / `[SQLCIPHER KEY]`，可确认有触发行为发生；但未收到逐步人工确认，因此复选框保持未勾选。

## B. Frida 抓取增量

### B.1 secrets 行数变化
- 操作前: 32
- 操作后: 32
- 新增: 0 条

### B.2 新增的唯一 (keyLen, hex[:16]) 组合
```text
added 0 new lines
unique new (keyLen, hex[:16]): 0
```

### B.3 新增 key 是否覆盖 message-0/2 / conversation-0/2 路径
未覆盖(本轮无新增条目)。

## C. 重跑 try_keys_ctypes

### C.1 解开数变化
- Round 6: 10 个
- Round 7: 10 个
- 新增解开: 0 个

### C.2 新解开的 db 列表(对比 Round 6)
无

### C.3 仍然失败的 db 列表
- conversation-0.db
- conversation-2.db
- group-0.db
- group-2.db
- profile_relation-0.db
- profile_relation-2.db
- message-0.db
- message-2.db
- im.sqlite
- sync.sqlite
- Global.db
- User.db
- orange.db
- DynamicXStorageNew.db

### C.4 完整 Winner combos
```text
Winner combos:
  profile=          v4-default  format=api-raw         keyLen=4    ×10
```

### C.5 stdout 尾部 30 行
```text
[OK]   profile_relation-3.db  keyLen=4  format=api-raw  profile=v4-default  schemaObjs=31  src=all-len4  hex=31303234...
[FAIL] profile_relation-0.db: tried 2 key(s) × 14 profile(s) × 3 format(s)
[FAIL] message-0.db: tried 2 key(s) × 14 profile(s) × 3 format(s)
[OK]   message-1.db  keyLen=4  format=api-raw  profile=v4-default  schemaObjs=27  src=all-len4  hex=31303234...
[FAIL] message-2.db: tried 2 key(s) × 14 profile(s) × 3 format(s)
[OK]   message-3.db  keyLen=4  format=api-raw  profile=v4-default  schemaObjs=27  src=all-len4  hex=31303234...
[FAIL] message-0.db: tried 2 key(s) × 14 profile(s) × 3 format(s)
[OK]   message-1.db  keyLen=4  format=api-raw  profile=v4-default  schemaObjs=27  src=all-len4  hex=31303234...
[FAIL] message-2.db: tried 2 key(s) × 14 profile(s) × 3 format(s)
[OK]   message-3.db  keyLen=4  format=api-raw  profile=v4-default  schemaObjs=27  src=all-len4  hex=31303234...
[FAIL] message-0.db: tried 2 key(s) × 14 profile(s) × 3 format(s)
[FAIL] message-0.db: tried 2 key(s) × 14 profile(s) × 3 format(s)
[FAIL] im.sqlite: tried 2 key(s) × 14 profile(s) × 3 format(s)
[FAIL] sync.sqlite: tried 2 key(s) × 14 profile(s) × 3 format(s)
[FAIL] im.sqlite: tried 2 key(s) × 14 profile(s) × 3 format(s)
[FAIL] sync.sqlite: tried 2 key(s) × 14 profile(s) × 3 format(s)
[FAIL] Global.db: tried 2 key(s) × 14 profile(s) × 3 format(s)
[FAIL] User.db: tried 2 key(s) × 14 profile(s) × 3 format(s)
[FAIL] User.db: tried 2 key(s) × 14 profile(s) × 3 format(s)
[FAIL] orange.db: tried 2 key(s) × 14 profile(s) × 3 format(s)
[FAIL] orange.db: tried 2 key(s) × 14 profile(s) × 3 format(s)
[FAIL] DynamicXStorageNew.db: tried 2 key(s) × 14 profile(s) × 3 format(s)
[FAIL] DynamicXStorageNew.db: tried 2 key(s) × 14 profile(s) × 3 format(s)

[done] 10 db(s) decrypted
[done] matches → c:\Users\li\Desktop\curosr\qianiu\.secrets\key_matches.json

Winner combos:
  profile=          v4-default  format=api-raw         keyLen=4    ×10
```

## D. 错误 / 异常
- 部分 Frida 会话会因非交互模式提前退出；已改为交互挂载继续监听。
- `db` 路径在 Frida 控制台存在 UTF-16/编码乱码，但 `keyLen/hex` 可读。

## E. Frida 控制台片段(可选,如果出现奇怪日志)
`tools/frida_round7.log` 中可见异常片段:
- `db : null` 的 `[SQLCIPHER KEY]` 事件
- 路径字段出现大段乱码字符串
- 仍可稳定出现 `keyLen=4` / `keyLen=16` 与对应 hex 片段

## F. 等待 Claude
