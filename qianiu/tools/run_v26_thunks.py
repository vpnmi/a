"""
v26 thunk-hooks 验证。

不再纠结 cb_aim_507408 / cb_accs_2ada0(已证伪是 FindResource 风格工具函数)。
改 hook 3 个 heap thunk(syncsdkbiz/MessageSDKBiz/MessageSDKModel jmp rel32 入口)。

判据:**recv-in 独涨** — idle 0 fire + send-out 也低 + 只在 recv-in 高 fire。

用法:
    python tools/run_v26_thunks.py 53976 [marker]
"""

import frida
import sys
import time
import json
from pathlib import Path

if len(sys.argv) < 2:
    print("Usage: python run_v26_thunks.py <PID> [marker]", file=sys.stderr)
    sys.exit(1)

pid = int(sys.argv[1])
marker = sys.argv[2] if len(sys.argv) > 2 else "QNRECON-V26-THUNKMARKER-67890"

here = Path(__file__).parent
out_dir = here / "out"
out_dir.mkdir(exist_ok=True)
ts_ = int(time.time())
log_path = out_dir / f"thunks_{pid}_v26_{ts_}.log"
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
script_src = (here / "probe_v26_thunks.js").read_text(encoding="utf-8")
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


run_phase("idle", 20, "什么都不做(基线)")
run_phase("send-out", 25, "店铺号给客户发 1-2 条任意消息(确认 sendRequest 还能 fire)")
run_phase("recv-in", 60,
          f"★ 第二个号给店铺发这条 marker(逐字): {marker}\n"
          f"     这阶段最关键 — 如果某 thunk 在这才 fire,就是入站咽喉")

tee("\n========== final snapshot (compact) ==========")
snap = api.snapshot()
stats = snap.get("hookStats", {})
tee("hookStats:")
for hook, info in stats.items():
    tee(f"  {hook}: count={info.get('count')}  accs_hits={info.get('accsHits')}  marker_hits={info.get('markerHits')}")

tee("\nlabelHookCounts:")
tee(json.dumps(snap.get("labelHookCounts", {}), indent=2, ensure_ascii=False))

# 差异分析 — 关键是 recv-in 独涨
tee("\n========== diff analysis (recv-in - idle) ==========")
counts = snap.get("labelHookCounts", {})
phases = ["idle", "send-out", "recv-in"]
hooks = ["sendRequest", "thunk_sync_1104", "thunk_msg_1587", "thunk_model_1488"]
header = f"{'hook':<22}" + "".join(f"{p:<14}" for p in phases) + "Δ(recv-idle)"
tee(header)
recv_only_winner = None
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
    if h.startswith("thunk_") and delta >= 3 and vals[0] <= 1:
        if recv_only_winner is None or delta > recv_only_winner[1]:
            recv_only_winner = (h, delta)

# 详细 sample
tee("\n========== detailed samples ==========")
for hook in hooks:
    try:
        samples = api.samples(hook) or []
        tee(f"\n--- {hook} samples ({len(samples)}) ---")
        for s in samples[:3]:  # 只显示前 3
            tee(json.dumps(s, indent=2, ensure_ascii=False))
    except Exception as e:
        tee(f"[!] samples({hook}) failed: {e}")

# Verdict
tee("\n========== verdict ==========")
marker_winners = [(h, info.get("markerHits", 0)) for h, info in stats.items() if info.get("markerHits", 0) > 0]
if marker_winners:
    tee(f"[★★★] MARKER 命中 — 入站咽喉实锤")
    for h, c in sorted(marker_winners, key=lambda x: -x[1]):
        tee(f"        {h}: marker_hits = {c}")

if recv_only_winner:
    tee(f"\n[★] 'recv-in 独涨' 信号: {recv_only_winner[0]}  Δ={recv_only_winner[1]}")
    tee(f"    这个 thunk 强相关入站,看上方 sample 里 args 有没有 ACCS 字段")

if not marker_winners and not recv_only_winner:
    tee(f"\n[!] 三个 thunk 都没 'recv-in 独涨' 信号")
    tee(f"    next:")
    tee(f"    a) 看 thunk fire 数(可能它们根本不 fire = thunk 不在路径上)")
    tee(f"    b) 转向 vtable 1477 候选(从 v23 megahunt 拿到的)")
    tee(f"    c) 接受出站完整 + 入站走非 RE 替代路线(查千牛官方插件 SDK)")

time.sleep(2)
tee(f"\n[*] log saved: {log_path}")
log_fp.close()
session.detach()
