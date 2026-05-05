/*
 * Qianniu Outbound Injection — Phase 1: Capture (v41)
 * ===================================================
 * 目标:抓 ONE 条真实出站 sendByReceiverScope 的 ARequest 完整内存快照,
 *       离线分析后再决定 P2(克隆原样重发)如何 patch。
 *
 * 完全只读、不调用 sendRequest、不修改任何字节。
 *
 * Hook 数 = 1 (libaccs+0x38a0 sendRequest)。AlibabaProtect 风险最小。
 *
 * 触发条件:LWP 路径 == /r/MessageSend/sendByReceiverScope (v40 已实证此路径
 * 是真出站消息,Typing/MessageStatus 跳过)。抓到第一条立即停止,避免噪声。
 *
 * 输出:tools/out/arequest_capture_v41.json
 *   {
 *     ts, hit_index, areq_addr,
 *     header: {hex, ascii, len},                  // ARequest 自身 0x200
 *     fields: [                                   // 每个非空 ptr 字段
 *       {off, ptr, owner_module|"heap", deref:{hex, ascii, len}}
 *     ]
 *   }
 *
 * 用法(Cursor 里跑,不要 Claude 跑):
 *   frida -p <PID> -l tools/probe_v41_capture.js --runtime=v8
 *   然后在千牛聊天窗发一条普通文本消息("hello v41" 之类),
 *   控制台出现 [✓ CAPTURED] 后 Ctrl-C 退出。
 */

'use strict';

const BUILD = '2026-04-29_capture_v41';
const SEND_RVA = 0x38a0;

const HEADER_DUMP = 0x200;     // ARequest 自身前 512B
const FIELD_DUMP  = 0x1000;    // 每个 ptr 字段跟一层 4KB
const SCAN_FIELDS_UPTO = 0x100; // ARequest 内只扫前 0x100 找指针字段
const TARGET_LWP_PATH = '/r/MessageSend/sendByReceiverScope';
const OUT_PATH = 'c:\\Users\\li\\Desktop\\curosr\\qianiu\\tools\\out\\arequest_capture_v41.json';

function ts() { return new Date().toISOString().slice(11, 23); }
function isReadable(p, n) { try { p.readByteArray(n || 8); return true; } catch (e) { return false; } }

function dumpMem(p, max) {
    if (!p || p.isNull() || !isReadable(p, 1)) return null;
    let buf;
    try { buf = p.readByteArray(max); } catch (e) { return null; }
    const u8 = new Uint8Array(buf);
    let hex = '', ascii = '';
    for (let i = 0; i < u8.length; i++) {
        const c = u8[i];
        hex += c.toString(16).padStart(2, '0');
        if (c >= 0x20 && c < 0x7f) ascii += String.fromCharCode(c);
        else if (c === 0x0a) ascii += '\\n';
        else if (c === 0x0d) ascii += '\\r';
        else ascii += '.';
    }
    return { hex, ascii, len: u8.length };
}

function getModules() {
    const out = [];
    for (const name of ['libaccs.dll', 'wtnet.dll', 'aim.dll', 'MessageSDKBiz.dll',
                         'MessageSDKModel.dll', 'AliWorkbench.exe', 'syncsdkbiz.dll',
                         'qnbiz.dll', 'qnmodel.dll']) {
        const m = Process.findModuleByName(name);
        if (m) out.push({ name: m.name, base: m.base, size: m.size });
    }
    return out;
}

function classifyPtr(p, modules) {
    if (!p || p.isNull()) return null;
    for (const m of modules) {
        if (p.compare(m.base) >= 0 && p.compare(m.base.add(m.size)) < 0) {
            return m.name + '+0x' + p.sub(m.base).toString(16);
        }
    }
    return isReadable(p, 8) ? 'heap' : null;
}

const modules = getModules();
const libaccs = Process.findModuleByName('libaccs.dll');

console.log('======================================================');
console.log(' Qianniu Outbound Capture v41 — ARequest snapshot only');
console.log(`  pid=${Process.id}  Frida=${Frida.version}  BUILD=${BUILD}`);
console.log(`  target LWP path = ${TARGET_LWP_PATH}`);
console.log(`  output = ${OUT_PATH}`);
console.log('======================================================');

if (!libaccs) {
    console.log('[FATAL] libaccs.dll not loaded — wrong PID? See find_winner_pid.py');
} else {
    console.log(`[+] libaccs.dll @ ${libaccs.base}`);

    let hitCount = 0;
    let captured = false;

    Interceptor.attach(libaccs.base.add(SEND_RVA), {
        onEnter(args) {
            if (captured) return;
            hitCount++;
            const reqPtr = args[1];
            if (!reqPtr || reqPtr.isNull()) return;

            // 先 peek +0x8 LWP body 拿路径,只对真消息发送做完整 capture
            let bodyPtr;
            try { bodyPtr = reqPtr.add(0x8).readPointer(); } catch (e) { return; }
            if (!bodyPtr || bodyPtr.isNull() || !isReadable(bodyPtr, 64)) return;

            const peek = dumpMem(bodyPtr, 256);
            if (!peek) return;
            if (peek.ascii.indexOf(TARGET_LWP_PATH) === -1) return;

            // 命中目标路径 → 完整 capture
            const t = ts();
            console.log(`\n[${t}] [✓ CAPTURED] sendRequest hit #${hitCount}  ARequest=${reqPtr}`);

            const header = dumpMem(reqPtr, HEADER_DUMP);
            const fields = [];

            for (let off = 0; off < SCAN_FIELDS_UPTO; off += 8) {
                let p;
                try { p = reqPtr.add(off).readPointer(); } catch (e) { continue; }
                if (!p || p.isNull()) continue;
                const v = p.toString();
                if (v === '0x1' || v === '0xffffffffffffffff') continue;

                const owner = classifyPtr(p, modules);
                if (!owner) continue;

                const d = dumpMem(p, FIELD_DUMP);
                if (!d) continue;

                fields.push({
                    off: '0x' + off.toString(16),
                    ptr: p.toString(),
                    owner,
                    deref: d,
                });
                console.log(`  +0x${off.toString(16).padStart(2,'0')}  ${p}  ${owner}  asc[0:80]=${d.ascii.slice(0, 80)}`);
            }

            const out = {
                ts: t,
                build: BUILD,
                hit_index: hitCount,
                areq_addr: reqPtr.toString(),
                lwp_path: TARGET_LWP_PATH,
                header,
                fields,
            };

            try {
                const f = new File(OUT_PATH, 'w');
                f.write(JSON.stringify(out, null, 2));
                f.close();
                console.log(`[✓] wrote ${OUT_PATH}`);
                console.log(`    fields_captured=${fields.length}  header=${header.len}B`);
            } catch (e) {
                console.log(`[!] write failed: ${e.message || e}`);
                // fallback: send through frida channel
                send({ type: 'capture_v41', payload: out });
            }

            captured = true;
            console.log(`[*] capture complete — Ctrl-C to exit, then read ${OUT_PATH}`);
        }
    });
    console.log(`[+] hooked sendRequest @ libaccs+0x${SEND_RVA.toString(16)}`);
    console.log('[*] Now in Qianniu: send a normal text message in a customer chat.');
    console.log('    (Typing indicators / read receipts are filtered out — must be a real send.)');

    setInterval(() => {
        if (!captured) console.log(`[wait ${ts()}] sendRequest hits=${hitCount}  captured=no — please send a message`);
    }, 15000);
}
