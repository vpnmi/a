/*
 * Qianniu Resolved-Thunks Probe v27
 * ==================================
 * 重新审视 v26:
 *   thunk fire 数 = 3.5x sendRequest(recv-in 阶段),3 thunk 互相一致
 *   = 同一条入站调用链的几跳,strong signal
 *
 * 但 marker / accs 在 thunk 没命中,因为:
 *   thunk = `e9 ?? ?? ?? ??` (jmp rel32),5 字节跳板
 *   hook 在跳板入口看到的 args 是 caller 残留(模块头 MZ..)
 *   真函数在 jmp 目标,那才是消息处理
 *
 * v27:
 *   1. resolveThunkTarget — 读 thunk 入口字节,解 jmp 目标
 *      支持链式 thunk(最多 3 层),直到落在真 prologue
 *   2. hook resolved target
 *   3. 三段打标 + marker scan + L1/L2/L3 deref
 *
 * Hook 数 = 4(sanity + 3 resolved targets)
 */

'use strict';

const HOOK_TARGETS = [
    ['sendRequest',     'libaccs.dll',          0x38a0,   false],   // sanity, no resolve
    ['thunk_sync_1104', 'syncsdkbiz.dll',       0x1104,   true],
    ['thunk_msg_1587',  'MessageSDKBiz.dll',    0x1587,   true],
    ['thunk_model_1488','MessageSDKModel.dll',  0x1488,   true],
];

const BUILD = '2026-04-29_p0-resolved_v27';
const ARG_DUMP_BYTES = 2048;
const DEREF_SCAN_BYTES = 256;
const DEREF_DUMP_BYTES = 1024;
const L3_DUMP_BYTES = 1024;
const MAX_RESOLVE_HOPS = 4;

const PROBES = ['LWP', 'receiver_nick', 'sender_nick', '@cntaobao', '@cntalk',
                'mid:', '/r/', 'AIMMsg', 'serviceId', 'MessageSend', 'MessageReceive',
                'Typing', 'accs-impaas', 'cid', 'localid', 'syncTime', 'sendTime',
                'PushReceive', 'OnReceived', 'onPush', 'onMessage'];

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
    let ascU8 = '';
    for (let i = 0; i < rawU8.length; i++) {
        const c = rawU8[i];
        ascU8 += (c >= 0x20 && c < 0x7f) ? String.fromCharCode(c) : '.';
    }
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

// 解析 thunk 跳目标 — 支持链式
function resolveThunkTarget(addr, modules, hop) {
    hop = hop || 0;
    if (hop >= MAX_RESOLVE_HOPS) return { addr, hops: hop, kind: 'max-hops' };
    let head;
    try { head = new Uint8Array(addr.readByteArray(8)); } catch (e) {
        return { addr, hops: hop, kind: 'unreadable' };
    }
    // E9 rel32 = jmp rel32 (5 bytes)
    if (head[0] === 0xe9) {
        const rel = (head[1] | (head[2] << 8) | (head[3] << 16) | (head[4] << 24));
        // sign extend rel32
        const relSigned = (rel | 0);
        const target = addr.add(5).add(relSigned);
        return resolveThunkTarget(target, modules, hop + 1);
    }
    // FF 25 rel32 = jmp [rip+rel32] (6 bytes, IAT thunk)
    if (head[0] === 0xff && head[1] === 0x25) {
        const rel = (head[2] | (head[3] << 8) | (head[4] << 16) | (head[5] << 24));
        const relSigned = (rel | 0);
        const ptrLoc = addr.add(6).add(relSigned);
        let target;
        try { target = ptrLoc.readPointer(); } catch (e) { return { addr, hops: hop, kind: 'iat-unreadable' }; }
        return resolveThunkTarget(target, modules, hop + 1);
    }
    // EB rel8 = short jmp (2 bytes)
    if (head[0] === 0xeb) {
        const rel = head[1] < 0x80 ? head[1] : head[1] - 0x100;
        const target = addr.add(2).add(rel);
        return resolveThunkTarget(target, modules, hop + 1);
    }
    // 看起来是真函数(任何不是 jmp 的指令)
    return { addr, hops: hop, kind: 'real-fn', prologue: head };
}

console.log('======================================================');
console.log(' Qianniu Resolved-Thunks Probe v27');
console.log(`  pid=${Process.id}  Frida=${Frida.version}  BUILD=${BUILD}`);
console.log('======================================================');

const modules = getModules();
const hookStats = {};
const labelHookCounts = {};
let labelName = null;

for (const [name, mod, rva] of HOOK_TARGETS) {
    hookStats[name] = { count: 0, samples: [], accsHits: 0, markerHits: 0, mod, rva: '0x' + rva.toString(16) };
}

function dumpAndAnalyze(ap, label) {
    if (!ap || ap.isNull()) return null;
    const cls = classifyPtr(ap, modules);
    const clsStr = cls ? `${cls.mod}+0x${cls.rva.toString(16)}` : (isReadable(ap, 1) ? 'heap?' : 'unreadable');
    const result = { ptr: ap.toString(), cls: clsStr };
    const looksWorth = clsStr === 'heap?' || (cls && ['libaccs.dll','aim.dll','MessageSDKBiz.dll','MessageSDKModel.dll','syncsdkbiz.dll','wtnet.dll'].includes(cls.mod));
    if (!looksWorth) return result;
    const d = dumpMem(ap, ARG_DUMP_BYTES);
    if (!d) return result;
    result.asc_u8 = d.ascii.slice(0, 200);
    result.asc_u16 = utf16leToReadable(d.raw).slice(0, 200);
    result.hex_head = d.hex.slice(0, 256);
    result.printable = d.printable;
    const flags = detectAccsFields(d.raw);
    if (flags.length > 0) result.accs = flags;
    const mh = scanMarker(d.raw);
    if (mh) {
        result.marker = { enc: mh.enc, off: '0x' + mh.off.toString(16) };
        console.log(`\n[★★★ MARKER ${label} +${mh.off.toString(16)} ${mh.enc}]`);
    }
    return { ...result, raw: d.raw, basePtr: ap };
}

function recordHit(name, args) {
    const stat = hookStats[name];
    stat.count++;
    if (labelName !== null) labelHookCounts[labelName][name] = (labelHookCounts[labelName][name] || 0) + 1;
    if (stat.samples.length >= 6) return;

    const sample = { hit: stat.count, ts: ts(), args: [] };
    for (let i = 0; i <= 4; i++) {
        const a = args[i];
        if (!a) continue;
        const ap = ptr(a.toString());
        const argInfo = { idx: i };
        const l1 = dumpAndAnalyze(ap, `${name}.arg${i}.L1`);
        if (!l1) {
            argInfo.ptr = ap.toString();
            argInfo.cls = 'unreadable';
            sample.args.push(argInfo);
            continue;
        }
        argInfo.ptr = l1.ptr;
        argInfo.cls = l1.cls;
        if (l1.printable !== undefined) argInfo.printable = l1.printable;
        if (l1.asc_u8 !== undefined) argInfo.asc_u8 = l1.asc_u8;
        if (l1.asc_u16 !== undefined) argInfo.asc_u16 = l1.asc_u16;
        if (l1.hex_head !== undefined) argInfo.hex_head = l1.hex_head;
        if (l1.accs) { argInfo.l1_accs = l1.accs; stat.accsHits++; }
        if (l1.marker) { argInfo.l1_marker = l1.marker; stat.markerHits++; }

        if (l1.raw) {
            const innerHits = [];
            for (let off = 0; off + 8 <= Math.min(l1.raw.length, DEREF_SCAN_BYTES); off += 8) {
                let innerPtr;
                try { innerPtr = l1.basePtr.add(off).readPointer(); } catch (e) { continue; }
                if (!innerPtr || innerPtr.isNull()) continue;
                const v = innerPtr.toString();
                if (v === '0x1' || v === '0xffffffffffffffff') continue;
                if (!isReadable(innerPtr, 16)) continue;
                const id = dumpMem(innerPtr, DEREF_DUMP_BYTES);
                if (!id) continue;
                const innerFlags = detectAccsFields(id.raw);
                const innerMarker = scanMarker(id.raw);
                if (innerFlags.length === 0 && !innerMarker) continue;
                const ih = {
                    off: '0x' + off.toString(16),
                    innerPtr: innerPtr.toString(),
                    asc_u8: id.ascii.slice(0, 160),
                    asc_u16: utf16leToReadable(id.raw).slice(0, 160),
                };
                if (innerFlags.length > 0) ih.accs = innerFlags;
                if (innerMarker) {
                    ih.marker = { enc: innerMarker.enc, off: '0x' + innerMarker.off.toString(16) };
                    stat.markerHits++;
                    console.log(`\n[★★★ MARKER ${name}.arg${i}.L2 +${off.toString(16)} → ${innerPtr} +${innerMarker.off.toString(16)} ${innerMarker.enc}]`);
                }
                if (innerFlags.length > 0 || innerMarker) {
                    const l3Hits = [];
                    for (let off3 = 0; off3 + 8 <= Math.min(id.raw.length, 128); off3 += 8) {
                        let pp;
                        try { pp = innerPtr.add(off3).readPointer(); } catch (e) { continue; }
                        if (!pp || pp.isNull()) continue;
                        if (!isReadable(pp, 16)) continue;
                        const dd = dumpMem(pp, L3_DUMP_BYTES);
                        if (!dd) continue;
                        const f3 = detectAccsFields(dd.raw);
                        const m3 = scanMarker(dd.raw);
                        if (f3.length === 0 && !m3) continue;
                        const l3 = {
                            off3: '0x' + off3.toString(16),
                            l3Ptr: pp.toString(),
                            asc_u8: dd.ascii.slice(0, 160),
                            asc_u16: utf16leToReadable(dd.raw).slice(0, 160),
                        };
                        if (f3.length > 0) l3.accs = f3;
                        if (m3) {
                            l3.marker = { enc: m3.enc, off: '0x' + m3.off.toString(16) };
                            stat.markerHits++;
                            console.log(`\n[★★★ MARKER ${name}.arg${i}.L3 ${ih.off}→${l3.off3} → ${pp} +${m3.off.toString(16)} ${m3.enc}]`);
                            console.log(`  asc_u8:  ${dd.ascii.slice(0, 200)}`);
                            console.log(`  asc_u16: ${utf16leToReadable(dd.raw).slice(0, 200)}`);
                        }
                        l3Hits.push(l3);
                        if (l3Hits.length >= 4) break;
                    }
                    if (l3Hits.length > 0) ih.l3 = l3Hits;
                }
                innerHits.push(ih);
                if (innerHits.length >= 6) break;
            }
            if (innerHits.length > 0) argInfo.l2_inner_hits = innerHits;
        }
        sample.args.push(argInfo);
    }
    stat.samples.push(sample);
}

const resolveTable = {};

for (const [name, modName, rva, doResolve] of HOOK_TARGETS) {
    const mod = Process.findModuleByName(modName);
    if (!mod) {
        console.log(`[!] ${modName} not loaded — skip ${name}`);
        continue;
    }
    let addr = mod.base.add(rva);
    let resolveInfo = null;

    if (doResolve) {
        resolveInfo = resolveThunkTarget(addr, modules);
        const cls = classifyPtr(resolveInfo.addr, modules);
        const clsStr = cls ? `${cls.mod}+0x${cls.rva.toString(16)}` : 'unknown';
        const prolStr = resolveInfo.prologue ? Array.from(resolveInfo.prologue).map(x => x.toString(16).padStart(2, '0')).join('') : '(no prologue)';
        console.log(`[+] resolve ${name}: ${modName}+0x${rva.toString(16)} → ${resolveInfo.addr} (${clsStr})  hops=${resolveInfo.hops}  kind=${resolveInfo.kind}  prol=${prolStr}`);
        resolveTable[name] = { from: `${modName}+0x${rva.toString(16)}`, to: resolveInfo.addr.toString(), toCls: clsStr, hops: resolveInfo.hops, prol: prolStr };
        if (resolveInfo.kind === 'real-fn') {
            addr = resolveInfo.addr;
        } else {
            console.log(`    [!] resolve 没落到真函数(kind=${resolveInfo.kind}),保持原地址 hook`);
        }
    } else {
        resolveTable[name] = { from: `${modName}+0x${rva.toString(16)}`, to: addr.toString(), toCls: `${modName}+0x${rva.toString(16)}`, hops: 0, prol: 'sanity (no resolve)' };
    }

    const prol = dumpMem(addr, 16);
    console.log(`[+] hook ${name.padEnd(20)} @ ${addr}  prol=${prol ? prol.hex.slice(0, 32) : '?'}`);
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
    snapshot() { return { hookStats, labelHookCounts, currentMarker, resolveTable }; },
    samples(name) { return hookStats[name] ? hookStats[name].samples : []; },
};

console.log('\n[+] hooks installed,等 wrapper');
