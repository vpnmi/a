/*
 * Focused capture on libaccs+0x2ada0 — the ACTUAL register function in 9.97.
 *
 * Rationale: previous round showed registerPushCb (0x2750) never fires in
 * 9.97, but internal_2ada0 fires 200+ times during shop login. That means
 * aim.dll 9.97 routes ALL its registration through 0x2ada0 instead. One of
 * its args is the callback function pointer we need.
 *
 * Strategy:
 *   - 1 hook only (avoid AlibabaProtect access-violation kill we saw last
 *     round with 5 hooks)
 *   - On each call, dump args[0..7] with module:rva resolution
 *   - Track which args consistently point into aim.dll across hits
 *   - For args that look like code pointers, dump the prologue bytes
 *
 * Hook count = 1.  Safe under AlibabaProtect.
 *
 * Spawn:
 *   frida -f "D:\软件安装\千牛\AliWorkbench.exe" -l tools/probe_2ada0_only.js --runtime=v8
 *   then  %resume  to start Qianniu
 */

'use strict';

const REGISTER_RVA = 0x2ada0;
const MAX_DETAILED_HITS = 8;  // 前 8 次 hit 完整 dump,之后只汇总
let totalHits = 0;
const aimDllPtrCounts = new Map(); // rva → 出现次数

function safeReadCString(p, max) { try { return p.readCString(max || 80); } catch (e) { return null; } }
function safeReadBytes(p, n) { try { return p.readByteArray(n); } catch (e) { return null; } }

function describePtr(p) {
    if (!p || p.isNull()) return 'null';
    const v = p.toString();
    if (v === '0xffffffffffffffff' || v.length < 4) return v;
    const mod = Process.findModuleByAddress(p);
    if (mod) return `${mod.name}+0x${p.sub(mod.base).toString(16)}`;
    // 不是模块地址,但可读说明是堆;不可读直接打 raw
    try { p.readU8(); return 'heap?'; } catch (e) { return v; }
}

function isCodePointer(p) {
    if (!p || p.isNull()) return null;
    const mod = Process.findModuleByAddress(p);
    if (!mod) return null;
    return { mod: mod.name, rva: p.sub(mod.base) };
}

function pollAndInstall() {
    let polls = 0;
    const timer = setInterval(() => {
        polls++;
        const m = Process.findModuleByName('libaccs.dll');
        if (m) {
            clearInterval(timer);
            console.log(`[+] libaccs.dll loaded after ${polls * 100}ms @ ${m.base}`);
            install(m);
        } else if (polls > 600) {
            clearInterval(timer);
            console.log('[FATAL] libaccs.dll never loaded');
        } else if (polls % 30 === 0) {
            console.log(`[wait] still no libaccs.dll @ ${polls * 100}ms`);
        }
    }, 100);
}

function install(libaccs) {
    Interceptor.attach(libaccs.base.add(REGISTER_RVA), {
        onEnter(args) {
            totalHits++;
            const t = new Date().toISOString().slice(11, 23);

            // 找所有指向 aim.dll 的 arg(可能是 cb 函数指针,也可能是结构体)
            const aimArgs = [];
            for (let i = 0; i <= 7; i++) {
                const cp = isCodePointer(args[i]);
                if (cp && cp.mod === 'aim.dll') {
                    const rvaStr = '0x' + cp.rva.toString(16);
                    aimArgs.push({ idx: i, rva: rvaStr });
                    aimDllPtrCounts.set(rvaStr, (aimDllPtrCounts.get(rvaStr) || 0) + 1);
                }
            }

            if (totalHits <= MAX_DETAILED_HITS) {
                console.log(`\n[${t}] [HIT 2ada0] hit#${totalHits}`);
                for (let i = 0; i <= 5; i++) {
                    const a = args[i];
                    let info = describePtr(a);
                    const s = safeReadCString(a, 60);
                    if (s && /^[\x20-\x7e]{2,}$/.test(s)) info += `  cstr="${s}"`;
                    console.log(`  args[${i}] = ${a}  ${info}`);
                }
                // 对每个 aim.dll 函数指针,dump 32B prologue
                for (const aa of aimArgs) {
                    const buf = safeReadBytes(args[aa.idx], 32);
                    if (buf) {
                        const hex = Array.from(new Uint8Array(buf)).map(b => b.toString(16).padStart(2, '0')).join(' ');
                        console.log(`  ★ args[${aa.idx}] = aim.dll+${aa.rva}  prologue: ${hex}`);
                    }
                }
            }
        }
    });
    console.log(`[+] hooked internal_2ada0 @ libaccs+0x${REGISTER_RVA.toString(16)} (single hook)`);
    console.log('[*] %resume,然后登录店铺账号');

    // 周期性汇总:哪个 aim.dll RVA 最高频
    setInterval(() => {
        const top = [...aimDllPtrCounts.entries()].sort((a, b) => b[1] - a[1]);
        if (top.length === 0) return;
        console.log(`\n========== 2ada0 fires=${totalHits}  unique aim.dll ptrs=${top.length} ==========`);
        for (let i = 0; i < Math.min(15, top.length); i++) {
            console.log(`  aim.dll+${top[i][0]}  count=${top[i][1]}`);
        }
        console.log('=====================================================\n');
    }, 8000);
}

console.log('[probe_2ada0_only] starting on pid=' + Process.id);
const initial = Process.findModuleByName('libaccs.dll');
if (initial) install(initial);
else pollAndInstall();
