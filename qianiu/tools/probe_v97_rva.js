/*
 * Qianniu 9.97 RVA Reverse Lookup
 * =================================
 * C++ mangled 导出名跨版本稳定。任意加载 libaccs.dll 的 PID 都能拿 9.97 RVA。
 *
 * 9.96 已知 RVA(对照基线):
 *   sendRequest        0x38a0
 *   registerPushCb     0x2750
 *   registerConnectCb  0x2af0
 *   bindApp            0x2b40
 *   bindUser           0x2e40
 *   init               0x1cc0
 *   getClient          0x2620
 *
 * 9.97 输出后,直接更新 production 探针 RVA 即可
 *
 * Hook 数 = 0,纯静态读 PE 导出表
 */

'use strict';

// 9.96 RVA 对照基线
const KNOWN_996 = {
    sendRequest:        0x38a0,
    registerPushCb:     0x2750,
    registerConnectCb:  0x2af0,
    bindApp:            0x2b40,
    bindUser:           0x2e40,
    init:               0x1cc0,
    getClient:          0x2620,
};

// 关键字过滤(在 mangled name 中匹配)
const MATCH_KEYWORDS = [
    'sendRequest', 'registerPushCb', 'registerConnectCb',
    'bindApp', 'bindUser', 'init@ACCSClient', 'getClient@ACCSClient',
    'unbindApp', 'unbindUser', 'unregister',
];

// wtnet 关键导出(9.96)
const KNOWN_WTNET = {
    NAL_init_Tnet:                          0x12f8,
    NAL_session_Create:                     0x1398,
    NAL_session_SendFrame:                  0x1113,
    NAL_session_SendData:                   0x12e9,
    NAL_session_SubmitRequest:              0x1bc7,
    NAL_set_slightssl_get_publicKey_cb:     0x1ccb,
};

console.log('======================================================');
console.log(' Qianniu 9.97 RVA Reverse Lookup');
console.log(`  pid=${Process.id}  hooks=0`);
console.log('======================================================');

function lookupModule(modName, knownRvas, keywords) {
    const m = Process.findModuleByName(modName);
    if (!m) {
        console.log(`\n[!] ${modName} not loaded`);
        return null;
    }
    console.log(`\n========== ${modName} ==========`);
    console.log(`[+] base=${m.base}  size=0x${m.size.toString(16)}`);

    let exports = [];
    try { exports = m.enumerateExports(); } catch (e) {
        console.log(`[!] enumerateExports failed: ${e}`);
        return null;
    }
    console.log(`[+] ${exports.length} exports`);

    // 1. 关键字匹配 — ACCSClient 类方法
    if (keywords && keywords.length > 0) {
        console.log(`\n  ★ keyword matches:`);
        const matched = [];
        for (const e of exports) {
            for (const kw of keywords) {
                if (e.name.indexOf(kw) !== -1) {
                    const rva = e.address.sub(m.base);
                    matched.push({ name: e.name, rva: rva, kw });
                    break;
                }
            }
        }
        for (const x of matched) {
            console.log(`    libaccs+0x${x.rva.toString(16).padStart(6, '0')}  [${x.kw}]  ${x.name}`);
        }
    }

    // 2. 已知 9.96 名字精确反查
    console.log(`\n  ★ 9.96 → 9.97 RVA 对照(精确名查找):`);
    const result = {};
    for (const [shortName, rva996] of Object.entries(knownRvas)) {
        // 在 exports 里找名字含 shortName 的(short name 是个 hint,实际 mangled 名字可能复杂)
        const candidates = exports.filter(e => e.name.indexOf(shortName) !== -1);
        if (candidates.length === 0) {
            console.log(`    ${shortName.padEnd(32)} 9.96=0x${rva996.toString(16)}  →  ❌ NOT FOUND in 9.97`);
            result[shortName] = { found: false, rva996 };
        } else if (candidates.length === 1) {
            const newRva = candidates[0].address.sub(m.base);
            const drift = newRva.toInt32() - rva996;
            const driftStr = drift === 0 ? 'IDENTICAL ✓' : `drift=${drift >= 0 ? '+' : ''}0x${drift.toString(16)}`;
            console.log(`    ${shortName.padEnd(32)} 9.96=0x${rva996.toString(16).padEnd(8)}  →  9.97=0x${newRva.toString(16).padEnd(8)}  (${driftStr})`);
            result[shortName] = { found: true, rva996, rva997: '0x' + newRva.toString(16), name: candidates[0].name };
        } else {
            console.log(`    ${shortName.padEnd(32)} 9.96=0x${rva996.toString(16)}  →  ⚠ ${candidates.length} matches:`);
            const choices = [];
            for (const c of candidates) {
                const newRva = c.address.sub(m.base);
                console.log(`        0x${newRva.toString(16)}  ${c.name}`);
                choices.push({ rva: '0x' + newRva.toString(16), name: c.name });
            }
            result[shortName] = { found: 'multiple', rva996, candidates: choices };
        }
    }
    return result;
}

const libaccsResult = lookupModule('libaccs.dll', KNOWN_996, MATCH_KEYWORDS);
const wtnetResult = lookupModule('wtnet.dll', KNOWN_WTNET, ['NAL_']);

console.log('\n========== summary ==========');
console.log('如果上面输出 ✓ 都是 IDENTICAL = 9.97 跟 9.96 RVA 完全兼容,可直接复用 9.96 探针');
console.log('如果有 drift,把新 RVA 替换到 probe_v40 / probe_accs_deep_v2 里即可');
console.log('如果有 NOT FOUND,该函数在 9.97 被去掉/重命名,需要 ghidra 进一步定位');

rpc.exports = {
    libaccs() { return libaccsResult; },
    wtnet() { return wtnetResult; },
};
