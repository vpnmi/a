/*
 * Qianniu P0 Dispatcher Probe v18
 * ================================
 * 立足点:libaccs.dll+0x5f2c 是稳定的 ACCS callback dispatcher
 *   - v17 实证 9.3 Hz / 30s 278 hits / 不崩 / 不被 AlibabaProtect 杀
 *   - 入参形态(已 RE):
 *       a0 = 0 (常数)
 *       a2 = 0x83 (常数,可能是 LWP/ACCS 协议消息类型码)
 *       a3 = 0x7ffeb000 (固定页指针,可能是共享状态/缓冲)
 *       a4 = libaccs 内函数指针,在不同地址间切换 ★★ 这就是 dispatch 目标
 *
 * v18 任务:吃透这个 dispatcher 的语义,定位入站消息正文
 *
 *   T1. a4 频次分桶 — 统计每个 a4 唯一值的命中次数 + 首末时间 + 模块内 RVA
 *       → 假设:不同 a4 = 不同事件类型(send-done / recv / heartbeat / typing / read-receipt)
 *
 *   T2. a3 页内容变化 — 每次 dump a3 前 256B,与上次比较,变化时打印
 *       → 假设:如果 a3 是入站消息缓冲,内容应该跟收到的消息正文相关
 *       → 如果是 KUSER_SHARED_DATA 那种系统时间页,变化模式会很特别(只低位变)
 *
 *   T3. 打标实验 — 用户通过 frida REPL 调 rpc.exports.label("xxx") 标定窗口
 *       → 用户在千牛里做受控动作(发消息 / 收消息 / 心跳间隙)
 *       → 探针记录该窗口内每个 a4 桶的增量,反向标定事件类型
 *       → frida REPL 用法:
 *           %resume 后:
 *           rpc.exports.label("send-msg")
 *           ... 在千牛里发一条 "ABC123" ...
 *           rpc.exports.unlabel()
 *           rpc.exports.snapshot()
 *
 * Hook 总数 = 1 (libaccs+0x5f2c)
 * 安全预算:配额内,留 4 给后续
 *
 * 注意:本探针 RECON-ONLY,不修改任何东西
 */

'use strict';

const LIBACCS_RVA = {
    dispatcher: 0x5f2c,
};

const BUILD = '2026-04-28_p0-dispatcher_v18';
const STAT_INTERVAL_MS = 15000;
const A3_DUMP_BYTES = 256;
const MAX_A3_PRINTS_BEFORE_QUIET = 6;     // 普通模式下,a3 变化打印前 N 次,之后只计数
const MAX_LABEL_HITS_PER_BUCKET = 4;      // 打标模式下,每个 a4 桶最多打 N 条详细
const ARG_FORMAT_DEVIATION_REPORT_LIMIT = 8; // 与已知形态偏差时,前 N 次详细打印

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

// 简单 32-bit FNV-1a
function fnv1a(u8) {
    let h = 0x811c9dc5 >>> 0;
    for (let i = 0; i < u8.length; i++) {
        h = (h ^ u8[i]) >>> 0;
        h = (h + ((h << 1) + (h << 4) + (h << 7) + (h << 8) + (h << 24))) >>> 0;
    }
    return h;
}

function getModules() {
    const out = [];
    for (const name of ['libaccs.dll', 'wtnet.dll', 'aim.dll', 'MessageSDKBiz.dll',
                         'MessageSDKModel.dll', 'AliWorkbench.exe', 'AliRender.exe',
                         'libcef.dll', 'windmill.dll', 'syncsdkbiz.dll', 'AppBiz.dll',
                         'qnbiz.dll', 'qnmodel.dll']) {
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

console.log('======================================================');
console.log(' Qianniu P0 Dispatcher Probe v18');
console.log(`  pid=${Process.id}  Frida=${Frida.version}  BUILD=${BUILD}`);
console.log('======================================================');

const libaccs = Process.findModuleByName('libaccs.dll');
if (!libaccs) {
    console.log('[FATAL] libaccs.dll not loaded — IM 业务进程 PID 错了?');
} else {
    console.log(`[+] libaccs.dll @ ${libaccs.base}  size=0x${libaccs.size.toString(16)}`);
    const modules = getModules();
    console.log(`[+] tracking ${modules.length} modules for ptr classification`);

    const dispatcherAddr = libaccs.base.add(LIBACCS_RVA.dispatcher);
    console.log(`[+] dispatcher @ ${dispatcherAddr} (libaccs+0x${LIBACCS_RVA.dispatcher.toString(16)})`);

    // ====== 状态 ======
    let totalHits = 0;
    const a4Counts = new Map();      // key = a4.toString(), value = { count, firstTs, lastTs, rva, sample16hex }
    let lastA3Hash = null;
    let a3VersionCount = 0;
    let a3PrintsRemaining = MAX_A3_PRINTS_BEFORE_QUIET;
    let formatDeviations = 0;

    // 打标状态
    let labelName = null;
    let labelStartTotal = 0;
    let labelStart = null;
    const labelBucketHits = new Map();   // 打标期间 a4 → 增量
    const labelBucketSamples = new Map(); // 打标期间 a4 → 前 N 次的 a3 dump

    // ====== Hook ======
    Interceptor.attach(dispatcherAddr, {
        onEnter(args) {
            totalHits++;
            const a0 = args[0];
            const a2 = args[2];
            const a3 = args[3];
            const a4 = args[4];

            // 形态偏差检查(诊断用,只在偏差时打印)
            const a0_int = a0 ? a0.toInt32() : null;
            const a2_int = a2 ? a2.toInt32() : null;
            const a3_str = a3 ? a3.toString() : 'null';
            const deviation = (a0_int !== 0) || (a2_int !== 0x83);
            if (deviation && formatDeviations < ARG_FORMAT_DEVIATION_REPORT_LIMIT) {
                formatDeviations++;
                console.log(`[${ts()}] [DEVIATION #${formatDeviations}] a0=${a0} a2=${a2}(=0x${(a2_int >>> 0).toString(16)}) a3=${a3_str} a4=${a4}`);
            }

            // ===== a4 分桶 =====
            const a4key = a4 ? a4.toString() : '<null>';
            let bucket = a4Counts.get(a4key);
            if (!bucket) {
                const cls = classifyPtr(a4, modules);
                let sample16 = '';
                if (a4 && !a4.isNull()) {
                    const d = dumpMem(a4, 16);
                    if (d) sample16 = d.hex;
                }
                bucket = {
                    count: 0,
                    firstTs: ts(),
                    lastTs: ts(),
                    rva: cls,
                    sample16hex: sample16,
                };
                a4Counts.set(a4key, bucket);
                console.log(`[${ts()}] [NEW-A4 #${a4Counts.size}] ${a4key} (${cls}) prologue=${sample16}`);
            }
            bucket.count++;
            bucket.lastTs = ts();

            // ===== a3 内容变化检测 =====
            if (a3 && !a3.isNull() && isReadable(a3, 16)) {
                const d = dumpMem(a3, A3_DUMP_BYTES);
                if (d) {
                    const h = fnv1a(d.raw);
                    if (h !== lastA3Hash) {
                        lastA3Hash = h;
                        a3VersionCount++;
                        if (a3PrintsRemaining > 0) {
                            a3PrintsRemaining--;
                            console.log(`[${ts()}] [A3-CHANGE #${a3VersionCount}] hash=0x${h.toString(16).padStart(8,'0')}`);
                            console.log(`  hex(0..64): ${d.hex.slice(0, 128)}`);
                            console.log(`  asc(0..128): ${d.ascii.slice(0, 128)}`);
                            if (a3PrintsRemaining === 0) {
                                console.log(`  [a3 quiet mode — 之后只计数,用 rpc.dump_a3() 单次取]`);
                            }
                        }
                    }
                }
            }

            // ===== 打标模式:详细记录 =====
            if (labelName !== null) {
                const inc = (labelBucketHits.get(a4key) || 0) + 1;
                labelBucketHits.set(a4key, inc);
                if (inc <= MAX_LABEL_HITS_PER_BUCKET) {
                    let a3preview = '';
                    if (a3 && !a3.isNull() && isReadable(a3, 16)) {
                        const d = dumpMem(a3, 64);
                        if (d) {
                            a3preview = ` a3.asc="${d.ascii.slice(0, 32)}" a3.hex=${d.hex.slice(0, 48)}`;
                        }
                    }
                    console.log(`[${ts()}] [LABEL=${labelName}] a4=${a4key}(${bucket.rva}) bucket-inc=${inc}${a3preview}`);
                    // 收集 a3 sample
                    if (!labelBucketSamples.has(a4key)) labelBucketSamples.set(a4key, []);
                    const samples = labelBucketSamples.get(a4key);
                    if (samples.length < MAX_LABEL_HITS_PER_BUCKET && a3 && !a3.isNull()) {
                        const d = dumpMem(a3, A3_DUMP_BYTES);
                        if (d) samples.push({ ts: ts(), hex: d.hex, asc: d.ascii });
                    }
                }
            }
        }
    });
    console.log(`[+] hooked dispatcher at libaccs+0x${LIBACCS_RVA.dispatcher.toString(16)}`);

    // ====== rpc.exports for 打标实验 ======
    rpc.exports = {
        label(name) {
            labelName = String(name || 'unnamed');
            labelStart = ts();
            labelStartTotal = totalHits;
            labelBucketHits.clear();
            labelBucketSamples.clear();
            console.log(`\n========== [LABEL START] name="${labelName}" ts=${labelStart} totalHits=${totalHits} ==========`);
            console.log(`[*] 现在去千牛里做你要标定的动作(发消息/收消息/等心跳),完成后调 unlabel()`);
            return { ok: true, name: labelName, start: labelStart, baseHits: labelStartTotal };
        },
        unlabel() {
            if (!labelName) return { ok: false, err: 'no active label' };
            const dur = totalHits - labelStartTotal;
            const ended = ts();
            console.log(`\n========== [LABEL END] name="${labelName}" duration=${labelStart}→${ended} hits=${dur} ==========`);
            const sorted = [...labelBucketHits.entries()].sort((a, b) => b[1] - a[1]);
            console.log(`[*] 桶增量(高到低):`);
            const result = [];
            for (const [k, v] of sorted) {
                const cls = a4Counts.get(k) ? a4Counts.get(k).rva : '?';
                console.log(`    ${k} (${cls})  +${v} hits`);
                result.push({ a4: k, rva: cls, inc: v });
                const samples = labelBucketSamples.get(k) || [];
                for (let i = 0; i < Math.min(2, samples.length); i++) {
                    const s = samples[i];
                    console.log(`      sample[${i}] ts=${s.ts} asc="${s.asc.slice(0, 64)}"`);
                }
            }
            const out = { ok: true, name: labelName, end: ended, totalIncrement: dur, buckets: result };
            labelName = null;
            return out;
        },
        snapshot() {
            const sorted = [...a4Counts.entries()].sort((a, b) => b[1].count - a[1].count);
            return sorted.map(([k, v]) => ({
                a4: k, rva: v.rva, count: v.count,
                firstTs: v.firstTs, lastTs: v.lastTs,
                prologue16: v.sample16hex,
            }));
        },
        dump_a3() {
            // 一次性取 a3 当前内容 — 但是 a3 是 onEnter args,onEnter 外不可读
            // 所以这里只返回最近一次 hash;真要看就在打标窗口里看
            return {
                lastHash: lastA3Hash !== null ? '0x' + lastA3Hash.toString(16).padStart(8, '0') : null,
                versionCount: a3VersionCount,
                hint: '要看 a3 当前内容,启动 label 窗口,在窗口内会自动 dump',
            };
        },
        stat() {
            return {
                totalHits,
                a4Buckets: a4Counts.size,
                a3VersionCount,
                formatDeviations,
                labeled: labelName !== null ? labelName : null,
            };
        },
    };
    console.log(`[+] rpc.exports ready: label(name) / unlabel() / snapshot() / dump_a3() / stat()`);

    // ====== 周期统计 ======
    setInterval(() => {
        const sorted = [...a4Counts.entries()].sort((a, b) => b[1].count - a[1].count);
        console.log(`\n[stat ${ts()}] total=${totalHits}  a4-buckets=${a4Counts.size}  a3-versions=${a3VersionCount}  deviations=${formatDeviations}${labelName ? '  LABELED=' + labelName : ''}`);
        console.log(`  top a4 桶(按命中数):`);
        for (const [k, v] of sorted.slice(0, 8)) {
            console.log(`    ${k} (${v.rva})  ${v.count} hits  ${v.firstTs}→${v.lastTs}`);
        }
    }, STAT_INTERVAL_MS);

    console.log('\n======================================================');
    console.log('[*] 等 10s 让 a4 桶分布稳定,然后开始打标实验:');
    console.log('    %resume(如果是 spawn) 或直接进 frida REPL');
    console.log('    > rpc.exports.snapshot()           # 看当前桶分布');
    console.log('    > rpc.exports.label("send-test")   # 开始打标');
    console.log('    > ... 在千牛里发一条 "RECON-ABC123" ...');
    console.log('    > rpc.exports.unlabel()            # 看哪些桶涨了');
    console.log('    > rpc.exports.label("recv-msg")');
    console.log('    > ... 等一条客户消息 ...');
    console.log('    > rpc.exports.unlabel()');
    console.log('    > rpc.exports.label("idle-30s")');
    console.log('    > ... 干脆什么都不做,等 30s ...');
    console.log('    > rpc.exports.unlabel()            # 这是心跳/纯背景的桶');
    console.log('======================================================');
}
