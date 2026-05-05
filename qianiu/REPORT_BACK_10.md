# Qianniu libaim 宿主定位报告 (Round 10)

## A. 静态扫描 (find_libaim_host.py)
```text
[+] scanning: D:\软件安装\千牛\9.96.00N
[+] 151 binaries to scan

=== Top 10 suspects (by static-sqlite + libaim markers) ===

[132.3] libcef.dll
[ 40.7] AppBiz.dll
[ 30.0] MessageSDKBiz.dll
[ 13.9] sqlite3.dll
[ 12.9] MessageSDKModel.dll
[  7.1] aim.dll
[  6.0] FTSEngine.dll
[  4.3] prgdb.dll
[  3.1] UTForPC.dll
[  2.0] gwsdk.dll

=== Diagnosis ===
Binaries with `sqlite3_prepare_v2` string occurring 3+ times = likely STATIC link:
  (none)

Binaries containing 'im.sqlite' string = libaim host:
  ★ MessageSDKBiz.dll  (im.sqlite ×0, libaim ×5)
```

### A.1 嫌疑排行
| DLL | 分数 | im.sqlite 出现 | sqlite3_prepare_v2 出现 |
|---|---:|---:|---:|
| MessageSDKBiz.dll | 30.0 | 0 | 0~1（未达 3+） |
| MessageSDKModel.dll | 12.9 | 0 | 1 |
| aim.dll | 7.1 | 0 | 1 |
| AppBiz.dll | 40.7 | 0 | 0 |

### A.2 强嫌疑(同时出现 im.sqlite + sqlite3_*)
DLL 名: **暂无同时强命中项（静态结果偏弱）**  
当前静态偏向：`MessageSDKBiz.dll`（libaim 标记最强）

## B. 动态 file_io 追踪
### B.1 启动 + hook 状态
```text
Qianniu File I/O Tracer
pid=68496  Frida=17.9.1
[+] hooked kernel32!CreateFileW
[+] hooked kernel32!WriteFile
[+] hooked kernel32!ReadFile
[*] Tracing file I/O on filtered paths.
```

### B.2 用户操作 + Frida 输出片段
- 切换店铺 / 打开客户聊天 / 发送测试消息（用户已执行）
- 采集日志节选（账号 ID 已脱敏）：
```text
[OPEN]  ...\MessageSDK\libaim\lwp\runtime_cache.json
        callers: Aliworkbench.exe!...
[WRITE] ...\MessageSDK\libaim\lwp\runtime_cache.json
        callers: Aliworkbench.exe!...
[OPEN]  ...\MessageSDK\libaim\***9233@cntaobao\sync
        callers: Aliworkbench.exe!GetLwpManager...
[OPEN]  ...\MessageSDK\libaim\***9233@cntaobao\sync\sync
        callers: Aliworkbench.exe!GetLwpManager...
```

### B.3 每个文件的写入主模块统计(★ 关键)
```text
=== OPEN events: 9 ===
=== WRITE events: 1 ===
=== READ events: 0 ===

Top OPEN by first caller module:
  Aliworkbench.exe          opens  sync                                     x8
  Aliworkbench.exe          opens  runtime_cache.json                       x1

Top WRITE by first caller module:
  Aliworkbench.exe          writes runtime_cache.json                       x1 total=0.1 KB

im.sqlite OPEN hits: 0
message-*.db OPEN hits: 0
```

### B.4 关键判断
im.sqlite 由哪个 DLL 写入(callers 第一个用户模块): **未捕获到**  
message-*.db 由哪个 DLL 写入: **未捕获到**  
这两者是同一个 DLL 吗: **无法判断**

## C. 综合结论
libaim 宿主嫌疑最大的 DLL: **MessageSDKBiz.dll（静态）**  

依据:
- 静态扫描分数: `MessageSDKBiz.dll = 30.0`，且 `libaim` 标记最高
- 动态 file_io 仅捕获到 `runtime_cache.json/sync`，尚未命中 `im.sqlite/message-*.db`

## D. 异常
- Frida 会话中出现 `Process terminated`，导致采样提前结束
- 本轮动态数据不足，关键目标文件未命中

## E. 等待 Claude
