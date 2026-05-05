/*
 * wtnet+0x1ca00 → cb_table walker — discover 9.97's new push handler RVA.
 *
 * In 9.96 we proved (handoff.md §3): wtnet+0x1ca00 dispatcher feeds
 * session_ctx->cb_table[5] which was libaccs+0x143f0. In 9.97 that RVA shifted
 * (became routing layer). This probe walks the SAME indirection path at
 * runtime, so whatever new RVA libaccs uses for its push handler — we find it
 * automatically.
 *
 * Algorithm per dispatcher fire:
 *   for each arg in args[0..7]:
 *     for each struct candidate (the arg itself + arg.derefAt(0x1a8) + scan
 *       arg's first 0x100 bytes for cb_table-shaped structures):
 *       walk cb_table[0..31] reading 8-byte function pointers
 *       any pointer landing inside libaccs.dll → record (rva, hits++)
 *
 * After ~30s of buyer messages, the function ptr that fires consistently
 * (highest hit count, points into libaccs code section) is the new push
 * handler. We print a leaderboard.
 *
 * Hook count = 1.
 */

'use strict';

const DISPATCHER_RVA = 0x1ca00;
const FIXED_CBT_OFFSET = 0x1a8;  // 9.96 实证 session_ctx → +0x1a8 → cb_table

function isReadable(p, n) { try { p.readByteArray(n || 8); return true; } catch (e) { return false; } }

const wtnet = Process.findModuleByName('wtnet.dll');
const libaccs = Process.findModuleByName('libaccs.dll');

if (!wtnet || !libaccs) {
    console.log('[FATAL] wtnet.dll or libaccs.dll not loaded');
} else {
    const libBase = libaccs.base;
    const libEnd = libaccs.base.add(libaccs.size);
    const wtBase = wtnet.base;
    const wtEnd = wtnet.base.add(wtnet.size);

    function inLibaccs(p) {
        return p && !p.isNull() && p.compare(libBase) >= 0 && p.compare(libEnd) < 0;
    }
    function inWtnet(p) {
        return p && !p.isNull() && p.compare(wtBase) >= 0 && p.compare(wtEnd) < 0;
    }

    // 命中计数:新 push handler 候选地址 → 命中次数
    const libaccsRvaHits = new Map();
    const wtnetRvaHits = new Map();
    const seenCbTables = new Set();

    function recordRva(map, rva) {
        const key = '0x' + rva.toString(16);
        map.set(key, (map.get(key) || 0) + 1);
    }

    // 给一个候选 cb_table 指针,扫前 32 个槽位,把指向 libaccs/wtnet 的函数指针全记下
    function walkCbTable(cbTablePtr, sourceTag) {
        if (!isReadable(cbTablePtr, 16)) return 0;
        const cbtKey = cbTablePtr.toString();
        let recorded = 0;
        for (let idx = 0; idx < 32; idx++) {
            try {
                const fnPtr = cbTablePtr.add(idx * 8).readPointer();
                if (!fnPtr || fnPtr.isNull()) continue;
                if (inLibaccs(fnPtr)) {
                    const rva = fnPtr.sub(libBase);
                    recordRva(libaccsRvaHits, rva);
                    recorded++;
                    if (!seenCbTables.has(cbtKey + ':' + idx)) {
                        seenCbTables.add(cbtKey + ':' + idx);
                        console.log('  [walk ' + sourceTag + '] cbt[' + idx + '] = libaccs+0x' + rva.toString(16) + ' (NEW)');
                    }
                } else if (inWtnet(fnPtr)) {
                    const rva = fnPtr.sub(wtBase);
                    recordRva(wtnetRvaHits, rva);
                }
            } catch (e) { return recorded; }
        }
        return recorded;
    }

    let totalFires = 0;

    Interceptor.attach(wtnet.base.add(DISPATCHER_RVA), {
        onEnter(args) {
            totalFires++;
            // 三种 cb_table 探测路径,任一命中都记
            for (let i = 0; i <= 7; i++) {
                const a = args[i];
                if (!a || a.isNull() || !isReadable(a, 8)) continue;

                // 路径 A:9.96 实证的 +0x1a8
                try {
                    if (isReadable(a.add(FIXED_CBT_OFFSET), 8)) {
                        const cbt = a.add(FIXED_CBT_OFFSET).readPointer();
                        if (cbt && !cbt.isNull()) walkCbTable(cbt, 'a' + i + '+0x1a8');
                    }
                } catch (e) {}

                // 路径 B:扫 arg 前 0x200 每个 8B 槽,看是否有指向某个含函数指针表的 ptr
                try {
                    if (isReadable(a, 0x200)) {
                        for (let off = 0; off < 0x200; off += 8) {
                            const cand = a.add(off).readPointer();
                            if (!cand || cand.isNull() || !isReadable(cand, 16)) continue;
                            // 启发式:cand 第一个槽是不是函数指针 in libaccs?
                            const firstSlot = cand.readPointer();
                            if (inLibaccs(firstSlot)) {
                                walkCbTable(cand, 'a' + i + '+0x' + off.toString(16));
                            }
                        }
                    }
                } catch (e) {}

                // 路径 C:arg 自身就是 cb_table(直接是函数指针数组)
                try {
                    const firstSlot = a.readPointer();
                    if (inLibaccs(firstSlot)) {
                        walkCbTable(a, 'a' + i + '_direct');
                    }
                } catch (e) {}
            }
        }
    });
    console.log('[+] hooked dispatcher @ wtnet+0x' + DISPATCHER_RVA.toString(16));
    console.log('[*] 让买家发 5-10 条消息,等 30 秒看 leaderboard');

    setInterval(() => {
        console.log('\n========== leaderboard @ fires=' + totalFires + ' ==========');
        // libaccs 候选,按命中次数倒序
        const lib = [...libaccsRvaHits.entries()].sort((a, b) => b[1] - a[1]);
        console.log('--- libaccs candidates (top 15) ---');
        for (let i = 0; i < Math.min(15, lib.length); i++) {
            console.log('  libaccs+' + lib[i][0] + '  hits=' + lib[i][1]);
        }
        if (lib.length === 0) console.log('  (none — cb_table walk never found libaccs ptr)');
        // wtnet 候选(可能有用,作为对照)
        const wt = [...wtnetRvaHits.entries()].sort((a, b) => b[1] - a[1]);
        if (wt.length > 0) {
            console.log('--- wtnet candidates (top 5) ---');
            for (let i = 0; i < Math.min(5, wt.length); i++) {
                console.log('  wtnet+' + wt[i][0] + '  hits=' + wt[i][1]);
            }
        }
        console.log('==============================================\n');
    }, 10000);
}
