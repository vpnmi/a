/*
 * Qianniu CB-Locked Probe v34
 * ============================
 * v33 锁定:
 *   ACCSClient+0x150 → cb1(heap)  vptr → syncsdkbiz.dll+0xd6900
 *   ACCSClient+0x170 → cb2(heap)  同一 vtable
 *   slots 都是 E9 thunk:syncsdkbiz+{0x1adc, 0x37e7, 0x17e9, 0x2298}
 *
 * v34:
 *   1. 解 4 个 thunk 真函数(E9 rel32 链式)
 *   2. hook real targets(skip slot 0 destructor,挂 slot 1-3)
 *   3. sendRequest sanity
 *   4. 三段打标 idle/send/recv + marker scan + L1/L2 deref
 *
 * Hook 数 = 1 sanity + 3 slot = 4
 */

'use strict';

const LIBACCS_RVA = {
    getClient:   0x2620,
    sendRequest: 0x38a0,
};

// ACCSClient 内 cb 偏移(v33 实证)
const CB_OFFSETS = [0x150, 0x170];

// vtable slots 来自 v33 输出(syncsdkbiz.dll+0xd6900 vtable 前 4 slot)
const VTABLE_SLOTS_TO_HOOK = [1, 2, 3];  // skip slot 0 destructor

const BUILD = '2026-04-29_p0-cb-locked_v34';
const ARG_DUMP_BYTES = 2048;
const DEREF_SCAN_BYTES = 256;
const DEREF_DUMP_BYTES = 1024;
const MAX_RESOLVE_HOPS = 4;

const PROBES = ['LWP', 'receiver_nick', 'sender_nick', '@cntaobao', '@cntalk',
                'mid:', '/r/', 'AIMMsg', 'serviceId', 'MessageSend', 'MessageReceive',
                'Typing', 'accs-impaas', 'cid', 'localid', 'syncTime'];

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

function resolveThunkTarget(addr, hop) {
    hop = hop || 0;
    if (hop >= MAX_RESOLVE_HOPS) return { addr, hops: hop, kind: 'max-hops' };
    let head;
    try { head = new Uint8Array(addr.readByteArray(8)); } catch (e) {
        return { addr, hops: hop, kind: 'unreadable' };
    }
    if (head[0] === 0xe9) {
        const rel = head[1] | (head[2] << 8) | (head[3] << 16) | (head[4] << 24);
        const target = addr.add(5).add(rel | 0);
        return resolveThunkTarget(target, hop + 1);
    }
    if (head[0] === 0xff && head[1] === 0x25) {
        const rel = head[2] | (head[3] << 8) | (head[4] << 16) | (head[5] << 24);
        const ptrLoc = addr.add(6).add(rel | 0);
        let target;
        try { target = ptrLoc.readPointer(); } catch (e) { return { addr, hops: hop, kind: 'iat-unreadable' }; }
        return resolveThunkTarget(target, hop + 1);
    }
    if (head[0] === 0xeb) {
        const rel = head[1] < 0x80 ? head[1] : head[1] - 0x100;
        const target = addr.add(2).add(rel);
        return resolveThunkTarget(target, hop + 1);
    }
    return { addr, hops: hop, kind: 'real-fn', prologue: head };
}

console.log('======================================================');
console.log(' Qianniu CB-Locked Probe v34');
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
    if (stat.samples.length >= 6) return;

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
                if (mh) {
                    argInfo.l1_marker = { enc: mh.enc, off: '0x' + mh.off.toString(16) };
                    stat.markerHits++;
                    console.log(`\n[★★★ MARKER ${name}.arg${i}.L1 +${mh.off.toString(16)} ${mh.enc}]`);
                }
                // L2 deref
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

if (!libaccs) {
    console.log('[FATAL] libaccs.dll not loaded');
} else {
    // sanity
    hookStats['sendRequest'] = { count: 0, samples: [], accsHits: 0, markerHits: 0 };
    try {
        Interceptor.attach(libaccs.base.add(LIBACCS_RVA.sendRequest), {
            onEnter(args) { recordHit('sendRequest', args); }
        });
        console.log(`[+] hook sendRequest`);
    } catch (e) { console.log(`[!] sendRequest hook failed: ${e}`); }

    // 拿 ACCSClient + 解 cb vtable
    let accsClient;
    try {
        const getClientFn = new NativeFunction(libaccs.base.add(LIBACCS_RVA.getClient), 'pointer', []);
        accsClient = getClientFn();
        console.log(`[+] ACCSClient: ${accsClient}`);
    } catch (e) {
        console.log(`[FATAL] getClient failed: ${e}`);
        accsClient = null;
    }

    const cbInfo = [];
    if (accsClient && !accsClient.isNull()) {
        for (const off of CB_OFFSETS) {
            let cb;
            try { cb = accsClient.add(off).readPointer(); } catch (e) { continue; }
            if (!cb || cb.isNull()) continue;
            let vptr;
            try { vptr = cb.readPointer(); } catch (e) { continue; }
            if (!vptr || vptr.isNull()) continue;
            const vcls = classifyPtr(vptr, modules);
            if (!vcls) continue;

            // 读 vtable 头 8 个 slot
            const slots = [];
            for (let i = 0; i < 8; i++) {
                let s;
                try { s = vptr.add(i * 8).readPointer(); } catch (e) { break; }
                if (!s || s.isNull()) break;
                const scls = classifyPtr(s, modules);
                if (!scls) break;
                slots.push({ idx: i, addr: s, mod: scls.mod, rva: scls.rva });
            }
            cbInfo.push({ cbOff: off, cb, vptr, vtableMod: vcls.mod, vtableRva: vcls.rva, slots });
            console.log(`\n[+] cb @ ACCSClient+0x${off.toString(16)} = ${cb}`);
            console.log(`    vtable: ${vcls.mod}+0x${vcls.rva.toString(16)}  (${slots.length} slots)`);
        }
    }

    // 收集所有要 hook 的 unique slot(2 个 cb 共享 vtable,所以只需 hook 一次每个 slot 函数地址)
    const uniqueSlots = new Map();
    for (const ci of cbInfo) {
        for (const slotIdx of VTABLE_SLOTS_TO_HOOK) {
            if (slotIdx >= ci.slots.length) continue;
            const s = ci.slots[slotIdx];
            const key = s.addr.toString();
            if (uniqueSlots.has(key)) continue;
            uniqueSlots.set(key, { slotIdx, addr: s.addr, mod: s.mod, rva: s.rva, vtableMod: ci.vtableMod, vtableRva: ci.vtableRva });
        }
    }

    console.log(`\n[+] resolving ${uniqueSlots.size} unique vtable slots...`);
    for (const [key, s] of uniqueSlots) {
        const resolved = resolveThunkTarget(s.addr);
        const rcls = classifyPtr(resolved.addr, modules);
        const rclsStr = rcls ? `${rcls.mod}+0x${rcls.rva.toString(16)}` : '?';
        console.log(`  slot ${s.slotIdx}  thunk=${s.mod}+0x${s.rva.toString(16)}  →  resolved=${resolved.addr} (${rclsStr})  hops=${resolved.hops}  kind=${resolved.kind}`);

        const targetAddr = resolved.kind === 'real-fn' ? resolved.addr : s.addr;
        const name = `cb_slot${s.slotIdx}_${rcls ? rcls.mod.replace('.dll','') + '_0x' + rcls.rva.toString(16) : 'thunk'}`;
        hookStats[name] = { count: 0, samples: [], accsHits: 0, markerHits: 0,
                            slotIdx: s.slotIdx, vtableMod: s.vtableMod, vtableRva: '0x' + s.vtableRva.toString(16),
                            thunk: `${s.mod}+0x${s.rva.toString(16)}`,
                            resolved: rclsStr, hops: resolved.hops };
        try {
            Interceptor.attach(targetAddr, { onEnter(args) { recordHit(name, args); } });
            console.log(`    [+] hooked as ${name}`);
        } catch (e) {
            console.log(`    [!] hook failed: ${e.message || e}`);
        }
    }
    console.log(`\n[+] total hooks: 1 sanity + ${uniqueSlots.size} vtable slots`);
}

rpc.exports = {
    setMarker(m) { setMarker(m); return { ok: true, marker: currentMarker }; },
    label(name) { labelName = String(name); labelHookCounts[labelName] = {}; return { ok: true, name }; },
    unlabel() { const n = labelName; const counts = labelHookCounts[n] || {}; labelName = null; return { name: n, counts }; },
    snapshot() { return { hookStats, labelHookCounts, currentMarker }; },
    samples(name) { return hookStats[name] ? hookStats[name].samples : []; },
};
console.log(`[+] rpc.exports ready`);
