/*
 * Qianniu ACCS Deep Probe v2
 * ===========================
 * Round 16 实证发现:
 *   - sendRequest field@+0x8 是 LWP 协议头:
 *       LWP /r/MessageSend/sendByReceiverScope
 *       mid:005100be
 *       receiver_nick=cnta...  sender_nick=tb42...
 *     **但 256B dump 截断了消息正文**
 *   - ACCSClient 单例前 0x400 没扫到 cross-module ptr,callback 在更深处
 *
 * v2 改动:
 *   1. sendRequest 的 ARequest 解引用 dump 扩大到 2048B(把整个 LWP body 吃下)
 *   2. ACCSClient 扫描深度扩到 0x2000,增加二级扫描:
 *      对每个发现的内部指针(RW heap 对象),再扫一层 0x400 找 cross-module ptr
 *   3. 扫描 libaccs.dll 自己的 .data 段,找其中可能保存了 callback 全局变量
 *   4. dump 大块时切片显示,只显示 ascii 看起来 informative 的段
 *
 * 关键数学:
 *   - LWP body 通常 100~1500 字节(短消息) / 几 KB(图片消息含 base64)
 *   - 2048B dump 能覆盖 95% 的文本消息场景
 */

'use strict';

const ACCS_RVA = {
    init:           0x1cc0,
    getClient:      0x2620,
    sendRequest:    0x38a0,
    registerPushCb: 0x2750,
};

// ======================
// Stability-first mode
// ======================
// Round 17+ 实测：大块“打印” + 多 callback hooks 容易导致 Qianniu 进程被保护/异常终止。
// 默认启用 SAFE_MODE：仍然可以读较大内存做“字符串命中”，但只打印少量高信号单行，避免刷屏与停机。
const SAFE_MODE = true;
const BUILD = '2026-04-28_aim-msgin_v1';
const SCAN_SHALLOW = SAFE_MODE ? 0x800 : 0x2000;  // 少扫一点，降低侵入
const SCAN_DEEP = SAFE_MODE ? 0x200 : 0x400;
const DUMP_AREQ = 384;                             // ARequest 自身小 dump
const DUMP_FIELD = 2048;                           // SAFE 也读 2KB（只做命中，不整块打印）
const MAX_CALLBACK_HOOKS = SAFE_MODE ? 3 : 8;      // SAFE 下挂 3 个：尽量命中，但控制风险
const MAX_FIELDS_PER_REQ = SAFE_MODE ? 24 : 12;    // SAFE: 多扫字段以找到 MessageSend 体
const PUSH_DEDUPE_WINDOW_MS = 1200;                // SAFE：回调去重窗口，避免刷屏

const DEEP_CHASE_ONLY_ON_INTERESTING = true;        // 只在“疑似消息体”时做深挖
const DEEP_CHASE_MAX_PTRS = 12;                     // 最多追 12 个指针，防止抖动/崩溃
const DEEP_CHASE_SCAN_BYTES = 0x60;                 // 只扫前 0x60 的指针槽位

// 在 SAFE 模式下，我们用“字节级 needle”来确认正文位置（不依赖 printable 比例）
const TEST_NEEDLES = [
    '测试abc',
    'abc',
    '收到吗1',
    '收到吗2',
    '中文测试XYZ987',
];
const _enc = (typeof TextEncoder !== 'undefined') ? new TextEncoder() : null;
const _decUtf8 = (typeof TextDecoder !== 'undefined') ? new TextDecoder('utf-8', { fatal: false }) : null;
const _decU16 = (typeof TextDecoder !== 'undefined') ? new TextDecoder('utf-16le', { fatal: false }) : null;

function encodeUtf16le(str) {
    const out = new Uint8Array(str.length * 2);
    for (let i = 0; i < str.length; i++) {
        const c = str.charCodeAt(i);
        out[i * 2] = c & 0xff;
        out[i * 2 + 1] = (c >> 8) & 0xff;
    }
    return out;
}

const NEEDLE_BYTES = [];
if (_enc) {
    for (const s of TEST_NEEDLES) {
        NEEDLE_BYTES.push({ s, enc: 'utf8', b: _enc.encode(s) });
        NEEDLE_BYTES.push({ s, enc: 'utf16le', b: encodeUtf16le(s) });
    }
}

function ts() { return new Date().toISOString().slice(11, 23); }

function extractInsertMsg(ascii) {
    if (!ascii) return null;
    const idx = ascii.indexOf('AIMMsgDBAccessor::InsertMsg');
    if (idx === -1) return null;
    // Grab a reasonable window around the marker to regex over.
    const win = ascii.slice(Math.max(0, idx - 800), Math.min(ascii.length, idx + 1800));
    // Example:
    // alibaba::ark::AIMMsgDBAccessor::InsertMsg,cid=...,mid=...,localid=...
    const m = win.match(/AIMMsgDBAccessor::InsertMsg,?cid=([^,\s]+),?mid=([^,\s]+),?localid=([^,\s]+)/);
    if (!m) return { raw: win };
    return { cid: m[1], mid: m[2], localid: m[3], raw: win };
}

function extractLwpMeta(ascii) {
    if (!ascii) return null;
    const i = ascii.indexOf('LWP ');
    if (i === -1) return null;
    const head = ascii.slice(i, Math.min(ascii.length, i + 400)); // 只拿头部
    const pathM = head.match(/LWP\s+([^\r\n]+)/);
    const midM = head.match(/\bmid:([0-9a-fA-F]+)\b/);
    const lenM = head.match(/\blen:(\d+)\b/);
    const dtM  = head.match(/\bdt:([^\r\n]+)\b/);
    return {
        path: pathM ? pathM[1] : null,
        mid: midM ? midM[1] : null,
        len: lenM ? parseInt(lenM[1], 10) : null,
        dt: dtM ? dtM[1] : null,
        raw: head.replace(/\s+/g, ' ').slice(0, 220),
    };
}

function indexOfBytes(hay, needle) {
    if (!hay || !needle || needle.length === 0 || hay.length < needle.length) return -1;
    outer: for (let i = 0; i <= hay.length - needle.length; i++) {
        for (let j = 0; j < needle.length; j++) {
            if (hay[i + j] !== needle[j]) continue outer;
        }
        return i;
    }
    return -1;
}

function looksLikeCJK(s) {
    if (!s) return false;
    return /[\u4e00-\u9fff]/.test(s);
}

function decodeSlice(raw, start, end) {
    if (!raw || start < 0 || end <= start || end > raw.length) return { u8: null, u16: null };
    const slice = raw.slice(start, end);
    let u8 = null, u16 = null;
    try { if (_decUtf8) u8 = _decUtf8.decode(slice); } catch (e) {}
    try { if (_decU16) u16 = _decU16.decode(slice); } catch (e) {}
    return { u8, u16 };
}

function extractTextFromSendRaw(dumpObj) {
    // Use raw bytes, not ascii, to recover non-ASCII message text.
    if (!dumpObj || !dumpObj.raw) return null;
    const raw = dumpObj.raw;
    if (!_enc) return null;
    const aNeedle = _enc.encode('@cntaobao');
    const rNeedle = _enc.encode('receiver_nick');
    const aPos = indexOfBytes(raw, aNeedle);
    const rPos = indexOfBytes(raw, rNeedle);
    if (aPos === -1 || rPos === -1 || rPos <= aPos) return null;
    // Take a bounded window between anchor and receiver_nick
    const start = Math.min(raw.length, aPos + aNeedle.length);
    const end = Math.min(raw.length, rPos);
    const { u8, u16 } = decodeSlice(raw, start, end);
    // Clean noisy output
    const clean = (s) => (s || '')
        .replace(/\u0000/g, '')
        .replace(/\r/g, ' ')
        .replace(/\n/g, ' ')
        .replace(/\s+/g, ' ')
        .trim()
        .slice(0, 120);
    const cu8 = clean(u8);
    const cu16 = clean(u16);
    return { u8: cu8, u16: cu16 };
}

function lwpBodySnippet(ascii) {
    if (!ascii) return null;
    const i = ascii.indexOf('LWP ');
    if (i === -1) return null;
    const seg = ascii.slice(i, Math.min(ascii.length, i + 2000));
    const j = seg.indexOf('\\n\\n');
    if (j === -1) return null;
    const body = seg.slice(j + 4);
    // compress whitespace but preserve visible tokens
    const one = body.replace(/\\r/g, '\\\\r').replace(/\\n/g, '\\\\n');
    const compact = one.replace(/[\\.]{5,}/g, '...').replace(/\\s+/g, ' ');
    return compact.slice(0, 260);
}

function extractOutTextFromSendByReceiverScope(ascii) {
    if (!ascii) return null;
    const i = ascii.indexOf('LWP ');
    if (i === -1) return null;
    const seg = ascii.slice(i, Math.min(ascii.length, i + 4096));
    const j = seg.indexOf('\\n\\n');
    if (j === -1) return null;
    const body = seg.slice(j + 4);
    // Heuristic: in observed dumps, plain text often appears before "receiver_nick".
    const rn = body.indexOf('receiver_nick');
    if (rn === -1) return null;
    const left = body.slice(0, rn);
    // Remove obvious noise: long runs of '.' (non-printables) and collapse whitespace.
    const cleaned = left
        .replace(/[\\.]{5,}/g, ' ')
        .replace(/\\r/g, ' ')
        .replace(/\\n/g, ' ')
        .replace(/\s+/g, ' ')
        .trim();
    // If there's a cid anchor, take the tail after it.
    // Example contains "...*3971...@cntaobao ... abc ... receiver_nick..."
    const anchor = '@cntaobao';
    let cand = cleaned;
    const a = cleaned.lastIndexOf(anchor);
    if (a !== -1) cand = cleaned.slice(a + anchor.length).trim();
    // Trim to a reasonable length and strip remaining protocol-ish tokens.
    cand = cand.replace(/^[:=,]+/, '').trim();
    if (!cand) return null;
    // Avoid dumping metadata as "text"
    if (cand.includes('sender_nick') || cand.includes('receiverBizDomain')) return null;
    // Keep only the first ~80 visible chars for safety.
    return cand.slice(0, 80);
}

function printLwpLine(t, tag, ascii, dumpObj) {
    const m = extractLwpMeta(ascii);
    if (!m) return;
    const parts = [];
    if (m.path) parts.push(`path=${m.path}`);
    if (m.mid) parts.push(`mid=${m.mid}`);
    if (m.len !== null) parts.push(`len=${m.len}`);
    if (m.dt) parts.push(`dt=${m.dt}`);
    const line = `[${t}] [SEND-LWP ${tag}] ${parts.join(' ') || m.raw}`;
    console.log(line);
    // For sendByReceiverScope, print a tiny body snippet to expose potential content fields.
    if (SAFE_MODE && m.path && m.path.indexOf('/r/MessageSend/sendByReceiverScope') !== -1) {
        const sn = lwpBodySnippet(ascii);
        if (sn) console.log(`  body: ${sn}`);
        // Only treat as "outgoing message text" when it comes from sendRequest (SEND#...),
        // not when a PUSH callback accidentally references an old outgoing request object.
        if (tag.indexOf('SEND#') === 0) {
            const txt = extractOutTextFromSendByReceiverScope(ascii);
            if (txt) console.log(`  [MSG-OUT] text=${txt}`);
            const rawTxt = extractTextFromSendRaw(dumpObj);
            if (rawTxt) {
                if (looksLikeCJK(rawTxt.u8)) console.log(`  [MSG-OUT-U8] text=${rawTxt.u8}`);
                if (looksLikeCJK(rawTxt.u16)) console.log(`  [MSG-OUT-U16] text=${rawTxt.u16}`);
            }
        }
    }
}

function maybePrintInsertMsg(t, srcTag, ascii) {
    const info = extractInsertMsg(ascii);
    if (!info) return;
    if (info.cid && info.mid && info.localid) {
        console.log(`[${t}] [DB-INSERT ${srcTag}] cid=${info.cid} mid=${info.mid} localid=${info.localid}`);
    } else {
        // Fallback when regex doesn't fully match (still useful breadcrumb)
        const snippet = (info.raw || '').replace(/\s+/g, ' ').slice(0, 520);
        console.log(`[${t}] [DB-INSERT ${srcTag}] hit (unparsed) ${snippet}`);
    }
}

function dumpMem(p, max) {
    max = max || 256;
    let buf;
    try { buf = p.readByteArray(max); }
    catch (e) { return null; }
    const u8 = new Uint8Array(buf);
    let ascii = '';
    let printable = 0;
    for (let i = 0; i < u8.length; i++) {
        const c = u8[i];
        if (c >= 0x20 && c < 0x7f) {
            ascii += String.fromCharCode(c);
            printable++;
        } else if (c === 0x0a) { ascii += '\\n'; }
        else if (c === 0x0d) { ascii += '\\r'; }
        else { ascii += '.'; }
    }
    return { ascii, len: u8.length, printable, raw: u8 };
}

function dumpMemMaybeIndirect(p, max) {
    // Some callbacks pass pointer-to-pointer. Try direct first, then one indirection.
    const d0 = dumpMem(p, max);
    if (d0) return { d: d0, base: p, indirections: 0 };
    try {
        if (!p || p.isNull()) return null;
        if (!isReadable(p, 8)) return null;
        const p2 = p.readPointer();
        if (!p2 || p2.isNull()) return null;
        if (!isReadable(p2, 16)) return null;
        const d1 = dumpMem(p2, max);
        if (!d1) return null;
        return { d: d1, base: p2, indirections: 1 };
    } catch (e) {
        return null;
    }
}

function findSubarray(hay, needle) {
    if (!hay || !needle || needle.length === 0 || hay.length < needle.length) return -1;
    outer: for (let i = 0; i <= hay.length - needle.length; i++) {
        for (let j = 0; j < needle.length; j++) {
            if (hay[i + j] !== needle[j]) continue outer;
        }
        return i;
    }
    return -1;
}

function tryReadUtf8(p, maxLen) {
    try {
        return p.readUtf8String(maxLen || 160);
    } catch (e) {
        return null;
    }
}

function tryReadUtf16(p, maxLenChars) {
    try {
        return p.readUtf16String(maxLenChars || 120);
    } catch (e) {
        return null;
    }
}

function scanNeedleBytesInHay(hay, nb) {
    const pos = findSubarray(hay, nb.b);
    if (pos === -1) return null;
    return { pos };
}

function scanNeedlesAndPrint(t, tag, basePtr, dumpObj, force) {
    if (!SAFE_MODE) return;
    if (!_enc || !dumpObj || !dumpObj.raw || NEEDLE_BYTES.length === 0) return;
    if (!force && DEEP_CHASE_ONLY_ON_INTERESTING) {
        // Only spend cycles when the ascii already hints message-related content.
        const a = dumpObj.ascii || '';
        const interesting =
            (a.indexOf('AIMMsgDBAccessor::InsertMsg') !== -1) ||
            (a.indexOf('receiver_nick') !== -1) ||
            (a.indexOf('/r/MessageSend/sendByReceiverScope') !== -1) ||
            (a.indexOf('LWP ') !== -1);
        if (!interesting) return;
    }
    const hay = dumpObj.raw;
    for (const nb of NEEDLE_BYTES) {
        const hit = scanNeedleBytesInHay(hay, nb);
        if (!hit) continue;
        const pos = hit.pos;
        const abs = basePtr.add(pos);
        const s1 = tryReadUtf8(abs, 200);
        const s2 = tryReadUtf8(basePtr.add(Math.max(0, pos - 32)), 260);
        console.log(`[${t}] [TEXT-HIT ${tag}] needle="${nb.s}" enc=${nb.enc} at +0x${pos.toString(16)} abs=${abs}`);
        if (s1) console.log(`  utf8@hit: ${s1.replace(/\r/g, '\\r').replace(/\n/g, '\\n')}`);
        else if (s2) console.log(`  utf8@near: ${s2.replace(/\r/g, '\\r').replace(/\n/g, '\\n')}`);
        const u16 = tryReadUtf16(abs, 120);
        if (u16 && u16.replace(/\u0000/g, '').trim().length >= 2) {
            console.log(`  u16@hit: ${u16.replace(/\r/g, '\\r').replace(/\n/g, '\\n')}`);
        }
        return; // 只打第一个命中，避免刷屏
    }

    // If no direct hit, do a shallow pointer chase: many payloads store text in separately allocated buffers.
    // Keep it VERY bounded in SAFE mode to avoid crashing the process.
    try {
        const maxScan = Math.min(hay.length, DEEP_CHASE_SCAN_BYTES);
        let chased = 0;
        for (let off = 0; off + 8 <= maxScan; off += 8) {
            if (chased >= DEEP_CHASE_MAX_PTRS) break;
            let p2;
            try { p2 = basePtr.add(off).readPointer(); } catch (e) { continue; }
            if (!p2 || p2.isNull()) continue;
            if (!isReadable(p2, 16)) continue;
            chased++;
            const d2 = dumpMem(p2, 2048);
            if (!d2 || !d2.raw) continue;
            for (const nb of NEEDLE_BYTES) {
                const hit2 = scanNeedleBytesInHay(d2.raw, nb);
                if (!hit2) continue;
                const pos2 = hit2.pos;
                const abs2 = p2.add(pos2);
                console.log(`[${t}] [TEXT-HIT-DEEP ${tag}] needle="${nb.s}" enc=${nb.enc} via@+0x${off.toString(16)} ptr=${p2} hit=+0x${pos2.toString(16)} abs=${abs2}`);
                const s1 = tryReadUtf8(abs2, 200);
                if (s1) console.log(`  utf8@hit: ${s1.replace(/\r/g, '\\r').replace(/\n/g, '\\n')}`);
                const u16 = tryReadUtf16(abs2, 120);
                if (u16 && u16.replace(/\u0000/g, '').trim().length >= 2) console.log(`  u16@hit: ${u16.replace(/\r/g, '\\r').replace(/\n/g, '\\n')}`);
                return;
            }
        }
    } catch (e) {
        // ignore
    }
}

function scanNeedlesTwoHop(t, tag, p) {
    // For callbacks that pass opaque structs: scan p (2KB) and then pointers inside p (2KB each).
    // This is still bounded and only runs in SAFE mode.
    const got = dumpMemMaybeIndirect(p, 2048);
    if (!got) return;
    scanNeedlesAndPrint(t, tag, got.base, got.d, true);
}

// 把长 ascii 切成行,避免行太长不可读
function asciiLines(s, lineLen) {
    lineLen = lineLen || 100;
    const out = [];
    for (let i = 0; i < s.length; i += lineLen) {
        out.push(s.slice(i, i + lineLen));
    }
    return out;
}

function isLikelyPointer(p, mod_ranges) {
    if (!p || p.isNull()) return null;
    for (const r of mod_ranges) {
        if (p.compare(r.base) >= 0 && p.compare(r.base.add(r.size)) < 0) return r;
    }
    return null;
}

function isReadable(p, n) {
    if (!p || p.isNull()) return false;
    try { p.readByteArray(n || 8); return true; }
    catch (e) { return false; }
}

function isHeapPointer(p) {
    // Heuristic: heap pointers on x64 Windows are typically 0x1XXXXXXXXXX or 0x2XXXXXXXXXX range
    // and definitely NOT in module range (those are checked separately)
    if (!p || p.isNull()) return false;
    const v = p.toString();
    // Avoid obvious non-pointers
    if (v === '0x0' || v === '0x1' || v === '0xffffffffffffffff') return false;
    if (!isReadable(p, 8)) return false;
    return true;
}

function getCodeRanges() {
    const out = [];
    for (const name of ['aim.dll', 'libaccs.dll', 'MessageSDKBiz.dll', 'MessageSDKModel.dll',
                         'qnbiz.dll', 'qnmodel.dll', 'AppBiz.dll', 'syncsdkbiz.dll',
                         'AliRender.exe', 'AliWorkbench.exe']) {
        const m = Process.findModuleByName(name);
        if (m) out.push({ name: m.name, base: m.base, size: m.size });
    }
    return out;
}

console.log('======================================================');
console.log(' Qianniu ACCS Deep Probe v2 — bigger dumps + 2-level scan');
console.log(`  pid=${Process.id}  Frida=${Frida.version}  SAFE_MODE=${SAFE_MODE}  BUILD=${BUILD}`);
console.log('======================================================');

const libaccs = Process.findModuleByName('libaccs.dll');
if (!libaccs) {
    console.log('[FATAL] libaccs.dll not loaded');
} else {
    console.log(`[+] libaccs.dll @ ${libaccs.base}  size=0x${libaccs.size.toString(16)}`);
    const codeRanges = getCodeRanges();
    console.log(`[+] tracking ${codeRanges.length} code modules`);

    let hitCount = 0;
    let cbHookCount = 0;
    const seenAddrs = new Set();
    const candidateCallbacks = new Set();

    // SAFE: suppress extremely chatty callbacks
    const pushSeen = new Map(); // key -> last_ts_ms
    function shouldPrintPush(tag, args) {
        if (!SAFE_MODE) return true;
        const a1 = args[1] ? args[1].toString() : 'null';
        const a2 = args[2] ? args[2].toString() : 'null';
        const key = `${tag}|a1=${a1}|a2=${a2}`;
        const now = Date.now();
        const last = pushSeen.get(key) || 0;
        if (now - last < PUSH_DEDUPE_WINDOW_MS) return false;
        pushSeen.set(key, now);
        // Prevent unbounded growth
        if (pushSeen.size > 5000) pushSeen.clear();
        return true;
    }

    // ===== A: hook sendRequest, dump 2KB per pointer field =====
    const sendRequest = libaccs.base.add(ACCS_RVA.sendRequest);
    Interceptor.attach(sendRequest, {
        onEnter(args) {
            hitCount++;
            const reqPtr = args[1];
            if (!reqPtr || reqPtr.isNull()) return;
            const t = ts();

            const d1 = dumpMem(reqPtr, DUMP_AREQ);
            if (!d1) return;
            if (!SAFE_MODE) {
                console.log(`\n[${t}] [SEND #${hitCount}] ARequest*=${reqPtr}  (${d1.len}B)`);
                console.log(`  asc: ${d1.ascii.slice(0, 200)}`);
            }

            // 在 L1 找指针字段
            let printedFields = 0;
            for (let off = 0; off < d1.len - 8; off += 8) {
                if (printedFields >= MAX_FIELDS_PER_REQ) break;
                let ptrCand;
                try { ptrCand = reqPtr.add(off).readPointer(); }
                catch (e) { continue; }
                if (!ptrCand || ptrCand.isNull()) continue;
                if (!isHeapPointer(ptrCand)) continue;

                // probe 32B 看是否值得 dump
                let probe;
                try { probe = ptrCand.readByteArray(32); }
                catch (e) { continue; }
                const probeU8 = new Uint8Array(probe);
                let nonzero = 0, nonpattern = 0;
                for (let i = 0; i < probeU8.length; i++) {
                    if (probeU8[i] !== 0) nonzero++;
                    if (probeU8[i] !== 0xCC && probeU8[i] !== 0xCD) nonpattern++;
                }
                if (nonzero < 4 || nonpattern < 8) continue;

                // 大 dump
                const d2 = dumpMem(ptrCand, DUMP_FIELD);
                if (!d2) continue;
                // SAFE_MODE 下允许低 printable，只要能命中 InsertMsg / LWP / 文本 needle
                if (!SAFE_MODE && d2.printable < 30) continue;

                const seenKey = `${ptrCand.toString()}_${off}`;
                if (seenAddrs.has(seenKey)) continue;
                seenAddrs.add(seenKey);

                const fieldTag = `SEND#${hitCount}@field+0x${off.toString(16)}`;
                // SAFE_MODE：只打单行信号，不整块打印
                printLwpLine(t, fieldTag, d2.ascii, d2);
                maybePrintInsertMsg(t, fieldTag, d2.ascii);
                scanNeedlesAndPrint(t, fieldTag, ptrCand, d2);
                if (!SAFE_MODE) {
                    console.log(`  → field@+0x${off.toString(16).padStart(2,'0')} -> ${ptrCand}  (${d2.len}B):`);
                    const lines = asciiLines(d2.ascii, 100);
                    for (const ln of lines) console.log(`      ${ln}`);
                }
                printedFields++;
            }
        }
    });
    console.log(`[+] hooked sendRequest @ ${sendRequest}  (dump per field = ${DUMP_FIELD}B)`);

    // ===== B: 二级扫描 ACCSClient =====
    try {
        const getClientFn = new NativeFunction(libaccs.base.add(ACCS_RVA.getClient), 'pointer', []);
        const accsClient = getClientFn();
        if (accsClient.isNull()) {
            console.log(`[!] ACCSClient::getClient() returned NULL`);
        } else {
            console.log(`\n[+] ACCSClient instance: ${accsClient}`);

            // L1 dump - asc
            const l1 = dumpMem(accsClient, 256);
            if (l1) console.log(`[+] L1 first 256B asc: ${l1.ascii.slice(0, 200)}`);

            // L1 扫描:找内部指针(包括跨模块和堆指针)
            const heapPointers = [];        // 内部堆对象
            const crossModulePointers = []; // 直接指向用户模块代码段

            for (let off = 0; off < SCAN_SHALLOW; off += 8) {
                let p;
                try { p = accsClient.add(off).readPointer(); }
                catch (e) { continue; }
                if (!p || p.isNull()) continue;
                const v = p.toString();
                if (v === '0x1' || v === '0xffffffffffffffff') continue;

                const codeOwner = isLikelyPointer(p, codeRanges);
                if (codeOwner) {
                    if (codeOwner.name !== 'libaccs.dll') {
                        crossModulePointers.push({ off, ptr: p, mod: codeOwner.name });
                    }
                } else if (isHeapPointer(p)) {
                    heapPointers.push({ off, ptr: p });
                }
            }

            console.log(`[+] L1 scan: ${crossModulePointers.length} cross-module ptrs, ${heapPointers.length} heap ptrs`);
            for (const c of crossModulePointers) {
                console.log(`    @+0x${c.off.toString(16)}  ${c.ptr}  → ${c.mod}`);
            }

            // L2 扫描:对每个 heap 指针,扫前 0x400 字节看是否藏跨模块指针
            console.log(`[+] L2 scan: dereferencing ${heapPointers.length} heap pointers...`);
            const l2_findings = [];
            for (const hp of heapPointers) {
                for (let off2 = 0; off2 < SCAN_DEEP; off2 += 8) {
                    let p2;
                    try { p2 = hp.ptr.add(off2).readPointer(); }
                    catch (e) { break; }
                    if (!p2 || p2.isNull()) continue;
                    const owner = isLikelyPointer(p2, codeRanges);
                    if (!owner) continue;
                    if (owner.name === 'libaccs.dll') continue;
                    l2_findings.push({
                        l1_off: hp.off, l1_ptr: hp.ptr,
                        l2_off: off2, l2_ptr: p2,
                        mod: owner.name
                    });
                }
            }
            console.log(`[+] L2 found ${l2_findings.length} cross-module pointer(s) at depth 2`);
            if (!SAFE_MODE) {
                for (const f of l2_findings.slice(0, 30)) {
                    console.log(`    L1@+0x${f.l1_off.toString(16).padStart(3,'0')}=${f.l1_ptr}  →  L2@+0x${f.l2_off.toString(16).padStart(3,'0')}=${f.l2_ptr}  (${f.mod})`);
                }
            }

            // 合并候选,装 hook
            const allCandidates = [
                ...crossModulePointers.map(c => ({ ptr: c.ptr, mod: c.mod, tag: `L1+0x${c.off.toString(16)}`, depth: 1 })),
                ...l2_findings.map(f => ({ ptr: f.l2_ptr, mod: f.mod, tag: `L1+0x${f.l1_off.toString(16)}/L2+0x${f.l2_off.toString(16)}`, depth: 2 })),
            ];

            // 优先 aim.dll / MessageSDKBiz.dll 的候选
            allCandidates.sort((a, b) => {
                const score = (m) => {
                    if (m === 'aim.dll') return 0;
                    if (m === 'MessageSDKBiz.dll') return 1;
                    if (m === 'MessageSDKModel.dll') return 2;
                    return 9;
                };
                return score(a.mod) - score(b.mod);
            });

            console.log(`[+] installing up to ${MAX_CALLBACK_HOOKS} callback hooks (priority aim.dll first)...`);
            for (const c of allCandidates) {
                if (cbHookCount >= MAX_CALLBACK_HOOKS) break;
                if (candidateCallbacks.has(c.ptr.toString())) continue;
                candidateCallbacks.add(c.ptr.toString());
                const modBase = Process.findModuleByName(c.mod).base;
                const rva = c.ptr.sub(modBase);
                const tag = `CB:${c.mod}+0x${rva.toString(16)}@${c.tag}`;
                try {
                    Interceptor.attach(c.ptr, {
                        onEnter(args) {
                            const t = ts();
                            const isAim = tag.indexOf('CB:aim.dll') !== -1;
                            const allow = shouldPrintPush(tag, args);
                            if (allow) {
                                const mark = isAim ? 'PUSH!AIM' : 'PUSH?';
                                console.log(`\n[${t}] [${mark} ${tag}] this=${args[0]} a1=${args[1]} a2=${args[2]} a3=${args[3]}`);
                            }
                            for (let ai = 0; ai <= 4; ai++) {
                                const ap = args[ai];
                                if (!ap || ap.isNull()) continue;
                                // SAFE_MODE: still read 2KB to look for InsertMsg/LWP, but don't print the whole dump
                                const got = dumpMemMaybeIndirect(ap, SAFE_MODE ? 2048 : 1024);
                                if (!got) continue;
                                const d = got.d;
                                // NOTE: do NOT gate on printable in SAFE_MODE; many useful payloads are binary with sparse text.
                                if (!SAFE_MODE && d.printable < 10) continue;
                                const indir = got.indirections ? `*${got.indirections}` : '';
                                const src = `${isAim ? 'PUSH!AIM' : 'PUSH?'}${tag}@a${ai}${indir}`;
                                maybePrintInsertMsg(t, src, d.ascii);
                                printLwpLine(t, src, d.ascii, d);
                                // For PUSH callbacks, always run a bounded needle scan (utf8+utf16le),
                                // even when the local ascii doesn't look "interesting".
                                if (SAFE_MODE && (isAim || tag.indexOf('CB:') !== -1)) {
                                    scanNeedlesTwoHop(t, src, ap);
                                } else {
                                    scanNeedlesAndPrint(t, src, got.base, d);
                                }
                                if (!SAFE_MODE) {
                                    console.log(`  a${ai}(${ap}) ${d.len}B:`);
                                    const lines = asciiLines(d.ascii, 100);
                                    for (const ln of lines.slice(0, 20)) console.log(`      ${ln}`);
                                }
                            }
                        }
                    });
                    cbHookCount++;
                    console.log(`    [HOOKED] ${tag}`);
                } catch (e) {
                    console.log(`    [HOOK FAIL] ${tag}: ${e.message || e}`);
                }
            }
            console.log(`[+] callback hooks installed: ${cbHookCount}`);
        }
    } catch (e) {
        console.log(`[!] ACCSClient introspection error: ${e}`);
    }

    setInterval(() => {
        console.log(`[stat ${ts()}] sendRequest hits=${hitCount}  cb-hooks=${cbHookCount}`);
    }, 30000);

    console.log('\n======================================================');
    console.log('[*] Now in Qianniu:');
    console.log('    1. Send a message → expect [SEND #N] with longer LWP body in field+0x8');
    console.log('    2. Receive a message → expect [PUSH? CB:...]');
    console.log('======================================================');
}
