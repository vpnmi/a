"""
v23 mega-hunt:一次实验覆盖所有还没证伪的假说。

包含:
- 5 hooks(register/bind 4 个 + sendRequest sanity)
- vtable 扫(.rdata)
- heap fn-ptr 扫(模块外 RW 200MB)
- 三段打标 idle/断网重连/recv-in,自动差异分析

用法:
    python tools/run_v23_megahunt.py <PID>

PID 必须是加载了 wtnet.dll 的进程(用 find_im_pid_v2.ps1 选)
"""

import frida
import sys
import time
import json
from pathlib import Path

if len(sys.argv) < 2:
    print("Usage: python run_v23_megahunt.py <PID>", file=sys.stderr)
    sys.exit(1)

pid = int(sys.argv[1])
here = Path(__file__).parent
out_dir = here / "out"
out_dir.mkdir(exist_ok=True)
ts_ = int(time.time())
log_path = out_dir / f"megahunt_{pid}_v23_{ts_}.log"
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
script_src = (here / "probe_v23_megahunt.js").read_text(encoding="utf-8")
script = session.create_script(script_src)
script.on("message", on_message)
tee("[*] script.load()...")
script.load()
tee("[*] script loaded ok")
api = getattr(script, "exports_sync", None) or script.exports

# RPC 触发扫描(避免 load 阻塞)
tee("\n[*] 触发 vtable scan(RPC)...")
try:
    vt = api.run_vtable_scan()
    tee(f"    vtable: {json.dumps(vt, ensure_ascii=False)}")
except Exception as e:
    tee(f"    [!] vtable scan failed: {e}")

tee("\n[*] 触发 heap fn-ptr scan(50MB,RPC)...")
try:
    hp = api.run_heap_scan(50 * 1024 * 1024)
    tee(f"    heap:   {json.dumps(hp, ensure_ascii=False)}")
except Exception as e:
    tee(f"    [!] heap scan failed: {e}")

time.sleep(1)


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
    tee(f"<<<< phase done: {name}  hook fire counts: {json.dumps(counts, ensure_ascii=False)}")
    return result


# 阶段 1: idle baseline
run_phase("idle", 20,
          "什么都不做,看 5 个 hook 在静止时的基线 fire 频次")

# 阶段 2: 断网重连
run_phase("disconnect", 60,
          "请关 Wi-Fi 5 秒 → 重新连网。期望 register/bind 类 hook fire")

# 阶段 3: 出站
run_phase("send-out", 30,
          "请在千牛里店铺号给客户发 2 条任意消息(确认 sendRequest 能 fire = PID 正确)")

# 阶段 4: 入站
run_phase("recv-in", 45,
          "请用第二个号 / 客户号给店铺发 2 条消息。这是关键,看哪个 hook 在入站时 fire + ACCS 字段")

# Final snapshot
tee("\n========== final snapshot ==========")
snap = api.snapshot()
tee(json.dumps(snap, indent=2, ensure_ascii=False))

# 自动差异分析
tee("\n========== diff analysis ==========")
counts = snap.get("labelHookCounts", {})
phases = ["idle", "disconnect", "send-out", "recv-in"]
hooks = ["registerPushCb", "registerConnectCb", "bindApp", "bindUser", "sendRequest"]
header = f"{'hook':<22}" + "".join(f"{p:<12}" for p in phases)
tee(header)
for h in hooks:
    line = f"{h:<22}"
    for p in phases:
        v = counts.get(p, {}).get(h, 0)
        line += f"{v:<12}"
    tee(line)

# 判定
sr_total = sum(counts.get(p, {}).get("sendRequest", 0) for p in phases)
tee(f"\n[*] sendRequest 总 fire = {sr_total}")
if sr_total == 0:
    tee("    [!] sendRequest 0 fire = PID 错!这进程没承载消息流。换个加载 wtnet 的 PID")
else:
    tee("    [✓] sendRequest fire 正常,PID sanity ✓")
    reg_hits = sum(counts.get(p, {}).get(h, 0) for p in phases for h in ["registerPushCb", "registerConnectCb", "bindApp", "bindUser"])
    if reg_hits == 0:
        tee("    [!] register/bind 类 0 fire(包括断网重连阶段)")
        tee("        → cb 启动一次性注册,断网重连不刷新 → 必须 spawn mode 或攻 vtable/heap 候选")
    else:
        tee(f"    [✓] register/bind fire 共 {reg_hits} 次 — 看 phase=disconnect 的样本拿 cb ptr")

vt = snap.get("vtableTotal", 0)
hp = snap.get("heapFnPtrTotal", 0)
tee(f"\n[*] vtable 候选 = {vt}, heap fn-ptr 候选 = {hp}")
if vt > 0:
    tee("    → P5(aim vtable)有候选,可下一轮挑 1-3 个 hook 看入站")
if hp > 0:
    tee("    → 堆上有跨模块 fn-ptr,这是 cb 注册槽 — 下一轮 hook 这些位置")

time.sleep(2)
tee(f"\n[*] log saved: {log_path}")
log_fp.close()
session.detach()
