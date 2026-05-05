"""
一键 attach + load + rw_summary + 等 marker + scan + tee 到日志。

用法:
    python tools/run_v19_scan.py <PID> [marker]

环境:Frida 17.9.x Python bindings (pip install frida)
"""

import frida
import sys
import time
import json
from pathlib import Path

if len(sys.argv) < 2:
    print("Usage: python run_v19_scan.py <PID> [marker]", file=sys.stderr)
    sys.exit(1)

pid = int(sys.argv[1])
marker = sys.argv[2] if len(sys.argv) > 2 else "QNRECON-V19-MARKER-XYZ789"

here = Path(__file__).parent
out_dir = here / "out"
out_dir.mkdir(exist_ok=True)
ts = int(time.time())
log_path = out_dir / f"run_{pid}_v19_marker_{ts}.log"
log_fp = open(log_path, "w", encoding="utf-8", newline="")


def tee(*args):
    s = " ".join(str(a) for a in args)
    print(s)
    log_fp.write(s + "\n")
    log_fp.flush()


def on_message(message, data):
    if message["type"] == "log":
        tee(message["payload"])
    elif message["type"] == "send":
        tee("[send]", message["payload"])
    elif message["type"] == "error":
        tee("[error]", message.get("description", message))
    else:
        tee("[msg]", message)


tee(f"[*] attach pid={pid} marker={marker!r}")
tee(f"[*] log={log_path}")

session = frida.attach(pid)
script_src = (here / "probe_v19_marker_scan.js").read_text(encoding="utf-8")
script = session.create_script(script_src)
script.on("message", on_message)
script.load()

# Frida 17.x: sync API on script.exports_sync; older fallback to script.exports
api = getattr(script, "exports_sync", None) or script.exports

tee("\n========== rw_summary() ==========")
try:
    summary = api.rw_summary()
    tee(json.dumps(summary, indent=2, ensure_ascii=False))
except Exception as e:
    tee(f"[!] rw_summary failed: {e}")

tee("\n========== marker step ==========")
tee(f"[*] 用第二个号给店铺发这条消息(逐字复制): {marker}")
tee("[*] 消息出现在千牛聊天窗后,触发 scan")

trigger_path = out_dir / "scan_trigger.flag"
# 清掉历史 trigger,免得旧文件立刻触发
if trigger_path.exists():
    try:
        trigger_path.unlink()
    except Exception:
        pass

# Cursor/无交互环境下,sys.stdin.isatty() 不可靠,input() 可能直接 EOF 或立即返回。
# 为保证“先发 marker 再 scan”的时序,统一使用 trigger 文件来启动 scan。
tee(f"[*] 等待 trigger 文件出现(统一模式):")
tee(f"        {trigger_path}")
tee("[*] 在另一个 shell 创建该文件触发 scan(选一种):")
tee(f'        PowerShell:  New-Item -ItemType File "{trigger_path}" -Force')
tee(f'        cmd:         echo. > "{trigger_path}"')
tee("[*] (10 分钟超时,超时后自动 scan)")
deadline = time.time() + 600
poll = 0
while not trigger_path.exists():
    if time.time() > deadline:
        tee("[!] 10 分钟超时,无 trigger,继续 scan")
        break
    time.sleep(0.5)
    poll += 1
    if poll % 60 == 0:
        tee(f"[*] still waiting... ({int(time.time() - (deadline - 600))}s elapsed)")
if trigger_path.exists():
    tee("[*] trigger received, 开始 scan")
    try:
        trigger_path.unlink()
    except Exception:
        pass

tee("\n========== scan_heap() ==========")
hits = []
try:
    hits = api.scan_heap(marker) or []
    tee(f"[*] heap hits: {len(hits)}")
    for h in hits:
        tee(json.dumps(h, indent=2, ensure_ascii=False))
except Exception as e:
    tee(f"[!] scan_heap failed: {e}")

if not hits:
    tee("\n========== scan_quick() (modules-only) ==========")
    try:
        hits = api.scan_quick(marker) or []
        tee(f"[*] module hits: {len(hits)}")
        for h in hits:
            tee(json.dumps(h, indent=2, ensure_ascii=False))
    except Exception as e:
        tee(f"[!] scan_quick failed: {e}")

if not hits:
    tee("\n========== scan() (full RW, slow) ==========")
    try:
        hits = api.scan(marker) or []
        tee(f"[*] full hits: {len(hits)}")
        for h in hits:
            tee(json.dumps(h, indent=2, ensure_ascii=False))
    except Exception as e:
        tee(f"[!] scan failed: {e}")

tee(f"\n[*] done. total hits={len(hits)}")
# 给 message handler 一点时间把 console.log 排队的消息 tee 完
# (sync RPC 期间 Frida 会缓冲 console.log,RPC 结束后异步抵达)
time.sleep(2)
tee(f"[*] log saved: {log_path}")
log_fp.close()
session.detach()
