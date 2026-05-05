// 单次测试: 在 Bit 浏览器 page 里直接 fetch 带图 StreamGenerate, inner[3] 用 SNlM0e (Youki117 方案).
// 如果 Gemini 不返回 error [13] 而是真回答 → 破 CSRF 成功, vision-in 解锁!

import 'dotenv/config';
import fs from 'fs';
import path from 'path';
import { chromium } from 'playwright';

const BIT_API_URL = process.env.BIT_API_URL || 'http://127.0.0.1:54345';
const PROFILE_ID = (process.env.BIT_PROFILE_IDS || '').split(',')[0].trim();

async function bitCall(path, body) {
  const r = await fetch(BIT_API_URL + path, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
  const d = await r.json();
  if (!d.success) throw new Error(`Bit: ${d.msg || JSON.stringify(d)}`);
  return d.data;
}

async function main() {
  console.log('[test] connecting to Bit profile', PROFILE_ID.slice(0, 8));
  const bitData = await bitCall('/browser/open', { id: PROFILE_ID, args: [] });
  const wsEndpoint = bitData.ws || `ws://127.0.0.1:${bitData.debuggingPort}/devtools/browser`;
  const browser = await chromium.connectOverCDP(wsEndpoint);
  const ctx = browser.contexts()[0];
  let page = ctx.pages().find(p => p.url().includes('gemini.google.com'));
  if (!page) page = await ctx.newPage();
  if (!page.url().includes('gemini.google.com/app')) {
    await page.goto('https://gemini.google.com/app', { waitUntil: 'domcontentloaded', timeout: 60000 });
  }
  await page.waitForFunction(() => !!(window.WIZ_global_data && window.WIZ_global_data.SNlM0e), { timeout: 30000 });

  // 加载测试图片 (我们之前造的红色 PNG)
  const imgPath = 'C:\\temp\\vtest-red.png';
  try { fs.mkdirSync(path.dirname(imgPath), { recursive: true }); } catch {}
  // Generate 64x64 red PNG if not exists
  if (!fs.existsSync(imgPath)) {
    const zlib = await import('node:zlib');
    const w = 64, h = 64;
    function chunk(type, data) {
      const len = Buffer.alloc(4); len.writeUInt32BE(data.length, 0);
      const crc = Buffer.alloc(4);
      const crcVal = require_crc32(Buffer.concat([Buffer.from(type), data]));
      crc.writeUInt32BE(crcVal >>> 0, 0);
      return Buffer.concat([len, Buffer.from(type), data, crc]);
    }
    function require_crc32(buf) {
      const table = []; for (let n = 0; n < 256; n++) { let c = n; for (let k = 0; k < 8; k++) c = (c & 1) ? (0xEDB88320 ^ (c >>> 1)) : (c >>> 1); table[n] = c >>> 0; }
      let c = 0xFFFFFFFF; for (const b of buf) c = (table[(c ^ b) & 0xFF] ^ (c >>> 8)) >>> 0; return (c ^ 0xFFFFFFFF) >>> 0;
    }
    const sig = Buffer.from([0x89, 0x50, 0x4E, 0x47, 0x0D, 0x0A, 0x1A, 0x0A]);
    const ihdr = Buffer.alloc(13); ihdr.writeUInt32BE(w, 0); ihdr.writeUInt32BE(h, 4); ihdr[8] = 8; ihdr[9] = 2;
    const raw = []; for (let y = 0; y < h; y++) { raw.push(0); for (let x = 0; x < w; x++) { raw.push(0xFF, 0x00, 0x00); } }
    const idat = zlib.deflateSync(Buffer.from(raw));
    const png = Buffer.concat([sig, chunk('IHDR', ihdr), chunk('IDAT', idat), chunk('IEND', Buffer.alloc(0))]);
    fs.writeFileSync(imgPath, png);
  }
  const imgBuf = fs.readFileSync(imgPath);
  console.log(`[test] test image: ${imgBuf.length} bytes`);

  // Phase 1+2: Upload via push.clients6.google.com (using page.evaluate so cookies work)
  const uploadResult = await page.evaluate(async ({ imgB64, name }) => {
    const bytes = Uint8Array.from(atob(imgB64), c => c.charCodeAt(0));
    // Phase 1
    const init = await fetch('https://push.clients6.google.com/upload/', {
      method: 'POST',
      credentials: 'include',
      headers: {
        'push-id': 'feeds/mcudyrk2a4khkz',
        'x-goog-upload-command': 'start',
        'x-goog-upload-protocol': 'resumable',
        'x-goog-upload-header-content-length': String(bytes.length),
        'x-tenant-id': 'bard-storage',
        'x-client-pctx': 'CgcSBWjK7pYx',
      },
      body: `File name: ${name}`,
    });
    const uploadUrl = init.headers.get('x-goog-upload-url');
    if (!uploadUrl) return { ok: false, phase: 'init', status: init.status, body: (await init.text()).slice(0, 300) };
    // Phase 2
    const up = await fetch(uploadUrl, {
      method: 'POST',
      credentials: 'include',
      headers: {
        'push-id': 'feeds/mcudyrk2a4khkz',
        'x-goog-upload-command': 'upload, finalize',
        'x-goog-upload-offset': '0',
        'x-tenant-id': 'bard-storage',
      },
      body: bytes,
    });
    const token = (await up.text()).trim();
    return { ok: up.ok, status: up.status, token };
  }, { imgB64: imgBuf.toString('base64'), name: 'red.png' });

  console.log('[test] upload result:', uploadResult);
  if (!uploadResult.ok || !uploadResult.token?.startsWith('/contrib_service')) {
    console.error('[test] upload failed, abort');
    process.exit(1);
  }

  // Now the REAL test: send StreamGenerate with attachment + inner[3] = SNlM0e
  const filePath = uploadResult.token;
  console.log('[test] file path:', filePath);

  // Try 3 variants for inner[3] to narrow down what Gemini needs:
  const variants = [
    { name: 'A. inner[3] = null (original broken)', sig: null },
    { name: 'B. inner[3] = SNlM0e (Youki117 claim)', sig: 'SNlM0e' },
    { name: 'C. inner[3] = empty string "" ', sig: '' },
  ];

  for (const variant of variants) {
    console.log(`\n[test] === ${variant.name} ===`);
    const result = await page.evaluate(async ({ filePath, name, sigMode }) => {
      const at = window.WIZ_global_data.SNlM0e;
      const sig = sigMode === 'SNlM0e' ? at : sigMode;
      const inner = [
        ['这张图是什么颜色?', 0, null, [[[filePath, 1, null, 'image/png'], name]], null, null, 0],
        ['zh-CN'],
        ['', '', '', null, null, null, null, null, null, ''],   // empty conv context
        sig,                                                     // ★ THE TEST
        null, null, [1], 1, null, null, 1, 0,
        null, null, null, null, null, [[0]], 0,
        null, null, null, null, null, null, null, null,
        1, null, null, [4],                                      // [30] image tool flag
        null, null, null, null, null, null, null, null, null, null,
      ];
      const body = new URLSearchParams();
      body.set('at', at);
      body.set('f.req', JSON.stringify([null, JSON.stringify(inner)]));
      const resp = await fetch('https://gemini.google.com/_/BardChatUi/data/assistant.lamda.BardFrontendService/StreamGenerate?bl=boq_assistant-bard-web-server&hl=zh-CN&rt=c', {
        method: 'POST', credentials: 'include', body,
      });
      return { status: resp.status, ok: resp.ok, text: (await resp.text()).slice(0, 3000) };
    }, { filePath, name: 'red.png', sigMode: variant.sig });

    console.log('[test] status:', result.status, 'len:', result.text?.length);
    console.log('[test] body head:', result.text.slice(0, 1500));
    const hasError13 = result.text.includes('[13]');
    const hasWrbFr = result.text.includes('wrb.fr');
    const hasContent = /[\u4e00-\u9fa5]/.test(result.text); // 有中文回复
    console.log('[test] analysis: wrb.fr=', hasWrbFr, 'error13=', hasError13, 'has_chinese=', hasContent);
  }

  await browser.close();
  console.log('\n[test] done');
}

main().catch(e => { console.error('[test] fatal:', e); process.exit(1); });
