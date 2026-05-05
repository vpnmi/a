/*
 * Qianniu v5 — Scan libaccs.dll global variables for registered callbacks
 * ========================================================================
 * v4 反汇编实证发现:
 *   - bindApp 把 BindCallback* 存到 libaccs+0x3e1e7  (mov [rip+0x3b678], rdx)
 *   - bindUser 读 libaccs+0x3e438                    (mov rax, [rip+0x3b5cf])
 *   → callback 全部存在 libaccs.dll 的全局变量,不在 ACCSClient 实例
 *
 * v5 策略:
 *   1. 扫 libaccs.dll 全部 RW 段 (.data / .bss),8 字节对齐
 *   2. 每个指针位置检查:是否落在 aim.dll / MessageSDKBiz.dll / MessageSDKModel.dll
 *      / qnbiz.dll 等用户模块的代码段?
 *   3. 落在的就是已注册的 callback(BindCallback / ConnectCallback / PushCallback / ...)
 *   4. Hook 前 5 个,优先 aim.dll
 *   5. 同时保留 sendRequest hook(发送侧已验证)
 *
 * 期望:
 *   候选数应该比 v2 (4 个 cross-module L1) 多得多,且**几乎肯定包含 push callback**
 */

'use strict';

const ACCS_RVA_SEND_REQUEST = 0x38a0;
const MAX_CALLBACK_HOOKS = 5;

function ts() { return new Date().toISOString().slice(11, 23); }

const libaccs = Process.findModuleByName('libaccs.dll');
if (!libaccs) {
    console.log('[FATAL] libaccs.dll not loaded');
} else {
    console.log('======================================================');
    console.log(' Qianniu v5 — Scan libaccs RW for cross-module ptrs');
    console.log(`  pid=${Process.id}  Frida=${Frida.version}`);
    console.log('======================================================');
    console.log(`[+] libaccs.dll @ ${libaccs.base}  size=0x${libaccs.size.toString(16)}`);

    // 收集用户模块代码段范围
    const userModules = [];
    for (const name of ['aim.dll', 'MessageSDKBiz.dll', 'MessageSDKModel.dll',
                         'qnbiz.dll', 'qnmodel.dll', 'AppBiz.dll', 'syncsdkbiz.dll']) {
        const m = Process.findModuleByName(name);
        if (m) userModules.push(m);
    }
    console.log(`[+] tracking ${userModules.length} user modules`);

    function whichModule(p) {
        if (!p || p.isNull()) return null;
        for (const m of userModules) {
            if (p.compare(m.base) >= 0 && p.compare(m.base.add(m.size)) < 0) return m;
        }
        return null;
    }

    // 列出 libaccs 的所有 RW 段
    const ranges = libaccs.enumerateRanges('rw-');
    console.log(`\n[+] libaccs.dll RW ranges (${ranges.length}):`);
    for (const r of ranges) {
        const startOff = r.base.sub(libaccs.base);
        console.log(`    ${r.base}  size=0x${r.size.toString(16)}  prot=${r.protection}  (libaccs+0x${startOff.toString(16)})`);
    }

    // 扫描每个 RW 段的 8 字节对齐位置
    const candidates = [];
    for (const r of ranges) {
        let p = r.base;
        const end = r.base.add(r.size);
        while (p.compare(end) < 0) {
            let v;
            try { v = p.readPointer(); }
            catch (e) { p = p.add(0x1000); continue; }  // skip page on read err
            const owner = whichModule(v);
            if (owner) {
                candidates.push({
                    globalAddr: p,
                    fnAddr: v,
                    mod: owner.name,
                    modBase: owner.base,
                });
            }
            p = p.add(8);
        }
    }

    console.log(`\n[+] Found ${candidates.length} cross-module pointer(s) in libaccs RW:`);
    // 按模块分组统计
    const byModule = {};
    for (const c of candidates) {
        byModule[c.mod] = (byModule[c.mod] || 0) + 1;
    }
    console.log(`    distribution: ${JSON.stringify(byModule)}`);

    // 打印前 30 个详细信息
    console.log(`\n[+] Top 30 candidates (showing global addr + target fn):`);
    for (const c of candidates.slice(0, 30)) {
        const globalOff = c.globalAddr.sub(libaccs.base);
        const fnOff = c.fnAddr.sub(c.modBase);
        console.log(`    libaccs+0x${globalOff.toString(16).padStart(5, '0')} = ${c.fnAddr}  (${c.mod}+0x${fnOff.toString(16)})`);
    }
    if (candidates.length > 30) console.log(`    ... (+${candidates.length - 30} more)`);

    // 优先级排序:aim.dll > MessageSDKBiz > MessageSDKModel > 其他
    const score = (m) => {
        if (m === 'aim.dll') return 0;
        if (m === 'MessageSDKBiz.dll') return 1;
        if (m === 'MessageSDKModel.dll') return 2;
        return 9;
    };
    candidates.sort((a, b) => score(a.mod) - score(b.mod));

    // 去重 fnAddr(同一函数可能被存到多个全局位置)
    const seen = new Set();
    const uniqueCandidates = [];
    for (const c of candidates) {
        const k = c.fnAddr.toString();
        if (seen.has(k)) continue;
        seen.add(k);
        uniqueCandidates.push(c);
    }
    console.log(`\n[+] Unique callback addresses: ${uniqueCandidates.length}`);

    // Hook 前 N 个
    let cbHookCount = 0;
    console.log(`[+] Hooking up to ${MAX_CALLBACK_HOOKS} (priority: aim.dll first)`);
    for (const c of uniqueCandidates) {
        if (cbHookCount >= MAX_CALLBACK_HOOKS) break;
        const globalOff = c.globalAddr.sub(libaccs.base);
        const fnOff = c.fnAddr.sub(c.modBase);
        const tag = `CB:${c.mod}+0x${fnOff.toString(16)}@global+0x${globalOff.toString(16)}`;
        try {
            Interceptor.attach(c.fnAddr, {
                onEnter(args) {
                    const t = ts();
                    console.log(`\n[${t}] [REAL-CB ${tag}]`);
                    console.log(`  this=${args[0]} a1=${args[1]} a2=${args[2]} a3=${args[3]}`);
                    for (let ai = 0; ai <= 4; ai++) {
                        const ap = args[ai];
                        if (!ap || ap.isNull()) continue;
                        let probe;
                        try { probe = ap.readByteArray(2048); }
                        catch (e) { continue; }
                        const u8 = new Uint8Array(probe);
                        let ascii = '';
                        let printable = 0;
                        for (let i = 0; i < u8.length; i++) {
                            const b = u8[i];
                            if (b >= 0x20 && b < 0x7f) {
                                ascii += String.fromCharCode(b);
                                printable++;
                            } else {
                                ascii += '.';
                            }
                        }
                        if (printable < 20) continue;
                        console.log(`  a${ai}(${ap}) ${u8.length}B (printable=${printable}):`);
                        for (let i = 0; i < ascii.length; i += 100) {
                            console.log(`      ${ascii.slice(i, i + 100)}`);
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

    // 保留 sendRequest hook
    const sendRequest = libaccs.base.add(ACCS_RVA_SEND_REQUEST);
    let sendCount = 0;
    Interceptor.attach(sendRequest, {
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
    console.log(`[+] sendRequest hook installed`);

    setInterval(() => {
        console.log(`[stat ${ts()}] sends=${sendCount}  cbs=${cbHookCount}`);
    }, 30000);

    console.log('\n======================================================');
    console.log('[*] 现在做两个动作:');
    console.log('[*]   1. 手机给店铺发 "收到吗"  → 期望 [REAL-CB CB:aim.dll+...] 触发');
    console.log('[*]   2. 店铺给客户发 "测试abc" → [SEND #N] 应继续工作');
    console.log('======================================================');
}
