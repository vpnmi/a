"""
v25 deep-dump 验证 + marker scan 在 cb 入参里搜索。

PID 已经定了 53976(v24 实证承载者),可以传别的 PID。
marker 是发到店铺的独特字符串,wrapper 自动写入 JS 端,
cb 每次 fire 时双编码扫 marker,命中即 ★★★ 入站咽喉实锤。

用法:
    python tools/run_v25_deepdump.py 53976 [marker]
"""

import frida
import sys
import time
import json
from pathlib import Path

if len(sys.argv) < 2:
    print("Usage: python run_v25_deepdump.py <PID> [marker]", file=sys.stderr)
    sys.exit(1)

pid = int(sys.argv[1])
marker = sys.argv[2] if len(sys.argv) > 2 else "QNRECON-V25-DEEPMARKER-12345"

here = Path(__file__).parent
out_dir = here / "out"
out_dir.mkdir(exist_ok=True)
ts_ = int(time.time())
log_path = out_dir / f"deepdump_{pid}_v25_{ts_}.log"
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
script_src = (here / "probe_v25_deepdump.js").read_text(encoding="utf-8")
script = session.create_script(script_src)
script.on("message", on_message)
script.load()
api = getattr(script, "exports_sync", None) or script.exports

time.sleep(2)

# 设置 marker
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


run_phase("idle", 15, "什么都不做")
run_phase("send-out", 25, "店铺号给客户发 1-2 条任意消息")
run_phase("recv-in", 60,
          f"★ 第二个号给店铺发这条 marker 消息(逐字): {marker}\n"
          f"     发完后等 cb fire,wrapper 自动扫 marker")

tee("\n========== final snapshot ==========")
snap = api.snapshot()

# 简版 stats(避免 sample 巨大)
stats = snap.get("hookStats", {})
tee("hookStats:")
for hook, info in stats.items():
    tee(f"  {hook}: count={info.get('count')}  accs_hits={info.get('accsHits')}  marker_hits={info.get('markerHits')}")

tee("\nlabelHookCounts:")
tee(json.dumps(snap.get("labelHookCounts", {}), indent=2, ensure_ascii=False))

# 详细 sample 单独拉每个 hook
tee("\n========== detailed samples ==========")
for hook in ["sendRequest", "cb_aim_507408", "cb_accs_2ada0", "cb_model_5484e8"]:
    try:
        samples = api.samples(hook) or []
        tee(f"\n--- {hook} samples ({len(samples)}) ---")
        for s in samples:
            tee(json.dumps(s, indent=2, ensure_ascii=False))
    except Exception as e:
        tee(f"[!] samples({hook}) failed: {e}")

# 判定
tee("\n========== verdict ==========")
marker_winners = [(h, info.get("markerHits", 0)) for h, info in stats.items() if info.get("markerHits", 0) > 0]
if marker_winners:
    tee(f"[★★★] MARKER 命中 — 入站咽喉实锤")
    for h, c in sorted(marker_winners, key=lambda x: -x[1]):
        tee(f"        {h}: marker_hits = {c}")
    tee(f"        v26 直接基于该 hook + marker 落点 deref 路径接 watcher")
else:
    tee(f"[!] 0 marker_hits — marker 没出现在 cb 入参 / L2 deref 范围内")
    tee(f"    可能性:")
    tee(f"    a) 用户没真发 marker / 发到了别的店铺")
    tee(f"    b) marker 在 L3+ 更深的解引用层(QString detached buffer 在 ptr→ptr→buffer)")
    tee(f"    c) marker 经过 Qt 的 QChar 编码或 protobuf string 处理后形态变了")
    accs_winners = [(h, info.get("accsHits", 0)) for h, info in stats.items() if info.get("accsHits", 0) > 0]
    if accs_winners:
        tee(f"\n    但 ACCS 字段命中(双编码)有戏:")
        for h, c in sorted(accs_winners, key=lambda x: -x[1]):
            tee(f"        {h}: accs_hits = {c}")
        tee(f"    看上面 detailed samples 里 l1_accs / l2_inner_hits 字段定位入站缓冲")

time.sleep(2)
tee(f"\n[*] log saved: {log_path}")
log_fp.close()
session.detach()
