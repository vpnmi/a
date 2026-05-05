/*
 * Qianniu OnReceived Single-Shot Probe
 * =====================================
 * 目标:hook 唯一一个函数 — alibaba::ark::AIMMsgServiceImpl::OnReceived
 *      这是消息进千牛的最早入口。任何消息到达 → 这函数必被调用,
 *      此时数据还没加密、没持久化、没渲染。
 *
 * 设计原则:
 *   - 整个脚本 **只装 1 个 Interceptor**,降到 AlibabaProtect 检测阈值之下
 *   - 不碰 sqlite3.dll、不碰 kernel32、不碰任何文件 IO
 *   - 不做任何反反调试(避免被 AlibabaProtect 反向标记)
 *   - 大量诊断输出:每步骤都 log,定位失败原因
 *
 * String-xref 鲁棒化:
 *   - 多种字符串编码(UTF-8 / UTF-16LE)各扫一遍
 *   - 同时扫: 完整全名 / 仅类名+方法 / 仅方法名 — 由严到宽
 *   - LEA 8 种 reg + MOV imm64 都覆盖
 *   - 每一级如果命中,立刻打印,不强求"前一级失败再降级"
 *
 * 用法:
 *   frida -p <IM_PID> -l probe_onreceived.js
 *
 * 期望输出:
 *   [STR] found "alibaba::ark::AIMMsgServiceImpl::OnReceived" at 0x...
 *   [XREF] 1 LEA xref at 0x...
 *   [FN] back-walked function start: aim.dll+0x...
 *   [HOOKED] OK — now waiting for messages
 *   [HIT #1] this=0x... a1=0x... a2=0x... a3=0x...
 *           a1 first 256 bytes:
 *             hex:   xx xx xx ...
 *             ascii: ......你好......
 */

'use strict';

// ===== 配置 — 唯一目标 =====
const TARGET_FULL = 'alibaba::ark::AIMMsgServiceImpl::OnReceived';
// 候选字符串列表 — 由严到宽,每个都尝试找
const TARGET_VARIANTS = [
    'alibaba::ark::AIMMsgServiceImpl::OnReceived',
    'AIMMsgServiceImpl::OnReceived',
    // 其他相关方法 — 万一 OnReceived 是空壳,这些也是入口候选
    'alibaba::ark::AIMMsgServiceImpl::HandleSendMsgSuccess',
    'alibaba::ark::AIMMsgDBAccessor::InsertMsg',
    'alibaba::ark::AIMMsgDBAccessor::BulkInsertMsg',
    'alibaba::ark::AIMMsgServiceImpl::SyncNewMsg',
    'alibaba::ark::AIMMsgServiceImpl::BulkMergeSyncNewMsg',
    'alibaba::ark::AIMMsgNotify::AddMsgListener',
    'gaea::lwp::AccsServicePushListener::Dispatch',
    'gaea::lwp::AccsServicePushListener::OnRecvData',
    'gaea::lwp::UserAgent::OnIncomingRequest',
    'gaea::lwp::Session::RecvRequestOnLwpConnection',
    'gaea::lwp::LwpConnection::OnRecvRequest',
];
const HOOK_MODULE = 'aim.dll';
const MAX_HOOKS = 5;  // 最多 hook 这么多个候选函数(避免 AlibabaProtect 警觉)

// ===== Frida 17 兼容 =====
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

// ===== 工具 =====
function ts() { return new Date().toISOString().slice(11, 23); }

function strToBytes(str, encoding) {
    if (encoding === 'utf8') {
        const bytes = [];
        for (let i = 0; i < str.length; i++) {
            const c = str.charCodeAt(i);
            if (c < 0x80) bytes.push(c);
            else if (c < 0x800) bytes.push(0xc0 | (c >> 6), 0x80 | (c & 0x3f));
            else bytes.push(0xe0 | (c >> 12), 0x80 | ((c >> 6) & 0x3f), 0x80 | (c & 0x3f));
        }
        bytes.push(0);  // null term
        return bytes;
    }
    if (encoding === 'utf16le') {
        const bytes = [];
        for (let i = 0; i < str.length; i++) {
            const c = str.charCodeAt(i);
            bytes.push(c & 0xff, (c >> 8) & 0xff);
        }
        bytes.push(0, 0);
        return bytes;
    }
    return [];
}

function bytesToPattern(bytes) {
    return bytes.map(b => ('0' + b.toString(16)).slice(-2)).join(' ');
}

function dumpBytes(buf, max) {
    max = max || 256;
    try {
        const len = Math.min(buf.byteLength, max);
        const u8 = new Uint8Array(buf.slice(0, len));
        let hex = '', ascii = '';
        for (let i = 0; i < u8.length; i++) {
            hex += ('0' + u8[i].toString(16)).slice(-2);
            if (i < u8.length - 1) hex += ' ';
            const c = u8[i];
            ascii += (c >= 0x20 && c < 0x7f) ? String.fromCharCode(c) : '.';
        }
        return { hex, ascii, len, total: buf.byteLength };
    } catch (e) {
        return { hex: '<read err>', ascii: '', len: 0, total: 0 };
    }
}

// ===== String 扫描:全模块 readable 段都扫 =====
function scanStringInModule(mod, str) {
    const results = [];
    // Try UTF-8 first
    const u8bytes = strToBytes(str, 'utf8');
    const u8pat = bytesToPattern(u8bytes);
    try {
        const matches = Memory.scanSync(mod.base, mod.size, u8pat);
        for (const m of matches) results.push({ addr: m.address, encoding: 'utf8' });
    } catch (e) {}

    // UTF-16
    const u16bytes = strToBytes(str, 'utf16le');
    const u16pat = bytesToPattern(u16bytes);
    try {
        const matches = Memory.scanSync(mod.base, mod.size, u16pat);
        for (const m of matches) results.push({ addr: m.address, encoding: 'utf16le' });
    } catch (e) {}

    return results;
}

// ===== XREF 扫描（LEA + MOV RIP-relative + MOV imm64）=====
function findLeaXrefs(mod, targetAddr) {
    const out = [];
    const patterns = [
        '48 8d 05', '48 8d 0d', '48 8d 15', '48 8d 1d',
        '48 8d 25', '48 8d 2d', '48 8d 35', '48 8d 3d',
    ];
    for (const prefix of patterns) {
        const pat = prefix + ' ?? ?? ?? ??';
        try {
            const matches = Memory.scanSync(mod.base, mod.size, pat);
            for (const m of matches) {
                let disp;
                try { disp = m.address.add(3).readS32(); } catch (e) { continue; }
                const tgt = m.address.add(7).add(disp);
                if (tgt.equals(targetAddr)) {
                    out.push({ ref: m.address, opcode: prefix });
                }
            }
        } catch (e) {}
    }
    return out;
}

function findRipMovXrefs(mod, targetAddr) {
    const out = [];
    // Common RIP-relative MOV forms:
    // 48 8B 05 disp32    mov rax, [rip+disp]
    // 48 8D 05 disp32    lea rax, [rip+disp] (already covered but keep unified)
    // 4C 8B 05 disp32    mov r8,  [rip+disp]
    // 4C 8D 05 disp32    lea r8,  [rip+disp]
    const patterns = [
        '48 8b 05 ?? ?? ?? ??', '48 8b 0d ?? ?? ?? ??', '48 8b 15 ?? ?? ?? ??', '48 8b 1d ?? ?? ?? ??',
        '4c 8b 05 ?? ?? ?? ??', '4c 8b 0d ?? ?? ?? ??', '4c 8b 15 ?? ?? ?? ??', '4c 8b 1d ?? ?? ?? ??',
        '48 8d 05 ?? ?? ?? ??', '48 8d 0d ?? ?? ?? ??', '48 8d 15 ?? ?? ?? ??', '48 8d 1d ?? ?? ?? ??',
        '4c 8d 05 ?? ?? ?? ??', '4c 8d 0d ?? ?? ?? ??', '4c 8d 15 ?? ?? ?? ??', '4c 8d 1d ?? ?? ?? ??',
    ];
    for (const pat of patterns) {
        try {
            const matches = Memory.scanSync(mod.base, mod.size, pat);
            for (const m of matches) {
                let disp;
                try { disp = m.address.add(3).readS32(); } catch (e) { continue; }
                const tgt = m.address.add(7).add(disp);
                if (tgt.equals(targetAddr)) {
                    out.push({ ref: m.address, opcode: pat.split(' ').slice(0, 3).join(' ') });
                }
            }
        } catch (e) {}
    }
    return out;
}

function findImm64Xrefs(mod, targetAddr) {
    const out = [];
    // mov r64, imm64  => 48 B8..BF imm64 / 49 B8..BF imm64
    // We scan the raw imm64 bytes and validate preceding opcode bytes.
    const bytes = [];
    let v;
    try {
        v = BigInt(targetAddr.toString());
    } catch (e) {
        return out;
    }
    for (let i = 0; i < 8; i++) {
        bytes.push(Number(v & 0xffn));
        v = v >> 8n;
    }
    const pat = bytes.map(b => ('0' + b.toString(16)).slice(-2)).join(' ');
    try {
        const matches = Memory.scanSync(mod.base, mod.size, pat);
        for (const m of matches) {
            const p2 = m.address.sub(2);
            try {
                const b0 = p2.readU8();
                const b1 = p2.add(1).readU8();
                const isMovImm = ((b0 === 0x48 || b0 === 0x49) && b1 >= 0xB8 && b1 <= 0xBF);
                if (isMovImm) out.push({ ref: p2, opcode: `${b0.toString(16)} ${b1.toString(16)}` });
            } catch (e) {}
        }
    } catch (e) {}
    return out;
}

// ===== 反向走到函数起始 =====
function backwalkToFnStart(addr, maxBack) {
    maxBack = maxBack || 0x800;
    let p = addr;
    for (let i = 0; i < maxBack; i++) {
        try {
            const b1 = p.sub(1).readU8();
            const b2 = p.sub(2).readU8();
            // 经典函数边界:CC CC ... 之后是函数头
            if (b1 === 0xCC && b2 === 0xCC) {
                let q = p.sub(1);
                while (q.readU8() === 0xCC) q = q.sub(1);
                return q.add(1);
            }
            // ret 之后(C3 / C2)
            if (b1 === 0xC3 || b1 === 0xC2) {
                let q = p.sub(1);
                while (true) {
                    try {
                        if (q.readU8() === 0xCC) { q = q.sub(1); continue; }
                        if (q.readU8() === 0x90) { q = q.sub(1); continue; }  // NOP
                    } catch (e) { break; }
                    break;
                }
                return q.add(1);
            }
        } catch (e) {}
        p = p.sub(1);
    }
    return null;
}

// ===== 主流程 =====
console.log('======================================================');
console.log(' Qianniu OnReceived Single-Shot Probe');
console.log(`  pid=${Process.id}  Frida=${Frida.version}`);
console.log('======================================================\n');

const mod = Process.findModuleByName(HOOK_MODULE);
if (!mod) {
    console.log(`[FATAL] ${HOOK_MODULE} not loaded — wrong process. Check find_im_pid.ps1.`);
} else {
    console.log(`[+] ${HOOK_MODULE} @ ${mod.base}  size=0x${mod.size.toString(16)}`);
    console.log(`[+] scanning ${TARGET_VARIANTS.length} target string variants...\n`);

    let hookCount = 0;
    let hitCount = 0;

    for (const variant of TARGET_VARIANTS) {
        if (hookCount >= MAX_HOOKS) {
            console.log(`[stop] hit MAX_HOOKS=${MAX_HOOKS}, skipping rest`);
            break;
        }
        console.log(`\n--- Trying: "${variant}" ---`);
        const stringHits = scanStringInModule(mod, variant);
        if (stringHits.length === 0) {
            console.log(`  [STR] NOT FOUND in any encoding`);
            continue;
        }
        console.log(`  [STR] ${stringHits.length} hit(s):`);
        for (const sh of stringHits) {
            console.log(`        @ ${sh.addr}  (${sh.encoding})`);
        }

        // 对每个字符串地址找 xref（多策略）
        let foundFn = null;
        for (const sh of stringHits) {
            const xrefs = []
                .concat(findLeaXrefs(mod, sh.addr))
                .concat(findRipMovXrefs(mod, sh.addr))
                .concat(findImm64Xrefs(mod, sh.addr));
            if (xrefs.length === 0) {
                console.log(`  [XREF @${sh.addr}] no LEA/MOV/IMM64 xref`);
                continue;
            }
            console.log(`  [XREF @${sh.addr}] ${xrefs.length} reference(s):`);
            for (const x of xrefs.slice(0, 5)) {
                console.log(`        from ${x.ref}  (${x.opcode})`);
            }
            // 用第一个 xref 反向找函数起点
            const fnStart = backwalkToFnStart(xrefs[0].ref);
            if (fnStart) {
                const rva = fnStart.sub(mod.base);
                console.log(`  [FN] back-walked to ${fnStart}  (RVA 0x${rva.toString(16)})`);
                foundFn = fnStart;
                break;
            } else {
                console.log(`  [FN] backwalk failed — function start not found in 0x800 bytes`);
            }
        }

        if (!foundFn) {
            console.log(`  [SKIP] couldn't locate function for "${variant}"`);
            continue;
        }

        // 装 hook
        try {
            const tag = variant.split('::').slice(-2).join('::');  // 简短 tag
            Interceptor.attach(foundFn, {
                onEnter(args) {
                    hitCount++;
                    const t = ts();
                    console.log(`\n[${t}] [HIT #${hitCount}] ${tag}`);
                    console.log(`  this=${args[0]}  a1=${args[1]}  a2=${args[2]}  a3=${args[3]}  a4=${args[4]}`);
                    // 试着 dump a1 / a2 看是不是 message struct
                    for (let argIdx = 1; argIdx <= 3; argIdx++) {
                        const ap = args[argIdx];
                        if (!ap || ap.isNull()) continue;
                        // 检查是否可读
                        let buf = null;
                        try { buf = ap.readByteArray(256); } catch (e) {}
                        if (!buf) continue;
                        const dump = dumpBytes(buf, 256);
                        console.log(`  a${argIdx} (${ap}) first ${dump.len}/${dump.total} bytes:`);
                        console.log(`     hex: ${dump.hex.slice(0, 200)}`);
                        console.log(`     asc: ${dump.ascii}`);
                    }
                }
            });
            hookCount++;
            console.log(`  [HOOKED] OK — total hooks installed: ${hookCount}`);
        } catch (e) {
            console.log(`  [HOOK FAIL] ${e}`);
        }
    }

    console.log(`\n======================================================`);
    console.log(`[summary] strings tried=${TARGET_VARIANTS.length}  hooks installed=${hookCount}`);
    console.log(`[*] Now: have user receive a real message in Qianniu (来一条客户消息).`);
    console.log(`[*] If [HIT #N] appears with sender ID + Chinese text in 'asc' line — we win.`);
    console.log(`[*] If nothing fires within 60s of receiving — log strings + try other targets.`);
    console.log(`======================================================`);

    // 状态心跳:每 30 秒报一次,确认 Frida 还活着
    setInterval(() => {
        console.log(`[stat ${ts()}] hooks=${hookCount}  hits=${hitCount}`);
    }, 30000);
}
