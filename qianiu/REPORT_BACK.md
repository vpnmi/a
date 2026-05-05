# Qianniu Frida Probe 实测报告

## A. 步骤 1 输出 (find_im_pid.ps1)
Scanning Qianniu processes for aim.dll...
PID=  5476  AliRender                 mem=    92MB  [aim+msgsdk+accs+sqlite]
PID=  8016  AliRender                 mem=    42MB  [aim+msgsdk+accs+sqlite]
PID= 21732  AliRender                 mem=   202MB  [aim+msgsdk+accs+sqlite]
PID= 32088  AliRender                 mem=    48MB  [aim+msgsdk+accs+sqlite]
PID= 41428  AliRender                 mem=   120MB  [aim+msgsdk+accs+sqlite]
PID= 53612  AliRender                 mem=    97MB  [aim+msgsdk+accs+sqlite]
PID= 58456  AliRender                 mem=   114MB  [aim+msgsdk+accs+sqlite]
PID= 63772  AliRender                 mem=   114MB  [aim+msgsdk+accs+sqlite]
PID= 63956  AliRender                 mem=   141MB  [aim+msgsdk+accs+sqlite]
PID= 68084  AliRender                 mem=   104MB  [aim+msgsdk+accs+sqlite]
PID= 68188  AliRender                 mem=    50MB  [aim+msgsdk+accs+sqlite]
PID= 68380  AliRender                 mem=    63MB  [aim+msgsdk+accs+sqlite]
PID= 69644  AliRender                 mem=    65MB  [aim+msgsdk+accs+sqlite]
PID= 70772  AliRender                 mem=    45MB  [aim+msgsdk+accs+sqlite]
PID= 70908  AliRender                 mem=   159MB  [aim+msgsdk+accs+sqlite]
PID= 71008  AliRender                 mem=    67MB  [aim+msgsdk+accs+sqlite]
PID= 71588  AliRender                 mem=    42MB  [aim+msgsdk+accs+sqlite]
PID= 71632  AliRender                 mem=    80MB  [aim+msgsdk+accs+sqlite]
PID= 36636  AliWorkbench              mem=   158MB  [aim+msgsdk+accs+sqlite]
PID= 70344  AliWorkbench              mem=   309MB  [aim+msgsdk+accs+sqlite]
PID=  6684  windmillworker            mem=    34MB  (no IM modules)

==> Multiple IM processes (multi-shop): 5476, 8016, 21732, 32088, 41428, 53612, 58456, 63772, 63956, 68084, 68188, 68380, 69644, 70772, 70908, 71008, 71588, 71632, 36636, 70344
==> Pick one shop and run:
    frida -p 5476 -l probe_qianniu_v3.js
    frida -p 8016 -l probe_qianniu_v3.js
    frida -p 21732 -l probe_qianniu_v3.js
    frida -p 32088 -l probe_qianniu_v3.js
    frida -p 41428 -l probe_qianniu_v3.js
    frida -p 53612 -l probe_qianniu_v3.js
    frida -p 58456 -l probe_qianniu_v3.js
    frida -p 63772 -l probe_qianniu_v3.js
    frida -p 63956 -l probe_qianniu_v3.js
    frida -p 68084 -l probe_qianniu_v3.js
    frida -p 68188 -l probe_qianniu_v3.js
    frida -p 68380 -l probe_qianniu_v3.js
    frida -p 69644 -l probe_qianniu_v3.js
    frida -p 70772 -l probe_qianniu_v3.js
    frida -p 70908 -l probe_qianniu_v3.js
    frida -p 71008 -l probe_qianniu_v3.js
    frida -p 71588 -l probe_qianniu_v3.js
    frida -p 71632 -l probe_qianniu_v3.js
    frida -p 36636 -l probe_qianniu_v3.js
    frida -p 70344 -l probe_qianniu_v3.js

选定 IM_PID = 5476
共发现 20 个 IM 进程(多店铺=2,单店铺=1)。

## B. 步骤 2 输出 (Frida v3 attach 前 200 行)

```text
     ____
    / _  |   Frida 17.9.1 - A world-class dynamic instrumentation toolkit
   | (_| |
    > _  |   Commands:
   /_/ |_|       help      -> Displays the help system
   . . . .       object?   -> Display information about 'object'
   . . . .       exit/quit -> Exit
   . . . .
   . . . .   More info at https://frida.re/docs/home/
   . . . .
   . . . .   Connected to Local System (id=local)
Attaching...
======================================================
 Qianniu Probe v3 �� Frida 17 compatible
  pid=5476  arch=x64  ptrSize=8
  Frida=17.9.1
======================================================
[DIAG] total modules=158
[DIAG] IM-related modules in this process:
       libcef.dll  @ 0x7ff9a1830000  size=0xcb61000
       AppBiz.dll  @ 0x7ff9ae3a0000  size=0x1e7d000
       MessageSDKBiz.dll  @ 0x7ff9ed620000  size=0x9de000
       aim.dll  @ 0x7ff9f1dc0000  size=0x6ef000
       MessageSDKModel.dll  @ 0x7ff9f34b0000  size=0x76d000
       libaccs.dll  @ 0x7fface7d0000  size=0x43000
       sqlite3.dll  @ 0x7ffa1aba0000  size=0x100000
[D] IsDebuggerPresent �� 0
[D] CheckRemoteDebuggerPresent neutralized
[A] sqlite3.dll @ 0x7ffa1aba0000 size=0x100000
  [A] hooked sqlite3_open_v2
  [A] hooked sqlite3_open
  [A] hooked sqlite3_open16
  [A] hooked sqlite3_key  \u2705  (now open chats / re-login to trigger)
  [A] hooked sqlite3_key_v2
  [A] hooked sqlite3_exec (filtering PRAGMA)
[C] libaccs.dll @ 0x7fface7d0000
  hooked ACCSClient::sendRequest @ +0x38a0
  hooked ACCSClient::registerPushCb @ +0x2750
  hooked ACCSClient::registerConnectCb @ +0x2af0
  hooked ACCSClient::bindUser @ +0x2e40
[Local::PID::5476 ]-> [B] aim.dll @ 0x7ff9f1dc0000 size=0x6ef000
  [SEND_MSG] FAIL: no LEA xref to string
  [ON_RECEIVED] FAIL: no LEA xref to string
  [INSERT_MSG] FAIL: no LEA xref to string
  [BULK_INSERT] FAIL: no LEA xref to string
  [SYNC_NEW_MSG] FAIL: no LEA xref to string

[*] All initial hooks installed.
[*] Now in Qianniu: switch account / re-login to trigger sqlite3_key.
[*] Or open a new chat conversation �� that may also trigger DB open.
[*] Watching for [SQLCIPHER KEY] output...

```

B.1 关键 hook 状态检查表

| Hook | 状态 |
|---|---|
| sqlite3_key | 挂上 |
| sqlite3_open_v2 | 挂上 |
| sqlite3_exec PRAGMA 过滤 | 挂上 |
| ACCSClient::sendRequest | 挂上 |
| ACCSClient::registerPushCb | 挂上 |
| AIMMsgServiceImpl::SendMessage (string-xref) | FAIL: no LEA xref to string |
| AIMMsgServiceImpl::OnReceived | FAIL: no LEA xref to string |
| AIMMsgDBAccessor::InsertMsg | FAIL: no LEA xref to string |
| AIMMsgDBAccessor::BulkInsertMsg | FAIL: no LEA xref to string |
| AIMMsgServiceImpl::SyncNewMsg | FAIL: no LEA xref to string |

B.2 IM 进程加载的相关模块
[DIAG] IM-related modules in this process:
libcef.dll / AppBiz.dll / MessageSDKBiz.dll / aim.dll / MessageSDKModel.dll / libaccs.dll / sqlite3.dll

C. 步骤 3 触发情况
操作执行: 未在本次会话内收到 GUI 触发动作(切店铺/新会话/注销重登)的可观测结果
触发耗时: 监听约 40 秒后仍未触发

C.1 捕获到的 SQLCipher 密钥事件(仅元数据,hex 不贴)
| # | db 路径 | keyLen | utf8 是否可打印 |
|---|---|---|---|
| 无 | 未触发 | - | - |

hex 已单独保存到:c:\Users\li\Desktop\curosr\qianiu\.secrets\sqlcipher_key.txt(共 0 条)

C.2 触发期间其他相关日志
本次监听期间无新增 [DB.open] / [SEND_MSG] / [ACCS.SEND] / [INSERT_MSG] 命中日志。

D. 错误与异常
Frida 会话最后由工具侧结束(进程退出码 4294967295),未见 probe_qianniu_v3.js 运行时报错堆栈。

E. 建议下一步
等待对方指示
