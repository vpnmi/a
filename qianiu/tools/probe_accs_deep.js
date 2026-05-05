/*
 * Qianniu ACCS Deep Probe
 * ========================
 * 基于 Round 15 实证:
 *   - sendRequest 稳定命中(79次/轮),但 256B dump 只到 metadata
 *   - registerPushCb 在 attach 时已错过(初始化阶段一次性调用)
 *
 * 本轮两路并攻:
 *
 *   A. 深挖 ARequest* 结构
 *      - sendRequest(ARequest*) 的 args[1] 是结构体指针
 *      - 结构体里通常有:serviceId / targetId / dataLen / dataPtr / requestId
 *      - 多级解引用:dump args[1] 256B → 找其中的指针字段 → 再 dump 那个指针指向的内存
 *      - 找 ASCII 中文(>= 0x7F 字节连续) / protobuf framing(00..7F-tag-len-data)
 *
 *   B. 主动找 push callback 指针
 *      - 调用 ACCSClient::getClient() 拿到单例实例(libaccs RVA 0x2620)
 *      - 单例对象内部一定保存了用户注册的 MessageReceiveCallback*
 *      - 扫单例对象内存(前 0x400 字节),找其中"看起来像函数指针"的值
 *        (函数指针特征:落在 aim.dll / MessageSDKBiz / qnbiz 等用户模块的代码段)
 *      - 找到候选 callback,主动 Interceptor.attach
 *      - 每个回调进入时,dump 参数 → 应该就能看到 push 数据
 *
 * 关键设计:
 *   - 仍然只在 libaccs.dll 上挂 hook(避免 AlibabaProtect 警觉)
 *   - 主动调函数(getClient)是 NativeFunction,不算 hook
 *   - 候选 callback hook 数量限制为 5(再多触发风险)
 */

'use strict';

// ===== 配置 =====
const ACCS_RVA = {
    init:           0x1cc0,
    getClient:      0x2620,
    sendRequest:    0x38a0,
    registerPushCb: 0x2750,
    bindApp:        0x2b40,
    bindUser:       0x2e40,
};
const SCAN_OBJECT_BYTES = 0x400;  // 扫 ACCSClient 实例多少字节找 callback ptr
const MAX_CALLBACK_HOOKS = 5;
const DUMP_BYTES_PRIMARY = 384;
const DUMP_BYTES_DEEP = 256;

// ===== 工具 =====
function ts() { return new Date().toISOString().slice(11, 23); }

function dumpMem(p, max) {
    max = max || 256;
    let buf;
    try { buf = p.readByteArray(max); }
    catch (e) { return { hex: '<unreadable>', ascii: '', len: 0 }; }
    const u8 = new Uint8Array(buf);
    let hex = '', ascii = '';
    for (let i = 0; i < u8.length; i++) {
        hex += ('0' + u8[i].toString(16)).slice(-2);
        if (i % 16 === 15) hex += '\n  ';
        else hex += ' ';
        const c = u8[i];
        ascii += (c >= 0x20 && c < 0x7f) ? String.fromCharCode(c) : '.';
    }
    return { hex, ascii, len: u8.length };
}

function isLikelyPointer(p, mod_ranges) {
    if (!p || p.isNull()) return false;
    const v = ptr(p.toString());
    for (const r of mod_ranges) {
        if (v.compare(r.base) >= 0 && v.compare(r.base.add(r.size)) < 0) return r;
    }
    return false;
}

// 列出感兴趣的模块作为指针范围参考
function getCodeRanges() {
    const out = [];
    for (const name of ['aim.dll', 'libaccs.dll', 'MessageSDKBiz.dll', 'MessageSDKModel.dll',
                         'qnbiz.dll', 'qnmodel.dll', 'AppBiz.dll', 'syncsdkbiz.dll']) {
        const m = Process.findModuleByName(name);
        if (m) out.push({ name: m.name, base: m.base, size: m.size });
    }
    return out;
}

// ===== 主流程 =====
console.log('======================================================');
console.log(' Qianniu ACCS Deep Probe');
console.log(`  pid=${Process.id}  Frida=${Frida.version}`);
console.log('======================================================');

const libaccs = Process.findModuleByName('libaccs.dll');
if (!libaccs) {
    console.log('[FATAL] libaccs.dll not loaded');
} else {
    console.log(`[+] libaccs.dll @ ${libaccs.base}`);
    const codeRanges = getCodeRanges();
    console.log(`[+] tracking pointers into ${codeRanges.length} code modules:`);
    for (const r of codeRanges) console.log(`    ${r.name} @ ${r.base}  size=0x${r.size.toString(16)}`);

    let hitCount = 0;
    let cbHookCount = 0;
    const seenPayloadAddrs = new Set();
    const candidateCallbacks = new Set();

    // ===== A 路:hook sendRequest 深挖 ARequest =====
    const sendRequest = libaccs.base.add(ACCS_RVA.sendRequest);
    Interceptor.attach(sendRequest, {
        onEnter(args) {
            hitCount++;
            const reqPtr = args[1];
            if (!reqPtr || reqPtr.isNull()) return;
            const t = ts();
            console.log(`\n[${t}] [SEND #${hitCount}] this=${args[0]} ARequest*=${reqPtr}`);

            // L1 dump: ARequest 自身
            const d1 = dumpMem(reqPtr, DUMP_BYTES_PRIMARY);
            console.log(`  ARequest(${d1.len}B):`);
            console.log(`    asc: ${d1.ascii}`);

            // 在 L1 dump 里找指针字段(8 字节对齐),如果落在用户代码/数据段范围内,就深 dump
            for (let off = 0; off < d1.len - 8; off += 8) {
                let ptrCand;
                try { ptrCand = reqPtr.add(off).readPointer(); }
                catch (e) { continue; }
                if (ptrCand.isNull()) continue;
                // Heuristic 1: looks like a heap/RW data pointer (high bits, but not equal to obvious values)
                const v = ptrCand.toString();
                if (v === '0x0' || v === '0x1' || v === '0xffffffffffffffff') continue;
                // Try to read first 32 bytes — if readable and contains printable ASCII or non-zero bytes, dump
                let probe;
                try { probe = ptrCand.readByteArray(32); }
                catch (e) { continue; }
                const probeU8 = new Uint8Array(probe);
                // Skip if all zeros or all 0xCD/0xCC (uninitialized memory)
                let nonzero = 0, nonpattern = 0;
                for (let i = 0; i < probeU8.length; i++) {
                    if (probeU8[i] !== 0) nonzero++;
                    if (probeU8[i] !== 0xCC && probeU8[i] !== 0xCD) nonpattern++;
                }
                if (nonzero < 4 || nonpattern < 8) continue;

                // Print this candidate
                const seenKey = `${ptrCand.toString()}_${off}`;
                if (seenPayloadAddrs.has(seenKey)) continue;
                seenPayloadAddrs.add(seenKey);
                if (seenPayloadAddrs.size > 200) seenPayloadAddrs.clear();  // bound memory

                const d2 = dumpMem(ptrCand, DUMP_BYTES_DEEP);
                // 只在 ascii 看起来 informative 时打印(避免大量噪声)
                let printable = 0;
                for (const ch of d2.ascii) {
                    const code = ch.charCodeAt(0);
                    if (code >= 0x20 && code < 0x7f) printable++;
                }
                if (printable < 10) continue;

                console.log(`  → field@+0x${off.toString(16)} -> ${ptrCand}  (${d2.len}B):`);
                console.log(`      asc: ${d2.ascii}`);
            }
        }
    });
    console.log(`[+] hooked sendRequest @ ${sendRequest}`);

    // ===== B 路:扫 ACCSClient 单例,找 callback ptr =====
    try {
        const getClientFn = new NativeFunction(libaccs.base.add(ACCS_RVA.getClient), 'pointer', []);
        const accsClient = getClientFn();
        if (!accsClient.isNull()) {
            console.log(`\n[+] ACCSClient instance: ${accsClient}`);
            const objDump = dumpMem(accsClient, SCAN_OBJECT_BYTES);
            console.log(`[+] ACCSClient first ${objDump.len}B asc: ${objDump.ascii.slice(0, 200)}...`);

            // Scan for pointer fields that point INTO user code modules (potential vtable/callback ptrs)
            console.log(`[+] scanning ACCSClient memory for callback function pointers...`);
            const candidates = [];
            for (let off = 0; off < SCAN_OBJECT_BYTES; off += 8) {
                let p;
                try { p = accsClient.add(off).readPointer(); }
                catch (e) { continue; }
                if (p.isNull()) continue;
                const owner = isLikelyPointer(p, codeRanges);
                if (!owner) continue;
                // Skip pointers into libaccs itself (those are likely vtable internal)
                if (owner.name === 'libaccs.dll') continue;
                // Verify it's executable code (try to read first byte and check it's not 0)
                let firstByte;
                try { firstByte = p.readU8(); }
                catch (e) { continue; }
                candidates.push({ off, ptr: p, ownerMod: owner.name, firstByte });
            }
            console.log(`[+] found ${candidates.length} pointer(s) into user modules:`);
            for (const c of candidates.slice(0, 20)) {
                console.log(`    @+0x${c.off.toString(16).padStart(3,'0')}  ${c.ptr}  (${c.ownerMod})  byte0=0x${c.firstByte.toString(16)}`);
            }

            // Try hooking the most promising candidates (those in aim.dll first)
            const sortedCand = candidates.sort((a, b) => {
                const aim_a = a.ownerMod === 'aim.dll' ? 0 : 1;
                const aim_b = b.ownerMod === 'aim.dll' ? 0 : 1;
                if (aim_a !== aim_b) return aim_a - aim_b;
                return a.off - b.off;
            });
            for (const c of sortedCand) {
                if (cbHookCount >= MAX_CALLBACK_HOOKS) break;
                if (candidateCallbacks.has(c.ptr.toString())) continue;
                candidateCallbacks.add(c.ptr.toString());
                const tag = `CB@${c.ownerMod}+0x${c.ptr.sub(Process.findModuleByName(c.ownerMod).base).toString(16)}`;
                try {
                    Interceptor.attach(c.ptr, {
                        onEnter(args) {
                            const t = ts();
                            console.log(`\n[${t}] [PUSH? ${tag}]`);
                            console.log(`  this=${args[0]} a1=${args[1]} a2=${args[2]} a3=${args[3]}`);
                            for (let ai = 0; ai <= 3; ai++) {
                                const ap = args[ai];
                                if (!ap || ap.isNull()) continue;
                                let probe;
                                try { probe = ap.readByteArray(32); }
                                catch (e) { continue; }
                                const u8 = new Uint8Array(probe);
                                let nz = 0; for (let i=0;i<u8.length;i++) if (u8[i] !== 0) nz++;
                                if (nz < 4) continue;
                                const d = dumpMem(ap, 256);
                                console.log(`  a${ai}(${ap}): ${d.ascii}`);
                            }
                        }
                    });
                    cbHookCount++;
                    console.log(`    [HOOKED] ${tag}`);
                } catch (e) {
                    console.log(`    [HOOK FAIL] ${tag}: ${e}`);
                }
            }
            console.log(`[+] callback hooks installed: ${cbHookCount}`);
        } else {
            console.log(`[!] ACCSClient::getClient() returned NULL`);
        }
    } catch (e) {
        console.log(`[!] error during ACCSClient introspection: ${e}`);
    }

    // 状态心跳
    setInterval(() => {
        console.log(`[stat ${ts()}] sendRequest hits=${hitCount}  cb-hooks=${cbHookCount}`);
    }, 30000);

    console.log('\n======================================================');
    console.log('[*] Now use Qianniu — both send a message AND receive one.');
    console.log('[*] Watch for:');
    console.log('    [SEND #N] field@+0xXX -> ...      ← payload from sender side');
    console.log('    [PUSH? CB@aim.dll+...]            ← payload from receiver side ★');
    console.log('[*] If ANY [PUSH?] line shows Chinese in asc — we have BOTH sides.');
    console.log('======================================================');
}
