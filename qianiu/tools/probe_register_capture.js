/*
 * Capture registerPushCb / register* calls in libaccs to find 9.97's true
 * inbound handler.
 *
 * libaccs.dll is byte-identical between 9.96 and 9.97 — registerPushCb at
 * 0x2750 still has signature:
 *     void registerPushCb(this, const char* svc, MessageReceiveCallback* cb)
 *
 * When aim.dll 9.97 boots (or relogs), it calls this with the cb pointer
 * to whatever it wants invoked on inbound messages. That cb pointer = the
 * new push handler we've been hunting.
 *
 * Hooks:
 *   - 0x2750  registerPushCb
 *   - 0x2af0  registerConnectCb
 *   - 0x2ada0 internal register helper
 *   - 0x2b40  bindApp
 *   - 0x2e40  bindUser
 * (5 hooks, within AlibabaProtect budget per memory)
 *
 * Usage:
 *   1. Live attach:    just attach to running PID, then **log out and log back
 *      in** in Qianniu (shop account). Re-login should retrigger registration.
 *   2. Spawn mode:     if (1) doesn't catch, kill Qianniu and run:
 *        frida -f "D:\软件安装\千牛\9.97.00N\AliWorkbench.exe" \
 *              -l tools/probe_register_capture.js --runtime=v8
 */

'use strict';

const HOOKS = {
    registerPushCb:    0x2750,
    registerConnectCb: 0x2af0,
    internal_2ada0:    0x2ada0,
    bindApp:           0x2b40,
    bindUser:          0x2e40,
};

function safeReadCString(p, max) {
    try { return p.readCString(max || 80); } catch (e) { return null; }
}

function describePtr(p) {
    if (!p || p.isNull()) return 'null';
    const mod = Process.findModuleByAddress(p);
    if (mod) return `${mod.name}+0x${p.sub(mod.base).toString(16)}`;
    return p.toString();
}

// spawn 模式下 libaccs.dll 是动态加载,需要等它出现再装 hook
let totalHits = 0;
let installed = false;

function installHooks(libaccs) {
    if (installed) return;
    installed = true;
    console.log('[+] libaccs.dll @ ' + libaccs.base + '  size=0x' + libaccs.size.toString(16));

    for (const [name, rva] of Object.entries(HOOKS)) {
        try {
            Interceptor.attach(libaccs.base.add(rva), {
                onEnter(args) {
                    totalHits++;
                    const t = new Date().toISOString().slice(11, 23);
                    console.log(`\n[${t}] [HIT ${name} @ libaccs+0x${rva.toString(16)}]  hit#${totalHits}`);
                    // Print this + first 4 args (with module:rva resolution where possible)
                    for (let i = 0; i <= 4; i++) {
                        const a = args[i];
                        let info = describePtr(a);
                        // Try as C string for arg1 (often service name like "accs-impaas")
                        if (i === 1 || i === 2) {
                            const s = safeReadCString(a, 100);
                            if (s && s.length > 1 && /^[\x20-\x7e]+$/.test(s)) {
                                info += `  cstr="${s}"`;
                            }
                        }
                        console.log(`  args[${i}] = ${a}  ${info}`);
                    }
                    // Specifically for registerPushCb: args[2] is the callback function pointer
                    if (name === 'registerPushCb') {
                        const cb = args[2];
                        const cbInfo = describePtr(cb);
                        console.log(`\n  ★★★ CALLBACK CAPTURED ★★★`);
                        console.log(`      cb = ${cb}`);
                        console.log(`      cb located in: ${cbInfo}`);
                        console.log(`      ↑ this is the new push handler in 9.97 ↑`);
                        // Read first 32 bytes of the callback function to verify it's code
                        try {
                            const buf = cb.readByteArray(32);
                            if (buf) {
                                const hex = Array.from(new Uint8Array(buf)).map(b => b.toString(16).padStart(2, '0')).join(' ');
                                console.log(`      cb prologue (32B): ${hex}`);
                            }
                        } catch (e) {}
                    }
                }
            });
            console.log(`[+] hooked ${name} @ libaccs+0x${rva.toString(16)}`);
        } catch (e) {
            console.log(`[!] hook ${name} failed: ${e.message || e}`);
        }
    }

    console.log('\n[*] hooks installed; spawn 模式下登录千牛即应触发 registerPushCb');
    console.log('[*] live attach 模式下需要切账号/重登/网络抖动来触发');
}

// 启动时尝试一次,没加载到就轮询
const initial = Process.findModuleByName('libaccs.dll');
if (initial) {
    console.log('[+] libaccs.dll already loaded at spawn time');
    installHooks(initial);
} else {
    console.log('[*] libaccs.dll not loaded yet (normal at spawn time) — polling every 100ms...');
    let polls = 0;
    const timer = setInterval(() => {
        polls++;
        const m = Process.findModuleByName('libaccs.dll');
        if (m) {
            clearInterval(timer);
            console.log('[+] libaccs.dll loaded after ' + polls + ' polls (~' + (polls * 100) + 'ms)');
            installHooks(m);
        } else if (polls % 50 === 0) {
            console.log('[wait] libaccs.dll still not loaded after ' + polls + ' polls (' + (polls * 100) + 'ms)');
        }
        // 超过 60 秒还没加载就放弃
        if (polls > 600) {
            clearInterval(timer);
            console.log('[FATAL] libaccs.dll never loaded after 60s — wrong process or 9.97 unloaded it');
        }
    }, 100);
}
