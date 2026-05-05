/*
 * Qianniu Dispatcher Probe v21
 * =============================
 * 立足点:libaccs+0x2b7c0
 *   - v20 RW callback hunter 找到的唯一 fn-like 候选
 *   - storedAt: libaccs+0x3d090 (libaccs 自己的 .data 段)
 *   - prologue: 48 83 ec 48 / 4c 8b c2 / 45 33 c9 / 8b d1 / 48 8d 4c 24 ??
 *   - 反汇编 = wrapper trampoline:把 (int a0, ptr a1) 重排成
 *       (out_buf*, int, ptr, NULL) 调用更深 internal
 *   - 推测原型: void f(int code, void* data)
 *
 * v21 任务:
 *   T1. fire 频次基线:看 idle/send/recv 时的 hit 数差异
 *   T2. a1 内容分析:dump 256B 看是否含 ACCS 字段(LWP/@cntaobao/...)
 *   T3. a0 值分布:可能是协议 opcode / message_type,统计有几种值
 *   T4. caller 分析:returnAddress 在哪 → 调用链反向定位
 *
 * 判定:
 *   - send/recv 时 hit 数 >> idle 且 a1 含 ACCS 字段 → ★ 入站咽喉实锤
 *   - hit 数稳定 9-100 Hz 但内容是其他东西 → 还是 helper,继续找
 *
 * Hook 总数 = 1 — 配额从容
 */

'use strict';

const LIBACCS_RVA = {
    dispatcher: 0x2b7c0,
    storedAt:   0x3d090,    // 仅用于 startup 验证,不 hook
    sendRequest: 0x38a0,    // 已知,仅用于 caller 分类
};

const BUILD = '2026-04-29_p0-libaccs-dispatcher_v21';
const STAT_INTERVAL_MS = 15000;
const MAX_GLOBAL_SAMPLES = 32;
const MAX_LABEL_SAMPLES = 16;
const MAX_ACCS_HIT_SAMPLES = 32;     // 含 ACCS 字段的 sample 单独保留
const MAX_PRINT_PER_BURST = 4;        // 高频时每批最多打印数
const A1_DUMP_BYTES = 512;            // a1 指针解引用 dump

const ACCS_PROBES = [
    'LWP', 'receiver_nick', 'sender_nick', '@cntaobao', '@cntalk',
    'mid:', 'len:', 'dt:', '/r/', 'AIMMsg', 'syncTime', 'sendTime',
    'cid', 'localid', 'serviceId', 'MessageSend', 'MessageStatus', 'Typing',
    'accs-impaas',
];

function ts() { return new Date().toISOString().slice(11, 23); }

function isReadable(p, n) {
    if (!p || p.isNull()) return false;
    try { p.readByteArray(n || 8); return true; } catch (e) { return false; }
}

function dumpMem(p, max) {
    if (!p || p.isNull() || !isReadable(p, 1)) return null;
    max = max || 256;
    let buf;
    try { buf = p.readByteArray(max); } catch (e) { return null; }
    const u8 = new Uint8Array(buf);
    let hex = '';
    let ascii = '';
    let printable = 0;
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
                         'MessageSDKModel.dll', 'AliWorkbench.exe', 'AliRender.exe',
                         'libcef.dll', 'syncsdkbiz.dll', 'AppBiz.dll']) {
        const m = Process.findModuleByName(name);
        if (m) out.push({ name: m.name, base: m.base, size: m.size });
    }
    return out;
}

function classifyPtr(p, modules) {
    if (!p || p.isNull()) return 'null';
    for (const m of modules) {
        if (p.compare(m.base) >= 0 && p.compare(m.base.add(m.size)) < 0) {
            const rva = p.sub(m.base);
            return `${m.name}+0x${rva.toString(16)}`;
        }
    }
    if (!isReadable(p, 1)) return 'unreadable';
    return 'heap?';
}

function detectAccsFields(asc) {
    if (!asc) return [];
    const found = [];
    for (const probe of ACCS_PROBES) {
        if (asc.indexOf(probe) !== -1) found.push(probe);
    }
    return found;
}

console.log('======================================================');
console.log(' Qianniu P0 Dispatcher Probe v21');
console.log(`  pid=${Process.id}  Frida=${Frida.version}  BUILD=${BUILD}`);
console.log('======================================================');

const libaccs = Process.findModuleByName('libaccs.dll');
if (!libaccs) {
    console.log('[FATAL] libaccs.dll not loaded');
} else {
    console.log(`[+] libaccs.dll @ ${libaccs.base}  size=0x${libaccs.size.toString(16)}`);
    const modules = getModules();
    console.log(`[+] tracking ${modules.length} modules for caller classification`);

    const dispatcherAddr = libaccs.base.add(LIBACCS_RVA.dispatcher);
    const storedAtAddr = libaccs.base.add(LIBACCS_RVA.storedAt);
    console.log(`[+] dispatcher target: ${dispatcherAddr} (libaccs+0x${LIBACCS_RVA.dispatcher.toString(16)})`);

    // 启动验证:storedAt 是否仍然指向 dispatcher
    try {
        const storedPtr = storedAtAddr.readPointer();
        console.log(`[+] storedAt[${storedAtAddr}] = ${storedPtr}  (expected ${dispatcherAddr})`);
        if (!storedPtr.equals(dispatcherAddr)) {
            console.log(`    [!] WARN: stored ptr 跟预期不符,storedAt 可能不是 dispatcher 的注册位置 — 不影响 hook`);
        }
    } catch (e) {
        console.log(`    [!] storedAt 读失败: ${e}`);
    }

    // 验证 prologue 没变
    const prologue = dumpMem(dispatcherAddr, 16);
    if (prologue) {
        console.log(`[+] prologue verify: ${prologue.hex}`);
        const expected = '4883ec484c8bc24533c9';
        if (prologue.hex.indexOf(expected) === 0) {
            console.log(`    ✓ prologue match (sub rsp,0x48; mov r8,rdx; xor r9d,r9d; ...)`);
        } else {
            console.log(`    [!] prologue mismatch — 千牛可能更新过,RVA 0x2b7c0 不再是这个函数`);
        }
    }

    // ====== 状态 ======
    let totalHits = 0;
    let printedThisBurst = 0;
    let lastBurstResetTs = 0;
    const a0Counts = new Map();        // a0 值的频次分布
    const callerCounts = new Map();    // caller (returnAddress) 频次
    const globalSamples = [];          // 全局最近 N 个
    const accsHitSamples = [];         // 任何含 ACCS 字段的 sample

    // 打标状态
    let labelName = null;
    let labelStartHits = 0;
    let labelSamples = [];

    function shouldPrintBurst() {
        const now = Date.now();
        if (now - lastBurstResetTs > 1000) {
            lastBurstResetTs = now;
            printedThisBurst = 0;
        }
        if (printedThisBurst >= MAX_PRINT_PER_BURST) return false;
        printedThisBurst++;
        return true;
    }

    // ====== Hook ======
    Interceptor.attach(dispatcherAddr, {
        onEnter(args) {
            totalHits++;
            // 函数原型(prologue 反推): f(int a0, ptr a1)
            const a0_raw = args[0];
            const a1_ptr = args[1];
            const a0_int = a0_raw ? a0_raw.toInt32() : 0;
            const a0_u32 = a0_int >>> 0;
            const caller = this.returnAddress;

            // a0 频次分桶
            const a0Bucket = a0Counts.get(a0_int) || 0;
            a0Counts.set(a0_int, a0Bucket + 1);

            // caller 频次分桶
            const callerKey = caller.toString();
            const callerBucket = callerCounts.get(callerKey);
            if (!callerBucket) {
                const cls = classifyPtr(caller, modules);
                callerCounts.set(callerKey, { count: 1, cls });
            } else {
                callerBucket.count++;
            }

            // a1 dump
            let a1Dump = null;
            let a1Flags = [];
            if (a1_ptr && !a1_ptr.isNull()) {
                a1Dump = dumpMem(a1_ptr, A1_DUMP_BYTES);
                if (a1Dump) {
                    a1Flags = detectAccsFields(a1Dump.ascii);
                }
            }

            const sample = {
                hit: totalHits,
                ts: ts(),
                a0_int,
                a0_u32_hex: '0x' + a0_u32.toString(16),
                a1_ptr: a1_ptr ? a1_ptr.toString() : null,
                a1_hex_head: a1Dump ? a1Dump.hex.slice(0, 256) : null,
                a1_asc_head: a1Dump ? a1Dump.ascii.slice(0, 128) : null,
                a1_printable: a1Dump ? a1Dump.printable : 0,
                a1_flags: a1Flags,
                caller: callerKey,
                caller_cls: callerCounts.get(callerKey).cls,
            };

            // 全局 ring buffer
            if (globalSamples.length < MAX_GLOBAL_SAMPLES) {
                globalSamples.push(sample);
            } else {
                globalSamples.shift();
                globalSamples.push(sample);
            }

            // ACCS 字段命中专门保留
            if (a1Flags.length > 0 && accsHitSamples.length < MAX_ACCS_HIT_SAMPLES) {
                accsHitSamples.push(sample);
            }

            // 打标模式收集
            if (labelName !== null && labelSamples.length < MAX_LABEL_SAMPLES) {
                labelSamples.push(sample);
            }

            // 打印决策:
            //   - 前 4 次永远打(看 cold start)
            //   - 含 ACCS 字段永远打
            //   - 否则按 burst 限速
            const shouldPrint =
                totalHits <= 4 ||
                a1Flags.length > 0 ||
                shouldPrintBurst();
            if (shouldPrint) {
                const mark = a1Flags.length > 0 ? '★ ACCS' : 'HIT';
                console.log(`\n[${ts()}] [${mark} #${totalHits}]`);
                console.log(`  a0=${a0_int} (${sample.a0_u32_hex})  a1=${sample.a1_ptr}`);
                console.log(`  caller=${callerKey} (${sample.caller_cls})`);
                if (a1Dump) {
                    console.log(`  a1.hex: ${a1Dump.hex.slice(0, 200)}${a1Dump.hex.length > 200 ? '...' : ''}`);
                    console.log(`  a1.asc: ${a1Dump.ascii.slice(0, 120)}`);
                }
                if (a1Flags.length > 0) {
                    console.log(`  ★ ACCS-FIELDS: ${a1Flags.join(', ')}`);
                }
            }
        }
    });
    console.log(`[+] hooked dispatcher @ libaccs+0x${LIBACCS_RVA.dispatcher.toString(16)}`);

    // ====== rpc.exports ======
    const _api = {
        snapshot() {
            const a0Sorted = [...a0Counts.entries()].sort((a, b) => b[1] - a[1]);
            const callerSorted = [...callerCounts.entries()]
                .sort((a, b) => b[1].count - a[1].count)
                .slice(0, 10)
                .map(([k, v]) => ({ caller: k, cls: v.cls, count: v.count }));
            return {
                totalHits,
                a0Distribution: a0Sorted.slice(0, 10).map(([k, v]) => ({ a0: k, hex: '0x' + (k >>> 0).toString(16), count: v })),
                topCallers: callerSorted,
                accsHitCount: accsHitSamples.length,
                accsHitSamples: accsHitSamples.slice(0, 8),
                recentSamples: globalSamples.slice(-8),
            };
        },
        label(name) {
            labelName = String(name || 'unnamed');
            labelStartHits = totalHits;
            labelSamples = [];
            console.log(`\n========== [LABEL START] name="${labelName}" totalHits=${totalHits} ==========`);
            return { ok: true, name: labelName, startHits: totalHits };
        },
        unlabel() {
            if (!labelName) return { ok: false, err: 'no active label' };
            const inc = totalHits - labelStartHits;
            const captured = labelSamples.slice();
            const labelAccsCount = captured.filter(s => s.a1_flags.length > 0).length;
            console.log(`\n========== [LABEL END] name="${labelName}" inc=${inc} accs_hits=${labelAccsCount} ==========`);
            const out = {
                ok: true,
                name: labelName,
                increment: inc,
                accsHitCount: labelAccsCount,
                samples: captured,
            };
            labelName = null;
            return out;
        },
        reset() {
            totalHits = 0;
            a0Counts.clear();
            callerCounts.clear();
            globalSamples.length = 0;
            accsHitSamples.length = 0;
            labelSamples = [];
            labelName = null;
            return { ok: true };
        },
    };
    _api['snapshot_'] = _api.snapshot;  // alias

    rpc.exports = _api;
    console.log(`[+] rpc.exports: snapshot() / label(name) / unlabel() / reset()`);

    setInterval(() => {
        const a0Top = [...a0Counts.entries()].sort((a, b) => b[1] - a[1]).slice(0, 5);
        console.log(`\n[stat ${ts()}] total=${totalHits}  a0-buckets=${a0Counts.size}  callers=${callerCounts.size}  accs-hits=${accsHitSamples.length}${labelName ? '  LABELED=' + labelName : ''}`);
        if (a0Top.length > 0) {
            console.log(`  top a0:`);
            for (const [k, v] of a0Top) {
                console.log(`    a0=${k} (0x${(k >>> 0).toString(16)})  ${v} hits`);
            }
        }
    }, STAT_INTERVAL_MS);

    console.log('\n======================================================');
    console.log('[*] 监视开始。预期判据:');
    console.log('    - idle 时低频 / 0 hit  ⇒ 不是后台 helper');
    console.log('    - 收消息时 hit 跳增 + a1 含 LWP/@cntaobao 等  ⇒ ★ 入站咽喉实锤');
    console.log('    - 一直高频 + 内容非 ACCS ⇒ 又是 helper,需要 v22');
    console.log('======================================================');
}
