"""
v37 endgame:hook libaccs+0x50d0 (tbb hash_map insert/find),
看入站时 find("accs-impaas") 的 caller = 入站咽喉 caller。

Ghidra 反编译已确认 0x50d0 是 hash_map 操作,param_2=0 是 find 模式,
param_3 是 svc_name。入站消息 lookup cb 必经此路径,caller 暴露真 push handler。

用法:
    python tools/run_v37_endgame.py <PID>
"""

import frida
import sys
import time
import json
from pathlib import Path

if len(sys.argv) < 2:
    print("Usage: python run_v37_endgame.py <PID>", file=sys.stderr)
    sys.exit(1)

pid = int(sys.argv[1])
here = Path(__file__).parent
out_dir = here / "out"
out_dir.mkdir(exist_ok=True)
ts_ = int(time.time())
log_path = out_dir / f"endgame_{pid}_v37_{ts_}.log"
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
script_src = (here / "probe_v37_hashtable_caller.js").read_text(encoding="utf-8")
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
run_phase("recv-in", 60, "★ 第二个号给店铺发 1-2 条消息(关键 — 看 find('accs-impaas') 的 caller)")

tee("\n========== final snapshot ==========")
snap = api.snapshot()
hs = snap.get("hookStats", {})
ht = hs.get("hashtable_op", {})
sr = hs.get("sendRequest", {})
tee(f"sendRequest count: {sr.get('count')}")
tee(f"hashtable_op count: {ht.get('count')}  insert: {ht.get('insert')}  find: {ht.get('find')}")

tee("\n========== top svc names ==========")
try:
    names = api.top_svc_names()
    for n in names:
        tee(f"  {n.get('count'):>5}  {n.get('svcName')}")
except Exception as e:
    tee(f"[!] topSvcNames failed: {e}")

tee("\n========== top callers ==========")
try:
    callers = api.top_callers()
    for c in callers:
        tee(f"  {c.get('count'):>5}  {c.get('caller')}")
except Exception as e:
    tee(f"[!] topCallers failed: {e}")

tee("\n========== ACCS find samples (★ 关键)==========")
try:
    accs = api.accs_find_callers()
    tee(f"total accs find samples: {len(accs)}")
    for s in accs:
        tee(json.dumps(s, indent=2, ensure_ascii=False))
except Exception as e:
    tee(f"[!] accsFindCallers failed: {e}")

tee("\n========== labelHookCounts ==========")
tee(json.dumps(snap.get("labelHookCounts", {}), indent=2, ensure_ascii=False))

# Verdict
tee("\n========== verdict ==========")
sr_count = sr.get("count", 0)
if sr_count == 0:
    tee(f"[!] sendRequest 0 fire — PID 错或没真发消息")
else:
    tee(f"[✓] sendRequest fire {sr_count} 次,PID sanity ok")

ht_count = ht.get("count", 0)
if ht_count == 0:
    tee(f"[!] hashtable_op 0 fire — 0x50d0 不在路径(意外!Ghidra 反编译应该确认)")
else:
    tee(f"[✓] hashtable_op fire {ht_count} 次  insert={ht.get('insert')} find={ht.get('find')}")
    accs_finds = []
    try:
        accs_finds = api.accs_find_callers()
    except Exception:
        pass
    if accs_finds:
        unique_callers = set(s.get("callerStr") for s in accs_finds)
        tee(f"\n[★★★] ACCS find 模式 unique caller(s): {len(unique_callers)}")
        for c in unique_callers:
            tee(f"        {c}    ← 这就是入站咽喉 caller!hook 它就拿入站消息")
        tee(f"\n[*] v38 直接 hook 上面的 caller 函数,看 args 含 LWP/@cntaobao 等 ACCS 字段 = 闭环")
    else:
        tee(f"\n[!] 没看到 ACCS find 模式 — 千牛可能用别的 svc_name 或入站走别的查找路径")
        tee(f"    看 top svc names 看哪些 service 频繁 find,可能正是入站消息使用的")

time.sleep(2)
tee(f"\n[*] log saved: {log_path}")
log_fp.close()
session.detach()
