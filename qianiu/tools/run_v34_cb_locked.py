"""
v34 cb-locked:hook ACCSClient+0x150/+0x170 锁定的 cb 对象的 vtable slot(resolved thunk 真函数)。

用法:
    python tools/run_v34_cb_locked.py <PID> [marker]
"""

import frida
import sys
import time
import json
from pathlib import Path

if len(sys.argv) < 2:
    print("Usage: python run_v34_cb_locked.py <PID> [marker]", file=sys.stderr)
    sys.exit(1)

pid = int(sys.argv[1])
marker = sys.argv[2] if len(sys.argv) > 2 else "QNRECON-V34-LOCKED-86420"

here = Path(__file__).parent
out_dir = here / "out"
out_dir.mkdir(exist_ok=True)
ts_ = int(time.time())
log_path = out_dir / f"locked_{pid}_v34_{ts_}.log"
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
script_src = (here / "probe_v34_cb_locked.js").read_text(encoding="utf-8")
script = session.create_script(script_src)
script.on("message", on_message)
script.load()
api = getattr(script, "exports_sync", None) or script.exports

time.sleep(3)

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
run_phase("send-out", 25, "★ PID sanity:店铺号给客户发 1-2 条任意消息(确认 PID 真承载)")
run_phase("recv-in", 60,
    f"★ 第二个号给店铺逐字发: {marker}\n"
    f"     这是关键 — 任意 cb_slot 在这里 fire + ACCS 字段/marker = 入站咽喉")

tee("\n========== final snapshot ==========")
snap = api.snapshot()
stats = snap.get("hookStats", {})
tee("hookStats:")
for hook, info in stats.items():
    extra = ""
    if "slotIdx" in info:
        extra = f"  [slot {info.get('slotIdx')} thunk={info.get('thunk')} resolved={info.get('resolved')} hops={info.get('hops')}]"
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

tee("\n========== samples ==========")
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
sr = sum(counts.get(p, {}).get("sendRequest", 0) for p in phases)
tee(f"[*] sendRequest 总 fire = {sr} (PID sanity)")
if sr == 0:
    tee(f"    [!] PID sanity 0 fire — PID 错或没真发消息")

marker_winners = [(h, info.get("markerHits", 0)) for h, info in stats.items() if info.get("markerHits", 0) > 0]
accs_winners = [(h, info.get("accsHits", 0)) for h, info in stats.items() if info.get("accsHits", 0) > 0 and h != "sendRequest"]

if marker_winners:
    tee(f"\n[★★★] MARKER 在 cb slot 命中 — 入站咽喉 + 正文位置全锁定")
    for h, c in sorted(marker_winners, key=lambda x: -x[1]):
        tee(f"        {h}: marker_hits = {c}")
    tee(f"\n[*] v35:基于此 hook + marker deref 路径接 watcher 闭环")
elif accs_winners:
    tee(f"\n[★★] cb slot 拿到 ACCS 字段(双编码)")
    for h, c in sorted(accs_winners, key=lambda x: -x[1]):
        tee(f"        {h}: accs_hits = {c}")
    tee(f"        v35 在此 cb 加深 deref(L3+)定位 marker")
else:
    cb_recv_fires = [(h, counts.get("recv-in", {}).get(h, 0)) for h in hooks if h.startswith("cb_slot")]
    cb_recv_total = sum(c for _, c in cb_recv_fires)
    if cb_recv_total > 0:
        tee(f"\n[★] cb slot 在 recv-in fire 共 {cb_recv_total} 次,但 args 仍是封装")
        for h, c in cb_recv_fires:
            if c > 0: tee(f"        {h}: {c}")
        tee(f"        v35 加深 deref(L3 / L4)或换 slot 4-7")
    else:
        tee(f"\n[!] cb slot 全程 0 fire — syncsdkbiz vtable 不在入站消息热路径")
        tee(f"    可能这是 sync 状态(连接/同步)cb,不是消息 push cb")
        tee(f"    next: cb 注册可能在 std::map 里,真消息 cb 不被 ACCSClient 直接持有")
        tee(f"          → v35 追 0x4640 callee 的 wrapper 对象 / 反汇编 internal_0x2ada0 看 map 操作")

time.sleep(2)
tee(f"\n[*] log saved: {log_path}")
log_fp.close()
session.detach()
