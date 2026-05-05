/*
 * Round 2 candidate hook test.  Skip already-ruled-out:
 *   0x56fd10  hook failed last round (probe its prologue separately)
 *   0x569798  hooked OK but fires=0 (not called at runtime)
 *   0x568cb0  hooked OK but fires=0
 *
 * Hook these 4 (high-slot, untested):
 *   0x5691e0  slots=2
 *   0x575b20  slots=2
 *   0x57f9e0  slots=2
 *   0x586fd0  slots=2
 *
 * Also dump 0x56fd10 prologue at startup to understand why hook failed
 * (likely a JMP thunk; we can follow target).
 *
 * Hook count = 4. Within budget.
 */

'use strict';

const CANDIDATES = [
    { name: 'cand_5691e0', rva: 0x5691e0 },
    { name: 'cand_575b20', rva: 0x575b20 },
    { name: 'cand_57f9e0', rva: 0x57f9e0 },
    { name: 'cand_586fd0', rva: 0x586fd0 },
];
const FAILED_LAST = [
    { name: 'failed_56fd10', rva: 0x56fd10 },
];

const SCAN_BYTES = 4096;
const PROBE_INDICES = [5, 3, 4, 6, 7, 2, 1, 0];
const PROBE_DEREF = [0, 8, 0x10, 0x18, 0x20, 0x28, 0x30];

function isReadable(p, n) { try { p.readByteArray(n || 8); return true; } catch (e) { return false; } }
function ts() { return new Date().toISOString().slice(11, 23); }

const ANCHOR_SENDER = [0x73,0x65,0x6e,0x64,0x65,0x72,0x5f,0x6e,0x69,0x63,0x6b];
const ANCHOR_RECV = [0x72,0x65,0x63,0x65,0x69,0x76,0x65,0x72,0x5f,0x6e,0x69,0x63,0x6b];
const ANCHOR_CN = [0x40,0x63,0x6e,0x74,0x61,0x6f,0x62,0x61,0x6f];
const LWP_PREFIX = [0x4c, 0x57, 0x50, 0x20, 0x2f];

function findBytes(u8, needle) {
    outer: for (let i = 0; i <= u8.length - needle.length; i++) {
        for (let j = 0; j < needle.length; j++) {
            if (u8[i + j] !== needle[j]) continue outer;
        }
        return i;
    }
    return -1;
}
function dumpHex(p, n) {
    try {
        const b = p.readByteArray(n);
        if (!b) return '';
        return Array.from(new Uint8Array(b)).map(x => x.toString(16).padStart(2, '0')).join('');
    } catch (e) { return ''; }
}

function quickAnchor(p) {
    if (!isReadable(p, 64)) return null;
    let buf;
    try { buf = p.readByteArray(SCAN_BYTES); } catch (e) { return null; }
    if (!buf) return null;
    const u8 = new Uint8Array(buf);
    const cn = findBytes(u8, ANCHOR_CN);
    const sn = findBytes(u8, ANCHOR_SENDER);
    const rn = findBytes(u8, ANCHOR_RECV);
    const lp = findBytes(u8.subarray(0, Math.min(u8.length, 128)), LWP_PREFIX);
    if (cn < 0 && sn < 0 && rn < 0 && lp < 0) return null;
    return { cn, sn, rn, lp, head96: dumpHex(p, 96) };
}

function searchArgs(args) {
    for (const idx of PROBE_INDICES) {
        const a = args[idx];
        if (!a || a.isNull()) continue;
        const r = quickAnchor(a);
        if (r) return { source: 'args[' + idx + ']', ...r };
        for (const off of PROBE_DEREF) {
            try {
                if (!isReadable(a.add(off), 8)) continue;
                const p = a.add(off).readPointer();
                if (!p || p.isNull()) continue;
                const r2 = quickAnchor(p);
                if (r2) return { source: 'args[' + idx + ']+0x' + off.toString(16), ...r2 };
            } catch (e) {}
        }
    }
    return null;
}

const stats = {};
const firstSample = {};

function install(aim) {
    // 先 dump 失败候选的 prologue,看是不是 JMP thunk
    for (const f of FAILED_LAST) {
        const p = aim.base.add(f.rva);
        const hex = dumpHex(p, 32);
        console.log('\n[diag ' + f.name + ' @ aim.dll+0x' + f.rva.toString(16) + ']');
        console.log('  prologue 32B: ' + hex);
        // 解析第一字节判断
        if (hex.startsWith('e9')) {
            console.log('  → starts with 0xE9 (relative JMP) - read offset to find true target');
            try {
                const offset = p.add(1).readS32();
                const target = p.add(5).add(offset);
                const tmod = Process.findModuleByAddress(target);
                if (tmod) console.log('  → JMP target: ' + tmod.name + '+0x' + target.sub(tmod.base).toString(16));
                else console.log('  → JMP target: ' + target);
            } catch (e) {}
        } else if (hex.startsWith('ff25')) {
            console.log('  → starts with 0xFF 0x25 (indirect JMP via IAT) - imported function thunk');
        } else if (hex.match(/^48 ?89 ?5c ?24/) || hex.match(/^48 ?83 ?ec/) || hex.match(/^40 ?53/)) {
            console.log('  → looks like normal x64 function prologue - hook failure may be interception conflict');
        } else {
            console.log('  → unrecognized prologue, may be jump table / data');
        }
    }

    // 装 4 个新候选
    for (const c of CANDIDATES) {
        stats[c.name] = { fires: 0, hits: 0, sender: 0, receiver: 0, lwp: 0, cn: 0 };
        try {
            Interceptor.attach(aim.base.add(c.rva), {
                onEnter(args) {
                    const s = stats[c.name];
                    s.fires++;
                    const r = searchArgs(args);
                    if (r) {
                        s.hits++;
                        if (r.lp >= 0) s.lwp++;
                        if (r.cn >= 0) s.cn++;
                        if (r.sn >= 0) s.sender++;
                        if (r.rn >= 0) s.receiver++;
                        if (!firstSample[c.name]) {
                            firstSample[c.name] = r;
                            console.log('\n[' + ts() + '] [★ ' + c.name + ' first anchor hit]');
                            console.log('  source=' + r.source + '  lwpAt=' + r.lp + '  cnAt=' + r.cn + '  senderKeyAt=' + r.sn + '  recvKeyAt=' + r.rn);
                            console.log('  head96=' + r.head96);
                        }
                    }
                }
            });
            console.log('[+] hooked ' + c.name + ' @ aim.dll+0x' + c.rva.toString(16));
        } catch (e) {
            console.log('[!] hook ' + c.name + ' failed: ' + e.message);
        }
    }

    setInterval(() => {
        console.log('\n========== aim hook v2 leaderboard @ ' + ts() + ' ==========');
        for (const c of CANDIDATES) {
            const s = stats[c.name];
            console.log('  ' + c.name + '  fires=' + s.fires + '  hits=' + s.hits + '  lwp=' + s.lwp + '  cn=' + s.cn + '  sender=' + s.sender + '  receiver=' + s.receiver);
        }
        console.log('==============================================================\n');
    }, 8000);
}

console.log('[probe_aim_inbound_v2] starting on pid=' + Process.id);
let polls = 0;
const timer = setInterval(() => {
    polls++;
    const aim = Process.findModuleByName('aim.dll');
    if (aim) {
        clearInterval(timer);
        console.log('[+] aim.dll loaded after ' + (polls * 100) + 'ms @ ' + aim.base);
        install(aim);
    } else if (polls > 600) {
        clearInterval(timer);
        console.log('[FATAL] aim.dll never loaded');
    }
}, 100);
