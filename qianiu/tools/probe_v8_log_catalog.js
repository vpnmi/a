/*
 * Qianniu v8 — Catalog ALL Print logs + find aim.dll logger
 * ==========================================================
 * v7 实证:libaccs Print 1481 次 0 命中 receive 关键词。
 *   说明 libaccs 内部没有 recv 日志(receive 代码在 aim.dll,不在 libaccs)。
 *
 * v8 双管齐下:
 *   1. dump libaccs Print 的所有 UNIQUE (file, fn, fmt) 组合,看完整目录
 *      - 用 Set 去重,只首次出现时打印
 *      - 一分钟内能看到 50~200 个不同的日志类型
 *      - 我从中识别哪些是 receive 路径(可能用了别的措辞)
 *
 *   2. 同时找 aim.dll 内的 logger 函数:
 *      - aim.dll 必然有自己的日志 — 扫所有导出函数找带 "log" / "trace" / "print" 的
 *      - 找到后 hook,看接收消息时它输出什么
 */

'use strict';

function ts() { return new Date().toISOString().slice(11, 23); }

function safeReadStr(p, max) {
    if (!p || p.isNull()) return null;
    try { return p.readUtf8String(max || 256); } catch (e) {}
    return null;
}

const libaccs = Process.findModuleByName('libaccs.dll');
const aim = Process.findModuleByName('aim.dll');

if (!libaccs) {
    console.log('[FATAL] libaccs.dll not loaded');
} else {
    console.log('======================================================');
    console.log(' Qianniu v8 — Print catalog + aim.dll logger search');
    console.log(`  pid=${Process.id}  Frida=${Frida.version}`);
    console.log('======================================================');
    console.log(`[+] libaccs.dll @ ${libaccs.base}`);
    console.log(`[+] aim.dll     @ ${aim ? aim.base : 'NOT LOADED'}\n`);

    // ===== 1. libaccs Print catalog =====
    let printAddr = null;
    let sendReqAddr = null;
    for (const e of libaccs.enumerateExports()) {
        if (e.name.startsWith('?Print@')) printAddr = e.address;
        if (e.name.includes('sendRequest')) sendReqAddr = e.address;
    }
    const seenLibaccs = new Set();
    let libaccsLogCount = 0;

    Interceptor.attach(printAddr, {
        onEnter(args) {
            libaccsLogCount++;
            const file = safeReadStr(args[1], 256) || '';
            const fn = safeReadStr(args[2], 128) || '';
            const fileShort = file.replace(/.*[\\\/]/, '');
            let fmt = null;
            try {
                const fmtPtr = this.context.rsp.add(0x28).readPointer();
                fmt = safeReadStr(fmtPtr, 300);
            } catch (e) {}
            const key = `${fileShort}|${fn}|${(fmt || '').slice(0, 60)}`;
            if (seenLibaccs.has(key)) return;
            seenLibaccs.add(key);
            console.log(`[LIBACCS ${seenLibaccs.size}] ${fileShort}::${fn}`);
            console.log(`    fmt: ${(fmt || '?').slice(0, 200)}`);
        }
    });
    console.log(`[+] Print catalog hooked\n`);

    // ===== 2. 找 aim.dll 的 logger 函数 =====
    let aimLoggerHooks = 0;
    if (aim) {
        // aim.dll 导出超多,过滤名字含 log / trace / print / report
        const candidates = [];
        for (const e of aim.enumerateExports()) {
            const n = e.name.toLowerCase();
            // 候选模式
            if (
                /^\?(log|trace|print|report|debug|info|warn|error|fatal)\w*@/i.test(e.name) ||
                /Logger@@QEAA/.test(e.name) ||
                /::log\w*@@QEAA/i.test(e.name)
            ) {
                candidates.push(e);
            }
        }
        console.log(`[+] aim.dll candidate logger exports (${candidates.length}):`);
        for (const c of candidates.slice(0, 30)) {
            const rva = c.address.sub(aim.base);
            const short = c.name.length > 100 ? c.name.slice(0, 97) + '...' : c.name;
            console.log(`    +0x${rva.toString(16).padStart(6,'0')}  ${short}`);
        }
        if (candidates.length > 30) console.log(`    ... (+${candidates.length - 30} more)`);

        // hook 前 8 个候选(按地址排序),每个去重打印
        const seenAim = new Set();
        const toHook = candidates.slice(0, 8);
        for (const c of toHook) {
            const shortName = (() => {
                const m = /^\?([^@]+)@/.exec(c.name);
                return m ? m[1] : c.name.slice(0, 40);
            })();
            try {
                Interceptor.attach(c.address, {
                    onEnter(args) {
                        // 不知道 aim logger 签名,先 dump 前 4 个 arg 各 200 字节
                        let infos = [`[AIM-LOG ${shortName}]`];
                        for (let ai = 0; ai < 4; ai++) {
                            const ap = args[ai];
                            if (!ap || ap.isNull()) continue;
                            const s = safeReadStr(ap, 200);
                            if (s && s.length >= 4 && /[\x20-\x7e]/.test(s)) {
                                const key = `${shortName}|${ai}|${s.slice(0, 50)}`;
                                if (seenAim.has(key)) return;
                                seenAim.add(key);
                                infos.push(`a${ai}: ${s.slice(0, 200)}`);
                            }
                        }
                        if (infos.length > 1) {
                            console.log(infos.join(' | '));
                        }
                    }
                });
                aimLoggerHooks++;
            } catch (e) {
                console.log(`    [HOOK FAIL] ${shortName}: ${e.message || e}`);
            }
        }
        console.log(`[+] hooked ${aimLoggerHooks} aim.dll logger candidates\n`);
    }

    // ===== 3. sendRequest 保留 =====
    let sendCount = 0;
    Interceptor.attach(sendReqAddr, {
        onEnter(args) {
            sendCount++;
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
                console.log(`[${ts()}] [SEND #${sendCount}] ${head}`);
            } catch (e) {}
        }
    });

    setInterval(() => {
        console.log(`[stat ${ts()}] libaccs-print=${libaccsLogCount} unique=${seenLibaccs.size} sends=${sendCount}`);
    }, 30000);

    console.log('======================================================');
    console.log('[*] 操作:');
    console.log('[*]   1. 静止 30 秒(让初始日志刷出)');
    console.log('[*]   2. 手机给店铺发 "收到吗"');
    console.log('[*]   3. 静止 5 秒');
    console.log('[*]   4. 再发 "你好" — 看是否有新 [AIM-LOG] 或 [LIBACCS] 出现');
    console.log('[*]   5. 店铺发 "测试abc" — 比对 send 时的 log');
    console.log('======================================================');
}
