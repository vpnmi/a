/*
 * Qianniu Push Handler Endgame Probe v40
 * =======================================
 * v39 锁定:
 *   wtnet+0x1ca00 dispatcher → session_ctx->cb_table[5] → libaccs+0x143f0
 *   dispatcher fire 120 次,recv Δ=51,libaccs+0x143f0 fire 12 次
 *
 * v40 hook libaccs+0x143f0 — 上层入站 push handler 真函数
 *
 * 调用时 args(Ghidra 反编译):
 *   args[0] = cb_table 自身 ptr (this)
 *   args[1] = sess[7]  (byte)
 *   args[2] = a2  (ushort,来自原 dispatcher param_2)
 *   args[3] = a3  (byte,param_3)
 *   args[4] = a4  (uint,param_4)
 *   args[5] = a5  (void*,param_5,★ 最可能是数据 buffer)
 *
 * Hook 数 = 2(sanity + push_handler)
 */

'use strict';

const BUILD = '2026-04-29_pushhandler_v40';
const ARG_DUMP_BYTES = 4096;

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
    const ascU16 = utf16leToReadable(rawU8);
    const found = new Set();
    for (const p of PROBES) {
        if (asc.indexOf(p) !== -1) found.add(p + ':u8');
        if (ascU16.indexOf(p) !== -1) found.add(p + ':u16');
    }
    return [...found];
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

function getModules() {
    const out = [];
    for (const name of ['libaccs.dll', 'wtnet.dll', 'aim.dll', 'MessageSDKBiz.dll',
                         'MessageSDKModel.dll', 'AliWorkbench.exe', 'syncsdkbiz.dll']) {
        const m = Process.findModuleByName(name);
        if (m) out.push({ name: m.name, base: m.base, size: m.size });
    }
    return out;
}

function classifyPtr(p, modules) {
    if (!p || p.isNull()) return null;
    for (const m of modules) {
        if (p.compare(m.base) >= 0 && p.compare(m.base.add(m.size)) < 0) {
            return { mod: m.name, rva: p.sub(m.base) };
        }
    }
    return null;
}

console.log('======================================================');
console.log(' Qianniu Push Handler Endgame Probe v40');
console.log(`  pid=${Process.id}  Frida=${Frida.version}  BUILD=${BUILD}`);
console.log('======================================================');

const modules = getModules();
const libaccs = Process.findModuleByName('libaccs.dll');

const stats = {
    sendRequest: { count: 0 },
    pushHandler: { count: 0, samples: [], accsHits: 0, markerHits: 0 },
};
const labelCounts = {};
let labelName = null;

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

    // ★★★ push handler hook
    try {
        Interceptor.attach(libaccs.base.add(0x143f0), {
            onEnter(args) {
                const stat = stats.pushHandler;
                stat.count++;
                if (labelName) labelCounts[labelName].pushHandler = (labelCounts[labelName].pushHandler || 0) + 1;

                const sample = { hit: stat.count, ts: ts(), args: [] };
                let foundAccs = false;
                let foundMarker = false;

                for (let i = 0; i < 7; i++) {
                    const a = args[i];
                    if (!a) continue;
                    const ap = ptr(a.toString());
                    const cls = classifyPtr(ap, modules);
                    const clsStr = cls ? `${cls.mod}+0x${cls.rva.toString(16)}` : (isReadable(ap, 1) ? 'heap?' : ('imm/unread:' + ap.toString()));
                    const argInfo = { idx: i, ptr: ap.toString(), cls: clsStr };

                    // 尝试 dump 所有 ptr-like args(小 imm 跳过)
                    if (clsStr === 'heap?' || clsStr.startsWith('libaccs') || clsStr.startsWith('aim') ||
                        clsStr.startsWith('MessageSDK') || clsStr.startsWith('wtnet')) {
                        const d = dumpMem(ap, ARG_DUMP_BYTES);
                        if (d) {
                            argInfo.printable = d.printable;
                            argInfo.asc_u8 = d.ascii.slice(0, 300);
                            argInfo.asc_u16 = utf16leToReadable(d.raw).slice(0, 300);
                            argInfo.hex_head = d.hex.slice(0, 256);

                            const flags = detectAccsFields(d.raw);
                            if (flags.length > 0) {
                                argInfo.accs = flags;
                                foundAccs = true;
                            }
                            const mh = scanMarker(d.raw);
                            if (mh) {
                                argInfo.marker = { enc: mh.enc, off: '0x' + mh.off.toString(16) };
                                foundMarker = true;
                            }
                        }
                    }
                    sample.args.push(argInfo);
                }

                if (foundAccs) stat.accsHits++;
                if (foundMarker) stat.markerHits++;

                // 立即输出关键 hits
                if (foundMarker) {
                    console.log(`\n[★★★★★ MARKER HIT @ pushHandler #${stat.count}]`);
                    for (const a of sample.args) {
                        if (a.marker) {
                            console.log(`  arg${a.idx} ${a.ptr} (${a.cls})  marker @ +${a.marker.off} ${a.marker.enc}`);
                            console.log(`  asc_u8:  ${a.asc_u8}`);
                            console.log(`  asc_u16: ${a.asc_u16}`);
                        }
                    }
                } else if (foundAccs && stat.accsHits <= 4) {
                    console.log(`\n[★★ ACCS hit @ pushHandler #${stat.count}]`);
                    for (const a of sample.args) {
                        if (a.accs) {
                            console.log(`  arg${a.idx} ${a.ptr} (${a.cls})  ACCS=${a.accs.join(',')}`);
                            console.log(`  asc_u8: ${a.asc_u8.slice(0, 200)}`);
                        }
                    }
                } else if (stat.count <= 3) {
                    console.log(`\n[pushHandler #${stat.count}]`);
                    for (const a of sample.args) {
                        const tag = a.printable && a.printable > 8 ? `  (print=${a.printable})` : '';
                        console.log(`  arg${a.idx} ${a.ptr} (${a.cls})${tag}`);
                        if (a.asc_u8 && a.printable > 8) console.log(`    asc: ${a.asc_u8.slice(0, 120)}`);
                    }
                }

                if (stat.samples.length < 12) stat.samples.push(sample);
            }
        });
        console.log(`[+] hook pushHandler @ libaccs+0x143f0  ★★★`);
    } catch (e) { console.log(`[!] pushHandler hook failed: ${e}`); }
}

rpc.exports = {
    setMarker(m) { setMarker(m); return { ok: true, marker: currentMarker }; },
    label(name) { labelName = String(name); labelCounts[labelName] = {}; return { ok: true, name }; },
    unlabel() { const n = labelName; const c = labelCounts[n] || {}; labelName = null; return { name: n, counts: c }; },
    snapshot() {
        return {
            stats: {
                sendRequest: stats.sendRequest,
                pushHandler: { count: stats.pushHandler.count, accsHits: stats.pushHandler.accsHits, markerHits: stats.pushHandler.markerHits, samples_count: stats.pushHandler.samples.length },
            },
            labelCounts,
            currentMarker,
        };
    },
    samples() { return stats.pushHandler.samples; },
};
console.log(`[+] rpc.exports ready`);
