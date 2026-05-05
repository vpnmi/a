/*
 * Qianniu Dispatcher Endgame Probe v39
 * =====================================
 * Ghidra 反编译铁证:
 *   wtnet+0x1ca00 (LAB_1aeb,init 时 register 4 次) = generic event dispatcher
 *
 *   void FUN_18001ca00(session_ptr, a2, a3, a4, a5) {
 *       cb = (*((void**)(*session_ptr + 0x1a8)))[5];   // cb_table[5]
 *       if (cb) cb(*(void**)(*session_ptr+0x1a8), session_ptr[7], a2, a3, a4, a5);
 *   }
 *
 * 这是 wtnet 内部事件 dispatch table 的核心:
 *   session_ctx 在 *session_ptr,cb_table 在 session_ctx+0x1a8
 *   slot 5 指向上层(libaccs/aim)的 push handler
 *
 * v39:
 *   1. hook wtnet+0x1ca00
 *   2. 解 cb_table 8 个 slot,看它们指向哪个模块的哪个函数
 *   3. 三段打标看 recv 时 fire 频次
 *   4. 输出 cb_table[5] 真函数地址 = 入站咽喉真函数候选
 *
 * Hook 数 = 2(sanity + dispatcher)
 */

'use strict';

const BUILD = '2026-04-29_dispatcher_v39';

function ts() { return new Date().toISOString().slice(11, 23); }
function isReadable(p, n) { try { p.readByteArray(n || 8); return true; } catch (e) { return false; } }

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

console.log('======================================================');
console.log(' Qianniu Dispatcher Endgame Probe v39');
console.log(`  pid=${Process.id}  Frida=${Frida.version}  BUILD=${BUILD}`);
console.log('======================================================');

const modules = getModules();
const wtnet = Process.findModuleByName('wtnet.dll');
const libaccs = Process.findModuleByName('libaccs.dll');

const stats = {
    sendRequest: { count: 0 },
    dispatcher: { count: 0, samples: [], cbTables: {} },
};
const labelCounts = {};
let labelName = null;

if (libaccs) {
    try {
        Interceptor.attach(libaccs.base.add(0x38a0), {
            onEnter(args) {
                stats.sendRequest.count++;
                if (labelName) labelCounts[labelName].sendRequest = (labelCounts[labelName].sendRequest || 0) + 1;
            }
        });
        console.log(`[+] hook sendRequest @ libaccs+0x38a0`);
    } catch (e) { console.log(`[!] sendRequest hook failed: ${e}`); }
}

if (!wtnet) {
    console.log('[FATAL] wtnet.dll not loaded');
} else {
    try {
        Interceptor.attach(wtnet.base.add(0x1ca00), {
            onEnter(args) {
                const stat = stats.dispatcher;
                stat.count++;
                if (labelName) labelCounts[labelName].dispatcher = (labelCounts[labelName].dispatcher || 0) + 1;

                if (stat.samples.length >= 12) return;

                const sessPtr = args[0];   // longlong* param_1
                const a2 = args[1];        // undefined2
                const a3 = args[2];        // undefined1
                const a4 = args[3];        // undefined4
                const a5 = args[4];        // undefined8

                const sample = {
                    hit: stat.count, ts: ts(),
                    sess: sessPtr.toString(),
                    a2: a2.toString(), a3: a3.toString(), a4: a4.toString(), a5: a5.toString(),
                };

                // 解 session 内部
                if (sessPtr && !sessPtr.isNull() && isReadable(sessPtr, 16)) {
                    try {
                        const sessCtx = sessPtr.readPointer();   // *param_1
                        sample.sess_ctx = sessCtx.toString();

                        // sess[7] (param_1[7])
                        try {
                            const sess7 = sessPtr.add(7 * 8).readPointer();
                            sample.sess7 = sess7.toString();
                        } catch (e) {}

                        if (sessCtx && !sessCtx.isNull() && isReadable(sessCtx, 0x200)) {
                            const cbTablePtr = sessCtx.add(0x1a8).readPointer();
                            sample.cb_table_ptr = cbTablePtr.toString();

                            if (cbTablePtr && !cbTablePtr.isNull() && isReadable(cbTablePtr, 0x80)) {
                                // 读 cb_table 头 8 slot
                                const slots = [];
                                for (let i = 0; i < 8; i++) {
                                    let slot;
                                    try { slot = cbTablePtr.add(i * 8).readPointer(); }
                                    catch (e) { break; }
                                    const cls = classifyPtr(slot, modules);
                                    const clsStr = cls ? `${cls.mod}+0x${cls.rva.toString(16)}` : (slot.isNull() ? 'null' : (isReadable(slot, 1) ? 'heap?' : 'unreadable'));
                                    slots.push({ idx: i, ptr: slot.toString(), cls: clsStr });
                                }
                                sample.cb_table_slots = slots;

                                // 重点关注 slot 5(就是 dispatcher 真正调用的)
                                if (slots[5]) {
                                    const key = slots[5].ptr;
                                    if (!stat.cbTables[key]) {
                                        stat.cbTables[key] = { ptr: key, cls: slots[5].cls, count: 0, slots };
                                        console.log(`\n[★ NEW CB-SLOT-5] ${key} (${slots[5].cls})`);
                                        console.log(`  full cb_table:`);
                                        for (const s of slots) {
                                            console.log(`    [${s.idx}] ${s.ptr}  ${s.cls}`);
                                        }
                                    }
                                    stat.cbTables[key].count++;
                                }
                            }
                        }
                    } catch (e) {
                        sample.deref_err = e.message || String(e);
                    }
                }

                stat.samples.push(sample);

                // 前 4 次详细打印
                if (stat.count <= 4) {
                    console.log(`\n[dispatcher #${stat.count}] sess=${sessPtr}  a2=${a2}  a3=${a3}  a4=${a4}  a5=${a5}`);
                    if (sample.cb_table_ptr) console.log(`  sess_ctx=${sample.sess_ctx}  cb_table=${sample.cb_table_ptr}`);
                    if (sample.cb_table_slots) {
                        for (const s of sample.cb_table_slots) {
                            console.log(`    cb[${s.idx}] = ${s.ptr}  ${s.cls}${s.idx === 5 ? '  ★' : ''}`);
                        }
                    }
                }
            }
        });
        console.log(`[+] hook dispatcher @ wtnet+0x1ca00  ★★★ LAB_1aeb event dispatcher`);
    } catch (e) { console.log(`[!] dispatcher hook failed: ${e}`); }
}

rpc.exports = {
    label(name) { labelName = String(name); labelCounts[labelName] = {}; return { ok: true, name }; },
    unlabel() { const n = labelName; const c = labelCounts[n] || {}; labelName = null; return { name: n, counts: c }; },
    snapshot() {
        const cbTablesArr = Object.values(stats.dispatcher.cbTables).sort((a, b) => b.count - a.count);
        return {
            stats: {
                sendRequest: stats.sendRequest,
                dispatcher: { count: stats.dispatcher.count, samples_count: stats.dispatcher.samples.length },
            },
            labelCounts,
            cbTables: cbTablesArr,
        };
    },
    samples() { return stats.dispatcher.samples; },
};
console.log(`[+] rpc.exports ready`);
