/*
 * Qianniu v9 — Hook aim.dll messagesdk handler exports
 * ======================================================
 * v8 失败 — libaccs 没 recv 日志,aim.dll logger 候选要么没找到要么没 fire。
 *
 * v9 直球路线:aim.dll 7MB 有海量导出。
 *   - 列出所有 messagesdk:: / impaas:: 命名空间下的导出
 *   - 过滤名字含 OnMessage / OnReceive / OnPush / Insert / Handle / Notify / Receive / Recv
 *   - 这些极可能是入站消息处理链上的 C++ 方法
 *   - 挂前 12 个,看哪个在客户消息到达时 fire
 */

'use strict';

function ts() { return new Date().toISOString().slice(11, 23); }

const aim = Process.findModuleByName('aim.dll');
const libaccs = Process.findModuleByName('libaccs.dll');

if (!aim) {
    console.log('[FATAL] aim.dll not loaded');
} else {
    console.log('======================================================');
    console.log(' Qianniu v9 — Hook aim.dll receive handlers');
    console.log(`  pid=${Process.id}  Frida=${Frida.version}`);
    console.log('======================================================');
    console.log(`[+] aim.dll @ ${aim.base}  size=0x${aim.size.toString(16)}\n`);

    // 列出 aim.dll 全部导出
    const exports = aim.enumerateExports();
    console.log(`[+] aim.dll has ${exports.length} exports total`);

    // 关键词:接收链路相关
    const RECV_PATTERNS = [
        /On(Message|Msg|Receive|Recv|Push|Notify|Incoming|Data|Sync|Insert|Handle)/i,
        /Receive(Message|Msg|Push|Data|Notify)/i,
        /Handle(Message|Msg|Push|Receive|Data|Notify|Incoming)/i,
        /Insert(Msg|Message)/i,
        /Notify(Message|Msg|Receive|New)/i,
        /Push(Listener|Receiver|Handler|Dispatch)/i,
        /BulkInsert/i,
        /SyncNew/i,
        /AIMMsg(Service|DB)/i,
    ];

    // 排除噪声(send/setup 类)
    const EXCLUDE_PATTERNS = [
        /Send/i, /^Init/i, /^Set/, /^Get/, /^Add/, /^Remove/, /^Update/,
        /Constructor/, /Destructor/, /::~/, /vftable/, /vbtable/, /typeinfo/,
        /alloc/i, /free/i, /string@/, /vector@/, /map@/,
    ];

    function shortName(mangled) {
        const m = /^\?([^@]+)@([^@]+)@([^@]*)/.exec(mangled);
        if (m) return `${m[3] || ''}::${m[2]}::${m[1]}`.replace(/^::/, '');
        return mangled.length > 80 ? mangled.slice(0, 77) + '...' : mangled;
    }

    function matchRecv(name) {
        for (const re of RECV_PATTERNS) {
            if (re.test(name)) return true;
        }
        return false;
    }
    function matchExclude(name) {
        for (const re of EXCLUDE_PATTERNS) {
            if (re.test(name)) return true;
        }
        return false;
    }

    const candidates = [];
    for (const e of exports) {
        if (!matchRecv(e.name)) continue;
        if (matchExclude(e.name)) continue;
        // Only messagesdk / impaas namespace
        if (!/messagesdk|impaas|AIMMsg|aim\b/.test(e.name)) continue;
        candidates.push(e);
    }

    console.log(`\n[+] candidates (${candidates.length}):`);
    for (const c of candidates.slice(0, 60)) {
        const rva = c.address.sub(aim.base);
        console.log(`  +0x${rva.toString(16).padStart(6,'0')}  ${shortName(c.name)}`);
    }
    if (candidates.length > 60) console.log(`  ... (+${candidates.length - 60} more)`);

    // 优先级:OnMessage > OnReceive > OnPush > Insert > 其他
    const priority = (name) => {
        if (/OnMessage|OnReceiveMessage/i.test(name)) return 0;
        if (/OnReceive\b|OnRecv\b/i.test(name)) return 1;
        if (/OnPush\b/i.test(name)) return 2;
        if (/InsertMsg|BulkInsertMsg/i.test(name)) return 3;
        if (/HandleMessage/i.test(name)) return 4;
        if (/SyncNew/i.test(name)) return 5;
        return 9;
    };
    candidates.sort((a, b) => priority(a.name) - priority(b.name));

    // Hook 前 12 个
    const MAX_HOOKS = 12;
    let hookCount = 0;
    const hitCounts = {};
    console.log(`\n[+] hooking up to ${MAX_HOOKS} (priority order)...`);
    for (const c of candidates) {
        if (hookCount >= MAX_HOOKS) break;
        const tag = shortName(c.name);
        try {
            Interceptor.attach(c.address, {
                onEnter(args) {
                    hitCounts[tag] = (hitCounts[tag] || 0) + 1;
                    if (hitCounts[tag] > 5) return;  // each function only logs 5 times
                    const t = ts();
                    let argInfos = [];
                    for (let ai = 0; ai <= 3; ai++) {
                        const ap = args[ai];
                        if (!ap || ap.isNull()) continue;
                        // try string read
                        let strVal = null;
                        try { strVal = ap.readUtf8String(120); } catch (e) {}
                        if (strVal && strVal.length >= 4 && /[\x20-\x7e]/.test(strVal)) {
                            argInfos.push(`a${ai}-str: ${JSON.stringify(strVal.slice(0, 80))}`);
                            continue;
                        }
                        // try byte dump
                        let bytes = null;
                        try { bytes = ap.readByteArray(64); } catch (e) {}
                        if (bytes) {
                            const u8 = new Uint8Array(bytes);
                            let asc = '';
                            let print = 0;
                            for (let i = 0; i < u8.length; i++) {
                                const b = u8[i];
                                if (b >= 0x20 && b < 0x7f) { asc += String.fromCharCode(b); print++; }
                                else asc += '.';
                            }
                            if (print >= 8) {
                                argInfos.push(`a${ai}: ${asc.slice(0, 80)}`);
                            }
                        }
                    }
                    console.log(`[${t}] [HIT #${hitCounts[tag]} ${tag}]  this=${args[0]}`);
                    if (argInfos.length) console.log(`     ${argInfos.join(' | ')}`);
                }
            });
            hookCount++;
            console.log(`  [HOOKED] ${tag}`);
        } catch (e) {
            console.log(`  [HOOK FAIL] ${tag}: ${e.message || e}`);
        }
    }
    console.log(`[+] hooked ${hookCount} aim.dll handlers\n`);

    // 保留 sendRequest
    if (libaccs) {
        let sendCount = 0;
        for (const e of libaccs.enumerateExports()) {
            if (e.name.includes('sendRequest')) {
                Interceptor.attach(e.address, {
                    onEnter(args) {
                        sendCount++;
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
                            console.log(`[${ts()}] [SEND #${sendCount}] ${head}`);
                        } catch (e) {}
                    }
                });
                break;
            }
        }
    }

    setInterval(() => {
        const total = Object.values(hitCounts).reduce((a, b) => a + b, 0);
        console.log(`[stat ${ts()}] hits-by-fn: ${JSON.stringify(hitCounts)}  total=${total}`);
    }, 30000);

    console.log('======================================================');
    console.log('[*] 操作:');
    console.log('[*]   1. 静止 30 秒');
    console.log('[*]   2. ★ 手机给店铺发 "收到吗" — 看哪个 [HIT #N ...] 出现');
    console.log('[*]   3. 再发 "你好测试" — 比对');
    console.log('[*]   4. 店铺发 "测试abc" — 看 [SEND] vs [HIT] 区别');
    console.log('======================================================');
}
