"""
v32 disasm deep:200 条 + reg-rename 跟踪 + 递归 1 层 callee。

用法:
    python tools/run_v32_disasm_deep.py <PID>
"""

import frida
import sys
import time
import json
from pathlib import Path

if len(sys.argv) < 2:
    print("Usage: python run_v32_disasm_deep.py <PID>", file=sys.stderr)
    sys.exit(1)

pid = int(sys.argv[1])
here = Path(__file__).parent
out_dir = here / "out"
out_dir.mkdir(exist_ok=True)
ts_ = int(time.time())
log_path = out_dir / f"disasm_deep_{pid}_v32_{ts_}.log"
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
script_src = (here / "probe_v32_disasm_deep.js").read_text(encoding="utf-8")
script = session.create_script(script_src)
script.on("message", on_message)
script.load()
api = getattr(script, "exports_sync", None) or script.exports

time.sleep(8)

tee("\n========== results JSON ==========")
try:
    res = api.results()
    tee(json.dumps(res, indent=2, ensure_ascii=False))
except Exception as e:
    tee(f"[!] results() failed: {e}")

tee("\n========== summary: cb-store candidates ==========")
try:
    res = api.results()
    cb_candidates = []
    for name, info in res.items():
        for s in info.get("stores", []):
            if s.get("valTag") == "cb*":
                cb_candidates.append({"src": name, "depth": 0, **s})
        for callee in info.get("followedCallees", []):
            for s in callee.get("stores", []):
                # callee 没 reg map,但如果 store 的 val 是 rdx/rbx/rdi 这种参数寄存器形式,可能是 cb
                if s.get("valReg") in ["rdx", "rbx", "rdi", "rsi", "r12", "r13", "r14", "r15"]:
                    cb_candidates.append({"src": f"{name}.{callee['name']}", "depth": 1, **s})

    if cb_candidates:
        tee(f"[★] 找到 {len(cb_candidates)} 个 cb 候选 store(包括子函数):")
        for c in cb_candidates:
            tee(f"  [{c['src']}]  {c['insOff']}  [{c['baseTag']}{c['offset']}] ← {c['valTag']}  (raw: {c['raw']})")
    else:
        tee(f"[!] 0 cb 候选 store 找到")
        tee(f"    next: 看完整 stores 列表,人工挑可能是 cb 的(往往是 mov [reg+imm], rbx 模式)")
except Exception as e:
    tee(f"[!] summary failed: {e}")

time.sleep(1)
tee(f"\n[*] log saved: {log_path}")
log_fp.close()
session.detach()
