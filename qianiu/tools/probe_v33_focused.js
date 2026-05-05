/*
 * Qianniu Focused Disasm + Memory Inspect v33
 * ============================================
 * v32 教训:
 *   - registerPushCb 主函数没直接 store cb 到 this+offset
 *   - callee_0x4640 内 [rdi+0x10] ← rsi, [rdi+0x18] ← rbx
 *     强烈暗示 wrapper 对象构造,(this, cb) 装进 entry,被 map 持有
 *   - bindApp 的 mov [rip+0x3b678], rdx 是 libaccs 全局变量存指针
 *
 * v33 集中火力:
 *   1. 反汇编 callee_0x4640 / callee_0x4b60 / 0x2ada0 各 100 条,带独立 reg-rename
 *   2. 运行时 dump libaccs+0x3b678 内容(64B + 解 ptr)
 *   3. dump ACCSClient 实例前 0x400(每 8 字节解 ptr,标注模块归属 + 堆 ptr 头 8 字节是不是 vptr)
 *
 * Hook 数 = 0
 */

'use strict';

const FOCUS_FNS = [
    ['callee_0x4640', 0x4640],
    ['callee_0x4b60', 0x4b60],
    ['internal_0x2ada0', 0x2ada0],
    ['internal_0x50d0', 0x50d0],
];

const LIBACCS_GLOBAL_BINDAPP = 0x3b678;
const LIBACCS_GETCLIENT = 0x2620;
const ACCS_CLIENT_DUMP_BYTES = 0x400;
const MAX_INSNS = 100;

console.log('======================================================');
console.log(' Qianniu Focused Disasm + Inspect v33');
console.log(`  pid=${Process.id}  hooks=0`);
console.log('======================================================');

const libaccs = Process.findModuleByName('libaccs.dll');
if (!libaccs) {
    console.log('[FATAL] libaccs.dll not loaded');
} else {
    console.log(`[+] libaccs.dll @ ${libaccs.base}`);

    function getModules() {
        const out = [];
        for (const name of ['libaccs.dll', 'wtnet.dll', 'aim.dll', 'MessageSDKBiz.dll',
                             'MessageSDKModel.dll', 'AliWorkbench.exe', 'syncsdkbiz.dll']) {
            const m = Process.findModuleByName(name);
            if (m) out.push({ name: m.name, base: m.base, size: m.size });
        }
        return out;
    }
    const modules = getModules();

    function classifyPtr(p) {
        if (!p || p.isNull()) return null;
        for (const m of modules) {
            if (p.compare(m.base) >= 0 && p.compare(m.base.add(m.size)) < 0) {
                return { mod: m.name, rva: p.sub(m.base) };
            }
        }
        return null;
    }
    function isReadable(p, n) {
        try { p.readByteArray(n || 8); return true; } catch (e) { return false; }
    }
    function getProtection(p) {
        try {
            const r = Process.getRangeByAddress(p);
            return r.protection;
        } catch (e) { return '?'; }
    }

    // =========== Part A: 反汇编 focus 函数 ===========
    function disasmFn(name, rva) {
        const start = libaccs.base.add(rva);
        console.log(`\n========== ${name} @ libaccs+0x${rva.toString(16)} ==========`);
        const insns = [];
        let cur = start;
        for (let i = 0; i < MAX_INSNS; i++) {
            let ins;
            try { ins = Instruction.parse(cur); } catch (e) {
                console.log(`  [!] parse failed at ${cur}: ${e.message || e}`);
                break;
            }
            insns.push({ ins, addr: cur });
            cur = ins.next;
            if (ins.mnemonic === 'ret' || ins.mnemonic === 'retn') break;
        }

        // 独立 reg map:从 callee 自己的 prologue 推
        const regMap = { rcx: 'a0', rdx: 'a1', r8: 'a2', r9: 'a3' };
        for (const { ins } of insns) {
            if (ins.mnemonic !== 'mov') continue;
            const m = ins.opStr.match(/^(\w+),\s+(\w+)$/);
            if (!m) continue;
            const dst = m[1], src = m[2];
            if (regMap[src]) regMap[dst] = regMap[src];
        }

        const stores = [];
        for (const { ins, addr } of insns) {
            const off = addr.sub(libaccs.base);
            const m = ins.mnemonic;
            const op = ins.opStr;
            const storeMatch = op.match(/^(qword ptr|dword ptr|byte ptr|word ptr)?\s*\[(\w+)\s*([+\-]\s*0x[0-9a-fA-F]+)?\],\s+(\w+)$/);
            const isStore = (m === 'mov' || m === 'movups' || m === 'movdqu') && storeMatch;
            const isCall = m === 'call';

            let marker = '';
            if (isStore) {
                const baseReg = storeMatch[2];
                const offset = storeMatch[3] || '+0x0';
                const valReg = storeMatch[4];
                const baseTag = regMap[baseReg] || baseReg;
                const valTag = regMap[valReg] || valReg;
                marker = `  ★ STORE [${baseTag}${offset}] ← ${valTag}`;
                stores.push({ insOff: '0x' + off.toString(16), baseReg, baseTag, offset: offset.replace(/\s/g, ''), valReg, valTag, raw: `${m} [${baseReg}${offset}], ${valReg}` });
            } else if (isCall) {
                const tm = op.match(/^0x([0-9a-fA-F]+)$/);
                if (tm) {
                    const tgt = ptr('0x' + tm[1]);
                    if (tgt.compare(libaccs.base) >= 0 && tgt.compare(libaccs.base.add(libaccs.size)) < 0) {
                        marker = `  → call libaccs+0x${tgt.sub(libaccs.base).toString(16)}`;
                    } else {
                        marker = `  → call (out of libaccs)`;
                    }
                } else {
                    marker = `  → call (indirect)`;
                }
            }

            console.log(`  +${off.toString(16).padStart(4, '0')}  ${m.padEnd(7)} ${op.padEnd(35)}${marker}`);
        }

        if (stores.length > 0) {
            console.log(`\n  ★★★ ${name} STORES:`);
            for (const s of stores) {
                console.log(`      ${s.insOff}  [${s.baseTag}${s.offset}] ← ${s.valTag}    (${s.raw})`);
            }
        }
        console.log(`  reg-map after prologue: ${JSON.stringify(regMap)}`);
        return { name, rva: '0x' + rva.toString(16), stores, regMap };
    }

    const disasmResults = {};
    for (const [name, rva] of FOCUS_FNS) {
        try { disasmResults[name] = disasmFn(name, rva); }
        catch (e) { console.log(`[!] disasm ${name} failed: ${e}`); }
    }

    // =========== Part B: dump 全局变量 libaccs+0x3b678 (bindApp 写入处) ===========
    console.log(`\n========== dump libaccs+0x${LIBACCS_GLOBAL_BINDAPP.toString(16)} (bindApp 全局)  ==========`);
    const globalAddr = libaccs.base.add(LIBACCS_GLOBAL_BINDAPP);
    console.log(`[+] global addr: ${globalAddr}`);
    if (isReadable(globalAddr, 64)) {
        const buf = new Uint8Array(globalAddr.readByteArray(64));
        let hex = '';
        for (let i = 0; i < buf.length; i++) hex += buf[i].toString(16).padStart(2, '0');
        console.log(`  hex(64): ${hex}`);
        // 解第一个 ptr
        try {
            const p = globalAddr.readPointer();
            console.log(`  *global = ${p}  cls=${(() => { const c = classifyPtr(p); return c ? c.mod + '+0x' + c.rva.toString(16) : (isReadable(p, 1) ? 'heap?' : 'unreadable'); })()}`);
            // 如果是堆指针,解它的 vptr
            if (isReadable(p, 8) && !classifyPtr(p)) {
                try {
                    const vptr = p.readPointer();
                    const vcls = classifyPtr(vptr);
                    console.log(`  *(*global) [vptr?] = ${vptr}  cls=${vcls ? vcls.mod + '+0x' + vcls.rva.toString(16) + ' [' + getProtection(vptr) + ']' : '?'}`);
                } catch (e) {}
            }
        } catch (e) {
            console.log(`  [!] readPointer failed: ${e}`);
        }
    } else {
        console.log(`  [!] global addr unreadable`);
    }

    // =========== Part C: ACCSClient 实例 dump + 解每 8 字节 ptr ===========
    console.log(`\n========== ACCSClient instance dump ==========`);
    let accsClient;
    try {
        const getClientFn = new NativeFunction(libaccs.base.add(LIBACCS_GETCLIENT), 'pointer', []);
        accsClient = getClientFn();
        console.log(`[+] ACCSClient: ${accsClient}`);
    } catch (e) {
        console.log(`[!] getClient failed: ${e}`);
        accsClient = null;
    }

    const candidatePtrs = [];
    if (accsClient && !accsClient.isNull()) {
        console.log(`[+] dumping ${ACCS_CLIENT_DUMP_BYTES} bytes,只显示非 0 / 看似指针的 8 字节槽:`);
        for (let off = 0; off < ACCS_CLIENT_DUMP_BYTES; off += 8) {
            let p;
            try { p = accsClient.add(off).readPointer(); } catch (e) { break; }
            if (!p || p.isNull()) continue;
            const v = p.toString();
            if (v === '0x1' || v === '0xffffffffffffffff') continue;
            const cls = classifyPtr(p);
            const clsStr = cls ? `${cls.mod}+0x${cls.rva.toString(16)}` : (isReadable(p, 1) ? 'heap?' : 'small/unreadable');
            const prot = isReadable(p, 1) ? getProtection(p) : '?';

            // 看是否是 vptr 模式:头 8 字节读出来指向 .rdata
            let vptrInfo = '';
            if (clsStr === 'heap?' && isReadable(p, 8)) {
                try {
                    const maybeVptr = p.readPointer();
                    if (maybeVptr && !maybeVptr.isNull()) {
                        const vcls = classifyPtr(maybeVptr);
                        if (vcls && getProtection(maybeVptr).startsWith('r--')) {
                            vptrInfo = `  ★ HAS vptr → ${vcls.mod}+0x${vcls.rva.toString(16)} [.rdata]`;
                            // 解 vtable 头 4 个 slot
                            const slots = [];
                            for (let s = 0; s < 4; s++) {
                                try {
                                    const slot = maybeVptr.add(s * 8).readPointer();
                                    const scls = classifyPtr(slot);
                                    slots.push(scls ? `${scls.mod}+0x${scls.rva.toString(16)}` : '?');
                                } catch (e) { break; }
                            }
                            vptrInfo += `  slots=[${slots.join(', ')}]`;
                            candidatePtrs.push({
                                cbObjOff: '0x' + off.toString(16),
                                cbObj: p.toString(),
                                vptr: maybeVptr.toString(),
                                vtable: `${vcls.mod}+0x${vcls.rva.toString(16)}`,
                                slots,
                            });
                        }
                    }
                } catch (e) {}
            }
            console.log(`  +0x${off.toString(16).padStart(3, '0')}  ${p}  ${clsStr.padEnd(28)} [${prot}]${vptrInfo}`);
        }
    }

    rpc.exports = {
        disasmResults() { return disasmResults; },
        cbCandidates() { return candidatePtrs; },
    };

    if (candidatePtrs.length > 0) {
        console.log(`\n[★★★] 发现 ${candidatePtrs.length} 个 ACCSClient 内 vptr-模式 cb 候选:`);
        for (const c of candidatePtrs) {
            console.log(`  ACCSClient${c.cbObjOff} → cb=${c.cbObj}  vptr=${c.vptr}  vtable=${c.vtable}`);
            console.log(`    slots: ${c.slots.join(' | ')}`);
        }
    } else {
        console.log(`\n[!] ACCSClient 头 ${ACCS_CLIENT_DUMP_BYTES} 字节内没看到 vptr 模式 cb`);
        console.log(`    → cb 可能存在 std::map 里(需通过 0x4640 callee 的对象路径追)`);
    }
    console.log(`\n[+] rpc.exports.disasmResults() / cbCandidates() ready`);
}
