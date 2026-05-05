/*
 * Qianniu Disasm Deep v32
 * ========================
 * v31 教训:
 *   - registerPushCb 一进来 mov rbx, rdx; mov rsi, rcx 把参数 save 到非易失寄存器
 *   - 真 store 应该是 `mov [rsi+offset], rbx`,我之前 [rcx+...] / [rbx+...] 模式漏了
 *   - 真 store 可能在 call 0x4640 这种子函数里
 *
 * v32 改:
 *   1. 延长到 200 条 或 ret 才停
 *   2. store 模式放宽:任何 `mov [reg+imm], reg2` 都标
 *   3. 递归一层:对 registerPushCb 内每个 call 目标,各反汇编 80 条
 *   4. 简单 reg-rename 跟踪:从 prologue 知 rsi=this, rbx=cb,标注更精准
 *
 * Hook 数 = 0
 */

'use strict';

const TARGETS = [
    ['registerPushCb',    0x2750, true],   // 主目标 + 跟 call
    ['registerConnectCb', 0x2af0, true],
    ['bindApp',           0x2b40, false],  // 仅扫,不跟 call(节省输出)
    ['bindUser',          0x2e40, false],
];

const MAX_INSNS_MAIN = 200;
const MAX_INSNS_CALLEE = 80;
const MAX_CALLEES_TO_FOLLOW = 6;

console.log('======================================================');
console.log(' Qianniu Disasm Deep v32');
console.log(`  pid=${Process.id}  hooks=0`);
console.log('======================================================');

const libaccs = Process.findModuleByName('libaccs.dll');
if (!libaccs) {
    console.log('[FATAL] libaccs.dll not loaded');
} else {
    console.log(`[+] libaccs.dll @ ${libaccs.base}  size=0x${libaccs.size.toString(16)}`);

    // 简单 reg 重命名:跟踪 prologue 里 mov rDST, rSRC 重命名
    function buildRegMap(insns, paramHint) {
        // paramHint = { rcx: 'this', rdx: 'cb', r8: 'a3', r9: 'a4' }
        const map = Object.assign({}, paramHint);
        for (const ins of insns) {
            if (ins.mnemonic !== 'mov') continue;
            const m = ins.opStr.match(/^(\w+),\s+(\w+)$/);
            if (!m) continue;
            const dst = m[1], src = m[2];
            if (map[src]) {
                map[dst] = map[src];
            } else if (!/^[r][a-z0-9]+$/.test(src)) {
                continue;
            }
        }
        return map;
    }

    // 先收集函数所有指令(2 pass:第一遍建 reg map,第二遍打印 + 标注)
    function disasmFn(name, addr, depth, parentName) {
        const start = addr;
        const lines = [];
        const insns = [];
        const callTargets = [];
        const stores = [];
        let cur = start;
        const maxInsns = depth === 0 ? MAX_INSNS_MAIN : MAX_INSNS_CALLEE;

        for (let i = 0; i < maxInsns; i++) {
            let ins;
            try { ins = Instruction.parse(cur); } catch (e) {
                lines.push(`  [!] parse failed at ${cur}: ${e.message || e}`);
                break;
            }
            insns.push({ ins, addr: cur });
            cur = ins.next;
            if (ins.mnemonic === 'ret' || ins.mnemonic === 'retn') break;
        }

        // 建 reg map(只对 main 函数,callee 没 prologue 没 hint)
        const paramHint = depth === 0
            ? { rcx: 'this', rdx: 'cb*', r8: 'a3', r9: 'a4' }
            : {};
        const regMap = buildRegMap(insns.map(x => x.ins), paramHint);

        const offsetStart = start.sub(libaccs.base);
        const titlePad = '  '.repeat(depth);
        lines.push(`${titlePad}========== ${parentName ? parentName + ' → ' : ''}${name} @ libaccs+0x${offsetStart.toString(16)} (${start}) ==========`);

        for (const { ins, addr: insAddr } of insns) {
            const off = insAddr.sub(libaccs.base);
            const m = ins.mnemonic;
            const op = ins.opStr;

            // store 模式:mov [reg+imm], reg2 (任何 reg)
            const storeMatch = op.match(/^(qword ptr|dword ptr|byte ptr|word ptr)?\s*\[(\w+)\s*([+\-]\s*0x[0-9a-fA-F]+)?\],\s+(\w+)$/);
            const isStore = (m === 'mov' || m === 'movups' || m === 'movdqu') && storeMatch;

            // call
            const isCall = m === 'call';

            // tag
            let marker = '';
            if (isStore) {
                const baseReg = storeMatch[2];
                const offset = storeMatch[3] || '+0x0';
                const valReg = storeMatch[4];
                const baseTag = regMap[baseReg] || baseReg;
                const valTag = regMap[valReg] || valReg;
                marker = `  ★ STORE [${baseTag}${offset}] ← ${valTag}`;
                stores.push({
                    insOff: '0x' + off.toString(16),
                    baseReg, baseTag,
                    offset: offset.replace(/\s/g, ''),
                    valReg, valTag,
                    raw: `${m} [${baseReg}${offset}], ${valReg}`,
                });
            } else if (isCall) {
                // call 目标
                const targetMatch = op.match(/^0x([0-9a-fA-F]+)$/);
                if (targetMatch) {
                    const tgtAddr = ptr('0x' + targetMatch[1]);
                    if (tgtAddr.compare(libaccs.base) >= 0 && tgtAddr.compare(libaccs.base.add(libaccs.size)) < 0) {
                        const tgtRva = tgtAddr.sub(libaccs.base);
                        callTargets.push({ insOff: '0x' + off.toString(16), addr: tgtAddr, rva: '0x' + tgtRva.toString(16) });
                        marker = `  → call libaccs+0x${tgtRva.toString(16)}`;
                    } else {
                        marker = `  → call (out of libaccs)`;
                    }
                } else {
                    marker = `  → call (indirect)`;
                }
            }

            const opPad = op.length < 30 ? op.padEnd(30) : op;
            lines.push(`${titlePad}  +${off.toString(16).padStart(4, '0')}  ${m.padEnd(7)} ${opPad}${marker}`);
        }
        lines.push(`${titlePad}  [-] ${insns.length} insns, ${stores.length} stores, ${callTargets.length} calls`);

        if (stores.length > 0) {
            lines.push(`${titlePad}  ★★★ ${name} STORES (cb 候选 offset):`);
            for (const s of stores) {
                lines.push(`${titlePad}      ${s.insOff}  [${s.baseTag}${s.offset}] ← ${s.valTag}    (raw: ${s.raw})`);
            }
        }

        return { name, rva: '0x' + offsetStart.toString(16), insns: insns.length, stores, callTargets, lines };
    }

    const allResults = {};

    for (const [name, rva, doFollow] of TARGETS) {
        const addr = libaccs.base.add(rva);
        const result = disasmFn(name, addr, 0, null);
        for (const line of result.lines) console.log(line);
        allResults[name] = result;

        if (doFollow && result.callTargets.length > 0) {
            console.log(`\n  >>>> following ${Math.min(MAX_CALLEES_TO_FOLLOW, result.callTargets.length)} callees of ${name} <<<<`);
            const seen = new Set();
            const followed = [];
            for (let i = 0; i < result.callTargets.length && followed.length < MAX_CALLEES_TO_FOLLOW; i++) {
                const ct = result.callTargets[i];
                if (seen.has(ct.rva)) continue;
                seen.add(ct.rva);
                const calleeName = `${name}_callee_${ct.rva}`;
                try {
                    const r = disasmFn(calleeName, ct.addr, 1, name);
                    for (const line of r.lines) console.log(line);
                    followed.push(r);
                } catch (e) {
                    console.log(`    [!] disasm callee ${ct.rva} failed: ${e}`);
                }
            }
            allResults[name].followedCallees = followed.map(f => ({
                name: f.name, rva: f.rva, stores: f.stores, insns: f.insns,
            }));
        }
    }

    rpc.exports = {
        results() {
            // 简化:只返回 stores 给 wrapper(避免巨大 lines)
            const out = {};
            for (const [k, v] of Object.entries(allResults)) {
                out[k] = {
                    rva: v.rva,
                    insns: v.insns,
                    stores: v.stores,
                    callTargets: v.callTargets.map(c => c.rva),
                    followedCallees: (v.followedCallees || []).map(f => ({ name: f.name, rva: f.rva, stores: f.stores, insns: f.insns })),
                };
            }
            return out;
        },
    };
    console.log(`\n[+] rpc.exports.results() ready`);
    console.log(`[*] 重点看 registerPushCb 及其 callee 里的 STORE [this+...] ← cb*  这种行`);
}
