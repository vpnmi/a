# Qianniu 消息库定位报告 (Round 6)

## A. 步骤 1 - 文件头检测
```text
encrypted            C:\Users\li\AppData\Roaming\aliwangwangData\MessageSDK\2\6e4c59ce55c4ff53c9f2d232b8c19b71\channelType0\message-0.db
           hex=9A EB C0 8E C9 BD 63 5A 2E 7D 44 1E 79 D1 C9 F6
           ascii=......cZ.}D.y...

encrypted            C:\Users\li\AppData\Roaming\aliwangwangData\MessageSDK\2\6e4c59ce55c4ff53c9f2d232b8c19b71\channelType0\message-1.db
           hex=3B 5B 58 7D D6 DE EE DA D2 DF 10 E2 1E 9C 52 64
           ascii=;[X}..........Rd

encrypted            C:\Users\li\AppData\Roaming\aliwangwangData\MessageSDK\2\6e4c59ce55c4ff53c9f2d232b8c19b71\channelType0\message-2.db
           hex=9A EB C0 8E C9 BD 63 5A 2E 7D 44 1E 79 D1 C9 F6
           ascii=......cZ.}D.y...

encrypted            C:\Users\li\AppData\Roaming\aliwangwangData\MessageSDK\2\6e4c59ce55c4ff53c9f2d232b8c19b71\channelType0\message-3.db
           hex=3B 5B 58 7D D6 DE EE DA D2 DF 10 E2 1E 9C 52 64
           ascii=;[X}..........Rd

encrypted            C:\Users\li\AppData\Roaming\aliwangwangData\MessageSDK\2\6e4c59ce55c4ff53c9f2d232b8c19b71\channelType1\message-0.db
           hex=9A EB C0 8E C9 BD 63 5A 2E 7D 44 1E 79 D1 C9 F6
           ascii=......cZ.}D.y...

encrypted            C:\Users\li\AppData\Roaming\aliwangwangData\MessageSDK\2\6e4c59ce55c4ff53c9f2d232b8c19b71\channelType1\message-1.db
           hex=3B 5B 58 7D D6 DE EE DA D2 DF 10 E2 1E 9C 52 64
           ascii=;[X}..........Rd

encrypted            C:\Users\li\AppData\Roaming\aliwangwangData\MessageSDK\2\6e4c59ce55c4ff53c9f2d232b8c19b71\channelType1\message-2.db
           hex=9A EB C0 8E C9 BD 63 5A 2E 7D 44 1E 79 D1 C9 F6
           ascii=......cZ.}D.y...

encrypted            C:\Users\li\AppData\Roaming\aliwangwangData\MessageSDK\2\6e4c59ce55c4ff53c9f2d232b8c19b71\channelType1\message-3.db
           hex=3B 5B 58 7D D6 DE EE DA D2 DF 10 E2 1E 9C 52 64
           ascii=;[X}..........Rd

encrypted            C:\Users\li\AppData\Roaming\aliwangwangData\MessageSDK\2\d379d8a0a517d1e8a11f4914c92a9514\channelType0\message-0.db
           hex=9A EB C0 8E C9 BD 63 5A 2E 7D 44 1E 79 D1 C9 F6
           ascii=......cZ.}D.y...

encrypted            C:\Users\li\AppData\Roaming\aliwangwangData\MessageSDK\2\d379d8a0a517d1e8a11f4914c92a9514\channelType1\message-0.db
           hex=9A EB C0 8E C9 BD 63 5A 2E 7D 44 1E 79 D1 C9 F6
           ascii=......cZ.}D.y...

encrypted            C:\Users\li\AppData\Roaming\aliwangwangData\MessageSDK\libaim\2215750313379@cntaobao\database\im.sqlite
           hex=30 94 A2 AB 21 E9 01 E0 58 68 AB 0A 87 01 28 94
           ascii=0...!...Xh....(.

encrypted            C:\Users\li\AppData\Roaming\aliwangwangData\MessageSDK\libaim\397197458@cntaobao\database\im.sqlite
           hex=03 92 CD 73 23 02 8C 39 0A AF A1 7B 84 2F 47 F3
           ascii=...s#..9...{./G.

encrypted            C:\Users\li\AppData\Roaming\aliwangwangData\MessageSDK\libaim\2215750313379@cntaobao\database\sync.sqlite
           hex=30 94 A2 AB 21 E9 01 E0 58 68 AB 0A 87 01 28 94
           ascii=0...!...Xh....(.

encrypted            C:\Users\li\AppData\Roaming\aliwangwangData\MessageSDK\libaim\397197458@cntaobao\database\sync.sqlite
           hex=03 92 CD 73 23 02 8C 39 0A AF A1 7B 84 2F 47 F3
           ascii=...s#..9...{./G.

encrypted            C:\Users\li\AppData\Roaming\aliwangwangData\MessageSDK\2\6e4c59ce55c4ff53c9f2d232b8c19b71\conversation-0.db
           hex=9A EB C0 8E C9 BD 63 5A 2E 7D 44 1E 79 D1 C9 F6
           ascii=......cZ.}D.y...

encrypted            C:\Users\li\AppData\Roaming\aliwangwangData\MessageSDK\2\d379d8a0a517d1e8a11f4914c92a9514\conversation-0.db
           hex=9A EB C0 8E C9 BD 63 5A 2E 7D 44 1E 79 D1 C9 F6
           ascii=......cZ.}D.y...

encrypted            C:\Users\li\AppData\Roaming\aliwangwangData\MessageSDK\2\6e4c59ce55c4ff53c9f2d232b8c19b71\conversation-2.db
           hex=9A EB C0 8E C9 BD 63 5A 2E 7D 44 1E 79 D1 C9 F6
           ascii=......cZ.}D.y...
```

A.1 加密状态汇总

| 文件 | 加密? | 头 16 字节 ASCII |
|---|---|---|
| message-0.db (channelType0) | 是 | `......cZ.}D.y...` |
| message-1.db (channelType0) | 是 | `;[X}..........Rd` |
| im.sqlite | 是 | `0...!...Xh....(.` / `...s#..9...{./G.` |
| sync.sqlite | 是 | `0...!...Xh....(.` / `...s#..9...{./G.` |
| conversation-0.db | 是 | `......cZ.}D.y...` |
| conversation-2.db | 是 | `......cZ.}D.y...` |

## B. 步骤 2 - try_keys_ctypes 重跑

B.1 概况
- 总 db 数: 36
- 解开: 10
- 新增解开(本轮 vs 上轮): 4 个

B.2 Winner combos
```text
Winner combos:
  profile=          v4-default  format=api-raw         keyLen=4    ×10
```

B.3 [OK] 列表(hex 截前 8 字符)
```text
[OK]   conversation-1.db  keyLen=4  format=api-raw  profile=v4-default  schemaObjs=7  src=all-len4  hex=31303234...
[OK]   conversation-3.db  keyLen=4  format=api-raw  profile=v4-default  schemaObjs=7  src=all-len4  hex=31303234...
[OK]   group-1.db  keyLen=4  format=api-raw  profile=v4-default  schemaObjs=20  src=all-len4  hex=31303234...
[OK]   group-3.db  keyLen=4  format=api-raw  profile=v4-default  schemaObjs=20  src=all-len4  hex=31303234...
[OK]   profile_relation-1.db  keyLen=4  format=api-raw  profile=v4-default  schemaObjs=31  src=all-len4  hex=31303234...
[OK]   profile_relation-3.db  keyLen=4  format=api-raw  profile=v4-default  schemaObjs=31  src=all-len4  hex=31303234...
[OK]   message-1.db  keyLen=4  format=api-raw  profile=v4-default  schemaObjs=27  src=all-len4  hex=31303234...
[OK]   message-3.db  keyLen=4  format=api-raw  profile=v4-default  schemaObjs=27  src=all-len4  hex=31303234...
[OK]   message-1.db  keyLen=4  format=api-raw  profile=v4-default  schemaObjs=27  src=all-len4  hex=31303234...
[OK]   message-3.db  keyLen=4  format=api-raw  profile=v4-default  schemaObjs=27  src=all-len4  hex=31303234...
```

B.4 [FAIL] 列表(只列 db 名)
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

B.5 完整 stdout 尾部
```text
[+] using sqlite3.dll: D:\软件安装\千牛\9.96.00N\sqlite3.dll
    (size=1,041,352 bytes)
[+] sqlite3.dll loaded successfully (DLL is the SQLCipher build shipped with Qianniu)
[+] loaded 32 key events from c:\Users\li\Desktop\curosr\qianiu\.secrets\sqlcipher_key.txt
[+] keyLen distribution: {4: 24, 16: 8}
[+] found 36 db files under C:\Users\li\AppData\Roaming\aliwangwangData

[FAIL] conversation-0.db: tried 2 key(s) × 14 profile(s) × 3 format(s)
[OK]   conversation-1.db  keyLen=4  format=api-raw  profile=v4-default  schemaObjs=7  src=all-len4  hex=31303234...
[FAIL] conversation-2.db: tried 2 key(s) × 14 profile(s) × 3 format(s)
[OK]   conversation-3.db  keyLen=4  format=api-raw  profile=v4-default  schemaObjs=7  src=all-len4  hex=31303234...
[FAIL] conversation-0.db: tried 2 key(s) × 14 profile(s) × 3 format(s)
[FAIL] group-0.db: tried 2 key(s) × 14 profile(s) × 3 format(s)
[OK]   group-1.db  keyLen=4  format=api-raw  profile=v4-default  schemaObjs=20  src=all-len4  hex=31303234...
[FAIL] group-2.db: tried 2 key(s) × 14 profile(s) × 3 format(s)
[OK]   group-3.db  keyLen=4  format=api-raw  profile=v4-default  schemaObjs=20  src=all-len4  hex=31303234...
[FAIL] group-0.db: tried 2 key(s) × 14 profile(s) × 3 format(s)
[FAIL] profile_relation-0.db: tried 2 key(s) × 14 profile(s) × 3 format(s)
[OK]   profile_relation-1.db  keyLen=4  format=api-raw  profile=v4-default  schemaObjs=31  src=all-len4  hex=31303234...
[FAIL] profile_relation-2.db: tried 2 key(s) × 14 profile(s) × 3 format(s)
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

## C. 步骤 3 - message-*.db schema(★ 重点)
```text
========================================================================
DB     : C:\Users\li\AppData\Roaming\aliwangwangData\MessageSDK\2\6e4c59ce55c4ff53c9f2d232b8c19b71\channelType0\message-1.db
profile: v4-default   format: api-raw   keyLen: 4
========================================================================

[14 tables, 10 indexes, 3 triggers, 0 views]

--- TABLES ---

[table] FtsShardingId    rows=1
CREATE TABLE FtsShardingId(table_name TEXT PRIMARY KEY, sharding_id INTEGER)

[table] FtsTableVersion    rows=1
CREATE TABLE FtsTableVersion(table_name TEXT PRIMARY KEY, version_hash TEXT)

[table] HASH_bed375822e4f339686ac949c7364473c_fts    rows=0
CREATE VIRTUAL TABLE HASH_bed375822e4f339686ac949c7364473c_fts USING fts5(convcode, msgtype, searchtext, msgstatus, sender, sortedtime, searchtag, tokenize="mobile fields_explain 'one,one,text,one,blob,one,text'")

[table] HASH_bed375822e4f339686ac949c7364473c_fts_config    rows=1
CREATE TABLE 'HASH_bed375822e4f339686ac949c7364473c_fts_config'(k PRIMARY KEY, v) WITHOUT ROWID

[table] HASH_bed375822e4f339686ac949c7364473c_fts_content    rows=0
CREATE TABLE 'HASH_bed375822e4f339686ac949c7364473c_fts_content'(id INTEGER PRIMARY KEY, c0, c1, c2, c3, c4, c5, c6)

[table] HASH_bed375822e4f339686ac949c7364473c_fts_data    rows=2
CREATE TABLE 'HASH_bed375822e4f339686ac949c7364473c_fts_data'(id INTEGER PRIMARY KEY, block BLOB)

[table] HASH_bed375822e4f339686ac949c7364473c_fts_docsize    rows=0
CREATE TABLE 'HASH_bed375822e4f339686ac949c7364473c_fts_docsize'(id INTEGER PRIMARY KEY, sz BLOB)

[table] HASH_bed375822e4f339686ac949c7364473c_fts_idx    rows=0
CREATE TABLE 'HASH_bed375822e4f339686ac949c7364473c_fts_idx'(segid, term, pgno, PRIMARY KEY(segid, term)) WITHOUT ROWID

[table] full_sync_info_v1    rows=0
CREATE TABLE full_sync_info_v1(tblName text primary key, bFullSync interger)

[table] message    rows=0
CREATE TABLE message (channeltype integer(4) default 0,i_ccode integer(4) default 0,i_tag integer(4) default 0,i_msgid integer(4) default 0,i_clientid integer(4) default 0,uniqid varchar default '',msgid varchar default '',clientid varchar default '',sortedtime integer(8) default 0,sendtime integer(8) default 0,modifytime integer(8) default 0,sender varchar default '',receiver varchar default '',convcode varchar default '',receiverstate varchar default '',reminder varchar default '',selfstate integer(4) default 0,originaldata varchar default '',summary varchar default '',tag varchar default '',msgtype integer(4) default 0,msgstatus integer(4) default 0,ext varchar default '',local_ext varchar default '',searchtext varchar default '',searchtag varchar default '',UNIQUE (uniqid))

[table] roam_info    rows=0
CREATE TABLE roam_info (channeltype integer(4) default 0,uniqtype integer(4) default 0,uniqid varchar default '',starttime integer(8) default 0,startsortedtime integer(8) default 0,startmsgid varchar default '',startclientid varchar default '',endtime integer(8) default 0,endsortedtime integer(8) default 0,endmsgid varchar default '',endclientid varchar default '',lasttime integer(8) default 0,lastsortedtime integer(8) default 0,lastmsgid varchar default '',lastclientid varchar default '',hasmore integer(1) default 1,lastdeletetime integer(8) default 0, UNIQUE (uniqtype,uniqid))

[table] sql_tbl_delta_v1    rows=0
CREATE TABLE sql_tbl_delta_v1(tblName text, sql_task text, fts_rowid INTEGER)

[table] sql_tbl_full_v1    rows=0
CREATE TABLE sql_tbl_full_v1(tblName text, sql_task text, biz_rowid_lower INTEGER, biz_rowid_upper INTEGER)

[table] table_version    rows=2
CREATE TABLE table_version(table_name varchar PRIMARY KEY,version integer(4) default 0)

--- INDEXES (10) ---
  message_index00  :: CREATE INDEX message_index00 ON message (i_ccode,sortedtime,msgstatus, channeltype)
  message_index01  :: CREATE INDEX message_index01 ON message (i_tag,sortedtime,msgstatus, channeltype)
  message_index10  :: CREATE INDEX message_index10 ON message (i_msgid,selfstate, channeltype)
  message_index11  :: CREATE INDEX message_index11 ON message (i_clientid,selfstate, channeltype)
  sqlite_autoindex_FtsShardingId_1  :: (implicit)
  sqlite_autoindex_FtsTableVersion_1  :: (implicit)
  sqlite_autoindex_full_sync_info_v1_1  :: (implicit)
  sqlite_autoindex_message_1  :: (implicit)
  sqlite_autoindex_roam_info_1  :: (implicit)
  sqlite_autoindex_table_version_1  :: (implicit)

--- TRIGGERS (3) ---
  trigger_message_DELETE
    CREATE TRIGGER trigger_message_DELETE AFTER DELETE ON message BEGIN 

   REPLACE INTO HASH_bed375822e4f339686ac949c7364473c_fts(rowid, convcode, msgtype, searchtext, msgstatus, sender, sortedtime, searchtag) 

   VALUES(140737488355328 + old.rowid, '', '', '', '', '', '', '');

 END
  trigger_message_INSERT
    CREATE TRIGGER trigger_message_INSERT AFTER INSERT ON message BEGIN 

   REPLACE INTO HASH_bed375822e4f339686ac949c7364473c_fts(rowid, convcode, msgtype, searchtext, msgstatus, sender, sortedtime, searchtag) 

   VALUES(140737488355328 + new.rowid, new.convcode, new.msgtype, new.searchtext, new.msgstatus, new.sender, new.sortedtime, new.searchtag);

 END
  trigger_message_UPDATE
    CREATE TRIGGER trigger_message_UPDATE AFTER UPDATE OF convcode, msgtype, searchtext, msgstatus, sender, sortedtime, searchtag ON message BEGIN 

   REPLACE INTO HASH_bed375822e4f339686ac949c7364473c_fts(rowid, convcode, msgtype, searchtext, msgstatus, sender, sortedtime, searchtag) 

   VALUES(140737488355328 + new.rowid, new.convcode, new.msgtype, new.searchtext, new.msgstatus, new.sender, new.sortedtime, new.searchtag);

 END
```

C.1 关键字段提取
- 表名: `message`
- 主键: `uniqid` (UNIQUE 约束,未见单独 INTEGER PRIMARY KEY)
- 内容字段: `searchtext`（可检索文本）,`summary`, `originaldata`
- 发送者字段: `sender`（接收者 `receiver`）
- 时间字段: `sendtime`, `sortedtime`, `modifytime`
- 类型字段: `msgtype`（状态字段 `msgstatus`）

## D. 步骤 4 - im.sqlite schema(如有)
```text
[!] no match contains 'im.sqlite' in name; falling back to first

========================================================================
DB     : C:\Users\li\AppData\Roaming\aliwangwangData\MessageSDK\2\6e4c59ce55c4ff53c9f2d232b8c19b71\conversation-1.db
profile: v4-default   format: api-raw   keyLen: 4
========================================================================

[2 tables, 5 indexes, 0 triggers, 0 views]

--- TABLES ---

[table] conversation    rows=0
CREATE TABLE conversation (...)

[table] table_version    rows=1
CREATE TABLE table_version(table_name varchar PRIMARY KEY,version integer(4) default 0)
```

D.1 与 message-*.db 对比
- 是否包含相同的"消息内容"概念: `message` 库明确有消息语义字段(`msgtype/searchtext/sender/sendtime`),conversation 库只是会话摘要/状态字段。
- 老 SDK 是否有更全的历史: 本轮 `im.sqlite` 未解开，暂无法判断。

## E. 步骤 5 - 未加密文件(如有)
本轮步骤 1 未发现 `*** PLAIN SQLite ***`，步骤 5 跳过。

## F. 错误 / 异常
- 无阻断错误。
- `dump_schema.py --basename im.sqlite` 未命中匹配项，自动回退到首个已解库(`conversation-1.db`)。

## G. 等待 Claude
