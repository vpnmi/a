/*
 * Qianniu v6 — Hook ALL libaccs exports
 * ======================================
 * v5 反汇编推导失败:callback 不在 libaccs 全局变量,在 ACCSClient 内部 std::map
 * v6 暴力策略:hook libaccs.dll 全部 19 个导出函数,看用户发/收消息时哪些 fire
 *   - 入站路径必经过其中某些导出(连接监听、push 回调注册、消息处理...)
 *   - 出站路径已知 sendRequest
 *   - 通过 fire 模式反推哪个是 receive
 *
 * 设计:
 *   - 每个 hook 只 log 函数名 + 前 4 个参数地址 + a1 的 dump
 *   - 不深 dump,避免刷屏
 *   - SEND 路径单独保留 sendRequest 详细 dump
 */

'use strict';

function ts() { return new Date().toISOString().slice(11, 23); }

const libaccs = Process.findModuleByName('libaccs.dll');
if (!libaccs) {
    console.log('[FATAL] libaccs.dll not loaded');
} else {
    console.log('======================================================');
    console.log(' Qianniu v6 — Hook ALL libaccs.dll exports');
    console.log(`  pid=${Process.id}  Frida=${Frida.version}`);
    console.log('======================================================');
    console.log(`[+] libaccs.dll @ ${libaccs.base}\n`);

    // 列出所有导出
    const exports = libaccs.enumerateExports();
    console.log(`[+] libaccs.dll has ${exports.length} exports:\n`);
    for (const e of exports) {
        const rva = e.address.sub(libaccs.base);
        console.log(`  +0x${rva.toString(16).padStart(5,'0')}  ${e.name}`);
    }
    console.log('');

    // 跟踪每个导出的命中次数
    const hitCounts = {};
    let totalHits = 0;

    // hook 每个导出
    let hookedCount = 0;
    for (const e of exports) {
        const shortName = e.name.length > 80 ? e.name.slice(0, 77) + '...' : e.name;
        // 简化 mangled name 显示
        let displayName = e.name;
        // 提取 ?methodName@ClassName@@ 中的 method 名
        const m = /^\?([^@]+)@([^@]+)@/.exec(e.name);
        if (m) displayName = `${m[2]}::${m[1]}`;
        else displayName = e.name.slice(0, 60);

        try {
            Interceptor.attach(e.address, {
                onEnter(args) {
                    hitCounts[displayName] = (hitCounts[displayName] || 0) + 1;
                    totalHits++;
                    const t = ts();
                    // 每个函数前 5 次详细 log,之后 silent
                    if (hitCounts[displayName] <= 5) {
                        let argLine = `[${t}] [${displayName}] this=${args[0]} a1=${args[1]} a2=${args[2]} a3=${args[3]}`;
                        // dump a1 first 256B if readable
                        let a1dump = '';
                        if (args[1] && !args[1].isNull()) {
                            try {
                                const buf = args[1].readByteArray(256);
                                const u8 = new Uint8Array(buf);
                                let asc = '';
                                let printable = 0;
                                for (let i = 0; i < u8.length; i++) {
                                    const b = u8[i];
                                    if (b >= 0x20 && b < 0x7f) {
                                        asc += String.fromCharCode(b);
                                        printable++;
                                    } else {
                                        asc += '.';
                                    }
                                }
                                if (printable >= 8) {
                                    a1dump = `\n  a1.asc: ${asc.slice(0, 150)}`;
                                }
                            } catch (e) {}
                        }
                        console.log(argLine + a1dump);
                    }
                }
            });
            hookedCount++;
        } catch (err) {
            console.log(`  [HOOK FAIL] ${displayName}: ${err.message || err}`);
        }
    }
    console.log(`\n[+] hooked ${hookedCount} / ${exports.length} exports\n`);

    // 状态心跳:每 30 秒打印每个函数命中分布
    setInterval(() => {
        const sorted = Object.entries(hitCounts).sort((a, b) => b[1] - a[1]);
        console.log(`\n[stat ${ts()}] total hits=${totalHits}  (per-fn count, sorted desc):`);
        for (const [name, n] of sorted) {
            console.log(`    ${n.toString().padStart(5)}  ${name}`);
        }
    }, 30000);

    console.log('======================================================');
    console.log('[*] 现在做以下动作,各间隔 5 秒,看哪些函数 fire:');
    console.log('[*]   1. 静止 30 秒不操作 — 观察"心跳"型函数');
    console.log('[*]   2. 在千牛点开一个聊天 — 观察"读取"型函数');
    console.log('[*]   3. 店铺发一条消息 — 观察"发送"型函数(已知 sendRequest)');
    console.log('[*]   4. 手机给店铺发一条 — ★ 关键 — 观察"接收"型函数 ★');
    console.log('======================================================');
}
