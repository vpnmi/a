/*
 * Stalker-based libaccs entry discovery for Qianniu 9.97.
 *
 * Key fact (just discovered): libaccs.dll and wtnet.dll are byte-identical
 * between 9.96 and 9.97 — only the BUSINESS layer DLLs (aim/MessageSDKBiz/
 * qnbiz/AppBiz/syncsdkbiz/AliIMX) changed. So the libaccs functions all still
 * exist at the same RVAs; we just don't know which one aim.dll 9.97 uses
 * for the inbound LWP path.
 *
 * Strategy: hook wtnet+0x1ca00 dispatcher (proved active, fires often). On
 * each fire, briefly Stalker-follow the current thread; whenever execution
 * crosses into libaccs.dll, record the entry RVA. After ~30s of buyer
 * messages, the most-hit libaccs RVA that ALSO has LWP-shaped data on its
 * stack is the new push handler.
 *
 * Hook count: 1 Interceptor + Stalker (transient). AlibabaProtect-safe at
 * short Stalker windows.
 */

'use strict';

const DISPATCHER_RVA = 0x1ca00;

const wtnet = Process.findModuleByName('wtnet.dll');
const libaccs = Process.findModuleByName('libaccs.dll');

if (!wtnet || !libaccs) {
    console.log('[FATAL] wtnet/libaccs not loaded');
} else {
    const libBase = libaccs.base;
    const libEnd = libaccs.base.add(libaccs.size);
    function inLibaccs(addr) {
        return addr.compare(libBase) >= 0 && addr.compare(libEnd) < 0;
    }

    const callHits = new Map();   // libaccs RVA → call count
    let totalFires = 0;
    let totalCalls = 0;

    function record(addr) {
        const rva = addr.sub(libBase);
        const key = '0x' + rva.toString(16);
        callHits.set(key, (callHits.get(key) || 0) + 1);
        totalCalls++;
    }

    // Stalker 在 dispatcher 内部执行的窗口期跟踪 thread,记录 call 目标
    const stalkerOpts = {
        events: { call: true, ret: false, exec: false, block: false, compile: false },
        onCallSummary: (summary) => {
            for (const target in summary) {
                const addr = ptr(target);
                if (inLibaccs(addr)) record(addr);
            }
        },
    };

    Interceptor.attach(wtnet.base.add(DISPATCHER_RVA), {
        onEnter() {
            totalFires++;
            try {
                Stalker.follow(this.threadId, stalkerOpts);
            } catch (e) {}
        },
        onLeave() {
            try { Stalker.unfollow(this.threadId); } catch (e) {}
            // 强制 flush summary 给 onCallSummary
            try { Stalker.flush(); } catch (e) {}
        }
    });

    console.log('[+] hooked dispatcher @ wtnet+0x' + DISPATCHER_RVA.toString(16) + ' with Stalker');
    console.log('[*] 让买家发 5-10 条消息,等 30 秒看 leaderboard');

    setInterval(() => {
        const top = [...callHits.entries()].sort((a, b) => b[1] - a[1]);
        console.log('\n========== leaderboard fires=' + totalFires + ' totalCalls=' + totalCalls + ' uniq=' + callHits.size + ' ==========');
        for (let i = 0; i < Math.min(20, top.length); i++) {
            const marker = top[i][0] === '0x143f0' ? ' ← 9.96 push handler' :
                           top[i][0] === '0x38a0'  ? ' ← sendRequest (out)' : '';
            console.log('  libaccs+' + top[i][0] + '  hits=' + top[i][1] + marker);
        }
        if (top.length === 0) console.log('  (no libaccs calls captured — Stalker.flush issue?)');
        console.log('================================================================\n');
    }, 8000);
}
