/*
 * Qianniu MessageReceiveCallback vtable Chase v29
 * ================================================
 * v28 静态扫拿到决定性线索:
 *   ACCSClient::registerPushCb(char const*, MessageReceiveCallback*)
 *   = 入站 cb 是 polymorphic 对象,vtable 在 .rdata,虚函数才是入站咽喉
 *
 * v2 扫 ACCSClient 0x800 漏了 vptr 模式(扫的是 .text 直接 fn ptr,不是堆 ptr→vptr→.rdata)
 * v29 重做:
 *   1. ACCSClient::getClient() 拿单例
 *   2. 扫前 0x2000 找堆指针(模块外可读 ptr)
 *   3. 每个堆 ptr 头 8 字节看是否指向 .rdata(vptr 特征)
 *   4. follow vptr → 解 vtable(连续 ≥2 fn ptr)
 *   5. 自动 hook slot 1~3(skip slot 0 destructor)
 *   6. 三段打标,看哪个 slot 在 recv-in fire + args 含 ACCS
 *
 * Hook 数:1 sendRequest sanity + ≤4 vtable slot = ≤5,配额内
 */

'use strict';

const LIBACCS_RVA = {
    getClient:   0x2620,
    sendRequest: 0x38a0,
};

const BUILD = '2026-04-29_p5-vtable_v29';
const SCAN_DEPTH = 0x2000;
const VTABLE_MIN_SLOTS = 2;
const VTABLE_MAX_SLOTS = 12;
const MAX_CB_CANDIDATES = 2;
const MAX_SLOTS_PER_CB = 3;
const ARG_DUMP_BYTES = 2048;
const DEREF_SCAN_BYTES = 256;
const DEREF_DUMP_BYTES = 1024;

const PROBES = ['LWP', 'receiver_nick', 'sender_nick', '@cntaobao', '@cntalk',
                'mid:', '/r/', 'AIMMsg', 'serviceId', 'MessageSend', 'MessageReceive',
                'Typing', 'accs-impaas', 'cid', 'localid', 'syncTime', 'sendTime',
                'PushReceive', 'OnReceived'];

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

// 检查 addr 是不是在某模块的 r-- 段(.rdata)
function isInRdata(addr, modules) {
    const cls = classifyPtr(addr, modules);
    if (!cls) return null;
    // 用 enumerateRanges 找该地址的具体 prot
    try {
        const r = Process.getRangeByAddress(addr);
        if (r.protection.startsWith('r--')) return cls;
    } catch (e) {}
    return null;
}

console.log('======================================================');
console.log(' Qianniu MessageReceiveCallback vtable Chase v29');
console.log(`  pid=${Process.id}  Frida=${Frida.version}  BUILD=${BUILD}`);
console.log('======================================================');

const libaccs = Process.findModuleByName('libaccs.dll');
if (!libaccs) {
    console.log('[FATAL] libaccs.dll not loaded');
} else {
    const modules = getModules();
    console.log(`[+] libaccs.dll @ ${libaccs.base}`);

    // Step 1: 拿 ACCSClient 单例
    let accsClient;
    try {
        const getClientFn = new NativeFunction(libaccs.base.add(LIBACCS_RVA.getClient), 'pointer', []);
        accsClient = getClientFn();
        console.log(`[+] ACCSClient instance: ${accsClient}`);
    } catch (e) {
        console.log(`[FATAL] getClient failed: ${e}`);
        accsClient = null;
    }

    if (accsClient && !accsClient.isNull()) {
        // Step 2: 扫单例前 SCAN_DEPTH,找堆 ptr(模块外可读)
        const heapPtrs = [];
        for (let off = 0; off < SCAN_DEPTH; off += 8) {
            let p;
            try { p = accsClient.add(off).readPointer(); } catch (e) { break; }
            if (!p || p.isNull()) continue;
            const v = p.toString();
            if (v === '0x1' || v === '0xffffffffffffffff') continue;
            // 必须在模块外 + 可读
            if (classifyPtr(p, modules)) continue;
            if (!isReadable(p, 16)) continue;
            heapPtrs.push({ off, ptr: p });
        }
        console.log(`[+] L1 scan: ${heapPtrs.length} heap-like pointers in ACCSClient[0..0x${SCAN_DEPTH.toString(16)}]`);

        // Step 3: 对每个堆 ptr,读头 8 字节看是不是 vptr(指向 .rdata)
        const cbCandidates = [];
        for (const hp of heapPtrs) {
            let vptr;
            try { vptr = hp.ptr.readPointer(); } catch (e) { continue; }
            if (!vptr || vptr.isNull()) continue;
            const rdataCls = isInRdata(vptr, modules);
            if (!rdataCls) continue;

            // Step 4: follow vptr → 解 vtable
            const slots = [];
            for (let i = 0; i < VTABLE_MAX_SLOTS; i++) {
                let slot;
                try { slot = vptr.add(i * 8).readPointer(); } catch (e) { break; }
                if (!slot || slot.isNull()) break;
                const slotCls = classifyPtr(slot, modules);
                if (!slotCls) break;  // 不在任何模块,vtable 结束
                // 必须不在 PE 头(< 0x1000)
                if (slotCls.rva.compare(0x1000) < 0) break;
                // 验证 prologue 至少可读
                let prol;
                try { prol = new Uint8Array(slot.readByteArray(16)); } catch (e) { break; }
                slots.push({
                    idx: i,
                    addr: slot,
                    mod: slotCls.mod,
                    rva: slotCls.rva,
                    prologue: Array.from(prol).map(x => x.toString(16).padStart(2, '0')).join(''),
                });
            }

            if (slots.length >= VTABLE_MIN_SLOTS) {
                cbCandidates.push({
                    cbObjOffset: hp.off,
                    cbObj: hp.ptr,
                    vptr,
                    vtableMod: rdataCls.mod,
                    vtableRva: rdataCls.rva,
                    slots,
                });
            }
        }

        console.log(`[+] cb candidates (heap obj with valid vptr → vtable): ${cbCandidates.length}`);
        for (let i = 0; i < cbCandidates.length; i++) {
            const c = cbCandidates[i];
            console.log(`\n  [#${i+1}] ACCSClient+0x${c.cbObjOffset.toString(16)} → ${c.cbObj}`);
            console.log(`        vptr: ${c.vptr} (${c.vtableMod}+0x${c.vtableRva.toString(16)})`);
            console.log(`        vtable slots (${c.slots.length}):`);
            for (const s of c.slots) {
                console.log(`          [${s.idx}] ${s.addr} (${s.mod}+0x${s.rva.toString(16)})  prol=${s.prologue.slice(0, 32)}`);
            }
        }

        // Step 5: hook 前 MAX_CB_CANDIDATES 个 cb 候选的 slot 1~3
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
                        argInfo.hex_head = d.hex.slice(0, 256);
                        argInfo.printable = d.printable;
                        const flags = detectAccsFields(d.raw);
                        if (flags.length > 0) { argInfo.l1_accs = flags; stat.accsHits++; }
                        const mh = scanMarker(d.raw);
                        if (mh) { argInfo.l1_marker = { enc: mh.enc, off: '0x' + mh.off.toString(16) }; stat.markerHits++;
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
                            const ih = {
                                off: '0x' + off.toString(16), innerPtr: innerPtr.toString(),
                                asc_u8: id.ascii.slice(0, 160),
                                asc_u16: utf16leToReadable(id.raw).slice(0, 160),
                            };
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
        try {
            Interceptor.attach(libaccs.base.add(LIBACCS_RVA.sendRequest), {
                onEnter(args) { recordHit('sendRequest', args); }
            });
            console.log(`\n[+] hook sendRequest @ libaccs+0x${LIBACCS_RVA.sendRequest.toString(16)}`);
        } catch (e) { console.log(`[!] sendRequest hook failed: ${e}`); }

        // 挂 cb vtable slots
        const hookedSlots = [];
        for (let ci = 0; ci < Math.min(MAX_CB_CANDIDATES, cbCandidates.length); ci++) {
            const cb = cbCandidates[ci];
            // skip slot 0 (destructor),取 slot 1 ~ MAX_SLOTS_PER_CB
            const sliceSlots = cb.slots.slice(1, 1 + MAX_SLOTS_PER_CB);
            for (const s of sliceSlots) {
                const name = `cb${ci+1}_slot${s.idx}_${s.mod.replace('.dll','')}_0x${s.rva.toString(16)}`;
                hookStats[name] = { count: 0, samples: [], accsHits: 0, markerHits: 0,
                                   vtableMod: cb.vtableMod, vtableRva: '0x' + cb.vtableRva.toString(16),
                                   slotIdx: s.idx, fnMod: s.mod, fnRva: '0x' + s.rva.toString(16) };
                try {
                    Interceptor.attach(s.addr, {
                        onEnter(args) { recordHit(name, args); }
                    });
                    hookedSlots.push(name);
                    console.log(`[+] hook ${name} @ ${s.addr}`);
                } catch (e) {
                    console.log(`[!] hook ${name} failed: ${e}`);
                }
            }
        }
        console.log(`\n[+] total hooks installed: ${1 + hookedSlots.length} (1 sanity + ${hookedSlots.length} vtable slots)`);

        rpc.exports = {
            setMarker(m) { setMarker(m); return { ok: true, marker: currentMarker }; },
            label(name) { labelName = String(name); labelHookCounts[labelName] = {}; return { ok: true, name }; },
            unlabel() { const n = labelName; const counts = labelHookCounts[n] || {}; labelName = null; return { name: n, counts }; },
            snapshot() { return { hookStats, labelHookCounts, currentMarker, cbCandidates: cbCandidates.map(c => ({
                cbObjOffset: '0x' + c.cbObjOffset.toString(16),
                cbObj: c.cbObj.toString(),
                vptr: c.vptr.toString(),
                vtable: `${c.vtableMod}+0x${c.vtableRva.toString(16)}`,
                slotCount: c.slots.length,
                slots: c.slots.map(s => ({ idx: s.idx, fn: `${s.mod}+0x${s.rva.toString(16)}`, prologue: s.prologue.slice(0, 32) })),
            })) }; },
            samples(name) { return hookStats[name] ? hookStats[name].samples : []; },
        };
        console.log(`[+] rpc.exports: setMarker/label/unlabel/snapshot/samples`);
    } else {
        console.log(`[FATAL] ACCSClient is null,无法继续`);
    }
}
