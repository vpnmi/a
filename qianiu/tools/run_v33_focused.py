"""
v33 focused:针对 v32 暴露的线索做精准反汇编 + 运行时 dump。
不需要消息流量、不需要 PID winner、不需要操作时序。

用法:
    python tools/run_v33_focused.py <PID>
"""

import frida
import sys
import time
import json
from pathlib import Path

if len(sys.argv) < 2:
    print("Usage: python run_v33_focused.py <PID>", file=sys.stderr)
    sys.exit(1)

pid = int(sys.argv[1])
here = Path(__file__).parent
out_dir = here / "out"
out_dir.mkdir(exist_ok=True)
ts_ = int(time.time())
log_path = out_dir / f"focused_{pid}_v33_{ts_}.log"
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
script_src = (here / "probe_v33_focused.js").read_text(encoding="utf-8")
script = session.create_script(script_src)
script.on("message", on_message)
script.load()
api = getattr(script, "exports_sync", None) or script.exports

time.sleep(6)

tee("\n========== cbCandidates ==========")
try:
    cands = api.cb_candidates() or []
    tee(json.dumps(cands, indent=2, ensure_ascii=False))
except Exception as e:
    tee(f"[!] cbCandidates failed: {e}")

tee("\n========== disasmResults summary ==========")
try:
    res = api.disasm_results() or {}
    for name, info in res.items():
        stores = info.get("stores", [])
        tee(f"\n--- {name} (libaccs+{info.get('rva')}) ---")
        tee(f"  reg-map: {json.dumps(info.get('regMap'), ensure_ascii=False)}")
        tee(f"  stores ({len(stores)}):")
        for s in stores:
            tee(f"    {s.get('insOff')}  [{s.get('baseTag')}{s.get('offset')}] ← {s.get('valTag')}    ({s.get('raw')})")
except Exception as e:
    tee(f"[!] disasmResults failed: {e}")

time.sleep(1)
tee(f"\n[*] log saved: {log_path}")
log_fp.close()
session.detach()
