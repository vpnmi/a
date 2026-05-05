"""
v35 svcName xref hunt:扫 libaccs .text 找所有引用 "accs-impaas" 字符串的 lea 指令,
向上找函数入口,hook top 4 候选 + sanity。

push 时必然有人 lookup map by service name → 引用点的函数大概率在入站路径。

用法:
    python tools/run_v35_xref.py <PID> [marker]
"""

import frida
import sys
import time
import json
from pathlib import Path

if len(sys.argv) < 2:
    print("Usage: python run_v35_xref.py <PID> [marker]", file=sys.stderr)
    sys.exit(1)

pid = int(sys.argv[1])
marker = sys.argv[2] if len(sys.argv) > 2 else "QNRECON-V35-XREFMARKER-13579"

here = Path(__file__).parent
out_dir = here / "out"
out_dir.mkdir(exist_ok=True)
ts_ = int(time.time())
log_path = out_dir / f"xref_{pid}_v35_{ts_}.log"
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
script_src = (here / "probe_v35_xref_hunt.js").read_text(encoding="utf-8")
script = session.create_script(script_src)
script.on("message", on_message)
script.load()
api = getattr(script, "exports_sync", None) or script.exports

# 让 .text 扫和 hook 装载完成(扫几百 KB ~ 2-3s)
time.sleep(8)

def rpc_ready():
    try:
        snap = api.snapshot()
        if isinstance(snap, dict):
            return True, snap
        return False, None
    except Exception as e:
        tee(f"[FATAL] probe 未就绪，无法调用 RPC snapshot: {e}")
        return False, None


ok, early_snap = rpc_ready()
if not ok:
    tee(f"[*] log saved: {log_path}")
    log_fp.close()
    session.detach()
    sys.exit(2)

try:
    r = api.set_marker(marker)
    tee(f"[*] set_marker: {r}")
except Exception as e:
    tee(f"[!] set_marker failed: {e}")
    tee("[FATAL] set_marker 不可用，probe 可能已提前退出，停止后续 phase。")
    tee(f"[*] log saved: {log_path}")
    log_fp.close()
    session.detach()
    sys.exit(2)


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
run_phase("send-out", 25, "★ 店铺号给客户发 1-2 条任意消息")
run_phase("recv-in", 60,
    f"★ 第二个号给店铺逐字发: {marker}\n"
    f"     入站时 svcName 'accs-impaas' 必经,引用点函数会 fire")

tee("\n========== final snapshot ==========")
snap = api.snapshot()
tee(f"xrefs found: {len(snap.get('xrefs', []))}")
tee(f"candidates: {json.dumps(snap.get('candidates', []), indent=2, ensure_ascii=False)}")

stats = snap.get("hookStats", {})
tee("\nhookStats:")
for hook, info in stats.items():
    extra = ""
    if "fnRva" in info:
        extra = f"  [libaccs+{info.get('fnRva')} xrefCount={info.get('xrefCount')}]"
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
        for s in samples[:2]:
            tee(json.dumps(s, indent=2, ensure_ascii=False))
    except Exception as e:
        tee(f"[!] samples({hook}) failed: {e}")

# Verdict
tee("\n========== verdict ==========")
sr = sum(counts.get(p, {}).get("sendRequest", 0) for p in phases)
tee(f"[*] sendRequest 总 fire = {sr} (PID sanity)")

marker_winners = [(h, info.get("markerHits", 0)) for h, info in stats.items() if info.get("markerHits", 0) > 0]
accs_winners = [(h, info.get("accsHits", 0)) for h, info in stats.items() if info.get("accsHits", 0) > 0 and h != "sendRequest"]

if marker_winners:
    tee(f"\n[★★★] MARKER 命中 xref-fn — 入站咽喉锁定")
    for h, c in sorted(marker_winners, key=lambda x: -x[1]):
        tee(f"        {h}: marker_hits = {c}")
elif accs_winners:
    tee(f"\n[★★] xref-fn 拿到 ACCS 字段")
    for h, c in sorted(accs_winners, key=lambda x: -x[1]):
        tee(f"        {h}: accs_hits = {c}")
else:
    xref_recv = sum(counts.get("recv-in", {}).get(h, 0) for h in hooks if h.startswith("xref_"))
    if xref_recv > 0:
        tee(f"\n[★] xref-fn recv 阶段 fire 共 {xref_recv} 次,但 args 仍是封装")
    else:
        tee(f"\n[!] xref-fn 全 0 fire — 引用 svcName 的函数不在入站热路径")
        tee(f"    可能这些 fn 都是 register 类(只在初始化跑),attach 后不再 fire")
        tee(f"    或入站时不通过 svcName lookup(直接用 service id 数字)")

time.sleep(2)
tee(f"\n[*] log saved: {log_path}")
log_fp.close()
session.detach()
