/*
 * Hook aim.dll candidate push handlers discovered via ACCSClient walk.
 *
 * Top 3 candidates from probe_walk_accsclient.js (ranked by slot count):
 *   aim.dll+0x56fd10  slots=4  ← prime candidate
 *   aim.dll+0x569798  slots=3
 *   aim.dll+0x568cb0  slots=2
 *
 * For each fire: scan args[0..7] (direct + 1-level deref) for LWP frame
 * containing sender_nick + receiver_nick. Whichever consistently produces
 * valid extraction = the push handler.
 *
 * Hook count = 3.  Within AlibabaProtect budget.
 */

'use strict';

const CANDIDATES = [
    { name: 'cand_56fd10', rva: 0x56fd10 },
    { name: 'cand_569798', rva: 0x569798 },
    { name: 'cand_568cb0', rva: 0x568cb0 },
];

const SCAN_BYTES = 4096;
const PROBE_INDICES = [5, 3, 4, 6, 7, 2, 1, 0];
const PROBE_DEREF = [0, 8, 0x10, 0x18, 0x20, 0x28, 0x30];

function isReadable(p, n) { try { p.readByteArray(n || 8); return true; } catch (e) { return false; } }
function ts() { return new Date().toISOString().slice(11, 23); }

const LWP_PREFIX = [0x4c, 0x57, 0x50, 0x20, 0x2f];
const ANCHOR_CN = [0x40,0x63,0x6e,0x74,0x61,0x6f,0x62,0x61,0x6f];
const ANCHOR_SENDER = [0x73,0x65,0x6e,0x64,0x65,0x72,0x5f,0x6e,0x69,0x63,0x6b];
const ANCHOR_RECV = [0x72,0x65,0x63,0x65,0x69,0x76,0x65,0x72,0x5f,0x6e,0x69,0x63,0x6b];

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

function readUtf8At(u8, prefixLen, strLen) {
    try { return new TextDecoder('utf-8', { fatal: false }).decode(u8.subarray(prefixLen, prefixLen + strLen)); }
    catch (e) { return ''; }
}

function readMsgPackStr(u8, i) {
    if (i >= u8.length) return null;
    const b = u8[i];
    if ((b & 0xe0) === 0xa0) return { prefixLen: 1, strLen: b & 0x1f };
    if (b === 0xd9 && i + 1 < u8.length) return { prefixLen: 2, strLen: u8[i + 1] };
    if (b === 0xda && i + 2 < u8.length) return { prefixLen: 3, strLen: (u8[i + 1] << 8) | u8[i + 2] };
    return null;
}

function extractSenderReceiver(u8) {
    let sender = null, receiver = null;
    // 找 sender_nick / receiver_nick key 字符串后面紧跟的 value
    let pos = 0;
    while (pos < u8.length - 12) {
        // 查找 sender_nick(11 字节) 或 receiver_nick(13 字节) 作为 MsgPack str
        const senderAt = findBytes(u8.subarray(pos), ANCHOR_SENDER);
        const recvAt = findBytes(u8.subarray(pos), ANCHOR_RECV);
        let nextEvent = -1, isReceiver = false;
        if (senderAt >= 0 && (recvAt < 0 || senderAt + pos < recvAt + pos)) {
            nextEvent = pos + senderAt;
            isReceiver = false;
        } else if (recvAt >= 0) {
            nextEvent = pos + recvAt;
            isReceiver = true;
        } else break;

        // value 应该紧跟在 key 字符串后(MsgPack: <key str><value str>)
        const keyEnd = nextEvent + (isReceiver ? 13 : 11);
        if (keyEnd >= u8.length) break;
        const valHdr = readMsgPackStr(u8, keyEnd);
        if (valHdr && valHdr.strLen > 0 && valHdr.strLen < 100) {
            const text = readUtf8At(u8.subarray(keyEnd), valHdr.prefixLen, valHdr.strLen);
            if (text) {
                const cleaned = text.replace(/^cntaobao/, '');
                if (isReceiver) receiver = receiver || cleaned;
                else sender = sender || cleaned;
            }
        }
        pos = keyEnd + 1;
    }
    return { sender, receiver };
}

function tryExtract(p) {
    if (!isReadable(p, 32)) return null;
    let buf;
    try { buf = p.readByteArray(SCAN_BYTES); } catch (e) { return null; }
    if (!buf) return null;
    const u8 = new Uint8Array(buf);

    const lwpAt = findBytes(u8.subarray(0, Math.min(u8.length, 128)), LWP_PREFIX);
    const cnAt = findBytes(u8, ANCHOR_CN);
    const sf = findBytes(u8, ANCHOR_SENDER);
    const rf = findBytes(u8, ANCHOR_RECV);

    const fields = extractSenderReceiver(u8);

    // 必须有 sender 或 receiver,否则没价值
    if (!fields.sender && !fields.receiver && lwpAt < 0 && cnAt < 0) return null;

    return {
        lwpAt, cnAt, senderKeyAt: sf, recvKeyAt: rf,
        sender: fields.sender, receiver: fields.receiver,
        head96: dumpHex(p, 96),
    };
}

function searchArgs(args) {
    // 直接 + 解引用扫每个 arg
    for (const idx of PROBE_INDICES) {
        const a = args[idx];
        if (!a || a.isNull()) continue;
        const r = tryExtract(a);
        if (r) return { source: 'args[' + idx + ']', ...r };
        for (const off of PROBE_DEREF) {
            try {
                if (!isReadable(a.add(off), 8)) continue;
                const p = a.add(off).readPointer();
                if (!p || p.isNull()) continue;
                const r2 = tryExtract(p);
                if (r2) return { source: 'args[' + idx + ']+0x' + off.toString(16), ...r2 };
            } catch (e) {}
        }
    }
    return null;
}

const stats = {};
for (const c of CANDIDATES) stats[c.name] = { fires: 0, hits: 0, sender_hits: 0, receiver_hits: 0 };
let firstSampleByName = {};

function install(aim) {
    for (const c of CANDIDATES) {
        try {
            Interceptor.attach(aim.base.add(c.rva), {
                onEnter(args) {
                    const s = stats[c.name];
                    s.fires++;
                    const r = searchArgs(args);
                    if (r) {
                        s.hits++;
                        if (r.sender) s.sender_hits++;
                        if (r.receiver) s.receiver_hits++;
                        if (!firstSampleByName[c.name]) {
                            firstSampleByName[c.name] = r;
                            console.log('\n[' + ts() + '] [★ ' + c.name + ' first valid extract]');
                            console.log('  source=' + r.source);
                            console.log('  lwpAt=' + r.lwpAt + '  cnAt=' + r.cnAt + '  senderKeyAt=' + r.senderKeyAt + '  recvKeyAt=' + r.recvKeyAt);
                            console.log('  sender=' + r.sender + '  receiver=' + r.receiver);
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
        console.log('\n========== aim hook leaderboard @ ' + ts() + ' ==========');
        for (const c of CANDIDATES) {
            const s = stats[c.name];
            console.log('  ' + c.name + '  fires=' + s.fires + '  valid_extracts=' + s.hits + '  sender=' + s.sender_hits + '  receiver=' + s.receiver_hits);
        }
        console.log('============================================================\n');
    }, 8000);
}

console.log('[probe_aim_inbound] starting on pid=' + Process.id);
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
    } else if (polls % 30 === 0) {
        console.log('[wait] aim.dll still loading @ ' + (polls * 100) + 'ms');
    }
}, 100);
