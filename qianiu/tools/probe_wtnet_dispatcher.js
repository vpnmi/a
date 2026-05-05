/*
 * wtnet+0x1ca00 dispatcher hook — 9.97 inbound rescue.
 *
 * Background: in 9.96 we proved (round v39, 40-round RE) that wtnet+0x1ca00
 * is the TLS-decrypted event dispatcher. It fires ~120 times per receive
 * window and feeds session_ctx->cb_table[5] which in 9.96 was libaccs+0x143f0.
 *
 * In 9.97 the BUSINESS-layer push handler (libaccs+0x143f0) changed semantics,
 * but the NETWORK-layer dispatcher (wtnet+0x1ca00) is far more stable — it's
 * the slightssl→event glue, not a feature handler.
 *
 * Goal: scan args[0..7] of dispatcher, find which one carries the LWP frame
 * directly, lock and emit inbound events.
 *
 * Hook count = 1 (wtnet only). AlibabaProtect-safe.
 */

'use strict';

const DISPATCHER_RVA = 0x1ca00;
const SCAN_LEN = 4096;
const PROBE_INDICES = [3, 4, 5, 6, 7, 2, 1];
const PROBE_DEREF = [0, 8, 0x10, 0x18, 0x20, 0x28, 0x30, 0x38, 0x40];

function isReadable(p, n) { try { p.readByteArray(n || 8); return true; } catch (e) { return false; } }
function ts() { return new Date().toISOString().slice(11, 23); }

function dumpHex(p, n) {
    try {
        const b = p.readByteArray(n);
        if (!b) return '(no buf)';
        return Array.from(new Uint8Array(b)).map(x => x.toString(16).padStart(2, '0')).join('');
    } catch (e) { return '(unread)'; }
}

const LWP_PREFIX = [0x4c, 0x57, 0x50, 0x20, 0x2f]; // "LWP /"
const ANCHOR_CNTAOBAO = [0x40,0x63,0x6e,0x74,0x61,0x6f,0x62,0x61,0x6f]; // "@cntaobao"
const ANCHOR_ACCS = [0x61,0x63,0x63,0x73,0x2d,0x69,0x6d,0x70,0x61,0x61,0x73]; // "accs-impaas"

function findBytes(u8, needle) {
    outer: for (let i = 0; i <= u8.length - needle.length; i++) {
        for (let j = 0; j < needle.length; j++) {
            if (u8[i + j] !== needle[j]) continue outer;
        }
        return i;
    }
    return -1;
}

function scanForFrame(p) {
    if (!p || p.isNull() || !isReadable(p, 64)) return null;
    let buf;
    try { buf = p.readByteArray(SCAN_LEN); } catch (e) { return null; }
    if (!buf) return null;
    const u8 = new Uint8Array(buf);
    // 找 "LWP /" 或锚点
    const lwpAt = findBytes(u8.subarray(0, Math.min(u8.length, 128)), LWP_PREFIX);
    if (lwpAt >= 0) return { ptr: p.add(lwpAt), kind: 'lwp@+0x' + lwpAt.toString(16) };
    const cn = findBytes(u8, ANCHOR_CNTAOBAO);
    const accs = findBytes(u8, ANCHOR_ACCS);
    if (cn >= 0 || accs >= 0) {
        return { ptr: p, kind: 'anchor cn=' + cn + ' accs=' + accs };
    }
    return null;
}

const stats = { fires: 0, candidates: 0, locks: 0 };
let resolved = null; // { argIdx, derefOff, kind }

console.log('[probe_wtnet] starting on pid=' + Process.id);

const wtnet = Process.findModuleByName('wtnet.dll');
if (!wtnet) {
    console.log('[FATAL] wtnet.dll not loaded');
} else {
    console.log('[+] wtnet.dll @ ' + wtnet.base);
    Interceptor.attach(wtnet.base.add(DISPATCHER_RVA), {
        onEnter(args) {
            stats.fires++;
            // 已锁定路径
            if (resolved !== null) {
                let p;
                try {
                    p = args[resolved.argIdx];
                    if (resolved.derefOff !== null) p = p.add(resolved.derefOff).readPointer();
                    const r = scanForFrame(p);
                    if (r) {
                        const head = dumpHex(r.ptr, 80);
                        console.log('[' + ts() + '] [LOCKED-FIRE #' + stats.fires + '] kind=' + r.kind + ' head80=' + head);
                    }
                } catch (e) {}
                return;
            }
            // 第一次:扫所有 arg + 解引用,找哪个有 LWP / 或 anchor
            for (const idx of PROBE_INDICES) {
                const a = args[idx];
                if (!a || a.isNull() || !isReadable(a, 8)) continue;
                // 直接当 buffer
                const r1 = scanForFrame(a);
                if (r1) {
                    resolved = { argIdx: idx, derefOff: null, kind: r1.kind };
                    stats.locks++;
                    console.log('[+] DISPATCHER LWP RESOLVED: args[' + idx + '] direct  ' + r1.kind);
                    console.log('    head80=' + dumpHex(r1.ptr, 80));
                    return;
                }
                // 当 ctx ptr,解引用各偏移
                for (const off of PROBE_DEREF) {
                    try {
                        if (!isReadable(a.add(off), 8)) continue;
                        const p = a.add(off).readPointer();
                        if (!p || p.isNull()) continue;
                        const r2 = scanForFrame(p);
                        if (r2) {
                            resolved = { argIdx: idx, derefOff: off, kind: r2.kind };
                            stats.locks++;
                            console.log('[+] DISPATCHER LWP RESOLVED: args[' + idx + ']+0x' + off.toString(16) + '  ' + r2.kind);
                            console.log('    head80=' + dumpHex(r2.ptr, 80));
                            return;
                        }
                    } catch (e) {}
                }
            }
            // 还没锁定:前 5 次 fire 时打全 args dump
            if (stats.fires <= 5) {
                stats.candidates++;
                console.log('[diag #' + stats.fires + '] no LWP found in any arg');
                for (let i = 0; i <= 7; i++) {
                    const a = args[i];
                    let head = '(unread)';
                    if (a && !a.isNull() && isReadable(a, 16)) head = dumpHex(a, 64);
                    console.log('  arg[' + i + ']=' + (a ? a.toString() : 'null') + ' head=' + head);
                }
            }
        }
    });
    console.log('[+] hooked wtnet+0x' + DISPATCHER_RVA.toString(16) + ' (dispatcher)');
    console.log('[*] 现在让买家发 1-2 条消息,等 10 秒看输出');

    setInterval(() => {
        console.log('[stats] fires=' + stats.fires + ' candidates=' + stats.candidates + ' locks=' + stats.locks +
                    (resolved ? ' RESOLVED=args[' + resolved.argIdx + ']' + (resolved.derefOff !== null ? '+0x' + resolved.derefOff.toString(16) : '') : ''));
    }, 5000);
}
