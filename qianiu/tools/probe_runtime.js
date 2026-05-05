/*
 * Qianniu AI customer-service runtime probe.
 *
 * Two hooks (within ≤5 budget per memory):
 *   1) libaccs+0x143f0  push handler  → emit inbound { sender, receiver, mid, text }
 *   2) libaccs+0x38a0   sendRequest    → emit outbound { sender, receiver, mid, text }
 *
 * Each event is `send({ type: "inbound"|"outbound", ... })` to the Python wrapper.
 * The Python wrapper persists to SQLite and routes to the AI brain.
 *
 * MsgPack body parsing is intentionally narrow — we extract the three string
 * fields the AI actually needs (`sender_nick`, `receiver_nick`, user text) and
 * leave everything else alone. Fully decoding LWP is unnecessary.
 */

'use strict';

const PUSH_RVA = 0x143f0;
const SEND_RVA = 0x38a0;
const TARGET_OUT_PATH = '/r/MessageSend/sendByReceiverScope';
const FRAME_DUMP_BYTES = 4096;

const PROTO_STR_KEYS = new Set([
    'sender_nick', 'receiver_nick', 'receiverBizDomain', 'senderBizDomain',
    'pcsource', 'trace_id', 'taobao', '[ignore]', 'cid', 'localid', 'sendTime',
    'accs-impaas', 'serviceId',
]);

function ts() { return new Date().toISOString().slice(11, 23); }
function isReadable(p, n) { try { p.readByteArray(n || 8); return true; } catch (e) { return false; } }

function utf8Decode(u8, from, to) {
    const slice = u8.subarray(from, to);
    try { return new TextDecoder('utf-8', { fatal: false }).decode(slice); }
    catch (e) { return ''; }
}

// Parse a MsgPack str header at offset i. Returns null if not a str type.
function readStrHeader(u8, i) {
    if (i >= u8.length) return null;
    const b = u8[i];
    if ((b & 0xe0) === 0xa0) return { headerLen: 1, strLen: b & 0x1f };
    if (b === 0xd9 && i + 1 < u8.length) return { headerLen: 2, strLen: u8[i + 1] };
    if (b === 0xda && i + 2 < u8.length) return { headerLen: 3, strLen: (u8[i + 1] << 8) | u8[i + 2] };
    if (b === 0xdb && i + 4 < u8.length) {
        const n = (u8[i + 1] << 24) | (u8[i + 2] << 16) | (u8[i + 3] << 8) | u8[i + 4];
        return { headerLen: 5, strLen: n };
    }
    return null;
}

// Linear scan: collect all MsgPack strings in the body. We don't validate the
// surrounding map structure — just walk byte-by-byte and grab anything that
// looks like a printable str of reasonable length.
function scanMsgPackStrings(u8) {
    const out = [];
    for (let i = 0; i < u8.length; i++) {
        const h = readStrHeader(u8, i);
        if (!h) continue;
        if (h.strLen < 1 || h.strLen > 8192) continue;
        if (i + h.headerLen + h.strLen > u8.length) continue;
        const text = utf8Decode(u8, i + h.headerLen, i + h.headerLen + h.strLen);
        if (!text || text.indexOf('\x00') !== -1) continue;
        out.push({ off: i, headerLen: h.headerLen, strLen: h.strLen, text });
        i += h.headerLen + h.strLen - 1;
    }
    return out;
}

// Pull sender_nick / receiver_nick / user text out of a MsgPack body.
// The protocol pattern: a key string ("sender_nick" / "receiver_nick") is
// immediately followed by a value string. We pair them by adjacency.
function extractFields(bodyU8) {
    const all = scanMsgPackStrings(bodyU8);
    const out = { sender_nick: null, receiver_nick: null, text: null, all_strings_count: all.length };
    for (let i = 0; i < all.length - 1; i++) {
        const k = all[i].text;
        if (k === 'sender_nick' && !out.sender_nick) {
            out.sender_nick = all[i + 1].text.replace(/^cntaobao/, '');
        } else if (k === 'receiver_nick' && !out.receiver_nick) {
            out.receiver_nick = all[i + 1].text.replace(/^cntaobao/, '');
        }
    }
    // Heuristic for user text: first short string that isn't a protocol keyword
    // and isn't inside the @cntaobao routing prefix. Empirically the user text
    // is the FIRST <128B string preceding receiver_nick.
    for (const s of all) {
        const t = s.text;
        if (t.length > 200) continue;
        if (PROTO_STR_KEYS.has(t)) continue;
        if (/^cntaobao/.test(t)) continue;
        if (/^cntaobao(tb|ww|tk)?\d+/.test(t)) continue;
        if (/^[\d.\-#@:]+$/.test(t)) continue;
        if (/@cn(taobao|talk)/.test(t)) continue;
        if (/^[A-Za-z0-9+/=\r\n]{40,}$/.test(t)) continue;
        if (t.indexOf('jenkins') !== -1) continue;
        if (t.indexOf('SourceCode') !== -1) continue;
        out.text = t;
        break;
    }
    return out;
}

function parseLwpHeaderAscii(p) {
    let head;
    try { head = p.readUtf8String(384); } catch (e) { return null; }
    if (!head || head.indexOf('LWP ') !== 0) return null;
    const sep = head.indexOf('\n\n');
    if (sep < 0) return null;
    const headerText = head.slice(0, sep);
    const m = {
        path: (headerText.match(/^LWP\s+([^\r\n]+)/) || [])[1] || null,
        mid: (headerText.match(/\bmid:([0-9a-fA-F]+)/) || [])[1] || null,
        len: parseInt((headerText.match(/\blen:(\d+)/) || [])[1] || '0', 10),
        headerBytes: sep + 2,
    };
    return m;
}

function readLwpBody(framePtr, totalLen, headerBytes) {
    if (totalLen <= headerBytes) return null;
    let buf;
    try { buf = framePtr.readByteArray(Math.min(totalLen, FRAME_DUMP_BYTES)); }
    catch (e) { return null; }
    return new Uint8Array(buf).subarray(headerBytes);
}

console.log('[probe_runtime] starting on pid=' + Process.id + ' frida=' + Frida.version);

const libaccs = Process.findModuleByName('libaccs.dll');
if (!libaccs) {
    console.log('[FATAL] libaccs.dll not loaded — wrong PID?');
} else {
    console.log('[+] libaccs.dll @ ' + libaccs.base);

    // 诊断计数器:能让 Cursor 看到每一层过滤丢了多少
    const stats = {
        in_total: 0,    in_lwp_ok: 0,   in_fields_ok: 0,   in_emitted: 0,
        out_total: 0,   out_lwp_ok: 0,  out_target_path: 0, out_fields_ok: 0, out_emitted: 0,
    };
    let firstInboundDumpDone = false;

    // 9.96 → 9.97 自动定位:支持 4 种策略
    //   S1: args[N] 直接是 "LWP /..." buffer        (9.96 路径)
    //   S2: args[N] 是结构体 ptr,+offset 解引用拿到 LWP buffer
    //   S3: args[N] 内部某偏移有 "LWP /" 字节(buffer 前面有小前缀)
    //   S4: 9.97 给的是去掉 LWP 头的 raw 消息 buffer,以 "@cntaobao" / "accs-impaas" 为 anchor
    // 任一命中且 extractFields 能解出 sender+receiver 即锁定。
    const PROBE_ARG_INDICES = [5, 3, 4, 6, 7, 2, 1];
    const PROBE_DEREF_OFFSETS = [0, 8, 0x10, 0x18, 0x20, 0x28, 0x30];
    const ANCHOR_CNTAOBAO = [0x40,0x63,0x6e,0x74,0x61,0x6f,0x62,0x61,0x6f]; // "@cntaobao"
    const ANCHOR_ACCS = [0x61,0x63,0x63,0x73,0x2d,0x69,0x6d,0x70,0x61,0x61,0x73]; // "accs-impaas"
    const LWP_PREFIX = [0x4c,0x57,0x50,0x20,0x2f]; // "LWP /"
    const SCAN_LEN = 4096;
    let inResolved = null; // { strategy, argIdx, derefOff?, scanOff? }

    function findBytes(u8, needle) {
        outer: for (let i = 0; i <= u8.length - needle.length; i++) {
            for (let j = 0; j < needle.length; j++) {
                if (u8[i + j] !== needle[j]) continue outer;
            }
            return i;
        }
        return -1;
    }

    // 给定 buffer 指针 + 长度,如果含 LWP 头就返回 hdr+body,否则把整段当 MsgPack 体试
    function bufferToFrame(p, scanLen) {
        let buf;
        try { buf = p.readByteArray(scanLen); } catch (e) { return null; }
        if (!buf) return null;
        const u8 = new Uint8Array(buf);
        // 尝试在前 64B 内找 LWP / 前缀
        const lwpAt = findBytes(u8.subarray(0, Math.min(u8.length, 64)), LWP_PREFIX);
        if (lwpAt >= 0) {
            const lwpPtr = p.add(lwpAt);
            const hdr = parseLwpHeaderAscii(lwpPtr);
            if (hdr) {
                const body = readLwpBody(lwpPtr, hdr.headerBytes + hdr.len, hdr.headerBytes);
                return body ? { hdr, body, source: 'lwp@+0x' + lwpAt.toString(16) } : null;
            }
        }
        // 没 LWP 头但含 anchor:把整段当 MsgPack 体
        const anchorCn = findBytes(u8, ANCHOR_CNTAOBAO);
        const anchorAccs = findBytes(u8, ANCHOR_ACCS);
        if (anchorCn >= 0 || anchorAccs >= 0) {
            return {
                hdr: { path: '/9.97/raw', mid: null, len: u8.length, headerBytes: 0 },
                body: u8,
                source: 'anchor@cntaobao=' + anchorCn + ' anchor@accs=' + anchorAccs,
            };
        }
        return null;
    }

    function tryGetLwpFromArgs(args) {
        // 已锁定路径
        if (inResolved !== null) {
            try {
                let p = args[inResolved.argIdx];
                if (!p || p.isNull()) return null;
                if (inResolved.derefOff !== null && inResolved.derefOff !== undefined) {
                    if (!isReadable(p.add(inResolved.derefOff), 8)) return null;
                    p = p.add(inResolved.derefOff).readPointer();
                }
                if (!p || p.isNull() || !isReadable(p, 64)) return null;
                const r = bufferToFrame(p, SCAN_LEN);
                return r ? { ptr: p, hdr: r.hdr, body: r.body } : null;
            } catch (e) { return null; }
        }
        // S1-S2:扫所有候选,直接 / 单次解引用
        for (const idx of PROBE_ARG_INDICES) {
            const a = args[idx];
            if (!a || a.isNull() || !isReadable(a, 8)) continue;
            if (isReadable(a, 64)) {
                const r = bufferToFrame(a, SCAN_LEN);
                if (r) {
                    const f = extractFields(r.body);
                    if (f.sender_nick && f.receiver_nick) {
                        inResolved = { argIdx: idx, derefOff: null };
                        console.log('[+] inbound resolved: args[' + idx + '] direct  ' + r.source);
                        return { ptr: a, hdr: r.hdr, body: r.body };
                    }
                }
            }
            for (const off of PROBE_DEREF_OFFSETS) {
                try {
                    if (!isReadable(a.add(off), 8)) continue;
                    const p = a.add(off).readPointer();
                    if (!p || p.isNull() || !isReadable(p, 64)) continue;
                    const r = bufferToFrame(p, SCAN_LEN);
                    if (!r) continue;
                    const f = extractFields(r.body);
                    if (f.sender_nick && f.receiver_nick) {
                        inResolved = { argIdx: idx, derefOff: off };
                        console.log('[+] inbound resolved: args[' + idx + ']+0x' + off.toString(16) + '  ' + r.source);
                        return { ptr: p, hdr: r.hdr, body: r.body };
                    }
                } catch (e) {}
            }
        }
        // S5(9.97 新增):args[0] 是大型 ContextStruct,深扫前 0x100 每个 8B 槽位
        // 任何 ptr 解到带 sender_nick+receiver_nick 的 buffer 即锁定
        const ctx = args[0];
        if (ctx && !ctx.isNull() && isReadable(ctx, 0x100)) {
            for (let off = 0; off < 0x100; off += 8) {
                try {
                    const p = ctx.add(off).readPointer();
                    if (!p || p.isNull() || !isReadable(p, 64)) continue;
                    const r = bufferToFrame(p, SCAN_LEN);
                    if (!r) continue;
                    const f = extractFields(r.body);
                    if (f.sender_nick && f.receiver_nick) {
                        inResolved = { argIdx: 0, derefOff: off };
                        console.log('[+] inbound resolved (deep ctx): args[0]+0x' + off.toString(16) + '  ' + r.source);
                        return { ptr: p, hdr: r.hdr, body: r.body };
                    }
                } catch (e) {}
            }
        }
        return null;
    }

    // 9.97 新增:args[6] 看似输出缓冲,函数返回后才被填。同时挂 onLeave 试试。
    function tryGetLwpFromOutBuffer(argsRef) {
        const out = argsRef[6];
        if (!out || out.isNull() || !isReadable(out, 64)) return null;
        const r = bufferToFrame(out, SCAN_LEN);
        if (!r) return null;
        const f = extractFields(r.body);
        if (f.sender_nick && f.receiver_nick) return { ptr: out, hdr: r.hdr, body: r.body };
        return null;
    }

    function dumpAllArgsForDiag(args) {
        for (let i = 0; i <= 7; i++) {
            const a = args[i];
            let head = '(unread)';
            let asPtr = '(no)';
            try {
                if (a && !a.isNull() && isReadable(a, 16)) {
                    const buf = a.readByteArray(48);
                    if (buf) head = Array.from(new Uint8Array(buf)).map(b => b.toString(16).padStart(2, '0')).join('');
                    // 试着解引用看是不是结构体ptr
                    try {
                        const p = a.readPointer();
                        if (isReadable(p, 16)) {
                            const buf2 = p.readByteArray(32);
                            if (buf2) asPtr = '*->' + Array.from(new Uint8Array(buf2)).slice(0, 16).map(b => b.toString(16).padStart(2, '0')).join('');
                        }
                    } catch (e) {}
                }
            } catch (e) {}
            console.log('[diag in #' + stats.in_total + '] arg[' + i + ']=' + (a ? a.toString() : 'null') + ' head=' + head.slice(0, 96) + ' ' + asPtr);
        }
    }

    function emitInbound(r, body, source) {
        const fields = extractFields(body);
        if (!firstInboundDumpDone) {
            firstInboundDumpDone = true;
            console.log('[diag in first-LWP-ok ' + source + '] path=' + r.hdr.path + '  mid=' + r.hdr.mid +
                        '  body_len=' + body.length + '  strings=' + fields.all_strings_count +
                        '  sender=' + fields.sender_nick + '  receiver=' + fields.receiver_nick);
        }
        if (!fields.sender_nick || !fields.receiver_nick) return false;
        stats.in_fields_ok++;
        send({
            type: 'inbound', ts: Date.now(),
            path: r.hdr.path, mid: r.hdr.mid,
            sender: fields.sender_nick, receiver: fields.receiver_nick, text: fields.text || '',
        });
        stats.in_emitted++;
        return true;
    }

    // -------- inbound: push handler — onEnter + onLeave --------
    Interceptor.attach(libaccs.base.add(PUSH_RVA), {
        onEnter(args) {
            stats.in_total++;
            // 把 args 缓存,onLeave 也用
            this._args = [args[0], args[1], args[2], args[3], args[4], args[5], args[6], args[7]];
            const r = tryGetLwpFromArgs(args);
            if (r) {
                stats.in_lwp_ok++;
                emitInbound(r, r.body, 'onEnter');
                return;
            }
            if (stats.in_total <= 3) dumpAllArgsForDiag(args);
        },
        onLeave(retval) {
            // 9.97 可能在返回时才往 args[6] 输出缓冲填消息
            try {
                const r = tryGetLwpFromOutBuffer(this._args);
                if (r) {
                    stats.in_lwp_ok++;
                    emitInbound(r, r.body, 'onLeave args[6]');
                }
            } catch (e) {}
        }
    });
    console.log('[+] hooked inbound  @ libaccs+0x' + PUSH_RVA.toString(16) + ' (onEnter + onLeave)');

    // -------- outbound: sendRequest --------
    Interceptor.attach(libaccs.base.add(SEND_RVA), {
        onEnter(args) {
            stats.out_total++;
            const reqPtr = args[1];
            if (!reqPtr || reqPtr.isNull()) return;
            let bodyPtr;
            try { bodyPtr = reqPtr.add(0x8).readPointer(); } catch (e) { return; }
            if (!bodyPtr || bodyPtr.isNull() || !isReadable(bodyPtr, 64)) return;
            const hdr = parseLwpHeaderAscii(bodyPtr);
            if (!hdr || !hdr.path) return;
            stats.out_lwp_ok++;
            if (hdr.path.indexOf(TARGET_OUT_PATH) === -1) return;
            stats.out_target_path++;
            const body = readLwpBody(bodyPtr, hdr.headerBytes + hdr.len, hdr.headerBytes);
            if (!body) return;
            const fields = extractFields(body);
            if (!fields.sender_nick || !fields.receiver_nick) return;
            stats.out_fields_ok++;
            send({
                type: 'outbound', ts: Date.now(),
                path: hdr.path, mid: hdr.mid,
                sender: fields.sender_nick, receiver: fields.receiver_nick, text: fields.text || '',
            });
            stats.out_emitted++;
        }
    });
    console.log('[+] hooked outbound @ libaccs+0x' + SEND_RVA.toString(16));
    console.log('[ready] emitting inbound/outbound events via send()');

    // 每 5 秒打印诊断,让 Cursor 一眼看出哪一层被过滤
    setInterval(() => {
        console.log('[stats] in: total=' + stats.in_total + ' lwp_ok=' + stats.in_lwp_ok +
                    ' fields_ok=' + stats.in_fields_ok + ' emitted=' + stats.in_emitted +
                    ' | out: total=' + stats.out_total + ' lwp_ok=' + stats.out_lwp_ok +
                    ' target=' + stats.out_target_path + ' fields_ok=' + stats.out_fields_ok +
                    ' emitted=' + stats.out_emitted);
    }, 5000);
}
