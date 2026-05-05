/*
 * Qianniu Frida Probe
 * -------------------
 * 用法:
 *   1. pip install frida-tools
 *   2. 启动千牛并登录
 *   3. frida -n AliWorkbench.exe -l probe_qianniu.js
 *      (若多进程,先 frida-ps -ai | grep -i ali 找 PID,用 -p)
 *
 * 功能:
 *   [A] Hook sqlite3_key / sqlite3_key_v2 / sqlite3_open* — 打印 SQLCipher 密钥
 *   [B] 列出 aim.dll / MessageSDKBiz.dll / MessageSDKModel.dll 的导出函数
 *   [C] Hook WinHTTP / SChannel,粗略观察网络流量
 *   [D] 检测 CEF 是否有 --remote-debugging-port,以及监听端口
 *   [E] 反反调试:屏蔽 IsDebuggerPresent / CheckRemoteDebuggerPresent 上报
 *
 * 设计原则:轻量、被动观察,不主动修改业务流程,避免触发 AlibabaProtect。
 */

'use strict';

const TARGET_DLLS = [
    'sqlite3.dll',
    'aim.dll',
    'MessageSDKBiz.dll',
    'MessageSDKModel.dll',
    'libaccs.dll',
    'libcef.dll',
    'Mtop4Win.dll',
];

function hex(buf, max) {
    max = max || 64;
    try {
        const len = Math.min(buf.byteLength, max);
        const u8 = new Uint8Array(buf.slice(0, len));
        let s = '';
        for (let i = 0; i < u8.length; i++) {
            s += ('0' + u8[i].toString(16)).slice(-2);
        }
        return s + (buf.byteLength > max ? `... (+${buf.byteLength - max})` : '');
    } catch (e) {
        return '<read error>';
    }
}

function safeReadUtf8(p, max) {
    max = max || 256;
    try { return p.readUtf8String(max); } catch (e) { return null; }
}

// ---------- [A] SQLCipher key sniffing ----------
function hookSqlite() {
    const mod = Process.findModuleByName('sqlite3.dll');
    if (!mod) {
        console.log('[A] sqlite3.dll not loaded yet — will retry via Module.load callback');
        return false;
    }
    console.log(`[A] sqlite3.dll @ ${mod.base} size=${mod.size}`);

    const candidates = ['sqlite3_key', 'sqlite3_key_v2', 'sqlite3_rekey', 'sqlite3_rekey_v2'];
    for (const fn of candidates) {
        const addr = Module.findExportByName('sqlite3.dll', fn);
        if (!addr) continue;
        console.log(`[A] hooking ${fn} @ ${addr}`);
        Interceptor.attach(addr, {
            onEnter(args) {
                // _v2 signature: (db, zDbName, pKey, nKey)
                // bare signature: (db, pKey, nKey)
                const isV2 = fn.endsWith('_v2');
                const dbNamePtr = isV2 ? args[1] : NULL;
                const keyPtr = isV2 ? args[2] : args[1];
                const keyLen = (isV2 ? args[3] : args[2]).toInt32();

                let dbName = null;
                if (!dbNamePtr.isNull()) dbName = safeReadUtf8(dbNamePtr);
                let keyHex = '<null>';
                if (!keyPtr.isNull() && keyLen > 0 && keyLen < 4096) {
                    try { keyHex = hex(keyPtr.readByteArray(keyLen), 256); } catch (e) {}
                }
                console.log(`\n[KEY] ${fn} db=${dbName || '?'} keyLen=${keyLen}`);
                console.log(`      key(hex)=${keyHex}`);
                // attempt also as utf8 (sometimes key is a passphrase)
                if (!keyPtr.isNull() && keyLen > 0 && keyLen < 256) {
                    const s = safeReadUtf8(keyPtr, keyLen);
                    if (s) console.log(`      key(utf8)=${JSON.stringify(s)}`);
                }
            }
        });
    }

    // sqlite3_open / open16 / open_v2 — log every db file the process opens
    for (const fn of ['sqlite3_open', 'sqlite3_open16', 'sqlite3_open_v2']) {
        const addr = Module.findExportByName('sqlite3.dll', fn);
        if (!addr) continue;
        Interceptor.attach(addr, {
            onEnter(args) {
                const filename = fn === 'sqlite3_open16'
                    ? (function(){ try { return args[0].readUtf16String(); } catch(e){return null;} })()
                    : safeReadUtf8(args[0]);
                console.log(`[A.open] ${fn} → ${filename}`);
            }
        });
    }

    // PRAGMA cipher_* are often set via sqlite3_exec
    const exec = Module.findExportByName('sqlite3.dll', 'sqlite3_exec');
    if (exec) {
        Interceptor.attach(exec, {
            onEnter(args) {
                const sql = safeReadUtf8(args[1], 512);
                if (sql && /pragma\s+(key|cipher|kdf|hmac)/i.test(sql)) {
                    console.log(`[A.pragma] ${sql}`);
                }
            }
        });
    }

    return true;
}

// ---------- [B] enumerate IM module exports ----------
function dumpExports() {
    for (const name of TARGET_DLLS) {
        const mod = Process.findModuleByName(name);
        if (!mod) {
            console.log(`[B] ${name} not loaded`);
            continue;
        }
        const exps = Module.enumerateExportsSync(name);
        console.log(`\n[B] ${name} @ ${mod.base} size=0x${mod.size.toString(16)} exports=${exps.length}`);
        // print only the interesting ones — full list goes to file
        const interesting = exps.filter(e => /msg|message|send|recv|chat|conv|push|notif|key|cipher|encrypt|decrypt|login|auth|sign/i.test(e.name));
        for (const e of interesting.slice(0, 50)) {
            const rva = e.address.sub(mod.base);
            console.log(`    + ${e.name}  RVA=0x${rva.toString(16)}`);
        }
        if (interesting.length > 50) console.log(`    ... (+${interesting.length - 50} more)`);

        // also save full list to disk for offline analysis
        try {
            const path = `C:\\Users\\li\\Desktop\\curosr\\qianiu\\tools\\exports_${name}.txt`;
            const lines = exps.map(e => `${e.address.sub(mod.base).toString(16).padStart(8,'0')}  ${e.name}`);
            const f = new File(path, 'w');
            f.write(lines.join('\n'));
            f.close();
            console.log(`    [saved full list → ${path}]`);
        } catch (e) {
            console.log(`    [export dump file write failed: ${e}]`);
        }
    }
}

// ---------- [C] WinSock / WinHTTP / SChannel observation ----------
function hookNetwork() {
    // SChannel EncryptMessage / DecryptMessage — TLS plaintext
    const sch = Process.findModuleByName('schannel.dll') || Process.findModuleByName('sspicli.dll');
    if (sch) {
        // Just count for now, don't dump (too noisy). Could enable selective dump.
        let encCount = 0, decCount = 0;
        const enc = Module.findExportByName('schannel.dll', 'EncryptMessage');
        const dec = Module.findExportByName('schannel.dll', 'DecryptMessage');
        if (enc) Interceptor.attach(enc, { onEnter() { encCount++; } });
        if (dec) Interceptor.attach(dec, { onEnter() { decCount++; } });
        setInterval(() => {
            if (encCount + decCount > 0) {
                console.log(`[C.tls] SChannel enc=${encCount} dec=${decCount} (running totals)`);
            }
        }, 5000);
    }

    // WinHTTP — see HTTP requests
    const winhttpSend = Module.findExportByName('winhttp.dll', 'WinHttpSendRequest');
    if (winhttpSend) {
        Interceptor.attach(winhttpSend, {
            onEnter(args) {
                // hRequest is opaque, we can't easily get URL from it without prior hook of OpenRequest
                // Just count
            }
        });
    }
}

// ---------- [D] CEF remote debugging detection ----------
function detectCef() {
    const cef = Process.findModuleByName('libcef.dll');
    if (!cef) {
        console.log('[D] libcef.dll not loaded');
        return;
    }
    console.log(`[D] libcef.dll @ ${cef.base} size=0x${cef.size.toString(16)}`);

    // Hook GetCommandLineW / A to see launch args (find --remote-debugging-port)
    const getCmd = Module.findExportByName('kernel32.dll', 'GetCommandLineW');
    if (getCmd) {
        const ret = new NativeFunction(getCmd, 'pointer', [])();
        try {
            const cmdline = ret.readUtf16String();
            console.log(`[D.cmdline] ${cmdline}`);
            const m = /--remote-debugging-port[= ](\d+)/.exec(cmdline);
            if (m) console.log(`[D] !!! CEF debug port = ${m[1]} — open http://localhost:${m[1]} in Chrome`);
            else  console.log(`[D] CEF debug port NOT enabled in this process. To enable, append --remote-debugging-port=9222 to AliWorkbench.exe shortcut.`);
        } catch (e) {}
    }

    // Try common CEF init exports — log when CEF child process registers
    const initSubproc = Module.findExportByName('libcef.dll', 'cef_execute_process');
    if (initSubproc) {
        console.log(`[D] cef_execute_process @ ${initSubproc} (subprocess entry)`);
    }
}

// ---------- [E] anti-anti-debug ----------
function softenAntiDebug() {
    // Make IsDebuggerPresent always return 0
    const isDbg = Module.findExportByName('kernel32.dll', 'IsDebuggerPresent');
    if (isDbg) {
        Interceptor.replace(isDbg, new NativeCallback(() => 0, 'int', []));
        console.log('[E] IsDebuggerPresent → 0');
    }
    const remoteDbg = Module.findExportByName('kernel32.dll', 'CheckRemoteDebuggerPresent');
    if (remoteDbg) {
        Interceptor.attach(remoteDbg, {
            onEnter(args) { this.out = args[1]; },
            onLeave(retval) {
                if (this.out && !this.out.isNull()) {
                    try { this.out.writeInt(0); } catch (e) {}
                }
            }
        });
        console.log('[E] CheckRemoteDebuggerPresent neutralized');
    }
    // NtQueryInformationProcess ProcessDebugPort / DebugFlags — let it be for now to avoid
    // conflicting with AlibabaProtect's own checks
}

// ---------- main ----------
console.log('==========================================');
console.log(' Qianniu Probe — passive observation only');
console.log('==========================================');
console.log(`Process: ${Process.id}  Arch: ${Process.arch}  PointerSize: ${Process.pointerSize}`);

softenAntiDebug();

if (!hookSqlite()) {
    // sqlite3.dll loaded later — use ModuleLoader
    const moduleLoader = Module.findExportByName('kernel32.dll', 'LoadLibraryW');
    if (moduleLoader) {
        Interceptor.attach(moduleLoader, {
            onLeave(retval) {
                if (Process.findModuleByName('sqlite3.dll')) {
                    setTimeout(() => { try { hookSqlite(); } catch (e) {} }, 100);
                }
            }
        });
    }
}

setTimeout(() => {
    dumpExports();
    detectCef();
    hookNetwork();
    console.log('\n[*] Probes installed. Now use Qianniu — open chat, send/receive messages.');
    console.log('[*] Watch this console. SQLite key dumps will appear on next DB open.');
    console.log('[*] If no key appears, force a re-login or restart Qianniu while this script is attached.');
}, 1500);
