"""
v20 RW callback hunter:attach + 启动扫描 + 拉候选 list + tee 日志。
Hook 数 = 0,纯 read-only,5s 内完成。

用法:
    python tools/run_v20_hunt.py <PID>
"""

import frida
import sys
import time
import json
from pathlib import Path

if len(sys.argv) < 2:
    print("Usage: python run_v20_hunt.py <PID>", file=sys.stderr)
    sys.exit(1)

pid = int(sys.argv[1])

here = Path(__file__).parent
out_dir = here / "out"
out_dir.mkdir(exist_ok=True)
ts_ = int(time.time())
log_path = out_dir / f"hunt_{pid}_v20_{ts_}.log"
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
script_src = (here / "probe_v20_rw_cb_hunter.js").read_text(encoding="utf-8")
script = session.create_script(script_src)
script.on("message", on_message)
script.load()

# 启动时探针自动扫,console.log 通过 message handler 流出来
# 给它 3 秒(扫几百 KB RW 段很快)
time.sleep(3)

api = getattr(script, "exports_sync", None) or script.exports

tee("\n========== full candidate list (JSON) ==========")
try:
    cands = api.candidates() or []
    tee(json.dumps(cands, indent=2, ensure_ascii=False))
    tee(f"\n[*] total fn-like candidates: {len(cands)}")
except Exception as e:
    tee(f"[!] candidates() failed: {e}")

# flush message handler
time.sleep(1)

tee(f"\n[*] log saved: {log_path}")
log_fp.close()
session.detach()
