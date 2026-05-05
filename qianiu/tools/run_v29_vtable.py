"""
v29 MessageReceiveCallback vtable chase + 三段验证。

通过 ACCSClient 单例 → 堆 cb 对象 → vptr → vtable → 自动 hook slot 1+。
v28 静态扫给的 ACCSClient::registerPushCb signature 确认 cb 是 polymorphic。

用法:
    python tools/run_v29_vtable.py 53976 [marker]
"""

import frida
import sys
import time
import json
from pathlib import Path

if len(sys.argv) < 2:
    print("Usage: python run_v29_vtable.py <PID> [marker]", file=sys.stderr)
    sys.exit(1)

pid = int(sys.argv[1])
marker = sys.argv[2] if len(sys.argv) > 2 else "QNRECON-V29-VTABLEMARKER-13579"

here = Path(__file__).parent
out_dir = here / "out"
out_dir.mkdir(exist_ok=True)
ts_ = int(time.time())
log_path = out_dir / f"vtable_{pid}_v29_{ts_}.log"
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
script_src = (here / "probe_v29_vtable_chase.js").read_text(encoding="utf-8")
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
          f"     vtable slot 在这里 fire = 入站咽喉真正定位")

tee("\n========== final snapshot ==========")
snap = api.snapshot()

tee("cbCandidates(发现的 cb 对象 + vtable):")
tee(json.dumps(snap.get("cbCandidates", []), indent=2, ensure_ascii=False))

stats = snap.get("hookStats", {})
tee("\nhookStats:")
for hook, info in stats.items():
    extra = ""
    if "vtableMod" in info:
        extra = f"  [vtable {info.get('vtableMod')}+{info.get('vtableRva')} slot {info.get('slotIdx')} → {info.get('fnMod')}+{info.get('fnRva')}]"
    tee(f"  {hook}: count={info.get('count')}  accs_hits={info.get('accsHits')}  marker_hits={info.get('markerHits')}{extra}")

tee("\nlabelHookCounts:")
tee(json.dumps(snap.get("labelHookCounts", {}), indent=2, ensure_ascii=False))

# Diff
tee("\n========== diff analysis ==========")
counts = snap.get("labelHookCounts", {})
phases = ["idle", "send-out", "recv-in"]
hooks = list(stats.keys())
header = f"{'hook':<60}" + "".join(f"{p:<14}" for p in phases) + "Δ(recv-idle)"
tee(header)
recv_winners = []
for h in hooks:
    line = f"{h:<60}"
    vals = []
    for p in phases:
        v = counts.get(p, {}).get(h, 0)
        vals.append(v)
        line += f"{v:<14}"
    delta = vals[2] - vals[0]
    line += f"{delta}"
    tee(line)
    if h.startswith("cb") and delta >= 3:
        recv_winners.append((h, delta, vals))

# 详细 sample
tee("\n========== detailed samples ==========")
for hook in hooks:
    try:
        samples = api.samples(hook) or []
        if not samples:
            continue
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
    tee(f"[★★★] MARKER 在 vtable slot 命中 — 入站咽喉 + 正文位置全锁定")
    for h, c in sorted(marker_winners, key=lambda x: -x[1]):
        tee(f"        {h}: marker_hits = {c}")
elif accs_winners:
    tee(f"[★★] vtable slot 拿到 ACCS 字段(双编码命中)")
    for h, c in sorted(accs_winners, key=lambda x: -x[1]):
        tee(f"        {h}: accs_hits = {c}")
elif recv_winners:
    tee(f"[★] vtable slot recv 独涨 但 args 仍封装")
    for h, d, _ in recv_winners:
        tee(f"        {h}: Δ = {d}")
elif not snap.get("cbCandidates"):
    tee(f"[!] 0 cb candidates 找到 — ACCSClient 单例里没看到 vptr 模式")
    tee(f"    可能 cb 在更深层(成员对象的成员)或者用 std::function 不暴露 vptr")
else:
    tee(f"[!] cb candidates 找到了({len(snap.get('cbCandidates'))} 个),但 hook 后 0 fire")
    tee(f"    挑的 vtable 不是入站消息处理 — 试更多 slot 或别的 cb 候选")

time.sleep(2)
tee(f"\n[*] log saved: {log_path}")
log_fp.close()
session.detach()
