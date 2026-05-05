"""
v21 dispatcher hook 验证。

流程:attach + hook + 三段时间窗(idle / send-out / recv-in),
通过 hit 增量 + ACCS 字段命中数对比,判断 libaccs+0x2b7c0 是否入站咽喉。

用法:
    python tools/run_v21_verify.py <PID>
"""

import frida
import sys
import time
import json
from pathlib import Path

if len(sys.argv) < 2:
    print("Usage: python run_v21_verify.py <PID>", file=sys.stderr)
    sys.exit(1)

pid = int(sys.argv[1])

here = Path(__file__).parent
out_dir = here / "out"
out_dir.mkdir(exist_ok=True)
ts_ = int(time.time())
log_path = out_dir / f"verify_{pid}_v21_{ts_}.log"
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
script_src = (here / "probe_v21_dispatcher.js").read_text(encoding="utf-8")
script = session.create_script(script_src)
script.on("message", on_message)
script.load()
api = getattr(script, "exports_sync", None) or script.exports

# 给探针几秒打印 startup info
time.sleep(2)


def run_label(name, duration, hint):
    tee(f"\n>>>> phase: {name}  ({duration}s)")
    tee(f"     {hint}")
    api.label(name)
    for i in range(duration, 0, -5):
        time.sleep(min(5, i))
        tee(f"     [{name}] {duration - i + min(5, i)}s elapsed...")
    result = api.unlabel()
    tee(f"\n<<<< phase done: {name}  inc={result.get('increment')}  accs_hits={result.get('accsHitCount')}")
    samples = result.get("samples", [])
    if samples:
        tee(f"     captured {len(samples)} samples (showing first 3):")
        for s in samples[:3]:
            tee(json.dumps(s, indent=2, ensure_ascii=False))
    return result


# 阶段 1: idle baseline,15s 完全静止
run_label("idle-baseline", 15,
          "什么都不做,让千牛后台心跳 / 自身活动占基线")

# 阶段 2: send-out,提示用户 30s 内连续发 2 条消息
tee("\n>>>> 注意:接下来 30s,请在千牛里给客户发消息(任意 2 条),例如 'recon-send-1' 'recon-send-2'")
run_label("send-out", 30,
          "店铺号给客户发 2 条消息(任意内容)")

# 阶段 3: recv-in,提示用户让客户号给店铺发消息
tee("\n>>>> 注意:接下来 30s,请用第二个号 / 客户号给这个店铺发消息(任意 2 条),例如 'recon-recv-1' 'recon-recv-2'")
run_label("recv-in", 30,
          "客户号给店铺发 2 条消息(★ 这阶段最关键,看是否含 ACCS 字段)")

# 最终 snapshot
tee("\n========== final snapshot ==========")
snap = api.snapshot()
tee(json.dumps(snap, indent=2, ensure_ascii=False))

time.sleep(1)
tee(f"\n[*] log saved: {log_path}")
log_fp.close()
session.detach()
