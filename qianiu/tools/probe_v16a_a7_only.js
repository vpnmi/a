/*
 * Qianniu v16a — Minimal: hook libaccs+0x5f2c only + stat
 * ======================================================
 * Purpose:
 *   - Reduce crash risk by NOT hooking NAL_session_SendFrame
 *   - Only observe the constant a7 callback seen in v16
 *
 * Output:
 *   - [A7-CB hit#N] first few hits dump args (a0..a4) with small hexdump for readable pointers
 *   - [stat] every 30s: a7-hits
 */
 
 'use strict';
 
 function ts() { return new Date().toISOString().slice(11, 23); }
 
 const libaccs = Process.findModuleByName('libaccs.dll');
 console.log('======================================================');
 console.log(' Qianniu v16a — Minimal hook libaccs+0x5f2c');
 console.log(`  pid=${Process.id}  Frida=${Frida.version}`);
 console.log('======================================================');
 
 if (!libaccs) {
   console.log('[FATAL] libaccs.dll not loaded');
 } else {
   console.log(`[+] libaccs.dll @ ${libaccs.base}`);
 
   const a7callback = libaccs.base.add(0x5f2c);
   let hits = 0;
 
   function dumpHexAsc(p, n, label) {
     if (!p || p.isNull()) {
       console.log(`    ${label} = ${p} [null]`);
       return;
     }
     let bytes = null;
     for (const sz of [n || 128, 64, 32]) {
       try { bytes = p.readByteArray(sz); break; } catch (e) {}
     }
     if (!bytes) {
       console.log(`    ${label} = ${p} [unreadable]`);
       return;
     }
     const u8 = new Uint8Array(bytes);
     let hex = '';
     let asc = '';
     for (let i = 0; i < u8.length; i++) {
       hex += ('0' + u8[i].toString(16)).slice(-2) + ' ';
       asc += (u8[i] >= 0x20 && u8[i] < 0x7f) ? String.fromCharCode(u8[i]) : '.';
     }
     console.log(`    ${label} = ${p} (${u8.length}B):`);
     console.log(`      hex: ${hex.slice(0, 96).trim()}...`);
     console.log(`      asc: ${asc}`);
   }
 
   try {
     Interceptor.attach(a7callback, {
       onEnter(args) {
         hits++;
         if (hits <= 12) {
           console.log(`\n[${ts()}] [A7-CB hit#${hits}] libaccs+0x5f2c`);
           console.log(`    a0 = ${args[0]} ${args[0] && args[0].isNull && args[0].isNull() ? '[null]' : ''}`);
           dumpHexAsc(args[1], 0, 'a1');
           dumpHexAsc(args[2], 0, 'a2');
           dumpHexAsc(args[3], 128, 'a3');
           dumpHexAsc(args[4], 128, 'a4');
         }
       }
     });
     console.log('[+] hooked libaccs+0x5f2c');
   } catch (e) {
     console.log(`[FATAL] attach failed: ${e.message || e}`);
   }
 
   setInterval(() => {
     console.log(`[stat ${ts()}] a7-hits=${hits}`);
   }, 30000);
 }
 
