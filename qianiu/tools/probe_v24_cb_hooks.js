/*
 * Qianniu CB-Hooks Probe v24
 * ===========================
 * 立足点:v23 在 PID 52116 上扫到 6 个堆上跨模块 fn-ptr,
 *   按 prologue 质量排序后的高分 candidates:
 *
 *     aim.dll+0x507408              (mov[rsp+x])  ★★★
 *     libaccs.dll+0x2ada0           (mov[rsp+x])  ★★★ 在 register API 区域附近
 *     MessageSDKModel.dll+0x5484e8  (push rXX)    ★★
 *
 * 这些是堆对象成员里的 cb 函数指针,典型 ACCS push 注册槽。
 * Target RVA 在所有 PID 一致(DLL 内偏移),所以不依赖具体堆地址。
 *
 * Hook 数 = 4 (sendRequest sanity + 3 heap candidate targets)
 * AlibabaProtect 安全线内
 *
 * 期望事件:
 *   - send-out 阶段: sendRequest fire ≥ 1 → PID 是真承载者
 *   - recv-in 阶段:  某个 candidate cb fire + a1 含 ACCS 字段 → ★★★ 入站咽喉
 */

'use strict';

const HOOK_TARGETS = [
    ['sendRequest',     'libaccs.dll',          0x38a0],   // sanity
    ['cb_aim_507408',   'aim.dll',              0x507408], // ★★★
    ['cb_accs_2ada0',   'libaccs.dll',          0x2ada0],  // ★★★
    ['cb_model_5484e8', 'MessageSDKModel.dll',  0x5484e8], // ★★
];

const BUILD = '2026-04-29_p0-cb-hooks_v24';
const PROBES = ['LWP', 'receiver_nick', 'sender_nick', '@cntaobao', '@cntalk',
                'mid:', '/r/', 'AIMMsg', 'serviceId', 'MessageSend', 'Typing', 'accs-impaas'];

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
console.log(' Qianniu CB-Hooks Probe v24');
console.log(`  pid=${Process.id}  Frida=${Frida.version}  BUILD=${BUILD}`);
console.log('======================================================');

const modules = getModules();
const hookStats = {};
const labelHookCounts = {};
let labelName = null;

for (const [name, modName, rva] of HOOK_TARGETS) {
    hookStats[name] = { count: 0, samples: [], accsHits: 0, mod: modName, rva: '0x' + rva.toString(16) };
}

function recordHit(name, args) {
    const stat = hookStats[name];
    stat.count++;
    if (labelName !== null) {
        labelHookCounts[labelName][name] = (labelHookCounts[labelName][name] || 0) + 1;
    }
    if (stat.samples.length >= 6) return;

    const sample = { hit: stat.count, ts: ts(), args: [] };
    for (let i = 0; i <= 4; i++) {
        const a = args[i];
        if (!a) continue;
        const ap = ptr(a.toString());
        const cls = classifyPtr(ap, modules);
        const clsStr = cls ? `${cls.mod}+0x${cls.rva.toString(16)}` : (isReadable(ap, 1) ? 'heap?' : 'unreadable');
        const argInfo = { idx: i, ptr: ap.toString(), cls: clsStr };

        const looksWorth = clsStr === 'heap?' || (cls && ['libaccs.dll', 'aim.dll', 'MessageSDKBiz.dll', 'MessageSDKModel.dll'].includes(cls.mod));
        if (looksWorth) {
            const d = dumpMem(ap, 512);
            if (d) {
                argInfo.asc = d.ascii.slice(0, 200);
                argInfo.hex = d.hex.slice(0, 256);
                argInfo.printable = d.printable;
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

for (const [name, modName, rva] of HOOK_TARGETS) {
    const mod = Process.findModuleByName(modName);
    if (!mod) {
        console.log(`[!] ${modName} not loaded — skip ${name}`);
        continue;
    }
    const addr = mod.base.add(rva);
    const prol = dumpMem(addr, 16);
    console.log(`[+] hook ${name.padEnd(20)} @ ${modName}+0x${rva.toString(16)}  prol=${prol ? prol.hex.slice(0, 32) : '?'}`);
    try {
        Interceptor.attach(addr, {
            onEnter(args) { recordHit(name, args); }
        });
    } catch (e) {
        console.log(`[!] hook ${name} failed: ${e.message || e}`);
    }
}

rpc.exports = {
    label(name) { labelName = String(name); labelHookCounts[labelName] = {}; return { ok: true, name }; },
    unlabel() {
        const n = labelName;
        const counts = labelHookCounts[n] || {};
        labelName = null;
        return { name: n, counts };
    },
    snapshot() { return { hookStats, labelHookCounts }; },
};

console.log('\n[+] hooks installed, waiting for wrapper coordination');
