/*
 * Qianniu MegaHunt v23
 * =====================
 * 一次跑覆盖所有还没证伪的假说,大数据收集 + 差异分析
 *
 * 装置:
 *   A) 5 个静态 hook(register/bind/sendRequest)— 用 sendRequest fire 数当 PID sanity check
 *   B) 启动时一次性扫:
 *       - vtable 扫 aim.dll/libaccs.dll/MessageSDKBiz.dll 的 r-- 段(.rdata vtable)
 *       - heap fn-ptr 扫(模块外 rw- 寻找跨模块函数指针,限 200MB 防爆内存)
 *   C) 三段打标 idle/send-out/recv-in,每段自动统计 hook fire 增量 + ACCS 字段邻接检测
 *
 * 判据矩阵(自动输出):
 *   - sendRequest fire ≥ 1 / 段 → PID 确实承载消息流(sanity ✓)
 *   - register/bind hook fire   → 该 cb 注册路径活跃
 *   - vtable 候选 ≥ 1 → P5 路有戏
 *   - heap fn-ptr 候选 ≥ 1 → 入站 cb 在堆上对象内,值得下一轮直 hook
 *
 * Hook 总数 = 5,在 AlibabaProtect 安全线内
 */

'use strict';

const LIBACCS_RVA = {
    init:              0x1cc0,
    getClient:         0x2620,
    registerPushCb:    0x2750,
    bindApp:           0x2b40,
    registerConnectCb: 0x2af0,
    bindUser:          0x2e40,
    sendRequest:       0x38a0,
};

const HOOK_LIST = [
    ['registerPushCb',    LIBACCS_RVA.registerPushCb],
    ['registerConnectCb', LIBACCS_RVA.registerConnectCb],
    ['bindApp',           LIBACCS_RVA.bindApp],
    ['bindUser',          LIBACCS_RVA.bindUser],
    ['sendRequest',       LIBACCS_RVA.sendRequest],   // sanity check
];

const VTABLE_SCAN_MODS = ['aim.dll', 'libaccs.dll', 'MessageSDKBiz.dll', 'MessageSDKModel.dll'];
const VTABLE_MIN_SLOTS = 4;
const VTABLE_MAX_SLOTS = 64;
const HEAP_SCAN_MAX_BYTES = 50 * 1024 * 1024;  // 默认 50 MB(load 阶段不跑,RPC 可 override)
const ARG_DUMP_BYTES = 256;
const PROBES = ['LWP', 'receiver_nick', 'sender_nick', '@cntaobao', '@cntalk',
                'mid:', '/r/', 'AIMMsg', 'serviceId', 'MessageSend', 'Typing',
                'accs-impaas'];

const BUILD = '2026-04-29_megahunt_v23';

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

function detectAccsFields(asc) {
    if (!asc) return [];
    const found = [];
    for (const probe of PROBES) {
        if (asc.indexOf(probe) !== -1) found.push(probe);
    }
    return found;
}

function getModules() {
    const out = [];
    for (const name of ['libaccs.dll', 'wtnet.dll', 'aim.dll', 'MessageSDKBiz.dll',
                         'MessageSDKModel.dll', 'AliWorkbench.exe', 'AliRender.exe',
                         'libcef.dll', 'syncsdkbiz.dll', 'AppBiz.dll']) {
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

console.log('======================================================');
console.log(' Qianniu MegaHunt v23');
console.log(`  pid=${Process.id}  Frida=${Frida.version}  BUILD=${BUILD}`);
console.log('======================================================');

const libaccs = Process.findModuleByName('libaccs.dll');
const wtnet = Process.findModuleByName('wtnet.dll');
if (!libaccs) { console.log('[FATAL] libaccs.dll missing'); }
if (!wtnet) { console.log('[!] WARN: wtnet.dll missing — PID 可能不是 IM 网络承载者!'); }

const modules = getModules();
const codeMods = modules.filter(m => ['libaccs.dll','aim.dll','MessageSDKBiz.dll','MessageSDKModel.dll','syncsdkbiz.dll'].includes(m.name));
console.log(`[+] tracking ${modules.length} modules`);
console.log(`[+] cb-target modules: ${codeMods.map(m => m.name).join(', ')}`);

// =================== A) Hook setup ===================
const hookStats = {};
const labelHookCounts = {};
let labelName = null;

for (const [name, rva] of HOOK_LIST) {
    hookStats[name] = { count: 0, samples: [], accsHits: 0 };
}

function recordHit(name, args) {
    const stat = hookStats[name];
    stat.count++;
    if (labelName !== null) {
        labelHookCounts[labelName][name] = (labelHookCounts[labelName][name] || 0) + 1;
    }
    if (stat.samples.length >= 4) return;  // 限量

    const sample = { hit: stat.count, ts: ts(), args: [] };
    for (let i = 0; i <= 4; i++) {
        const a = args[i];
        if (!a) continue;
        const ap = ptr(a.toString());
        const cls = classifyPtr(ap, modules);
        const clsStr = cls ? `${cls.mod}+0x${cls.rva.toString(16)}` : (isReadable(ap, 1) ? 'heap?' : 'unreadable');
        const argInfo = { idx: i, ptr: ap.toString(), cls: clsStr };

        if (clsStr === 'heap?' || clsStr.startsWith('libaccs') || clsStr.startsWith('aim')) {
            const d = dumpMem(ap, ARG_DUMP_BYTES);
            if (d && d.printable > 4) {
                argInfo.asc = d.ascii.slice(0, 120);
                argInfo.hex = d.hex.slice(0, 128);
                const flags = detectAccsFields(d.ascii);
                if (flags.length > 0) {
                    argInfo.accsFields = flags;
                    stat.accsHits++;
                }
            }
        }
        sample.args.push(argInfo);
    }
    stat.samples.push(sample);
}

if (libaccs) {
    for (const [name, rva] of HOOK_LIST) {
        const addr = libaccs.base.add(rva);
        try {
            Interceptor.attach(addr, {
                onEnter(args) { recordHit(name, args); }
            });
            console.log(`[+] hook ${name.padEnd(20)} @ libaccs+0x${rva.toString(16)}`);
        } catch (e) {
            console.log(`[!] hook ${name} failed: ${e.message || e}`);
        }
    }
}

// =================== B-1) vtable scan ===================
function scanVtables() {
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
                    if (runStart === null) {
                        runStart = r.base.add(off);
                        runFns.length = 0;
                    }
                    runFns.push({ ptr: p, rva: p.sub(m.base), prolKind });
                } else {
                    if (runStart !== null && runFns.length >= VTABLE_MIN_SLOTS) {
                        out.push({
                            mod: modName,
                            vtableAt: runStart.toString(),
                            vtableRva: '0x' + runStart.sub(m.base).toString(16),
                            slotCount: runFns.length,
                            firstSlots: runFns.slice(0, Math.min(VTABLE_MAX_SLOTS, runFns.length)).map(f => ({
                                rva: '0x' + f.rva.toString(16),
                                prolKind: f.prolKind,
                            })),
                        });
                    }
                    runStart = null;
                    runFns.length = 0;
                }
            }
            // 段尾
            if (runStart !== null && runFns.length >= VTABLE_MIN_SLOTS) {
                out.push({
                    mod: modName,
                    vtableAt: runStart.toString(),
                    vtableRva: '0x' + runStart.sub(m.base).toString(16),
                    slotCount: runFns.length,
                    firstSlots: runFns.slice(0, Math.min(VTABLE_MAX_SLOTS, runFns.length)).map(f => ({
                        rva: '0x' + f.rva.toString(16),
                        prolKind: f.prolKind,
                    })),
                });
            }
        }
    }
    return out;
}

// =================== B-2) heap fn-ptr scan ===================
function scanHeapFnPtrs(maxBytes) {
    const out = [];
    let scanned = 0;
    const allRwRanges = Process.enumerateRanges('rw-');
    // 排除模块自身 RW(已经被 v20 扫过),只看堆上对象
    const heapRanges = allRwRanges.filter(r => {
        for (const m of modules) {
            if (r.base.compare(m.base) >= 0 && r.base.compare(m.base.add(m.size)) < 0) return false;
        }
        return true;
    });

    for (const r of heapRanges) {
        if (scanned >= maxBytes) break;
        const stepLimit = Math.min(r.size, maxBytes - scanned);
        for (let off = 0; off + 8 <= stepLimit; off += 8) {
            let p;
            try { p = r.base.add(off).readPointer(); } catch (e) { break; }
            if (!p || p.isNull()) continue;
            for (const m of codeMods) {
                if (p.compare(m.base) >= 0 && p.compare(m.base.add(m.size)) < 0) {
                    const rva = p.sub(m.base);
                    if (rva.compare(0x1000) < 0) break;
                    let prol;
                    try { prol = new Uint8Array(p.readByteArray(8)); } catch (e) { prol = null; }
                    const prolKind = prol ? looksLikePrologue(prol) : null;
                    if (!prolKind) break;
                    out.push({
                        storedAt: r.base.add(off).toString(),
                        target: p.toString(),
                        targetMod: m.name,
                        targetRva: '0x' + rva.toString(16),
                        prolKind,
                    });
                    break;
                }
            }
        }
        scanned += stepLimit;
    }
    return { candidates: out, scannedBytes: scanned, totalHeapRanges: heapRanges.length };
}

// 扫描结果存这里,RPC 触发后填充
let vtableCandidates = null;
let heapScanResult = null;

console.log(`[+] hooks 装好,扫描函数已 lazy(等 RPC 触发,避免 load 阻塞)`);

// =================== C) RPC + label ===================
rpc.exports = {
    runVtableScan() {
        if (vtableCandidates !== null) return { cached: true, count: vtableCandidates.length };
        const t1 = Date.now();
        vtableCandidates = scanVtables();
        const dt = Date.now() - t1;
        console.log(`[+] vtable scan done in ${dt}ms — ${vtableCandidates.length} candidates`);
        return { cached: false, count: vtableCandidates.length, durationMs: dt };
    },
    runHeapScan(maxBytes) {
        if (heapScanResult !== null) return { cached: true, count: heapScanResult.candidates.length };
        const limit = maxBytes || HEAP_SCAN_MAX_BYTES;
        const t2 = Date.now();
        heapScanResult = scanHeapFnPtrs(limit);
        const dt = Date.now() - t2;
        console.log(`[+] heap scan done in ${dt}ms — ${heapScanResult.candidates.length} candidates / ${(heapScanResult.scannedBytes / 1024 / 1024).toFixed(1)} MB / ${heapScanResult.totalHeapRanges} ranges`);
        return {
            cached: false,
            count: heapScanResult.candidates.length,
            durationMs: dt,
            scannedMB: (heapScanResult.scannedBytes / 1024 / 1024).toFixed(1),
            totalRanges: heapScanResult.totalHeapRanges,
        };
    },
    label(name) {
        labelName = String(name);
        labelHookCounts[labelName] = {};
        return { ok: true, name: labelName };
    },
    unlabel() {
        const n = labelName;
        const counts = labelHookCounts[n];
        labelName = null;
        return { name: n, counts };
    },
    snapshot() {
        return {
            hookStats,
            labelHookCounts,
            vtableCandidates: vtableCandidates ? vtableCandidates.slice(0, 50) : null,
            vtableTotal: vtableCandidates ? vtableCandidates.length : null,
            heapFnPtrCandidates: heapScanResult ? heapScanResult.candidates.slice(0, 50) : null,
            heapFnPtrTotal: heapScanResult ? heapScanResult.candidates.length : null,
            heapScannedMB: heapScanResult ? (heapScanResult.scannedBytes / 1024 / 1024).toFixed(1) : null,
        };
    },
    fullVtables() { return vtableCandidates || []; },
    fullHeapPtrs() { return heapScanResult ? heapScanResult.candidates : []; },
};
console.log(`[+] rpc.exports: runVtableScan/runHeapScan/label/unlabel/snapshot/fullVtables/fullHeapPtrs`);
console.log(`[*] mega-hunt 准备完毕,等 wrapper 协调`);
