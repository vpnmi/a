"""
v38 NAL_process endgame:hook wtnet+0x1c4f0,Ghidra 反编译铁证它是入站消息处理核心。
data 模式下 args[1] = 入站消息缓冲(LWP utf-8 文本)。

用法:
    python tools/run_v38_endgame.py <PID> [marker]
"""

import frida
import sys
import time
import json
from pathlib import Path

if len(sys.argv) < 2:
    print("Usage: python run_v38_endgame.py <PID> [marker]", file=sys.stderr)
    sys.exit(1)

pid = int(sys.argv[1])
marker = sys.argv[2] if len(sys.argv) > 2 else "QNRECON-V38-NALPROC-FINAL"

here = Path(__file__).parent
out_dir = here / "out"
out_dir.mkdir(exist_ok=True)
ts_ = int(time.time())
log_path = out_dir / f"nalprocess_{pid}_v38_{ts_}.log"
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
script_src = (here / "probe_v38_nalprocess.js").read_text(encoding="utf-8")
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
run_phase("send-out", 25, "店铺号给客户发 1-2 条任意消息(sanity)")
run_phase("recv-in", 60, f"★ 第二个号给店铺逐字发: {marker}\n     ★★★ NAL_process data 模式应直接 dump 出 LWP 文本含 marker")

tee("\n========== final snapshot ==========")
snap = api.snapshot()
stats = snap.get("stats", {})
tee("\nstats:")
for hook, info in stats.items():
    extra = ""
    if "header_mode" in info:
        extra = f"  header_mode={info.get('header_mode')}  data_mode={info.get('data_mode')}"
    tee(f"  {hook}: count={info.get('count')}  accs_hits={info.get('accsHits')}  marker_hits={info.get('markerHits')}{extra}")

tee("\nlabelCounts:")
tee(json.dumps(snap.get("labelCounts", {}), indent=2, ensure_ascii=False))

tee("\n========== NAL_process samples ==========")
try:
    samples = api.samples() or []
    tee(f"total: {len(samples)}")
    for s in samples:
        tee(json.dumps(s, indent=2, ensure_ascii=False))
except Exception as e:
    tee(f"[!] samples failed: {e}")

# Verdict
tee("\n========== verdict ==========")
nal = stats.get("NAL_process", {})
sr = stats.get("sendRequest", {})
sr_count = sr.get("count", 0)
nal_count = nal.get("count", 0)
nal_data = nal.get("data_mode", 0)
nal_accs = nal.get("accsHits", 0)
nal_marker = nal.get("markerHits", 0)

tee(f"sendRequest fire={sr_count} (sanity {'OK' if sr_count >= 2 else 'WARN'})")
tee(f"NAL_process fire={nal_count}  header_mode={nal.get('header_mode', 0)}  data_mode={nal_data}")
tee(f"NAL_process accs_hits={nal_accs}  marker_hits={nal_marker}")

if nal_marker > 0:
    tee(f"\n[★★★★★] FULL CLOSURE — MARKER 在 NAL_process data 模式命中")
    tee(f"        wtnet+0x1c4f0 args[1] 就是入站 LWP 帧缓冲")
    tee(f"        production 用法:hook 此点 → AI → libaccs::sendRequest 注入回复 → 闭环")
elif nal_accs > 0:
    tee(f"\n[★★★★] NAL_process 拿到 ACCS 字段 (accs_hits={nal_accs})")
    tee(f"        入站咽喉确认,只是 marker 字符没在当前 dump 长度内")
    tee(f"        production 已可接 watcher,看完整 LWP 帧拿 receiver_nick / 正文")
elif nal_data > 0:
    tee(f"\n[★★★] NAL_process data 模式 fire {nal_data} 次,但 args[1] 没含 ACCS")
    tee(f"        可能千牛走 header_mode 多 / data 缓冲是 binary 协议")
    tee(f"        看 samples 里 hex_head 判断")
elif nal_count > 0:
    tee(f"\n[★★] NAL_process fire {nal_count} 次(全 header 模式 0 data 模式)")
    tee(f"        可能消息走 header 路径,需追 puVar5[0] cb")
else:
    tee(f"\n[!] NAL_process 0 fire — 这进程不在 wtnet 入站路径,换 PID 或扫别的进程")

time.sleep(2)
tee(f"\n[*] log saved: {log_path}")
log_fp.close()
session.detach()
