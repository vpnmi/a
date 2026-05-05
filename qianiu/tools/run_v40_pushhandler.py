"""
v40 push handler endgame:hook libaccs+0x143f0(v39 锁定的 cb_table[5] 上层 push handler)。
入参 6 个,期望某个 args 是入站 LWP 缓冲。

用法:
    python tools/run_v40_pushhandler.py <PID> [marker]
"""

import frida
import sys
import time
import json
from pathlib import Path

if len(sys.argv) < 2:
    print("Usage: python run_v40_pushhandler.py <PID> [marker]", file=sys.stderr)
    sys.exit(1)

pid = int(sys.argv[1])
marker = sys.argv[2] if len(sys.argv) > 2 else "QNRECON-V40-PUSHHANDLER-FINAL"

here = Path(__file__).parent
out_dir = here / "out"
out_dir.mkdir(exist_ok=True)
ts_ = int(time.time())
log_path = out_dir / f"pushhandler_{pid}_v40_{ts_}.log"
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


tee(f"[*] attach pid={pid}  marker={marker!r}")
tee(f"[*] log={log_path}")

session = frida.attach(pid)
script_src = (here / "probe_v40_pushhandler.js").read_text(encoding="utf-8")
script = session.create_script(script_src)
script.on("message", on_message)
script.load()
api = getattr(script, "exports_sync", None) or script.exports

time.sleep(2)

try:
    r = api.set_marker(marker)
    tee(f"[*] set_marker: {r}")
except Exception as e:
    tee(f"[!] set_marker failed: {e}")


def run_phase(name, duration, hint):
    tee(f"\n>>>> phase: {name}  ({duration}s)")
    tee(f"     {hint}")
    api.label(name)
    elapsed = 0
    while elapsed < duration:
        step = min(10, duration - elapsed)
        time.sleep(step)
        elapsed += step
        tee(f"     [{name}] {elapsed}s elapsed...")
    result = api.unlabel()
    counts = result.get("counts", {})
    tee(f"<<<< phase done: {name}  fire counts: {json.dumps(counts, ensure_ascii=False)}")
    return counts


run_phase("idle", 15, "啥也不做")
run_phase("send-out", 25, "店铺号给客户发 1-2 条任意消息")
run_phase("recv-in", 60, f"★★★★★ 第二个号给店铺逐字发: {marker}\n     pushHandler 应直接拿 LWP 入站文本含 marker")

tee("\n========== final snapshot ==========")
snap = api.snapshot()
tee(json.dumps(snap, indent=2, ensure_ascii=False))

tee("\n========== samples ==========")
try:
    samples = api.samples() or []
    tee(f"total: {len(samples)}")
    for s in samples:
        tee(json.dumps(s, indent=2, ensure_ascii=False))
except Exception as e:
    tee(f"[!] samples failed: {e}")

# Verdict
tee("\n========== verdict ==========")
stats = snap.get("stats", {})
sr_count = stats.get("sendRequest", {}).get("count", 0)
ph = stats.get("pushHandler", {})
ph_count = ph.get("count", 0)
ph_accs = ph.get("accsHits", 0)
ph_marker = ph.get("markerHits", 0)

tee(f"sendRequest fire = {sr_count}")
tee(f"pushHandler fire = {ph_count}")
tee(f"pushHandler accs_hits = {ph_accs}")
tee(f"pushHandler marker_hits = {ph_marker}")

if ph_marker > 0:
    tee(f"\n[★★★★★] FULL CLOSURE — MARKER 在 push handler args 命中")
    tee(f"        libaccs+0x143f0 args 含入站 LWP 文本 + marker")
    tee(f"        production 用法:")
    tee(f"        - hook libaccs+0x143f0 → onEnter dump arg(含 marker 的那个)= 入站消息正文")
    tee(f"        - 接 AI → libaccs::sendRequest 注入回复")
    tee(f"        - 自动客服闭环达成")
elif ph_accs > 0:
    tee(f"\n[★★★★] push handler 拿到 ACCS 字段(双编码)")
    tee(f"        看 samples 里 accs 字段定位入站缓冲所在 arg")
    tee(f"        marker 字符可能在更深 deref 里(参数指向的 buffer 内的 ptr 后面)")
elif ph_count > 0:
    tee(f"\n[★★★] push handler fire {ph_count} 次但 args 没 ACCS / marker")
    tee(f"        看 samples 哪个 arg 是 heap 指针,可能需要更深 deref(L2/L3)")
else:
    tee(f"\n[!] push handler 0 fire — libaccs+0x143f0 不在路径")
    tee(f"    可能 cb_table[5] 在不同 session 是别的函数")

time.sleep(2)
tee(f"\n[*] log saved: {log_path}")
log_fp.close()
session.detach()
