/*
 * Qianniu v11 — Socket-layer hook (ws2_32 recv / WSARecv)
 * =========================================================
 * v10 SChannel 0 hits → 千牛不用 Windows TLS。
 * 假设两种:
 *   a) 千牛走 TCP 明文(libaccs 在 app 层就能 send LWP 字节,不加密)
 *      → ws2_32!recv 直接看到明文 LWP
 *   b) 千牛静态链接自己的 TLS,recv 看到加密字节
 *      → 还是要找内部 TLS 库
 *
 * 本探针:
 *   1. dump libaccs.dll 的全部 imports 看引用了哪些 SSL/TLS 函数
 *   2. hook ws2_32!recv + WSARecv,过滤 "LWP " 内容
 *   3. 同时保留 sendRequest 对比
 */

'use strict';

function ts() { return new Date().toISOString().slice(11, 23); }

const libaccs = Process.findModuleByName('libaccs.dll');
const ws2_32 = Process.findModuleByName('ws2_32.dll');

console.log('======================================================');
console.log(' Qianniu v11 — Socket layer (ws2_32) hook');
console.log(`  pid=${Process.id}  Frida=${Frida.version}`);
console.log('======================================================');

// ===== 1. dump libaccs imports 查找 TLS 相关 =====
if (libaccs) {
    console.log(`[+] libaccs.dll @ ${libaccs.base}`);
    const imports = libaccs.enumerateImports();
    console.log(`[+] libaccs imports: ${imports.length} total`);
    const tlsRelated = imports.filter(im => {
        const m = (im.module || '').toLowerCase();
        const n = (im.name || '').toLowerCase();
        return /ssl|tls|crypto|cipher|encrypt|decrypt|secur|schannel|sspi/.test(m + ' ' + n);
    });
    console.log(`[+] TLS/crypto-related imports (${tlsRelated.length}):`);
    for (const im of tlsRelated.slice(0, 30)) {
        console.log(`    ${im.module}!${im.name}  @ ${im.address}`);
    }
    // 也看 ws2_32 imports
    const sockRelated = imports.filter(im => {
        const m = (im.module || '').toLowerCase();
        return /ws2_|winsock|wininet|winhttp/.test(m);
    });
    console.log(`[+] socket-related imports (${sockRelated.length}):`);
    for (const im of sockRelated.slice(0, 20)) {
        console.log(`    ${im.module}!${im.name}  @ ${im.address}`);
    }
} else {
    console.log('[!] libaccs.dll not loaded');
}

// ===== 2. hook ws2_32!recv 和 WSARecv =====
let recvCount = 0, wsaRecvCount = 0, sendCount = 0;
let lwpRecvCount = 0, lwpSendCount = 0;

function dumpBufLWP(p, n, tag) {
    if (!p || p.isNull() || n <= 0 || n > 65536) return false;
    let bytes;
    try { bytes = p.readByteArray(Math.min(n, 4096)); }
    catch (e) { return false; }
    const u8 = new Uint8Array(bytes);
    let asc = '';
    for (let i = 0; i < u8.length; i++) {
        const b = u8[i];
        asc += (b >= 0x20 && b < 0x7f) ? String.fromCharCode(b) : '.';
    }
    const lwpIdx = asc.indexOf('LWP ');
    if (lwpIdx === -1) return false;

    // 是 LWP 包,完整打印
    const head = asc.slice(lwpIdx, Math.min(asc.length, lwpIdx + 200))
                    .split('\x00')[0]
                    .replace(/\.\.\.+/g, '...');
    console.log(`\n[${ts()}] [${tag}] cbBuffer=${n}  LWP@+${lwpIdx}`);
    console.log(`    head: ${head.slice(0, 200)}`);
    if (asc.length > lwpIdx + 200) {
        const body = asc.slice(lwpIdx + 200, Math.min(asc.length, lwpIdx + 700));
        console.log(`    body: ${body}`);
    }
    return true;
}

if (ws2_32) {
    console.log(`\n[+] ws2_32.dll @ ${ws2_32.base}`);

    // ws2_32!recv  —  int recv(SOCKET s, char* buf, int len, int flags);
    const recvFn = ws2_32.findExportByName('recv');
    if (recvFn) {
        Interceptor.attach(recvFn, {
            onEnter(args) {
                this.sock = args[0].toInt32();
                this.buf = args[1];
            },
            onLeave(retval) {
                recvCount++;
                const n = retval.toInt32();
                if (n <= 0) return;
                if (dumpBufLWP(this.buf, n, `RECV sock=${this.sock}`)) {
                    lwpRecvCount++;
                }
            }
        });
        console.log(`[+] hooked ws2_32!recv @ ${recvFn}`);
    }

    // ws2_32!WSARecv —— int WSARecv(SOCKET s, LPWSABUF lpBuffers, DWORD dwBufferCount, LPDWORD lpNumberOfBytesRecvd, ...)
    const wsaRecvFn = ws2_32.findExportByName('WSARecv');
    if (wsaRecvFn) {
        Interceptor.attach(wsaRecvFn, {
            onEnter(args) {
                this.sock = args[0].toInt32();
                this.lpBuffers = args[1];
                this.dwCount = args[2].toInt32();
                this.lpBytesRecvd = args[3];
            },
            onLeave(retval) {
                wsaRecvCount++;
                // 同步成功 retval=0,异步 retval=SOCKET_ERROR + GetLastError=WSA_IO_PENDING
                // 同步成功时 lpNumberOfBytesRecvd 有值
                let nBytes = 0;
                try { nBytes = this.lpBytesRecvd.readU32(); } catch (e) {}
                if (nBytes <= 0) return;
                // WSABUF: { ULONG len; CHAR* buf; }  = 8 + 8 = 16 bytes
                try {
                    for (let i = 0; i < Math.min(this.dwCount, 4); i++) {
                        const wsabuf = this.lpBuffers.add(i * 16);
                        const len = wsabuf.readU32();
                        const buf = wsabuf.add(8).readPointer();
                        if (dumpBufLWP(buf, Math.min(len, nBytes), `WSARECV sock=${this.sock}`)) {
                            lwpRecvCount++;
                        }
                    }
                } catch (e) {}
            }
        });
        console.log(`[+] hooked ws2_32!WSARecv @ ${wsaRecvFn}`);
    }

    // 也 hook send 看是否 LWP 出去时是明文
    const sendFn = ws2_32.findExportByName('send');
    if (sendFn) {
        Interceptor.attach(sendFn, {
            onEnter(args) {
                sendCount++;
                const buf = args[1];
                const n = args[2].toInt32();
                if (dumpBufLWP(buf, n, `SEND sock=${args[0].toInt32()}`)) {
                    lwpSendCount++;
                }
            }
        });
        console.log(`[+] hooked ws2_32!send`);
    }

    const wsaSendFn = ws2_32.findExportByName('WSASend');
    if (wsaSendFn) {
        Interceptor.attach(wsaSendFn, {
            onEnter(args) {
                const sock = args[0].toInt32();
                const lpBuffers = args[1];
                const dwCount = args[2].toInt32();
                try {
                    for (let i = 0; i < Math.min(dwCount, 4); i++) {
                        const wsabuf = lpBuffers.add(i * 16);
                        const len = wsabuf.readU32();
                        const buf = wsabuf.add(8).readPointer();
                        if (dumpBufLWP(buf, len, `WSASEND sock=${sock}`)) {
                            lwpSendCount++;
                        }
                    }
                } catch (e) {}
            }
        });
        console.log(`[+] hooked ws2_32!WSASend`);
    }
}

// ===== 3. 保留 sendRequest =====
let lwpAppSendCount = 0;
if (libaccs) {
    for (const e of libaccs.enumerateExports()) {
        if (e.name.includes('sendRequest')) {
            Interceptor.attach(e.address, {
                onEnter(args) {
                    lwpAppSendCount++;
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
                        console.log(`[${ts()}] [APP-SEND #${lwpAppSendCount}] ${head}`);
                    } catch (e) {}
                }
            });
            break;
        }
    }
}

setInterval(() => {
    console.log(`[stat ${ts()}] recv=${recvCount}(LWP=${lwpRecvCount})  WSARecv=${wsaRecvCount}  send=${sendCount}(LWP=${lwpSendCount})  app-send=${lwpAppSendCount}`);
}, 30000);

console.log('\n======================================================');
console.log('[*] 操作:');
console.log('[*]   1. 静止 30 秒 — recv 应该有底层 IO,看 LWP 是否 > 0');
console.log('[*]   2. ★ 手机发 "收到吗" — 期望 [WSARECV] 或 [RECV] 出现含 LWP 的明文');
console.log('[*]   3. 店铺发 "测试abc" — 期望 [WSASEND] / [SEND] 也含 LWP');
console.log('[*] 关键判断:');
console.log('[*]   - 如果 LWP 数 > 0 → TCP 明文,直接拿到入站消息');
console.log('[*]   - 如果 recv 调用频繁但 LWP=0 → 数据是加密的,千牛用自带 TLS');
console.log('======================================================');
