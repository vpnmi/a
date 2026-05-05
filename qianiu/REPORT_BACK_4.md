# Qianniu 解密匹配报告 (Round 4)

## A. 步骤 0 - sqlite3.dll 自动发现
```text
Searching for Qianniu sqlite3.dll in:
  [shortcut→] D:\软件安装\千牛
  [✓] D:\软件安装\千牛
        9.93.00N/  sqlite3.dll ✓
        9.96.00N/  sqlite3.dll ✓
        9.97.00N/  sqlite3.dll ✓
        new/  
  [✗] D:\Program Files (x86)\AliWangWang\千牛工作台
  [✗] C:\Program Files (x86)\AliWangWang\千牛工作台
  [✗] C:\Program Files\AliWangWang\千牛工作台
  [✗] D:\AliWangWang\千牛工作台

Resolved: D:\软件安装\千牛\9.96.00N\sqlite3.dll  (exists=True)
```

最终选定: `D:\软件安装\千牛\9.96.00N\sqlite3.dll`

## B. 步骤 1 - try_keys_ctypes.py
### B.1 概况
- 数据库总数: 20
- 成功解密: 6
- keyLen 分布命中: keyLen=4 命中 6 次, keyLen=16/32 命中 0 次

### B.2 Winner combos
```text
Winner combos:
  profile=          v4-default  format=api-raw         keyLen=4    ×6
```

### B.3 [OK] 列表(hex 截前 8 字符)
```text
[OK]   conversation-1.db  keyLen=4  format=api-raw  profile=v4-default  schemaObjs=7  src=all-len4  hex=31303234...
[OK]   conversation-3.db  keyLen=4  format=api-raw  profile=v4-default  schemaObjs=7  src=all-len4  hex=31303234...
[OK]   group-1.db  keyLen=4  format=api-raw  profile=v4-default  schemaObjs=20  src=all-len4  hex=31303234...
[OK]   group-3.db  keyLen=4  format=api-raw  profile=v4-default  schemaObjs=20  src=all-len4  hex=31303234...
[OK]   profile_relation-1.db  keyLen=4  format=api-raw  profile=v4-default  schemaObjs=31  src=all-len4  hex=31303234...
[OK]   profile_relation-3.db  keyLen=4  format=api-raw  profile=v4-default  schemaObjs=31  src=all-len4  hex=31303234...
```

### B.4 [FAIL] 列表(只列 db 名)
- conversation-0.db
- conversation-2.db
- group-0.db
- group-2.db
- profile_relation-0.db
- profile_relation-2.db
- Global.db
- User.db
- orange.db

### B.5 完整 stdout 尾部 80 行
```text
      [api-raw/dll-default] probe failed: file is encrypted or is not a database
      [pragma-hex/v4-default] probe failed: file is encrypted or is not a database
      [pragma-hex/v3-default] probe failed: file is encrypted or is not a database
      [pragma-hex/v3-explicit] probe failed: file is encrypted or is not a database
      [pragma-hex/v2-explicit] probe failed: file is encrypted or is not a database
      [pragma-hex/v1-explicit] probe failed: file is encrypted or is not a database
      [pragma-hex/custom-fast-kdf] probe failed: file is encrypted or is not a database
      [pragma-hex/custom-1k-kdf] probe failed: file is encrypted or is not a database
      [pragma-hex/custom-100-kdf] probe failed: file is encrypted or is not a database
      [pragma-hex/v4-page4k] probe failed: file is encrypted or is not a database
      [pragma-hex/v3-page4k] probe failed: file is encrypted or is not a database
      [pragma-hex/v4-page2k] probe failed: file is encrypted or is not a database
      [pragma-hex/aes128-no-hmac] probe failed: file is encrypted or is not a database
      [pragma-hex/ali-mmkv-style] probe failed: file is encrypted or is not a database
      [pragma-hex/dll-default] probe failed: file is encrypted or is not a database
      [pragma-text/v4-default] probe failed: file is encrypted or is not a database
      [pragma-text/v3-default] probe failed: file is encrypted or is not a database
      [pragma-text/v3-explicit] probe failed: file is encrypted or is not a database
      [pragma-text/v2-explicit] probe failed: file is encrypted or is not a database
      [pragma-text/v1-explicit] probe failed: file is encrypted or is not a database
      [pragma-text/custom-fast-kdf] probe failed: file is encrypted or is not a database
      [pragma-text/custom-1k-kdf] probe failed: file is encrypted or is not a database
      [pragma-text/custom-100-kdf] probe failed: file is encrypted or is not a database
      [pragma-text/v4-page4k] probe failed: file is encrypted or is not a database
      [pragma-text/v3-page4k] probe failed: file is encrypted or is not a database
      [pragma-text/v4-page2k] probe failed: file is encrypted or is not a database
      [pragma-text/aes128-no-hmac] probe failed: file is encrypted or is not a database
      [pragma-text/ali-mmkv-style] probe failed: file is encrypted or is not a database
      [pragma-text/dll-default] probe failed: file is encrypted or is not a database
  trying orange.db  keyLen=4  src=all-len4  hex=31303234...
      [api-raw/v4-default] probe failed: file is encrypted or is not a database
      [api-raw/v3-default] probe failed: file is encrypted or is not a database
      [api-raw/v3-explicit] probe failed: file is encrypted or is not a database
      [api-raw/v2-explicit] probe failed: file is encrypted or is not a database
      [api-raw/v1-explicit] probe failed: file is encrypted or is not a database
      [api-raw/custom-fast-kdf] probe failed: file is encrypted or is not a database
      [api-raw/custom-1k-kdf] probe failed: file is encrypted or is not a database
      [api-raw/custom-100-kdf] probe failed: file is encrypted or is not a database
      [api-raw/v4-page4k] probe failed: file is encrypted or is not a database
      [api-raw/v3-page4k] probe failed: file is encrypted or is not a database
      [api-raw/v4-page2k] probe failed: file is encrypted or is not a database
      [api-raw/aes128-no-hmac] probe failed: file is encrypted or is not a database
      [api-raw/ali-mmkv-style] probe failed: file is encrypted or is not a database
      [api-raw/dll-default] probe failed: file is encrypted or is not a database
      [pragma-hex/v4-default] probe failed: file is encrypted or is not a database
      [pragma-hex/v3-default] probe failed: file is encrypted or is not a database
      [pragma-hex/v3-explicit] probe failed: file is encrypted or is not a database
      [pragma-hex/v2-explicit] probe failed: file is encrypted or is not a database
      [pragma-hex/v1-explicit] probe failed: file is encrypted or is not a database
      [pragma-hex/custom-fast-kdf] probe failed: file is encrypted or is not a database
      [pragma-hex/custom-1k-kdf] probe failed: file is encrypted or is not a database
      [pragma-hex/custom-100-kdf] probe failed: file is encrypted or is not a database
      [pragma-hex/v4-page4k] probe failed: file is encrypted or is not a database
      [pragma-hex/v3-page4k] probe failed: file is encrypted or is not a database
      [pragma-hex/v4-page2k] probe failed: file is encrypted or is not a database
      [pragma-hex/aes128-no-hmac] probe failed: file is encrypted or is not a database
      [pragma-hex/ali-mmkv-style] probe failed: file is encrypted or is not a database
      [pragma-hex/dll-default] probe failed: file is encrypted or is not a database
      [pragma-text/v4-default] probe failed: file is encrypted or is not a database
      [pragma-text/v3-default] probe failed: file is encrypted or is not a database
      [pragma-text/v3-explicit] probe failed: file is encrypted or is not a database
      [pragma-text/v2-explicit] probe failed: file is encrypted or is not a database
      [pragma-text/v1-explicit] probe failed: file is encrypted or is not a database
      [pragma-text/custom-fast-kdf] probe failed: file is encrypted or is not a database
      [pragma-text/custom-1k-kdf] probe failed: file is encrypted or is not a database
      [pragma-text/custom-100-kdf] probe failed: file is encrypted or is not a database
      [pragma-text/v4-page4k] probe failed: file is encrypted or is not a database
      [pragma-text/v3-page4k] probe failed: file is encrypted or is not a database
      [pragma-text/v4-page2k] probe failed: file is encrypted or is not a database
      [pragma-text/aes128-no-hmac] probe failed: file is encrypted or is not a database
      [pragma-text/ali-mmkv-style] probe failed: file is encrypted or is not a database
      [pragma-text/dll-default] probe failed: file is encrypted or is not a database
[FAIL] orange.db: tried 2 key(s) × 14 profile(s) × 3 format(s)

[done] 6 db(s) decrypted
[done] matches → c:\Users\li\Desktop\curosr\qianiu\.secrets\key_matches.json

Winner combos:
  profile=          v4-default  format=api-raw         keyLen=4    ×6
```

C. 步骤 2 - conversation 表 schema
C.1 表清单(类型/名字/行数)

| type | name | rows |
|---|---|---|
| table | conversation | 0 |
| table | table_version | 1 |

C.2 完整 CREATE 语句 + columns 列表
```sql
CREATE TABLE conversation (channeltype integer(4) default 0,convcode varchar default '',head_url varchar default '',msg_msgstatus integer(4) default 0,convid_target_id varchar default '',name varchar default '',convid_target_type varchar default '',convid_entityype varchar default '',convid_biztype varchar default '',unreadnumber integer(4) default 0,offsettime integer(8) default 0,draft varchar default '',at_msg_messageId varchar default '',at_msg_clientId varchar default '',at_msg_type integer(4) default 0,msg_content varchar default '',msg_code_messageId varchar default '',msg_sender_id varchar default '',msg_time integer(8) default 0,msg_code_clientId varchar default '',msg_selfstatus integer(4) default 0,msg_msgtype integer(4) default 0,msg_sender_type varchar default '',modifytime integer(8) default 0,remindtype integer(4) default 0,position integer(4) default 0,status integer(4) default 0,ext varchar default '',local_ext varchar default '',i_ccode integer(4) default 0,i_ctarget_id integer(4) default 0,i_ctarget_type integer(4) default 0,UNIQUE (channeltype,convcode));

CREATE TABLE table_version(table_name varchar PRIMARY KEY,version integer(4) default 0);
```

columns:
```text
['channeltype', 'convcode', 'head_url', 'msg_msgstatus', 'convid_target_id', 'name', 'convid_target_type', 'convid_entityype', 'convid_biztype', 'unreadnumber', 'offsettime', 'draft', 'at_msg_messageId', 'at_msg_clientId', 'at_msg_type', 'msg_content', 'msg_code_messageId', 'msg_sender_id', 'msg_time', 'msg_code_clientId', 'msg_selfstatus', 'msg_msgtype', 'msg_sender_type', 'modifytime', 'remindtype', 'position', 'status', 'ext', 'local_ext', 'i_ccode', 'i_ctarget_id', 'i_ctarget_type']
```

C.3 样本行(关键 ⚠️ 安全脱敏)
本次使用 `--sample-rows 0`,未输出任何样本行。

D. 步骤 3 - group / profile_relation 结构(只看 schema 不看数据)
```sql
-- group-1.db
CREATE TABLE FtsShardingId(table_name TEXT PRIMARY KEY, sharding_id INTEGER);
CREATE TABLE FtsTableVersion(table_name TEXT PRIMARY KEY, version_hash TEXT);
CREATE VIRTUAL TABLE HASH_0387ca10db00810e87d9b724a8bfa8cf_fts USING fts5(channeltype, groupid, isingroup, nickname, displayname, servertime, searchtag, tokenize="mobile fields_explain 'one,one,one,name,name,one,text'");
CREATE TABLE 'HASH_0387ca10db00810e87d9b724a8bfa8cf_fts_config'(k PRIMARY KEY, v) WITHOUT ROWID;
CREATE TABLE 'HASH_0387ca10db00810e87d9b724a8bfa8cf_fts_content'(id INTEGER PRIMARY KEY, c0, c1, c2, c3, c4, c5, c6);
CREATE TABLE 'HASH_0387ca10db00810e87d9b724a8bfa8cf_fts_data'(id INTEGER PRIMARY KEY, block BLOB);
CREATE TABLE 'HASH_0387ca10db00810e87d9b724a8bfa8cf_fts_docsize'(id INTEGER PRIMARY KEY, sz BLOB);
CREATE TABLE 'HASH_0387ca10db00810e87d9b724a8bfa8cf_fts_idx'(segid, term, pgno, PRIMARY KEY(segid, term)) WITHOUT ROWID;
CREATE VIRTUAL TABLE HASH_8694d347afa1cdade02c45be8bafdf7d_fts USING fts5(channeltype, biztype, isdeleted, displayname, servertime, searchtag, tokenize="mobile fields_explain 'one,one,one,name,one,text'");
CREATE TABLE 'HASH_8694d347afa1cdade02c45be8bafdf7d_fts_config'(k PRIMARY KEY, v) WITHOUT ROWID;
CREATE TABLE 'HASH_8694d347afa1cdade02c45be8bafdf7d_fts_content'(id INTEGER PRIMARY KEY, c0, c1, c2, c3, c4, c5);
CREATE TABLE 'HASH_8694d347afa1cdade02c45be8bafdf7d_fts_data'(id INTEGER PRIMARY KEY, block BLOB);
CREATE TABLE 'HASH_8694d347afa1cdade02c45be8bafdf7d_fts_docsize'(id INTEGER PRIMARY KEY, sz BLOB);
CREATE TABLE 'HASH_8694d347afa1cdade02c45be8bafdf7d_fts_idx'(segid, term, pgno, PRIMARY KEY(segid, term)) WITHOUT ROWID;
CREATE TABLE full_sync_info_v1(tblName text primary key, bFullSync interger);
CREATE TABLE sql_tbl_delta_v1(tblName text, sql_task text, fts_rowid INTEGER);
CREATE TABLE sql_tbl_full_v1(tblName text, sql_task text, biz_rowid_lower INTEGER, biz_rowid_upper INTEGER);

-- profile_relation-1.db
CREATE TABLE FtsShardingId(table_name TEXT PRIMARY KEY, sharding_id INTEGER);
CREATE TABLE FtsTableVersion(table_name TEXT PRIMARY KEY, version_hash TEXT);
CREATE VIRTUAL TABLE HASH_baa99fb502eaa8a332a3fc4fcfdf9541_fts USING fts5(channeltype, createtime, biztype, usernick, targetremarkname, searchtag, tokenize="mobile fields_explain 'one,one,one,name,name,text'");
CREATE TABLE 'HASH_baa99fb502eaa8a332a3fc4fcfdf9541_fts_config'(k PRIMARY KEY, v) WITHOUT ROWID;
CREATE TABLE 'HASH_baa99fb502eaa8a332a3fc4fcfdf9541_fts_content'(id INTEGER PRIMARY KEY, c0, c1, c2, c3, c4, c5);
CREATE TABLE 'HASH_baa99fb502eaa8a332a3fc4fcfdf9541_fts_data'(id INTEGER PRIMARY KEY, block BLOB);
CREATE TABLE 'HASH_baa99fb502eaa8a332a3fc4fcfdf9541_fts_docsize'(id INTEGER PRIMARY KEY, sz BLOB);
CREATE TABLE 'HASH_baa99fb502eaa8a332a3fc4fcfdf9541_fts_idx'(segid, term, pgno, PRIMARY KEY(segid, term)) WITHOUT ROWID;
CREATE TABLE blacklist (channeltype integer(4) default 0,targetid varchar default '',targettype varchar default '',biztype varchar default '',relationtype varchar default '',mode interger(4) default 0,status interger(4) default 0,createtime interger(8) default 0,modifytime interger(8) default 0,expiretime interger(8) default 0,ext varchar default '',UNIQUE (channeltype,targetid,targettype,biztype,relationtype,mode));
CREATE TABLE full_sync_info_v1(tblName text primary key, bFullSync interger);
CREATE TABLE profile (channeltype integer(4) default 0,targetId varchar default '',birth integer(8) default 0,nick varchar default '',displayName varchar default '',avatarURL varchar default '',gender integer(4) default -1,modifyTime integer(8) default 0,serverTime integer(8) default 0,signature varchar default '',targetType varchar default '',bizType varchar default '',extInfo varchar default '', UNIQUE (targetId, targetType, bizType));
CREATE TABLE relation (channeltype integer(4) default 0,usernick varchar default '',biztype varchar default '',targetid varchar default '',targettype varchar default '',isblack integer(4) default 0,createtime integer(8) default 0,relationtype varchar default '',targetremarkname varchar default '',simplespells varchar default '',fullspell varchar default '',groupid integer(8) default 0,modifytime integer(8) default 0,extinfo varchar default '',searchtag varchar default '', UNIQUE (channeltype,isblack,targetid,targettype,biztype,relationtype));
CREATE TABLE relation_group (channeltype integer(4) default 0,groupid interger(8) default 0,relationtype varchar default '',groupname varchar default '',parentid interger(8) default 0,ext varchar default '',UNIQUE (channeltype,relationtype,groupid));
CREATE TABLE relation_verify (channeltype integer(4) default 0,targetid varchar default '',targettype varchar default '',biztype varchar default '',relationtype varchar default '',direction integer(4) default 0,verifytype integer(4) default 0,verifymsg varchar default '',status interger(4) default 0,createtime interger(8) default 0,ext varchar default '',UNIQUE (channeltype,targetid,targettype,biztype,relationtype,direction));
CREATE TABLE sql_tbl_delta_v1(tblName text, sql_task text, fts_rowid INTEGER);
CREATE TABLE sql_tbl_full_v1(tblName text, sql_task text, biz_rowid_lower INTEGER, biz_rowid_upper INTEGER);
CREATE TABLE table_version(table_name varchar PRIMARY KEY,version integer(4) default 0);
```

E. 错误 / 异常
- 首次执行 `--list-roots` 时出现控制台编码报错: `UnicodeEncodeError: 'gbk' codec can't encode character '\u2713'`
- 已通过设置 `PYTHONIOENCODING=utf-8` 解决,后续步骤均成功

F. 等待 Claude 下一步
