"""
急救:对已知地址列表做 attach + readByteArray + 分析周围 ACCS 字段。

用于 v19 scan 找到 marker hit 但 wrapper 没拿到 console.log 详细 dump 的场合。
attach 同 PID,readByteArray 当前内存内容(只要 buffer 还没释放就能命中)。

用法:
    python tools/dump_at.py <PID> <addr1> [<addr2> ...]

例:
    python tools/dump_at.py 65480 0x172bbaa3d95 0x172bbaa3e99
"""

import frida
import sys
import time
from pathlib import Path

if len(sys.argv) < 3:
    print("Usage: python dump_at.py <PID> <addr1> [<addr2> ...]", file=sys.stderr)
    sys.exit(1)

pid = int(sys.argv[1])
addrs = sys.argv[2:]

JS = r"""
function readSafe(p, n) {
    try { return new Uint8Array(p.readByteArray(n)); } catch (e) { return null; }
}
function asc(u8) {
    if (!u8) return null;
    let s = '';
    for (let i = 0; i < u8.length; i++) {
        const c = u8[i];
        if (c >= 0x20 && c < 0x7f) s += String.fromCharCode(c);
        else if (c === 0x0a) s += '\\n';
        else if (c === 0x0d) s += '\\r';
        else s += '.';
    }
    return s;
}
function hex(u8) {
    if (!u8) return null;
    let s = '';
    for (let i = 0; i < u8.length; i++) s += u8[i].toString(16).padStart(2, '0');
    return s;
}
rpc.exports.dump = function(addr, before, after) {
    const p = ptr(addr);
    const pre = readSafe(p.sub(before), before);
    const hit = readSafe(p, after);
    const around = (asc(pre) || '') + (asc(hit) || '');
    const fields = [];
    ['LWP', 'receiver_nick', 'sender_nick', '@cntaobao', 'mid:', '/r/', '@cntalk', 'AIMMsg', 'syncTime', 'sendTime', 'cid', 'localid'].forEach(f => {
        if (around.indexOf(f) !== -1) fields.push(f);
    });
    return {
        addr: addr,
        pre_hex: hex(pre),
        pre_asc: asc(pre),
        hit_hex: hex(hit),
        hit_asc: asc(hit),
        accs_fields_near: fields,
    };
};
"""

here = Path(__file__).parent
out_dir = here / "out"
out_dir.mkdir(exist_ok=True)
ts_ = int(time.time())
log_path = out_dir / f"dump_{pid}_{ts_}.log"
log_fp = open(log_path, "w", encoding="utf-8", newline="")


def tee(*args):
    s = " ".join(str(a) for a in args)
    print(s)
    log_fp.write(s + "\n")
    log_fp.flush()


tee(f"[*] attach pid={pid}, dumping {len(addrs)} addresses")
tee(f"[*] log={log_path}")

session = frida.attach(pid)
script = session.create_script(JS)
script.load()
api = getattr(script, "exports_sync", None) or script.exports

for a in addrs:
    tee(f"\n========== {a} ==========")
    try:
        r = api.dump(a, 128, 320)
        tee(f"pre_hex: {r['pre_hex']}")
        tee(f"pre_asc: {r['pre_asc']}")
        tee(f"hit_hex: {r['hit_hex']}")
        tee(f"hit_asc: {r['hit_asc']}")
        tee(f"accs_fields_near: {r['accs_fields_near']}")
    except Exception as e:
        tee(f"[!] dump failed: {e}")

# 给 console.log 一些时间 flush(虽然此处没有,但保险)
time.sleep(0.5)

tee(f"\n[*] log saved: {log_path}")
log_fp.close()
session.detach()
