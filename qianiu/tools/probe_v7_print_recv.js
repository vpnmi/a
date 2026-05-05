/*
 * Qianniu v7 — Mine Print() logs for receive events
 * ===================================================
 * v6 实证发现:libaccs 19 个导出全是发送/设置类,没有 recv 入口。
 *   入站走的是 registerPushCb 注册的回调(在 aim.dll 里),libaccs 看不到。
 *
 * 但 v6 还观察到:Print() 被调用 800+ 次,每次带:
 *   args[1] = 源码文件路径(.cpp)
 *   args[2] = 函数/方法名
 *   args[3] = 行号
 *   args[4] = 格式字符串(在 stack)
 *   args[5+] = 格式参数(stack)
 *
 * v7 利用 Print 日志反推接收时机:
 *   - hook Print,读 file/fn/format
 *   - 过滤出 receive 相关关键词(recv/onMsg/push/incoming/OnReceive...)
 *   - 完整打印这些日志(包含 receive 时的 msgId / serviceId / 数据)
 *   - 同时保留 sendRequest hook
 *
 * 期望:手机给店铺发消息 → libaccs 内部 log "received push for service accs-impaas..."
 *       从这条日志我们就能确认入站发生 + 拿到 msgId / serviceId
 *       再从 sendRequest 的 /MessageStatus/read 关联,我们就有完整入站元数据
 */

'use strict';

function ts() { return new Date().toISOString().slice(11, 23); }

// 入站相关关键词(任意一个匹配就 log 整条)
const RECV_KEYWORDS = [
    'recv', 'receive', 'onmsg', 'onmessage', 'push', 'incoming', 'onrequest',
    'msgrecv', 'pushrecv', 'onrecv', 'inbound', 'arrive', 'dispatch',
    'handlemessage', 'onpush', 'process'
];

// 已知噪声(过滤掉,避免刷屏)
const NOISE_KEYWORDS = [
    'sendmessage', 'sendrequest', 'init', 'destroy', 'thread', 'pool',
    'statistics', 'monitor', 'metric'
];

function safeReadStr(p, max) {
    if (!p || p.isNull()) return null;
    try { return p.readUtf8String(max || 256); } catch (e) {}
    return null;
}

const libaccs = Process.findModuleByName('libaccs.dll');
if (!libaccs) {
    console.log('[FATAL] libaccs.dll not loaded');
} else {
    console.log('======================================================');
    console.log(' Qianniu v7 — Mine Print logs for receive events');
    console.log(`  pid=${Process.id}  Frida=${Frida.version}`);
    console.log('======================================================');
    console.log(`[+] libaccs.dll @ ${libaccs.base}\n`);

    // 找 Print 导出
    let printAddr = null;
    let sendReqAddr = null;
    for (const e of libaccs.enumerateExports()) {
        if (e.name.startsWith('?Print@')) printAddr = e.address;
        if (e.name.includes('sendRequest')) sendReqAddr = e.address;
    }
    console.log(`[+] Print @ ${printAddr}`);
    console.log(`[+] sendRequest @ ${sendReqAddr}\n`);

    let printCount = 0, recvLogCount = 0, sendCount = 0;
    const seenFmts = new Set();

    // Hook Print — 过滤入站
    Interceptor.attach(printAddr, {
        onEnter(args) {
            printCount++;
            const file = safeReadStr(args[1], 256) || '';
            const fn = safeReadStr(args[2], 128) || '';
            // 格式串在栈上 — Win64 第 5 个参数 = [rsp+0x28]
            let fmt = null;
            try {
                const fmtPtr = this.context.rsp.add(0x28).readPointer();
                fmt = safeReadStr(fmtPtr, 512);
            } catch (e) {}
            const allText = `${file} ${fn} ${fmt || ''}`.toLowerCase();

            // 过滤
            const isRecv = RECV_KEYWORDS.some(k => allText.includes(k));
            const isNoise = NOISE_KEYWORDS.some(k => allText.includes(k)) && !isRecv;
            if (!isRecv || isNoise) return;

            recvLogCount++;
            // 简化文件名(只留 cpp 文件名)
            const fileShort = file.replace(/.*[\\\/]/, '');
            const fmtKey = `${fileShort}|${fn}|${fmt}`;
            const isFirst = !seenFmts.has(fmtKey);
            if (isFirst) seenFmts.add(fmtKey);

            const t = ts();
            const marker = isFirst ? '★ NEW' : '   dup';
            console.log(`[${t}] [RECV-LOG ${marker}] ${fileShort}::${fn}`);
            console.log(`     fmt: ${(fmt || '?').slice(0, 200)}`);

            // 如果是首次 + 格式串里有 %s/%d/%u,尝试 dump 后续 args
            if (isFirst && fmt && /%[sdupx]/i.test(fmt)) {
                // 栈上 args[5..8]
                try {
                    const sp = this.context.rsp;
                    const stackArgs = [];
                    for (let i = 0; i < 6; i++) {
                        const off = 0x30 + i * 8;
                        const v = sp.add(off).readPointer();
                        stackArgs.push(v);
                    }
                    console.log(`     stackArgs: ${stackArgs.map(p => p.toString()).join(' ')}`);
                    // 尝试读每个 stackArg 当字符串
                    for (let i = 0; i < stackArgs.length; i++) {
                        const v = stackArgs[i];
                        if (v.isNull()) continue;
                        const asStr = safeReadStr(v, 80);
                        if (asStr && asStr.length >= 2 && /[\x20-\x7e]/.test(asStr)) {
                            console.log(`         arg${i}-str: ${JSON.stringify(asStr.slice(0, 80))}`);
                        }
                    }
                } catch (e) {}
            }
        }
    });
    console.log('[+] Print hooked (filtered for recv keywords)\n');

    // Hook sendRequest 简化版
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
    console.log('[+] sendRequest hooked\n');

    setInterval(() => {
        console.log(`[stat ${ts()}] Print=${printCount} (filtered=${recvLogCount}) sends=${sendCount}`);
    }, 30000);

    console.log('======================================================');
    console.log('[*] 操作步骤:');
    console.log('[*]   1. 静止 30 秒 — 看哪些"心跳/状态"日志在打');
    console.log('[*]   2. 手机给店铺发 "收到吗" — ★ 这时应该有 [RECV-LOG ★ NEW] 出现');
    console.log('[*]   3. 多发 2~3 条不同消息 — 看 dup 还是 NEW');
    console.log('[*]   4. 店铺给客户发 "测试abc" — sendRequest fire');
    console.log('======================================================');
}
