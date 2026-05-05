"""
v19 watch 模式:attach 后立即开始持续 scan_heap_once,每 N 秒一次,直到命中或超时。
人在 watch 期间任意时刻发 marker,某次 scan 命中就立即输出 context + 结束。

跟 run_v19_scan.py 的区别:不需要 trigger 文件,不依赖人工时序。

用法:
    python tools/run_v19_watch.py <PID> [marker] [duration_sec]

例:
    python tools/run_v19_watch.py 65480 QNRECON-V19-MARKER-XYZ791 90
"""

import frida
import sys
import time
import json
from pathlib import Path

if len(sys.argv) < 2:
    print("Usage: python run_v19_watch.py <PID> [marker] [duration_sec]", file=sys.stderr)
    sys.exit(1)

pid = int(sys.argv[1])
marker = sys.argv[2] if len(sys.argv) > 2 else "QNRECON-V19-MARKER-XYZ791"
duration = int(sys.argv[3]) if len(sys.argv) > 3 else 90

here = Path(__file__).parent
out_dir = here / "out"
out_dir.mkdir(exist_ok=True)
ts_ = int(time.time())
log_path = out_dir / f"watch_{pid}_v19_marker_{ts_}.log"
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


tee(f"[*] attach pid={pid} marker={marker!r} duration={duration}s")
tee(f"[*] log={log_path}")

session = frida.attach(pid)
script_src = (here / "probe_v19_marker_scan.js").read_text(encoding="utf-8")
script = session.create_script(script_src)
script.on("message", on_message)
script.load()

api = getattr(script, "exports_sync", None) or script.exports

tee("\n========== rw_summary() ==========")
try:
    summary = api.rw_summary()
    tee(json.dumps(summary, indent=2, ensure_ascii=False))
except Exception as e:
    tee(f"[!] rw_summary failed: {e}")

tee("\n========== watch loop (heap-only quiet) ==========")
tee(f"[*] 现在去发 marker: {marker}")
tee(f"[*] wrapper 立即开始连续 scan_heap_once,持续 {duration}s")
tee(f"[*] 命中后立即停止并 dump context")
tee(f"[*] (heap-only 130MB 单轮 ~3-6s,在 {duration}s 窗口内可扫 15-30 次)")

start = time.time()
attempt = 0
hits = []
while time.time() - start < duration:
    attempt += 1
    t0 = time.time()
    try:
        hits = api.scan_heap_once(marker) or []
    except Exception as e:
        tee(f"[!] scan_heap_once failed: {e}")
        break
    dt = time.time() - t0
    elapsed = time.time() - start
    if hits:
        tee(f"\n[★ HIT  {elapsed:5.1f}s  attempt#{attempt:02d}  scan_dt={dt:.1f}s] hits={len(hits)}")
        break
    else:
        tee(f"[      {elapsed:5.1f}s  attempt#{attempt:02d}  scan_dt={dt:.1f}s] 0 hit")

tee("\n========== result ==========")
if hits:
    tee(f"[*] total hits: {len(hits)}")
    for h in hits:
        tee(json.dumps(h, indent=2, ensure_ascii=False))
else:
    tee(f"[!] {duration}s 内 {attempt} 次 scan 都没命中")
    tee("[*] 可能原因:")
    tee("    a) marker 没真的发到这个 PID(对错店铺/对错号)")
    tee("    b) marker 寿命比 scan 周期(~5s)还短 → 改 v20 用 hook 抓更早的 buffer")
    tee("    c) marker 有非 ASCII 字符进了 utf16,但被 Qt encode 成 utf32 / 别的形式")

    tee("\n[*] 顺手 fallback: full scan once...")
    try:
        full_hits = api.scan_once(marker) or []
        tee(f"[*] full scan hits: {len(full_hits)}")
        for h in full_hits:
            tee(json.dumps(h, indent=2, ensure_ascii=False))
    except Exception as e:
        tee(f"[!] scan_once failed: {e}")

# 给 message handler flush
time.sleep(1)
tee(f"\n[*] log saved: {log_path}")
log_fp.close()
session.detach()
