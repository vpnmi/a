/*
 * Walk ACCSClient singleton to enumerate aim.dll callback pointers.
 *
 * Why this works on 9.97:
 *   - libaccs.dll is byte-identical between 9.96 and 9.97
 *   - ACCSClient struct layout therefore unchanged
 *   - aim.dll 9.97 still has to register its push/connect callbacks SOMEWHERE
 *     in libaccs storage; the only place they can live is inside the
 *     ACCSClient singleton (or structures it owns)
 *   - We just enumerate all pointers in ACCSClient's first ~0x4000 bytes,
 *     filter for ones landing inside aim.dll, and print their RVAs
 *
 * Spawn:
 *   frida -f "D:\软件安装\千牛\AliWorkbench.exe" \
 *         -l tools/probe_walk_accsclient.js --runtime=v8
 *   then  %resume  to start Qianniu, and login as shop
 *
 * 0 hook (just NativeFunction call + memory read), AlibabaProtect-safe.
 */

'use strict';

const GET_CLIENT_RVA = 0x2620;
const SCAN_DEPTH_BYTES = 0x4000;
const SCAN_INTERVAL_MS = 8000;

function isReadable(p, n) { try { p.readByteArray(n || 8); return true; } catch (e) { return false; } }

function scanForAimPtrs(clientPtr, aim) {
    const aimEnd = aim.base.add(aim.size);
    const found = new Map();  // aim RVA → 偏移列表
    const otherCounts = { libaccs: 0, wtnet: 0, ntdll: 0, kernel32: 0, kernelbase: 0, other_module: 0, heap: 0, junk: 0, total: 0 };

    if (!isReadable(clientPtr, 0x100)) {
        console.log('[!] ACCSClient ptr not readable: ' + clientPtr);
        return found;
    }

    for (let off = 0; off < SCAN_DEPTH_BYTES; off += 8) {
        otherCounts.total++;
        try {
            if (!isReadable(clientPtr.add(off), 8)) continue;
            const p = clientPtr.add(off).readPointer();
            if (!p || p.isNull()) continue;
            const v = p.toString();
            if (v === '0xffffffffffffffff') continue;

            // 落在 aim.dll → 记录
            if (p.compare(aim.base) >= 0 && p.compare(aimEnd) < 0) {
                const rva = '0x' + p.sub(aim.base).toString(16);
                if (!found.has(rva)) found.set(rva, []);
                found.get(rva).push('+0x' + off.toString(16));
                continue;
            }

            // 二级解引用:这个 ptr 指向的对象里是否有 aim.dll ptr?
            // (aim.dll 注册时常包成 std::function/lambda 对象,vtable 在外层,callback 内层)
            try {
                if (!isReadable(p, 0x40)) continue;
                for (let off2 = 0; off2 < 0x40; off2 += 8) {
                    if (!isReadable(p.add(off2), 8)) continue;
                    const p2 = p.add(off2).readPointer();
                    if (!p2 || p2.isNull()) continue;
                    if (p2.compare(aim.base) >= 0 && p2.compare(aimEnd) < 0) {
                        const rva = '0x' + p2.sub(aim.base).toString(16);
                        const tag = '+0x' + off.toString(16) + '→+0x' + off2.toString(16);
                        if (!found.has(rva)) found.set(rva, []);
                        found.get(rva).push(tag);
                    }
                }
            } catch (e) {}
        } catch (e) {}
    }
    return found;
}

function tryScan() {
    const libaccs = Process.findModuleByName('libaccs.dll');
    const aim = Process.findModuleByName('aim.dll');
    if (!libaccs || !aim) {
        console.log('[wait] libaccs=' + !!libaccs + ' aim=' + !!aim);
        return false;
    }

    const getClient = new NativeFunction(libaccs.base.add(GET_CLIENT_RVA), 'pointer', []);
    let clientPtr;
    try { clientPtr = getClient(); }
    catch (e) { console.log('[!] getClient threw: ' + e); return false; }
    if (!clientPtr || clientPtr.isNull()) {
        console.log('[!] getClient returned null (ACCSClient not yet initialized)');
        return false;
    }

    console.log('\n========== scan @ ' + new Date().toISOString().slice(11, 23) + ' ==========');
    console.log('[+] ACCSClient = ' + clientPtr);
    console.log('[+] libaccs.dll @ ' + libaccs.base + ' size=0x' + libaccs.size.toString(16));
    console.log('[+] aim.dll     @ ' + aim.base + ' size=0x' + aim.size.toString(16));

    const found = scanForAimPtrs(clientPtr, aim);
    if (found.size === 0) {
        console.log('[!] no aim.dll pointers found in ACCSClient[0..0x4000]');
        console.log('    candidate either lives further in struct, or is not inside ACCSClient at all');
        return true;
    }

    console.log('[★] found ' + found.size + ' unique aim.dll function pointers in ACCSClient:\n');
    // 按 RVA 排序
    const sorted = [...found.entries()].sort((a, b) => parseInt(a[0], 16) - parseInt(b[0], 16));
    for (const [rva, locs] of sorted) {
        console.log('    aim.dll+' + rva + '   slots=' + locs.length + '  via=' + locs.slice(0, 3).join(',') + (locs.length > 3 ? '...' : ''));
        // 读 prologue
        try {
            const fnPtr = aim.base.add(parseInt(rva, 16));
            const buf = fnPtr.readByteArray(16);
            if (buf) {
                const hex = Array.from(new Uint8Array(buf)).map(b => b.toString(16).padStart(2, '0')).join(' ');
                console.log('        prologue: ' + hex);
            }
        } catch (e) {}
    }
    console.log('=====================================================\n');
    return true;
}

console.log('[probe_walk_accsclient] starting on pid=' + Process.id);

// 启动后等 libaccs+aim 都加载,然后周期性扫描(因为 ACCSClient 在 init 后才创建,登录后回调才注册全)
let polls = 0;
const timer = setInterval(() => {
    polls++;
    const ok = tryScan();
    if (!ok && polls > 600) {
        clearInterval(timer);
        console.log('[FATAL] never got valid ACCSClient after 60s');
    }
}, SCAN_INTERVAL_MS);

// 启动早期立刻试一次(可能太早还没初始化)
setTimeout(tryScan, 500);
