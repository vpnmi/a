"""
v24 cb-hooks 验证。可以接受**多个 PID**(逗号分隔),依次试每个,
sendRequest fire 的 PID = 真承载者,在那个 PID 上跑完 idle/send/recv 三段。

用法:
    # 单 PID
    python tools/run_v24_cb_hooks.py 65480

    # 多 PID 自动找承载者
    python tools/run_v24_cb_hooks.py 65480,52116,12345
"""

import frida
import sys
import time
import json
from pathlib import Path

if len(sys.argv) < 2:
    print("Usage: python run_v24_cb_hooks.py <PID> | <PID,PID,PID>", file=sys.stderr)
    sys.exit(1)

pids = [int(p.strip()) for p in sys.argv[1].split(",") if p.strip()]
here = Path(__file__).parent
out_dir = here / "out"
out_dir.mkdir(exist_ok=True)
ts_ = int(time.time())
log_path = out_dir / f"cbhook_{'_'.join(str(p) for p in pids)}_v24_{ts_}.log"
log_fp = open(log_path, "w", encoding="utf-8", newline="")


def tee(*args):
    s = " ".join(str(a) for a in args)
    print(s)
    log_fp.write(s + "\n")
    log_fp.flush()


def make_message_handler(pid):
    def on_message(message, data):
        if message["type"] == "log":
            tee(f"[pid={pid}]", message["payload"])
        elif message["type"] == "send":
            tee(f"[pid={pid}][send]", message["payload"])
        elif message["type"] == "error":
            tee(f"[pid={pid}][error]", message.get("description", message))
    return on_message


def attach_one(pid):
    tee(f"\n========== attach pid={pid} ==========")
    session = frida.attach(pid)
    script_src = (here / "probe_v24_cb_hooks.js").read_text(encoding="utf-8")
    script = session.create_script(script_src)
    script.on("message", make_message_handler(pid))
    script.load()
    api = getattr(script, "exports_sync", None) or script.exports
    return session, script, api


def run_phase(api, name, duration, hint, pid):
    tee(f"\n>>>> [pid={pid}] phase: {name} ({duration}s)")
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
    tee(f"<<<< [pid={pid}] phase done: {name}  fire counts: {json.dumps(counts, ensure_ascii=False)}")
    return counts


winner_pid = None
winner_session = None
winner_api = None

# Phase 0:每个 PID 30s sanity check (idle + send 合并)
for pid in pids:
    if winner_pid is not None:
        break
    try:
        session, script, api = attach_one(pid)
    except Exception as e:
        tee(f"[!] attach pid={pid} failed: {e}")
        continue

    time.sleep(2)  # 让 hook 装好

    if len(pids) > 1:
        # Multi-PID 模式:快速 sanity 找承载者
        tee(f"\n>>>> [pid={pid}] sanity: 30s 看 sendRequest 是否 fire")
        tee(f"     提示:在千牛里店铺号给客户发 1-2 条任意消息,期间这 30s 内")
        api.label("sanity")
        time.sleep(30)
        result = api.unlabel()
        counts = result.get("counts", {})
        sr_count = counts.get("sendRequest", 0)
        tee(f"<<<< [pid={pid}] sanity done: sendRequest fire = {sr_count}")
        if sr_count > 0:
            tee(f"\n[★] PID {pid} 是承载者!继续在它身上跑完整三段")
            winner_pid = pid
            winner_session = session
            winner_api = api
            break
        else:
            tee(f"[!] pid={pid} sanity 0 fire,detach")
            session.detach()
    else:
        # 单 PID 模式:直接当 winner
        winner_pid = pid
        winner_session = session
        winner_api = api

if winner_pid is None:
    tee(f"\n[!] 所有 PID 都没 fire sendRequest — 没有进程承载消息流")
    tee(f"    可能原因:")
    tee(f"    a) 千牛 IM 长连接没建立(没登录 / 网络断)")
    tee(f"    b) PID 列表里没真承载者 — 重跑 find_im_pid_v2 看新列表")
    log_fp.close()
    sys.exit(1)

# Winner 上跑完整三段(idle / send / recv)
tee(f"\n========== running full verification on pid={winner_pid} ==========")

run_phase(winner_api, "idle", 15, "什么都不做,看基线噪声", winner_pid)
run_phase(winner_api, "send-out", 30, "店铺号给客户发 2 条消息(确认 sendRequest 还能 fire)", winner_pid)
run_phase(winner_api, "recv-in", 60, "★ 第二个号 / 客户号给店铺发 2 条消息(关键阶段,看 cb_* 是否 fire 含 ACCS 字段)", winner_pid)

tee("\n========== final snapshot ==========")
snap = winner_api.snapshot()
tee(json.dumps(snap, indent=2, ensure_ascii=False))

# 自动差异分析
tee("\n========== diff analysis ==========")
counts = snap.get("labelHookCounts", {})
phases = ["idle", "send-out", "recv-in"]
hooks = ["sendRequest", "cb_aim_507408", "cb_accs_2ada0", "cb_model_5484e8"]
header = f"{'hook':<22}" + "".join(f"{p:<14}" for p in phases) + "accs_hits"
tee(header)
for h in hooks:
    line = f"{h:<22}"
    for p in phases:
        v = counts.get(p, {}).get(h, 0)
        line += f"{v:<14}"
    accs = snap.get("hookStats", {}).get(h, {}).get("accsHits", 0)
    line += f"{accs}"
    tee(line)

# 判定
sr_total = sum(counts.get(p, {}).get("sendRequest", 0) for p in phases)
tee(f"\n[*] sendRequest 总 fire = {sr_total} (PID sanity)")
recv_cb_fires = [(h, counts.get("recv-in", {}).get(h, 0), snap.get("hookStats", {}).get(h, {}).get("accsHits", 0))
                 for h in ["cb_aim_507408", "cb_accs_2ada0", "cb_model_5484e8"]]
tee(f"[*] recv-in 阶段 cb fire:")
for h, c, a in recv_cb_fires:
    tee(f"    {h}  fire={c}  accs_hits={a}")

best = max(recv_cb_fires, key=lambda x: x[2] * 1000 + x[1])
if best[2] > 0:
    tee(f"\n[★★★] 入站咽喉实锤: {best[0]}  fire={best[1]}  accs_hits={best[2]}")
    tee(f"       下一轮 v25 直接基于此 hook 接 watcher,闭环完成")
elif best[1] > 0:
    tee(f"\n[★] {best[0]} fire 但 args 没 ACCS 字段 — 可能是入站但 a1 是结构体不是文本")
    tee(f"     下一轮 v25 加深 a1 解引用,看里面是不是协议 buffer ptr")
else:
    tee(f"\n[!] 三个 cb 全 0 fire — heap 候选不在消息热路径")
    tee(f"     考虑 thunk 候选: syncsdkbiz/MessageSDKBiz/MessageSDKModel jmp rel32 的 3 个")

time.sleep(2)
tee(f"\n[*] log saved: {log_path}")
log_fp.close()
winner_session.detach()
