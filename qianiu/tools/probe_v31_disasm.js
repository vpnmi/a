/*
 * Qianniu Disasm Probe v31
 * =========================
 * 用 Frida 内置 Capstone (Instruction.parse) 反汇编 libaccs 的 register 类函数,
 * 重点找 `mov [rcx + 0xXXX], rdx` — 把第 2 参数 (cb*) 存到 this 的某 offset
 *
 * 一旦定位 offset,v32 就直接读 ACCSClient[+offset] 拿 cb,follow vptr 解 vtable
 * 精准 hook 入站虚函数,不再盲扫
 *
 * Hook 数 = 0,纯静态反汇编,任何加载 libaccs 的 PID 都行
 * 不依赖消息流量、不依赖时序
 */

'use strict';

const TARGETS = [
    ['registerPushCb',    0x2750],
    ['registerConnectCb', 0x2af0],
    ['bindApp',           0x2b40],
    ['bindUser',          0x2e40],
    ['init',              0x1cc0],
    ['getClient',         0x2620],
];

const MAX_INSNS = 80;

function ts() { return new Date().toISOString().slice(11, 23); }

console.log('======================================================');
console.log(' Qianniu Disasm Probe v31');
console.log(`  pid=${Process.id}  Frida=${Frida.version}`);
console.log(`  hooks=0  (pure Capstone disassembly)`);
console.log('======================================================');

const libaccs = Process.findModuleByName('libaccs.dll');
if (!libaccs) {
    console.log('[FATAL] libaccs.dll not loaded');
} else {
    console.log(`[+] libaccs.dll @ ${libaccs.base}`);

    function isInteresting(ins) {
        const m = ins.mnemonic;
        const op = ins.opStr;
        // 寻找写入 this 的指令(rcx 是第一个参数 = this)
        if ((m === 'mov' || m === 'movups' || m === 'movdqu') &&
            (op.indexOf('[rcx') !== -1 || op.indexOf('[rbx') !== -1)) {
            return 'store';
        }
        // call 指令(转到内部函数)
        if (m === 'call') return 'call';
        // ret 结束
        if (m === 'ret' || m === 'retn') return 'ret';
        // mov rcx/rdx/r8/r9 重排参数
        if (m === 'mov' && (op.startsWith('rbx, rcx') || op.startsWith('r12, rcx'))) {
            return 'this-saved';
        }
        return null;
    }

    function disasmFunction(name, rva) {
        const startAddr = libaccs.base.add(rva);
        console.log(`\n========== ${name} @ libaccs+0x${rva.toString(16)} (${startAddr}) ==========`);
        let cur = startAddr;
        let count = 0;
        const interesting = [];
        for (let i = 0; i < MAX_INSNS; i++) {
            let ins;
            try { ins = Instruction.parse(cur); } catch (e) {
                console.log(`  [!] parse failed at ${cur}: ${e}`);
                break;
            }
            count++;
            const off = cur.sub(libaccs.base);
            const tag = isInteresting(ins);
            let marker = '';
            if (tag === 'store') {
                marker = '  ★ STORE-TO-THIS';
                interesting.push({ off: '0x' + off.toString(16), mnem: ins.mnemonic, op: ins.opStr });
            } else if (tag === 'call') {
                marker = '  → call';
            } else if (tag === 'this-saved') {
                marker = '  ← this saved to non-volatile reg';
            }
            console.log(`  +${off.toString(16).padStart(4, '0')}  ${ins.mnemonic.padEnd(8)} ${ins.opStr}${marker}`);
            if (tag === 'ret') break;
            cur = ins.next;
        }
        console.log(`  [-] disassembled ${count} insns`);
        if (interesting.length > 0) {
            console.log(`\n  ★★★ ${name} STORE-TO-THIS 指令(cb 可能存到这些 offset):`);
            for (const x of interesting) {
                console.log(`      +${x.off}  ${x.mnem} ${x.op}`);
            }
        }
        return { name, rva, count, stores: interesting };
    }

    const allResults = {};
    for (const [name, rva] of TARGETS) {
        try {
            allResults[name] = disasmFunction(name, rva);
        } catch (e) {
            console.log(`[!] ${name} disasm failed: ${e}`);
        }
    }

    rpc.exports = {
        results() { return allResults; },
    };
    console.log(`\n[+] rpc.exports.results() ready`);
    console.log(`[*] 关键指令是 'mov [rcx+0xXXX], rdx' — 那个 0xXXX 就是 cb 在 ACCSClient 的 offset`);
}
