/*
 * Qianniu Static Export/Symbol Scan v28
 * ======================================
 * 该早做没做:用 Frida 内置 Module.enumerateExports / enumerateSymbols
 * 列三个核心 DLL 的全部导出 + 符号,过滤含消息处理关键字的名字。
 *
 * Hook 数 = 0,纯静态读 PE,绝对安全
 *
 * 关键字过滤(消息处理路径常见命名):
 *   recv, receive, push, on*, handle, dispatch, message, msg,
 *   notify, callback, cb, accept, listen, incoming
 *
 * 排除噪声:
 *   alloc, init, ctor, dtor, deleter, hash, str*, qt_*, std_*
 */

'use strict';

const TARGET_MODULES = ['aim.dll', 'libaccs.dll', 'MessageSDKBiz.dll', 'MessageSDKModel.dll', 'wtnet.dll', 'syncsdkbiz.dll'];

// 优先级关键字(分级评分)
const KW_HIGH = ['onreceiv', 'onpush', 'onmessage', 'onmsg', 'oncallback',
                 'pushreceive', 'messagereceive', 'recvmsg', 'recvmessage',
                 'handlepush', 'handlemessage', 'dispatchmessage', 'dispatchpush',
                 'onaccept', 'onincoming'];
const KW_MED  = ['recv', 'receive', 'push', 'callback', 'handle', 'dispatch',
                 'notify', 'incoming', 'accept', 'listen', 'message', 'msg',
                 'oninvok', 'onserv', 'onlogin', 'onclose', 'onerror'];
const KW_LOW  = ['on', 'cb', '_cb', 'event', 'observer', 'listener'];

// 噪声排除
const KW_EXCLUDE = ['alloc', 'init', 'ctor', 'dtor', 'deleter', 'destructor',
                    'destroy', 'create', 'hash', 'qstring', 'qbytearray',
                    'qmap', 'qhash', 'qlist', 'std_', 'std::', '__cxx',
                    'qmetaobject', 'crc32', 'crc16', 'sha1', 'sha256', 'md5',
                    'getter', 'setter', 'tostring', 'fromstring',
                    'serializ', 'deserializ', 'protobuf'];

function classifyName(name) {
    const lower = name.toLowerCase();
    for (const kw of KW_EXCLUDE) {
        if (lower.indexOf(kw) !== -1) return null;  // 噪声,跳
    }
    for (const kw of KW_HIGH) {
        if (lower.indexOf(kw) !== -1) return { score: 3, kw, tier: 'HIGH' };
    }
    for (const kw of KW_MED) {
        if (lower.indexOf(kw) !== -1) return { score: 2, kw, tier: 'MED' };
    }
    for (const kw of KW_LOW) {
        if (lower.indexOf(kw) !== -1) return { score: 1, kw, tier: 'LOW' };
    }
    return null;
}

console.log('======================================================');
console.log(' Qianniu Static Export/Symbol Scan v28');
console.log(`  pid=${Process.id}  Frida=${Frida.version}`);
console.log(`  hooks=0  (pure static PE read)`);
console.log('======================================================');

const allCandidates = {};

for (const modName of TARGET_MODULES) {
    const mod = Process.findModuleByName(modName);
    if (!mod) {
        console.log(`\n[!] ${modName} not loaded`);
        continue;
    }
    console.log(`\n========== ${modName} ==========`);
    console.log(`[+] base=${mod.base} size=0x${mod.size.toString(16)}`);

    // 1. enumerateExports — 标准 PE 导出表
    let exports = [];
    try { exports = mod.enumerateExports(); } catch (e) {
        console.log(`[!] enumerateExports failed: ${e}`);
    }
    console.log(`[+] exports: ${exports.length}`);

    // 2. enumerateSymbols — 包含未导出但有调试信息的符号(release build 通常空)
    let symbols = [];
    try { symbols = mod.enumerateSymbols(); } catch (e) {
        console.log(`[!] enumerateSymbols failed: ${e}`);
    }
    console.log(`[+] symbols: ${symbols.length}`);

    // 合并(symbols 通常包含 exports,去重)
    const seen = new Set();
    const all = [];
    for (const e of exports) {
        if (seen.has(e.address.toString())) continue;
        seen.add(e.address.toString());
        all.push({ name: e.name, addr: e.address, src: 'export', type: e.type });
    }
    for (const s of symbols) {
        if (seen.has(s.address.toString())) continue;
        seen.add(s.address.toString());
        all.push({ name: s.name, addr: s.address, src: 'symbol', type: s.type });
    }

    // 过滤 + 评分
    const candidates = [];
    for (const item of all) {
        if (!item.name) continue;
        const cls = classifyName(item.name);
        if (!cls) continue;
        const rva = item.addr.sub(mod.base);
        candidates.push({
            name: item.name,
            addr: item.addr.toString(),
            rva: '0x' + rva.toString(16),
            src: item.src,
            type: item.type,
            tier: cls.tier,
            score: cls.score,
            kw: cls.kw,
        });
    }

    candidates.sort((a, b) => b.score - a.score || a.rva.localeCompare(b.rva));
    console.log(`[+] candidates after filter: ${candidates.length}`);

    // 输出 HIGH + MED 评级
    const high = candidates.filter(c => c.tier === 'HIGH');
    const med = candidates.filter(c => c.tier === 'MED');
    const low = candidates.filter(c => c.tier === 'LOW');
    console.log(`    HIGH: ${high.length}  MED: ${med.length}  LOW: ${low.length}`);

    if (high.length > 0) {
        console.log(`\n  ★★★ HIGH 评级候选 (${high.length}):`);
        for (const c of high.slice(0, 30)) {
            console.log(`    [${c.kw.padEnd(12)}] ${modName}+${c.rva.padEnd(10)} ${c.src.padEnd(7)} ${c.type.padEnd(10)} ${c.name}`);
        }
    }
    if (med.length > 0) {
        console.log(`\n  ★★ MED 评级候选(只列前 30):`);
        for (const c of med.slice(0, 30)) {
            console.log(`    [${c.kw.padEnd(12)}] ${modName}+${c.rva.padEnd(10)} ${c.src.padEnd(7)} ${c.type.padEnd(10)} ${c.name}`);
        }
    }

    allCandidates[modName] = { high, med, low, totalExports: exports.length, totalSymbols: symbols.length };
}

rpc.exports = {
    candidates() { return allCandidates; },
    high() {
        const r = [];
        for (const [mod, info] of Object.entries(allCandidates)) {
            for (const c of info.high) r.push({ ...c, mod });
        }
        return r;
    },
    med() {
        const r = [];
        for (const [mod, info] of Object.entries(allCandidates)) {
            for (const c of info.med) r.push({ ...c, mod });
        }
        return r;
    },
};
console.log(`\n[+] rpc.exports: candidates() / high() / med()`);
console.log(`[+] 静态扫描完毕,等 wrapper 拉数据`);
