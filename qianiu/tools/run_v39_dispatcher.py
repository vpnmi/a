"""
v39 dispatcher endgame:hook wtnet+0x1ca00 (LAB_1aeb event dispatcher),
解 session->ctx->cb_table[5] = 上层入站 push handler 真函数地址。

用法:
    python tools/run_v39_dispatcher.py <PID>
"""

import frida
import sys
import time
import json
from pathlib import Path

if len(sys.argv) < 2:
    print("Usage: python run_v39_dispatcher.py <PID>", file=sys.stderr)
    sys.exit(1)

pid = int(sys.argv[1])
here = Path(__file__).parent
out_dir = here / "out"
out_dir.mkdir(exist_ok=True)
ts_ = int(time.time())
log_path = out_dir / f"dispatcher_{pid}_v39_{ts_}.log"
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
script_src = (here / "probe_v39_dispatcher.js").read_text(encoding="utf-8")
script = session.create_script(script_src)
script.on("message", on_message)
script.load()
api = getattr(script, "exports_sync", None) or script.exports

time.sleep(2)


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
run_phase("send-out", 25, "店铺号给客户发 1-2 条任意消息(sanity)")
run_phase("recv-in", 60, "★ 第二个号给店铺发 1-2 条任意消息(关键 — 看 dispatcher fire + cb_table[5])")

tee("\n========== final snapshot ==========")
snap = api.snapshot()
tee(json.dumps(snap, indent=2, ensure_ascii=False))

tee("\n========== samples ==========")
try:
    samples = api.samples() or []
    tee(f"total: {len(samples)}")
    for s in samples[:6]:
        tee(json.dumps(s, indent=2, ensure_ascii=False))
except Exception as e:
    tee(f"[!] samples failed: {e}")

# Verdict
tee("\n========== verdict ==========")
stats = snap.get("stats", {})
sr_count = stats.get("sendRequest", {}).get("count", 0)
disp_count = stats.get("dispatcher", {}).get("count", 0)
cb_tables = snap.get("cbTables", [])

tee(f"sendRequest fire = {sr_count}")
tee(f"dispatcher fire = {disp_count}")
tee(f"unique cb_table[5] candidates: {len(cb_tables)}")

if disp_count == 0:
    tee(f"\n[!] dispatcher 0 fire — wtnet+0x1ca00 不在 49964 入站路径")
    tee(f"    可能这个 LAB 在不同的 wtnet PID")
    tee(f"    next: 跨 PID 探测,或换 hook 别的 LAB(LAB_1aff/1c4f0 等)")
elif not cb_tables:
    tee(f"\n[!] dispatcher fire 但 cb_table 解不出 — session 结构可能不一样")
else:
    tee(f"\n[★★★] cb_table[5] 候选(就是上层入站 push handler):")
    for cb in cb_tables[:5]:
        tee(f"  fire={cb.get('count')}  slot5={cb.get('ptr')}  ({cb.get('cls')})")
        tee(f"  full table:")
        for s in cb.get("slots", []):
            mark = " ★" if s.get("idx") == 5 else ""
            tee(f"    [{s.get('idx')}] {s.get('ptr')}  {s.get('cls')}{mark}")

    # 看 recv-in 阶段是否独涨
    counts = snap.get("labelCounts", {})
    idle_disp = counts.get("idle", {}).get("dispatcher", 0)
    recv_disp = counts.get("recv-in", {}).get("dispatcher", 0)
    delta = recv_disp - idle_disp
    tee(f"\n[*] dispatcher Δ(recv-idle) = {delta}")
    if delta >= 3:
        tee(f"    [★] dispatcher 在 recv 显著独涨 — cb_table[5] 极可能就是入站咽喉")
        tee(f"    [*] v40:hook 上面 cb_table[5] 真函数,onEnter dump args 拿入站 LWP 文本")

time.sleep(2)
tee(f"\n[*] log saved: {log_path}")
log_fp.close()
session.detach()
