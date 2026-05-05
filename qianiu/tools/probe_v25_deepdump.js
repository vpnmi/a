/*
 * Qianniu Deep-Dump Probe v25
 * ============================
 * 立足点(v24 实证):
 *   PID=53976 是承载者,cb_aim_507408 / cb_accs_2ada0 在 recv-in fire 16x,
 *   远高于 idle 基线 2x → 它们在消息流路径上
 *
 * 但 a1 256B dump 没 ACCS 字段 — 因为字段是 utf-16le QString:
 *   "d.0.5.7" / "b.2.a.a.d.e.2.2" / "3.c.e.8.d.6.7.2" / "w0JBhV7sD"
 *   = 消息 ID 的 hex string + base64 token,Qt 内部 utf-16
 *
 * v25 改进:
 *   1. dump 2KB(原 256B 太短)
 *   2. 二级解引用:扫 args 内每个 8 字节对齐 ptr,对它们各 dump 1KB
 *   3. 双编码 ACCS probes(utf-8 + utf-16le)
 *   4. marker scan:wrapper 传入独特字符串,在所有 dump 双编码扫,命中标 ★★★
 *
 * Hook 数 = 4(sendRequest sanity + 3 cb),配额内
 */

'use strict';

const HOOK_TARGETS = [
    ['sendRequest',     'libaccs.dll',          0x38a0],
    ['cb_aim_507408',   'aim.dll',              0x507408],
    ['cb_accs_2ada0',   'libaccs.dll',          0x2ada0],
    ['cb_model_5484e8', 'MessageSDKModel.dll',  0x5484e8],
];

const BUILD = '2026-04-29_p0-deepdump_v25';
const ARG_DUMP_BYTES = 2048;
const DEREF_SCAN_BYTES = 256;     // 在 arg 头 256B 范围内找指针
const DEREF_DUMP_BYTES = 1024;    // 解引用后 dump 这么多

const PROBES = ['LWP', 'receiver_nick', 'sender_nick', '@cntaobao', '@cntalk',
                'mid:', '/r/', 'AIMMsg', 'serviceId', 'MessageSend', 'Typing',
                'accs-impaas', 'cid', 'localid', 'syncTime', 'sendTime'];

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

// 把 utf-16le 解码成可读 ASCII(把每偶数字节当字符)
function utf16leToReadable(u8) {
    let s = '';
    for (let i = 0; i + 1 < u8.length; i += 2) {
        const lo = u8[i], hi = u8[i + 1];
        // 仅 BMP ASCII 字符:hi=0 + lo 是可打印 ASCII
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
    const ascU8 = (function() {
        let s = '';
        for (let i = 0; i < rawU8.length; i++) {
            const c = rawU8[i];
            s += (c >= 0x20 && c < 0x7f) ? String.fromCharCode(c) : '.';
        }
        return s;
    })();
    const ascU16 = utf16leToReadable(rawU8);

    const found = new Set();
    for (const probe of PROBES) {
        if (ascU8.indexOf(probe) !== -1) found.add(probe + ':u8');
        if (ascU16.indexOf(probe) !== -1) found.add(probe + ':u16');
    }
    return [...found];
}

let currentMarker = null;
let markerU8 = null;
let markerU16 = null;

function setMarker(m) {
    currentMarker = m;
    if (m) {
        markerU8 = encodeUtf8(m);
        markerU16 = encodeUtf16le(m);
    } else {
        markerU8 = markerU16 = null;
    }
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
console.log(' Qianniu DeepDump Probe v25');
console.log(`  pid=${Process.id}  Frida=${Frida.version}  BUILD=${BUILD}`);
console.log('======================================================');

const modules = getModules();
const hookStats = {};
const labelHookCounts = {};
let labelName = null;

for (const [name, mod, rva] of HOOK_TARGETS) {
    hookStats[name] = { count: 0, samples: [], accsHits: 0, markerHits: 0, mod, rva: '0x' + rva.toString(16) };
}

function recordHit(name, args) {
    const stat = hookStats[name];
    stat.count++;
    if (labelName !== null) {
        labelHookCounts[labelName][name] = (labelHookCounts[labelName][name] || 0) + 1;
    }
    if (stat.samples.length >= 6) return;

    const sample = { hit: stat.count, ts: ts(), args: [] };

    for (let i = 0; i <= 4; i++) {
        const a = args[i];
        if (!a) continue;
        const ap = ptr(a.toString());
        const cls = classifyPtr(ap, modules);
        const clsStr = cls ? `${cls.mod}+0x${cls.rva.toString(16)}` : (isReadable(ap, 1) ? 'heap?' : 'unreadable');
        const argInfo = { idx: i, ptr: ap.toString(), cls: clsStr };

        // L1 dump
        const looksWorth = clsStr === 'heap?' || (cls && ['libaccs.dll','aim.dll','MessageSDKBiz.dll','MessageSDKModel.dll'].includes(cls.mod));
        if (looksWorth) {
            const d = dumpMem(ap, ARG_DUMP_BYTES);
            if (d) {
                argInfo.l1_asc_u8 = d.ascii.slice(0, 200);
                argInfo.l1_asc_u16 = utf16leToReadable(d.raw).slice(0, 200);
                argInfo.l1_hex_head = d.hex.slice(0, 256);
                argInfo.l1_printable = d.printable;

                // ACCS 字段检测(双编码)
                const flags = detectAccsFields(d.raw);
                if (flags.length > 0) {
                    argInfo.l1_accs = flags;
                    stat.accsHits++;
                }

                // Marker scan
                const mh = scanMarker(d.raw);
                if (mh) {
                    argInfo.l1_marker = { enc: mh.enc, off: '0x' + mh.off.toString(16) };
                    stat.markerHits++;
                    console.log(`\n[★★★ MARKER ${name} arg${i}.L1 +${mh.off.toString(16)} ${mh.enc}]`);
                    // dump marker 周围 64B 看上下文
                    const ctxStart = Math.max(0, mh.off - 64);
                    const ctxEnd = Math.min(d.raw.length, mh.off + 128);
                    let ctxHex = '', ctxAsc = '';
                    for (let j = ctxStart; j < ctxEnd; j++) {
                        ctxHex += d.raw[j].toString(16).padStart(2, '0');
                        ctxAsc += (d.raw[j] >= 0x20 && d.raw[j] < 0x7f) ? String.fromCharCode(d.raw[j]) : '.';
                    }
                    console.log(`  ctx_hex: ${ctxHex.slice(0, 256)}`);
                    console.log(`  ctx_asc: ${ctxAsc.slice(0, 128)}`);
                }

                // L2 deref:扫 arg 头 DEREF_SCAN_BYTES 内的 8 字节对齐 ptr,各 dump 1KB
                const innerHits = [];
                for (let off = 0; off + 8 <= Math.min(d.raw.length, DEREF_SCAN_BYTES); off += 8) {
                    let innerPtr;
                    try { innerPtr = ap.add(off).readPointer(); } catch (e) { continue; }
                    if (!innerPtr || innerPtr.isNull()) continue;
                    const v = innerPtr.toString();
                    if (v === '0x1' || v === '0xffffffffffffffff') continue;
                    if (!isReadable(innerPtr, 16)) continue;

                    const id = dumpMem(innerPtr, DEREF_DUMP_BYTES);
                    if (!id) continue;

                    const innerFlags = detectAccsFields(id.raw);
                    const innerMarker = scanMarker(id.raw);

                    if (innerFlags.length > 0 || innerMarker) {
                        const ih = {
                            off: '0x' + off.toString(16),
                            innerPtr: innerPtr.toString(),
                            asc_u8: id.ascii.slice(0, 160),
                            asc_u16: utf16leToReadable(id.raw).slice(0, 160),
                            hex: id.hex.slice(0, 200),
                        };
                        if (innerFlags.length > 0) ih.accs = innerFlags;
                        if (innerMarker) {
                            ih.marker = { enc: innerMarker.enc, off: '0x' + innerMarker.off.toString(16) };
                            stat.markerHits++;
                            console.log(`\n[★★★ MARKER ${name} arg${i}.L2 +${off.toString(16)} → ${innerPtr} +${innerMarker.off.toString(16)} ${innerMarker.enc}]`);
                            console.log(`  asc_u8:  ${id.ascii.slice(0, 120)}`);
                            console.log(`  asc_u16: ${utf16leToReadable(id.raw).slice(0, 120)}`);
                        }
                        innerHits.push(ih);
                    }
                }
                if (innerHits.length > 0) argInfo.l2_inner_hits = innerHits;
            }
        }

        sample.args.push(argInfo);
    }

    stat.samples.push(sample);
}

for (const [name, modName, rva] of HOOK_TARGETS) {
    const mod = Process.findModuleByName(modName);
    if (!mod) {
        console.log(`[!] ${modName} not loaded — skip ${name}`);
        continue;
    }
    const addr = mod.base.add(rva);
    const prol = dumpMem(addr, 16);
    console.log(`[+] hook ${name.padEnd(20)} @ ${modName}+0x${rva.toString(16)}  prol=${prol ? prol.hex.slice(0, 32) : '?'}`);
    try {
        Interceptor.attach(addr, { onEnter(args) { recordHit(name, args); } });
    } catch (e) {
        console.log(`[!] hook ${name} failed: ${e.message || e}`);
    }
}

rpc.exports = {
    setMarker(m) { setMarker(m); return { ok: true, marker: currentMarker }; },
    label(name) { labelName = String(name); labelHookCounts[labelName] = {}; return { ok: true, name }; },
    unlabel() { const n = labelName; const counts = labelHookCounts[n] || {}; labelName = null; return { name: n, counts }; },
    snapshot() { return { hookStats, labelHookCounts, currentMarker }; },
    samples(name) { return hookStats[name] ? hookStats[name].samples : []; },
};

console.log('\n[+] hooks installed,wrapper 协调中');
