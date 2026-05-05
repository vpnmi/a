# 千牛 9.91.00N 逆向地图(静态分析产出)

## 1. 技术栈确认

| 层 | 模块 | 类/命名空间 |
|----|------|-----|
| UI 主壳 | Qt5 | (Qt5Core/Gui/Widgets) |
| 嵌入网页 | CEF (libcef.dll 200MB) | Chromium ~100+ |
| **IM 业务层** | aim.dll | `alibaba::ark::AIM*` |
| **网络协议层** | aim.dll(同进程) | `gaea::lwp::*`(自研 LWP 协议) |
| **长连接通道** | libaccs.dll | `ACCSClient`(导出) |
| **HTTP/MTOP** | Mtop4Win.dll | `MtopService` / `NetworkManager`(导出) |
| 本地存储 | sqlite3.dll **+ SQLCipher** | aim.dll 直接 import `sqlite3_key` |
| 全文搜索 | aim.dll FTS5 引擎 | `sqlite3_fts5_*` 自定义函数 |
| 多账号登录 | Mtop4Win.dll | `IMultiAccountRemoteLogin` |

PDB 路径泄漏(在 `aim_strings.txt` 第 31 行):
```
D:\Visual-Studio-Projects\Multiple\ark\win_out\release_x64\aim.dll.pdb
```
内部代号 = **ark**

## 2. 关键类层次(命名空间 `alibaba::ark::`)

### 消息核心
- **`AIMMsgServiceImpl`** — 消息业务实现(对应 `IMessageMgr` 接口)
  - `SendMessage` ← 发送入口
  - `OnReceived` ← 接收入口
  - `HandleSendMsgSuccess` / `HandleSendMsgFailure`
  - `RecallMessage` / `ResendMessage` / `ForwardMessage` / `DeleteMessage`
  - `GetLocalMessage` / `GetLocalMessages` / `GetLocalPagingMessages`
  - `GetRemoteMessages` / `ListRemoteMsgs`
  - `SyncNewMsg` / `SyncRemoteMessages` / `SyncMsgRecall` / `SyncMsgReceiverReadStatus`
  - `UpdateMessageToRead` / `UpdateLocalExtension`

- **`AIMMsgDBAccessor`** — 消息数据库访问(SQLite 操作层)
  - `InsertMsg` / `BulkInsertMsg` ← **明文消息落地点!**
  - `BulkQueryMessage` / `QueryMessage` / `QueryLastMessage`
  - `BulkUpdateMsg` / `UpdateMessage` / `UpdateMessageWithLocalId`
  - `BulkDeleteMsg` / `BulkDeleteAllMsg`
  - `BulkMergeMsg` / `MergeMsg`

- **`AIMMsgNotify`** — 监听器注册中心
  - `AddMsgListener` / `RemoveMsgListener` ← **可注入回调**
  - `AddMsgChangeListener` / `RemoveMsgChangeListener`

### 会话与联系人
- `IMConvServiceImpl` — 会话业务
- `IMConvDBAccessor` — 会话 DB(`BulkInsertConversations` / `BulkUpdateUnreadCount` 等)
- `AIMSearchServiceImpl` — 聊天全文搜索
- `AIMUserDataServiceImpl` — 用户数据

### 数据库管理
- `DBManagerImpl::OpenWritterDBConnection` / `OpenReaderDBConnection` — 打开 DB
- `DBServiceBase::CreateDB` / `Init` / `UpgradeDB`
- `IMDBService` / `SyncDBService`

## 3. 网络协议栈(命名空间 `gaea::lwp::`)

### 协议层(Lightweight Protocol over ACCS)
- `UserAgent::SendRequest` / `OnIncomingRequest` ← 顶层入口
- `Session::SendRequest` / `RecvResponseOnLwpConnection`
- `LwpConnection::Send` / `DidRecvOnConnection` / `OnRecvRequest` / `OnRecvResponse`
- `Parser::Parse` ← 协议解码

### 协议模型(从 `RequestHandler<T>` 实例化看出来的 protobuf 类型)
- **`impaas::UserMessageModel`** ← 消息载体
- **`impaas::SendResultModel`** ← 发送响应
- **`impaas::ListUserMessageResultModel`** ← 拉取消息列表
- **`impaas::ForwardResultModel`** ← 转发响应
- `impaas::SingleChatUserConversationModel` / `UserConversationModel`
- `impaas::DeviceStatusContainer` / `AuditResponseModel`
- `gaea::lwp::OAuthModel` ← 鉴权
- `gaeaidl::SyncInfoModel` / `SyncPushPackageModel` ← 推送同步

### ACCS 长连接(`gaea::lwp::AccsVirtualSocket`)
- `__Connect` / `SendData` / `__DidRecvAccsBuf` / `OnError`

### 后端域名(从 libaccs/Mtop4Win 字符串)
| 用途 | 域名 |
|------|------|
| ACCS 长连接(消息推送) | `msgacs.m.taobao.com` |
| MTOP HTTP 网关 | `acs.m.taobao.com` |
| 调度 | `amdc.m.taobao.com` |
| 千牛 Web | `qn.taobao.com` |

## 4. ACCS 客户端(libaccs.dll 直接导出,RVA 已知)

| RVA | 函数 | 说明 |
|-----|------|------|
| 0x1cc0 | `ACCSClient::init` | 初始化 |
| 0x2620 | `ACCSClient::getClient` | 单例 |
| 0x2750 | `ACCSClient::registerPushCb` | **注册推送回调** |
| 0x2af0 | `ACCSClient::registerConnectCb` | 注册连接回调 |
| 0x2b40 | `ACCSClient::bindApp` | 绑定 App |
| 0x2e40 | `ACCSClient::bindUser` | 绑定用户 |
| 0x38a0 | `ACCSClient::sendRequest` | **发送请求** |

## 5. MTOP HTTP(Mtop4Win.dll 直接导出)

| RVA | 函数 |
|-----|------|
| 0x300c0 | `NetworkManager::SendAsyncHttpRequest` |
| 0x2ff70 | `NetworkManager::SendSyncHttpRequest` |
| 0x4870 | `MtopRequest::Create` |

### 业务用到的 MTOP API(部分)
```
mtop.com.taobao.wireless.amp.sync4qianniu    ← 千牛同步
mtop.taobao.amp.im.getconfig                 ← IM 配置
mtop.ali.ww.queryUserIcons                   ← 查头像
mtop.taobao.chatting.group.*                 ← 群聊
mtop.bots.subscribe.relation.*               ← 订阅号
mtop.com.alibaba.cco.*                       ← 客服中心
```

## 6. 本地存储位置

```
C:\Users\li\AppData\Roaming\aliwangwangData\
├── Global.db                              [SQLCipher]
├── appdata\<account>\
│   ├── User.db                            [SQLCipher]
│   ├── orange\orange.db                   [SQLCipher? 配置中心]
│   └── dynamicX_cards\DynamicXStorageNew.db
└── MessageSDK\2\<accountHash>\
    ├── conversation-{0,1,2,3}.db          ← 单聊消息(分库 hash)
    ├── group-{0,1,2,3}.db                 ← 群消息
    └── profile_relation-{0,1,2,3}.db      ← 联系人/资料
```

DB 头第一个字节都是随机字节(非 `SQLite format 3\0`)→ 确认 SQLCipher 加密。

## 7. 攻击面优先级

```
🥇 SQLite key sniff (1 个 hook)
   sqlite3.dll!sqlite3_key  → 拿 key
   → read_qn_db.py 离线读 conversation-*.db  → 增量监听新消息

🥈 高级 IM Hook (string-xref 找 C++ 方法)
   AIMMsgServiceImpl::OnReceived  ← 收消息回调
   AIMMsgDBAccessor::InsertMsg    ← 写库时拿明文
   AIMMsgServiceImpl::SendMessage ← 发消息(可主动调)

🥉 ACCS 网络层 (RVA 已知,直接 hook)
   ACCSClient::sendRequest        ← 出包
   ACCSClient::registerPushCb     ← 入包回调
   (拿到的是 protobuf,不直接是文本)

⚪ MTOP HTTP 包(辅助)
   NetworkManager::SendAsyncHttpRequest  ← 业务 API 调用
```

## 8. 下一步执行计划

1. 跑 `frida -n AliWorkbench.exe -l probe_qianniu_v2.js`
2. 等 `[SQLCIPHER KEY]` 输出(打开千牛 / 切账号会触发)
3. 拿到 key → `python read_qn_db.py --key <hex> --autofind --schema`
4. 看 `conversation-0.db` 表结构 → 确定 message 表字段名(content / sender / timestamp / msgType)
5. 把 `--watch` 改成生产监听器,接 AI 处理 + 回复(回复路径走 UI 注入或 hook `SendMessage`)

## 9. 注意事项

- **AlibabaProtect** 后台守护,Frida attach 时偶尔会触发心跳掉线(重启千牛能恢复)
- 千牛 9.91 → 9.92/9.93 升级会改 `aim.dll` 的 RVA;**string-xref 方案稳定**,RVA 方案需要重对偏移
- 多店铺登录后,会有多个 `MessageSDK\2\<hash>\` 目录,每个店铺一组 DB,key 大概率不同
- WAL 模式下读消息要带 `-wal` / `-shm` 文件,或先 checkpoint
