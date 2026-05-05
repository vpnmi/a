# 千牛 AI 客服 — 工具集

侦察阶段产出。所有脚本被动观察,不写入千牛进程内存,不修改业务逻辑,目的只有两个:**搞清协议入口** + **拿到本地数据库密钥**。

## 目录

| 文件 | 用途 | 依赖 |
|------|------|------|
| `probe_qianniu.js` | Frida 探测脚本(SQLCipher key + 模块导出 + CEF + 反反调试) | frida-tools |
| `read_qn_db.py`    | 离线读 SQLCipher 加密的消息库 | pysqlcipher3 |
| `probe_cef.py`     | 检测/启用千牛 CEF 远程调试,枚举 webview | requests |
| `analyze_aim.py`   | aim.dll 静态分析(导出/字符串/可疑函数 RVA) | pefile, capstone |

## 安装依赖

```powershell
python -m pip install frida-tools pefile capstone requests
# Windows 上 pysqlcipher3 没预编译轮子,推荐改用 sqlcipher3-binary 或 sqlite3 + sqlcipher CLI
python -m pip install sqlcipher3-binary
```

## 推荐执行顺序

1. **先静态分析**:`python analyze_aim.py`
   - 不需要千牛运行,直接给出 `aim.dll` 等模块的导出函数和可疑 RVA
2. **再动态侦察**:`frida -n AliWorkbench.exe -l probe_qianniu.js`
   - 千牛运行后,触发收发消息,等 SQLCipher 密钥被打印
   - 同时会保存每个 IM DLL 的完整导出列表到 `exports_<dll>.txt`
3. **离线验证**:`python read_qn_db.py --key <hexkey> --db <conversation-0.db>`
   - 把 1/2 拿到的 key 喂进去,导出消息为 JSON
4. **可选**:`python probe_cef.py`
   - 看千牛能不能开 CEF DevTools,如果能,聊天面板 JS hook 是另一条独立通路

## 关键路径

- 安装目录: `D:\软件安装\千牛\9.91.00N\`
- 数据目录: `C:\Users\li\AppData\Roaming\aliwangwangData\`
- 消息库:   `aliwangwangData\MessageSDK\2\<account_hash>\conversation-N.db`

## 注意

- `AlibabaProtect` 是后台服务进程(独立 exe),会扫描其它进程做检测。Frida 通常能过,但**禁止**在脚本里 hook 它自己,以及禁止主动反 hook AlibabaProtect 的检测函数 — 那会被记为对抗行为
- 数据库 WAL 模式:读时优先打开 `*.db`,但若有 `*.db-wal`,需要做 checkpoint 后再读,或者用同样的 `journal_mode=WAL` 打开
- 千牛升级会替换 `D:\软件安装\千牛\9.9X.00N\` 整个目录,RVA 会变;sqlite3_key 这种导出名稳定
