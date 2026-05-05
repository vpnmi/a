/*
 * Qianniu Register-Hook Probe v22
 * ================================
 * 目标:在 register 类 API 调用时,抓上层传入的 cb 函数指针,自动挂二层 hook
 *
 * 立足点:
 *   v21 实证 libaccs+0x2b7c0 (storedAt 0x3d090 那个候选) 0 调用
 *   推断 = 真正的入站 cb 不存在 libaccs .data,而是上层 register 时传给 libaccs,
 *        libaccs 把它存在堆上动态对象里(不在 .data 段所以 v20 扫不到)
 *   策略 = hook register API,onEnter 时抓 cb arg
 *
 * 关键 trick:
 *   register 通常只在启动时调一次,attach 后基本不再 fire。
 *   但 ACCS 长连接断开后会重连,触发 re-register。
 *   → 让用户在探针 attach 后**断网 5 秒再连**,强制重连,抓 register 调用
 *
 * Hook 数:
 *   静态 = 2 (registerPushCb + registerConnectCb)
 *   动态 = ≤2 (从 args 抓到的 cb ptr)
 *   总 ≤ 4,在 AlibabaProtect 安全预算内
 */

'use strict';

const LIBACCS_RVA = {
    registerPushCb:    0x2750,
    registerConnectCb: 0x2af0,
};

const BUILD = '2026-04-29_p0-register_v22';
const MAX_DYNAMIC_CB_HOOKS = 2;
const ARG_DUMP_BYTES = 256;
const CB_DUMP_BYTES_PER_ARG = 512;
const MAX_CB_HIT_LOGGED = 8;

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
                         'MessageSDKModel.dll', 'AliWorkbench.exe', 'AliRender.exe',
                         'libcef.dll', 'syncsdkbiz.dll', 'AppBiz.dll']) {
        const m = Process.findModuleByName(name);
        if (m) out.push({ name: m.name, base: m.base, size: m.size });
    }
    return out;
}

function classifyPtr(p, modules) {
    if (!p || p.isNull()) return { kind: 'null' };
    for (const m of modules) {
        if (p.compare(m.base) >= 0 && p.compare(m.base.add(m.size)) < 0) {
            return { kind: 'module', mod: m.name, rva: p.sub(m.base) };
        }
    }
    if (!isReadable(p, 1)) return { kind: 'unreadable' };
    return { kind: 'heap?' };
}

// 复用 v20 的 prologue 启发式
function looksLikePrologue(u8) {
    if (!u8 || u8.length < 4) return false;
    const b0 = u8[0], b1 = u8[1], b2 = u8[2];
    if (b0 === 0x48 && b1 === 0x89 && (b2 === 0x5c || b2 === 0x6c || b2 === 0x74 || b2 === 0x7c)) return true;
    if (b0 === 0x48 && b1 === 0x83 && b2 === 0xec) return true;
    if (b0 === 0x4c && b1 === 0x89) return true;
    if (b0 === 0x44 && b1 === 0x89) return true;
    if (b0 === 0x40 && (b1 === 0x53 || b1 === 0x55 || b1 === 0x56 || b1 === 0x57)) return true;
    if (b0 === 0x41 && (b1 === 0x54 || b1 === 0x55 || b1 === 0x56 || b1 === 0x57)) return true;
    if (b0 === 0x53 || b0 === 0x55 || b0 === 0x56 || b0 === 0x57) return true;
    if (b0 === 0x48 && b1 === 0x8b && b2 === 0xc4) return true;
    if (b0 === 0x48 && b1 === 0x81 && b2 === 0xec) return true;
    if (b0 === 0xe9) return true;
    if (b0 === 0xff && b1 === 0x25) return true;
    return false;
}

console.log('======================================================');
console.log(' Qianniu Register-Hook Probe v22');
console.log(`  pid=${Process.id}  Frida=${Frida.version}  BUILD=${BUILD}`);
console.log('======================================================');

const libaccs = Process.findModuleByName('libaccs.dll');
if (!libaccs) {
    console.log('[FATAL] libaccs.dll not loaded');
} else {
    console.log(`[+] libaccs.dll @ ${libaccs.base}`);
    const modules = getModules();
    const codeMods = modules.filter(m => ['libaccs.dll', 'aim.dll', 'MessageSDKBiz.dll', 'MessageSDKModel.dll'].includes(m.name));
    console.log(`[+] cb-source candidates: ${codeMods.map(m => m.name).join(', ')}`);

    const registerCalls = [];        // register API 调用记录
    const dynamicCbHooks = new Map(); // cb_addr → hook handle
    const cbInvocations = new Map();  // cb_addr → { count, samples }

    function tryHookCallback(cbPtr, registeredVia, argIdx) {
        const key = cbPtr.toString();
        if (dynamicCbHooks.has(key)) return false;  // 已挂
        if (dynamicCbHooks.size >= MAX_DYNAMIC_CB_HOOKS) {
            console.log(`  [!] 达 ${MAX_DYNAMIC_CB_HOOKS} 个动态 hook 上限,跳过 ${cbPtr}`);
            return false;
        }
        // 验证 prologue
        let prologue;
        try { prologue = new Uint8Array(cbPtr.readByteArray(16)); } catch (e) {
            console.log(`  [!] cb ${cbPtr} 不可读,跳过`);
            return false;
        }
        if (!looksLikePrologue(prologue)) {
            console.log(`  [!] cb ${cbPtr} prologue 不像函数入口,跳过`);
            return false;
        }
        const cls = classifyPtr(cbPtr, modules);
        const clsStr = cls.kind === 'module' ? `${cls.mod}+0x${cls.rva.toString(16)}` : cls.kind;
        console.log(`  [+] auto-hook cb @ ${cbPtr} (${clsStr})  via ${registeredVia} arg${argIdx}`);

        try {
            const handle = Interceptor.attach(cbPtr, {
                onEnter(cbArgs) {
                    const t = ts();
                    let info = cbInvocations.get(key);
                    if (!info) {
                        info = { count: 0, samples: [], registeredVia, argIdx };
                        cbInvocations.set(key, info);
                    }
                    info.count++;
                    if (info.count > MAX_CB_HIT_LOGGED) return;

                    console.log(`\n[${t}] [★ CB-HIT  cb=${key} #${info.count}  via=${registeredVia}.arg${argIdx}]`);

                    // dump 头 4 个 args
                    const sample = { hit: info.count, ts: t, args: [] };
                    for (let i = 0; i <= 4; i++) {
                        const a = cbArgs[i];
                        if (!a) continue;
                        const ap = ptr(a.toString());
                        const acls = classifyPtr(ap, modules);
                        const aclsStr = acls.kind === 'module' ? `${acls.mod}+0x${acls.rva.toString(16)}` : acls.kind;
                        console.log(`  arg${i} = ${ap}  (${aclsStr})`);
                        let dump = null;
                        if (acls.kind === 'heap?' || acls.kind === 'module') {
                            const d = dumpMem(ap, CB_DUMP_BYTES_PER_ARG);
                            if (d) {
                                dump = { hex: d.hex.slice(0, 256), asc: d.ascii.slice(0, 128), printable: d.printable };
                                console.log(`    hex: ${dump.hex}${d.hex.length > 256 ? '...' : ''}`);
                                if (d.printable > 4) console.log(`    asc: ${dump.asc}`);
                                // ACCS 字段检测
                                const accs = ['LWP', 'receiver_nick', 'sender_nick', '@cntaobao', 'mid:', '/r/', 'AIMMsg'];
                                const flags = accs.filter(p => d.ascii.indexOf(p) !== -1);
                                if (flags.length > 0) console.log(`    ★★★ ACCS-FIELDS: ${flags.join(', ')}`);
                            }
                        }
                        sample.args.push({ idx: i, ptr: ap.toString(), cls: aclsStr, dump });
                    }
                    info.samples.push(sample);
                }
            });
            dynamicCbHooks.set(key, handle);
            return true;
        } catch (e) {
            console.log(`  [!] hook cb ${cbPtr} failed: ${e.message || e}`);
            return false;
        }
    }

    function attachRegister(name, rva) {
        const addr = libaccs.base.add(rva);
        const prol = dumpMem(addr, 16);
        console.log(`[+] hooking ${name} @ ${addr}  prologue=${prol ? prol.hex : '?'}`);

        Interceptor.attach(addr, {
            onEnter(args) {
                const t = ts();
                const callRec = { hit: registerCalls.length + 1, ts: t, name, args: [] };
                console.log(`\n[${t}] [REG-CALL ${name} #${callRec.hit}]`);

                for (let i = 0; i <= 5; i++) {
                    const a = args[i];
                    if (!a) continue;
                    const ap = ptr(a.toString());
                    const acls = classifyPtr(ap, modules);
                    const aclsStr = acls.kind === 'module' ? `${acls.mod}+0x${acls.rva.toString(16)}` : acls.kind;
                    console.log(`  arg${i} = ${ap}  (${aclsStr})`);
                    callRec.args.push({ idx: i, ptr: ap.toString(), cls: aclsStr });

                    // 看是不是函数指针 — 必须在 cb 模块代码段 + prologue 合规
                    if (acls.kind === 'module' && codeMods.some(m => m.name === acls.mod) && acls.rva.compare(0x1000) > 0) {
                        let prol;
                        try { prol = new Uint8Array(ap.readByteArray(16)); } catch (e) { prol = null; }
                        if (prol && looksLikePrologue(prol)) {
                            console.log(`    → looks like fn-ptr, prologue=${Array.from(prol).map(x=>x.toString(16).padStart(2,'0')).join('').slice(0,32)}`);
                            tryHookCallback(ap, name, i);
                        }
                    }
                }
                registerCalls.push(callRec);
            }
        });
    }

    attachRegister('registerPushCb', LIBACCS_RVA.registerPushCb);
    attachRegister('registerConnectCb', LIBACCS_RVA.registerConnectCb);

    rpc.exports = {
        snapshot() {
            const cbStats = [];
            for (const [k, v] of cbInvocations) {
                cbStats.push({ cb: k, count: v.count, registeredVia: v.registeredVia, argIdx: v.argIdx, sampleCount: v.samples.length });
            }
            return {
                registerCalls: registerCalls.length,
                registerCallList: registerCalls.slice(-10),
                dynamicHooksInstalled: dynamicCbHooks.size,
                cbInvocations: cbStats,
            };
        },
        cbSamples(cbAddr) {
            const info = cbInvocations.get(cbAddr);
            if (!info) return null;
            return { count: info.count, samples: info.samples };
        },
    };
    console.log(`\n[+] rpc.exports: snapshot() / cbSamples(cbAddr)`);

    setInterval(() => {
        console.log(`\n[stat ${ts()}] register-calls=${registerCalls.length}  dynamic-hooks=${dynamicCbHooks.size}  cb-invocations=${[...cbInvocations.values()].reduce((s,v)=>s+v.count,0)}`);
    }, 15000);

    console.log('\n======================================================');
    console.log('[*] 监视开始。预期事件链:');
    console.log('    1. 用户断网 → ACCS 长连接断开 → 千牛重连');
    console.log('    2. [REG-CALL registerPushCb] / [REG-CALL registerConnectCb] fire');
    console.log('    3. 探针自动从 args 抓出 cb 函数指针 → 二层 hook');
    console.log('    4. 用户网络恢复 + 收一条客户消息');
    console.log('    5. [★ CB-HIT cb=...] fire → dump 入站消息缓冲');
    console.log('    6. 内容里看到 LWP / @cntaobao 等 → ★★★ 入站咽喉实锤');
    console.log('======================================================');
}
