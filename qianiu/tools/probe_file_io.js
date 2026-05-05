/*
 * Qianniu File I/O Tracer — locate libaim host DLL
 * =================================================
 * 思路:libaim 写 im.sqlite 时一定走 Windows API CreateFileW + WriteFile。
 *       hook 这两个 API,过滤 "im.sqlite" / "message-" / "libaim" 路径,
 *       dump 调用栈 — 调用栈里第一个非系统模块就是 libaim 宿主 DLL。
 *
 * 配套 find_libaim_host.py 静态分析,从两路定位宿主。
 *
 * 用法:
 *   frida -p <PID> -l probe_file_io.js
 *
 * 输出:
 *   [OPEN]   <path>   stack symbol info
 *   [WRITE]  <path>   <bytes>   stack symbol info
 *   [READ]   <path>   <bytes>   stack symbol info
 *   [SYNC]   <path>   stack symbol info
 *
 * 关键字段:
 *   stack 里出现的 module name(非 ntdll/kernel32/win* 等系统模块)
 *   就是真正的 caller — 那个 DLL 就是我们要找的宿主
 */

'use strict';

// ============================================================================
// 配置
// ============================================================================
// 文件名/路径包含这些子串时打印
const PATH_FILTERS = [
    'im.sqlite',
    'libaim',
    'message-',
    'conversation-',
    'sync.sqlite',
    'aliwangwang',  // 兜底:任何千牛数据目录写入
];

// 系统模块前缀 — 调用栈分析时跳过
const SYS_MODULE_PATTERNS = [
    /^ntdll/i, /^kernel/i, /^kernelbase/i, /^win32u/i, /^msvcr/i, /^msvcp/i,
    /^vcruntime/i, /^ucrtbase/i, /^api-ms-/i, /^combase/i, /^ole32/i,
    /^rpcrt4/i, /^advapi/i, /^sechost/i, /^crypt/i, /^ws2_/i, /^bcrypt/i,
];

const OUT_FILE = 'c:\\Users\\li\\Desktop\\curosr\\qianiu\\.secrets\\file_io.log';

// ============================================================================
// 工具
// ============================================================================
function findExp(modName, expName) {
    try {
        const m = Process.findModuleByName(modName);
        if (m && typeof m.findExportByName === 'function') {
            const r = m.findExportByName(expName);
            if (r) return r;
        }
    } catch (e) {}
    if (typeof Module.findGlobalExportByName === 'function') {
        try { return Module.findGlobalExportByName(expName); } catch (e) {}
    }
    return null;
}

function ts() { return new Date().toISOString().slice(11, 23); }

function shouldLog(path) {
    if (!path) return false;
    const lower = path.toLowerCase();
    return PATH_FILTERS.some(p => lower.includes(p));
}

function getFirstUserModule(context) {
    // Walk back the stack, return first frame whose module isn't a system DLL
    try {
        const stack = Thread.backtrace(context, Backtracer.ACCURATE);
        for (const addr of stack) {
            const sym = DebugSymbol.fromAddress(addr);
            if (!sym || !sym.moduleName) continue;
            const isSystem = SYS_MODULE_PATTERNS.some(re => re.test(sym.moduleName));
            if (!isSystem) {
                return {
                    module: sym.moduleName,
                    symbol: sym.name || '?',
                    offset: sym.address.toString(),
                };
            }
        }
    } catch (e) {}
    return null;
}

function getCallerSymbols(context, max) {
    // Return formatted symbol list (top N user frames)
    max = max || 5;
    const out = [];
    try {
        const stack = Thread.backtrace(context, Backtracer.ACCURATE);
        for (const addr of stack) {
            const sym = DebugSymbol.fromAddress(addr);
            if (!sym || !sym.moduleName) continue;
            const isSystem = SYS_MODULE_PATTERNS.some(re => re.test(sym.moduleName));
            if (isSystem) continue;
            out.push(`${sym.moduleName}!${sym.name || '?'}+${sym.address}`);
            if (out.length >= max) break;
        }
    } catch (e) {}
    return out;
}

let logFile = null;
function writeLog(line) {
    try {
        if (!logFile) logFile = new File(OUT_FILE, 'a');
        logFile.write(`[${ts()}] ${line}\n`);
        logFile.flush();
    } catch (e) {}
}

// ============================================================================
// Track file handles → paths so WriteFile can correlate
// ============================================================================
const handlePaths = new Map();   // handle (string) -> path

// ============================================================================
// CreateFileW
// ============================================================================
function hookCreateFile() {
    const fn = findExp('kernel32.dll', 'CreateFileW') || findExp('kernelbase.dll', 'CreateFileW');
    if (!fn) { console.log('[!] CreateFileW not found'); return; }

    Interceptor.attach(fn, {
        onEnter(args) {
            try {
                this.path = args[0].readUtf16String();
            } catch (e) { this.path = null; }
            this.match = shouldLog(this.path);
            if (this.match) {
                this.callers = getCallerSymbols(this.context, 6);
            }
        },
        onLeave(retval) {
            if (!this.match) return;
            const handle = retval.toString();
            handlePaths.set(handle, this.path);
            const callerStr = this.callers.length ? this.callers.join(' ← ') : '<no user frames>';
            const line = `[OPEN]  handle=${handle}  ${this.path}\n        callers: ${callerStr}`;
            console.log(line);
            writeLog(line);
        }
    });
    console.log('[+] hooked kernel32!CreateFileW');
}

// ============================================================================
// WriteFile / WriteFileEx — see who writes
// ============================================================================
function hookWriteFile() {
    const fn = findExp('kernel32.dll', 'WriteFile') || findExp('kernelbase.dll', 'WriteFile');
    if (!fn) { console.log('[!] WriteFile not found'); return; }

    Interceptor.attach(fn, {
        onEnter(args) {
            const handle = args[0].toString();
            this.handle = handle;
            this.path = handlePaths.get(handle);
            if (!this.path) return;
            this.bytes = args[2].toInt32();
            this.callers = getCallerSymbols(this.context, 6);
        },
        onLeave(retval) {
            if (!this.path) return;
            // Only log if it's a path we care about
            if (!shouldLog(this.path)) return;
            const callerStr = this.callers.length ? this.callers.join(' ← ') : '<no user frames>';
            const line = `[WRITE] handle=${this.handle}  ${this.bytes}B  ${this.path}\n        callers: ${callerStr}`;
            console.log(line);
            writeLog(line);
        }
    });
    console.log('[+] hooked kernel32!WriteFile');
}

// ============================================================================
// ReadFile — to spot reads of im.sqlite (千牛 querying its own data)
// ============================================================================
function hookReadFile() {
    const fn = findExp('kernel32.dll', 'ReadFile') || findExp('kernelbase.dll', 'ReadFile');
    if (!fn) return;
    Interceptor.attach(fn, {
        onEnter(args) {
            const handle = args[0].toString();
            this.path = handlePaths.get(handle);
            if (!this.path || !shouldLog(this.path)) return;
            this.handle = handle;
            this.bytes = args[2].toInt32();
            this.callers = getCallerSymbols(this.context, 6);
        },
        onLeave() {
            if (!this.path || !shouldLog(this.path)) return;
            const callerStr = this.callers.length ? this.callers.join(' ← ') : '<no user frames>';
            const line = `[READ]  handle=${this.handle}  ${this.bytes}B  ${this.path}\n        callers: ${callerStr}`;
            console.log(line);
            writeLog(line);
        }
    });
    console.log('[+] hooked kernel32!ReadFile');
}

// ============================================================================
// SetFilePointerEx — useful to detect WAL pointer movement
// ============================================================================
function hookSetFilePointerEx() {
    const fn = findExp('kernel32.dll', 'SetFilePointerEx');
    if (!fn) return;
    Interceptor.attach(fn, {
        onEnter(args) {
            const handle = args[0].toString();
            this.path = handlePaths.get(handle);
            if (!this.path || !shouldLog(this.path)) return;
            this.handle = handle;
            this.callers = getCallerSymbols(this.context, 4);
        },
        onLeave() {
            if (!this.path || !shouldLog(this.path)) return;
            const callerStr = this.callers.length ? this.callers.join(' ← ') : '<no user frames>';
            const line = `[SEEK]  handle=${this.handle}  ${this.path}\n        callers: ${callerStr}`;
            // Only log SEEK every ~100 fires (very noisy)
            // skip for now to reduce noise
        }
    });
}

// ============================================================================
// CloseHandle — drop tracking
// ============================================================================
function hookCloseHandle() {
    const fn = findExp('kernel32.dll', 'CloseHandle');
    if (!fn) return;
    Interceptor.attach(fn, {
        onEnter(args) {
            handlePaths.delete(args[0].toString());
        }
    });
}

// ============================================================================
// Main
// ============================================================================
console.log('======================================================');
console.log(' Qianniu File I/O Tracer');
console.log(`  pid=${Process.id}  Frida=${Frida.version}`);
console.log(`  filters: ${PATH_FILTERS.join(' / ')}`);
console.log(`  log: ${OUT_FILE}`);
console.log('======================================================');

hookCreateFile();
hookWriteFile();
hookReadFile();
hookCloseHandle();

// Stats
let lastStat = { handles: 0 };
setInterval(() => {
    const cur = handlePaths.size;
    if (cur !== lastStat.handles) {
        console.log(`[stat] tracked file handles=${cur}`);
        lastStat.handles = cur;
    }
}, 30000);

console.log('\n[*] Tracing file I/O on filtered paths.');
console.log('[*] Trigger libaim activity in Qianniu (open chats, switch shop, send/receive)');
console.log('[*] Watch for [OPEN] / [WRITE] lines — note the "callers" field — that\'s the host DLL.\n');
