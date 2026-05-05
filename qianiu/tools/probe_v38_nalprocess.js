/*
 * Qianniu NAL_process Endgame Probe v38
 * ======================================
 * Ghidra 反编译铁证:
 *   wtnet+0x1c4f0 = NAL_process(NAL_Session*, void* buf, uint datalen, void* ctx)
 *   datalen == 0xffffffff → header 模式
 *   datalen != 0xffffffff → ★ 数据模式,buf 是入站消息缓冲
 *
 * Hook 数 = 2(sanity + NAL_process)
 */

'use strict';

const HOOK_TARGETS = [
    ['sendRequest', 'libaccs.dll', 0x38a0],   // sanity
    ['NAL_process', 'wtnet.dll',   0x1c4f0],  // ★★★ 入站咽喉
];

const BUILD = '2026-04-29_endgame_v38';
const BUF_DUMP_BYTES = 2048;

const PROBES = ['LWP', 'receiver_nick', 'sender_nick', '@cntaobao', '@cntalk',
                'mid:', '/r/', 'AIMMsg', 'serviceId', 'MessageSend', 'MessageReceive',
                'Typing', 'accs-impaas', 'cid', 'localid', 'sendTime'];

function ts() { return new Date().toISOString().slice(11, 23); }
function isReadable(p, n) { try { p.readByteArray(n || 8); return true; } catch (e) { return false; } }

function dumpMem(p, max) {
    if (!p || p.isNull() || !isReadable(p, 1)) return null;
    let buf;
    try { buf = p.readByteArray(max || 256); } catch (e) { return null; }
    const u8 = new Uint8Array(buf);
    let hex = '', ascii = '', printable = 0;
    for (let i = 0; i < u8.length; i++) {
        const c = u8[i];
        hex += c.toString(16).padStart(2, '0');
        if (c >= 0x20 && c < 0x7f) { ascii += String.fromCharCode(c); printable++; }
        else if (c === 0x0a) ascii += '\\n';
        else if (c === 0x0d) ascii += '\\r';
        else ascii += '.';
    }
    return { hex, ascii, len: u8.length, printable, raw: u8 };
}

function utf16leToReadable(u8) {
    let s = '';
    for (let i = 0; i + 1 < u8.length; i += 2) {
        const lo = u8[i], hi = u8[i + 1];
        if (hi === 0 && lo >= 0x20 && lo < 0x7f) s += String.fromCharCode(lo);
        else s += '.';
    }
    return s;
}

function encodeUtf8(str) {
    if (typeof TextEncoder !== 'undefined') return new TextEncoder().encode(str);
    const out = new Uint8Array(str.length);
    for (let i = 0; i < str.length; i++) out[i] = str.charCodeAt(i) & 0xff;
    return out;
}
function encodeUtf16le(str) {
    const out = new Uint8Array(str.length * 2);
    for (let i = 0; i < str.length; i++) {
        const c = str.charCodeAt(i);
        out[i * 2] = c & 0xff;
        out[i * 2 + 1] = (c >> 8) & 0xff;
    }
    return out;
}
function indexOfBytes(hay, needle) {
    if (!hay || !needle || needle.length === 0 || hay.length < needle.length) return -1;
    outer: for (let i = 0; i <= hay.length - needle.length; i++) {
        for (let j = 0; j < needle.length; j++) {
            if (hay[i + j] !== needle[j]) continue outer;
        }
        return i;
    }
    return -1;
}
function detectAccsFields(rawU8) {
    if (!rawU8) return [];
    let asc = '';
    for (let i = 0; i < rawU8.length; i++) {
        const c = rawU8[i];
        asc += (c >= 0x20 && c < 0x7f) ? String.fromCharCode(c) : '.';
    }
    const found = [];
    for (const p of PROBES) {
        if (asc.indexOf(p) !== -1) found.push(p);
    }
    return found;
}

let currentMarker = null;
let markerU8 = null;
let markerU16 = null;
function setMarker(m) {
    currentMarker = m;
    if (m) { markerU8 = encodeUtf8(m); markerU16 = encodeUtf16le(m); }
    else { markerU8 = markerU16 = null; }
}
function scanMarker(rawU8) {
    if (!currentMarker || !rawU8) return null;
    const i8 = indexOfBytes(rawU8, markerU8);
    if (i8 >= 0) return { enc: 'utf8', off: i8 };
    const i16 = indexOfBytes(rawU8, markerU16);
    if (i16 >= 0) return { enc: 'utf16le', off: i16 };
    return null;
}

console.log('======================================================');
console.log(' Qianniu NAL_process Endgame Probe v38');
console.log(`  pid=${Process.id}  Frida=${Frida.version}  BUILD=${BUILD}`);
console.log('======================================================');

const stats = {};
const labelCounts = {};
let labelName = null;

for (const [name, mod, rva] of HOOK_TARGETS) {
    stats[name] = { count: 0, header_mode: 0, data_mode: 0, samples: [], accsHits: 0, markerHits: 0 };
}

// sendRequest sanity hook
{
    const libaccs = Process.findModuleByName('libaccs.dll');
    if (libaccs) {
        try {
            Interceptor.attach(libaccs.base.add(0x38a0), {
                onEnter(args) {
                    stats.sendRequest.count++;
                    if (labelName) labelCounts[labelName].sendRequest = (labelCounts[labelName].sendRequest || 0) + 1;
                }
            });
            console.log(`[+] hook sendRequest @ libaccs+0x38a0`);
        } catch (e) { console.log(`[!] sendRequest hook failed: ${e}`); }
    }
}

// ★★★ NAL_process hook
{
    const wtnet = Process.findModuleByName('wtnet.dll');
    if (!wtnet) {
        console.log('[FATAL] wtnet.dll not loaded');
    } else {
        try {
            Interceptor.attach(wtnet.base.add(0x1c4f0), {
                onEnter(args) {
                    const stat = stats.NAL_process;
                    stat.count++;
                    if (labelName) labelCounts[labelName].NAL_process = (labelCounts[labelName].NAL_process || 0) + 1;

                    const sess = args[0];
                    const bodyBuf = args[1];
                    const datalenRaw = args[2].toInt32();
                    const datalenU = datalenRaw >>> 0;
                    const ctx = args[3];

                    if (datalenU === 0xffffffff) {
                        stat.header_mode++;
                        if (labelName) labelCounts[labelName].NAL_process_header = (labelCounts[labelName].NAL_process_header || 0) + 1;
                        // header 模式数据需深挖,简短记录
                        if (stat.samples.length < 8) {
                            stat.samples.push({
                                hit: stat.count, ts: ts(), mode: 'header',
                                sess: sess.toString(), buf: bodyBuf.toString(),
                                ctx: ctx.toString(),
                            });
                        }
                        return;
                    }

                    // ★ 数据模式:bodyBuf 是 datalen 字节的入站数据
                    stat.data_mode++;
                    if (labelName) labelCounts[labelName].NAL_process_data = (labelCounts[labelName].NAL_process_data || 0) + 1;

                    const dumpLen = Math.min(datalenU, BUF_DUMP_BYTES);
                    let bufDump = null;
                    if (bodyBuf && !bodyBuf.isNull()) {
                        bufDump = dumpMem(bodyBuf, dumpLen);
                    }

                    let accs = [];
                    let marker = null;
                    if (bufDump) {
                        accs = detectAccsFields(bufDump.raw);
                        marker = scanMarker(bufDump.raw);
                        if (accs.length > 0) stat.accsHits++;
                        if (marker) stat.markerHits++;
                    }

                    // 立即打印重要 hit
                    const isImportant = accs.length > 0 || marker || stat.data_mode <= 4;
                    if (isImportant) {
                        const accsTag = accs.length > 0 ? ` ACCS=${accs.join(',')}` : '';
                        const markerTag = marker ? ` ★MARKER@+${marker.off.toString(16)}/${marker.enc}` : '';
                        console.log(`\n[NAL_process #${stat.count}/data #${stat.data_mode}] datalen=${datalenU}${accsTag}${markerTag}`);
                        if (bufDump) {
                            console.log(`  hex(0..256): ${bufDump.hex.slice(0, 512)}`);
                            console.log(`  asc(0..256): ${bufDump.ascii.slice(0, 256)}`);
                            if (bufDump.len > 256) {
                                console.log(`  asc(256..512): ${bufDump.ascii.slice(256, 512)}`);
                            }
                        }
                        if (marker) {
                            const ctxStart = Math.max(0, marker.off - 64);
                            const ctxEnd = Math.min(bufDump.raw.length, marker.off + 192);
                            let ctxAsc = '';
                            for (let j = ctxStart; j < ctxEnd; j++) {
                                const c = bufDump.raw[j];
                                ctxAsc += (c >= 0x20 && c < 0x7f) ? String.fromCharCode(c) : '.';
                            }
                            console.log(`  ★★★ marker context: ${ctxAsc}`);
                        }
                    }

                    if (stat.samples.length < 12) {
                        stat.samples.push({
                            hit: stat.count, ts: ts(), mode: 'data', datalen: datalenU,
                            sess: sess.toString(), buf: bodyBuf.toString(), ctx: ctx.toString(),
                            accs, marker,
                            asc_head: bufDump ? bufDump.ascii.slice(0, 200) : null,
                            hex_head: bufDump ? bufDump.hex.slice(0, 256) : null,
                        });
                    }
                }
            });
            console.log(`[+] hook NAL_process @ wtnet+0x1c4f0  ★★★ 入站咽喉`);
        } catch (e) { console.log(`[!] NAL_process hook failed: ${e}`); }
    }
}

rpc.exports = {
    setMarker(m) { setMarker(m); return { ok: true, marker: currentMarker }; },
    label(name) { labelName = String(name); labelCounts[labelName] = {}; return { ok: true, name }; },
    unlabel() { const n = labelName; const c = labelCounts[n] || {}; labelName = null; return { name: n, counts: c }; },
    snapshot() { return { stats, labelCounts, currentMarker }; },
    samples() { return stats.NAL_process ? stats.NAL_process.samples : []; },
};
console.log(`[+] rpc.exports ready`);
console.log('\n[*] 等 wrapper 协调');
