/*
 * Qianniu Priority-3 Recon Probe v17
 * ===================================
 * 目标:在动手 mitmproxy 之前,搞清楚 wtnet.dll!NAL_set_slightssl_get_publicKey_cb 的语义
 *
 * 核心未知:
 *   1. cb 是启动时注册一次,还是每会话注册?
 *      → 决定能否 attach hook,还是必须 spawn 模式
 *   2. cb 的 ABI 是什么?(args 个数、返回类型、出参/入参约定)
 *      → 决定我们要 replace 它时怎么写
 *   3. cb 返回的"公钥"是什么格式?(DER raw / PEM / X509 cert / 仅 modulus / SPKI)
 *      → 决定我们要塞 mitmproxy 公钥时怎么编码
 *   4. cb 被谁调?调它的代码 returnAddress 落在哪个模块?
 *      → 确认是 slightssl 内部 verify 流程在调
 *
 * 策略:
 *   hook A = NAL_set_slightssl_get_publicKey_cb 注册函数本身
 *      → 记录:谁(returnAddress)在何时注册了什么 cb(args 全 dump)
 *      → 抓到 cb 函数指针后 → 动态 hook 它 (= hook B)
 *   hook B = 注册的 cb(动态加挂)
 *      → 记录:cb 何时被调、入参、返回值、栈回溯
 *
 * Hook 总数 ≤ 2(留 3 配额给后续)
 *
 * 注意:这是 RECON-ONLY,不修改任何东西。修改公钥的逻辑要等侦查结果出来
 *       再写 probe_v18_pinning_replace.js
 */

'use strict';

const WTNET_RVA = {
    NAL_set_slightssl_get_publicKey_cb: 0x1ccb,
    NAL_session_Create:                 0x1398,  // 仅作活动判断,不 hook
};

const BUILD = '2026-04-28_p3-recon_v17';
const MAX_CB_INVOCATIONS_LOGGED = 8;   // cb 真被调时,前 8 次详细 log,之后只计数
const ARG_DUMP_BYTES = 256;
const RET_DUMP_BYTES = 256;

function ts() { return new Date().toISOString().slice(11, 23); }

function isReadable(p, n) {
    if (!p || p.isNull()) return false;
    try { p.readByteArray(n || 8); return true; } catch (e) { return false; }
}

function dumpMem(p, max) {
    if (!p || p.isNull() || !isReadable(p, 1)) return null;
    max = max || 256;
    let buf;
    try { buf = p.readByteArray(max); } catch (e) { return null; }
    const u8 = new Uint8Array(buf);
    let hex = '';
    let ascii = '';
    let printable = 0;
    for (let i = 0; i < u8.length; i++) {
        const c = u8[i];
        hex += c.toString(16).padStart(2, '0');
        if (c >= 0x20 && c < 0x7f) { ascii += String.fromCharCode(c); printable++; }
        else if (c === 0x0a) ascii += '\\n';
        else if (c === 0x0d) ascii += '\\r';
        else ascii += '.';
    }
    return { hex, ascii, len: u8.length, printable, raw: u8 };
}

function classifyPtr(p, modules) {
    if (!p || p.isNull()) return 'null';
    for (const m of modules) {
        if (p.compare(m.base) >= 0 && p.compare(m.base.add(m.size)) < 0) {
            const rva = p.sub(m.base);
            return `${m.name}+0x${rva.toString(16)}`;
        }
    }
    if (!isReadable(p, 1)) return 'unreadable';
    return 'heap?';
}

function getModules() {
    const out = [];
    for (const name of ['wtnet.dll', 'libaccs.dll', 'aim.dll', 'MessageSDKBiz.dll',
                         'MessageSDKModel.dll', 'AliWorkbench.exe', 'AliRender.exe',
                         'libcef.dll', 'windmill.dll', 'syncsdkbiz.dll']) {
        const m = Process.findModuleByName(name);
        if (m) out.push({ name: m.name, base: m.base, size: m.size });
    }
    return out;
}

function getReturnAddrSymbol(retAddr, modules) {
    return classifyPtr(retAddr, modules);
}

function shortBacktrace(ctx, modules, maxFrames) {
    maxFrames = maxFrames || 6;
    try {
        const frames = Thread.backtrace(ctx, Backtracer.ACCURATE).slice(0, maxFrames);
        return frames.map(f => `${f}=${classifyPtr(f, modules)}`);
    } catch (e) {
        return [`<bt-fail:${e.message || e}>`];
    }
}

console.log('======================================================');
console.log(' Qianniu P3 Recon — NAL_set_slightssl_get_publicKey_cb');
console.log(`  pid=${Process.id}  Frida=${Frida.version}  BUILD=${BUILD}`);
console.log('======================================================');

const wtnet = Process.findModuleByName('wtnet.dll');
if (!wtnet) {
    console.log('[FATAL] wtnet.dll not loaded — IM 业务进程 PID 找错了?');
} else {
    console.log(`[+] wtnet.dll @ ${wtnet.base}  size=0x${wtnet.size.toString(16)}`);

    const modules = getModules();
    console.log(`[+] tracking ${modules.length} modules for ptr classification`);

    const setCbAddr = wtnet.base.add(WTNET_RVA.NAL_set_slightssl_get_publicKey_cb);
    console.log(`[+] NAL_set_slightssl_get_publicKey_cb @ ${setCbAddr}`);

    // 启动时 dump 函数前 64 字节,确认不是 trampoline / hot-patch / IAT 跳转
    const head = dumpMem(setCbAddr, 64);
    if (head) {
        console.log(`    head 64B hex: ${head.hex}`);
        // 简易反汇编判断:0x48 0x89 / 0x48 0x83 等是常见 prologue
        const firstByte = head.raw[0];
        if (firstByte === 0xe9) console.log(`    [!] starts with E9 (jmp) — 可能是 trampoline,真函数在别处`);
        else if (firstByte === 0xff && head.raw[1] === 0x25) console.log(`    [!] starts with FF 25 (jmp [rip+...]) — IAT/import thunk`);
        else console.log(`    head looks like a real function prologue (first byte=0x${firstByte.toString(16)})`);
    }

    // 同步看一眼 NAL_session_Create 的位置(只 dump,不 hook,留作下一步参考)
    const nalCreateAddr = wtnet.base.add(WTNET_RVA.NAL_session_Create);
    console.log(`[+] NAL_session_Create @ ${nalCreateAddr} (not hooked, fyi)`);

    let setCbHits = 0;
    const cbAddrsHooked = new Set();
    let cbInvocations = 0;

    // ==================== HOOK A: 注册函数 ====================
    Interceptor.attach(setCbAddr, {
        onEnter(args) {
            setCbHits++;
            const t = ts();
            const retAddr = this.returnAddress;
            const retSym = getReturnAddrSymbol(retAddr, modules);
            console.log(`\n[${t}] [SET-CB-HIT #${setCbHits}] caller=${retAddr} (${retSym})`);

            // ABI 探测:dump args[0..5],分类
            // x64 Win calling convention: rcx, rdx, r8, r9, [rsp+0x28], [rsp+0x30]
            for (let i = 0; i < 6; i++) {
                const a = args[i];
                if (!a) { console.log(`  arg${i} = <null-frame>`); continue; }
                const cls = classifyPtr(a, modules);
                console.log(`  arg${i} = ${a}  (${cls})`);
                // 如果落在某模块 .text 段 → 大概率是函数指针,这就是 cb
                if (cls.indexOf('+0x') !== -1 && cls !== 'heap?' && cls !== 'unreadable') {
                    // 看前 16 字节当 hex,辅助判断是不是函数 prologue
                    const sample = dumpMem(a, 16);
                    if (sample) console.log(`         ↳ first 16B: ${sample.hex}`);
                }
            }

            // 调用栈
            const bt = shortBacktrace(this.context, modules, 8);
            console.log(`  backtrace:`);
            for (const f of bt) console.log(`    ${f}`);

            // 自动挂载 cb hook:试 args[0] 和 args[1],哪个落在某模块 .text 就 hook
            for (let i = 0; i < 4; i++) {
                const a = args[i];
                if (!a || a.isNull()) continue;
                const cls = classifyPtr(a, modules);
                if (cls === 'heap?' || cls === 'unreadable' || cls === 'null') continue;
                // 必须在某模块的代码段
                if (cls.indexOf('+0x') === -1) continue;

                const key = a.toString();
                if (cbAddrsHooked.has(key)) continue;
                if (cbAddrsHooked.size >= 2) {
                    console.log(`  [!] 已挂 2 个 cb hook,跳过 arg${i}=${a}(预算上限)`);
                    break;
                }

                try {
                    Interceptor.attach(a, {
                        onEnter(cbArgs) {
                            cbInvocations++;
                            this._logged = cbInvocations <= MAX_CB_INVOCATIONS_LOGGED;
                            this._t = ts();
                            this._idx = cbInvocations;
                            if (!this._logged) return;
                            console.log(`\n[${this._t}] [CB-CALL #${this._idx}] cb=${a} (${cls})`);
                            for (let j = 0; j < 4; j++) {
                                const ca = cbArgs[j];
                                if (!ca) continue;
                                const ccls = classifyPtr(ca, modules);
                                console.log(`  cb-arg${j} = ${ca}  (${ccls})`);
                                if (ccls === 'heap?' || ccls.indexOf('+0x') !== -1) {
                                    const d = dumpMem(ca, ARG_DUMP_BYTES);
                                    if (d) {
                                        console.log(`    hex(${d.len}B): ${d.hex.slice(0, 200)}${d.hex.length > 200 ? '...' : ''}`);
                                        if (d.printable > 8) console.log(`    asc: ${d.ascii.slice(0, 120)}`);
                                    }
                                }
                            }
                            // 保存 args 供 onLeave 用
                            this._argSnap = [cbArgs[0], cbArgs[1], cbArgs[2], cbArgs[3]];
                        },
                        onLeave(retval) {
                            if (!this._logged) return;
                            console.log(`[${this._t}] [CB-RET  #${this._idx}] retval=${retval}`);
                            // retval 可能是:int(成功/失败码) / 指针(指向 pubkey buffer)
                            // 试着当指针 dump 一下
                            if (retval && !retval.isNull()) {
                                const r = ptr(retval.toString());
                                if (isReadable(r, 16)) {
                                    const d = dumpMem(r, RET_DUMP_BYTES);
                                    if (d) {
                                        console.log(`    retval-as-ptr first ${d.len}B hex: ${d.hex.slice(0, 200)}`);
                                        if (d.printable > 8) console.log(`    retval-as-ptr asc: ${d.ascii.slice(0, 120)}`);
                                    }
                                } else {
                                    console.log(`    retval not a readable ptr — 大概率是整型 status code`);
                                }
                            }
                            // 检查 args 中是否有 out 参数被填充
                            // 如果某 arg 是 char**/void**(指向指针的指针),cb 通过它返回 pubkey
                            for (let j = 0; j < 4; j++) {
                                const ap = this._argSnap[j];
                                if (!ap || ap.isNull() || !isReadable(ap, 8)) continue;
                                let inner;
                                try { inner = ap.readPointer(); } catch (e) { continue; }
                                if (!inner || inner.isNull() || !isReadable(inner, 16)) continue;
                                const d = dumpMem(inner, 256);
                                if (!d || d.printable + d.len < 32) continue;
                                console.log(`    out-param? arg${j}=${ap} → *arg${j}=${inner}`);
                                console.log(`      hex: ${d.hex.slice(0, 200)}`);
                                if (d.printable > 8) console.log(`      asc: ${d.ascii.slice(0, 120)}`);
                            }
                        }
                    });
                    cbAddrsHooked.add(key);
                    console.log(`  [+] hooked cb at ${a} (${cls})`);
                } catch (e) {
                    console.log(`  [!] hook cb at ${a} failed: ${e.message || e}`);
                }
            }
        }
    });
    console.log(`[+] hooked NAL_set_slightssl_get_publicKey_cb`);

    // 5s 后:如果还是 0 hit,说明 cb 注册发生在我们 attach 之前(即启动时),需要 spawn 模式
    setTimeout(() => {
        if (setCbHits === 0) {
            console.log(`\n[diagnostic ${ts()}] 5s 内 0 次 SET-CB-HIT`);
            console.log(`  → cb 注册发生在 attach 之前(进程启动时一次性注册)`);
            console.log(`  → 下一步:用 frida -f spawn 模式,或者直接扫 wtnet.dll 全局变量找已注册的 cb 地址`);
        }
    }, 5000);

    setInterval(() => {
        console.log(`[stat ${ts()}] set-cb-hits=${setCbHits}  cb-hooks=${cbAddrsHooked.size}  cb-invocations=${cbInvocations}`);
    }, 30000);

    console.log('\n======================================================');
    console.log('[*] 等待事件:');
    console.log('    a) [SET-CB-HIT #N]: 注册函数被调 → 拿到 cb 地址 → 自动挂 cb hook');
    console.log('    b) [CB-CALL #N]:    cb 实际被调 → 拿到 ABI / 入参 / 返回值');
    console.log('    c) 5s 0 hit → 走 spawn 模式 (probe_v18)');
    console.log('[*] 触发条件:');
    console.log('    - 千牛 IM 长连接如果没断,只能等心跳/重连;可以试着切网络断重连');
    console.log('    - 或者直接 spawn 重启');
    console.log('======================================================');
}
