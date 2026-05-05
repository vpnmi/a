/*
 * Qianniu Vtable Hunt v30
 * ========================
 * v29 教训:ACCSClient 单例只找到 2 个 cb candidates(syncsdkbiz),都没 fire。
 *   可能 cb 嵌在 aim/MessageSDK 对象里,不在 ACCSClient 直接成员。
 *
 * v30 路线:
 *   1. PID sanity:attach 后 30s 看 sendRequest 自然 fire 数(确认是真承载者)
 *   2. 全模块 .rdata vtable 扫(同 v23 但 inline)
 *   3. 启发式打分 top 2 候选,各挂 slot 2-4(skip destructor 区)
 *
 * 启发式:
 *   - aim.dll +30, MessageSDKBiz +20, MessageSDKModel +15
 *   - slot 数 8-30: +20(典型 callback 接口大小)
 *   - 非全 IAT thunk: +realFnCount * 2
 *   - RVA > 0x500000: +10(后段业务代码)
 *
 * Hook 数 = 1 sanity + 2 cands × 3 slot = 7,在 8 安全线内
 */

'use strict';

const LIBACCS_RVA = { sendRequest: 0x38a0 };
const VTABLE_SCAN_MODS = ['aim.dll', 'libaccs.dll', 'MessageSDKBiz.dll', 'MessageSDKModel.dll'];
const VTABLE_MIN_SLOTS = 4;
const VTABLE_MAX_SLOTS = 64;
const TOP_N_CANDIDATES = 2;
const SLOTS_TO_HOOK = [2, 3, 4];

const BUILD = '2026-04-29_p5-vtable-hunt_v30';
const ARG_DUMP_BYTES = 2048;
const DEREF_SCAN_BYTES = 256;
const DEREF_DUMP_BYTES = 1024;

const PROBES = ['LWP', 'receiver_nick', 'sender_nick', '@cntaobao', '@cntalk',
                'mid:', '/r/', 'AIMMsg', 'serviceId', 'MessageSend', 'MessageReceive',
                'Typing', 'accs-impaas', 'cid', 'localid'];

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

function looksLikePrologue(u8) {
    if (!u8 || u8.length < 4) return null;
    const b0 = u8[0], b1 = u8[1], b2 = u8[2];
    if (b0 === 0x48 && b1 === 0x89 && (b2 === 0x5c || b2 === 0x6c || b2 === 0x74 || b2 === 0x7c)) return 'mov[rsp+x]';
    if (b0 === 0x48 && b1 === 0x83 && b2 === 0xec) return 'sub rsp,X';
    if (b0 === 0x48 && b1 === 0x81 && b2 === 0xec) return 'sub rsp,bigX';
    if (b0 === 0x4c && b1 === 0x89) return 'mov[rsp],rXXr';
    if (b0 === 0x44 && b1 === 0x89) return 'mov[rsp],rXXd';
    if (b0 === 0x40 && (b1 === 0x53 || b1 === 0x55 || b1 === 0x56 || b1 === 0x57)) return 'push rXX REX';
    if (b0 === 0x41 && (b1 === 0x54 || b1 === 0x55 || b1 === 0x56 || b1 === 0x57)) return 'push r12-r15';
    if (b0 === 0x53 || b0 === 0x55 || b0 === 0x56 || b0 === 0x57) return 'push rXX';
    if (b0 === 0x48 && b1 === 0x8b && b2 === 0xc4) return 'mov rax,rsp';
    if (b0 === 0xe9) return 'jmp rel32';
    if (b0 === 0xff && b1 === 0x25) return 'jmp [iat]';
    return null;
}

function scanVtables(modules) {
    const out = [];
    for (const modName of VTABLE_SCAN_MODS) {
        const m = Process.findModuleByName(modName);
        if (!m) continue;
        const rdataRanges = Process.enumerateRanges('r--').filter(r =>
            r.base.compare(m.base) >= 0 && r.base.compare(m.base.add(m.size)) < 0
        );
        for (const r of rdataRanges) {
            let runStart = null;
            const runFns = [];
            for (let off = 0; off + 8 <= r.size; off += 8) {
                let p;
                try { p = r.base.add(off).readPointer(); } catch (e) { break; }
                let isFn = false;
                let prolKind = null;
                if (p && !p.isNull() && p.compare(m.base) >= 0 && p.compare(m.base.add(m.size)) < 0) {
                    const rva = p.sub(m.base);
                    if (rva.compare(0x1000) > 0) {
                        let prol;
                        try { prol = new Uint8Array(p.readByteArray(8)); } catch (e) { prol = null; }
                        prolKind = prol ? looksLikePrologue(prol) : null;
                        if (prolKind) isFn = true;
                    }
                }
                if (isFn) {
                    if (runStart === null) { runStart = r.base.add(off); runFns.length = 0; }
                    runFns.push({ ptr: p, rva: p.sub(m.base), prolKind });
                } else {
                    if (runStart !== null && runFns.length >= VTABLE_MIN_SLOTS) {
                        out.push({
                            mod: modName,
                            vtableAt: runStart,
                            vtableRva: runStart.sub(m.base),
                            slotCount: runFns.length,
                            slots: runFns.slice(0, VTABLE_MAX_SLOTS).map(f => ({
                                addr: f.ptr, rva: f.rva, prolKind: f.prolKind,
                            })),
                        });
                    }
                    runStart = null;
                    runFns.length = 0;
                }
            }
            if (runStart !== null && runFns.length >= VTABLE_MIN_SLOTS) {
                out.push({
                    mod: modName,
                    vtableAt: runStart,
                    vtableRva: runStart.sub(m.base),
                    slotCount: runFns.length,
                    slots: runFns.slice(0, VTABLE_MAX_SLOTS).map(f => ({
                        addr: f.ptr, rva: f.rva, prolKind: f.prolKind,
                    })),
                });
            }
        }
    }
    return out;
}

function rankVtables(vts) {
    return vts.map(v => {
        let score = 0;
        if (v.mod === 'aim.dll') score += 30;
        else if (v.mod === 'MessageSDKBiz.dll') score += 20;
        else if (v.mod === 'MessageSDKModel.dll') score += 15;
        else if (v.mod === 'libaccs.dll') score += 10;
        if (v.slotCount >= 8 && v.slotCount <= 30) score += 20;
        else if (v.slotCount >= 5 && v.slotCount <= 40) score += 8;
        const realFn = v.slots.filter(s => s.prolKind && s.prolKind !== 'jmp [iat]' && s.prolKind !== 'jmp rel32').length;
        score += realFn * 2;
        const rvaNum = parseInt('0x' + v.vtableRva.toString(16), 16);
        if (rvaNum > 0x500000) score += 10;
        return { ...v, score, realFnCount: realFn };
    }).sort((a, b) => b.score - a.score);
}

console.log('======================================================');
console.log(' Qianniu Vtable Hunt v30');
console.log(`  pid=${Process.id}  Frida=${Frida.version}  BUILD=${BUILD}`);
console.log('======================================================');

const libaccs = Process.findModuleByName('libaccs.dll');
const modules = getModules();

const hookStats = {};
const labelHookCounts = {};
let labelName = null;

function recordHit(name, args) {
    const stat = hookStats[name];
    stat.count++;
    if (labelName !== null) labelHookCounts[labelName][name] = (labelHookCounts[labelName][name] || 0) + 1;
    if (stat.samples.length >= 4) return;

    const sample = { hit: stat.count, ts: ts(), args: [] };
    for (let i = 0; i <= 4; i++) {
        const a = args[i];
        if (!a) continue;
        const ap = ptr(a.toString());
        const cls = classifyPtr(ap, modules);
        const clsStr = cls ? `${cls.mod}+0x${cls.rva.toString(16)}` : (isReadable(ap, 1) ? 'heap?' : 'unreadable');
        const argInfo = { idx: i, ptr: ap.toString(), cls: clsStr };

        const looksWorth = clsStr === 'heap?' || (cls && ['libaccs.dll','aim.dll','MessageSDKBiz.dll','MessageSDKModel.dll','syncsdkbiz.dll'].includes(cls.mod));
        if (looksWorth) {
            const d = dumpMem(ap, ARG_DUMP_BYTES);
            if (d) {
                argInfo.asc_u8 = d.ascii.slice(0, 200);
                argInfo.asc_u16 = utf16leToReadable(d.raw).slice(0, 200);
                argInfo.printable = d.printable;
                const flags = detectAccsFields(d.raw);
                if (flags.length > 0) { argInfo.l1_accs = flags; stat.accsHits++; }
                const mh = scanMarker(d.raw);
                if (mh) { argInfo.l1_marker = { enc: mh.enc, off: '0x' + mh.off.toString(16) }; stat.markerHits++;
                    console.log(`\n[★★★ MARKER ${name}.arg${i}.L1 +${mh.off.toString(16)} ${mh.enc}]`);
                }
                // L2
                const innerHits = [];
                for (let off = 0; off + 8 <= Math.min(d.raw.length, DEREF_SCAN_BYTES); off += 8) {
                    let innerPtr;
                    try { innerPtr = ap.add(off).readPointer(); } catch (e) { continue; }
                    if (!innerPtr || innerPtr.isNull()) continue;
                    if (!isReadable(innerPtr, 16)) continue;
                    const id = dumpMem(innerPtr, DEREF_DUMP_BYTES);
                    if (!id) continue;
                    const innerFlags = detectAccsFields(id.raw);
                    const innerMarker = scanMarker(id.raw);
                    if (innerFlags.length === 0 && !innerMarker) continue;
                    const ih = { off: '0x' + off.toString(16), innerPtr: innerPtr.toString(),
                        asc_u8: id.ascii.slice(0, 160),
                        asc_u16: utf16leToReadable(id.raw).slice(0, 160) };
                    if (innerFlags.length > 0) ih.accs = innerFlags;
                    if (innerMarker) {
                        ih.marker = { enc: innerMarker.enc, off: '0x' + innerMarker.off.toString(16) };
                        stat.markerHits++;
                        console.log(`\n[★★★ MARKER ${name}.arg${i}.L2 +${off.toString(16)} → ${innerPtr} +${innerMarker.off.toString(16)} ${innerMarker.enc}]`);
                        console.log(`  asc_u8:  ${id.ascii.slice(0, 200)}`);
                        console.log(`  asc_u16: ${utf16leToReadable(id.raw).slice(0, 200)}`);
                    }
                    innerHits.push(ih);
                    if (innerHits.length >= 6) break;
                }
                if (innerHits.length > 0) argInfo.l2_inner_hits = innerHits;
            }
        }
        sample.args.push(argInfo);
    }
    stat.samples.push(sample);
}

// sendRequest sanity
hookStats['sendRequest'] = { count: 0, samples: [], accsHits: 0, markerHits: 0 };
if (libaccs) {
    try {
        Interceptor.attach(libaccs.base.add(LIBACCS_RVA.sendRequest), {
            onEnter(args) { recordHit('sendRequest', args); }
        });
        console.log(`[+] hook sendRequest @ libaccs+0x${LIBACCS_RVA.sendRequest.toString(16)}`);
    } catch (e) { console.log(`[!] sendRequest hook failed: ${e}`); }
}

// vtable scan
console.log(`\n[+] running vtable scan...`);
const t1 = Date.now();
const vts = scanVtables(modules);
console.log(`[+] vtable scan done in ${Date.now() - t1}ms — ${vts.length} vtables`);

const ranked = rankVtables(vts);
console.log(`\n[+] top ${Math.min(8, ranked.length)} ranked vtables:`);
for (let i = 0; i < Math.min(8, ranked.length); i++) {
    const v = ranked[i];
    console.log(`  [#${i+1} score=${v.score}] ${v.mod}+0x${v.vtableRva.toString(16)}  slots=${v.slotCount}  realFn=${v.realFnCount}`);
    for (let s = 0; s < Math.min(6, v.slots.length); s++) {
        console.log(`    slot[${s}] ${v.mod}+0x${v.slots[s].rva.toString(16)}  ${v.slots[s].prolKind}`);
    }
}

// 挂 top N
const hookedSlots = [];
for (let ci = 0; ci < Math.min(TOP_N_CANDIDATES, ranked.length); ci++) {
    const v = ranked[ci];
    for (const slotIdx of SLOTS_TO_HOOK) {
        if (slotIdx >= v.slots.length) continue;
        const s = v.slots[slotIdx];
        if (s.prolKind === 'jmp [iat]' || s.prolKind === 'jmp rel32') {
            console.log(`  [-] skip cb${ci+1}_slot${slotIdx} (thunk)`);
            continue;
        }
        const name = `vt${ci+1}_${v.mod.replace('.dll','')}_0x${v.vtableRva.toString(16)}_slot${slotIdx}_0x${s.rva.toString(16)}`;
        hookStats[name] = { count: 0, samples: [], accsHits: 0, markerHits: 0,
            vtableMod: v.mod, vtableRva: '0x' + v.vtableRva.toString(16),
            slotIdx, fnRva: '0x' + s.rva.toString(16), prolKind: s.prolKind, score: v.score };
        try {
            Interceptor.attach(s.addr, { onEnter(args) { recordHit(name, args); } });
            hookedSlots.push(name);
            console.log(`[+] hook ${name}`);
        } catch (e) {
            console.log(`[!] hook ${name} failed: ${e}`);
        }
    }
}
console.log(`\n[+] total hooks: 1 sanity + ${hookedSlots.length} vtable slots`);

rpc.exports = {
    setMarker(m) { setMarker(m); return { ok: true, marker: currentMarker }; },
    label(name) { labelName = String(name); labelHookCounts[labelName] = {}; return { ok: true, name }; },
    unlabel() { const n = labelName; const counts = labelHookCounts[n] || {}; labelName = null; return { name: n, counts }; },
    snapshot() { return { hookStats, labelHookCounts, currentMarker,
        topVtables: ranked.slice(0, 8).map(v => ({
            score: v.score, mod: v.mod, vtableRva: '0x' + v.vtableRva.toString(16),
            slotCount: v.slotCount, realFn: v.realFnCount,
        })) }; },
    samples(name) { return hookStats[name] ? hookStats[name].samples : []; },
};
console.log(`[+] rpc.exports ready`);
