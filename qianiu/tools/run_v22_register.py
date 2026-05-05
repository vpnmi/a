"""
v22 register hook + 断网重连流程。

attach + hook 2 个 register API,然后等用户做断网→重连操作。
触发 register 后探针自动二层 hook cb,等收到入站消息验证。

用法:
    python tools/run_v22_register.py <PID>
"""

import frida
import sys
import time
import json
from pathlib import Path

if len(sys.argv) < 2:
    print("Usage: python run_v22_register.py <PID>", file=sys.stderr)
    sys.exit(1)

pid = int(sys.argv[1])

here = Path(__file__).parent
out_dir = here / "out"
out_dir.mkdir(exist_ok=True)
ts_ = int(time.time())
log_path = out_dir / f"register_{pid}_v22_{ts_}.log"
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
script_src = (here / "probe_v22_register.js").read_text(encoding="utf-8")
script = session.create_script(script_src)
script.on("message", on_message)
script.load()
api = getattr(script, "exports_sync", None) or script.exports

# 等 startup 输出 flush
time.sleep(2)

tee("\n========== 操作指引(请按顺序做)==========")
tee("[阶段 1] 现在你有 30 秒 — 不做任何事,看 idle 基线")
for i in range(30, 0, -10):
    time.sleep(10)
    tee(f"     [phase 1] {30 - i + 10}s 已过")

snap1 = api.snapshot()
tee(f"\n[*] phase 1 snapshot:")
tee(json.dumps(snap1, indent=2, ensure_ascii=False))

tee("\n[阶段 2] 现在请做 → 关 Wi-Fi(或拔网线)5 秒 → 重新连网")
tee("           目的:断 ACCS 长连接,触发千牛 re-register")
tee("           期间会看到 [REG-CALL registerPushCb] / [REG-CALL registerConnectCb] fire")
tee("           你有 60 秒做这个动作")
for i in range(60, 0, -10):
    time.sleep(10)
    tee(f"     [phase 2] {60 - i + 10}s 已过")

snap2 = api.snapshot()
tee(f"\n[*] phase 2 snapshot (after re-connect):")
tee(json.dumps(snap2, indent=2, ensure_ascii=False))

tee("\n[阶段 3] 现在请用第二个号 / 客户号给店铺发 2 条消息")
tee("           如果 cb 真的是入站咽喉,会看到 [★ CB-HIT] 含 ACCS 字段")
tee("           你有 60 秒做这个动作")
for i in range(60, 0, -10):
    time.sleep(10)
    tee(f"     [phase 3] {60 - i + 10}s 已过")

snap3 = api.snapshot()
tee(f"\n[*] phase 3 snapshot (after recv-in):")
tee(json.dumps(snap3, indent=2, ensure_ascii=False))

# 拉每个动态 cb 的样本
for cb in snap3.get("cbInvocations", []):
    if cb["count"] > 0:
        tee(f"\n[*] cb samples for {cb['cb']}:")
        try:
            samples = api.cb_samples(cb["cb"])
            tee(json.dumps(samples, indent=2, ensure_ascii=False))
        except Exception as e:
            tee(f"[!] cb_samples failed: {e}")

time.sleep(1)
tee(f"\n[*] log saved: {log_path}")
log_fp.close()
session.detach()
