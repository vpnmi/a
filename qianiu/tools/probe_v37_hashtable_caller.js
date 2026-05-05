/*
 * Qianniu HashTable Caller Probe v37
 * ===================================
 * Ghidra 反编译实证:
 *   FUN_1800050d0 = tbb::concurrent_hash_map insert/find(svc_name → entry)
 *   param_1 = hash table root
 *   param_2 = mode: 1=insert (register 时), 0=find (入站时 lookup cb)
 *   param_3 = svc_name (std::string MSVC SSO 格式)
 *
 * 入站消息到达时:某段代码调
 *   FUN_1800050d0(table, 0, "accs-impaas", ...)
 * 那段代码的 returnAddress = 入站咽喉
 *
 * Hook 数 = 2(sanity + 0x50d0)
 */

'use strict';

const LIBACCS_RVA = {
    sendRequest:    0x38a0,
    hashtable_op:   0x50d0,
};

const BUILD = '2026-04-29_endgame_v37';
const ARG_DUMP_BYTES = 1024;
const MAX_HASHTABLE_SAMPLES = 32;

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

// 解 MSVC std::string SSO 格式
//   layout: char buf[0x10] OR char* ptr (at +0x0); size_t size at +0x10; size_t capacity at +0x18
//   if capacity < 0x10: SSO,字符串内联在 buf[0]
//   else: detached,*(char**)+0x0 是堆 ptr
function readMsvcString(strPtr) {
    if (!strPtr || strPtr.isNull() || !isReadable(strPtr, 0x20)) return null;
    try {
        const size = strPtr.add(0x10).readU64().toNumber();
        const capacity = strPtr.add(0x18).readU64().toNumber();
        if (capacity < 0x10) {
            // SSO
            return strPtr.readCString(Math.min(size, 0x10));
        } else {
            const heapPtr = strPtr.readPointer();
            if (!isReadable(heapPtr, Math.min(size + 1, 256))) return null;
            return heapPtr.readCString(Math.min(size, 256));
        }
    } catch (e) {
        return null;
    }
}

console.log('======================================================');
console.log(' Qianniu HashTable Caller Probe v37');
console.log(`  pid=${Process.id}  Frida=${Frida.version}  BUILD=${BUILD}`);
console.log('======================================================');

const libaccs = Process.findModuleByName('libaccs.dll');
const modules = getModules();

if (!libaccs) {
    console.log('[FATAL] libaccs.dll not loaded');
} else {
    console.log(`[+] libaccs.dll @ ${libaccs.base}`);

    const hookStats = {
        sendRequest: { count: 0, samples: [] },
        hashtable_op: { count: 0, insert: 0, find: 0, samples: [], svcNames: {}, callers: {} },
    };
    const labelHookCounts = {};
    let labelName = null;

    // sendRequest sanity
    try {
        Interceptor.attach(libaccs.base.add(LIBACCS_RVA.sendRequest), {
            onEnter(args) {
                hookStats.sendRequest.count++;
                if (labelName) labelHookCounts[labelName].sendRequest = (labelHookCounts[labelName].sendRequest || 0) + 1;
            }
        });
        console.log(`[+] hook sendRequest`);
    } catch (e) { console.log(`[!] sendRequest hook failed: ${e}`); }

    // 主目标:libaccs+0x50d0
    Interceptor.attach(libaccs.base.add(LIBACCS_RVA.hashtable_op), {
        onEnter(args) {
            const stat = hookStats.hashtable_op;
            stat.count++;

            const mode = args[1].toInt32() & 0xff;
            const svcStrPtr = args[2];
            const retAddr = this.returnAddress;

            // 解 svc_name
            const svcName = readMsvcString(svcStrPtr) || '<unreadable>';

            // 分类 caller
            const callerCls = classifyPtr(retAddr, modules);
            const callerStr = callerCls ? `${callerCls.mod}+0x${callerCls.rva.toString(16)}` : retAddr.toString();

            // 计数
            if (mode === 1) stat.insert++;
            else if (mode === 0) stat.find++;
            stat.svcNames[svcName] = (stat.svcNames[svcName] || 0) + 1;
            stat.callers[callerStr] = (stat.callers[callerStr] || 0) + 1;

            if (labelName) {
                if (!labelHookCounts[labelName].hashtable_op) labelHookCounts[labelName].hashtable_op = 0;
                labelHookCounts[labelName].hashtable_op++;
                const lkey = `${labelName}_${mode}_${svcName}`;
                labelHookCounts[labelName][lkey] = (labelHookCounts[labelName][lkey] || 0) + 1;
            }

            // 收集 sample(限量)
            if (stat.samples.length < MAX_HASHTABLE_SAMPLES) {
                const sample = {
                    hit: stat.count, ts: ts(), mode,
                    svcName, callerStr,
                    args: [args[0].toString(), args[1].toString(), args[2].toString(),
                           args[3].toString(), args[4].toString(), args[5].toString(), args[6].toString()],
                };
                stat.samples.push(sample);
            }

            // 重要事件:find 模式 + ACCS service name 立即打印(高信号)
            if (mode === 0 && (svcName === 'accs-impaas' || svcName.indexOf('accs') !== -1)) {
                console.log(`\n[★★★ FIND-ACCS #${stat.count}] svc="${svcName}" mode=find caller=${callerStr}`);
                // dump caller 周围(看 caller 函数附近字节)
                const callerDump = dumpMem(retAddr.sub(0x40), 0x80);
                if (callerDump) {
                    console.log(`  caller-128B-around hex: ${callerDump.hex.slice(0, 256)}...`);
                }
            }
        }
    });
    console.log(`[+] hook hashtable_op @ libaccs+0x${LIBACCS_RVA.hashtable_op.toString(16)}`);

    rpc.exports = {
        label(name) { labelName = String(name); labelHookCounts[labelName] = {}; return { ok: true, name }; },
        unlabel() { const n = labelName; const c = labelHookCounts[n] || {}; labelName = null; return { name: n, counts: c }; },
        snapshot() { return { hookStats, labelHookCounts }; },
        topCallers() {
            const sorted = Object.entries(hookStats.hashtable_op.callers)
                .sort((a, b) => b[1] - a[1])
                .slice(0, 20)
                .map(([k, v]) => ({ caller: k, count: v }));
            return sorted;
        },
        topSvcNames() {
            const sorted = Object.entries(hookStats.hashtable_op.svcNames)
                .sort((a, b) => b[1] - a[1])
                .slice(0, 20)
                .map(([k, v]) => ({ svcName: k, count: v }));
            return sorted;
        },
        accsFindCallers() {
            // 专门返回 ACCS find 模式的 caller(从 samples 里拉)
            return hookStats.hashtable_op.samples.filter(s =>
                s.mode === 0 && (s.svcName === 'accs-impaas' || s.svcName.indexOf('accs') !== -1)
            );
        },
    };
    console.log(`[+] rpc.exports: label/unlabel/snapshot/topCallers/topSvcNames/accsFindCallers`);
    console.log('\n[*] 等 wrapper 协调三段打标');
}
