"""
v31 disasm:静态反汇编 libaccs 的 register 函数,定位 cb offset。

不依赖消息流量、不依赖时序、不需要 PID winner。任何加载 libaccs 的 PID 都行。
30 秒跑完。

用法:
    python tools/run_v31_disasm.py <PID>
"""

import frida
import sys
import time
import json
from pathlib import Path

if len(sys.argv) < 2:
    print("Usage: python run_v31_disasm.py <PID>", file=sys.stderr)
    sys.exit(1)

pid = int(sys.argv[1])
here = Path(__file__).parent
out_dir = here / "out"
out_dir.mkdir(exist_ok=True)
ts_ = int(time.time())
log_path = out_dir / f"disasm_{pid}_v31_{ts_}.log"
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
script_src = (here / "probe_v31_disasm.js").read_text(encoding="utf-8")
script = session.create_script(script_src)
script.on("message", on_message)
script.load()
api = getattr(script, "exports_sync", None) or script.exports

# 让 console.log 全部 flush
time.sleep(5)

tee("\n========== results JSON (compact) ==========")
try:
    res = api.results()
    tee(json.dumps(res, indent=2, ensure_ascii=False))
except Exception as e:
    tee(f"[!] results() failed: {e}")

tee("\n========== summary ==========")
try:
    res = api.results()
    for name, info in res.items():
        stores = info.get("stores", [])
        if stores:
            tee(f"[★] {name} (libaccs+0x{info.get('rva'):x}) 找到 {len(stores)} 个 STORE-TO-THIS:")
            for s in stores:
                tee(f"      {s.get('off')}: {s.get('mnem')} {s.get('op')}")
        else:
            tee(f"    {name}: no STORE-TO-THIS captured")
except Exception:
    pass

time.sleep(1)
tee(f"\n[*] log saved: {log_path}")
log_fp.close()
session.detach()
