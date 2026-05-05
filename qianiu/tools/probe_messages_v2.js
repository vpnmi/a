/*
 * Qianniu Message Sniffer v2 — handles statement caching
 * =======================================================
 * v1 的问题:千牛在 Frida 上线之前就 prepare 好了 INSERT 语句并缓存,
 *           之后只走 bind + step,不再调 prepare_v2。我们 hook 不到 stmt 注册,
 *           所以 active stmts 永远是 0。
 *
 * v2 的修复:
 *   1. Hook sqlite3_step 时,若 stmt 未知,**用 sqlite3_sql(stmt) 反查它的 SQL**,
 *      根据 SQL 模式判断是否感兴趣,补登记到 stmts map(retroactive registration)
 *   2. 第一次 step 抓不到 bind 值(它们在 attach 前就 bind 好了),
 *      但下一次 reset + bind + step 时就能完整捕获
 *   3. DEBUG_PREPARE_ALL 模式:前 60 秒内打印所有 prepare 的 SQL,
 *      用于确认 hook 是否生效 + 千牛实际在用什么 SQL
 *
 * 用法:
 *   frida -p <PID-of-IM-process> -l probe_messages_v2.js
 *
 * 调试:
 *   控制台前 60 秒会打印所有 prepare/step 的 SQL(限速去重)
 *   之后只输出 [MSG] / [CONV] 行
 */

'use strict';

// ============================================================================
// 配置
// ============================================================================
const OUT_FILE = 'c:\\Users\\li\\Desktop\\curosr\\qianiu\\.secrets\\messages_live.jsonl';
const ALL_SQL_LOG = 'c:\\Users\\li\\Desktop\\curosr\\qianiu\\.secrets\\all_sql.log';
const INTERESTING_TABLES = ['message', 'conversation', 'group', 'profile', 'relation'];

// 调试:前 N 秒打印所有 prepare SQL(去重) — 验证 hook 真的命中
const DEBUG_PREPARE_SECONDS = 60;
// 调试:打印所有 step 时反查的 SQL(去重)
const DEBUG_STEP_SQL = true;

// ============================================================================
// Frida 17 兼容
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

function safeReadStr(p, max) {
    if (!p || p.isNull()) return null;
    try { return p.readUtf8String(max || 8192); } catch (e) {}
    try { return p.readUtf16String(); } catch (e) {}
    return null;
}
function ts() { return new Date().toISOString().slice(11, 23); }

// ============================================================================
// SQL 解析
// ============================================================================
function parseSQL(sql) {
    if (!sql) return null;
    // INSERT INTO X (col1, ...) VALUES ...
    let m = /(?:INSERT|REPLACE)\s+(?:OR\s+\w+\s+)?INTO\s+["'`]?(\w+)["'`]?\s*\(([^)]+)\)\s*VALUES/i.exec(sql);
    if (m) return { op: 'INSERT', table: m[1], columns: m[2].split(',').map(s => s.trim().replace(/["'`]/g, '')) };
    // INSERT INTO X VALUES (?, ?, ...)  — no column list
    m = /(?:INSERT|REPLACE)\s+(?:OR\s+\w+\s+)?INTO\s+["'`]?(\w+)["'`]?\s+VALUES/i.exec(sql);
    if (m) return { op: 'INSERT', table: m[1], columns: null };  // unknown columns
    // UPDATE X SET col1 = ?, col2 = ? WHERE ...
    m = /UPDATE\s+["'`]?(\w+)["'`]?\s+SET\s+(.+?)(?:\s+WHERE|$)/is.exec(sql);
    if (m) {
        const setClause = m[2];
        const cols = [];
        // simple split on top-level commas
        let depth = 0, current = '';
        for (const c of setClause) {
            if (c === '(') depth++;
            else if (c === ')') depth--;
            if (c === ',' && depth === 0) { cols.push(current); current = ''; }
            else current += c;
        }
        if (current) cols.push(current);
        const colNames = cols.map(s => {
            const eq = s.indexOf('=');
            return eq > 0 ? s.slice(0, eq).trim().replace(/["'`]/g, '') : s.trim();
        });
        return { op: 'UPDATE', table: m[1], columns: colNames };
    }
    // DELETE FROM X WHERE ...
    m = /DELETE\s+FROM\s+["'`]?(\w+)["'`]?/i.exec(sql);
    if (m) return { op: 'DELETE', table: m[1], columns: null };
    return null;
}

// ============================================================================
// 文件输出
// ============================================================================
let logFile = null, sqlLogFile = null;
function logToFile(obj) {
    try {
        if (!logFile) logFile = new File(OUT_FILE, 'a');
        logFile.write(JSON.stringify(obj) + '\n');
        logFile.flush();
    } catch (e) { console.log('[!] file write err:', e); }
}
function logSQL(sql, source) {
    try {
        if (!sqlLogFile) sqlLogFile = new File(ALL_SQL_LOG, 'a');
        sqlLogFile.write(`[${ts()}] [${source}] ${sql}\n`);
        sqlLogFile.flush();
    } catch (e) {}
}

// ============================================================================
// State
// ============================================================================
const stmts = new Map();    // stmt_ptr_str -> { sql, parsed, params, dbFile }
const dbPaths = new Map();  // db_ptr_str   -> filename
const seenSQL = new Set();  // for dedupe in debug mode
const startedAt = Date.now();
let stepUnknownCount = 0, stepRecoveredCount = 0, prepareCount = 0;
let emitCount = 0;
let sqlite3_sql_fn = null;  // bound sqlite3_sql for retroactive lookup

function inDebugWindow() {
    return (Date.now() - startedAt) < DEBUG_PREPARE_SECONDS * 1000;
}

// ============================================================================
// Hook installation
// ============================================================================
function hookAll() {
    const sqliteName = 'sqlite3.dll';
    const sqlite = Process.findModuleByName(sqliteName);
    if (!sqlite) {
        console.log('[!] sqlite3.dll not loaded yet');
        return false;
    }
    console.log(`[+] sqlite3.dll @ ${sqlite.base}  size=0x${sqlite.size.toString(16)}`);

    // Bind sqlite3_sql for retroactive SQL recovery
    const sqlAddr = findExp(sqliteName, 'sqlite3_sql');
    if (sqlAddr) {
        sqlite3_sql_fn = new NativeFunction(sqlAddr, 'pointer', ['pointer']);
        console.log(`[+] sqlite3_sql @ ${sqlAddr}  (will use for retroactive SQL recovery)`);
    } else {
        console.log('[!] sqlite3_sql NOT FOUND — retroactive recovery disabled');
        // Try expanded_sql (returns SQL with bind values inlined — even better!)
    }
    const expSqlAddr = findExp(sqliteName, 'sqlite3_expanded_sql');
    let expSqlFn = null;
    if (expSqlAddr) {
        expSqlFn = new NativeFunction(expSqlAddr, 'pointer', ['pointer']);
        console.log(`[+] sqlite3_expanded_sql @ ${expSqlAddr}  (will use for full SQL with values)`);
    }

    // ─── sqlite3_open_v2 ───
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
                        if (this.fname.includes('message-') || this.fname.includes('conversation-')) {
                            console.log(`[DB.open] ${this.fname}  → ${dbp}`);
                        }
                    }
                } catch (e) {}
            }
        });
    }

    // ─── prepare_v2 / v3 ───
    const prepare_v2 = findExp(sqliteName, 'sqlite3_prepare_v2');
    const prepare_v3 = findExp(sqliteName, 'sqlite3_prepare_v3');
    for (const [name, fn] of [['v2', prepare_v2], ['v3', prepare_v3]]) {
        if (!fn) continue;
        Interceptor.attach(fn, {
            onEnter(args) {
                this.db = args[0];
                this.sqlPtr = args[1];
                this.nByte = args[2].toInt32();
                this.ppStmt = name === 'v2' ? args[3] : args[4];
            },
            onLeave(retval) {
                if (retval.toInt32() !== 0) return;
                const sql = (this.nByte > 0)
                    ? safeReadStr(this.sqlPtr, this.nByte + 1)
                    : safeReadStr(this.sqlPtr);
                if (!sql) return;
                prepareCount++;

                if (inDebugWindow()) {
                    const dedupe = sql.slice(0, 80);
                    if (!seenSQL.has(dedupe)) {
                        seenSQL.add(dedupe);
                        const dbf = dbPaths.get(this.db.toString()) || '?';
                        console.log(`[prep.${name}] ${dbf} | ${sql.slice(0, 120).replace(/\s+/g, ' ')}`);
                        logSQL(sql, `prep.${name}`);
                    }
                }

                const parsed = parseSQL(sql);
                if (!parsed) return;
                if (!INTERESTING_TABLES.includes(parsed.table.toLowerCase())) return;

                const stmtPtr = this.ppStmt.readPointer();
                if (stmtPtr.isNull()) return;

                stmts.set(stmtPtr.toString(), {
                    db: this.db.toString(),
                    dbFile: dbPaths.get(this.db.toString()) || '<unknown>',
                    sql, parsed, params: {},
                    preparedAt: Date.now(),
                    source: `prep.${name}`,
                });
            }
        });
    }
    console.log('[+] hooked sqlite3_prepare_v2 / v3');

    // ─── bind_text ───
    const bindAttach = (fn, kind) => {
        Interceptor.attach(fn, {
            onEnter(args) {
                const k = args[0].toString();
                const rec = stmts.get(k);
                if (!rec) return;
                const idx = args[1].toInt32();
                let value = null;
                if (kind === 'text') {
                    const tPtr = args[2];
                    const n = args[3].toInt32();
                    try {
                        if (n > 0 && n < 1048576) value = tPtr.readUtf8String(n);
                        else value = safeReadStr(tPtr);
                    } catch (e) {}
                    rec.params[idx] = { type: 'text', value };
                } else if (kind === 'text16') {
                    try { value = args[2].readUtf16String(); } catch (e) {}
                    rec.params[idx] = { type: 'text16', value };
                } else if (kind === 'int') {
                    rec.params[idx] = { type: 'int', value: args[2].toInt32() };
                } else if (kind === 'int64') {
                    rec.params[idx] = { type: 'int64', value: args[2].toString() };
                } else if (kind === 'double') {
                    rec.params[idx] = { type: 'double', value: args[2].readDouble() };
                } else if (kind === 'blob') {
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
                } else if (kind === 'null') {
                    rec.params[idx] = { type: 'null', value: null };
                }
            }
        });
    };
    for (const [exp, kind] of [
        ['sqlite3_bind_text',   'text'],
        ['sqlite3_bind_text16', 'text16'],
        ['sqlite3_bind_int',    'int'],
        ['sqlite3_bind_int64',  'int64'],
        ['sqlite3_bind_double', 'double'],
        ['sqlite3_bind_blob',   'blob'],
        ['sqlite3_bind_null',   'null'],
    ]) {
        const fn = findExp(sqliteName, exp);
        if (fn) bindAttach(fn, kind);
    }
    console.log('[+] hooked sqlite3_bind_*');

    // ─── step — with retroactive SQL recovery ───
    const step = findExp(sqliteName, 'sqlite3_step');
    if (step) {
        Interceptor.attach(step, {
            onEnter(args) {
                this.stmtPtr = args[0];
                this.k = args[0].toString();
                this.rec = stmts.get(this.k);

                // Retroactive recovery: stmt unknown to us — try sqlite3_sql
                if (!this.rec) {
                    stepUnknownCount++;
                    if (sqlite3_sql_fn) {
                        try {
                            const sqlPtr = sqlite3_sql_fn(this.stmtPtr);
                            if (sqlPtr && !sqlPtr.isNull()) {
                                const sql = sqlPtr.readUtf8String();
                                if (sql) {
                                    if (DEBUG_STEP_SQL && inDebugWindow()) {
                                        const dedupe = 'STEP:' + sql.slice(0, 80);
                                        if (!seenSQL.has(dedupe)) {
                                            seenSQL.add(dedupe);
                                            console.log(`[step.recover] ${sql.slice(0, 120).replace(/\s+/g, ' ')}`);
                                            logSQL(sql, 'step.recover');
                                        }
                                    }
                                    const parsed = parseSQL(sql);
                                    if (parsed && INTERESTING_TABLES.includes(parsed.table.toLowerCase())) {
                                        // Register retroactively
                                        stmts.set(this.k, {
                                            db: '<recovered>',
                                            dbFile: '<recovered>',
                                            sql, parsed, params: {},
                                            preparedAt: Date.now(),
                                            source: 'recovered',
                                        });
                                        this.rec = stmts.get(this.k);
                                        this.recovered = true;
                                        stepRecoveredCount++;
                                        console.log(`[recover] ${parsed.op} ${parsed.table} stmt=${this.k}`);
                                    }
                                }
                            }
                        } catch (e) {}
                    }
                }
            },
            onLeave(retval) {
                const rec = this.rec;
                if (!rec) return;
                const rc = retval.toInt32();
                if (rc !== 101 && rc !== 100) return;  // SQLITE_DONE / SQLITE_ROW

                // If this is the recovered first-time fire, we have NO bind values
                // (they were set before we attached). Skip emit but keep tracking.
                if (this.recovered && Object.keys(rec.params).length === 0) {
                    // Will pick up on next reset + bind cycle.
                    return;
                }
                emitRecord(rec, rc);
            }
        });
    }

    // ─── reset / clear_bindings — clear params for next execution ───
    const reset = findExp(sqliteName, 'sqlite3_reset');
    if (reset) {
        Interceptor.attach(reset, {
            onEnter(args) {
                const rec = stmts.get(args[0].toString());
                if (rec) rec.params = {};
            }
        });
    }
    const clear = findExp(sqliteName, 'sqlite3_clear_bindings');
    if (clear) {
        Interceptor.attach(clear, {
            onEnter(args) {
                const rec = stmts.get(args[0].toString());
                if (rec) rec.params = {};
            }
        });
    }

    // ─── finalize — drop ───
    const finalize = findExp(sqliteName, 'sqlite3_finalize');
    if (finalize) {
        Interceptor.attach(finalize, {
            onEnter(args) { stmts.delete(args[0].toString()); }
        });
    }
    console.log('[+] hooked sqlite3_step / reset / clear_bindings / finalize');

    // ─── close — cleanup ───
    for (const fn of ['sqlite3_close', 'sqlite3_close_v2']) {
        const addr = findExp(sqliteName, fn);
        if (!addr) continue;
        Interceptor.attach(addr, {
            onEnter(args) { dbPaths.delete(args[0].toString()); }
        });
    }

    return true;
}

// ============================================================================
// Emit one structured row
// ============================================================================
function emitRecord(rec, rc) {
    emitCount++;
    const cols = rec.parsed.columns;
    const op = rec.parsed.op;
    const table = rec.parsed.table;

    const row = {};
    if (cols) {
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
    } else {
        // No column list available — emit by index
        for (const idx of Object.keys(rec.params)) {
            const param = rec.params[idx];
            row[`p${idx}`] = (param.type === 'blob')
                ? `<blob:${param.size}B>` : param.value;
        }
    }

    const event = {
        ts: Date.now(),
        op, table,
        db: rec.dbFile,
        cols: cols ? cols.length : 0,
        bound: Object.keys(rec.params).length,
        source: rec.source,
        row,
    };

    if (table.toLowerCase() === 'message') {
        const sender = row.sender || '?';
        const conv = (row.convcode || '?').slice(0, 32);
        const text = row.searchtext || row.summary || '<no text>';
        const mtype = row.msgtype;
        console.log(`[${ts()}] [MSG #${emitCount}] op=${op} type=${mtype} conv=${conv} from=${sender} text=${JSON.stringify((text || '').slice(0, 80))}`);
    } else if (table.toLowerCase() === 'conversation') {
        console.log(`[${ts()}] [CONV #${emitCount}] op=${op} convcode=${row.convcode} unread=${row.unreadnumber} last=${(row.msg_content||'').slice(0,40)}`);
    } else {
        console.log(`[${ts()}] [${table.toUpperCase()} #${emitCount}] op=${op} cols=${Object.keys(row).slice(0,8).join(',')}${Object.keys(row).length > 8 ? '...' : ''}`);
    }
    logToFile(event);
}

// ============================================================================
// Main
// ============================================================================
console.log('======================================================');
console.log(' Qianniu Message Sniffer v2 — handles stmt caching');
console.log(`  pid=${Process.id}  Frida=${Frida.version}`);
console.log(`  out=${OUT_FILE}`);
console.log(`  sqlLog=${ALL_SQL_LOG}`);
console.log(`  debug window=${DEBUG_PREPARE_SECONDS}s`);
console.log('======================================================');

// 模块自检
const aim = Process.findModuleByName('aim.dll');
console.log(`[diag] aim.dll: ${aim ? `loaded @ ${aim.base}` : 'NOT LOADED — wrong process?'}`);
const acc = Process.findModuleByName('libaccs.dll');
console.log(`[diag] libaccs.dll: ${acc ? `loaded @ ${acc.base}` : 'not loaded'}`);
const ms = Process.findModuleByName('MessageSDKBiz.dll');
console.log(`[diag] MessageSDKBiz.dll: ${ms ? `loaded @ ${ms.base}` : 'not loaded'}`);

if (!hookAll()) {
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

// Status report — more detailed in v2
setInterval(() => {
    console.log(`[stat] tracked stmts=${stmts.size}  open dbs=${dbPaths.size}  emit=${emitCount}  prep=${prepareCount}  step.unknown=${stepUnknownCount}  step.recovered=${stepRecoveredCount}`);
}, 15000);

console.log('\n[*] v2 hooks installed. Watch for:');
console.log('    [prep.v2] / [prep.v3]  — every prepared SQL during debug window');
console.log('    [step.recover]         — step on cached stmt, SQL recovered via sqlite3_sql');
console.log('    [recover]              — newly tracked interesting stmt');
console.log('    [MSG] / [CONV]         — actual message / conversation INSERT (the goal)');
console.log('[*] If 60s in you only see [stat] but no [prep] / [step.recover] — the hook is broken.');
console.log('[*] If you see prep/step but no [MSG] — the SQL pattern doesn\'t match my parser.');
