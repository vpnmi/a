/*
 * Qianniu v14 — Hook ALL NAL (wtnet.dll) exports
 * ================================================
 * v13 实证:
 *   - wtnet.dll = 阿里 Tnet 库,导出全是 NAL_session_* / easy_proxy_*
 *   - "slightssl" 是阿里自研轻量 TLS
 *   - NAL_session_SendData / SendFrame / SubmitRequest 是发送侧 API
 *
 * v14 暴力策略:hook 全部 31 个 NAL 导出,看 fire 模式
 *   - 用户发消息时,哪些 NAL_session_Send* fire
 *   - 客户发消息时,哪些 NAL 函数 fire(可能是 callback 调用,或 NAL_session_OnRecv)
 *   - 每个 hook 简单 dump 前 4 args,过滤 LWP 内容
 */

'use strict';

function ts() { return new Date().toISOString().slice(11, 23); }

const wtnet = Process.findModuleByName('wtnet.dll');
const libaccs = Process.findModuleByName('libaccs.dll');

console.log('======================================================');
console.log(' Qianniu v14 — Hook ALL wtnet (NAL) exports');
console.log(`  pid=${Process.id}  Frida=${Frida.version}`);
console.log('======================================================');

if (!wtnet) { console.log('[FATAL] wtnet.dll not loaded'); }
else {
    console.log(`[+] wtnet.dll @ ${wtnet.base}\n`);

    const hitCount = {};
    const seenLWPInArg = {};

    function dumpArgIfLWP(arg, n_hint, tag, argIdx) {
        if (!arg || arg.isNull()) return false;
        // try a few sizes
        for (const tryLen of [n_hint || 0, 256, 1024, 4096]) {
            if (tryLen <= 0) continue;
            try {
                const bytes = arg.readByteArray(Math.min(tryLen, 4096));
                const u8 = new Uint8Array(bytes);
                let asc = '';
                for (let i = 0; i < u8.length; i++) {
                    const b = u8[i];
                    asc += (b >= 0x20 && b < 0x7f) ? String.fromCharCode(b) : '.';
                }
                const lwpIdx = asc.indexOf('LWP ');
                if (lwpIdx >= 0) {
                    const head = asc.slice(lwpIdx, lwpIdx + 200).split('\x00')[0];
                    const key = `${tag}|a${argIdx}`;
                    if (!seenLWPInArg[key]) seenLWPInArg[key] = 0;
                    seenLWPInArg[key]++;
                    if (seenLWPInArg[key] <= 5) {
                        console.log(`\n[${ts()}] [${tag}] LWP @ a${argIdx}+${lwpIdx} (probe=${tryLen}B):`);
                        console.log(`    head: ${head.slice(0, 200)}`);
                        if (asc.length > lwpIdx + 200) {
                            const body = asc.slice(lwpIdx + 200, Math.min(asc.length, lwpIdx + 700));
                            console.log(`    body: ${body}`);
                        }
                    }
                    return true;
                }
                break;  // first read OK, don't retry
            } catch (e) { continue; }
        }
        return false;
    }

    let hookedCount = 0;
    const exps = wtnet.enumerateExports();
    for (const e of exps) {
        const tag = e.name;  // NAL_session_xxx 已经够短了
        try {
            Interceptor.attach(e.address, {
                onEnter(args) {
                    hitCount[tag] = (hitCount[tag] || 0) + 1;
                    // 试图找参数中含 LWP 的 buffer
                    // arg2/arg3 通常是 buf,arg3/arg4 通常是 len
                    let lwpFound = false;
                    for (let i = 0; i < 5; i++) {
                        const ap = args[i];
                        if (!ap || ap.isNull()) continue;
                        // 跳过明显是整数的(很小的值)
                        try {
                            const asInt = ap.toUInt32();
                            if (asInt < 0x10000) continue;  // 太小的不是指针
                        } catch (e) { continue; }
                        if (dumpArgIfLWP(ap, null, tag, i)) {
                            lwpFound = true;
                            break;
                        }
                    }
                    // 如果没在任何 arg 找到 LWP,但是常见 NAL_session_Send* 函数,简单 log 命中
                    if (!lwpFound && hitCount[tag] <= 3 && /Send|Recv|Receive|OnData|Submit|Frame/i.test(tag)) {
                        console.log(`[${ts()}] [${tag} hit#${hitCount[tag]}] args=${args[0]} ${args[1]} ${args[2]} ${args[3]} ${args[4]}`);
                    }
                }
            });
            hookedCount++;
        } catch (err) {
            console.log(`[!] hook fail ${tag}: ${err.message || err}`);
        }
    }
    console.log(`[+] hooked ${hookedCount} / ${exps.length} wtnet exports\n`);

    // 保留 libaccs sendRequest
    if (libaccs) {
        let appSendCount = 0;
        for (const e of libaccs.enumerateExports()) {
            if (e.name.includes('sendRequest')) {
                Interceptor.attach(e.address, {
                    onEnter(args) {
                        appSendCount++;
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
                            console.log(`[${ts()}] [APP-SEND #${appSendCount}] ${head}`);
                        } catch (e) {}
                    }
                });
                break;
            }
        }
    }

    setInterval(() => {
        const sorted = Object.entries(hitCount).sort((a, b) => b[1] - a[1]);
        console.log(`\n[stat ${ts()}] NAL fire counts:`);
        for (const [name, n] of sorted) {
            console.log(`        ${n.toString().padStart(5)}  ${name}`);
        }
        const lwpHits = Object.entries(seenLWPInArg);
        if (lwpHits.length > 0) {
            console.log(`[stat] LWP-found-in-arg locations:`);
            for (const [key, n] of lwpHits) {
                console.log(`        ${n.toString().padStart(5)}  ${key}`);
            }
        }
    }, 30000);

    console.log('======================================================');
    console.log('[*] 操作:');
    console.log('[*]   1. 静止 30 秒 — 看哪些 NAL 函数自然 fire(心跳/keepalive)');
    console.log('[*]   2. ★ 手机发 "收到吗" — 看新增哪些 fire');
    console.log('[*]   3. 店铺发 "测试abc" — 比对 send 路径');
    console.log('[*] 关键:');
    console.log('[*]   - 看 [stat] LWP-found-in-arg 哪个函数+哪个 arg 含 LWP');
    console.log('[*]   - 那就是明文进入/离开 wtnet 的 API 入口');
    console.log('======================================================');
}
