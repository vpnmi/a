/*
 * Qianniu ACCS Probe v3 (disasm → evidence-based callback offsets)
 * ===============================================================
 * Goal:
 *  - Stop blind-scanning heap pointers.
 *  - Disassemble key libaccs methods and detect stores like:
 *      mov [rcx+0xXX], rdx
 *      mov [rcx+0xYY], r8
 *    where rcx is ACCSClient "this" on Win64 x64 calling convention.
 *  - Aggregate offsets, read ACCSClient instance memory, and hook the
 *    callback pointers that actually live at those offsets.
 *
 * Output:
 *  - "this-store(s) detected" per function
 *  - aggregated offsets table
 *  - ACCSClient instance pointer + resolved candidates
 *  - hooks labeled as [REAL-CB ...] when triggered
 */
/* global Instruction, Process, Interceptor, NativeFunction, Memory, Module, ptr, Frida */
'use strict';

function ts() { return new Date().toISOString().slice(11, 23); }

const BUILD = '2026-04-28_accs_v3_disasm_v1';
const MAX_DISASM = 25;
// Stores may occur much later after argument validation / helper calls.
// Increase scan window to reduce false "0 stores" results.
const MAX_SCAN_BYTES = 0x4000; // disasm up to 16KB per function
const MAX_HOOKS = 5;
const WRITE_WATCH_SIZE = 0x2000; // monitor first 8KB of ACCSClient for writes
const WRITE_WATCH_MAX_HITS = 50;

// libaccs RVAs (from previous rounds)
const ACCS_RVA = {
  init: 0x1cc0,
  getClient: 0x2620,
  bindApp: 0x2a40,          // may vary across versions; best-effort
  bindUser: 0x2b80,         // may vary
  registerConnectCb: 0x26f0,// may vary
  registerPushCb: 0x2750,
  sendRequest: 0x38a0,
};

function safeFindModule(name) {
  try { return Process.findModuleByName(name); } catch (_) { return null; }
}

function fmtPtr(p) {
  try { return p.toString(); } catch (_) { return String(p); }
}

function modOf(p) {
  try { return Process.findModuleByAddress(p); } catch (_) { return null; }
}

function disasmAt(addr, nInsns) {
  const out = [];
  let p = addr;
  for (let i = 0; i < nInsns; i++) {
    let ins;
    try { ins = Instruction.parse(p); } catch (e) { break; }
    out.push(ins);
    p = ins.next;
  }
  return out;
}

function resolveThunkOnce(addr) {
  // Resolve one hop of common thunk patterns.
  // Supports:
  //  - jmp 0x...
  //  - jmp qword ptr [rip + disp]
  //  - push qword ptr [rip +/- disp] ; jmp qword ptr [rip + disp]
  try {
    let ins0 = Instruction.parse(addr);

    // Handle "push [rip+..]" prefix thunks
    if (ins0.mnemonic === 'push' && /\[\s*rip\s*[+-]\s*/i.test(ins0.opStr || '')) {
      const ins1 = Instruction.parse(ins0.next);
      ins0 = ins1; // treat next as controlling jmp
    }

    if (ins0.mnemonic !== 'jmp') return null;
    const op = (ins0.opStr || '').trim();
    // direct: jmp 0x...
    if (/^0x[0-9a-fA-F]+$/.test(op)) return ptr(op);
    // indirect RIP-relative: jmp qword ptr [rip + disp]
    const m = op.match(/^\s*qword ptr\s*\[\s*rip\s*\+\s*(0x[0-9a-fA-F]+|\d+)\s*\]\s*$/i);
    if (m) {
      const dispRaw = m[1];
      const disp = dispRaw.startsWith('0x') ? parseInt(dispRaw, 16) : parseInt(dispRaw, 10);
      const slot = ins0.next.add(disp);
      let tgt = null;
      try { tgt = slot.readPointer(); } catch (_) { tgt = null; }
      if (tgt && !tgt.isNull()) return tgt;
    }
    return null;
  } catch (_) {
    return null;
  }
}

function resolveThunkDeep(addr, maxHops) {
  maxHops = maxHops || 6;
  const chain = [addr];
  let cur = addr;
  for (let i = 0; i < maxHops; i++) {
    const nxt = resolveThunkOnce(cur);
    if (!nxt) break;
    // stop if it doesn't change
    if (nxt.equals(cur)) break;
    chain.push(nxt);
    cur = nxt;
  }
  return { resolved: cur, chain };
}

function parseStoreOpStr(opStr) {
  // Detect: mov [<base> + <imm>], <srcReg>
  // Example: "qword ptr [rsi + 0x1e8], rdx"
  const op = opStr || '';
  const m = op.match(/^\s*(?:qword ptr\s*)?\[([a-z0-9]+)\s*(?:\+\s*(0x[0-9a-fA-F]+|\d+))?\]\s*,\s*([a-z0-9]+)\s*$/i);
  if (!m) return null;
  const base = m[1].toLowerCase();
  const offRaw = m[2] || '0x0';
  const src = m[3].toLowerCase();
  // src must be a register, not an immediate like 0 or 0xf
  if (/^(0x[0-9a-f]+|\d+)$/i.test(src)) return null;
  let off;
  try { off = offRaw.startsWith('0x') ? parseInt(offRaw, 16) : parseInt(offRaw, 10); } catch (_) { return null; }
  if (!Number.isFinite(off) || off < 0 || off > 0x20000) return null; // tighter bound
  return { base, off, src };
}

function parseMovRegReg(opStr) {
  // Detect: mov <dst>, <src>
  const op = opStr || '';
  const m = op.match(/^\s*([a-z0-9]+)\s*,\s*([a-z0-9]+)\s*$/i);
  if (!m) return null;
  return { dst: m[1].toLowerCase(), src: m[2].toLowerCase() };
}

function parseLeaRegMem(opStr) {
  // Detect: lea <dst>, [<base> + <imm>]
  const op = opStr || '';
  const m = op.match(/^\s*([a-z0-9]+)\s*,\s*\[([a-z0-9]+)\s*(?:\+\s*(0x[0-9a-fA-F]+|\d+))?\]\s*$/i);
  if (!m) return null;
  const dst = m[1].toLowerCase();
  const base = m[2].toLowerCase();
  const offRaw = m[3] || '0x0';
  let off;
  try { off = offRaw.startsWith('0x') ? parseInt(offRaw, 16) : parseInt(offRaw, 10); } catch (_) { return null; }
  if (!Number.isFinite(off) || off < 0 || off > 0x20000) return null;
  return { dst, base, off };
}

function printDisasmSection(name, addr) {
  const r = resolveThunkDeep(addr, 6);
  const resolved = r.resolved;
  if (!resolved.equals(addr)) {
    console.log(`\n--- ${name} @ ${addr} (thunk chain -> ${resolved})`);
    console.log(`  chain: ${r.chain.map(p => p.toString()).join(' -> ')}`);
  } else {
    console.log(`\n--- ${name} @ ${addr}`);
  }
  const insns = disasmAt(resolved, MAX_DISASM);
  for (const ins of insns) {
    console.log(`  ${ins.address}  ${ins.mnemonic} ${ins.opStr}`);
  }
  // Scan further for stores (up to MAX_SCAN_BYTES), tracking aliases of "this"
  // Also detect indirect patterns:
  //   lea rax, [rsi+0xXX]
  //   mov [rax], rdx
  // or passing &this+off into helper calls (std::function assignment).
  const stores = [];
  const thisRegs = new Set(['rcx']); // Win64: this in rcx for member functions
  const slotPtrRegs = new Map(); // reg -> off  (reg points to this+off)
  let p = resolved;
  let total = 0;
  while (total < MAX_SCAN_BYTES && stores.length < 128) {
    let ins;
    try { ins = Instruction.parse(p); } catch (e) { break; }
    // Track alias: mov <reg>, <thisReg>
    if (ins.mnemonic === 'mov') {
      const rr = parseMovRegReg(ins.opStr);
      if (rr && thisRegs.has(rr.src)) {
        // normalize 32-bit regs to 64-bit where possible (esi->rsi, edi->rdi, ebx->rbx, ecx->rcx)
        const map = { esi: 'rsi', edi: 'rdi', ebx: 'rbx', ecx: 'rcx', edx: 'rdx', eax: 'rax', r8d: 'r8', r9d: 'r9' };
        const dst = map[rr.dst] || rr.dst;
        thisRegs.add(dst);
      }
      const st = parseStoreOpStr(ins.opStr);
      if (st && thisRegs.has(st.base)) {
        stores.push({ off: st.off, src: st.src, base: st.base, insn: ins });
      }
      // Indirect store: mov [slotPtrReg], srcReg
      const st2 = parseStoreOpStr(ins.opStr);
      if (st2 && slotPtrRegs.has(st2.base)) {
        const off = slotPtrRegs.get(st2.base);
        stores.push({ off, src: st2.src, base: `&this+0x${off.toString(16)}`, insn: ins });
      }
    }
    if (ins.mnemonic === 'lea') {
      const lea = parseLeaRegMem(ins.opStr);
      if (lea && thisRegs.has(lea.base)) {
        // normalize dst to 64-bit
        const map = { esi: 'rsi', edi: 'rdi', ebx: 'rbx', ecx: 'rcx', edx: 'rdx', eax: 'rax', r8d: 'r8', r9d: 'r9' };
        const dst = map[lea.dst] || lea.dst;
        slotPtrRegs.set(dst, lea.off);
      }
    }
    const next = ins.next;
    total += next.sub(p).toInt32();
    // Stop early at ret
    if (ins.mnemonic === 'ret') break;
    p = next;
  }
  if (stores.length) {
    console.log(`  [${stores.length} this-store(s) detected]:`);
    for (const s of stores) {
      console.log(`    [${s.base}+0x${s.off.toString(16)}] = ${s.src}  (insn @${s.insn.address})`);
    }
  } else {
    console.log(`  [0 this-store(s) detected]`);
  }
  return stores;
}

function uniqKey(off, src) { return `+0x${off.toString(16)}<=${src}`; }

function readPtrSafe(base, off) {
  try {
    const p = base.add(off).readPointer();
    return p;
  } catch (_) {
    return null;
  }
}

function hookRealCb(cbPtr, label) {
  try {
    Interceptor.attach(cbPtr, {
      onEnter(args) {
        const t = ts();
        console.log(`\n[${t}] [REAL-CB ${label}] this=${args[0]} a1=${args[1]} a2=${args[2]} a3=${args[3]}`);
        // Small peeks only (avoid crashing): try readUtf8 / readUtf16 from a1 if pointer-ish
        for (let i = 0; i < 4; i++) {
          const ap = args[i];
          if (!ap || ap.isNull()) continue;
          try {
            const s = ap.readUtf8String(200);
            if (s && s.length >= 2) console.log(`  a${i}.utf8: ${s.replace(/\r/g, '\\r').replace(/\n/g, '\\n')}`);
          } catch (_) {}
          try {
            const s2 = ap.readUtf16String(120);
            if (s2 && s2.replace(/\u0000/g, '').trim().length >= 2) {
              console.log(`  a${i}.u16: ${s2.replace(/\r/g, '\\r').replace(/\n/g, '\\n')}`);
            }
          } catch (_) {}
        }
      }
    });
    return true;
  } catch (e) {
    console.log(`    [HOOK FAIL] ${label}: ${e.message || e}`);
    return false;
  }
}

console.log('======================================================');
console.log(' Qianniu ACCS Probe v3 — disasm → callback offsets');
console.log(`  pid=${Process.id}  Frida=${Frida.version}  BUILD=${BUILD}`);
console.log('======================================================');

const libaccs = safeFindModule('libaccs.dll');
if (!libaccs) {
  console.log('[FATAL] libaccs.dll not loaded');
  throw new Error('libaccs.dll not loaded');
}
console.log(`[+] libaccs.dll @ ${libaccs.base} size=0x${libaccs.size.toString(16)}`);

// 0) Runtime evidence: watch writes during registerPushCb()
// This bypasses disasm limitations when callback assignment happens in helpers.
try {
  const regPushStub = libaccs.base.add(ACCS_RVA.registerPushCb);
  const rr = resolveThunkDeep(regPushStub, 6);
  const regPushAddr = rr.resolved;
  console.log(`\n[+] runtime watch: registerPushCb @ ${regPushStub}${regPushAddr.equals(regPushStub) ? '' : ` (thunk chain -> ${regPushAddr})`}`);
  if (!regPushAddr.equals(regPushStub)) console.log(`    chain: ${rr.chain.map(p => p.toString()).join(' -> ')}`);

  const attachWatch = (hookAddr, label) => Interceptor.attach(hookAddr, {
    onEnter(args) {
      // Win64: rcx=this, rdx=arg1, r8=arg2
      this.t = ts();
      this.thisPtr = args[0];
      this.a1 = args[1];
      this.a2 = args[2];
      this.a3 = args[3];

      if (!this.thisPtr || this.thisPtr.isNull()) return;
      const range = { base: this.thisPtr, size: WRITE_WATCH_SIZE };

      // choose candidate callback pointer from (a1,a2) by module ownership
      const m1 = this.a1 && !this.a1.isNull() ? modOf(this.a1) : null;
      const m2 = this.a2 && !this.a2.isNull() ? modOf(this.a2) : null;
      this.cbCand = null;
      if (m2 && /aim\.dll|MessageSDK/i.test(m2.name)) this.cbCand = this.a2;
      else if (m1 && /aim\.dll|MessageSDK/i.test(m1.name)) this.cbCand = this.a1;

      console.log(`\n[${this.t}] [WATCH registerPushCb] this=${this.thisPtr} a1=${this.a1} a2=${this.a2} cbCand=${this.cbCand || 'null'}`);
      this.watchHits = [];
      this.hitSet = new Set();

      if (typeof MemoryAccessMonitor === 'undefined') {
        console.log('  [WARN] MemoryAccessMonitor not available in this Frida build');
        return;
      }
      try {
        MemoryAccessMonitor.enable(range, {
          onAccess: (details) => {
            // record unique write addresses only
            if (details.operation !== 'write') return;
            const addr = details.address;
            const key = addr.toString();
            if (this.hitSet.has(key)) return;
            this.hitSet.add(key);
            if (this.watchHits.length >= WRITE_WATCH_MAX_HITS) return;
            this.watchHits.push(addr);
          }
        });
        this.watchEnabled = true;
      } catch (e) {
        console.log(`  [WARN] MemoryAccessMonitor.enable failed: ${e}`);
      }
    },
    onLeave(retval) {
      if (this.watchEnabled) {
        try { MemoryAccessMonitor.disable(); } catch (_) {}
      }
      if (!this.thisPtr || this.thisPtr.isNull()) return;
      if (!this.watchHits || this.watchHits.length === 0) return;

      const interesting = [];
      for (const addr of this.watchHits) {
        let v = null;
        try { v = addr.readPointer(); } catch (_) { continue; }
        if (!v || v.isNull()) continue;
        const m = modOf(v);
        const modName = m ? m.name : '?';
        const off = addr.sub(this.thisPtr);
        // Prefer matches to cbCand or pointers into aim/MessageSDK
        const score = (this.cbCand && v.equals(this.cbCand)) ? 0 :
          (m && /aim\.dll/i.test(m.name)) ? 1 :
          (m && /MessageSDK/i.test(m.name)) ? 2 :
          9;
        if (score <= 2) {
          interesting.push({ score, off: off.toInt32(), addr, v, modName });
        }
      }

      interesting.sort((a, b) => a.score - b.score);
      if (interesting.length) {
        console.log(`[${ts()}] [WATCH RESULT] probable callback slots written during registerPushCb:`);
        for (const it of interesting.slice(0, 10)) {
          console.log(`  +0x${it.off.toString(16)} @${it.addr} = ${it.v} (${it.modName}) score=${it.score}`);
        }
      } else {
        console.log(`[${ts()}] [WATCH RESULT] writes captured=${this.watchHits.length}, no aim/MessageSDK ptr found`);
      }
    }
  });

  attachWatch(regPushStub, 'stub');
  if (!regPushAddr.equals(regPushStub)) attachWatch(regPushAddr, 'resolved');
} catch (e) {
  console.log(`[WARN] failed to attach registerPushCb runtime watch: ${e}`);
}

// 1) Disasm key functions and collect stores
const targets = [
  { name: 'init', rva: ACCS_RVA.init },
  { name: 'registerPushCb', rva: ACCS_RVA.registerPushCb },
  { name: 'bindApp', rva: ACCS_RVA.bindApp },
  { name: 'registerConnectCb', rva: ACCS_RVA.registerConnectCb },
  // bindUser RVA is unstable across builds; skip to avoid disassembling data.
];

const allStores = [];
for (const t of targets) {
  const addr = libaccs.base.add(t.rva);
  const stores = printDisasmSection(t.name, addr);
  for (const s of stores) {
    allStores.push({ fn: t.name, off: s.off, src: s.src });
  }
}

// 2) Aggregate offsets
const agg = new Map(); // off -> { regs:Set, fns:Set }
for (const s of allStores) {
  const key = s.off;
  if (!agg.has(key)) agg.set(key, { regs: new Set(), fns: new Set() });
  agg.get(key).regs.add(s.src);
  agg.get(key).fns.add(s.fn);
}
console.log(`\n[+] aggregated this-store offsets across all functions:`);
if (agg.size === 0) {
  console.log('    (none detected)');
} else {
  const offs = Array.from(agg.keys()).sort((a, b) => a - b);
  for (const off of offs) {
    const v = agg.get(off);
    console.log(`    +0x${off.toString(16).padStart(3, '0')}  regs={${Array.from(v.regs).join(',')}}  fns={${Array.from(v.fns).join(',')}}`);
  }
}

// 3) Get ACCSClient instance
let client = ptr('0');
try {
  const getClient = new NativeFunction(libaccs.base.add(ACCS_RVA.getClient), 'pointer', []);
  client = getClient();
} catch (e) {
  console.log(`[FATAL] getClient() failed: ${e}`);
  throw e;
}
console.log(`\n[+] ACCSClient instance: ${client}`);
if (client.isNull()) {
  console.log('[FATAL] ACCSClient is NULL');
  throw new Error('ACCSClient is NULL');
}

// 4) Read pointers at offsets and rank candidates
const candidates = [];
for (const off of Array.from(agg.keys()).sort((a, b) => a - b)) {
  const p = readPtrSafe(client, off);
  if (!p || p.isNull()) continue;
  const m = modOf(p);
  const modName = m ? m.name : '?';
  candidates.push({ off, ptr: p, modName });
  console.log(`  +0x${off.toString(16).padStart(3, '0')}  → ${p}  (${modName})`);
}

// 5) Hook verified callback ptrs (priority aim.dll then MessageSDK*)
function modScore(name) {
  const n = (name || '').toLowerCase();
  if (n === 'aim.dll') return 0;
  if (n === 'messagesdkbiz.dll') return 1;
  if (n === 'messagesdkmodel.dll') return 2;
  if (n === 'appbiz.dll') return 3;
  return 9;
}

candidates.sort((a, b) => modScore(a.modName) - modScore(b.modName));

console.log(`\n[+] hooking up to ${MAX_HOOKS} verified callback ptrs (priority: aim.dll first)...`);
let hooked = 0;
const seen = new Set();
for (const c of candidates) {
  if (hooked >= MAX_HOOKS) break;
  const k = c.ptr.toString();
  if (seen.has(k)) continue;
  seen.add(k);
  const label = `CB:${c.modName}+0x${(modOf(c.ptr) ? c.ptr.sub(modOf(c.ptr).base) : ptr('0')).toString(16)} @client+0x${c.off.toString(16)}`;
  if (hookRealCb(c.ptr, label)) {
    console.log(`    [HOOKED] ${label}`);
    hooked++;
  }
}
console.log(`[+] real callback hooks installed: ${hooked}`);

let sendHits = 0;
setInterval(() => {
  console.log(`[stat ${ts()}] sendHits=${sendHits} realHooks=${hooked} aggOffsets=${agg.size}`);
}, 30000);

// Optional: hook sendRequest just to confirm activity (no heavy dump)
try {
  const sendAddr = libaccs.base.add(ACCS_RVA.sendRequest);
  Interceptor.attach(sendAddr, {
    onEnter() { sendHits++; }
  });
} catch (_) {}

/*
 * Qianniu ACCS v3 — Disassembly-based callback finder
 * ====================================================
 * Round 17 实证:盲扫 ACCSClient 内存找到的 callback 都不是入站消息回调
 *   - 全部是 syncsdkbiz / AppBiz 心跳和发送完成通知
 *   - 真正的 inbound callback 没扫到
 *
 * v3 策略:反汇编 libaccs 的注册函数,直接看千牛把 callback 存在哪
 *   1. 反汇编 registerPushCb / bindApp / registerConnectCb / init 的前 60 条指令
 *   2. 扫 `mov [rcx+offset], rdx` 或 `mov [rcx+offset], r8` 模式
 *      - rcx = this 指针 = ACCSClient 实例
 *      - rdx 或 r8 = callback 指针(arg1 或 arg2)
 *   3. 收集所有被写入 ACCSClient 的 offset
 *   4. 从 ACCSClient 实例那些 offset 读出指针
 *   5. 验证指针落在用户模块(aim.dll / MessageSDKBiz.dll 等)代码段
 *   6. Hook 这些已验证的真 callback
 *
 * 关键设计:
 *   - 不用启发式猜,反汇编 = 编译器实际产物的物证
 *   - SAFE_MODE 关闭,但 hook 数量限制 5 个
 *   - 输出反汇编到控制台,我可以人工 review 双重确认
 */

// NOTE: The content below is a legacy duplicated implementation that got appended
// during an earlier edit. Wrap it in an IIFE to avoid top-level identifier
// redefinition errors in Frida.
(() => {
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

const DISASM_INSTRUCTIONS = 60;
const MAX_CALLBACK_HOOKS = 5;

function ts() { return new Date().toISOString().slice(11, 23); }

function getCodeRanges() {
    const out = [];
    for (const name of ['aim.dll', 'libaccs.dll', 'MessageSDKBiz.dll', 'MessageSDKModel.dll',
                         'qnbiz.dll', 'qnmodel.dll', 'AppBiz.dll', 'syncsdkbiz.dll']) {
        const m = Process.findModuleByName(name);
        if (m) out.push({ name: m.name, base: m.base, size: m.size });
    }
    return out;
}

})();

function whichModule(p, codeRanges) {
    if (!p || p.isNull()) return null;
    for (const r of codeRanges) {
        if (p.compare(r.base) >= 0 && p.compare(r.base.add(r.size)) < 0) return r;
    }
    return null;
}

// ===== 反汇编一个函数,提取 mov [rcx+disp], reg 或 lea + 间接 store 模式 =====
function analyzeStores(funcAddr, funcName, maxInstrs) {
    const out = {
        instructions: [],
        stores: [],   // [{ offset, srcReg }]
        warnings: [],
    };
    let p = funcAddr;
    let count = 0;
    while (count < maxInstrs) {
        let insn;
        try { insn = Instruction.parse(p); }
        catch (e) {
            out.warnings.push(`disasm err at +0x${p.sub(funcAddr).toString(16)}: ${e}`);
            break;
        }
        const lineHex = insn.address.toString();
        const mnem = insn.mnemonic;
        const op = insn.opStr;
        out.instructions.push(`${lineHex}: ${mnem.padEnd(6)} ${op}`);

        // Pattern: "mov qword ptr [rcx + 0xXX], rdx"  (or r8, rax, etc.)
        // op string examples:
        //   "qword ptr [rcx + 0x40], rdx"
        //   "qword ptr [rcx], rdx"
        //   "[rcx + 0x40], rdx"
        if (mnem === 'mov' || mnem === 'movq') {
            // src = rdx/r8 (potential callback) — only care about pointer-sized stores
            const m = /\[\s*(rcx|rbx|rdi|rsi)(?:\s*\+\s*(0x[0-9a-fA-F]+|\d+))?\s*\]\s*,\s*(rdx|r8|r9|rax|rcx|rdi|rsi)/.exec(op);
            if (m) {
                const baseReg = m[1];
                const offHex = m[2];
                const srcReg = m[3];
                const off = offHex ? parseInt(offHex.startsWith('0x') ? offHex.slice(2) : offHex, 16) : 0;
                // Heuristic: rcx == this (Microsoft x64 calling convention)
                // rdx == arg1, r8 == arg2, r9 == arg3
                if (baseReg === 'rcx' && (srcReg === 'rdx' || srcReg === 'r8' || srcReg === 'r9')) {
                    out.stores.push({ offset: off, srcReg, insnAddr: lineHex });
                }
            }
        }
        // Pattern: lea rcx, [this + N] then call helper with rcx
        // For now, just collect mov stores

        // Stop conditions
        if (mnem === 'ret' || mnem === 'retn' || (mnem === 'jmp' && !op.includes('+0x'))) {
            // Function ends or hard jump out
            break;
        }
        try { p = insn.next; }
        catch (e) { break; }
        count++;
    }
    return out;
}

// ===== Main =====
// NOTE: The block below is a legacy/duplicate implementation that can
// cause "invalid redefinition of lexical identifier" in Frida when loaded
// together with the newer implementation above. Keep it disabled.
if (false) {
console.log('======================================================');
console.log(' Qianniu ACCS v3 — Disasm-based callback finder');
console.log(`  pid=${Process.id}  Frida=${Frida.version}`);
console.log('======================================================');

const libaccs = Process.findModuleByName('libaccs.dll');
if (!libaccs) {
    console.log('[FATAL] libaccs.dll not loaded');
} else {
    console.log(`[+] libaccs.dll @ ${libaccs.base}`);
    const codeRanges = getCodeRanges();
    console.log(`[+] tracking ${codeRanges.length} code modules\n`);

    // ===== 反汇编 4 个候选注册函数 =====
    const targetFns = [
        ['init', ACCS_RVA.init],
        ['registerPushCb', ACCS_RVA.registerPushCb],
        ['bindApp', ACCS_RVA.bindApp],
        ['registerConnectCb', ACCS_RVA.registerConnectCb],
        ['bindUser', ACCS_RVA.bindUser],
    ];
    const allStores = new Map();  // offset -> [{src, fn, insnAddr}]

    for (const [name, rva] of targetFns) {
        const addr = libaccs.base.add(rva);
        console.log(`\n--- ${name} @ ${addr} (RVA 0x${rva.toString(16)}) ---`);
        const ana = analyzeStores(addr, name, DISASM_INSTRUCTIONS);
        // 只打印前 25 条 + 所有 store 模式行
        const importantLines = new Set();
        for (const s of ana.stores) importantLines.add(s.insnAddr);
        for (let i = 0; i < Math.min(25, ana.instructions.length); i++) {
            const line = ana.instructions[i];
            const isStore = Array.from(importantLines).some(a => line.startsWith(a));
            const marker = isStore ? '★' : ' ';
            console.log(`  ${marker} ${line}`);
        }
        if (ana.instructions.length > 25) {
            console.log(`    ... (+${ana.instructions.length - 25} more)`);
        }
        if (ana.warnings.length > 0) {
            console.log(`  [warn] ${ana.warnings.join('; ')}`);
        }
        if (ana.stores.length === 0) {
            console.log(`  [no this-store patterns found]`);
        } else {
            console.log(`  [${ana.stores.length} this-store(s) detected]:`);
            for (const s of ana.stores) {
                console.log(`    [rcx+0x${s.offset.toString(16)}] = ${s.srcReg}  (insn @${s.insnAddr})`);
                if (!allStores.has(s.offset)) allStores.set(s.offset, []);
                allStores.get(s.offset).push({ src: s.srcReg, fn: name, insnAddr: s.insnAddr });
            }
        }
    }

    console.log(`\n======================================================`);
    console.log(`[+] aggregated this-store offsets across all functions:`);
    for (const [off, info] of allStores.entries()) {
        const fns = info.map(i => `${i.fn}(${i.src})`).join(', ');
        console.log(`    +0x${off.toString(16).padStart(3,'0')}  ← ${fns}`);
    }

    // ===== 拿 ACCSClient 实例,从每个 store offset 读 callback 候选 =====
    let cbHookCount = 0;
    const seenCbs = new Set();
    try {
        const getClientFn = new NativeFunction(libaccs.base.add(ACCS_RVA.getClient), 'pointer', []);
        const accsClient = getClientFn();
        console.log(`\n[+] ACCSClient instance: ${accsClient}`);

        const candidates = [];
        for (const [off, info] of allStores.entries()) {
            let p;
            try { p = accsClient.add(off).readPointer(); }
            catch (e) { console.log(`  [-] read [client+0x${off.toString(16)}] failed: ${e}`); continue; }
            if (!p || p.isNull()) {
                console.log(`  +0x${off.toString(16).padStart(3,'0')}  → NULL (${info.map(i=>i.fn).join(',')})`);
                continue;
            }
            const owner = whichModule(p, codeRanges);
            if (!owner) {
                console.log(`  +0x${off.toString(16).padStart(3,'0')}  → ${p}  (not in tracked modules)`);
                continue;
            }
            console.log(`  +0x${off.toString(16).padStart(3,'0')}  → ${p}  (${owner.name})  ← ${info.map(i=>i.fn).join(',')}  ★`);
            candidates.push({ off, ptr: p, mod: owner.name, fns: info });
        }

        // 优先级:aim.dll > MessageSDKBiz > MessageSDKModel > 其他
        const score = (m) => {
            if (m === 'aim.dll') return 0;
            if (m === 'MessageSDKBiz.dll') return 1;
            if (m === 'MessageSDKModel.dll') return 2;
            return 9;
        };
        candidates.sort((a, b) => score(a.mod) - score(b.mod));

        console.log(`\n[+] hooking up to ${MAX_CALLBACK_HOOKS} verified callback ptrs (priority: aim.dll first)...`);
        for (const c of candidates) {
            if (cbHookCount >= MAX_CALLBACK_HOOKS) break;
            const k = c.ptr.toString();
            if (seenCbs.has(k)) continue;
            seenCbs.add(k);
            const modBase = Process.findModuleByName(c.mod).base;
            const rva = c.ptr.sub(modBase);
            const tag = `CB:${c.mod}+0x${rva.toString(16)}@client+0x${c.off.toString(16)}`;
            try {
                Interceptor.attach(c.ptr, {
                    onEnter(args) {
                        const t = ts();
                        console.log(`\n[${t}] [REAL-CB ${tag}]`);
                        console.log(`  this=${args[0]} a1=${args[1]} a2=${args[2]} a3=${args[3]}`);
                        for (let ai = 0; ai <= 4; ai++) {
                            const ap = args[ai];
                            if (!ap || ap.isNull()) continue;
                            let probe;
                            try { probe = ap.readByteArray(2048); }
                            catch (e) { continue; }
                            const u8 = new Uint8Array(probe);
                            let ascii = '';
                            for (let i = 0; i < u8.length; i++) {
                                const b = u8[i];
                                ascii += (b >= 0x20 && b < 0x7f) ? String.fromCharCode(b) : '.';
                            }
                            // Only print if there's at least some real content
                            let printable = 0;
                            for (const ch of ascii) {
                                const code = ch.charCodeAt(0);
                                if (code >= 0x20 && code < 0x7f) printable++;
                            }
                            if (printable < 20) continue;
                            console.log(`  a${ai}(${ap}) ${u8.length}B (printable=${printable}):`);
                            // 切多行打印
                            for (let i = 0; i < ascii.length; i += 100) {
                                console.log(`      ${ascii.slice(i, i + 100)}`);
                            }
                        }
                    }
                });
                cbHookCount++;
                console.log(`    [HOOKED] ${tag}`);
            } catch (e) {
                console.log(`    [HOOK FAIL] ${tag}: ${e.message || e}`);
            }
        }
        console.log(`[+] real callback hooks installed: ${cbHookCount}`);
    } catch (e) {
        console.log(`[!] error: ${e}`);
    }

    // ===== 同时保留 sendRequest hook(已经验证的发送侧)=====
    const sendRequest = libaccs.base.add(ACCS_RVA.sendRequest);
    let sendCount = 0;
    Interceptor.attach(sendRequest, {
        onEnter(args) {
            sendCount++;
            const reqPtr = args[1];
            if (!reqPtr || reqPtr.isNull()) return;
            // 简化版只打印 LWP 头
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
    console.log(`[+] hooked sendRequest (light)`);

    setInterval(() => {
        console.log(`[stat ${ts()}] sends=${sendCount}  real-cbs=${cbHookCount}`);
    }, 30000);

    console.log('\n======================================================');
    console.log('[*] Now: have your phone send a message to the shop.');
    console.log('[*] Watch for [REAL-CB CB:aim.dll+0x...] — that\'s the inbound message.');
    console.log('======================================================');
}

} // if(false)
