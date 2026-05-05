"""
PID winner 工具:同时 attach 所有 wtnet PID,各自 hook libaccs+0x38a0 sendRequest,
30 秒后比较 fire 数,fire 最高 = 真 IM 业务承载者。

用法:
    python tools/find_winner_pid.py PID1,PID2,PID3,...

期间你只需:店铺号给客户**连发 2-3 条消息**(任意内容)。
30 秒后自动输出 winner。
"""

import frida
import sys
import time
from pathlib import Path

if len(sys.argv) < 2:
    print("Usage: python find_winner_pid.py <PID1,PID2,...>", file=sys.stderr)
    sys.exit(1)

pids = [int(p.strip()) for p in sys.argv[1].split(",") if p.strip()]
DURATION = 30

PROBE_JS = """
'use strict';
let count = 0;
let lastBody = null;
const libaccs = Process.findModuleByName('libaccs.dll');
if (libaccs) {
    try {
        Interceptor.attach(libaccs.base.add(0x38a0), {
            onEnter(args) {
                count++;
                // 抓 ARequest+0x8 的 LWP 帧 path 一行,验证消息流量真假
                try {
                    const reqPtr = args[1];
                    if (reqPtr && !reqPtr.isNull()) {
                        const lwpPtr = reqPtr.add(0x8).readPointer();
                        if (lwpPtr && !lwpPtr.isNull()) {
                            const buf = lwpPtr.readByteArray(80);
                            if (buf) {
                                const u8 = new Uint8Array(buf);
                                let s = '';
                                for (let i = 0; i < u8.length; i++) {
                                    const c = u8[i];
                                    if (c >= 0x20 && c < 0x7f) s += String.fromCharCode(c);
                                    else if (c === 0x0a) break;
                                    else s += '.';
                                }
                                if (s.indexOf('LWP ') !== -1) lastBody = s;
                            }
                        }
                    }
                } catch (e) {}
            }
        });
    } catch (e) {}
}
rpc.exports.stat = () => ({ count, lastBody });
"""

print(f"[*] attaching {len(pids)} PIDs: {pids}")

clients = []
for pid in pids:
    try:
        sess = frida.attach(pid)
        s = sess.create_script(PROBE_JS)
        s.load()
        api = getattr(s, "exports_sync", None) or s.exports
        clients.append({"pid": pid, "sess": sess, "script": s, "api": api, "ok": True})
        print(f"    [+] pid={pid} attached")
    except Exception as e:
        print(f"    [!] pid={pid} attach failed: {e}")
        clients.append({"pid": pid, "ok": False, "err": str(e)})

ok_clients = [c for c in clients if c["ok"]]
if not ok_clients:
    print("[!] 没有 PID 能 attach")
    sys.exit(1)

print(f"\n[*] {len(ok_clients)} 个 PID attach 成功")
print(f"\n========== 操作指引 ==========")
print(f"[*] 接下来 {DURATION} 秒,请做:")
print(f"     店铺号(就是这些 PID 中 *正确那个* 登录的旺旺号)给客户**连发 2-3 条任意消息**")
print(f"     30 秒后自动比较哪个 PID 的 sendRequest fire 数最高 = 真承载者")
print(f"")

for remaining in range(DURATION, 0, -5):
    print(f"     [waiting] {DURATION - remaining + 5}s elapsed,还剩 {remaining - 5}s")
    time.sleep(5)

print(f"\n========== results ==========")
results = []
for c in ok_clients:
    try:
        stat = c["api"].stat()
        results.append({"pid": c["pid"], "count": stat.get("count", 0), "lastBody": stat.get("lastBody")})
    except Exception as e:
        results.append({"pid": c["pid"], "count": 0, "err": str(e)})
    finally:
        try: c["sess"].detach()
        except Exception: pass

results.sort(key=lambda x: -x.get("count", 0))

print(f"{'PID':<10} {'fire_count':<12} {'lastBody (LWP path)':<40}")
print("-" * 70)
for r in results:
    pid = r["pid"]
    cnt = r.get("count", 0)
    body = r.get("lastBody") or ""
    body = body[:60] if body else "(no body)"
    flag = "★ WINNER" if r is results[0] and cnt > 0 else ""
    print(f"{pid:<10} {cnt:<12} {body:<40}  {flag}")

if results[0]["count"] == 0:
    print(f"\n[!] 所有 PID 都 0 fire — 你这 30 秒内没真发消息,或者 PID 列表里没真承载者")
    print(f"    重跑 find_im_pid_v2 看是否有遗漏 PID,然后再来一遍这个工具")
else:
    winner = results[0]["pid"]
    print(f"\n[★] winner PID = {winner}  ({results[0]['count']} fires)")
    print(f"\n[*] 下一步用这个 PID 重跑 v30:")
    print(f"    python tools/run_v30_vtable_hunt.py {winner} QNRECON-V30B-MARKER-99887")
