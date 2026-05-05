/*
 * Qianniu Frida Probe v2 — TARGETED
 * ==================================
 * 基于 v1 静态分析结果定向 Hook。已知:
 *   - aim.dll 用 SQLCipher (import sqlite3_key)
 *   - C++ 命名空间 alibaba::ark:: (IM 业务) + gaea::lwp:: (网络协议)
 *   - 关键类: AIMMsgServiceImpl / AIMMsgDBAccessor / AIMMsgNotify / IMConvServiceImpl
 *   - 协议模型: impaas::UserMessageModel / SendResultModel / ListUserMessageResultModel
 *   - libaccs.dll 直接导出 ACCSClient::sendRequest / registerPushCb (mangled)
 *   - 进程通常会日志输出方法全名,如 "alibaba::ark::AIMMsgServiceImpl::SendMessage"
 *     → 通过 string-xref 反查未导出方法的地址
 *
 * 用法:
 *   frida -n AliWorkbench.exe -l probe_qianniu_v2.js
 *   或: frida -p <pid> -l probe_qianniu_v2.js
 *
 * 输出:
 *   [KEY]   SQLCipher 密钥 (复制 hex 喂给 read_qn_db.py)
 *   [DB]    每次 sqlite3_open_v2 调用,知道用了哪些库
 *   [SEND]  AIMMsgServiceImpl::SendMessage 调用 (this 指针 + 时间戳)
 *   [RECV]  AIMMsgServiceImpl::OnReceived
 *   [INSERT] AIMMsgDBAccessor::InsertMsg (DB 写入,可拿明文消息)
 *   [ACCS]  网络层收发原始包(粗略观察)
 *
 * 设计原则:被动观察,不调用反 hook,与 AlibabaProtect 共存。
 */

'use strict';

// ============================================================================
// 配置 — 要 hook 的 C++ 方法全限定名 (用作 string-xref key)
// ============================================================================
const TARGETS = {
    // 核心收发(强信号)
    SEND_MSG:      'alibaba::ark::AIMMsgServiceImpl::SendMessage',
    ON_RECEIVED:   'alibaba::ark::AIMMsgServiceImpl::OnReceived',
    HANDLE_OK:     'alibaba::ark::AIMMsgServiceImpl::HandleSendMsgSuccess',
    HANDLE_FAIL:   'alibaba::ark::AIMMsgServiceImpl::HandleSendMsgFailure',
    // DB 写入(明文落地点)
    INSERT_MSG:    'alibaba::ark::AIMMsgDBAccessor::InsertMsg',
    BULK_INSERT:   'alibaba::ark::AIMMsgDBAccessor::BulkInsertMsg',
    BULK_QUERY:    'alibaba::ark::AIMMsgDBAccessor::BulkQueryMessage',
    // 监听器注册(理论上可注入回调)
    ADD_LISTENER:  'alibaba::ark::AIMMsgNotify::AddMsgListener',
    // 会话变化
    SYNC_NEW_MSG:  'alibaba::ark::AIMMsgServiceImpl::SyncNewMsg',
    // 网络底层(粗信号)
    LWP_RECV:      'gaea::lwp::LwpConnection::DidRecvOnConnection',
    LWP_SEND:      'gaea::lwp::LwpConnection::Send',
    ACCS_RECV:     'gaea::lwp::AccsVirtualSocket::__DidRecvAccsBuf',
    ACCS_SEND:     'gaea::lwp::AccsVirtualSocket::SendData',
};

const HOOK_MODULES = ['aim.dll'];

// ============================================================================
// 工具函数
// ============================================================================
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
    try { return p.readUtf8String(max || 256); } catch (e) { return null; }
}
function ts() { return new Date().toISOString().slice(11, 23); }

// ============================================================================
// String-xref 定位:在模块 .rdata 找字符串,在 .text 找其引用,反推函数起始
// ============================================================================
function findStringInModule(mod, str) {
    // Search in .rdata section
    const ranges = Process.enumerateRanges({ protection: 'r--', coalesce: true })
        .filter(r => r.base.compare(mod.base) >= 0 && r.base.add(r.size).compare(mod.base.add(mod.size)) <= 0);
    const needle = Memory.allocUtf8String(str);
    const needleLen = str.length + 1; // include null terminator
    for (const r of ranges) {
        try {
            const matches = Memory.scanSync(r.base, r.size, needle.readByteArray(needleLen).map(b => ('0'+b.toString(16)).slice(-2)).join(' '));
            if (matches && matches.length) return matches[0].address;
        } catch (e) {}
    }
    // Fallback: scan whole module readable memory using a simpler pattern
    try {
        const pattern = Array.from(new Uint8Array(needle.readByteArray(needleLen)))
            .map(b => ('0'+b.toString(16)).slice(-2)).join(' ');
        const m = Memory.scanSync(mod.base, mod.size, pattern);
        if (m && m.length) return m[0].address;
    } catch (e) {}
    return null;
}

function findFirstXrefToAddr(mod, targetAddr) {
    // x64: lea reg, [rip + disp32]   bytes: 48 8d ?? ??  + 4-byte disp
    // We scan .text for `48 8D 05/0D/15/1D/25/2D/35/3D ?? ?? ?? ??` and check rip+disp == targetAddr
    const textBase = mod.base;
    const textSize = mod.size;
    const out = [];
    // Use Memory.scan with pattern for `48 8D ?5` style — wildcards on the second byte are tricky
    // We brute-force with smaller scans on common LEA forms
    const patterns = [
        '48 8d 05 ?? ?? ?? ??', '48 8d 0d ?? ?? ?? ??',
        '48 8d 15 ?? ?? ?? ??', '48 8d 1d ?? ?? ?? ??',
        '48 8d 25 ?? ?? ?? ??', '48 8d 2d ?? ?? ?? ??',
        '48 8d 35 ?? ?? ?? ??', '48 8d 3d ?? ?? ?? ??',
    ];
    for (const pat of patterns) {
        try {
            const matches = Memory.scanSync(textBase, textSize, pat);
            for (const m of matches) {
                const dispAddr = m.address.add(3);
                let disp;
                try { disp = dispAddr.readS32(); } catch (e) { continue; }
                const rip = m.address.add(7);
                const tgt = rip.add(disp);
                if (tgt.equals(targetAddr)) {
                    out.push(m.address);
                    if (out.length >= 4) return out;  // first few are enough
                }
            }
        } catch (e) {}
    }
    return out;
}

function backwalkToFunctionStart(addr, maxBack) {
    // Heuristic: walk back until we hit `CC` padding (INT3) or a typical prologue.
    // x64 prologue patterns: 48 89 5C 24 .., 40 53/55/56/57, 48 83 EC ??
    maxBack = maxBack || 0x400;
    let p = addr;
    for (let i = 0; i < maxBack; i++) {
        try {
            const b0 = p.sub(1).readU8();
            const b1 = p.sub(2).readU8();
            // Typical previous-function-end: CC CC CC ... or ret (C3)
            if (b0 === 0xCC && b1 === 0xCC) {
                // Find the first non-CC byte going forward — that's likely the function start
                let q = p.sub(1);
                while (q.readU8() === 0xCC) q = q.sub(1);
                return q.add(1);
            }
            if (b0 === 0xC3) {
                let q = p.sub(1);
                // skip alignment NOPs / INT3 if any
                while (q.readU8() === 0xCC) q = q.sub(1);
                return q.add(1);
            }
        } catch (e) {}
        p = p.sub(1);
    }
    return null;
}

function locateMethod(mod, methodFullName) {
    const strAddr = findStringInModule(mod, methodFullName);
    if (!strAddr) return { found: false, reason: 'string not found' };
    const xrefs = findFirstXrefToAddr(mod, strAddr);
    if (!xrefs.length) return { found: false, reason: 'no xref', strAddr };
    // First xref is usually inside the method that logs its own name on entry
    const fnStart = backwalkToFunctionStart(xrefs[0]);
    return {
        found: !!fnStart,
        strAddr,
        xrefCount: xrefs.length,
        firstXref: xrefs[0],
        fnStart,
        rva: fnStart ? fnStart.sub(mod.base) : null,
    };
}

// ============================================================================
// [A] SQLCipher key sniffing — primary goal
// ============================================================================
function hookSqlite() {
    const sqlite = Process.findModuleByName('sqlite3.dll');
    if (!sqlite) {
        console.log('[A] sqlite3.dll not loaded yet');
        return false;
    }
    console.log(`[A] sqlite3.dll @ ${sqlite.base}`);

    let lastDbPath = null;

    const openV2 = Module.findExportByName('sqlite3.dll', 'sqlite3_open_v2');
    if (openV2) {
        Interceptor.attach(openV2, {
            onEnter(args) {
                lastDbPath = safeReadStr(args[0]);
                console.log(`[DB.open] ${lastDbPath}`);
            }
        });
    }

    const keyFn = Module.findExportByName('sqlite3.dll', 'sqlite3_key');
    if (keyFn) {
        Interceptor.attach(keyFn, {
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
                console.log(`\n========= [SQLCIPHER KEY] =========`);
                console.log(`  db    : ${lastDbPath}`);
                console.log(`  keyLen: ${keyLen}`);
                console.log(`  hex   : ${keyHex}`);
                if (keyText) console.log(`  utf8  : ${JSON.stringify(keyText)}`);
                console.log(`====================================\n`);
            }
        });
        console.log('[A] hooked sqlite3_key');
    }

    const keyV2 = Module.findExportByName('sqlite3.dll', 'sqlite3_key_v2');
    if (keyV2) {
        Interceptor.attach(keyV2, {
            onEnter(args) {
                const dbName = safeReadStr(args[1]);
                const keyLen = args[3].toInt32();
                const keyHex = (!args[2].isNull() && keyLen > 0 && keyLen <= 256)
                    ? hex(args[2].readByteArray(keyLen), 256) : '<null>';
                console.log(`\n[SQLCIPHER KEY v2]  zDb=${dbName}  len=${keyLen}  hex=${keyHex}\n`);
            }
        });
    }

    // Catch PRAGMA cipher_*
    const exec = Module.findExportByName('sqlite3.dll', 'sqlite3_exec');
    if (exec) {
        Interceptor.attach(exec, {
            onEnter(args) {
                const sql = safeReadStr(args[1], 512);
                if (sql && /pragma\s+(key|cipher|kdf|hmac|page_size)/i.test(sql)) {
                    console.log(`[A.pragma] ${sql.replace(/\s+/g, ' ').trim()}`);
                }
            }
        });
    }
    return true;
}

// ============================================================================
// [B] Locate + hook C++ methods via string-xref
// ============================================================================
function hookByStringXref() {
    for (const modName of HOOK_MODULES) {
        const mod = Process.findModuleByName(modName);
        if (!mod) {
            console.log(`[B] ${modName} not loaded — will retry later`);
            continue;
        }
        console.log(`\n[B] locating C++ methods in ${modName} via string-xref...`);
        for (const [tag, fullName] of Object.entries(TARGETS)) {
            const r = locateMethod(mod, fullName);
            if (!r.found) {
                console.log(`  [${tag}] FAIL: ${r.reason}  (${fullName})`);
                continue;
            }
            console.log(`  [${tag}] @ RVA 0x${r.rva.toString(16)}  (xrefs=${r.xrefCount})  ${fullName}`);

            try {
                Interceptor.attach(r.fnStart, {
                    onEnter(args) {
                        // C++ thiscall on x64 Windows: rcx=this, rdx,r8,r9 = first three args
                        const thisP = args[0];
                        const a1 = args[1], a2 = args[2], a3 = args[3];
                        // Heuristic: if a1 looks like a pointer to a struct, peek first 8 bytes
                        let preview = '';
                        try {
                            if (!a1.isNull()) preview = hex(a1.readByteArray(32), 32);
                        } catch (e) {}
                        console.log(`[${ts()}] [${tag}] this=${thisP} a1=${a1} a2=${a2} a3=${a3} preview=${preview}`);
                    }
                });
            } catch (e) {
                console.log(`    attach failed: ${e}`);
            }
        }
    }
}

// ============================================================================
// [C] ACCS network layer (libaccs.dll exports ACCSClient::* directly)
// ============================================================================
function hookAccs() {
    const mod = Process.findModuleByName('libaccs.dll');
    if (!mod) { console.log('[C] libaccs.dll not loaded'); return; }
    console.log(`[C] libaccs.dll @ ${mod.base}`);

    const accsExports = [
        { rva: 0x38a0, name: 'ACCSClient::sendRequest', tag: 'ACCS.SEND' },
        { rva: 0x2750, name: 'ACCSClient::registerPushCb', tag: 'ACCS.REG_PUSH' },
        { rva: 0x2af0, name: 'ACCSClient::registerConnectCb', tag: 'ACCS.REG_CONN' },
        { rva: 0x2b40, name: 'ACCSClient::bindApp', tag: 'ACCS.BIND_APP' },
        { rva: 0x2e40, name: 'ACCSClient::bindUser', tag: 'ACCS.BIND_USER' },
    ];
    for (const e of accsExports) {
        try {
            Interceptor.attach(mod.base.add(e.rva), {
                onEnter(args) {
                    console.log(`[${ts()}] [${e.tag}] this=${args[0]} a1=${args[1]} a2=${args[2]}`);
                }
            });
            console.log(`  hooked ${e.name} @ RVA 0x${e.rva.toString(16)}`);
        } catch (err) {
            console.log(`  ${e.name}: ${err}`);
        }
    }
}

// ============================================================================
// [D] Anti-anti-debug — soft (only neutralize trivial checks)
// ============================================================================
function softenAntiDebug() {
    try {
        const isDbg = Module.findExportByName('kernel32.dll', 'IsDebuggerPresent');
        if (isDbg) Interceptor.replace(isDbg, new NativeCallback(() => 0, 'int', []));
    } catch (e) {}
    try {
        const remoteDbg = Module.findExportByName('kernel32.dll', 'CheckRemoteDebuggerPresent');
        if (remoteDbg) Interceptor.attach(remoteDbg, {
            onEnter(args) { this.out = args[1]; },
            onLeave() { try { if (this.out && !this.out.isNull()) this.out.writeInt(0); } catch (e) {} }
        });
    } catch (e) {}
    console.log('[D] anti-debug softened (IsDebuggerPresent / CheckRemoteDebuggerPresent)');
}

// ============================================================================
// main
// ============================================================================
console.log('======================================================');
console.log(' Qianniu Probe v2 — Targeted Hooks');
console.log(`  pid=${Process.id}  arch=${Process.arch}`);
console.log('======================================================');

softenAntiDebug();

// Try immediately + retry on module load
function tryAll() {
    hookSqlite();
    hookByStringXref();
    hookAccs();
}

tryAll();

// Retry once after a delay in case modules load late
setTimeout(() => {
    console.log('\n[*] retry pass after 2s (catches modules loaded after init)');
    tryAll();
    console.log('\n[*] All probes installed. Now use Qianniu — open chat, send/receive.');
    console.log('[*] First DB open will print [SQLCIPHER KEY] — copy the hex.');
    console.log('[*] If no key shows: log out and log back in to force re-init.');
}, 2000);
