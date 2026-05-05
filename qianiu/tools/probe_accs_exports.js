'use strict';

function ts() { return new Date().toISOString().slice(11, 23); }

function dumpBytes(buf, max) {
    max = max || 128;
    try {
        const len = Math.min(buf.byteLength, max);
        const u8 = new Uint8Array(buf.slice(0, len));
        let hex = '', ascii = '';
        for (let i = 0; i < u8.length; i++) {
            hex += ('0' + u8[i].toString(16)).slice(-2) + (i < u8.length - 1 ? ' ' : '');
            const c = u8[i];
            ascii += (c >= 0x20 && c < 0x7f) ? String.fromCharCode(c) : '.';
        }
        return { len, total: buf.byteLength, hex, ascii };
    } catch (e) {
        return { len: 0, total: 0, hex: '<err>', ascii: '' };
    }
}

console.log('======================================================');
console.log(' Qianniu ACCS Export Probe');
console.log(`  pid=${Process.id}  Frida=${Frida.version}`);
console.log('======================================================');

const mod = Process.findModuleByName('libaccs.dll');
if (!mod) {
    console.log('[FATAL] libaccs.dll not loaded in this process.');
} else {
    console.log(`[+] libaccs.dll @ ${mod.base} size=0x${mod.size.toString(16)}`);

    const exps = mod.enumerateExports().filter(e => e.type === 'function');
    const cand = exps.filter(e => /recv|push|dispatch|callback|message|notify|request|response/i.test(e.name));

    console.log(`[+] exports total=${exps.length} candidate=${cand.length}`);
    for (const e of cand.slice(0, 30)) {
        console.log(`    ${e.name} @ ${e.address}`);
    }

    let hooks = 0;
    let hits = 0;
    const MAX_HOOKS = 8;

    for (const e of cand) {
        if (hooks >= MAX_HOOKS) break;
        try {
            Interceptor.attach(e.address, {
                onEnter(args) {
                    hits++;
                    console.log(`\n[${ts()}] [HIT #${hits}] ${e.name}`);
                    console.log(`  a0=${args[0]} a1=${args[1]} a2=${args[2]} a3=${args[3]}`);
                    for (let i = 0; i <= 2; i++) {
                        const p = args[i];
                        if (!p || p.isNull()) continue;
                        let buf = null;
                        try { buf = p.readByteArray(128); } catch (err) {}
                        if (!buf) continue;
                        const d = dumpBytes(buf, 128);
                        console.log(`  arg${i} ${p} ${d.len}/${d.total}`);
                        console.log(`    hex: ${d.hex.slice(0, 180)}`);
                        console.log(`    asc: ${d.ascii}`);
                    }
                }
            });
            hooks++;
            console.log(`[HOOKED] ${e.name}`);
        } catch (err) {
            console.log(`[HOOK FAIL] ${e.name} :: ${err}`);
        }
    }

    console.log(`\n[summary] hooks installed=${hooks} (max=${MAX_HOOKS})`);
    console.log('[*] Trigger one incoming/outgoing message in Qianniu now.');
    setInterval(() => {
        console.log(`[stat ${ts()}] hooks=${hooks} hits=${hits}`);
    }, 30000);
}

