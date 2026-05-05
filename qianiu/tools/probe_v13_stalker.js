/*
 * Qianniu v13 — Find SSL_read in wtnet.dll via Stalker tracing
 * ==============================================================
 * v12 实证:
 *   - wtnet.dll 是 TLS 宿主(OpenSSL 派生,SSL_read/write 字符串在)
 *   - 但符号被剥离,无标准导出
 *   - fd=7512 是 ACCS socket(TLS 1.2 应用数据 17 03 03 ...)
 *
 * v13 策略 — 用 Stalker 反向定位 SSL_read:
 *   1. hook ws2_32!recv,过滤 fd=7512 的 ACCS 流量
 *   2. 在 recv onLeave 时,启动 Stalker 跟踪当前线程 200ms
 *   3. 收集 200ms 内被调用的 wtnet.dll / libaccs.dll 内部函数频次
 *   4. 反复几次后,频率最高的 wtnet 函数就是 SSL_read / TLS 解密入口
 *   5. 找到地址后,直接 hook 它,看 plaintext
 *
 * 同时 list wtnet.dll 全部 imports + exports 作为参考
 */

'use strict';

function ts() { return new Date().toISOString().slice(11, 23); }

const wtnet = Process.findModuleByName('wtnet.dll');
const libaccs = Process.findModuleByName('libaccs.dll');
const ws2_32 = Process.findModuleByName('ws2_32.dll');

console.log('======================================================');
console.log(' Qianniu v13 — Locate SSL_read via Stalker tracing');
console.log(`  pid=${Process.id}  Frida=${Frida.version}`);
console.log('======================================================');

if (!wtnet) { console.log('[FATAL] wtnet.dll not loaded'); }
else {
    console.log(`[+] wtnet.dll @ ${wtnet.base}  size=0x${wtnet.size.toString(16)}`);

    // 列 wtnet exports
    const exps = wtnet.enumerateExports();
    console.log(`[+] wtnet.dll exports (${exps.length}):`);
    for (const e of exps.slice(0, 80)) {
        const rva = e.address.sub(wtnet.base);
        let name = e.name;
        if (name.length > 100) name = name.slice(0, 97) + '...';
        console.log(`    +0x${rva.toString(16).padStart(5,'0')}  ${name}`);
    }
    if (exps.length > 80) console.log(`    ... (+${exps.length - 80} more)`);

    // 列 wtnet imports — 看依赖什么
    console.log('');
    const imps = wtnet.enumerateImports();
    console.log(`[+] wtnet.dll imports: ${imps.length} total`);
    const importsByMod = {};
    for (const im of imps) {
        const m = im.module || '?';
        importsByMod[m] = (importsByMod[m] || 0) + 1;
    }
    console.log(`[+] imports by module:`);
    for (const [m, n] of Object.entries(importsByMod).sort((a, b) => b[1] - a[1])) {
        console.log(`    ${m}: ${n}`);
    }

    // 看 wtnet 是否 import ws2_32 (那它直接用 socket)
    const sockImp = imps.filter(im => /ws2_32|wininet/i.test(im.module || ''));
    if (sockImp.length > 0) {
        console.log(`[+] wtnet.dll uses socket directly (${sockImp.length} imports):`);
        for (const im of sockImp.slice(0, 20)) {
            console.log(`    ${im.module}!${im.name}  @ ${im.address}`);
        }
    }

    // ===== Stalker 跟踪 =====
    if (ws2_32) {
        const recvFn = ws2_32.findExportByName('recv');
        const wsaRecvFn = ws2_32.findExportByName('WSARecv');

        // 频次累加表
        const callFreq = new Map();  // addr.toString() -> count
        const stalkerActive = new Set();
        const STALK_DURATION_MS = 200;
        const MAX_TRACES = 30;
        let tracesDone = 0;

        function processStalkerTrace(events) {
            for (const ev of events) {
                if (!ev || ev.length < 2) continue;
                // ev = [type, location, target, depth] for 'call' events
                const target = ev[2];
                if (!target) continue;
                let targetPtr;
                try { targetPtr = ptr(target); } catch (e) { continue; }
                const owner = Process.findModuleByAddress(targetPtr);
                if (!owner) continue;
                if (owner.name !== 'wtnet.dll' && owner.name !== 'libaccs.dll') continue;
                const key = `${owner.name}+0x${targetPtr.sub(owner.base).toString(16)}`;
                callFreq.set(key, (callFreq.get(key) || 0) + 1);
            }
        }

        function startStalkerOnCurrentThread() {
            if (tracesDone >= MAX_TRACES) return;
            const tid = Process.getCurrentThreadId();
            if (stalkerActive.has(tid)) return;
            stalkerActive.add(tid);
            tracesDone++;
            try {
                Stalker.follow(tid, {
                    events: { call: true },
                    onReceive(eventsBlob) {
                        try {
                            const events = Stalker.parse(eventsBlob);
                            processStalkerTrace(events);
                        } catch (e) {}
                    }
                });
                setTimeout(() => {
                    try { Stalker.unfollow(tid); } catch (e) {}
                    Stalker.flush();
                    stalkerActive.delete(tid);
                }, STALK_DURATION_MS);
            } catch (e) {
                stalkerActive.delete(tid);
                console.log(`[!] Stalker.follow err: ${e.message || e}`);
            }
        }

        // hook recv,过滤 ACCS socket(fd=7512 / 7400 / 7928 都是 TLS 候选)
        if (recvFn) {
            Interceptor.attach(recvFn, {
                onEnter(args) {
                    this.sock = args[0].toInt32();
                    this.buf = args[1];
                },
                onLeave(retval) {
                    const n = retval.toInt32();
                    if (n <= 0) return;
                    // 检查首字节是 TLS app-data (0x17)
                    try {
                        const firstByte = this.buf.readU8();
                        if (firstByte !== 0x17) return;  // 非 TLS app-data 跳过
                        startStalkerOnCurrentThread();
                    } catch (e) {}
                }
            });
            console.log(`\n[+] hooked ws2_32!recv (filter TLS app-data 0x17)`);
        }
        if (wsaRecvFn) {
            Interceptor.attach(wsaRecvFn, {
                onEnter(args) {
                    this.sock = args[0].toInt32();
                    this.lpBuffers = args[1];
                    this.lpBytesRecvd = args[3];
                },
                onLeave(retval) {
                    let n = 0;
                    try { n = this.lpBytesRecvd.readU32(); } catch (e) {}
                    if (n <= 0) return;
                    try {
                        const buf = this.lpBuffers.add(8).readPointer();
                        const firstByte = buf.readU8();
                        if (firstByte !== 0x17) return;
                        startStalkerOnCurrentThread();
                    } catch (e) {}
                }
            });
            console.log(`[+] hooked ws2_32!WSARecv (filter TLS app-data 0x17)`);
        }

        // 状态心跳:打印当前频次表
        setInterval(() => {
            const sorted = [...callFreq.entries()].sort((a, b) => b[1] - a[1]);
            console.log(`\n[stat ${ts()}] traces=${tracesDone}/${MAX_TRACES}  unique-fns=${callFreq.size}`);
            console.log(`[stat] Top 20 hot functions in wtnet/libaccs after recv 0x17:`);
            for (const [key, n] of sorted.slice(0, 20)) {
                console.log(`        ${n.toString().padStart(5)}  ${key}`);
            }
        }, 30000);

        console.log('\n======================================================');
        console.log('[*] 操作:');
        console.log('[*]   1. 静止 30 秒 — 触发心跳 recv,Stalker 跟踪几次');
        console.log('[*]   2. ★ 手机发 "收到吗" 几次 (3-5 次)');
        console.log('[*]   3. 等下一次 [stat] 行 — 看 Top 20 函数,出现频次最高的就是 TLS 解密入口候选');
        console.log('[*] 注意:Stalker 是重量级 hook,30 次跟踪后自动停止');
        console.log('======================================================');
    }
}
