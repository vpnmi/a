# 千牛 AI 客服启动手册(Cursor 执行)

跟着步骤跑,**每一步贴输出**,卡住别猜,贴报错给 Claude。

工作目录全程:`c:\Users\li\Desktop\curosr\qianiu`

---

## STEP 0 — 健康检查

```powershell
cd c:\Users\li\Desktop\curosr\qianiu
python tools\check_env.py
```

期望末尾打印 `[OK] all checks passed`。任一项 FAIL,装对应依赖后再跑一次。

如果 `[FAIL] frida`:
```powershell
pip install frida
```

如果 `[FAIL] pywin32`:
```powershell
pip install pywin32
python -c "import win32com; print('ok')"
```

如果 `[FAIL] qianniu running`:打开千牛,登录店铺,确认主界面可见,再跑一次 STEP 0。

---

## STEP 1 — 锁定 Qianniu PID

```powershell
python tools\find_winner_pid.py
```

期望输出某个 PID 数字(比如 `49964`)。**把这个数字记下来**,后续要用。

如果脚本超时或没输出 PID,改用:
```powershell
python tools\check_env.py --pid-only
```

把得到的 PID 设到环境变量(只在当前 PowerShell 窗口生效):
```powershell
$env:QN_PID = "替换成你拿到的PID"
echo $env:QN_PID
```

---

## STEP 2 — 启动入站 watcher(终端 A,不要关)

```powershell
python tools\qn_inbound.py
```

**成功标志**(必须看到这 4 行):
```
[qn-inbound] attaching to PID xxxxx
[qn-inbound] probe loaded, waiting for events...
[main] inbound watcher running (my_shops=ALL)
[main] DB: data/qn_sessions.db  •  press Ctrl-C to stop
```

**报错对照表**:

| 报错关键字 | 原因 | 修法 |
|---|---|---|
| `ProcessNotFoundError` | PID 选错或千牛崩了 | 重跑 STEP 1 拿新 PID |
| `TransportError` | Frida 版本不对 | `pip install --upgrade frida` |
| `no Qianniu PID found` | 千牛没运行 | 启动千牛,登录,再跑 |
| `wrong PID — libaccs not loaded` | PID 找的进程不对 | 换 PID,要找加载了 libaccs.dll 的那个 |

**保持终端 A 运行**,再开终端 B。

---

## STEP 3 — 启动 sidebar UI(终端 B)

**新开一个 PowerShell 窗口**:
```powershell
cd c:\Users\li\Desktop\curosr\qianiu
python tools\qn_sidebar.py
```

**成功标志**:
- 屏幕上出现一个橙色顶部 + 白色卡片的小窗,大约 360 像素宽
- 这个窗自动贴在千牛主窗的**左侧**

**没看到窗口的可能**:
- 千牛在屏幕最左边了 → sidebar 跑出屏幕外。把千牛往右拖一点
- 千牛最小化了 → sidebar 自动隐藏。恢复千牛

---

## STEP 4 — 端到端联通验证

**操作**(必须用真实账号):
1. 在千牛聊天列表里随便选一个真实买家
2. 让那个买家(或你买家号)给店铺**发一条消息**

**期望** — 全部满足才算通过:

| # | 在哪看 | 看什么 |
|---|---|---|
| ① | 终端 A | 出现 `[inbound] shop=店名 buyer=买家ID mid=... text=...` 一行 |
| ② | 终端 A | 紧接着出现 `[main][routed] {...}` 一行 |
| ③ | sidebar | 「活跃会话」列表 1-2 秒内出现这个买家 |
| ④ | sidebar | 点击那个买家 → 「最近 10 轮对话」面板显示消息 |
| ⑤ | DB | `python -c "import sqlite3,json; c=sqlite3.connect('data/qn_sessions.db'); print(json.dumps(c.execute('SELECT * FROM messages ORDER BY id DESC LIMIT 3').fetchall(),ensure_ascii=False))"` 看到刚才那条 |

---

## STEP 5 — 手动回复测试

在 sidebar 里:
1. 选中刚才那个会话
2. 在底部「手动回复」输入框打字:`手动测试 v1`
3. 点「发送」

期望:
- 千牛聊天窗自动切到那个买家
- 输入框瞬间出现 `手动测试 v1`
- 按 Enter,消息发出
- 买家号那边收到

如果出错,看 sidebar 状态栏(底部)的报错信息。

---

## 通过判据

5 个 STEP 全过 = 入站 + 出站 + UI + 数据持久 = **全链路打通**,可以接 ai_brain.py。

任何 STEP 卡住,**贴报错 + 贴当前进度**给 Claude,不要自己改代码。
