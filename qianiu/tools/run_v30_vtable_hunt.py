"""
v30 vtable hunt:从全模块 .rdata 扫 vtable + 启发式排序 + 自动挂 top 2 候选的 slot 2-4。
绕开 ACCSClient 单例(v29 那条路只找到 2 个 syncsdkbiz cb 0 fire),直接覆盖 aim/MessageSDK 内的所有 vtable。

集成 PID sanity:attach 后第一段 25s 看 sendRequest 自然 fire 数,fire ≥ 2 才算真承载者。

用法:
    python tools/run_v30_vtable_hunt.py <PID> [marker]
"""

import frida
import sys
import time
import json
from pathlib import Path

if len(sys.argv) < 2:
    print("Usage: python run_v30_vtable_hunt.py <PID> [marker]", file=sys.stderr)
    sys.exit(1)

pid = int(sys.argv[1])
marker = sys.argv[2] if len(sys.argv) > 2 else "QNRECON-V30-VTABLEMARKER-24680"

here = Path(__file__).parent
out_dir = here / "out"
out_dir.mkdir(exist_ok=True)
ts_ = int(time.time())
log_path = out_dir / f"vthunt_{pid}_v30_{ts_}.log"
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
script_src = (here / "probe_v30_vtable_hunt.js").read_text(encoding="utf-8")
script = session.create_script(script_src)
script.on("message", on_message)
script.load()
api = getattr(script, "exports_sync", None) or script.exports

# 让 vtable scan 完成
time.sleep(8)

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


# 阶段 1: PID sanity (送出 1-2 条消息,期望 sendRequest fire ≥ 2)
counts1 = run_phase("send-sanity", 25,
    "★ PID sanity:店铺号给客户发 1-2 条任意消息(确认 sendRequest 能 fire,= PID 真承载者)")

sr_sanity = counts1.get("sendRequest", 0)
if sr_sanity < 2:
    tee(f"\n[!!!] sendRequest 在 sanity 阶段 fire={sr_sanity},不足 2")
    tee(f"      可能原因:")
    tee(f"      a) PID 不是真承载者(虽然加载 wtnet 但 sendRequest 路径不在它)")
    tee(f"      b) 你刚才没真发出消息 / 发到了别的店铺")
    tee(f"      继续后面阶段,但结果可能不可信")
else:
    tee(f"\n[✓] sendRequest sanity ok ({sr_sanity} fires) — PID 是真承载者")

# 阶段 2: idle baseline
run_phase("idle", 15, "什么都不做(基线)")

# 阶段 3: recv-in (关键)
run_phase("recv-in", 60,
    f"★ 第二个号给店铺逐字发: {marker}\n"
    f"     这阶段任意 vt*_slot* 在 recv 高 fire = 入站咽喉")

tee("\n========== final snapshot ==========")
snap = api.snapshot()

tee("topVtables (前 8 名启发式):")
tee(json.dumps(snap.get("topVtables", []), indent=2, ensure_ascii=False))

stats = snap.get("hookStats", {})
tee("\nhookStats:")
for hook, info in stats.items():
    extra = ""
    if "vtableMod" in info:
        extra = f"  [{info.get('vtableMod')}+{info.get('vtableRva')} slot {info.get('slotIdx')} → {info.get('fnRva')} {info.get('prolKind')}]"
    tee(f"  {hook}: count={info.get('count')}  accs_hits={info.get('accsHits')}  marker_hits={info.get('markerHits')}{extra}")

tee("\nlabelHookCounts:")
tee(json.dumps(snap.get("labelHookCounts", {}), indent=2, ensure_ascii=False))

# Diff
tee("\n========== diff analysis ==========")
counts = snap.get("labelHookCounts", {})
phases = ["send-sanity", "idle", "recv-in"]
hooks = list(stats.keys())
header = f"{'hook':<70}" + "".join(f"{p:<14}" for p in phases) + "Δ(recv-idle)"
tee(header)
recv_winners = []
for h in hooks:
    line = f"{h:<70}"
    vals = []
    for p in phases:
        v = counts.get(p, {}).get(h, 0)
        vals.append(v)
        line += f"{v:<14}"
    delta = vals[2] - vals[1]
    line += f"{delta}"
    tee(line)
    if h.startswith("vt") and delta >= 3:
        recv_winners.append((h, delta, vals))

# 详细 sample
tee("\n========== samples ==========")
for hook in hooks:
    try:
        samples = api.samples(hook) or []
        if not samples:
            continue
        tee(f"\n--- {hook} samples ({len(samples)}) ---")
        for s in samples[:2]:
            tee(json.dumps(s, indent=2, ensure_ascii=False))
    except Exception as e:
        tee(f"[!] samples({hook}) failed: {e}")

# Verdict
tee("\n========== verdict ==========")
marker_winners = [(h, info.get("markerHits", 0)) for h, info in stats.items() if info.get("markerHits", 0) > 0]
accs_winners = [(h, info.get("accsHits", 0)) for h, info in stats.items() if info.get("accsHits", 0) > 0 and h != "sendRequest"]

if marker_winners:
    tee(f"[★★★] MARKER 命中 vtable slot — 入站咽喉锁定")
    for h, c in sorted(marker_winners, key=lambda x: -x[1]):
        tee(f"        {h}: marker_hits = {c}")
elif accs_winners:
    tee(f"[★★] vtable slot 拿到 ACCS 字段(双编码)")
    for h, c in sorted(accs_winners, key=lambda x: -x[1]):
        tee(f"        {h}: accs_hits = {c}")
elif recv_winners:
    tee(f"[★] vtable slot recv 独涨 但 args 仍封装")
    for h, d, _ in recv_winners:
        tee(f"        {h}: Δ = {d}")
elif sr_sanity < 2:
    tee(f"[!] PID sanity 失败 — 换 PID 重跑(用 find_im_pid_v2)")
else:
    fire_total = sum(info.get("count", 0) for h, info in stats.items() if h.startswith("vt"))
    if fire_total == 0:
        tee(f"[!] 所有 vt slot 0 fire — 启发式 top 2 没选到入站 vtable")
        tee(f"    next: v31 扩到 top 5 + slot 2-5,或 ghidra 反汇编 registerPushCb")
    else:
        tee(f"[!] vt slot 有 fire 但 marker/accs 都 0(总 fire {fire_total})")
        tee(f"    args 完全是封装层。最有效是 ghidra 反编译 registerPushCb 直接读 cb 存在 ACCSClient 哪个 offset")

time.sleep(2)
tee(f"\n[*] log saved: {log_path}")
log_fp.close()
session.detach()
