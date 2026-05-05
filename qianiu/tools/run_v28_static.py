"""
v28 静态导出/符号扫描:列三个核心 DLL 的导出 + symbols,关键字过滤,
输出 HIGH/MED 候选清单给 Claude 挑 hook 目标。

Hook 数 = 0,几秒跑完。

用法:
    python tools/run_v28_static.py 53976
"""

import frida
import sys
import time
import json
from pathlib import Path

if len(sys.argv) < 2:
    print("Usage: python run_v28_static.py <PID>", file=sys.stderr)
    sys.exit(1)

pid = int(sys.argv[1])
here = Path(__file__).parent
out_dir = here / "out"
out_dir.mkdir(exist_ok=True)
ts_ = int(time.time())
log_path = out_dir / f"static_{pid}_v28_{ts_}.log"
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


tee(f"[*] attach pid={pid}")
tee(f"[*] log={log_path}")

session = frida.attach(pid)
script_src = (here / "probe_v28_static_exports.js").read_text(encoding="utf-8")
script = session.create_script(script_src)
script.on("message", on_message)
script.load()
api = getattr(script, "exports_sync", None) or script.exports

# 让 console.log 流出
time.sleep(3)

tee("\n========== HIGH 候选(★★★)==========")
try:
    high = api.high() or []
    tee(f"total: {len(high)}")
    for c in high:
        tee(json.dumps(c, ensure_ascii=False))
except Exception as e:
    tee(f"[!] high() failed: {e}")

tee("\n========== MED 候选(★★)==========")
try:
    med = api.med() or []
    tee(f"total: {len(med)}")
    for c in med[:60]:
        tee(json.dumps(c, ensure_ascii=False))
    if len(med) > 60:
        tee(f"... (+{len(med) - 60} more, see candidates() RPC)")
except Exception as e:
    tee(f"[!] med() failed: {e}")

# 完整数据备份
tee("\n========== full candidates JSON ==========")
try:
    full = api.candidates()
    summary = {}
    for mod, info in full.items():
        summary[mod] = {
            "total_exports": info["totalExports"],
            "total_symbols": info["totalSymbols"],
            "high": len(info["high"]),
            "med": len(info["med"]),
            "low": len(info["low"]),
        }
    tee("summary:")
    tee(json.dumps(summary, indent=2, ensure_ascii=False))
except Exception as e:
    tee(f"[!] candidates() failed: {e}")

time.sleep(1)
tee(f"\n[*] log saved: {log_path}")
log_fp.close()
session.detach()
