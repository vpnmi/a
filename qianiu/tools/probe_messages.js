/*
 * Qianniu Message Sniffer — bypass SQLCipher entirely
 * ====================================================
 * 不解密数据库,改在 SQLite 写入前的 prepared statement 层面拦截。
 * 思路:
 *   - 千牛把消息写库时调用 sqlite3_prepare_v2(db, "INSERT INTO message ...", ...)
 *   - 然后调用一系列 sqlite3_bind_*(stmt, idx, value) 绑定每个字段值
 *   - 最后 sqlite3_step(stmt) 真正执行
 *   - 我们 hook prepare/bind/step,把 SQL 解析出列顺序,把每个 bind 值收集起来,
 *     在 step 时输出一条结构化 JSON {sender, content, time, ...}
 *
 * 优势:
 *   - ★ 不需要 SQLCipher key — 我们从未读 db 文件,只看应用代码的写入参数
 *   - ★ 0/2/1/3 分库全覆盖 — 不管哪个分库被写,prepare 都过我们这关
 *   - ★ 实时 — 收到一条客户消息几乎立刻就能看到
 *
 * 用法:
 *   frida -p <PID-of-IM-process> -l probe_messages.js
 *
 * 输出:
 *   控制台 [MSG] 行 — 结构化 JSON
 *   文件   c:\Users\li\Desktop\curosr\qianiu\.secrets\messages_live.jsonl  (每行一条 JSON)
 *
 * 注意:
 *   - 千牛在跑时有持续后台轮询,会写一些非消息表(conversation/profile),也会被收集
 *     输出 JSON 里有 `table` 字段方便过滤
 *   - 千牛重启后第一波 INSERT 是「同步历史消息回写」,可能一次性几百条 — 这是宝藏
 */

'use strict';

// ============================================================================
// 配置
// ============================================================================
const OUT_FILE = 'c:\\Users\\li\\Desktop\\curosr\\qianiu\\.secrets\\messages_live.jsonl';
// 关心的表:任何写入这些表的 SQL 都会被记录
const INTERESTING_TABLES = ['message', 'conversation', 'group', 'profile', 'relation'];
// 调试模式:打印所有 prepare,不只是过滤后的
const DEBUG_ALL_PREPARE = false;

// ============================================================================
// Frida 17 兼容层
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
        try {
            const r = Module.findGlobalExportByName(expName);
            if (r) return r;
        } catch (e) {}
    }
    return null;
}

// ============================================================================
// 工具
// ============================================================================
function safeReadStr(p, max) {
    if (!p || p.isNull()) return null;
    try { return p.readUtf8String(max || 8192); } catch (e) {}
    try { return p.readUtf16String(); } catch (e) {}
    return null;
}
function ts() { return new Date().toISOString().slice(11, 23); }

// 解析 INSERT/REPLACE 的 SQL,提取表名 + 列顺序
function parseInsertSQL(sql) {
    if (!sql) return null;
    const m = /(?:INSERT|REPLACE)\s+(?:OR\s+\w+\s+)?INTO\s+["'`]?(\w+)["'`]?\s*\(([^)]+)\)\s*VALUES/i.exec(sql);
    if (!m) {
        // No explicit column list — fall back to UPDATE / DELETE detection
        const mu = /UPDATE\s+["'`]?(\w+)["'`]?\s+SET\s+([^WHERE]+?)(?:WHERE|$)/i.exec(sql);
        if (mu) {
            const cols = mu[2].split(',').map(s => {
                const eq = s.indexOf('=');
                return eq > 0 ? s.slice(0, eq).trim().replace(/["'`]/g, '') : s.trim();
            });
            return { op: 'UPDATE', table: mu[1], columns: cols };
        }
        return null;
    }
    const cols = m[2].split(',').map(s => s.trim().replace(/["'`]/g, ''));
    return { op: 'INSERT', table: m[1], columns: cols };
}

let logFile = null;
function logToFile(obj) {
    try {
        if (!logFile) {
            logFile = new File(OUT_FILE, 'a');
        }
        logFile.write(JSON.stringify(obj) + '\n');
        logFile.flush();
    } catch (e) {
        console.log('[!] file write err:', e);
    }
}

// ============================================================================
// State: track prepared statements
// ============================================================================
const stmts = new Map();   // stmt_ptr_str -> { db, sql, parsed, params: {idx -> value}, prepared_at }
const dbPaths = new Map(); // db_ptr_str  -> filename

// ============================================================================
// Hooks
// ============================================================================
function hookAll() {
    const sqliteName = 'sqlite3.dll';
    const sqlite = Process.findModuleByName(sqliteName);
    if (!sqlite) {
        console.log('[!] sqlite3.dll not loaded yet');
        return false;
    }
    console.log(`[+] sqlite3.dll @ ${sqlite.base}`);

    // ─── sqlite3_open_v2 ─── track which db is which
    const open_v2 = findExp(sqliteName, 'sqlite3_open_v2');
    if (open_v2) {
        Interceptor.attach(open_v2, {
            onEnter(args) {
                this.fname = safeReadStr(args[0]);
                this.ppDb = args[1];
            },
            onLeave(retval) {
                try {
                    const dbp = this.ppDb.readPointer();
                    if (!dbp.isNull() && this.fname) {
                        dbPaths.set(dbp.toString(), this.fname);
                    }
                } catch (e) {}
            }
        });
    }

    // ─── sqlite3_close — clean up
    for (const fn of ['sqlite3_close', 'sqlite3_close_v2']) {
        const addr = findExp(sqliteName, fn);
        if (!addr) continue;
        Interceptor.attach(addr, {
            onEnter(args) {
                const k = args[0].toString();
                dbPaths.delete(k);
            }
        });
    }

    // ─── sqlite3_prepare_v2(db, sql, n, ppStmt, pzTail) ───
    const prepare_v2 = findExp(sqliteName, 'sqlite3_prepare_v2');
    const prepare_v3 = findExp(sqliteName, 'sqlite3_prepare_v3');
    for (const [name, fn] of [['v2', prepare_v2], ['v3', prepare_v3]]) {
        if (!fn) continue;
        Interceptor.attach(fn, {
            onEnter(args) {
                this.db = args[0];
                this.sqlPtr = args[1];
                this.nByte = args[2].toInt32();
                this.ppStmt = name === 'v2' ? args[3] : args[4]; // v3 has extra prepFlags
            },
            onLeave(retval) {
                if (retval.toInt32() !== 0) return;
                const sql = (this.nByte > 0)
                    ? safeReadStr(this.sqlPtr, this.nByte + 1)
                    : safeReadStr(this.sqlPtr);
                if (!sql) return;

                if (DEBUG_ALL_PREPARE) {
                    console.log(`[prep.${name}] ${sql.slice(0, 120)}`);
                }

                const parsed = parseInsertSQL(sql);
                if (!parsed) return;
                if (!INTERESTING_TABLES.includes(parsed.table.toLowerCase())) return;

                const stmtPtr = this.ppStmt.readPointer();
                if (stmtPtr.isNull()) return;

                stmts.set(stmtPtr.toString(), {
                    db: this.db.toString(),
                    dbFile: dbPaths.get(this.db.toString()) || '<unknown>',
                    sql: sql,
                    parsed: parsed,
                    params: {},
                    preparedAt: Date.now(),
                });
            }
        });
    }

    // ─── sqlite3_bind_text(stmt, idx, text, n, destructor) ───
    const bind_text = findExp(sqliteName, 'sqlite3_bind_text');
    if (bind_text) {
        Interceptor.attach(bind_text, {
            onEnter(args) {
                const k = args[0].toString();
                const rec = stmts.get(k);
                if (!rec) return;
                const idx = args[1].toInt32();
                const tPtr = args[2];
                const n = args[3].toInt32();
                let text = null;
                try {
                    if (n > 0 && n < 1048576) {
                        text = tPtr.readUtf8String(n);
                    } else {
                        text = safeReadStr(tPtr);
                    }
                } catch (e) {}
                rec.params[idx] = { type: 'text', value: text };
            }
        });
    }

    // ─── sqlite3_bind_text16 — wide-char variant
    const bind_text16 = findExp(sqliteName, 'sqlite3_bind_text16');
    if (bind_text16) {
        Interceptor.attach(bind_text16, {
            onEnter(args) {
                const k = args[0].toString();
                const rec = stmts.get(k);
                if (!rec) return;
                const idx = args[1].toInt32();
                let text = null;
                try { text = args[2].readUtf16String(); } catch (e) {}
                rec.params[idx] = { type: 'text16', value: text };
            }
        });
    }

    // ─── sqlite3_bind_int(stmt, idx, val) ───
    const bind_int = findExp(sqliteName, 'sqlite3_bind_int');
    if (bind_int) {
        Interceptor.attach(bind_int, {
            onEnter(args) {
                const k = args[0].toString();
                const rec = stmts.get(k);
                if (!rec) return;
                rec.params[args[1].toInt32()] = { type: 'int', value: args[2].toInt32() };
            }
        });
    }

    // ─── sqlite3_bind_int64(stmt, idx, val) ───
    const bind_int64 = findExp(sqliteName, 'sqlite3_bind_int64');
    if (bind_int64) {
        Interceptor.attach(bind_int64, {
            onEnter(args) {
                const k = args[0].toString();
                const rec = stmts.get(k);
                if (!rec) return;
                rec.params[args[1].toInt32()] = { type: 'int64', value: args[2].toString() };
            }
        });
    }

    // ─── sqlite3_bind_double ───
    const bind_double = findExp(sqliteName, 'sqlite3_bind_double');
    if (bind_double) {
        Interceptor.attach(bind_double, {
            onEnter(args) {
                const k = args[0].toString();
                const rec = stmts.get(k);
                if (!rec) return;
                rec.params[args[1].toInt32()] = { type: 'double', value: args[2].readDouble() };
            }
        });
    }

    // ─── sqlite3_bind_blob(stmt, idx, data, n, destructor) ───
    const bind_blob = findExp(sqliteName, 'sqlite3_bind_blob');
    if (bind_blob) {
        Interceptor.attach(bind_blob, {
            onEnter(args) {
                const k = args[0].toString();
                const rec = stmts.get(k);
                if (!rec) return;
                const idx = args[1].toInt32();
                const n = args[3].toInt32();
                let preview = null;
                try {
                    const sz = Math.min(n, 64);
                    if (n > 0 && n < 16777216) {
                        const bytes = new Uint8Array(args[2].readByteArray(sz));
                        preview = Array.from(bytes).map(b => ('0' + b.toString(16)).slice(-2)).join('');
                        if (n > sz) preview += `...(+${n - sz})`;
                    }
                } catch (e) {}
                rec.params[idx] = { type: 'blob', size: n, hex: preview };
            }
        });
    }

    // ─── sqlite3_bind_null ───
    const bind_null = findExp(sqliteName, 'sqlite3_bind_null');
    if (bind_null) {
        Interceptor.attach(bind_null, {
            onEnter(args) {
                const k = args[0].toString();
                const rec = stmts.get(k);
                if (!rec) return;
                rec.params[args[1].toInt32()] = { type: 'null', value: null };
            }
        });
    }

    // ─── sqlite3_step — emit when actually executing ───
    const step = findExp(sqliteName, 'sqlite3_step');
    if (step) {
        Interceptor.attach(step, {
            onEnter(args) {
                this.k = args[0].toString();
                this.rec = stmts.get(this.k);
            },
            onLeave(retval) {
                const rec = this.rec;
                if (!rec) return;
                const rc = retval.toInt32();
                // SQLITE_DONE=101 SQLITE_ROW=100 — only emit once per execution
                if (rc !== 101 && rc !== 100) return;
                emitRecord(rec, rc);
            }
        });
    }

    // ─── sqlite3_finalize / sqlite3_reset — cleanup ───
    const finalize = findExp(sqliteName, 'sqlite3_finalize');
    if (finalize) {
        Interceptor.attach(finalize, {
            onEnter(args) { stmts.delete(args[0].toString()); }
        });
    }
    const reset = findExp(sqliteName, 'sqlite3_reset');
    if (reset) {
        Interceptor.attach(reset, {
            onEnter(args) {
                const rec = stmts.get(args[0].toString());
                if (rec) rec.params = {};  // bind values cleared but stmt reusable
            }
        });
    }

    return true;
}

// ============================================================================
// Emit one structured row
// ============================================================================
let emitCount = 0;
function emitRecord(rec, rc) {
    emitCount++;
    const cols = rec.parsed.columns;
    const op = rec.parsed.op;
    const table = rec.parsed.table;

    // Map bind index (1-based) → column name → value
    const row = {};
    for (let i = 0; i < cols.length; i++) {
        const idx = i + 1;
        const param = rec.params[idx];
        if (param === undefined) continue;
        const col = cols[i];
        if (param.type === 'blob') {
            row[col] = `<blob:${param.size}B>${param.hex ? ' ' + param.hex.slice(0,32) : ''}`;
        } else {
            row[col] = param.value;
        }
    }

    const event = {
        ts: Date.now(),
        op,
        table,
        db: rec.dbFile,
        cols: cols.length,
        row,
    };

    // Concise console output for messages
    if (table.toLowerCase() === 'message') {
        const sender = row.sender || '?';
        const conv = (row.convcode || '?').slice(0, 32);
        const text = row.searchtext || row.summary || '<no text>';
        const mtype = row.msgtype;
        console.log(`[${ts()}] [MSG #${emitCount}] op=${op} type=${mtype} conv=${conv} from=${sender} text=${JSON.stringify((text || '').slice(0, 80))}`);
    } else if (table.toLowerCase() === 'conversation') {
        console.log(`[${ts()}] [CONV #${emitCount}] op=${op} convcode=${row.convcode} unread=${row.unreadnumber} last=${(row.msg_content||'').slice(0,40)}`);
    } else {
        console.log(`[${ts()}] [${table.toUpperCase()} #${emitCount}] op=${op} cols=${Object.keys(row).join(',')}`);
    }

    logToFile(event);
}

// ============================================================================
// Main
// ============================================================================
console.log('======================================================');
console.log(' Qianniu Message Sniffer (no decryption needed)');
console.log(`  pid=${Process.id}  Frida=${Frida.version}`);
console.log(`  out=${OUT_FILE}`);
console.log('======================================================');

if (!hookAll()) {
    // sqlite3.dll not loaded — wait for LoadLibrary
    const ll = findExp('kernel32.dll', 'LoadLibraryW');
    if (ll) {
        Interceptor.attach(ll, {
            onLeave() {
                if (Process.findModuleByName('sqlite3.dll')) {
                    setTimeout(() => { try { hookAll(); } catch (e) {} }, 100);
                }
            }
        });
    }
}

// Status report every 30 seconds
setInterval(() => {
    console.log(`[stat] active stmts=${stmts.size}  open dbs=${dbPaths.size}  emitted=${emitCount}`);
}, 30000);

console.log('\n[*] Hooks installed. Now use Qianniu — every message INSERT will be captured.');
console.log('[*] First trigger: in Qianniu, click on any chat with unread messages — should fire');
console.log('[*] new message arrival or sync. Watch for [MSG] lines.');
