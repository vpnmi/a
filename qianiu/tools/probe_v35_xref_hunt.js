/*
 * Qianniu Service-Name Xref Hunt v35
 * ===================================
 * 思路:
 *   registerPushCb(char const* svcName, cb*)  — svcName 是 "accs-impaas"
 *   入站时必然某层 lookup map by svcName,引用 "accs-impaas" 字符串
 *   找所有 `lea rXX, [rip+rel32]` 指令解 rel32 == "accs-impaas" 字符串地址
 *   引用点所在函数 = push 路径 candidate
 *
 * 步骤:
 *   1. 在 libaccs.dll .rdata 找 "accs-impaas" 字面字符串
 *   2. 扫 .text 找所有 lea rXX, [rip+rel32] 指令,解 rel32
 *   3. 输出引用点 + 向上找最近 sub rsp/push rXX 类 prologue 当函数入口
 *   4. hook top 4 unique 函数入口
 *   5. 三段打标 idle/send/recv
 *
 * Hook 数 = 1 sanity + ≤4 候选 = ≤5
 */

'use strict';

const LIBACCS_RVA = {
    sendRequest: 0x38a0,
};

const SVC_NAME = "accs-impaas";
const MAX_FN_HOOKS = 4;
const MAX_BACK_INSNS = 100;       // 向上找 prologue 最多扫这么多指令
const ARG_DUMP_BYTES = 1024;
const DEREF_SCAN_BYTES = 256;
const DEREF_DUMP_BYTES = 512;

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

console.log('======================================================');
console.log(' Qianniu SvcName Xref Hunt v35');
console.log(`  pid=${Process.id}  hooks≤5  svcName="${SVC_NAME}"`);
console.log('======================================================');

const libaccs = Process.findModuleByName('libaccs.dll');
if (!libaccs) {
    console.log('[FATAL] libaccs.dll not loaded');
} else {
    console.log(`[+] libaccs.dll @ ${libaccs.base}  size=0x${libaccs.size.toString(16)}`);
    const modules = getModules();

    // Step 1: 在 libaccs 全段扫 "accs-impaas\0" 字面字符串
    const svcBytes = encodeUtf8(SVC_NAME + '\0');
    const svcAddrs = [];
    try {
        const pattern = Array.from(svcBytes).map(b => b.toString(16).padStart(2, '0')).join(' ');
        const matches = Memory.scanSync(libaccs.base, libaccs.size, pattern);
        for (const m of matches) svcAddrs.push(m.address);
        console.log(`[+] "${SVC_NAME}" string addrs in libaccs: ${svcAddrs.length}`);
        for (const a of svcAddrs) console.log(`    ${a} (libaccs+0x${a.sub(libaccs.base).toString(16)})`);
    } catch (e) {
        console.log(`[!] string scan failed: ${e}`);
    }

    if (svcAddrs.length === 0) {
        console.log(`[FATAL] 找不到 "${SVC_NAME}" 字符串,退出`);
    } else {
        // Step 2: 扫 libaccs .text 段,找 lea rXX, [rip + rel32] 指向字符串
        // .text 段通常是 rx-,我们扫 modules ranges
        const textRanges = Process.enumerateRanges('r-x').filter(r =>
            r.base.compare(libaccs.base) >= 0 && r.base.compare(libaccs.base.add(libaccs.size)) < 0
        );
        const totalText = textRanges.reduce((s, r) => s + r.size, 0);
        console.log(`[+] .text ranges: ${textRanges.length}, total ${(totalText / 1024).toFixed(1)} KB`);

        // 用字节模式找 lea (REX.W=0x48, opcode=0x8d, ModRM with rip-relative addressing)
        // x64 lea r??, [rip+disp32] = 48 8d ?? ?? ?? ?? ??(7 字节)
        // ModRM 的 mod=00, r/m=101 表示 [rip+disp32]
        // 所以模式:48 8d xx ?? ?? ?? ?? where (xx & 0xc7) == 0x05
        // r/m=101 → ModRM 0x05/0x0d/0x15/0x1d/0x25/0x2d/0x35/0x3d (mod=00 + rm=101 + reg=0..7)
        // 也有 4c 8d (REX.WR=0x4c) for r8-r15

        const xrefs = [];
        for (const r of textRanges) {
            let buf;
            try { buf = new Uint8Array(r.base.readByteArray(r.size)); } catch (e) { continue; }

            for (let off = 0; off + 7 <= buf.length; off++) {
                const rex = buf[off];
                if (rex !== 0x48 && rex !== 0x4c) continue;
                if (buf[off + 1] !== 0x8d) continue;  // not lea
                const modrm = buf[off + 2];
                if ((modrm & 0xc7) !== 0x05) continue;  // not [rip+disp32]
                // 解 disp32
                const disp = buf[off + 3] | (buf[off + 4] << 8) | (buf[off + 5] << 16) | (buf[off + 6] << 24);
                const dispSigned = disp | 0;
                const insAddr = r.base.add(off);
                const insLen = 7;
                const targetAddr = insAddr.add(insLen).add(dispSigned);

                // 看 target 是否是某个 svcAddr
                for (const sa of svcAddrs) {
                    if (targetAddr.equals(sa)) {
                        xrefs.push({
                            insAddr,
                            insRva: insAddr.sub(libaccs.base),
                            targetAddr: sa,
                            rex,
                            modrm,
                        });
                        break;
                    }
                }
            }
        }

        console.log(`\n[+] xrefs found: ${xrefs.length}`);
        for (const x of xrefs) {
            console.log(`    libaccs+0x${x.insRva.toString(16)}  lea (rex=${x.rex.toString(16)} modrm=${x.modrm.toString(16)}) → ${x.targetAddr}`);
        }

        // Step 3: 对每个 xref,向上找函数入口(扫 prologue 模式)
        function findFunctionEntry(insAddr) {
            // 向后扫描,找 sub rsp, X / push rXX / mov [rsp+x], rXX 这种 prologue
            // 简化:向后找最近的对齐到 16 字节的 sub rsp 指令,或第一个 push
            for (let back = 1; back <= MAX_BACK_INSNS * 6; back++) {
                const candAddr = insAddr.sub(back);
                let head;
                try { head = new Uint8Array(candAddr.readByteArray(8)); } catch (e) { continue; }
                // 函数入口 prologue:
                // 48 89 5c 24 / 48 89 6c 24 / 48 89 74 24 / 48 89 7c 24  (mov [rsp+x], rXX)
                // 48 83 ec   (sub rsp, X)
                // 40 53 / 40 55 / 40 56 / 40 57   (push rXX REX)
                // 41 54..57 (push r12-r15)
                // 53 / 55 / 56 / 57   (push rXX raw)
                // 同时:函数入口前一个字节通常是 cc (int3 padding) 或 c3 (ret)
                let prevByte = -1;
                try { prevByte = candAddr.sub(1).readU8(); } catch (e) {}
                const validPrev = (prevByte === 0xcc || prevByte === 0xc3 || prevByte === -1);

                const b0 = head[0], b1 = head[1], b2 = head[2];
                const isMovRsp = b0 === 0x48 && b1 === 0x89 && (b2 === 0x5c || b2 === 0x6c || b2 === 0x74 || b2 === 0x7c);
                const isSubRsp = b0 === 0x48 && b1 === 0x83 && b2 === 0xec;
                const isPushRex = b0 === 0x40 && (b1 === 0x53 || b1 === 0x55 || b1 === 0x56 || b1 === 0x57);
                const isPushR12 = b0 === 0x41 && b1 >= 0x54 && b1 <= 0x57;
                const isPushRaw = (b0 === 0x53 || b0 === 0x55 || b0 === 0x56 || b0 === 0x57) && validPrev;
                const isMov48 = b0 === 0x48 && b1 === 0x8b && b2 === 0xc4;

                if ((isMovRsp || isSubRsp || isPushRex || isPushR12 || isMov48) && validPrev) {
                    return candAddr;
                }
                if (isPushRaw) return candAddr;
            }
            return null;
        }

        console.log(`\n[+] resolving function entries for xrefs...`);
        const fnEntries = new Map();  // entryAddr.toString() → { entry, xrefs: [...] }
        for (const x of xrefs) {
            const entry = findFunctionEntry(x.insAddr);
            if (!entry) {
                console.log(`    xref @ libaccs+0x${x.insRva.toString(16)}  → no entry found`);
                continue;
            }
            const key = entry.toString();
            if (!fnEntries.has(key)) {
                fnEntries.set(key, { entry, xrefs: [] });
            }
            fnEntries.get(key).xrefs.push(x);
            console.log(`    xref @ libaccs+0x${x.insRva.toString(16)}  → fn entry libaccs+0x${entry.sub(libaccs.base).toString(16)}`);
        }

        const candidates = [...fnEntries.values()];
        console.log(`\n[+] unique fn entries: ${candidates.length}`);

        // Step 4: hook top N
        const hookStats = {};
        const labelHookCounts = {};
        let labelName = null;

        function recordHit(name, args) {
            const stat = hookStats[name];
            stat.count++;
            if (labelName !== null) labelHookCounts[labelName][name] = (labelHookCounts[labelName][name] || 0) + 1;
            if (stat.samples.length >= 5) return;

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
                            if (innerHits.length >= 4) break;
                        }
                        if (innerHits.length > 0) argInfo.l2_inner_hits = innerHits;
                    }
                }
                sample.args.push(argInfo);
            }
            stat.samples.push(sample);
        }

        // sanity
        hookStats['sendRequest'] = { count: 0, samples: [], accsHits: 0, markerHits: 0 };
        try {
            Interceptor.attach(libaccs.base.add(LIBACCS_RVA.sendRequest), {
                onEnter(args) { recordHit('sendRequest', args); }
            });
            console.log(`[+] hook sendRequest`);
        } catch (e) { console.log(`[!] sendRequest hook failed: ${e}`); }

        // Hook top N candidates
        const hooked = [];
        for (const c of candidates.slice(0, MAX_FN_HOOKS)) {
            const entryRva = c.entry.sub(libaccs.base);
            const name = `xref_fn_libaccs_0x${entryRva.toString(16)}`;
            hookStats[name] = { count: 0, samples: [], accsHits: 0, markerHits: 0,
                                fnRva: '0x' + entryRva.toString(16), xrefCount: c.xrefs.length };
            try {
                Interceptor.attach(c.entry, { onEnter(args) { recordHit(name, args); } });
                hooked.push(name);
                console.log(`[+] hook ${name} (xrefs=${c.xrefs.length})`);
            } catch (e) {
                console.log(`[!] hook ${name} failed: ${e.message || e}`);
            }
        }
        console.log(`\n[+] total hooks: 1 sanity + ${hooked.length} xref-fn`);

        rpc.exports = {
            setMarker(m) { setMarker(m); return { ok: true, marker: currentMarker }; },
            label(name) { labelName = String(name); labelHookCounts[labelName] = {}; return { ok: true, name }; },
            unlabel() { const n = labelName; const counts = labelHookCounts[n] || {}; labelName = null; return { name: n, counts }; },
            snapshot() { return { hookStats, labelHookCounts, currentMarker,
                xrefs: xrefs.map(x => ({ insRva: '0x' + x.insRva.toString(16), targetAddr: x.targetAddr.toString() })),
                candidates: candidates.map(c => ({
                    entryRva: '0x' + c.entry.sub(libaccs.base).toString(16),
                    xrefCount: c.xrefs.length,
                })) }; },
            samples(name) { return hookStats[name] ? hookStats[name].samples : []; },
        };
    }
}
console.log(`[+] rpc.exports ready`);
