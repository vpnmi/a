# Qianniu MessageSDKBiz.dll 深度分析 (Round 11)

## A. 步骤 1 - analyze_messagesdkbiz.py 输出摘要

### A.1 各 DLL 总览(按字符串数量排序)
| DLL | size | strings | sql_dml | sqlite_api | libaim | sqlcipher | im_classes |
|-----|------|---------|---------|-----------|--------|-----------|------------|
| AppBiz.dll | 30.39 MB | 72939 | 12 | 0 | 8 | 0 | 2 |
| MessageSDKBiz.dll | 9.85 MB | 14930 | 0 | 0 | 7 | 0 | 1334 |
| MessageSDKModel.dll | 7.40 MB | 11865 | 51 | 19 | 0 | 0 | 470 |
| qnbiz.dll | 4.03 MB | 8181 | 0 | 0 | 0 | 0 | 0 |
| qnmodel.dll | 3.77 MB | 6710 | 14 | 0 | 0 | 0 | 0 |

### A.2 sql_dml 段(最关心:有 INSERT INTO message 吗)
```text
[MessageSDKModel.dll]
INSERT OR IGNORE INTO conversation (%s) VALUES (%s)
SELECT %s FROM message WHERE (%s) AND channeltype = %d ORDER BY %s LIMIT %d
SELECT %s FROM message WHERE (%s) AND channeltype = %d
UPDATE message SET selfstate=%d WHERE selfstate <> %d
UPDATE message SET selfstate=%d WHERE %s
SELECT rowid,%s FROM message WHERE (%s) AND channeltype = %d
INSERT OR IGNORE INTO message (channeltype, i_ccode, i_tag, i_msgid, i_clientid, uniqid, msgid, clientid, sortedtime, sendtime, msgstatus, modifytime, sender, receiver, convcode, ...)

[AppBiz.dll]
insert or replace into dxtemplateinfo (id,record,time) values (:id,:record,:time)
insert or replace into dxlayoutinfo (id,record,time) values (:id,:record,:time)
insert or replace into dxrebaseinfo (key,value) values (:key,:value)
replace into key2value (key, value) values (:key,:value)
UPDATE cache SET last_visit_time = CURRENT_TIMESTAMP, visit_count = visit_count + 1 WHERE type = ? AND key = ?
REPLACE INTO cache (type, key, value, last_update_time) VALUES (?, ?, ?, CURRENT_TIMESTAMP)

[qnmodel.dll]
replace into filedownloadrecords (...)
replace into quickphrases (...)
replace into quickphrasegroups (...)
insert into teamsln (slnid, teamdata, personaldata) values (...)
```

### A.3 libaim_paths 段
```text
[MessageSDKBiz.dll] libaim_paths (7 hits)
libaim
@cntaobao
failed to create path for libaim
create path for libaim
use pathDataDir for libaim
../../source/biz/impaas/impaas/LibAIMLoad.cpp
invalid libaim bin!!

[AppBiz.dll] libaim_paths (8 hits)
(\d+\.\d+-\d+\.\d+#\d+@cntaobao)\s+start\s+(\d+)
(\d+\.\d+-\d+\.\d+#\d+@cntaobao)\s+end\s+(\d+)
...（主要是日志/正则串）
```

### A.4 sqlite_api_strings 段
```text
[MessageSDKModel.dll] sqlite_api_strings (19 hits)
sqlite3_prepare_v2
sqlite3_bind_int / sqlite3_bind_int64 / sqlite3_bind_text / sqlite3_bind_text16
sqlite3_step / sqlite3_finalize / sqlite3_exec / sqlite3_open_v2 / sqlite3_key
sqlite3_column_count / sqlite3_column_name / sqlite3_column_bytes / sqlite3_column_double
```

### A.5 sqlite_version 段
未在本轮 `msb_deep.txt` 输出中命中明确 SQLite 版本字符串（如 `3.xx.x`）。

### A.6 im_classes 段
```text
[MessageSDKBiz.dll] im_classes (1334 hits)
messagesdk::CBizMgr::Init
messagesdk::CBizMgr::UnInit
messagesdk::CBizMgr::DeleteSubSDKDataFolder
messagesdk::CBizMgr::AppDidEnterBackground
messagesdk::CBizMgr::AppWillEnterForeground
...

[MessageSDKModel.dll] im_classes (470 hits)
messagesdk::CLazyInitHelper::CheckAndDoInitialize
messagesdk::CDBHealthReporter::ReportImpl
messagesdk::CSyncChannel::OnSyncNotify
messagesdk::CSyncChannel::OnNeedSyncRebase
...

[AppBiz.dll] im_classes (2 hits)
GetMessageSDKMsgMgr(...IMessageMgr...)
GetMessageSDKGroupMgr(...IGroupMgr...)
```

### A.7 send_recv_methods 段
```text
[MessageSDKBiz.dll] send_recv_methods (35 hits)
messagesdk::CMessageBiz::SendMessages
messagesdk::CMessageBiz::UpdateMessage
messagesdk::CDataMessage::UpdateMessage
messagesdk::CSendMessage::SendMessages
messagesdk::CSendMessage::SendMessageRemote
...

[MessageSDKModel.dll] send_recv_methods (9 hits)
messagesdk::CMessageStorage::UpdateMessages
messagesdk::CMessageStorage::UpdateMessagesImp
messagesdk::CIMMsgAdapter::SendMessageRemote
messagesdk::CIMBAMsgAdapter::UpdateMessagesRemote
...
```

### A.8 引用 message/conversation/chat 表名的字符串
```text
[MessageSDKModel.dll]
create table if not exists message (...)
CREATE INDEX IF NOT EXISTS message_index00 ...
UPDATE message SET selfstate=%d WHERE %s
DELETE FROM message WHERE %s
SELECT COUNT(*) AS msgcount FROM message WHERE ...
create table if not exists conversation (...)
UPDATE conversation SET unreadnumber = unreadnumber+%d WHERE %s

[MessageSDKBiz.dll]
主要是业务语义字符串（message/conversation/msg），非明显 SQL DML/DDL 模板
```

## B. 步骤 2 - 提取关键发现
```text
手工提取结果（原 one-liner 在 PowerShell 中因转义/编码导致 python -c 失败）：
- MessageSDKModel.dll: sql_dml=51, sqlite_api=19, 包含 INSERT/UPDATE/DELETE message/conversation
- MessageSDKBiz.dll: libaim_paths=7, im_classes=1334, send_recv_methods=35
- AppBiz.dll: libaim_paths=8(多为日志模板), 暴露 GetMessageSDKMsgMgr/GetMessageSDKGroupMgr
```

### B.1 关键判断
哪个 DLL 包含 `INSERT INTO message` 字面串: **MessageSDKModel.dll**  
哪个 DLL 包含 `im.sqlite` 字面串: **未直接命中；libaim/@cntaobao 在 MessageSDKBiz.dll 命中最强**  
哪个 DLL 包含 `sqlite3_prepare_v2` 字面串: **MessageSDKModel.dll**  
→ libaim 宿主推断: **MessageSDKBiz.dll（业务宿主）+ MessageSDKModel.dll（核心存储/SQLite 执行层）**

## C. 步骤 3 - 各 DLL imports 状态
```text
=== MessageSDKBiz imports ===
[aim.dll]  (1 imports)
[messagesdkmodel.dll]  (6 imports)

=== MessageSDKModel imports ===
[sqlite3.dll]  (31 imports)

=== AppBiz imports ===
[messagesdkbiz.dll]  (6 imports)
```

### C.1 推断
import sqlite3.dll 的 DLL: **MessageSDKModel.dll**  
不 import 但承载 IM 业务入口/调度的 DLL: **MessageSDKBiz.dll、AppBiz.dll**

## D. 步骤 4 - MessageSDKBiz RTTI 中 messagesdk:: 类
```text
IDataCallback<...messagesdk...>
InnerCallback<...messagesdk...>
MutiCallback<...messagesdk...>
SharedPtr<Conversation/GroupInfo/Profile/Relation/ResultCode>
UnorderedMapPtr<MsgCode,...>
UnorderedMapPtr<RoamKey@model@messagesdk,...>
...

IMessageBiz@biz@messagesdk
IMessageMgr@biz@messagesdk
IGroupMgr@biz@messagesdk
IGroupBiz@biz@messagesdk
IGroupMemberBiz@biz@messagesdk
IProfileBiz@biz@messagesdk
IProfileMgr@messagesdk
CMessageMgr@messagesdk
CPaasMessageMgr@messagesdk
CProfileMgr@messagesdk
IMsgRoamStorage@model@messagesdk
```

### D.1 推测的 IM 核心接口/实现
接口(I 开头): `IMessageMgr`, `IMessageBiz`, `IGroupMgr`, `IProfileMgr`, `IMsgRoamStorage`  
实现(Impl 形态): 从 RTTI 直接可见 `CMessageMgr`, `CPaasMessageMgr`, `CProfileMgr`（未见大量 `Impl` 后缀命名）

## E. 步骤 5 - MessageSDKModel RTTI 摘录
```text
SearchResultItem<SearchMessage@messagesdk>
SharedPtr<GroupInfo@messagesdk>
SharedPtr<GroupMemberInfo@messagesdk>
SharedPtr<MessageReceiverBrief@messagesdk>
UnorderedMapPtr<MsgCode, MessageReceiverState>
UnorderedMapPtr<RoamKey@model@messagesdk, MsgBoundary/RoamInfo>
UnorderedMapPtr<string, VectorPtr<Message@messagesdk>>
UnorderedMapPtr<int64, Message@messagesdk>
...
```

## F. 异常 / 错误
- 步骤 2 的 `python -c` 单行脚本在 PowerShell 下发生转义/编码问题（`SyntaxError`），已用人工提取替代关键结论。
- 本轮为纯静态分析，无运行时崩溃。

## G. 等待 Claude
