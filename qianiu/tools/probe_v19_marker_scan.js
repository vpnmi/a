/*
 * Qianniu Marker Scan Probe v19
 * ==============================
 * 取证手法:用唯一 marker 字符串当种子,扫全进程 RW 内存找落点
 *
 * 假说:
 *   客户消息进来 → 千牛某层(slightssl/wtnet/libaccs/aim/MessageSDKBiz)解密
 *   → 解密后明文必然短暂或长期存在于某块 RW 内存(堆/栈/模块.data)
 *   → 用唯一 marker 当种子,scan 找到所有落点,反向定位入站缓冲所有者
 *
 * 为什么这是死路里的活路:
 *   - 前 18 轮全部尝试用静态 RE / hook 找咽喉点,失败原因是 release build + 反 hook
 *   - marker scan 不依赖 hook,不依赖符号,不依赖 RTTI
 *   - 唯一前提:消息明文在某段时间存在于内存(基本必然)
 *   - 找到落点之后再决定下一步(MemoryAccessMonitor / 模块定位 / 上下文 dump)
 *
 * Hook 总数 = 0 — 纯 read-only,AlibabaProtect 触发风险 0
 *
 * 用法:
 *   1. attach 千牛 IM 业务 PID
 *   2. 客户(或测试号)给店铺发一条 marker 消息,例如:"QNRECON-V19-XYZ789"
 *   3. 等 ~3 秒(让消息走完 decrypt → UI 渲染管线)
 *   4. 在 frida REPL:
 *      > rpc.exports.scan("QNRECON-V19-XYZ789")
 *   5. 输出每个落点的:
 *      - 地址 + 模块归属(heap / .data / .rdata / 栈)
 *      - 前后 64B 上下文(看是不是 LWP / receiver_nick 等 ACCS 字段附近)
 *      - 同地址 utf8 / utf16le 双扫
 *
 * 性能预期:
 *   - 千牛 IM 业务进程 RW range 通常 1~3 GB(Qt + CEF + 各种缓存)
 *   - Memory.scanSync 全量 ~ 5~30s,期间会卡线程,但是 read-only 不会崩
 *   - 可以用 rpc.exports.scan_quick(marker) 只扫已知关键模块的 .data + 主堆
 */

'use strict';

const BUILD = '2026-04-28_marker-scan_v19';

// 关注的模块(用于落点分类)
const TRACKED_MODULES = [
    'libaccs.dll', 'wtnet.dll', 'aim.dll', 'MessageSDKBiz.dll', 'MessageSDKModel.dll',
    'AliWorkbench.exe', 'AliRender.exe', 'libcef.dll', 'windmill.dll',
    'syncsdkbiz.dll', 'AppBiz.dll', 'qnbiz.dll', 'qnmodel.dll', 'qmluic.dll',
    'Qt5Core.dll', 'Qt5Gui.dll', 'Qt5Widgets.dll',
    'ucrtbase.dll', 'kernel32.dll', 'KernelBase.dll',
];

function ts() { return new Date().toISOString().slice(11, 23); }

function isReadable(p, n) {
    if (!p || p.isNull()) return false;
    try { p.readByteArray(n || 8); return true; } catch (e) { return false; }
}

// utf16-le encode(纯 ASCII marker 也要扫,因为 Qt UI 用 utf16)
function encodeUtf16le(str) {
    const out = new Uint8Array(str.length * 2);
    for (let i = 0; i < str.length; i++) {
        const c = str.charCodeAt(i);
        out[i * 2] = c & 0xff;
        out[i * 2 + 1] = (c >> 8) & 0xff;
    }
    return out;
}

// utf8 encode(LWP 协议是 utf8 文本)
function encodeUtf8(str) {
    if (typeof TextEncoder !== 'undefined') return new TextEncoder().encode(str);
    // fallback for ASCII-only marker
    const out = new Uint8Array(str.length);
    for (let i = 0; i < str.length; i++) out[i] = str.charCodeAt(i) & 0xff;
    return out;
}

function bytesToHexPattern(u8) {
    let s = '';
    for (let i = 0; i < u8.length; i++) {
        if (i > 0) s += ' ';
        s += u8[i].toString(16).padStart(2, '0');
    }
    return s;
}

function bytesToHexStr(u8, max) {
    max = max || u8.length;
    let s = '';
    for (let i = 0; i < Math.min(max, u8.length); i++) {
        s += u8[i].toString(16).padStart(2, '0');
    }
    return s;
}

function bytesToAscii(u8, max) {
    max = max || u8.length;
    let s = '';
    for (let i = 0; i < Math.min(max, u8.length); i++) {
        const c = u8[i];
        if (c >= 0x20 && c < 0x7f) s += String.fromCharCode(c);
        else if (c === 0x0a) s += '\\n';
        else if (c === 0x0d) s += '\\r';
        else s += '.';
    }
    return s;
}

function getModulesMap() {
    const out = [];
    for (const name of TRACKED_MODULES) {
        const m = Process.findModuleByName(name);
        if (m) {
            // 枚举 sections 用于更细分类(heap vs .data vs .rdata vs .text)
            // Frida 没有直接 sections API,用 enumerateRanges 间接代替
            const ranges = [];
            try {
                const allRanges = Process.enumerateRanges('---');
                for (const r of allRanges) {
                    if (r.base.compare(m.base) >= 0 && r.base.compare(m.base.add(m.size)) < 0) {
                        ranges.push({ base: r.base, size: r.size, prot: r.protection });
                    }
                }
            } catch (e) {}
            out.push({ name: m.name, base: m.base, size: m.size, ranges });
        }
    }
    return out;
}

function classifyAddr(addr, modulesMap) {
    if (!addr || addr.isNull()) return { kind: 'null' };
    for (const m of modulesMap) {
        if (addr.compare(m.base) >= 0 && addr.compare(m.base.add(m.size)) < 0) {
            const rva = addr.sub(m.base);
            // 看落在该模块的哪个 prot 子区
            let subProt = '?';
            for (const r of m.ranges) {
                if (addr.compare(r.base) >= 0 && addr.compare(r.base.add(r.size)) < 0) {
                    subProt = r.prot;
                    break;
                }
            }
            return { kind: 'module', mod: m.name, rva, prot: subProt };
        }
    }
    // 不在任何已知模块,看 protection
    try {
        const r = Process.getRangeByAddress(addr);
        return { kind: 'range', prot: r.protection, file: r.file ? r.file.path : null, base: r.base, size: r.size };
    } catch (e) {
        return { kind: 'unknown' };
    }
}

function describeClassify(c) {
    if (c.kind === 'module') return `${c.mod}+0x${c.rva.toString(16)} [${c.prot}]`;
    if (c.kind === 'range') {
        const file = c.file ? ` file=${c.file.split(/[\\\/]/).pop()}` : '';
        return `range[${c.prot}] base=${c.base}${file}`;
    }
    return c.kind;
}

console.log('======================================================');
console.log(' Qianniu Marker Scan Probe v19');
console.log(`  pid=${Process.id}  Frida=${Frida.version}  BUILD=${BUILD}`);
console.log(`  hooks=0  (pure read-only memory scan)`);
console.log('======================================================');

// 启动时打印模块布局,辅助理解后续分类输出
const modulesMap = getModulesMap();
console.log(`[+] tracking ${modulesMap.length} modules:`);
for (const m of modulesMap) {
    console.log(`    ${m.name.padEnd(24)}  ${m.base}  size=0x${m.size.toString(16)}  ranges=${m.ranges.length}`);
}

// 计算 RW 范围总量
function enumerateScanRanges(scope) {
    // scope: 'all' | 'heap-only' | 'modules-only'
    const all = Process.enumerateRanges('rw-');
    if (scope === 'all') return all;
    const out = [];
    for (const r of all) {
        const inMod = modulesMap.some(m =>
            r.base.compare(m.base) >= 0 && r.base.compare(m.base.add(m.size)) < 0
        );
        if (scope === 'modules-only' && inMod) out.push(r);
        if (scope === 'heap-only' && !inMod) out.push(r);
    }
    return out;
}

function scanRange(range, pattern, label) {
    try {
        return Memory.scanSync(range.base, range.size, pattern).map(h => ({
            addr: h.address, size: h.size, marker: label, range
        }));
    } catch (e) {
        return [];
    }
}

function dumpContext(addr, before, after) {
    const start = addr.sub(before);
    if (!isReadable(start, before + after)) {
        // 单方向尝试
        const d1 = isReadable(addr, after) ? addr.readByteArray(after) : null;
        return d1 ? { pre: null, hit: new Uint8Array(d1) } : null;
    }
    const buf = new Uint8Array(start.readByteArray(before + after));
    return { pre: buf.slice(0, before), hit: buf.slice(before) };
}

function scanForMarker(marker, opts) {
    opts = opts || {};
    const scope = opts.scope || 'all';
    // 增大 context 视野:LWP 协议帧通常 1~3KB,要看到 receiver_nick / sender_nick / @cntaobao 这些
    // ACCS 字段必须看到 marker 前后各 ~512 字节左右
    const before = opts.contextBefore || 256;
    const after = opts.contextAfter || 1024;
    const quiet = opts.quiet || false;

    const utf8Bytes = encodeUtf8(marker);
    const utf16Bytes = encodeUtf16le(marker);
    const pUtf8 = bytesToHexPattern(utf8Bytes);
    const pUtf16 = bytesToHexPattern(utf16Bytes);

    const t0 = Date.now();
    const ranges = enumerateScanRanges(scope);
    if (!quiet) console.log(`\n[${ts()}] [SCAN START] marker="${marker}" scope=${scope} ranges=${ranges.length} totalBytes=${ranges.reduce((s, r) => s + r.size, 0)}`);

    const hits = [];
    let scanned = 0;
    for (const r of ranges) {
        scanned++;
        if (!quiet && scanned % 200 === 0) {
            console.log(`  [${ts()}] progress ${scanned}/${ranges.length}  hits=${hits.length}`);
        }
        for (const x of scanRange(r, pUtf8, 'utf8')) hits.push(x);
        for (const x of scanRange(r, pUtf16, 'utf16le')) hits.push(x);
    }
    const dt = Date.now() - t0;

    if (!quiet) console.log(`\n[${ts()}] [SCAN DONE] hits=${hits.length}  duration=${dt}ms`);

    // 输出每个 hit
    const result = [];
    for (let i = 0; i < hits.length; i++) {
        const h = hits[i];
        const cls = classifyAddr(h.addr, modulesMap);
        const desc = describeClassify(cls);
        console.log(`\n[HIT #${i + 1}] [${h.marker}] @ ${h.addr}  ${desc}`);

        const ctx = dumpContext(h.addr, before, after);
        if (ctx) {
            if (ctx.pre) {
                console.log(`  pre  hex: ${bytesToHexStr(ctx.pre, 64)}`);
                console.log(`  pre  asc: ${bytesToAscii(ctx.pre, 64)}`);
            }
            console.log(`  HIT  hex: ${bytesToHexStr(ctx.hit, after)}`);
            console.log(`  HIT  asc: ${bytesToAscii(ctx.hit, after)}`);
        } else {
            console.log(`  (context unreadable)`);
        }

        // 看 hit 周围有没有 LWP / receiver_nick / sender_nick / @cntaobao 等已知 ACCS 字段
        const flags = [];
        if (ctx && ctx.hit) {
            const all = ctx.hit;
            const preAsc = ctx.pre ? bytesToAscii(ctx.pre, ctx.pre.length) : '';
            const ascAll = preAsc + bytesToAscii(all, all.length);
            const probes = [
                'LWP', 'receiver_nick', 'sender_nick', '@cntaobao', '@cntalk',
                'mid:', 'len:', 'dt:', '/r/', 'AIMMsg', 'syncTime', 'sendTime',
                'cid', 'localid', 'serviceId', 'MessageSend', 'MessageStatus',
            ];
            for (const p of probes) {
                if (ascAll.indexOf(p) !== -1) flags.push(p);
            }
            if (flags.length) console.log(`  ★ ACCS-FIELDS-NEAR: ${flags.join(', ')}`);
        }

        result.push({
            idx: i + 1, addr: h.addr.toString(), marker: h.marker,
            classify: desc,
            pre_hex: ctx && ctx.pre ? bytesToHexStr(ctx.pre, ctx.pre.length) : null,
            pre_asc: ctx && ctx.pre ? bytesToAscii(ctx.pre, ctx.pre.length) : null,
            hit_hex: ctx && ctx.hit ? bytesToHexStr(ctx.hit, ctx.hit.length) : null,
            hit_asc: ctx && ctx.hit ? bytesToAscii(ctx.hit, ctx.hit.length) : null,
            accs_fields_near: flags,
        });
    }

    if (hits.length === 0) {
        console.log(`\n[!] 0 hit。可能原因:`);
        console.log(`    1. marker 没真的发出来 / 还没收到`);
        console.log(`    2. 消息体被压缩(gzip 之类),明文未落 RW 内存`);
        console.log(`    3. PID 错了(看下 pid 是不是真的 IM 业务进程,有 aim.dll)`);
        console.log(`    4. marker 在 scan 之前就被释放/覆盖了 → 试 scope:'all' 之前先发消息`);
    }

    return result;
}

// Frida 在 Python ↔ JS 之间做命名转换:Python `api.scan_heap()` 转 JS `rpc.exports.scanHeap`
// 所以主名字用 camelCase。同时挂 snake_case 别名,方便手工 frida REPL 直接调
// `rpc.exports.scan_heap(...)` 也能命中
const _api = {
    scan(marker) {
        return scanForMarker(marker, { scope: 'all' });
    },
    scanQuick(marker) {
        // 只扫已知模块附近的 RW(.data / 模块附属堆),省时间
        return scanForMarker(marker, { scope: 'modules-only' });
    },
    scanHeap(marker) {
        // 只扫主进程堆(模块外的 RW)— 入站消息明文最可能在这里
        return scanForMarker(marker, { scope: 'heap-only' });
    },
    rwSummary() {
        const all = enumerateScanRanges('all');
        const inMod = enumerateScanRanges('modules-only');
        const heap = enumerateScanRanges('heap-only');
        const sumAll = all.reduce((s, r) => s + r.size, 0);
        const sumMod = inMod.reduce((s, r) => s + r.size, 0);
        const sumHeap = heap.reduce((s, r) => s + r.size, 0);
        return {
            all: { ranges: all.length, bytes: sumAll, mb: (sumAll / 1024 / 1024).toFixed(1) },
            modules: { ranges: inMod.length, bytes: sumMod, mb: (sumMod / 1024 / 1024).toFixed(1) },
            heap: { ranges: heap.length, bytes: sumHeap, mb: (sumHeap / 1024 / 1024).toFixed(1) },
        };
    },
};
// 一次性 quiet scan(给 wrapper 循环模式用,不刷屏 console.log)
_api.scanHeapOnce = function(marker) {
    return scanForMarker(marker, { scope: 'heap-only', quiet: true });
};
_api.scanOnce = function(marker) {
    return scanForMarker(marker, { scope: 'all', quiet: true });
};

// snake_case 别名(REPL 手工调用兼容)
_api['scan_quick']      = _api.scanQuick;
_api['scan_heap']       = _api.scanHeap;
_api['rw_summary']      = _api.rwSummary;
_api['scan_heap_once']  = _api.scanHeapOnce;
_api['scan_once']       = _api.scanOnce;
rpc.exports = _api;
console.log(`\n[+] rpc.exports ready:`);
console.log(`    rpc.exports.scan(marker)        # 全 RW 扫描(慢,~30s)`);
console.log(`    rpc.exports.scan_quick(marker)  # 只扫模块附近(快,~5s)`);
console.log(`    rpc.exports.scan_heap(marker)   # 只扫主堆(中等,入站最可能在这)`);
console.log(`    rpc.exports.rw_summary()        # 看 RW 总量预估扫描时间`);

console.log('\n======================================================');
console.log('[*] 用法:');
console.log('    1. 客户/测试号给店铺发独特字符串,例如 "QNRECON-V19-MARKER-XYZ789"');
console.log('       (要求:>= 12 字符 + 全程不在你 UI 输入框出现过 + 含数字防 Qt 字典命中)');
console.log('    2. 等 3 秒(消息走完 decrypt → UI 渲染)');
console.log('    3. > rpc.exports.scan_heap("QNRECON-V19-MARKER-XYZ789")');
console.log('    4. 看 [HIT #N] 列表 — 每个落点的模块/prot/上下文');
console.log('    5. ★ ACCS-FIELDS-NEAR: 旁边有 LWP/receiver_nick 之类 = 入站缓冲实锤');
console.log('======================================================');
