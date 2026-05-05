/*
 * Qianniu Outbound Injection — Phase 2: Replay Dryrun (v42)
 * =========================================================
 * 目的:验证从 hook 外**主动调用** libaccs+0x38a0 sendRequest 是否可行,
 *       且不让千牛崩。完全不修改正文 — 只是把刚刚抓到的真实 ARequest
 *       浅克隆一份,放回 sendRequest 再发一次。
 *
 * 期望观察(三种结果之一):
 *   ✅ 成功:[REPLAY] returned 0xN(N 通常 = 0)且千牛未崩 → P3 可以做改文本注入
 *      千牛 UI 可能显示重复一条;客户端可能去重(LWP mid 一样)收不到第二条 — 都正常
 *   ⚠️  挂了:进程消失 → +0x18 ctx 浅共享不够;P3 要深克隆 ctx 或自构造
 *   ❌  return 非 0 / log 报错:libaccs 拒绝了 → 看错误码反推
 *
 * 浅克隆策略(基于 v41 capture 实证):
 *   - 克隆 ARequest 头 0x100 字节(独立内存)
 *   - 克隆 +0x8 LWP 帧:解析 LWP 头里的 `len:N` 拿正文长度,
 *     总字节 = headerText + 2(\n\n) + N,加 64B 余量
 *   - +0x18 ctx **不深克隆** — 浅共享原指针(假设它是 connection-level 状态,可重入)
 *   - 其它 +0x38/+0x48/+0x60 等指针字段也共享
 *
 * 时机:抓到第一条目标后等 1500ms 让原始 send 流程完成,再 replay。
 *
 * Hook 数 = 1 (sendRequest)。reentry guard 防止 replay 时无限循环。
 */

'use strict';

const BUILD = '2026-04-29_replay_dryrun_v42';
const SEND_RVA = 0x38a0;
const TARGET_LWP_PATH = '/r/MessageSend/sendByReceiverScope';
const REPLAY_DELAY_MS = 1500;
const AREQ_HEADER_CLONE = 0x100;     // ARequest 头克隆字节数
const BODY_CLONE_PADDING = 64;       // LWP 帧尾部余量

function ts() { return new Date().toISOString().slice(11, 23); }
function isReadable(p, n) { try { p.readByteArray(n || 8); return true; } catch (e) { return false; } }

console.log('======================================================');
console.log(' Qianniu Replay Dryrun v42 — clone + re-call sendRequest');
console.log(`  pid=${Process.id}  Frida=${Frida.version}  BUILD=${BUILD}`);
console.log('======================================================');

const libaccs = Process.findModuleByName('libaccs.dll');
if (!libaccs) {
    console.log('[FATAL] libaccs.dll not loaded — wrong PID');
} else {
    console.log(`[+] libaccs.dll @ ${libaccs.base}`);

    const sendAddr = libaccs.base.add(SEND_RVA);
    const sendFn = new NativeFunction(sendAddr, 'pointer', ['pointer', 'pointer']);

    let captured = null;     // {thisPtr, originalAreq, cloneAreq, cloneBody, lwpLen, headerSnippet}
    let replayed = false;
    let inReplay = false;
    let totalHits = 0;

    Interceptor.attach(sendAddr, {
        onEnter(args) {
            totalHits++;

            // reentry guard:replay 时跳过,但仍计数
            if (inReplay) {
                console.log(`[${ts()}] [REPLAY-HOOK] sendRequest fired during our replay (this=${args[0]} req=${args[1]})`);
                return;
            }
            if (replayed) return;
            if (captured) return;  // 已抓到,等定时器 fire,不要再抓新的

            const reqPtr = args[1];
            if (!reqPtr || reqPtr.isNull()) return;

            // peek body ptr
            let bodyPtr;
            try { bodyPtr = reqPtr.add(0x8).readPointer(); } catch (e) { return; }
            if (!bodyPtr || bodyPtr.isNull() || !isReadable(bodyPtr, 64)) return;

            // 读 LWP 头文本(纯 ASCII),找 path 和 len
            let headerText;
            try { headerText = bodyPtr.readUtf8String(256); } catch (e) { return; }
            if (!headerText || headerText.indexOf(TARGET_LWP_PATH) === -1) return;

            // 解析 len:N
            const mLen = headerText.match(/len:(\d+)/);
            if (!mLen) {
                console.log(`[${ts()}] [SKIP] no len: in header — ${headerText.slice(0, 80).replace(/\n/g, '\\n')}`);
                return;
            }
            const lwpBodyLen = parseInt(mLen[1], 10);

            // header 段长度:从 0 到 \n\n 后(包含 \n\n)
            const sepIdx = headerText.indexOf('\n\n');
            if (sepIdx < 0) {
                console.log(`[${ts()}] [SKIP] no \\n\\n separator in header`);
                return;
            }
            const headerBytes = sepIdx + 2;
            const totalLwpBytes = headerBytes + lwpBodyLen + BODY_CLONE_PADDING;

            const t = ts();
            console.log(`\n[${t}] [✓ CAPTURED #${totalHits}] req=${reqPtr} body=${bodyPtr}`);
            console.log(`  LWP header bytes=${headerBytes}  body bytes=${lwpBodyLen}  total clone=${totalLwpBytes}`);

            // 克隆 LWP 帧
            let bodyOriginalBytes;
            try { bodyOriginalBytes = bodyPtr.readByteArray(totalLwpBytes); } catch (e) {
                console.log(`[!] read body failed: ${e.message || e}`);
                return;
            }
            const cloneBody = Memory.alloc(totalLwpBytes);
            cloneBody.writeByteArray(bodyOriginalBytes);

            // 克隆 ARequest 头
            let areqOriginalBytes;
            try { areqOriginalBytes = reqPtr.readByteArray(AREQ_HEADER_CLONE); } catch (e) {
                console.log(`[!] read areq failed: ${e.message || e}`);
                return;
            }
            const cloneAreq = Memory.alloc(AREQ_HEADER_CLONE);
            cloneAreq.writeByteArray(areqOriginalBytes);

            // patch +0x8 → cloneBody
            cloneAreq.add(0x8).writePointer(cloneBody);

            console.log(`  cloneAreq=${cloneAreq}  cloneBody=${cloneBody}`);
            console.log(`  patched cloneAreq+0x8 → cloneBody`);
            console.log(`  +0x18 ctx 浅共享原指针 = ${reqPtr.add(0x18).readPointer()}`);

            captured = {
                thisPtr: ptr(args[0].toString()),
                originalAreq: reqPtr,
                cloneAreq,
                cloneBody,
                lwpBodyLen,
                headerSnippet: headerText.slice(0, 100).replace(/\n/g, '\\n'),
            };
        }
    });
    console.log(`[+] hooked sendRequest @ libaccs+0x${SEND_RVA.toString(16)}`);

    // replay timer
    setInterval(() => {
        if (!captured || replayed) return;
        replayed = true;
        inReplay = true;

        const t = ts();
        console.log(`\n[${t}] [REPLAY] calling sendRequest(this=${captured.thisPtr}, cloneAreq=${captured.cloneAreq})`);
        console.log(`  original was: ${captured.headerSnippet}`);

        let ret = null;
        let threw = null;
        try {
            ret = sendFn(captured.thisPtr, captured.cloneAreq);
        } catch (e) {
            threw = e;
        }

        inReplay = false;

        if (threw) {
            console.log(`[!!] [REPLAY] threw: ${threw.message || threw}`);
            console.log(`     stack: ${threw.stack || '(no stack)'}`);
        } else {
            console.log(`[✓] [REPLAY] returned ${ret}`);
            console.log(`[*] 检查千牛:1) 进程还活着吗?  2) UI 聊天窗有没有出现重复消息?  3) 客户端有没有收到?`);
            console.log(`    若进程崩 → +0x18 ctx 必须深克隆 (P2-B)`);
            console.log(`    若 UI 出现重复但客户端没收到 → 服务器按 mid 去重,P3 改 mid+正文即可`);
            console.log(`    若客户端也收到了重复 → 完美,P3 改正文一行字搞定`);
        }
    }, REPLAY_DELAY_MS);

    setInterval(() => {
        if (!captured) {
            console.log(`[wait ${ts()}] sendRequest hits=${totalHits}  captured=no — please send a normal text message in Qianniu`);
        } else if (!replayed) {
            console.log(`[wait ${ts()}] captured, replay scheduled within ${REPLAY_DELAY_MS}ms...`);
        }
    }, 8000);
}
