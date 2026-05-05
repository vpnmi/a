# Qianniu 数据探查报告 (Round 5)

## A. 步骤 1 - 6 个库完整 schema dump

### A.1 conversation-1.db / conversation-3.db
完整对象清单 (tables / views / triggers / indexes):
```text
========================================================================
DB     : C:\Users\li\AppData\Roaming\aliwangwangData\MessageSDK\2\6e4c59ce55c4ff53c9f2d232b8c19b71\conversation-1.db
profile: v4-default   format: api-raw   keyLen: 4
========================================================================

[2 tables, 5 indexes, 0 triggers, 0 views]

--- TABLES ---

[table] conversation    rows=0
CREATE TABLE conversation (channeltype integer(4) default 0,convcode varchar default '',head_url varchar default '',msg_msgstatus integer(4) default 0,convid_target_id varchar default '',name varchar default '',convid_target_type varchar default '',convid_entityype varchar default '',convid_biztype varchar default '',unreadnumber integer(4) default 0,offsettime integer(8) default 0,draft varchar default '',at_msg_messageId varchar default '',at_msg_clientId varchar default '',at_msg_type integer(4) default 0,msg_content varchar default '',msg_code_messageId varchar default '',msg_sender_id varchar default '',msg_time integer(8) default 0,msg_code_clientId varchar default '',msg_selfstatus integer(4) default 0,msg_msgtype integer(4) default 0,msg_sender_type varchar default '',modifytime integer(8) default 0,remindtype integer(4) default 0,position integer(4) default 0,status integer(4) default 0,ext varchar default '',local_ext varchar default '',i_ccode integer(4) default 0,i_ctarget_id integer(4) default 0,i_ctarget_type integer(4) default 0,UNIQUE (channeltype,convcode))

[table] table_version    rows=1
CREATE TABLE table_version(table_name varchar PRIMARY KEY,version integer(4) default 0)

--- INDEXES (5) ---
  conversation_index0  :: CREATE INDEX conversation_index0 ON conversation (modifytime,status)
  conversation_index1  :: CREATE INDEX conversation_index1 ON conversation (channeltype,i_ctarget_id,i_ctarget_type)
  conversation_index2  :: CREATE INDEX conversation_index2 ON conversation (channeltype,i_ccode)
  sqlite_autoindex_conversation_1  :: (implicit)
  sqlite_autoindex_table_version_1  :: (implicit)

========================================================================
DB     : C:\Users\li\AppData\Roaming\aliwangwangData\MessageSDK\2\6e4c59ce55c4ff53c9f2d232b8c19b71\conversation-3.db
profile: v4-default   format: api-raw   keyLen: 4
========================================================================

[2 tables, 5 indexes, 0 triggers, 0 views]

--- TABLES ---

[table] conversation    rows=0
CREATE TABLE conversation (channeltype integer(4) default 0,convcode varchar default '',head_url varchar default '',msg_msgstatus integer(4) default 0,convid_target_id varchar default '',name varchar default '',convid_target_type varchar default '',convid_entityype varchar default '',convid_biztype varchar default '',unreadnumber integer(4) default 0,offsettime integer(8) default 0,draft varchar default '',at_msg_messageId varchar default '',at_msg_clientId varchar default '',at_msg_type integer(4) default 0,msg_content varchar default '',msg_code_messageId varchar default '',msg_sender_id varchar default '',msg_time integer(8) default 0,msg_code_clientId varchar default '',msg_selfstatus integer(4) default 0,msg_msgtype integer(4) default 0,msg_sender_type varchar default '',modifytime integer(8) default 0,remindtype integer(4) default 0,position integer(4) default 0,status integer(4) default 0,ext varchar default '',local_ext varchar default '',i_ccode integer(4) default 0,i_ctarget_id integer(4) default 0,i_ctarget_type integer(4) default 0,UNIQUE (channeltype,convcode))

[table] table_version    rows=1
CREATE TABLE table_version(table_name varchar PRIMARY KEY,version integer(4) default 0)

--- INDEXES (5) ---
  conversation_index0  :: CREATE INDEX conversation_index0 ON conversation (modifytime,status)
  conversation_index1  :: CREATE INDEX conversation_index1 ON conversation (channeltype,i_ctarget_id,i_ctarget_type)
  conversation_index2  :: CREATE INDEX conversation_index2 ON conversation (channeltype,i_ccode)
  sqlite_autoindex_conversation_1  :: (implicit)
  sqlite_autoindex_table_version_1  :: (implicit)
```

### A.2 group-1.db / group-3.db 完整对象
```text
[group-1.db]
[17 tables, 3 indexes, 0 triggers, 0 views]
TABLES:
  FtsShardingId
  FtsTableVersion
  HASH_0387ca10db00810e87d9b724a8bfa8cf_fts
  HASH_0387ca10db00810e87d9b724a8bfa8cf_fts_config
  HASH_0387ca10db00810e87d9b724a8bfa8cf_fts_content
  HASH_0387ca10db00810e87d9b724a8bfa8cf_fts_data
  HASH_0387ca10db00810e87d9b724a8bfa8cf_fts_docsize
  HASH_0387ca10db00810e87d9b724a8bfa8cf_fts_idx
  HASH_8694d347afa1cdade02c45be8bafdf7d_fts
  HASH_8694d347afa1cdade02c45be8bafdf7d_fts_config
  HASH_8694d347afa1cdade02c45be8bafdf7d_fts_content
  HASH_8694d347afa1cdade02c45be8bafdf7d_fts_data
  HASH_8694d347afa1cdade02c45be8bafdf7d_fts_docsize
  HASH_8694d347afa1cdade02c45be8bafdf7d_fts_idx
  full_sync_info_v1
  sql_tbl_delta_v1
  sql_tbl_full_v1
INDEXES:
  sqlite_autoindex_FtsShardingId_1
  sqlite_autoindex_FtsTableVersion_1
  sqlite_autoindex_full_sync_info_v1_1

[group-3.db]
[17 tables, 3 indexes, 0 triggers, 0 views]
TABLES:
  与 group-1.db 相同(同名 17 张表)
INDEXES:
  与 group-1.db 相同(3 个隐式索引)
```

### A.3 profile_relation-1.db / profile_relation-3.db 完整对象
```text
[profile_relation-1.db]
[17 tables, 11 indexes, 3 triggers, 0 views]
TABLES:
  FtsShardingId
  FtsTableVersion
  HASH_baa99fb502eaa8a332a3fc4fcfdf9541_fts
  HASH_baa99fb502eaa8a332a3fc4fcfdf9541_fts_config
  HASH_baa99fb502eaa8a332a3fc4fcfdf9541_fts_content
  HASH_baa99fb502eaa8a332a3fc4fcfdf9541_fts_data
  HASH_baa99fb502eaa8a332a3fc4fcfdf9541_fts_docsize
  HASH_baa99fb502eaa8a332a3fc4fcfdf9541_fts_idx
  blacklist
  full_sync_info_v1
  profile
  relation
  relation_group
  relation_verify
  sql_tbl_delta_v1
  sql_tbl_full_v1
  table_version
INDEXES(11):
  profile_index0, relation_index0, sqlite_autoindex_*(9)
TRIGGERS(3):
  trigger_relation_DELETE
  trigger_relation_INSERT
  trigger_relation_UPDATE

[profile_relation-3.db]
[17 tables, 11 indexes, 3 triggers, 0 views]
TABLES / INDEXES / TRIGGERS:
  与 profile_relation-1.db 同构(同名对象集)
```

## B. 步骤 2 - Secrets 文件分布
```text
total events: 32
by keyLen: {4: 24, 16: 8}
unique (keyLen, hex[:16]): 2
unique db paths: 16

--- per-db key inventory ---
  <存在 16 条 db 路径,路径字符串存在乱码>
  key inventory 仅出现两类:
      keyLen=4   hex16=31303234
      keyLen=16  hex16=3766613331376639
  其中仅有一条 db 同时出现 keyLen=4 和 keyLen=16 两种 key 片段
```

B.1 关键判断
- 唯一 (keyLen, hex[:16]) 组合数: 2
- 是否 conversation-0/conversation-2 的 db 路径出现在 secrets: 否（未发现 `conversation-0.db` / `conversation-2.db` 明文路径）
- 是否所有事件 hex 都以 31303234 开头: 否（还存在 `3766613331376639`）

## C. 步骤 3 - 大文件排行(>= 100KB,前 30)
```text
SizeMB FullName
------ --------
 15.44 C:\Users\li\AppData\Roaming\aliwangwangData\app.log
  5.12 C:\Users\li\AppData\Roaming\aliwangwangData\MessageSDK\libaim\397197458@cntaobao\database\im.sqlite
  3.74 C:\Users\li\AppData\Roaming\aliwangwangData\MessageSDK\libaim\397197458@cntaobao\database\im.sqlite-wal
  3.36 C:\Users\li\AppData\Roaming\aliwangwangData\MessageSDK\libaim\397197458@cntaobao\database\sync.sqlite-wal
  3.28 C:\Users\li\AppData\Roaming\aliwangwangData\MessageSDK\libaim\397197458@cntaobao\database\im.sqlite_fts-wal
  2.65 C:\Users\li\AppData\Roaming\aliwangwangData\MessageSDK\libaim\2215750313379@cntaobao\database\sync.sqlite-wal
  2.63 C:\Users\li\AppData\Roaming\aliwangwangData\MessageSDK\libaim\2215750313379@cntaobao\database\im.sqlite
  1.56 C:\Users\li\AppData\Roaming\aliwangwangData\MessageSDK\libaim\2215750313379@cntaobao\database\im.sqlite-wal
  ...
```

C.1 非 .db 的大文件清单
- `C:\Users\li\AppData\Roaming\aliwangwangData\app.log`
- `C:\Users\li\AppData\Roaming\aliwangwangData\MessageSDK\libaim\*\database\im.sqlite`
- `C:\Users\li\AppData\Roaming\aliwangwangData\MessageSDK\libaim\*\database\im.sqlite-wal`
- `C:\Users\li\AppData\Roaming\aliwangwangData\MessageSDK\libaim\*\database\im.sqlite_fts`
- `C:\Users\li\AppData\Roaming\aliwangwangData\MessageSDK\libaim\*\database\im.sqlite_fts-wal`
- `C:\Users\li\AppData\Roaming\aliwangwangData\MessageSDK\libaim\*\database\sync.sqlite-wal`
- `C:\Users\li\AppData\Roaming\aliwangwangData\MessageSDK\2\*\channelType*\message-*.db-wal`
- `C:\Users\li\AppData\Roaming\aliwangwangData\MessageSDK\2\*\profile_relation-*.db-wal`
- `C:\Users\li\AppData\Roaming\aliwangwangData\msg_image\*\*.jpg|*.png|*.gif`

## D. 步骤 4 - 全 .db 文件清单
```text
SizeKB FullName
------ --------
   441 C:\Users\li\AppData\Roaming\aliwangwangData\appdata\...\dynamicX_cards\DynamicXStorageNew.db
     6 C:\Users\li\AppData\Roaming\aliwangwangData\appdata\...\orange\orange.db
     3 C:\Users\li\AppData\Roaming\aliwangwangData\appdata\...\User.db
     3 C:\Users\li\AppData\Roaming\aliwangwangData\Global.db
   108 C:\Users\li\AppData\Roaming\aliwangwangData\MessageSDK\2\6e4c...\channelType0\message-0.db
   108 C:\Users\li\AppData\Roaming\aliwangwangData\MessageSDK\2\6e4c...\channelType0\message-1.db
   108 C:\Users\li\AppData\Roaming\aliwangwangData\MessageSDK\2\6e4c...\channelType0\message-2.db
     4 C:\Users\li\AppData\Roaming\aliwangwangData\MessageSDK\2\6e4c...\channelType0\message-3.db
   108 C:\Users\li\AppData\Roaming\aliwangwangData\MessageSDK\2\6e4c...\channelType1\message-0.db
   108 C:\Users\li\AppData\Roaming\aliwangwangData\MessageSDK\2\6e4c...\channelType1\message-1.db
   108 C:\Users\li\AppData\Roaming\aliwangwangData\MessageSDK\2\6e4c...\channelType1\message-2.db
     4 C:\Users\li\AppData\Roaming\aliwangwangData\MessageSDK\2\6e4c...\channelType1\message-3.db
    36 C:\Users\li\AppData\Roaming\aliwangwangData\MessageSDK\2\6e4c...\conversation-0.db
    36 C:\Users\li\AppData\Roaming\aliwangwangData\MessageSDK\2\6e4c...\conversation-1.db
    36 C:\Users\li\AppData\Roaming\aliwangwangData\MessageSDK\2\6e4c...\conversation-2.db
    36 C:\Users\li\AppData\Roaming\aliwangwangData\MessageSDK\2\6e4c...\conversation-3.db
    80 C:\Users\li\AppData\Roaming\aliwangwangData\MessageSDK\2\6e4c...\group-0.db
    80 C:\Users\li\AppData\Roaming\aliwangwangData\MessageSDK\2\6e4c...\group-1.db
    80 C:\Users\li\AppData\Roaming\aliwangwangData\MessageSDK\2\6e4c...\group-2.db
     4 C:\Users\li\AppData\Roaming\aliwangwangData\MessageSDK\2\6e4c...\group-3.db
   160 C:\Users\li\AppData\Roaming\aliwangwangData\MessageSDK\2\6e4c...\profile_relation-0.db
   160 C:\Users\li\AppData\Roaming\aliwangwangData\MessageSDK\2\6e4c...\profile_relation-1.db
   160 C:\Users\li\AppData\Roaming\aliwangwangData\MessageSDK\2\6e4c...\profile_relation-2.db
     4 C:\Users\li\AppData\Roaming\aliwangwangData\MessageSDK\2\6e4c...\profile_relation-3.db
    44 C:\Users\li\AppData\Roaming\aliwangwangData\MessageSDK\2\d379...\channelType0\message-0.db
    44 C:\Users\li\AppData\Roaming\aliwangwangData\MessageSDK\2\d379...\channelType1\message-0.db
    36 C:\Users\li\AppData\Roaming\aliwangwangData\MessageSDK\2\d379...\conversation-0.db
    64 C:\Users\li\AppData\Roaming\aliwangwangData\MessageSDK\2\d379...\group-0.db
    44 C:\Users\li\AppData\Roaming\aliwangwangData\MessageSDK\2\d379...\profile_relation-0.db
```

D.1 与上轮扫到的 20 个比对,差异
- 上轮(按 basename)已扫到: `Global.db`, `User.db`, `conversation-*`, `group-*`, `profile_relation-*`, `orange.db`
- 本轮新增(漏掉的/未扫到):  
  - `message-0.db`
  - `message-1.db`
  - `message-2.db`
  - `message-3.db`
  - `DynamicXStorageNew.db`
- 上轮无缺失项(即上轮扫描 basename 在本轮仍都存在)

## E. 步骤 5 - sqlite CLI 是否存在
- `D:\软件安装\千牛\9.96.00N\sqlite3.exe` : False
- 同目录其他 `sqlite*.exe` : 无

## F. 错误 / 异常
- 无阻断性错误。命令均成功执行。
- 仅有路径输出中部分中文在控制台显示为乱码(编码问题),不影响文件存在性判断。

## G. 等待 Claude
