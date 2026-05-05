/*
 * Qianniu Frida Probe v3 — Frida 17 兼容 + 鲁棒错误处理
 * =====================================================
 * v2 的问题:用了 Frida 16 的 Module.findExportByName(mod, exp) 双参数 API,
 *           Frida 17 把它删了,改成实例方法 + Module.findGlobalExportByName(exp)
 * v3 的改动:
 *   - findExp() 兼容 v16/v17/v18,自动选可用 API
 *   - 每个 hook 段独立 try/catch,一段挂掉不影响其他段
 *   - 模块未加载时自动延迟挂钩(LoadLibrary 钩子触发重试)
 *   - 启动时先打印进程模块清单,验证是否找到 aim.dll
 *
 * 用法:
 *   frida -p <PID-of-IM-process> -l probe_qianniu_v3.js
 *   或 frida -n AliWorkbench.exe -l probe_qianniu_v3.js  (单实例时)
 *
 * 优先目标:拿 SQLCipher key (一行 hook 就够)
 *           其他 C++ 方法 hook 是加分项
 */

'use strict';

// ============================================================================
// Frida 17 API 兼容层
// ============================================================================
function findExp(modName, expName) {
    // Try v17+: instance method on Module
    try {
        const m = Process.findModuleByName(modName);
        if (m && typeof m.findExportByName === 'function') {
            const r = m.findExportByName(expName);
            if (r) return r;
        }
    } catch (e) {}
    // Try v17+: global export search
    if (typeof Module.findGlobalExportByName === 'function') {
        try {
            const r = Module.findGlobalExportByName(expName);
            if (r) {
                // Optional: verify owning module matches
                const owner = Process.findModuleByAddress(r);
                if (!modName || (owner && owner.name.toLowerCase() === modName.toLowerCase())) {
                    return r;
                }
            }
        } catch (e) {}
    }
    // Try v16 legacy: Module.findExportByName(modName, expName)
    if (typeof Module.findExportByName === 'function' && Module.findExportByName.length >= 2) {
        try {
            const r = Module.findExportByName(modName, expName);
            if (r) return r;
        } catch (e) {}
    }
    return null;
}

function listModules() {
    const ms = Process.enumerateModules();
    return ms.map(m => `${m.name} @ ${m.base} size=0x${m.size.toString(16)}`);
}

function hex(buf, max) {
    max = max || 96;
    try {
        const len = Math.min(buf.byteLength, max);
        const u8 = new Uint8Array(buf.slice(0, len));
        let s = '';
        for (let i = 0; i < u8.length; i++) s += ('0' + u8[i].toString(16)).slice(-2);
        return s + (buf.byteLength > max ? `... (+${buf.byteLength - max})` : '');
    } catch (e) { return '<read err>'; }
}

function safeReadStr(p, max) {
    if (!p || p.isNull()) return null;
    try { return p.readUtf8String(max || 256); } catch (e) {}
    try { return p.readUtf16String(); } catch (e) {}
    return null;
}

function ts() { return new Date().toISOString().slice(11, 23); }

function safeRun(label, fn) {
    try { fn(); } catch (e) {
        console.log(`[!] ${label} threw: ${e}\n${e.stack || ''}`);
    }
}

// ============================================================================
// [A] SQLCipher key — primary goal
// ============================================================================
let sqliteHooked = false;
let lastDbPath = null;
const dbsSeen = new Set();

function hookSqliteOnce() {
    if (sqliteHooked) return true;
    const sqlite = Process.findModuleByName('sqlite3.dll');
    if (!sqlite) {
        console.log('[A] sqlite3.dll not loaded yet — will retry on LoadLibrary');
        return false;
    }
    console.log(`[A] sqlite3.dll @ ${sqlite.base} size=0x${sqlite.size.toString(16)}`);

    // sqlite3_open_v2 — track which DB is being opened
    safeRun('hook open_v2', () => {
        const fn = findExp('sqlite3.dll', 'sqlite3_open_v2');
        if (!fn) { console.log('  [A] sqlite3_open_v2 not found'); return; }
        Interceptor.attach(fn, {
            onEnter(args) {
                const path = safeReadStr(args[0]);
                lastDbPath = path;
                if (path && !dbsSeen.has(path)) {
                    dbsSeen.add(path);
                    console.log(`[DB.open] ${path}`);
                }
            }
        });
        console.log('  [A] hooked sqlite3_open_v2');
    });

    // sqlite3_open / open16 — older variants
    for (const nm of ['sqlite3_open', 'sqlite3_open16']) {
        safeRun(`hook ${nm}`, () => {
            const fn = findExp('sqlite3.dll', nm);
            if (!fn) return;
            Interceptor.attach(fn, {
                onEnter(args) {
                    const path = nm === 'sqlite3_open16'
                        ? (function(){ try { return args[0].readUtf16String(); } catch (e) { return null; } })()
                        : safeReadStr(args[0]);
                    lastDbPath = path;
                    if (path && !dbsSeen.has(path)) {
                        dbsSeen.add(path);
                        console.log(`[DB.open] ${path}  (${nm})`);
                    }
                }
            });
            console.log(`  [A] hooked ${nm}`);
        });
    }

    // sqlite3_key — THE GOAL
    safeRun('hook sqlite3_key', () => {
        const fn = findExp('sqlite3.dll', 'sqlite3_key');
        if (!fn) { console.log('  [A] !! sqlite3_key NOT FOUND in sqlite3.dll exports'); return; }
        Interceptor.attach(fn, {
            onEnter(args) {
                const keyLen = args[2].toInt32();
                let keyHex = '<null>', keyText = null;
                if (!args[1].isNull() && keyLen > 0 && keyLen <= 256) {
                    try { keyHex = hex(args[1].readByteArray(keyLen), 256); } catch (e) {}
                    try {
                        const s = args[1].readUtf8String(keyLen);
                        if (s && /^[\x20-\x7e]+$/.test(s)) keyText = s;
                    } catch (e) {}
                }
                console.log('\n========= [SQLCIPHER KEY] =========');
                console.log(`  db    : ${lastDbPath}`);
                console.log(`  keyLen: ${keyLen}`);
                console.log(`  hex   : ${keyHex}`);
                if (keyText) console.log(`  utf8  : ${JSON.stringify(keyText)}`);
                console.log('===================================\n');
            }
        });
        console.log('  [A] hooked sqlite3_key  ✅  (now open chats / re-login to trigger)');
    });

    safeRun('hook sqlite3_key_v2', () => {
        const fn = findExp('sqlite3.dll', 'sqlite3_key_v2');
        if (!fn) return;
        Interceptor.attach(fn, {
            onEnter(args) {
                const dbName = safeReadStr(args[1]);
                const keyLen = args[3].toInt32();
                const keyHex = (!args[2].isNull() && keyLen > 0 && keyLen <= 256)
                    ? hex(args[2].readByteArray(keyLen), 256) : '<null>';
                console.log(`\n[SQLCIPHER KEY v2]  zDb=${dbName}  len=${keyLen}  hex=${keyHex}\n`);
            }
        });
        console.log('  [A] hooked sqlite3_key_v2');
    });

    // sqlite3_exec — catches PRAGMA cipher_*
    safeRun('hook sqlite3_exec', () => {
        const fn = findExp('sqlite3.dll', 'sqlite3_exec');
        if (!fn) return;
        Interceptor.attach(fn, {
            onEnter(args) {
                const sql = safeReadStr(args[1], 512);
                if (sql && /pragma\s+(key|cipher|kdf|hmac|page_size)/i.test(sql)) {
                    console.log(`[A.pragma] ${sql.replace(/\s+/g, ' ').trim()}`);
                }
            }
        });
        console.log('  [A] hooked sqlite3_exec (filtering PRAGMA)');
    });

    sqliteHooked = true;
    return true;
}

// ============================================================================
// [B] String-xref locator for non-exported C++ methods  (优先级 < A)
// ============================================================================
const TARGETS = {
    SEND_MSG:    'alibaba::ark::AIMMsgServiceImpl::SendMessage',
    ON_RECEIVED: 'alibaba::ark::AIMMsgServiceImpl::OnReceived',
    INSERT_MSG:  'alibaba::ark::AIMMsgDBAccessor::InsertMsg',
    BULK_INSERT: 'alibaba::ark::AIMMsgDBAccessor::BulkInsertMsg',
    SYNC_NEW_MSG:'alibaba::ark::AIMMsgServiceImpl::SyncNewMsg',
};

function scanString(mod, str) {
    // Build pattern bytes (ASCII + null terminator)
    const bytes = [];
    for (let i = 0; i < str.length; i++) bytes.push(('0' + str.charCodeAt(i).toString(16)).slice(-2));
    bytes.push('00');
    const pattern = bytes.join(' ');
    try {
        const matches = Memory.scanSync(mod.base, mod.size, pattern);
        return matches && matches.length ? matches[0].address : null;
    } catch (e) { return null; }
}

function findFirstLeaXref(mod, targetAddr) {
    const out = [];
    const patterns = [
        '48 8d 05 ?? ?? ?? ??', '48 8d 0d ?? ?? ?? ??',
        '48 8d 15 ?? ?? ?? ??', '48 8d 1d ?? ?? ?? ??',
        '48 8d 25 ?? ?? ?? ??', '48 8d 2d ?? ?? ?? ??',
        '48 8d 35 ?? ?? ?? ??', '48 8d 3d ?? ?? ?? ??',
    ];
    for (const pat of patterns) {
        try {
            const matches = Memory.scanSync(mod.base, mod.size, pat);
            for (const m of matches) {
                let disp;
                try { disp = m.address.add(3).readS32(); } catch (e) { continue; }
                const tgt = m.address.add(7).add(disp);
                if (tgt.equals(targetAddr)) {
                    out.push(m.address);
                    if (out.length >= 4) return out;
                }
            }
        } catch (e) {}
    }
    return out;
}

function backwalkToFnStart(addr) {
    let p = addr;
    for (let i = 0; i < 0x600; i++) {
        try {
            const b = p.sub(1).readU8();
            const b2 = p.sub(2).readU8();
            if (b === 0xCC && b2 === 0xCC) {
                let q = p.sub(1);
                while (q.readU8() === 0xCC) q = q.sub(1);
                return q.add(1);
            }
            if (b === 0xC3) {
                let q = p.sub(1);
                while (q.readU8() === 0xCC) q = q.sub(1);
                return q.add(1);
            }
        } catch (e) {}
        p = p.sub(1);
    }
    return null;
}

function hookCppMethods() {
    const mod = Process.findModuleByName('aim.dll');
    if (!mod) {
        console.log('[B] aim.dll not loaded yet — skip (will retry)');
        return false;
    }
    console.log(`[B] aim.dll @ ${mod.base} size=0x${mod.size.toString(16)}`);
    for (const [tag, name] of Object.entries(TARGETS)) {
        safeRun(`locate ${tag}`, () => {
            const strAddr = scanString(mod, name);
            if (!strAddr) { console.log(`  [${tag}] FAIL: string not in module`); return; }
            const xrefs = findFirstLeaXref(mod, strAddr);
            if (!xrefs.length) { console.log(`  [${tag}] FAIL: no LEA xref to string`); return; }
            const fnStart = backwalkToFnStart(xrefs[0]);
            if (!fnStart) { console.log(`  [${tag}] FAIL: backwalk failed`); return; }
            const rva = fnStart.sub(mod.base);
            console.log(`  [${tag}] @ RVA 0x${rva.toString(16)}  xrefs=${xrefs.length}`);
            try {
                Interceptor.attach(fnStart, {
                    onEnter(args) {
                        console.log(`[${ts()}] [${tag}] this=${args[0]} a1=${args[1]} a2=${args[2]} a3=${args[3]}`);
                    }
                });
            } catch (e) {
                console.log(`    attach failed: ${e}`);
            }
        });
    }
    return true;
}

// ============================================================================
// [C] ACCS layer — already-known RVAs
// ============================================================================
let accsHooked = false;
function hookAccs() {
    if (accsHooked) return true;
    const mod = Process.findModuleByName('libaccs.dll');
    if (!mod) { console.log('[C] libaccs.dll not loaded yet'); return false; }
    console.log(`[C] libaccs.dll @ ${mod.base}`);
    const list = [
        { rva: 0x38a0, tag: 'ACCS.SEND',     name: 'ACCSClient::sendRequest' },
        { rva: 0x2750, tag: 'ACCS.REG_PUSH', name: 'ACCSClient::registerPushCb' },
        { rva: 0x2af0, tag: 'ACCS.REG_CONN', name: 'ACCSClient::registerConnectCb' },
        { rva: 0x2e40, tag: 'ACCS.BIND_USR', name: 'ACCSClient::bindUser' },
    ];
    for (const e of list) {
        safeRun(`hook ${e.name}`, () => {
            Interceptor.attach(mod.base.add(e.rva), {
                onEnter(args) {
                    console.log(`[${ts()}] [${e.tag}] this=${args[0]} a1=${args[1]} a2=${args[2]}`);
                }
            });
            console.log(`  hooked ${e.name} @ +0x${e.rva.toString(16)}`);
        });
    }
    accsHooked = true;
    return true;
}

// ============================================================================
// [D] Anti-anti-debug — minimal
// ============================================================================
function softenAntiDebug() {
    safeRun('IsDebuggerPresent', () => {
        const fn = findExp('kernel32.dll', 'IsDebuggerPresent');
        if (fn) {
            Interceptor.replace(fn, new NativeCallback(() => 0, 'int', []));
            console.log('[D] IsDebuggerPresent → 0');
        }
    });
    safeRun('CheckRemoteDebuggerPresent', () => {
        const fn = findExp('kernel32.dll', 'CheckRemoteDebuggerPresent');
        if (fn) {
            Interceptor.attach(fn, {
                onEnter(args) { this.out = args[1]; },
                onLeave() { try { if (this.out && !this.out.isNull()) this.out.writeInt(0); } catch (e) {} }
            });
            console.log('[D] CheckRemoteDebuggerPresent neutralized');
        }
    });
}

// ============================================================================
// [E] LoadLibrary watcher — install delayed hooks when modules load
// ============================================================================
function watchModuleLoads() {
    safeRun('LoadLibraryExW watch', () => {
        const fn = findExp('kernel32.dll', 'LoadLibraryExW');
        if (!fn) return;
        Interceptor.attach(fn, {
            onLeave(retval) {
                if (retval.isNull()) return;
                // Module loaded — try our deferred hooks
                if (!sqliteHooked && Process.findModuleByName('sqlite3.dll')) {
                    setImmediate(() => safeRun('retry hookSqlite', hookSqliteOnce));
                }
                if (!accsHooked && Process.findModuleByName('libaccs.dll')) {
                    setImmediate(() => safeRun('retry hookAccs', hookAccs));
                }
            }
        });
    });
    safeRun('LoadLibraryW watch', () => {
        const fn = findExp('kernel32.dll', 'LoadLibraryW');
        if (!fn) return;
        Interceptor.attach(fn, {
            onLeave(retval) {
                if (retval.isNull()) return;
                if (!sqliteHooked && Process.findModuleByName('sqlite3.dll')) {
                    setImmediate(() => safeRun('retry hookSqlite', hookSqliteOnce));
                }
                if (!accsHooked && Process.findModuleByName('libaccs.dll')) {
                    setImmediate(() => safeRun('retry hookAccs', hookAccs));
                }
            }
        });
    });
}

// ============================================================================
// main
// ============================================================================
console.log('======================================================');
console.log(' Qianniu Probe v3 — Frida 17 compatible');
console.log(`  pid=${Process.id}  arch=${Process.arch}  ptrSize=${Process.pointerSize}`);
console.log(`  Frida=${Frida.version}`);
console.log('======================================================');

// Print module diagnostic to verify we attached to the IM process
safeRun('module dump', () => {
    const all = Process.enumerateModules();
    const interesting = all.filter(m => /aim|MessageSDK|libaccs|Mtop|sqlite|libcef|qnbiz|AppBiz/i.test(m.name));
    console.log(`[DIAG] total modules=${all.length}`);
    console.log('[DIAG] IM-related modules in this process:');
    if (!interesting.length) {
        console.log('       (none — this process is probably NOT the IM core. Try another PID.)');
    } else {
        for (const m of interesting) console.log(`       ${m.name}  @ ${m.base}  size=0x${m.size.toString(16)}`);
    }
});

safeRun('softenAntiDebug', softenAntiDebug);
safeRun('watchModuleLoads', watchModuleLoads);
safeRun('hookSqlite (initial)', hookSqliteOnce);
safeRun('hookAccs (initial)', hookAccs);

// String-xref scan is heavier — defer 1.5s so module is fully mapped
setTimeout(() => {
    safeRun('hookCppMethods', hookCppMethods);
    console.log('\n[*] All initial hooks installed.');
    console.log('[*] Now in Qianniu: switch account / re-login to trigger sqlite3_key.');
    console.log('[*] Or open a new chat conversation — that may also trigger DB open.');
    console.log('[*] Watching for [SQLCIPHER KEY] output...\n');
}, 1500);
