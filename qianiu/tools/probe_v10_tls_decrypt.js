/*
 * Qianniu v10 — Hook TLS decrypt layer
 * ======================================
 * v9 之前 19 轮验证:aim.dll 内部 receive 回调是非导出虚函数,
 *   string-xref 在 9.96 release build 死,vtable 扫描需要先找类实例。
 *
 * v10 完全绕过 C++ 层,直接打 TLS 解密层:
 *   - 千牛 ACCS 走 TLS over TCP (msgacs.m.taobao.com)
 *   - Windows 程序 TLS 多用 SChannel (schannel.dll)
 *   - hook DecryptMessage 拿到解密后的明文 LWP 帧
 *   - 内容过滤 "LWP " 前缀,只输出 ACCS 流量
 *
 * 优势:
 *   - 不依赖任何千牛内部 C++ 类
 *   - 看到所有方向(in / out)的 LWP 帧
 *   - 千牛升级不影响
 *
 * 风险:
 *   - schannel hook 通常 AlibabaProtect 不管(系统 DLL)
 *   - 解密数据量大,需要内容过滤防刷屏
 */

'use strict';

function ts() { return new Date().toISOString().slice(11, 23); }

const SCHANNEL_DLL = 'schannel.dll';
const SSPICLI_DLL = 'sspicli.dll';

// SecBufferDesc / SecBuffer 结构(Win SDK)
//   SecBufferDesc { ULONG ulVersion; ULONG cBuffers; PSecBuffer pBuffers; }
//   SecBuffer     { ULONG cbBuffer; ULONG BufferType; PVOID pvBuffer; }
// BufferType 常量
const SECBUFFER_DATA = 1;
const SECBUFFER_TOKEN = 2;
const SECBUFFER_STREAM_HEADER = 7;
const SECBUFFER_STREAM_TRAILER = 6;

function findExp(modName, expName) {
    try {
        const m = Process.findModuleByName(modName);
        if (m) {
            const r = m.findExportByName(expName);
            if (r) return r;
        }
    } catch (e) {}
    if (typeof Module.findGlobalExportByName === 'function') {
        try { return Module.findGlobalExportByName(expName); } catch (e) {}
    }
    return null;
}

console.log('======================================================');
console.log(' Qianniu v10 — TLS decrypt hook (schannel)');
console.log(`  pid=${Process.id}  Frida=${Frida.version}`);
console.log('======================================================');

// 找 DecryptMessage / EncryptMessage 实现
const decryptMsg = findExp(SCHANNEL_DLL, 'DecryptMessage')
                || findExp(SSPICLI_DLL, 'DecryptMessage')
                || findExp('secur32.dll', 'DecryptMessage');
const encryptMsg = findExp(SCHANNEL_DLL, 'EncryptMessage')
                || findExp(SSPICLI_DLL, 'EncryptMessage')
                || findExp('secur32.dll', 'EncryptMessage');

console.log(`[+] DecryptMessage @ ${decryptMsg}`);
console.log(`[+] EncryptMessage @ ${encryptMsg}\n`);

if (!decryptMsg) {
    console.log('[FATAL] DecryptMessage not found — hook impossible');
} else {
    let inCount = 0, outCount = 0;
    let interestingIn = 0, interestingOut = 0;

    // 通用 SecBufferDesc 处理
    function processBufferDesc(pDesc, isInbound) {
        if (!pDesc || pDesc.isNull()) return null;
        try {
            const cBuffers = pDesc.add(4).readU32();
            const pBuffers = pDesc.add(8).readPointer();
            if (cBuffers === 0 || pBuffers.isNull()) return null;

            // SecBuffer 是 16 字节 (cbBuffer=4, BufferType=4, padding=4 maybe, pvBuffer=ptr)
            // 实际 Win64 上结构为 { ULONG cbBuffer; ULONG BufferType; PVOID pvBuffer; } = 4+4+8=16, with alignment maybe 8+8 = 16
            const SECBUFFER_SIZE = 16;
            for (let i = 0; i < Math.min(cBuffers, 8); i++) {
                const buf = pBuffers.add(i * SECBUFFER_SIZE);
                const cbBuffer = buf.readU32();
                const bufType = buf.add(4).readU32();
                const pvBuffer = buf.add(8).readPointer();
                if (bufType !== SECBUFFER_DATA) continue;
                if (cbBuffer === 0 || pvBuffer.isNull()) continue;
                if (cbBuffer > 65536) continue;  // skip huge buffers

                let bytes;
                try { bytes = pvBuffer.readByteArray(Math.min(cbBuffer, 4096)); }
                catch (e) { continue; }
                const u8 = new Uint8Array(bytes);
                let asc = '';
                for (let j = 0; j < u8.length; j++) {
                    const b = u8[j];
                    asc += (b >= 0x20 && b < 0x7f) ? String.fromCharCode(b) : '.';
                }
                // 内容过滤:只看含 "LWP " 的(ACCS 流量)
                const lwpIdx = asc.indexOf('LWP ');
                if (lwpIdx === -1) continue;
                if (isInbound) interestingIn++; else interestingOut++;
                const tag = isInbound ? 'IN' : 'OUT';
                const t = ts();
                const head = asc.slice(lwpIdx, Math.min(asc.length, lwpIdx + 200))
                                .split('\x00')[0]
                                .replace(/\.\.\.+/g, '...');
                console.log(`\n[${t}] [TLS-${tag}] cbBuffer=${cbBuffer} type=${bufType}`);
                console.log(`    head: ${head.slice(0, 200)}`);
                // 同时打印 200~600 字节(LWP body 区域)
                if (asc.length > lwpIdx + 200) {
                    const body = asc.slice(lwpIdx + 200, Math.min(asc.length, lwpIdx + 600));
                    console.log(`    body: ${body}`);
                }
            }
        } catch (e) {}
    }

    Interceptor.attach(decryptMsg, {
        onEnter(args) {
            this.pMessage = args[1];
        },
        onLeave(retval) {
            inCount++;
            if (retval.toInt32() === 0) {  // SEC_E_OK
                processBufferDesc(this.pMessage, true);
            }
        }
    });
    console.log('[+] hooked DecryptMessage (inbound side)');

    if (encryptMsg) {
        Interceptor.attach(encryptMsg, {
            onEnter(args) {
                this.pMessage = args[1];
            },
            onLeave(retval) {
                outCount++;
                // EncryptMessage 输入是明文,输出会被覆盖为密文
                // 所以 onEnter 时是明文 — 我们已经存了 pMessage
                // 在 onLeave 时再读已经是密文,得在 onEnter 时立刻读
                // 这里改成 onEnter 处理(下面)
            }
        });
        // 改为 onEnter 处理 EncryptMessage,因为输入是明文
        Interceptor.attach(encryptMsg, {
            onEnter(args) {
                processBufferDesc(args[1], false);
            }
        });
        console.log('[+] hooked EncryptMessage (outbound side, onEnter)');
    }

    setInterval(() => {
        console.log(`[stat ${ts()}] decrypt=${inCount} (LWP=${interestingIn})  encrypt=${outCount} (LWP=${interestingOut})`);
    }, 30000);

    console.log('\n======================================================');
    console.log('[*] 操作:');
    console.log('[*]   1. 静止 30 秒(看 stat 行,LWP 计数应该有几个)');
    console.log('[*]   2. ★ 手机给店铺发 "收到吗" — 期望 [TLS-IN] 出现');
    console.log('[*]   3. 店铺发 "测试abc" — 期望 [TLS-OUT] 出现');
    console.log('[*]   4. 同时旧的 [SEND] hook 也会 fire');
    console.log('======================================================');
}
