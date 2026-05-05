/*
 * Qianniu v15 — Fix arg scan + NALSession callback discovery
 * ============================================================
 * v14 实证:
 *   - SendFrame fire 28 次,Ping 5 次 — 全是出站
 *   - 客户消息时无 NAL fire — recv 通过 Create 时注册的 callback,绕开 NAL exports
 *   - LWP-found-in-arg 0 次 — bug:args[4]=0x7ffa000000f3 被 < 0x10000 误过滤
 *
 * v15 修复 + 三路扫荡:
 *   1. 修 LWP arg 探测 bug(不再 skip based on low bits)
 *   2. hook NAL_session_SendFrame 深 probe args 0..7,大 dump 找 LWP 明文
 *   3. hook NAL_session_Create — 抓未来 session 创建时的 recv callback
 *   4. 从 v14 已知 NALSession ptr 0x2368474d290 (可能变化但相同槽位)
 *      扫这个对象 0x4000 字节,找指向 aim.dll/libaccs.dll/MessageSDKBiz.dll 的函数指针
 *      → 这些是 recv callback 候选,挂上看哪个 fire
 */

'use strict';

function ts() { return new Date().toISOString().slice(11, 23); }

const wtnet = Process.findModuleByName('wtnet.dll');
const libaccs = Process.findModuleByName('libaccs.dll');

console.log('======================================================');
console.log(' Qianniu v15 — NALSession callback discovery');
console.log(`  pid=${Process.id}  Frida=${Frida.version}`);
console.log('======================================================');

if (!wtnet) { console.log('[FATAL] wtnet.dll not loaded'); }
else {
    console.log(`[+] wtnet.dll @ ${wtnet.base}`);

    // 用户模块代码段
    const userMods = [];
    for (const name of ['aim.dll', 'libaccs.dll', 'MessageSDKBiz.dll', 'MessageSDKModel.dll',
                         'qnbiz.dll', 'qnmodel.dll', 'AppBiz.dll', 'syncsdkbiz.dll']) {
        const m = Process.findModuleByName(name);
        if (m) userMods.push(m);
    }
    function whichModule(p) {
        if (!p || p.isNull()) return null;
        for (const m of userMods) {
            if (p.compare(m.base) >= 0 && p.compare(m.base.add(m.size)) < 0) return m;
        }
        return null;
    }

    // 尝试当指针读 N 字节,找 LWP
    function tryDumpLWP(p, tag, argIdx) {
        if (!p) return false;
        // 不再用 toUInt32 < 0x10000 过滤 — 直接 try readByteArray
        let bytes = null;
        for (const sz of [4096, 1024, 256]) {
            try { bytes = p.readByteArray(sz); break; }
            catch (e) { continue; }
        }
        if (!bytes) return false;
        const u8 = new Uint8Array(bytes);
        let asc = '';
        for (let i = 0; i < u8.length; i++) {
            const b = u8[i];
            asc += (b >= 0x20 && b < 0x7f) ? String.fromCharCode(b) : '.';
        }
        const lwpIdx = asc.indexOf('LWP ');
        if (lwpIdx === -1) return false;
        const head = asc.slice(lwpIdx, lwpIdx + 200).split('\x00')[0];
        console.log(`\n[${ts()}] [${tag}] LWP @ a${argIdx}+${lwpIdx} (probed ${u8.length}B):`);
        console.log(`    head: ${head.slice(0, 200)}`);
        if (asc.length > lwpIdx + 200) {
            console.log(`    body: ${asc.slice(lwpIdx + 200, Math.min(asc.length, lwpIdx + 800))}`);
        }
        return true;
    }

    // ===== 1. NAL_session_SendFrame 深 probe =====
    let nalSession = null;  // 抓到的 session ptr
    const sendFrameAddr = wtnet.findExportByName('NAL_session_SendFrame');
    if (sendFrameAddr) {
        let cnt = 0;
        Interceptor.attach(sendFrameAddr, {
            onEnter(args) {
                cnt++;
                // arg0 = session ptr
                if (!nalSession || nalSession.isNull()) {
                    nalSession = args[0];
                    console.log(`[+] captured NALSession ptr: ${nalSession}`);
                }
                if (cnt > 8) return;  // 只详细 dump 前 8 次
                console.log(`\n[${ts()}] [SendFrame #${cnt}] args:`);
                for (let i = 0; i < 8; i++) {
                    const a = args[i];
                    console.log(`    a${i} = ${a}`);
                }
                // 试每个 arg 当指针扫 LWP
                for (let i = 0; i < 8; i++) {
                    tryDumpLWP(args[i], `SendFrame#${cnt}`, i);
                }
            }
        });
        console.log(`[+] hooked NAL_session_SendFrame`);
    }

    // 也 hook SendData / SendHead / SendBioPing / SubmitRequest
    for (const nm of ['NAL_session_SendData', 'NAL_session_SendHead',
                       'NAL_session_SendBioPing', 'NAL_session_SubmitRequest']) {
        const a = wtnet.findExportByName(nm);
        if (!a) continue;
        let c = 0;
        Interceptor.attach(a, {
            onEnter(args) {
                c++;
                if (c > 4) return;
                console.log(`\n[${ts()}] [${nm} #${c}] args: a0=${args[0]} a1=${args[1]} a2=${args[2]} a3=${args[3]} a4=${args[4]}`);
                for (let i = 0; i < 8; i++) tryDumpLWP(args[i], `${nm}#${c}`, i);
            }
        });
    }
    console.log('[+] hooked Send variants\n');

    // ===== 2. NAL_session_Create — 抓未来 session 注册的 callback =====
    const createAddr = wtnet.findExportByName('NAL_session_Create');
    if (createAddr) {
        Interceptor.attach(createAddr, {
            onEnter(args) {
                console.log(`\n[${ts()}] [NAL_session_Create] args: a0=${args[0]} a1=${args[1]} a2=${args[2]} a3=${args[3]} a4=${args[4]} a5=${args[5]} a6=${args[6]} a7=${args[7]}`);
                // 检查每个 arg 是否是函数指针(指向 user 模块代码)
                for (let i = 0; i < 8; i++) {
                    const a = args[i];
                    const owner = whichModule(a);
                    if (!owner) continue;
                    console.log(`    a${i} → ${owner.name}+0x${a.sub(owner.base).toString(16)}  (CALLBACK CANDIDATE)`);
                    // 立刻 hook
                    try {
                        const tag = `CB:${owner.name}+0x${a.sub(owner.base).toString(16)}`;
                        Interceptor.attach(a, {
                            onEnter(cbArgs) {
                                console.log(`\n[${ts()}] [REAL-CB ${tag}]`);
                                console.log(`    this=${cbArgs[0]} a1=${cbArgs[1]} a2=${cbArgs[2]} a3=${cbArgs[3]}`);
                                for (let j = 0; j < 5; j++) tryDumpLWP(cbArgs[j], tag, j);
                            }
                        });
                        console.log(`    [HOOKED] ${tag}`);
                    } catch (e) { console.log(`    [hook fail] ${e.message || e}`);}
                }
            }
        });
        console.log('[+] hooked NAL_session_Create');
    }

    // ===== 3. 扫已知 NALSession 对象内部 =====
    // 等 5 秒拿到 session ptr,然后扫
    setTimeout(() => {
        if (!nalSession || nalSession.isNull()) {
            // 强制等到一次 SendFrame 触发后 nalSession 被设置
            console.log('\n[!] no NALSession ptr captured yet (no SendFrame fire). Waiting more...');
            return;
        }
        console.log(`\n[+] scanning NALSession @ ${nalSession} (0x4000 bytes) for callback ptrs...`);
        const candidates = [];
        for (let off = 0; off < 0x4000; off += 8) {
            let p;
            try { p = nalSession.add(off).readPointer(); }
            catch (e) { break; }
            if (!p || p.isNull()) continue;
            const owner = whichModule(p);
            if (!owner) continue;
            candidates.push({ off, ptr: p, mod: owner.name });
        }
        console.log(`[+] L1 cross-module ptrs in NALSession: ${candidates.length}`);
        // 按模块分组
        const byMod = {};
        for (const c of candidates) byMod[c.mod] = (byMod[c.mod] || 0) + 1;
        console.log(`    distribution: ${JSON.stringify(byMod)}`);
        for (const c of candidates.slice(0, 25)) {
            console.log(`    @+0x${c.off.toString(16).padStart(4,'0')}  ${c.ptr}  (${c.mod}+0x${c.ptr.sub(Process.findModuleByName(c.mod).base).toString(16)})`);
        }

        // 优先级:libaccs > aim > MessageSDKBiz
        candidates.sort((a, b) => {
            const score = (m) => {
                if (m === 'libaccs.dll') return 0;
                if (m === 'aim.dll') return 1;
                if (m === 'MessageSDKBiz.dll') return 2;
                return 9;
            };
            return score(a.mod) - score(b.mod);
        });

        // 去重 + hook 前 8 个
        const seen = new Set();
        let cbHookCount = 0;
        for (const c of candidates) {
            if (cbHookCount >= 8) break;
            const k = c.ptr.toString();
            if (seen.has(k)) continue;
            seen.add(k);
            const modBase = Process.findModuleByName(c.mod).base;
            const rva = c.ptr.sub(modBase);
            const tag = `CB:${c.mod}+0x${rva.toString(16)}@sess+0x${c.off.toString(16)}`;
            try {
                Interceptor.attach(c.ptr, {
                    onEnter(args) {
                        const t = ts();
                        console.log(`\n[${t}] [SESS-CB ${tag}]`);
                        console.log(`    this=${args[0]} a1=${args[1]} a2=${args[2]} a3=${args[3]}`);
                        for (let j = 0; j < 5; j++) tryDumpLWP(args[j], tag, j);
                    }
                });
                cbHookCount++;
                console.log(`    [HOOKED] ${tag}`);
            } catch (e) {
                console.log(`    [HOOK FAIL] ${tag}: ${e.message || e}`);
            }
        }
        console.log(`[+] session-callback hooks: ${cbHookCount}\n`);
    }, 8000);

    // ===== 4. 保留 sendRequest =====
    if (libaccs) {
        let n = 0;
        for (const e of libaccs.enumerateExports()) {
            if (e.name.includes('sendRequest')) {
                Interceptor.attach(e.address, {
                    onEnter(args) {
                        n++;
                        const reqPtr = args[1];
                        if (!reqPtr || reqPtr.isNull()) return;
                        try {
                            const fieldPtr = reqPtr.add(8).readPointer();
                            if (fieldPtr.isNull()) return;
                            const buf = fieldPtr.readByteArray(384);
                            const u8 = new Uint8Array(buf);
                            let asc = '';
                            for (let i = 0; i < u8.length; i++) {
                                const b = u8[i];
                                asc += (b >= 0x20 && b < 0x7f) ? String.fromCharCode(b) : '.';
                            }
                            const lwpIdx = asc.indexOf('LWP ');
                            if (lwpIdx === -1) return;
                            const head = asc.slice(lwpIdx, lwpIdx + 200).split('.')[0];
                            console.log(`[${ts()}] [APP-SEND #${n}] ${head}`);
                        } catch (e) {}
                    }
                });
                break;
            }
        }
    }

    setInterval(() => {
        console.log(`[stat ${ts()}] (heartbeat — see [SendFrame #N] / [REAL-CB ...] / [SESS-CB ...] / LWP @ a* events)`);
    }, 30000);

    console.log('======================================================');
    console.log('[*] 静止 10 秒后会自动扫 NALSession 内存找 callback');
    console.log('[*] 然后:');
    console.log('[*]   1. 店铺发 "测试abc" — 看 [SendFrame #N] args 哪个是 LWP buffer');
    console.log('[*]   2. ★ 手机发 "收到吗" — 看 [SESS-CB ...] 是否 fire');
    console.log('======================================================');
}
