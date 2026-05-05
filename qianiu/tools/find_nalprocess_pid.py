"""
跨 PID NAL_process winner finder:并行 attach 所有给定 PID,
各 hook wtnet+0x1c4f0 (NAL_process),30 秒后统计哪个 PID 真的调用 NAL_process。

用法:
    python tools/find_nalprocess_pid.py PID1,PID2,PID3,...

期间你做:
    - 在店铺给客户发 1 条消息(触发出站)
    - 用第二个号给店铺发 1 条消息(触发入站)
"""

import frida
import sys
import time
from pathlib import Path

if len(sys.argv) < 2:
    print("Usage: python find_nalprocess_pid.py <PID1,PID2,...>", file=sys.stderr)
    sys.exit(1)

pids = [int(p.strip()) for p in sys.argv[1].split(",") if p.strip()]
DURATION = 30

PROBE_JS = """
'use strict';
let nalProcessCount = 0;
let sendRequestCount = 0;
let nalDataMode = 0;
let nalHeaderMode = 0;

const wtnet = Process.findModuleByName('wtnet.dll');
const libaccs = Process.findModuleByName('libaccs.dll');

if (wtnet) {
    try {
        Interceptor.attach(wtnet.base.add(0x1c4f0), {
            onEnter(args) {
                nalProcessCount++;
                const datalen = args[2].toInt32() >>> 0;
                if (datalen === 0xffffffff) nalHeaderMode++;
                else nalDataMode++;
            }
        });
    } catch (e) {}
}
if (libaccs) {
    try {
        Interceptor.attach(libaccs.base.add(0x38a0), {
            onEnter(args) { sendRequestCount++; }
        });
    } catch (e) {}
}

rpc.exports.stat = () => ({
    NAL_process: nalProcessCount,
    NAL_data_mode: nalDataMode,
    NAL_header_mode: nalHeaderMode,
    sendRequest: sendRequestCount,
    has_wtnet: wtnet !== null,
    has_libaccs: libaccs !== null,
});
"""

print(f"[*] attaching {len(pids)} PIDs: {pids}")

clients = []
for pid in pids:
    try:
        sess = frida.attach(pid)
        s = sess.create_script(PROBE_JS)
        s.load()
        api = getattr(s, "exports_sync", None) or s.exports
        # Confirm hook installed
        st = api.stat()
        clients.append({"pid": pid, "sess": sess, "api": api,
                        "has_wtnet": st.get("has_wtnet"), "has_libaccs": st.get("has_libaccs")})
        flag = ""
        if st.get("has_wtnet"): flag += " [wtnet]"
        if st.get("has_libaccs"): flag += " [accs]"
        print(f"    [+] pid={pid} attached{flag}")
    except Exception as e:
        print(f"    [!] pid={pid} attach failed: {e}")

if not clients:
    print("[!] 没 PID 能 attach")
    sys.exit(1)

# 只保留有 wtnet 的(其他没意义)
wtnet_clients = [c for c in clients if c.get("has_wtnet")]
print(f"\n[*] {len(wtnet_clients)} 个 PID 加载了 wtnet")

print(f"\n========== 操作指引 ==========")
print(f"[*] 接下来 {DURATION} 秒,请做:")
print(f"     a) 店铺号给客户发 1 条任意消息(出站,触发 sendRequest)")
print(f"     b) 第二个号给店铺发 1 条任意消息(入站,触发 NAL_process)")
print(f"     30 秒后输出每个 PID 的 NAL_process / sendRequest fire 数对比")
print()

for remaining in range(DURATION, 0, -5):
    elapsed = DURATION - remaining + 5
    print(f"     [waiting] {elapsed}s elapsed,还剩 {remaining - 5}s")
    time.sleep(5)

print(f"\n========== results ==========")
results = []
for c in clients:
    try:
        st = c["api"].stat()
        results.append({
            "pid": c["pid"],
            "NAL_process": st.get("NAL_process", 0),
            "NAL_data_mode": st.get("NAL_data_mode", 0),
            "NAL_header_mode": st.get("NAL_header_mode", 0),
            "sendRequest": st.get("sendRequest", 0),
            "has_wtnet": st.get("has_wtnet"),
            "has_libaccs": st.get("has_libaccs"),
        })
    except Exception as e:
        results.append({"pid": c["pid"], "err": str(e)})
    finally:
        try: c["sess"].detach()
        except Exception: pass

# 按 NAL_process count 排序
results.sort(key=lambda x: -(x.get("NAL_process") or 0))

print(f"{'PID':<10} {'wtnet':<8} {'accs':<8} {'NAL_proc':<10} {'NAL_data':<10} {'NAL_hdr':<10} {'sendReq':<10}")
print("-" * 75)
for r in results:
    if "err" in r:
        print(f"{r['pid']:<10} ERROR: {r['err']}")
        continue
    pid = r["pid"]
    wt = "Y" if r.get("has_wtnet") else "-"
    ax = "Y" if r.get("has_libaccs") else "-"
    nal = r.get("NAL_process", 0)
    nald = r.get("NAL_data_mode", 0)
    nalh = r.get("NAL_header_mode", 0)
    sr = r.get("sendRequest", 0)
    flag = ""
    if nal > 0:
        flag = "  ★ NAL_process winner"
        if nald > 0:
            flag += " (含 data 模式)"
    print(f"{pid:<10} {wt:<8} {ax:<8} {nal:<10} {nald:<10} {nalh:<10} {sr:<10}{flag}")

# Top winner
nal_winners = [r for r in results if r.get("NAL_process", 0) > 0]
if not nal_winners:
    print(f"\n[!] 所有 PID 上 NAL_process 都 0 fire — 可能千牛当前没有入站消息流")
    print(f"    a) 检查千牛是否真的在线 + 收到消息")
    print(f"    b) wtnet+0x1c4f0 偏移可能在不同版本不一样,确认 RVA")
    print(f"    c) 入站可能走另一个进程(没在你给的 PID 列表里)")
else:
    winner = nal_winners[0]
    pid = winner["pid"]
    nald = winner.get("NAL_data_mode", 0)
    print(f"\n[★★★] NAL_process winner PID = {pid}  (fire={winner['NAL_process']}, data_mode={nald})")
    print(f"\n[*] 下一步用这个 PID 跑 v38 完整三段验证:")
    print(f"    python tools/run_v38_endgame.py {pid} QNRECON-V38B-MARKER-99887")
