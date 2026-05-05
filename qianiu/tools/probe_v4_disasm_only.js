/*
 * Qianniu v4 — Pure Disassembly Dump
 * ===================================
 * 极简版:只反汇编,不挂任何 callback hook,不刷屏。
 * 输出 4 个关键函数的前 50 条汇编指令,让人工 review 找 callback 偏移。
 *
 * 这个脚本运行时千牛只会装 1 个 sendRequest hook(继承 v2 已验证的发送侧)。
 * 跑完看汇编输出 → 把汇编贴给 Claude → Claude 指出 callback 存在哪个偏移
 * → 下一轮针对性 hook 那一个偏移。
 */

'use strict';

const ACCS_RVA = {
    init:               0x1cc0,
    getClient:          0x2620,
    registerPushCb:     0x2750,
    bindApp:            0x2b40,
    registerConnectCb:  0x2af0,
    bindUser:           0x2e40,
    sendRequest:        0x38a0,
};
const DISASM_INSTRUCTIONS = 50;

function ts() { return new Date().toISOString().slice(11, 23); }

console.log('======================================================');
console.log(' Qianniu v4 — Pure Disassembly (no callback hooks)');
console.log(`  pid=${Process.id}  Frida=${Frida.version}`);
console.log('======================================================');

const libaccs = Process.findModuleByName('libaccs.dll');
if (!libaccs) {
    console.log('[FATAL] libaccs.dll not loaded');
} else {
    console.log(`[+] libaccs.dll @ ${libaccs.base}\n`);

    const targetFns = [
        ['init',              ACCS_RVA.init],
        ['registerPushCb',    ACCS_RVA.registerPushCb],
        ['bindApp',           ACCS_RVA.bindApp],
        ['registerConnectCb', ACCS_RVA.registerConnectCb],
        ['bindUser',          ACCS_RVA.bindUser],
    ];

    for (const [name, rva] of targetFns) {
        const addr = libaccs.base.add(rva);
        console.log(`\n========== ${name} @ ${addr} (RVA 0x${rva.toString(16)}) ==========`);
        let p = addr;
        for (let i = 0; i < DISASM_INSTRUCTIONS; i++) {
            let insn;
            try { insn = Instruction.parse(p); }
            catch (e) {
                console.log(`  [disasm err at +0x${p.sub(addr).toString(16)}: ${e}]`);
                break;
            }
            const off = insn.address.sub(libaccs.base);
            console.log(`  ${insn.address}  +0x${off.toString(16).padStart(5,'0')}  ${insn.mnemonic.padEnd(7)} ${insn.opStr}`);
            // Stop at ret to keep output bounded
            if (insn.mnemonic === 'ret' || insn.mnemonic === 'retn') break;
            try { p = insn.next; } catch (e) { break; }
        }
    }

    // 同时挂上已验证的 sendRequest hook,保证发送侧正常显示
    const sendRequest = libaccs.base.add(ACCS_RVA.sendRequest);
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
    console.log(`\n\n[+] sendRequest hook installed @ ${sendRequest}`);
    console.log('[*] 反汇编已 dump 完毕。现在可以发消息测试 sendRequest 是否还能命中。');

    setInterval(() => {
        console.log(`[stat ${ts()}] sends=${sendCount}`);
    }, 30000);
}
