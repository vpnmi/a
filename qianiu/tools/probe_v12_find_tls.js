/*
 * Qianniu v12 — Find static-linked TLS library
 * ==============================================
 * v11 实证:ws2_32!recv 调用 37 次,LWP=0 → 千牛把 LWP 加密后才发到 socket。
 *   千牛使用静态链接的 TLS 库(不用 SChannel)。
 *
 * v12 任务:定位 TLS 库
 *   1. 扫所有用户 DLL,搜 TLS 库特征字符串:
 *      - BoringSSL / OpenSSL / mbedTLS / wolfSSL 的版本字符串和函数名
 *      - TLS 错误消息("wrong version number" "SSL_read" "ssl3_*")
 *      - 加密算法名("AES-256-GCM" "AES_GCM_DECRYPT")
 *   2. 找命中最多的 DLL = TLS 宿主
 *   3. 在该 DLL 里查 SSL_read / mbedtls_ssl_read / wolfSSL_read 等导出
 *   4. 如果导出存在 → hook
 *   5. 如果不导出 → 静态分析下一轮
 *
 * 同时改进 v11 的 recv 诊断:
 *   按 socket fd 分组 recv,识别哪个 fd 是 ACCS 长连接
 */

'use strict';

function ts() { return new Date().toISOString().slice(11, 23); }

console.log('======================================================');
console.log(' Qianniu v12 — TLS library identification');
console.log(`  pid=${Process.id}  Frida=${Frida.version}`);
console.log('======================================================');

// 候选 DLL — 用户模块
const userModules = [];
for (const name of ['libaccs.dll', 'aim.dll', 'MessageSDKBiz.dll', 'MessageSDKModel.dll',
                     'qnbiz.dll', 'qnmodel.dll', 'AppBiz.dll', 'syncsdkbiz.dll',
                     'AliWorkbench.exe', 'AliRender.exe', 'wtnet.dll',
                     'Mtop4Win.dll', 'UnifiedMTOP.dll']) {
    const m = Process.findModuleByName(name);
    if (m) userModules.push(m);
}
console.log(`[+] Will scan ${userModules.length} user modules\n`);

// TLS 库特征 — bytes patterns
const TLS_MARKERS = {
    'BoringSSL': [
        'BoringSSL',
        'boringssl',
        'BORINGSSL',
    ],
    'OpenSSL': [
        'OpenSSL ',
        'openssl',
        'OPENSSL_',
    ],
    'mbedTLS': [
        'mbedtls',
        'mbed TLS',
        'MBEDTLS_',
    ],
    'wolfSSL': [
        'wolfssl',
        'wolfSSL',
        'WOLFSSL_',
    ],
    'TLS-generic': [
        'TLS handshake',
        'wrong version number',
        'unexpected message',
        'tls12_record_layer',
        'tls13_record_layer',
        'ssl3_get_message',
        'AES-256-GCM',
        'CHACHA20-POLY1305',
    ],
    'SSL-functions': [
        'SSL_read',
        'SSL_write',
        'SSL_connect',
        'SSL_new',
        'SSL_get_error',
    ]
};

function bytesPattern(s) {
    return s.split('').map(c => ('0' + c.charCodeAt(0).toString(16)).slice(-2)).join(' ');
}

const moduleScores = {};
const moduleHits = {};

for (const m of userModules) {
    moduleScores[m.name] = 0;
    moduleHits[m.name] = {};
    for (const [lib, patterns] of Object.entries(TLS_MARKERS)) {
        for (const pat of patterns) {
            try {
                const matches = Memory.scanSync(m.base, m.size, bytesPattern(pat));
                if (matches.length > 0) {
                    if (!moduleHits[m.name][lib]) moduleHits[m.name][lib] = {};
                    moduleHits[m.name][lib][pat] = matches.length;
                    moduleScores[m.name] += matches.length * (lib === 'TLS-generic' ? 1 : 5);
                }
            } catch (e) {}
        }
    }
}

console.log('[+] TLS marker scan results (sorted by score):\n');
const sorted = Object.entries(moduleScores).sort((a, b) => b[1] - a[1]);
for (const [name, score] of sorted) {
    if (score === 0) continue;
    console.log(`  ★ ${name}  score=${score}`);
    const hits = moduleHits[name];
    for (const [lib, pats] of Object.entries(hits)) {
        console.log(`     [${lib}]`);
        for (const [pat, count] of Object.entries(pats)) {
            console.log(`       "${pat}" ×${count}`);
        }
    }
}

// 找命中最多的 DLL,然后查 SSL_read 等导出
const topHost = sorted.length > 0 && sorted[0][1] > 0 ? sorted[0][0] : null;
if (topHost) {
    console.log(`\n[+] TLS host module candidate: ${topHost}`);
    const hostMod = Process.findModuleByName(topHost);
    const tlsExportsToTry = [
        'SSL_read', 'SSL_write', 'SSL_read_ex', 'SSL_write_ex',
        'mbedtls_ssl_read', 'mbedtls_ssl_write',
        'wolfSSL_read', 'wolfSSL_write',
        'BIO_read', 'BIO_write',
        'tls12_decrypt_record', 'ssl3_read_bytes', 'tls_post_process_message',
    ];
    let foundCount = 0;
    for (const name of tlsExportsToTry) {
        const addr = hostMod.findExportByName(name);
        if (addr) {
            console.log(`  [FOUND] ${name} @ ${addr}  RVA=0x${addr.sub(hostMod.base).toString(16)}`);
            foundCount++;
            // 简单 hook 看签名
            try {
                Interceptor.attach(addr, {
                    onEnter(args) {
                        // 通用 TLS read 签名:read(SSL*, buf, len)
                        // hook on enter: save buf+len for onLeave
                        this.buf = args[1];
                        this.len = args[2];
                        this.fnName = name;
                    },
                    onLeave(retval) {
                        const n = retval.toInt32();
                        if (n <= 0) return;
                        try {
                            const bytes = this.buf.readByteArray(Math.min(n, 4096));
                            const u8 = new Uint8Array(bytes);
                            let asc = '';
                            for (let i = 0; i < u8.length; i++) {
                                const b = u8[i];
                                asc += (b >= 0x20 && b < 0x7f) ? String.fromCharCode(b) : '.';
                            }
                            const lwpIdx = asc.indexOf('LWP ');
                            if (lwpIdx === -1) return;
                            const head = asc.slice(lwpIdx, lwpIdx + 200).split('\x00')[0];
                            console.log(`\n[${ts()}] [TLS-${this.fnName}] returned ${n}B  LWP@+${lwpIdx}`);
                            console.log(`    head: ${head}`);
                            if (asc.length > lwpIdx + 200) {
                                console.log(`    body: ${asc.slice(lwpIdx + 200, Math.min(asc.length, lwpIdx + 700))}`);
                            }
                        } catch (e) {}
                    }
                });
            } catch (e) {
                console.log(`    [HOOK FAIL] ${name}: ${e.message || e}`);
            }
        }
    }
    if (foundCount === 0) {
        console.log(`  [!] No standard TLS exports found in ${topHost}`);
        console.log(`  [!] TLS library is likely stripped — needs static analysis next round`);
    }
}

// 改进的 recv hook,按 socket fd 分组
const ws2_32 = Process.findModuleByName('ws2_32.dll');
if (ws2_32) {
    const recvFn = ws2_32.findExportByName('recv');
    const wsaRecvFn = ws2_32.findExportByName('WSARecv');
    const sockStats = {};  // fd -> {count, totalBytes, sample}

    if (recvFn) {
        Interceptor.attach(recvFn, {
            onEnter(args) {
                this.sock = args[0].toInt32();
                this.buf = args[1];
            },
            onLeave(retval) {
                const n = retval.toInt32();
                if (n <= 0) return;
                if (!sockStats[this.sock]) sockStats[this.sock] = {count: 0, bytes: 0, samples: []};
                sockStats[this.sock].count++;
                sockStats[this.sock].bytes += n;
                if (sockStats[this.sock].samples.length < 2) {
                    try {
                        const bytes = this.buf.readByteArray(Math.min(n, 32));
                        const u8 = new Uint8Array(bytes);
                        const hex = Array.from(u8).map(b => ('0' + b.toString(16)).slice(-2)).join('');
                        sockStats[this.sock].samples.push(hex);
                    } catch (e) {}
                }
            }
        });
    }

    setInterval(() => {
        const lines = ['[stat ' + ts() + '] socket fd activity:'];
        for (const [fd, s] of Object.entries(sockStats).sort((a, b) => b[1].bytes - a[1].bytes).slice(0, 10)) {
            lines.push(`  fd=${fd}  recvs=${s.count}  bytes=${s.bytes}  first16B: ${(s.samples[0] || '').slice(0, 32)}`);
        }
        console.log(lines.join('\n'));
    }, 30000);
}

console.log('\n======================================================');
console.log('[*] 看启动诊断段判断 TLS 库 + 是否找到 SSL_read');
console.log('[*] 然后:手机发 "收到吗",看 [TLS-SSL_read] 段是否出现');
console.log('======================================================');
