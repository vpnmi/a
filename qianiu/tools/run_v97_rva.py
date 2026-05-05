"""
9.97 RVA 反查:用任意一个加载 libaccs.dll 的 PID,通过导出表反查关键函数 RVA。
不依赖 PID 是不是真承载者,只要 libaccs.dll 加载就行。

用法:
    python tools/run_v97_rva.py <PID>

推荐 PID:任意 AliWorkbench(69680/69644)— 9.96 经验
"""

import frida
import sys
import time
import json
from pathlib import Path

if len(sys.argv) < 2:
    print("Usage: python run_v97_rva.py <PID>", file=sys.stderr)
    sys.exit(1)

pid = int(sys.argv[1])
here = Path(__file__).parent
out_dir = here / "out"
out_dir.mkdir(exist_ok=True)
ts_ = int(time.time())
log_path = out_dir / f"v97_rva_{pid}_{ts_}.log"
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
script_src = (here / "probe_v97_rva.js").read_text(encoding="utf-8")
script = session.create_script(script_src)
script.on("message", on_message)
script.load()
api = getattr(script, "exports_sync", None) or script.exports

time.sleep(3)

tee("\n========== libaccs RVA mapping (JSON) ==========")
try:
    r = api.libaccs()
    tee(json.dumps(r, indent=2, ensure_ascii=False))
except Exception as e:
    tee(f"[!] libaccs() failed: {e}")

tee("\n========== wtnet RVA mapping (JSON) ==========")
try:
    r = api.wtnet()
    tee(json.dumps(r, indent=2, ensure_ascii=False))
except Exception as e:
    tee(f"[!] wtnet() failed: {e}")

time.sleep(1)
tee(f"\n[*] log saved: {log_path}")
log_fp.close()
session.detach()
