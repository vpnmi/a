/*
 * Qianniu v16 — Hook the constant a7 callback + dump SendFrame buffers
 * =====================================================================
 * v15 实证:
 *   - SendFrame 每次 a7 = 0x7ffa92815f2c (libaccs+0x5f2c) - 常量 callback!
 *   - a5 = heap 指针,但 tryDumpLWP 没找到 LWP
 *     → 可能有 HTTP/2 帧头/包装在前,plaintext LWP 在更深 offset
 *   - v15 setTimeout 扫描 bug:在 nalSession 捕获前就 fired 退出
 *
 * v16 修复 + 三路:
 *   1. NALSession 扫描移到首次 SendFrame onEnter(确保有 ptr)
 *   2. SendFrame onEnter:对 a4/a5/a6 做完整 hex+ascii dump(不只搜 LWP)
 *      - 看实际 buffer 长什么样
 *   3. ★ hook libaccs+0x5f2c (a7 常量 callback)
 *      - 这个回调 fire 的时机会告诉我们它是 send-complete 还是 recv-data
 */

'use strict';

function ts() { return new Date().toISOString().slice(11, 23); }

const wtnet = Process.findModuleByName('wtnet.dll');
const libaccs = Process.findModuleByName('libaccs.dll');

console.log('======================================================');
console.log(' Qianniu v16 — Hook a7 callback + dump SendFrame bufs');
console.log(`  pid=${Process.id}  Frida=${Frida.version}`);
console.log('======================================================');

if (!wtnet || !libaccs) {
    console.log('[FATAL] wtnet or libaccs not loaded');
} else {
    console.log(`[+] wtnet.dll @ ${wtnet.base}`);
    console.log(`[+] libaccs.dll @ ${libaccs.base}\n`);

    const userMods = [];
    for (const name of ['aim.dll', 'libaccs.dll', 'MessageSDKBiz.dll', 'MessageSDKModel.dll',
                         'qnbiz.dll', 'qnmodel.dll', 'AppBiz.dll', 'syncsdkbiz.dll', 'wtnet.dll']) {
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

    function dumpHexAsc(p, n, label) {
        if (!p || p.isNull()) return;
        let bytes = null;
        for (const sz of [n || 256, 128, 64, 32]) {
            try { bytes = p.readByteArray(sz); break; }
            catch (e) { continue; }
        }
        if (!bytes) {
            console.log(`    ${label} = ${p}  [unreadable]`);
            return;
        }
        const u8 = new Uint8Array(bytes);
        let asc = '';
        let hexLine = '';
        for (let i = 0; i < u8.length; i++) {
            hexLine += ('0' + u8[i].toString(16)).slice(-2) + ' ';
            asc += (u8[i] >= 0x20 && u8[i] < 0x7f) ? String.fromCharCode(u8[i]) : '.';
        }
        console.log(`    ${label} = ${p} (${u8.length}B):`);
        console.log(`      hex: ${hexLine.slice(0, 96).trim()}...`);
        console.log(`      asc: ${asc}`);
        const lwpIdx = asc.indexOf('LWP ');
        if (lwpIdx >= 0) {
            console.log(`      ★ LWP found at +${lwpIdx}!`);
        }
    }

    // ===== 1. NALSession 扫描 — moved to first SendFrame =====
    let scanDone = false;
    function scanNalSession(sessPtr) {
        if (scanDone) return;
        scanDone = true;
        console.log(`\n[+] ===== Scanning NALSession @ ${sessPtr} (0x4000B) =====`);
        const candidates = [];
        for (let off = 0; off < 0x4000; off += 8) {
            let p;
            try { p = sessPtr.add(off).readPointer(); }
            catch (e) { break; }
            if (!p || p.isNull()) continue;
            const owner = whichModule(p);
            if (!owner) continue;
            candidates.push({ off, ptr: p, mod: owner.name });
        }
        const byMod = {};
        for (const c of candidates) byMod[c.mod] = (byMod[c.mod] || 0) + 1;
        console.log(`[+] L1 cross-module ptrs: ${candidates.length}, distribution: ${JSON.stringify(byMod)}`);
        for (const c of candidates.slice(0, 30)) {
            const fnRva = c.ptr.sub(Process.findModuleByName(c.mod).base);
            console.log(`    @+0x${c.off.toString(16).padStart(4,'0')}  ${c.ptr}  (${c.mod}+0x${fnRva.toString(16)})`);
        }

        // Sort: libaccs first (it registered the callback), then aim
        candidates.sort((a, b) => {
            const score = (m) => {
                if (m === 'libaccs.dll') return 0;
                if (m === 'aim.dll') return 1;
                if (m === 'MessageSDKBiz.dll') return 2;
                if (m === 'MessageSDKModel.dll') return 3;
                return 9;
            };
            return score(a.mod) - score(b.mod);
        });

        // Hook 前 8 个去重
        const seen = new Set();
        let hookN = 0;
        for (const c of candidates) {
            if (hookN >= 8) break;
            const k = c.ptr.toString();
            if (seen.has(k)) continue;
            seen.add(k);
            const fnRva = c.ptr.sub(Process.findModuleByName(c.mod).base);
            const tag = `CB:${c.mod}+0x${fnRva.toString(16)}@sess+0x${c.off.toString(16)}`;
            try {
                Interceptor.attach(c.ptr, {
                    onEnter(args) {
                        const t = ts();
                        console.log(`\n[${t}] [SESS-CB ${tag}]`);
                        for (let i = 0; i < 5; i++) {
                            if (args[i] && !args[i].isNull()) {
                                dumpHexAsc(args[i], 256, `a${i}`);
                            }
                        }
                    }
                });
                hookN++;
                console.log(`    [HOOKED] ${tag}`);
            } catch (e) {
                console.log(`    [HOOK FAIL] ${tag}: ${e.message || e}`);
            }
        }
        console.log(`[+] session-callback hooks: ${hookN}\n`);
    }

    // ===== 2. NAL_session_SendFrame =====
    const sendFrameAddr = wtnet.findExportByName('NAL_session_SendFrame');
    if (sendFrameAddr) {
        let cnt = 0;
        Interceptor.attach(sendFrameAddr, {
            onEnter(args) {
                cnt++;
                // 首次:扫 session
                if (cnt === 1) {
                    scanNalSession(args[0]);
                }
                // 前 5 次详细 dump
                if (cnt > 5) return;
                console.log(`\n[${ts()}] [SendFrame #${cnt}] args:`);
                console.log(`    a0(NALSession)=${args[0]}`);
                console.log(`    a1=${args[1]} (stream_id)`);
                console.log(`    a2=${args[2]} (flag/type)`);
                console.log(`    a3=${args[3]}`);
                // a4 packed: low32 = length
                const a4lo = args[4].toUInt32 ? args[4].toUInt32() : 0;
                console.log(`    a4=${args[4]} (packed, low32=${a4lo})`);
                // a5 = heap buffer ptr — dump
                dumpHexAsc(args[5], 384, 'a5(buffer?)');
                console.log(`    a6=${args[6]} (packed)`);
                // a7 = callback to libaccs+0x5f2c
                console.log(`    a7=${args[7]} (libaccs callback)`);
            }
        });
        console.log('[+] hooked NAL_session_SendFrame\n');
    }

    // ===== 3. Hook a7 callback (libaccs+0x5f2c) =====
    const a7callback = libaccs.base.add(0x5f2c);
    let cbHits = 0;
    try {
        Interceptor.attach(a7callback, {
            onEnter(args) {
                cbHits++;
                if (cbHits > 8) return;
                const t = ts();
                console.log(`\n[${t}] [A7-CB hit#${cbHits}] libaccs+0x5f2c`);
                for (let i = 0; i < 5; i++) {
                    if (args[i] && !args[i].isNull()) {
                        dumpHexAsc(args[i], 256, `a${i}`);
                    } else {
                        console.log(`    a${i} = ${args[i]} [null]`);
                    }
                }
            }
        });
        console.log('[+] hooked libaccs+0x5f2c (a7 constant callback)\n');
    } catch (e) {
        console.log(`[!] hook a7 fail: ${e.message || e}`);
    }

    // 同时保留 sendRequest 验证
    let appSendN = 0;
    for (const e of libaccs.enumerateExports()) {
        if (e.name.includes('sendRequest')) {
            Interceptor.attach(e.address, {
                onEnter(args) {
                    appSendN++;
                    const reqPtr = args[1];
                    if (!reqPtr || reqPtr.isNull()) return;
                    try {
                        const fieldPtr = reqPtr.add(8).readPointer();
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
                        console.log(`[${ts()}] [APP-SEND #${appSendN}] ${head}`);
                    } catch (e) {}
                }
            });
            break;
        }
    }

    setInterval(() => {
        console.log(`[stat ${ts()}] a7-hits=${cbHits}  app-sends=${appSendN}`);
    }, 30000);

    console.log('======================================================');
    console.log('[*] 操作:');
    console.log('[*]   1. 静止 5 秒 — 等首个 SendFrame 触发 NALSession 扫描');
    console.log('[*]   2. 店铺发 "测试abc" — 看 [SendFrame #N] a5 buffer 内容');
    console.log('[*]   3. ★ 手机发 "收到吗" — 看 [SESS-CB ...] 或 [A7-CB ...] 是否 fire 含 LWP');
    console.log('======================================================');
}
