"""
v27 resolved-thunks 验证。

v26 实证 thunk 在入站路径(recv 7 vs send 2,3.5x 不同步),
但 hook 在 thunk 入口看 args 是 caller 残留;
v27 解 thunk jmp 目标,hook 真函数。

判据修正(v26 bug):用 "Δ(recv-idle) ≥ 3" 单独条件,不再要求 idle ≤ 1。

用法:
    python tools/run_v27_resolved.py 53976 [marker]
"""

import frida
import sys
import time
import json
from pathlib import Path

if len(sys.argv) < 2:
    print("Usage: python run_v27_resolved.py <PID> [marker]", file=sys.stderr)
    sys.exit(1)

pid = int(sys.argv[1])
marker = sys.argv[2] if len(sys.argv) > 2 else "QNRECON-V27-RESMARKER-24680"

here = Path(__file__).parent
out_dir = here / "out"
out_dir.mkdir(exist_ok=True)
ts_ = int(time.time())
log_path = out_dir / f"resolved_{pid}_v27_{ts_}.log"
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
script_src = (here / "probe_v27_resolved.js").read_text(encoding="utf-8")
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


run_phase("idle", 20, "什么都不做")
run_phase("send-out", 25, "店铺号给客户发 1-2 条任意消息")
run_phase("recv-in", 60,
          f"★ 第二个号给店铺逐字发: {marker}\n"
          f"     v27 hook 的是解 thunk 后的真函数,这次 args 应该是真消息缓冲")

tee("\n========== final snapshot ==========")
snap = api.snapshot()

tee("resolveTable:")
tee(json.dumps(snap.get("resolveTable", {}), indent=2, ensure_ascii=False))

stats = snap.get("hookStats", {})
tee("\nhookStats:")
for hook, info in stats.items():
    tee(f"  {hook}: count={info.get('count')}  accs_hits={info.get('accsHits')}  marker_hits={info.get('markerHits')}")

tee("\nlabelHookCounts:")
tee(json.dumps(snap.get("labelHookCounts", {}), indent=2, ensure_ascii=False))

# Diff(修正判据:Δ ≥ 3 + idle ≤ 5,放宽噪声容忍)
tee("\n========== diff analysis ==========")
counts = snap.get("labelHookCounts", {})
phases = ["idle", "send-out", "recv-in"]
hooks = list(stats.keys())
header = f"{'hook':<22}" + "".join(f"{p:<14}" for p in phases) + "Δ(recv-idle)"
tee(header)
recv_winners = []
for h in hooks:
    line = f"{h:<22}"
    vals = []
    for p in phases:
        v = counts.get(p, {}).get(h, 0)
        vals.append(v)
        line += f"{v:<14}"
    delta = vals[2] - vals[0]
    line += f"{delta}"
    tee(line)
    if h.startswith("thunk_") and delta >= 3:
        recv_winners.append((h, delta, vals))

# 详细 sample
tee("\n========== detailed samples ==========")
for hook in hooks:
    try:
        samples = api.samples(hook) or []
        tee(f"\n--- {hook} samples ({len(samples)}) ---")
        for s in samples[:3]:
            tee(json.dumps(s, indent=2, ensure_ascii=False))
    except Exception as e:
        tee(f"[!] samples({hook}) failed: {e}")

# Verdict
tee("\n========== verdict ==========")
marker_winners = [(h, info.get("markerHits", 0)) for h, info in stats.items() if info.get("markerHits", 0) > 0]
accs_winners = [(h, info.get("accsHits", 0)) for h, info in stats.items() if info.get("accsHits", 0) > 0 and h != "sendRequest"]

if marker_winners:
    tee(f"[★★★] MARKER 命中 — 入站正文位置确认")
    for h, c in sorted(marker_winners, key=lambda x: -x[1]):
        tee(f"        {h}: marker_hits = {c}")
        tee(f"        看 detailed samples 里 l1_marker / l2_inner_hits / l3 字段定位精确 deref 路径")
elif accs_winners:
    tee(f"[★★] thunk hook 拿到 ACCS 字段(双编码命中)")
    for h, c in sorted(accs_winners, key=lambda x: -x[1]):
        tee(f"        {h}: accs_hits = {c}")
    tee(f"        v28 加深 deref 找 marker 精确位置")
elif recv_winners:
    tee(f"[★] recv 独涨但 args 没明文")
    for h, d, _ in recv_winners:
        tee(f"        {h}: Δ(recv-idle) = {d}")
    tee(f"        thunk 路径正确但参数仍是封装层。可能需要更深 deref / 改 hook 真函数内部某处")
else:
    tee(f"[!] 没看到 recv 独涨 / ACCS / marker — 这次 v27 也没拿到")
    tee(f"    建议:转向 v28 vtable 1477 候选筛选,或暂停 RE 评估替代方案")

time.sleep(2)
tee(f"\n[*] log saved: {log_path}")
log_fp.close()
session.detach()
