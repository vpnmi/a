/*
 * Qianniu RW Callback Hunter v20
 * ===============================
 * handoff 第 5 节 P1:扫 wtnet.dll / libaccs.dll 自己的 RW 段(.data/.bss),
 * 找指向 aim.dll / libaccs.dll / MessageSDKBiz.dll 代码段的 8 字节函数指针。
 *
 * 核心假说:
 *   wtnet 是 TLS+Tnet 协议栈,decrypt 后必须把明文回调给上层(libaccs/aim)。
 *   这个 cb 函数指针**几乎必然存在 wtnet 自己的 RW 段**(NAL_session_Create 等 API 注册时存进去)。
 *   找到它 → 直接 hook 该地址,下一条入站消息进来 cb 就 fire。
 *
 * 前 18 轮的失败教训:
 *   - v2 只扫过 ACCSClient 实例的 0x800 内存(L1+L2),不是整个 libaccs RW 段
 *   - 从未扫过 wtnet 的 RW 段
 *   - 上次 0x5f2c a4 桶把"saved RIP"误判成函数指针(prologue 全是中段指令)
 *
 * 本次防误判:加 prologue 启发式,只保留真函数入口
 *
 * Hook 总数 = 0 — 纯 read-only,AlibabaProtect 触发风险 0
 */

'use strict';

const TARGET_MODULES = ['wtnet.dll', 'libaccs.dll'];
const CB_MODULES = ['aim.dll', 'libaccs.dll', 'MessageSDKBiz.dll', 'MessageSDKModel.dll', 'syncsdkbiz.dll'];

function ts() { return new Date().toISOString().slice(11, 23); }

function isInModule(p, mod) {
    if (!mod || !p || p.isNull()) return false;
    return p.compare(mod.base) >= 0 && p.compare(mod.base.add(mod.size)) < 0;
}

function readPrologue(p, n) {
    try { return new Uint8Array(p.readByteArray(n)); } catch (e) { return null; }
}

function bytesToHex(u8, max) {
    if (!u8) return null;
    let s = '';
    const n = Math.min(max || u8.length, u8.length);
    for (let i = 0; i < n; i++) s += u8[i].toString(16).padStart(2, '0');
    return s;
}

// 函数 prologue 启发式 — 看前 4 字节
// 基于 v18 的反向教训:0x5f2c a4 桶里那些"假函数地址"全是中段 mov/cmp/imul,
// 真函数 prologue 形态有限,匹配它们排除噪声
function looksLikePrologue(u8) {
    if (!u8 || u8.length < 4) return false;
    const b0 = u8[0], b1 = u8[1], b2 = u8[2], b3 = u8[3];

    // 最常见 x64 Windows MSVC release prologue 形态:
    // 48 89 5c 24 ..  (mov [rsp+x], rbx)
    // 48 89 6c 24 ..  (mov [rsp+x], rbp)
    // 48 89 74 24 ..  (mov [rsp+x], rsi)
    // 48 89 7c 24 ..  (mov [rsp+x], rdi)
    if (b0 === 0x48 && b1 === 0x89 && (b2 === 0x5c || b2 === 0x6c || b2 === 0x74 || b2 === 0x7c) && b3 === 0x24) return 'mov[rsp+x],rXX';

    // 48 83 ec ..    (sub rsp, X) — 直接开栈
    if (b0 === 0x48 && b1 === 0x83 && b2 === 0xec) return 'sub rsp,X';

    // 4c 89 4c 24 .. / 44 89 ..  (mov [rsp+x], r9 等) — 保存 r9-r15
    if (b0 === 0x4c && b1 === 0x89 && (b2 === 0x4c || b2 === 0x54 || b2 === 0x5c || b2 === 0x64 || b2 === 0x6c)) return 'mov[rsp+x],rXXr';
    if (b0 === 0x44 && b1 === 0x89) return 'mov[rsp],rXXd';

    // 40 53 / 40 55 / 40 56 / 40 57 (push rbx/rbp/rsi/rdi w REX)
    if (b0 === 0x40 && (b1 === 0x53 || b1 === 0x55 || b1 === 0x56 || b1 === 0x57)) return 'push rXX(REX)';

    // 41 54 / 41 55 / 41 56 / 41 57 (push r12-r15)
    if (b0 === 0x41 && (b1 === 0x54 || b1 === 0x55 || b1 === 0x56 || b1 === 0x57)) return 'push r12-r15';

    // 53 / 55 / 56 / 57 (raw push rbx/rbp/rsi/rdi)
    if (b0 === 0x53 || b0 === 0x55 || b0 === 0x56 || b0 === 0x57) return 'push rXX';

    // 48 8b c4 ..  (mov rax, rsp) — 老式 frame ptr 风格
    if (b0 === 0x48 && b1 === 0x8b && b2 === 0xc4) return 'mov rax,rsp';

    // 48 81 ec ..  (sub rsp, big-X)
    if (b0 === 0x48 && b1 === 0x81 && b2 === 0xec) return 'sub rsp,bigX';

    // ff f3 (push rbx without REX) — rare but valid
    if (b0 === 0xff && b1 === 0xf3) return 'push rbx (alt)';

    // e9 .. .. .. ..  (jmp rel32) — trampoline,也算入口
    if (b0 === 0xe9) return 'jmp rel32 (trampoline)';

    // ff 25 .. .. .. ..  (jmp [rip+x]) — IAT thunk
    if (b0 === 0xff && b1 === 0x25) return 'jmp [iat]';

    return null;  // 不像入口
}

console.log('======================================================');
console.log(' Qianniu RW Callback Hunter v20');
console.log(`  pid=${Process.id}  Frida=${Frida.version}`);
console.log(`  hooks=0  (pure read-only RW segment scan)`);
console.log('======================================================');

const cbMods = CB_MODULES.map(n => Process.findModuleByName(n)).filter(Boolean);
console.log(`[+] cb-target modules:`);
for (const m of cbMods) {
    console.log(`    ${m.name.padEnd(24)}  base=${m.base}  size=0x${m.size.toString(16)}`);
}

const allCandidates = [];

for (const targetName of TARGET_MODULES) {
    const tgt = Process.findModuleByName(targetName);
    if (!tgt) {
        console.log(`\n[!] ${targetName} not loaded — skip`);
        continue;
    }
    console.log(`\n========== scanning ${targetName} RW ==========`);
    console.log(`[+] ${targetName} @ ${tgt.base}  size=0x${tgt.size.toString(16)}`);

    const ranges = Process.enumerateRanges('rw-').filter(r =>
        r.base.compare(tgt.base) >= 0 && r.base.compare(tgt.base.add(tgt.size)) < 0
    );
    const totalBytes = ranges.reduce((s, r) => s + r.size, 0);
    console.log(`[+] ${ranges.length} rw- ranges, total 0x${totalBytes.toString(16)} (${(totalBytes/1024).toFixed(1)} KB)`);

    let scanned = 0;
    let crossModulePtrs = 0;
    const candidates = [];

    for (const r of ranges) {
        for (let off = 0; off + 8 <= r.size; off += 8) {
            scanned += 8;
            let p;
            try { p = r.base.add(off).readPointer(); } catch (e) { break; }
            if (!p || p.isNull()) continue;
            const v = p.toString();
            if (v === '0x1' || v === '0xffffffffffffffff') continue;

            for (const m of cbMods) {
                if (!isInModule(p, m)) continue;
                crossModulePtrs++;
                const rva = p.sub(m.base);
                if (rva.compare(0x1000) < 0) continue;  // PE 头里的 element,跳过

                const prol = readPrologue(p, 16);
                const looksLike = prol ? looksLikePrologue(prol) : null;

                candidates.push({
                    storedAt: r.base.add(off),
                    storedRva: r.base.add(off).sub(tgt.base),
                    target: p,
                    targetMod: m.name,
                    targetRva: rva,
                    prologue: prol ? bytesToHex(prol, 16) : null,
                    prologueKind: looksLike,
                });
                break;
            }
        }
    }

    console.log(`[+] scanned ${scanned} bytes, found ${crossModulePtrs} cross-module ptrs, ${candidates.length} candidates`);

    const fnLike = candidates.filter(c => c.prologueKind);
    const midInstr = candidates.filter(c => !c.prologueKind);
    console.log(`    ${fnLike.length} look like real fn entries (★)`);
    console.log(`    ${midInstr.length} look like mid-instruction (noise, skip)`);

    fnLike.sort((a, b) => {
        // aim.dll 优先
        const score = (mod) => {
            if (mod === 'aim.dll') return 0;
            if (mod === 'MessageSDKBiz.dll') return 1;
            if (mod === 'MessageSDKModel.dll') return 2;
            if (mod === 'syncsdkbiz.dll') return 3;
            return 4;
        };
        const sa = score(a.targetMod), sb = score(b.targetMod);
        if (sa !== sb) return sa - sb;
        return a.targetRva.compare(b.targetRva);
    });

    if (fnLike.length > 0) {
        console.log(`\n  ★ ${targetName} candidates (real fn prologue, sorted by target priority):`);
        const limit = Math.min(40, fnLike.length);
        for (let i = 0; i < limit; i++) {
            const c = fnLike[i];
            const storedRvaStr = '0x' + c.storedRva.toString(16).padStart(6, '0');
            const targetRvaStr = '0x' + c.targetRva.toString(16).padStart(6, '0');
            console.log(`    [${i+1}] ${targetName}+${storedRvaStr} → ${c.targetMod}+${targetRvaStr}  [${c.prologueKind}]  prol=${c.prologue}`);
        }
        if (fnLike.length > limit) console.log(`    ... and ${fnLike.length - limit} more`);
    }

    // 把这些加到全局候选列表(供 rpc 取)
    for (const c of fnLike) {
        allCandidates.push({
            storedAt: c.storedAt.toString(),
            storedIn: targetName,
            storedRva: '0x' + c.storedRva.toString(16),
            target: c.target.toString(),
            targetMod: c.targetMod,
            targetRva: '0x' + c.targetRva.toString(16),
            prologue: c.prologue,
            prologueKind: c.prologueKind,
        });
    }
}

console.log(`\n========== summary ==========`);
console.log(`[+] ${allCandidates.length} fn-like cross-module callback candidates`);
console.log(`[+] use rpc.exports.candidates() to dump full list`);
console.log(`[+] next step: pick top 1-3 from above ★ list, write v21 to hook them`);

rpc.exports = {
    candidates: function() {
        return allCandidates;
    },
    candidatesByMod: function(modName) {
        return allCandidates.filter(c => c.targetMod === modName);
    },
};
console.log(`[+] rpc.exports: candidates() / candidatesByMod(name)`);
