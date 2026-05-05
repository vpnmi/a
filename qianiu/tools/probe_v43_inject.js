/*
 * Qianniu Outbound Injection — Phase 3: Controlled Inject (v43)
 * =============================================================
 * 工作流:
 *   1) attach 探针(1 个 hook,sendRequest)
 *   2) 在千牛聊天窗手动发 ONE 条模板消息(任意文本,长度任意),
 *      探针自动捕获 → 进入 ready 状态
 *   3) Cursor 里通过 rpc.exports 主动注入:
 *        rpc.exports.info()                       — 看模板状态
 *        rpc.exports.replay()                     — 原样重发(verbatim)
 *        rpc.exports.sendText("any text")         — 改文本注入
 *
 * 注入逻辑(基于 v41 capture 实证):
 *   - ARequest 头浅克隆 0x100 字节,独立内存
 *   - +0x8 指向**全新构建的 LWP 帧**:重新拼 header(更新 len:)+ MsgPack body
 *     (在 body 里找到原文本的 MsgPack str 段,前缀 + 文本一起替换为新长度)
 *   - +0x18 ctx 浅共享原指针 — 假设是 connection-level 状态可重入
 *
 * 风险与备案:
 *   - 千牛崩 → +0x18 ctx 必须深克隆(P3-B,留给下一探针)
 *   - 客户端收到旧文本而非新文本 → MsgPack body 里有 E2EE/签名块
 *     (capture JSON 里末尾大段 base64),需要剥离或重签名(P3-C)
 *   - return 非零 → libaccs 拒绝,看码反推
 *
 * Hook 数 = 1。reentry guard 防 replay/inject 调用回环。
 */

'use strict';

const BUILD = '2026-04-29_inject_v43_1_mid_unique';
const SEND_RVA = 0x38a0;
const TARGET_LWP_PATH = '/r/MessageSend/sendByReceiverScope';
const AREQ_HEADER_CLONE = 0x100;
const BODY_CLONE_PADDING = 64;

function ts() { return new Date().toISOString().slice(11, 23); }
function isReadable(p, n) { try { p.readByteArray(n || 8); return true; } catch (e) { return false; } }

function utf8Encode(s) {
    if (typeof TextEncoder !== 'undefined') return new TextEncoder().encode(s);
    const out = [];
    for (let i = 0; i < s.length; i++) {
        const c = s.charCodeAt(i);
        if (c < 0x80) out.push(c);
        else if (c < 0x800) out.push(0xc0 | (c >> 6), 0x80 | (c & 0x3f));
        else out.push(0xe0 | (c >> 12), 0x80 | ((c >> 6) & 0x3f), 0x80 | (c & 0x3f));
    }
    return new Uint8Array(out);
}

function utf8Decode(u8) {
    if (typeof TextDecoder !== 'undefined') return new TextDecoder('utf-8').decode(u8);
    return Array.from(u8).map(c => String.fromCharCode(c)).join('');
}

function msgpackStrPrefix(byteLen) {
    if (byteLen <= 31) return new Uint8Array([0xa0 | byteLen]);
    if (byteLen <= 255) return new Uint8Array([0xd9, byteLen]);
    if (byteLen <= 65535) return new Uint8Array([0xda, (byteLen >> 8) & 0xff, byteLen & 0xff]);
    throw new Error('text too long: ' + byteLen);
}

// 在 body bytes 中找到一段 MsgPack 字符串(prefix + utf8 bytes 完全匹配)
function findMsgPackStr(body, textUtf8) {
    const n = textUtf8.length;
    for (let i = 1; i < body.length - n; i++) {
        let match = true;
        for (let j = 0; j < n; j++) {
            if (body[i + j] !== textUtf8[j]) { match = false; break; }
        }
        if (!match) continue;
        const p1 = body[i - 1];
        if ((p1 & 0xe0) === 0xa0 && (p1 & 0x1f) === n) {
            return { textOffset: i, prefixOffset: i - 1, prefixLen: 1, oldTotal: 1 + n };
        }
        if (i >= 2 && body[i - 2] === 0xd9 && body[i - 1] === n) {
            return { textOffset: i, prefixOffset: i - 2, prefixLen: 2, oldTotal: 2 + n };
        }
        if (i >= 3 && body[i - 3] === 0xda && ((body[i - 2] << 8) | body[i - 1]) === n) {
            return { textOffset: i, prefixOffset: i - 3, prefixLen: 3, oldTotal: 3 + n };
        }
    }
    return null;
}

function concatU8(arrs) {
    let total = 0;
    for (const a of arrs) total += a.length;
    const out = new Uint8Array(total);
    let off = 0;
    for (const a of arrs) { out.set(a, off); off += a.length; }
    return out;
}

// +0x8 指向的缓冲可能含前置非 UTF-8/0x00,不能用 readUtf8String(256) 直读;从字节里找 "LWP " 与 \n\n
function parseLwpFrameFromBodyPtr(bodyPtr) {
    const max = 16384;
    let raw;
    try { raw = bodyPtr.readByteArray(max); } catch (e) { return null; }
    if (!raw) return null;
    const u8 = new Uint8Array(raw);
    let i0 = -1;
    for (let i = 0; i <= u8.length - 4; i++) {
        if (u8[i] === 0x4c && u8[i + 1] === 0x57 && u8[i + 2] === 0x50 && u8[i + 3] === 0x20) {
            i0 = i;
            break;
        }
    }
    if (i0 < 0) return null;
    let sep = -1;
    for (let j = i0; j < u8.length - 1; j++) {
        if (u8[j] === 0x0a && u8[j + 1] === 0x0a) {
            sep = j + 2;
            break;
        }
    }
    if (sep < 0) return null;
    let headerText = '';
    for (let k = i0; k < sep; k++) {
        const c = u8[k];
        if (c !== 0x0a && (c < 0x20 || c > 0x7e)) return null;
        headerText += String.fromCharCode(c);
    }
    return { u8, i0, sep, headerText };
}

console.log('======================================================');
console.log(' Qianniu Inject v43 — controllable outbound injection');
console.log(`  pid=${Process.id}  Frida=${Frida.version}  BUILD=${BUILD}`);
console.log('======================================================');

const libaccs = Process.findModuleByName('libaccs.dll');
if (!libaccs) {
    console.log('[FATAL] libaccs.dll not loaded — wrong PID');
    throw new Error('no libaccs');
}
console.log(`[+] libaccs.dll @ ${libaccs.base}`);

const sendAddr = libaccs.base.add(SEND_RVA);
const sendFn = new NativeFunction(sendAddr, 'pointer', ['pointer', 'pointer']);

let template = null;     // 捕获后存模板
let inInject = false;    // reentry guard
let totalHits = 0;
let injectCount = 0;
let midSeq = null;

Interceptor.attach(sendAddr, {
    onEnter(args) {
        totalHits++;
        if (inInject) return;     // 自家 inject 引发的 hook,跳过
        if (template) return;      // 模板已有,不重抓

        const reqPtr = args[1];
        if (!reqPtr || reqPtr.isNull()) {
            return;
        }

        let bodyPtr;
        try { bodyPtr = reqPtr.add(0x8).readPointer(); } catch (e) {
            return;
        }
        if (!bodyPtr || bodyPtr.isNull() || !isReadable(bodyPtr, 64)) return;

        const parsed = parseLwpFrameFromBodyPtr(bodyPtr);
        if (!parsed) return;
        const { u8, i0, sep, headerText } = parsed;
        if (headerText.indexOf(TARGET_LWP_PATH) === -1) {
            const line0 = headerText.split('\n')[0];
            const msg = `[${ts()}] [SKIP] hit #${totalHits} want "${TARGET_LWP_PATH}"  line0=${line0.slice(0, 140)}`;
            try {
                const payload = { v43diag: 'skip', text: msg };
                if (typeof setImmediate === 'function') setImmediate(() => send(payload));
                else setTimeout(() => send(payload), 0);
            } catch (e) {}
            return;
        }

        const mLen = headerText.match(/len:(\d+)/);
        if (!mLen) return;
        const lwpBodyLen = parseInt(mLen[1], 10);
        const headerBytes = sep - i0;
        const totalLwpBytes = headerBytes + lwpBodyLen;
        if (i0 + totalLwpBytes > u8.length) return;

        const frameU8 = u8.subarray(i0, i0 + totalLwpBytes);
        let areqBytes;
        try { areqBytes = reqPtr.readByteArray(AREQ_HEADER_CLONE); } catch (e) { return; }

        const headerStr = headerText;
        const bodyU8 = frameU8.slice(headerBytes);

        template = {
            thisPtr: ptr(args[0].toString()),
            originalAreq: reqPtr,
            originalBody: bodyPtr,
            areqBytes: new Uint8Array(areqBytes),
            headerStr,           // ASCII LWP header(末尾 \n\n)
            bodyBytes: bodyU8,   // MsgPack body(纯净)
            lwpBodyLen,
            capturedAt: ts(),
        };

        console.log(`\n[${ts()}] [✓ TEMPLATE CAPTURED] hit #${totalHits}`);
        console.log(`  ARequest=${reqPtr}  bodyPtr=${bodyPtr}`);
        console.log(`  LWP header (${headerBytes}B): ${headerStr.replace(/\n/g, '\\n')}`);
        console.log(`  body bytes: ${lwpBodyLen}`);
        console.log(`  +0x18 ctx: ${reqPtr.add(0x18).readPointer()}`);
        console.log(`\n[*] 模板已锁定。Cursor 里现在可以调:`);
        console.log(`    rpc.exports.info()`);
        console.log(`    rpc.exports.replay()                — 原样重发`);
        console.log(`    rpc.exports.sendText("hello AI")    — 改文本注入(需提供 oldText 或自动猜)`);
    }
});
console.log(`[+] hooked sendRequest @ libaccs+0x${SEND_RVA.toString(16)}`);
console.log('[*] 现在请在千牛聊天窗里手动发一条文本消息(任意内容,任意长度)。');

setInterval(() => {
    if (!template) {
        console.log(`[wait ${ts()}] hits=${totalHits} captured=no — please send a normal text in Qianniu chat`);
    }
}, 8000);

// ---------- 核心:用模板构造新 ARequest 并调用 sendRequest ----------

function nextMidHex() {
    if (midSeq === null) {
        const m = template.headerStr.match(/mid:([0-9a-fA-F]+)\s+\d+/);
        if (!m) throw new Error('mid parse failed from template header');
        midSeq = parseInt(m[1], 16);
        if (!Number.isFinite(midSeq)) throw new Error('mid parse not finite');
    }
    midSeq += 1;
    const out = midSeq.toString(16);
    return out.padStart(8, '0');
}

function buildAndSend(newBodyU8, overrideMidHex) {
    let newHeader = template.headerStr.replace(/len:\d+/, `len:${newBodyU8.length}`);
    if (overrideMidHex) {
        newHeader = newHeader.replace(/mid:[0-9a-fA-F]+\s+\d+/, `mid:${overrideMidHex} 0`);
    }
    const newHeaderU8 = utf8Encode(newHeader);
    const newFrame = concatU8([newHeaderU8, newBodyU8]);

    const cloneBody = Memory.alloc(newFrame.length);
    cloneBody.writeByteArray(Array.from(newFrame));

    const cloneAreq = Memory.alloc(AREQ_HEADER_CLONE);
    cloneAreq.writeByteArray(Array.from(template.areqBytes));
    cloneAreq.add(0x8).writePointer(cloneBody);

    console.log(`\n[${ts()}] [INJECT #${++injectCount}] cloneAreq=${cloneAreq} cloneBody=${cloneBody}`);
    console.log(`  new header: ${newHeader.replace(/\n/g, '\\n')}`);
    console.log(`  new body bytes: ${newBodyU8.length}`);

    inInject = true;
    let ret = null, threw = null;
    try { ret = sendFn(template.thisPtr, cloneAreq); }
    catch (e) { threw = e; }
    inInject = false;

    if (threw) {
        console.log(`[!!] [INJECT #${injectCount}] threw: ${threw.message || threw}`);
        return { ok: false, error: String(threw.message || threw), retval: null };
    }
    console.log(`[✓] [INJECT #${injectCount}] sendRequest returned ${ret}`);
    return { ok: true, retval: ret.toString(), injectCount };
}

// 在 body 里推断"用户文本"的 MsgPack 字符串位置:
// 选最长且不在协议关键字黑名单内的 MsgPack str。
const PROTO_KEYWORDS = new Set([
    'receiver_nick', 'sender_nick', 'receiverBizDomain', 'senderBizDomain',
    'pcsource', 'trace_id', '[ignore]', 'taobao', 'cntaobao',
]);

function autoLocateUserText(body) {
    // 扫所有 MsgPack str(fixstr/str8/str16)候选
    const cands = [];
    let i = 0;
    while (i < body.length) {
        let prefixLen = 0, strLen = 0;
        const b = body[i];
        if ((b & 0xe0) === 0xa0) { prefixLen = 1; strLen = b & 0x1f; }
        else if (b === 0xd9 && i + 1 < body.length) { prefixLen = 2; strLen = body[i + 1]; }
        else if (b === 0xda && i + 2 < body.length) { prefixLen = 3; strLen = (body[i + 1] << 8) | body[i + 2]; }
        else { i++; continue; }
        if (strLen === 0 || i + prefixLen + strLen > body.length) { i++; continue; }
        const txt = utf8Decode(body.slice(i + prefixLen, i + prefixLen + strLen));
        // 过滤明显非用户文本:全数字、@cntaobao、协议关键字、含非常多 base64 字符
        if (!PROTO_KEYWORDS.has(txt) &&
            !/^[\d.\-#@:]+$/.test(txt) &&                  // 纯 id/route
            !/@cn(taobao|talk)/.test(txt) &&
            !/^[A-Za-z0-9+/=\r\n]{40,}$/.test(txt) &&     // base64 块
            txt.indexOf('jenkins') === -1 &&
            txt.indexOf('SourceCode') === -1) {
            cands.push({ off: i, prefixLen, strLen, totalLen: prefixLen + strLen, text: txt });
        }
        i += prefixLen + strLen;
    }
    // 取最短的合理候选(用户消息通常 1-50 字),如有多个挑长度 1-50 的第一个
    cands.sort((a, b) => a.off - b.off);
    for (const c of cands) {
        if (c.strLen >= 1 && c.strLen <= 200) return c;
    }
    return null;
}

rpc.exports = {
    info() {
        if (!template) return { captured: false, hits: totalHits };
        const guess = autoLocateUserText(template.bodyBytes);
        return {
            captured: true,
            capturedAt: template.capturedAt,
            lwpHeader: template.headerStr.replace(/\n/g, '\\n'),
            lwpBodyLen: template.lwpBodyLen,
            areqAddr: template.originalAreq.toString(),
            injectCount,
            guessedUserText: guess ? { text: guess.text, off: '0x' + guess.off.toString(16), strLen: guess.strLen } : null,
        };
    },

    replay() {
        if (!template) return { ok: false, error: 'no template; send a real message first' };
        return buildAndSend(template.bodyBytes);
    },

    sendText(newText, oldText) {
        if (!template) return { ok: false, error: 'no template; send a real message first' };
        if (typeof newText !== 'string' || newText.length === 0) {
            return { ok: false, error: 'newText must be non-empty string' };
        }

        let target;
        if (typeof oldText === 'string' && oldText.length > 0) {
            const oldU8 = utf8Encode(oldText);
            target = findMsgPackStr(template.bodyBytes, oldU8);
            if (!target) return { ok: false, error: `oldText not found in body: ${oldText}` };
        } else {
            const guess = autoLocateUserText(template.bodyBytes);
            if (!guess) return { ok: false, error: 'auto-locate failed; pass oldText explicitly' };
            target = { textOffset: guess.off + guess.prefixLen, prefixOffset: guess.off, prefixLen: guess.prefixLen, oldTotal: guess.totalLen };
            console.log(`[*] auto-located user text @ +0x${guess.off.toString(16)} = "${guess.text}" (${guess.strLen}B)`);
        }

        const newU8 = utf8Encode(newText);
        const newPrefix = msgpackStrPrefix(newU8.length);

        const before = template.bodyBytes.slice(0, target.prefixOffset);
        const after = template.bodyBytes.slice(target.prefixOffset + target.oldTotal);
        const newBody = concatU8([before, newPrefix, newU8, after]);
        const newMid = nextMidHex();
        console.log(`[*] sendText using unique mid=${newMid}`);
        return buildAndSend(newBody, newMid);
    },
};
console.log(`[+] rpc.exports ready: info() / replay() / sendText(newText, [oldText])`);
