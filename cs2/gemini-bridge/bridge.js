// gemini-bridge: Bit 浏览器账号池 → OpenAI 兼容 HTTP API
//
// 思路:
//   1. Bit 浏览器已登录好 N 个 Gemini 账号 (profile)
//   2. 通过 Bit API (127.0.0.1:54345) 启动指定 profile, 拿到 CDP ws:// 地址
//   3. Playwright connectOverCDP 附上去, 找/开一个 gemini.google.com/app 页面
//   4. page.evaluate 里用页面自带 fetch 调 Gemini 内部 StreamGenerate 端点
//      → 所有 cookie / 指纹 / Client Hints 由浏览器自动带上
//   5. 把 Gemini 的原始响应解析成 OpenAI chat.completion 格式返回

import 'dotenv/config';
import express from 'express';
import crypto from 'crypto';
import fs from 'fs';
import os from 'os';
import path from 'path';
import { chromium } from 'playwright';

// ============================================================
// 图片输入 (vision-in): OpenWebUI 发来 data URL / http URL, 落成临时文件,
// Playwright 操作 Gemini 网页的"+"按钮 setInputFiles 上传.
// ============================================================

async function downloadImageToFile(imageUrl) {
  let buffer, mime = 'image/png';
  if (imageUrl.startsWith('data:')) {
    const m = imageUrl.match(/^data:([^;]+);base64,(.+)$/);
    if (!m) throw new Error('invalid data URL');
    mime = m[1];
    buffer = Buffer.from(m[2], 'base64');
  } else {
    const r = await fetch(imageUrl);
    if (!r.ok) throw new Error(`fetch image HTTP ${r.status}`);
    mime = r.headers.get('content-type') || 'image/png';
    buffer = Buffer.from(await r.arrayBuffer());
  }
  const ext = (mime.split('/')[1] || 'png').split(';')[0];
  const name = `gemini-bridge-${Date.now()}-${Math.random().toString(36).slice(2, 8)}.${ext}`;
  const p = path.join(os.tmpdir(), name);
  fs.writeFileSync(p, buffer);
  return { path: p, mime, size: buffer.length };
}

// 同源 fetch 上传到 Gemini: Google Resumable Upload 协议 (push.clients6.google.com/upload/)
// Phase 1: init (返 x-goog-upload-url) → Phase 2: upload bytes → 拿到 /contrib_service/ttl_1d/... path
const GEMINI_PUSH_ID = process.env.GEMINI_PUSH_ID || 'feeds/mcudyrk2a4khkz';  // 从抓包固定值, 后续可挖 WIZ_global_data
const GEMINI_CLIENT_PCTX = process.env.GEMINI_CLIENT_PCTX || 'CgcSBWjK7pYx';

async function uploadImageSameOrigin(page, fileName, fileBytes) {
  // 预热: 等页面 network 稳定, 避免刚打开的新 page 里 push.clients6.google.com 首次请求超时.
  // (Playwright 在新 page 的初始阶段, 对外站点的 fetch 偶尔会报 "TypeError: Failed to fetch")
  try { await page.waitForLoadState('networkidle', { timeout: 5000 }); } catch {}
  return await page.evaluate(async ({ fileName, bytesArr, pushId, clientPctx }) => {
    const bytes = new Uint8Array(bytesArr);

    // Phase 1: 初始化 resumable session. 带 2 次重试 (第一次常常 "Failed to fetch", 重试就成)
    let initResp = null;
    let initErr = null;
    for (let attempt = 0; attempt < 3; attempt++) {
      try {
        initResp = await fetch('https://push.clients6.google.com/upload/', {
          method: 'POST',
          headers: {
            'accept': '*/*',
            'content-type': 'application/x-www-form-urlencoded;charset=UTF-8',
            'push-id': pushId,
            'x-client-pctx': clientPctx,
            'x-goog-upload-command': 'start',
            'x-goog-upload-protocol': 'resumable',
            'x-goog-upload-header-content-length': String(bytes.length),
            'x-tenant-id': 'bard-storage',
          },
          body: `File name: ${fileName}`,
          credentials: 'include',
        });
        initErr = null;
        break;
      } catch (e) {
        initErr = String(e.message || e);
        await new Promise(r => setTimeout(r, 500 * (attempt + 1)));
      }
    }
    if (initErr) return { ok: false, phase: 'init', error: initErr };

    if (!initResp.ok) {
      return { ok: false, phase: 'init', status: initResp.status, body: (await initResp.text()).slice(0, 500) };
    }
    const uploadUrl = initResp.headers.get('x-goog-upload-url');
    if (!uploadUrl) {
      const hdrs = {};
      initResp.headers.forEach((v, k) => { hdrs[k] = v; });
      return { ok: false, phase: 'init', status: 200, body: 'no x-goog-upload-url header', headers: hdrs };
    }

    // Phase 2: 上传字节 + finalize (带同样的 push-id + x-client-pctx)
    const uploadResp = await fetch(uploadUrl, {
      method: 'POST',
      headers: {
        'push-id': pushId,
        'x-client-pctx': clientPctx,
        'x-goog-upload-command': 'upload, finalize',
        'x-goog-upload-offset': '0',
        'x-tenant-id': 'bard-storage',
      },
      body: bytes,
      credentials: 'include',
    });

    if (!uploadResp.ok) {
      return { ok: false, phase: 'upload', status: uploadResp.status, body: (await uploadResp.text()).slice(0, 500) };
    }
    const tokenText = await uploadResp.text();
    // 期望格式: /contrib_service/ttl_1d/xxx
    return { ok: true, token: tokenText.trim(), uploadUrl };
  }, { fileName, bytesArr: Array.from(fileBytes), pushId: GEMINI_PUSH_ID, clientPctx: GEMINI_CLIENT_PCTX });
}

// 把 OpenAI image_url 下载 + 同源上传到 Gemini, 返回 [{filePath, fileName, mime}] 给 StreamGenerate 用
async function uploadImagesGetTokens(page, imageUrls) {
  if (!imageUrls || imageUrls.length === 0) return [];
  const tokens = [];
  for (const u of imageUrls) {
    let tmp = null;
    try {
      tmp = await downloadImageToFile(u);
      const bytes = fs.readFileSync(tmp.path);
      const name = path.basename(tmp.path);
      const r = await uploadImageSameOrigin(page, name, bytes);
      if (r.ok && r.token && r.token.startsWith('/contrib_service')) {
        tokens.push({ filePath: r.token, fileName: name, mime: tmp.mime });
        console.log(`[vision] uploaded ${name} → ${r.token.slice(0, 80)}...`);
      } else {
        console.warn(`[vision] upload failed phase=${r.phase || '?'} status=${r.status || '?'} body=${(r.body || '').slice(0, 200)}`);
      }
    } catch (e) {
      console.warn(`[vision] upload exception: ${e.message}`);
    } finally {
      if (tmp) try { fs.unlinkSync(tmp.path); } catch {}
    }
  }
  return tokens;
}

// Vision-in UI 上传: 下载图片到临时文件 → Playwright setInputFiles 到 Gemini 的 <input type=file>
// Gemini 前端 JS 会自动走 Phase1+2 上传并显示缩略图, 之后 fill prompt + click send 时自动生成 BIG_TOKEN,
// 这是目前绕过 CSRF 墙让 vision-in 真跑通的唯一路径.
async function attachImagesToGeminiUI(page, imageUrls) {
  if (!imageUrls || imageUrls.length === 0) return [];
  const tempFiles = [];
  for (const u of imageUrls) {
    try {
      const tmp = await downloadImageToFile(u);
      tempFiles.push(tmp);
    } catch (e) {
      console.warn(`[vision-ui] download failed ${u.slice(0, 80)}: ${e.message}`);
    }
  }
  if (tempFiles.length === 0) return [];

  // 找 Gemini 的 file input (通常隐藏, 被 "+" 按钮触发). setInputFiles 不需要点击就能设.
  try {
    const fileInput = page.locator('input[type="file"]').first();
    await fileInput.waitFor({ state: 'attached', timeout: 5000 });
    await fileInput.setInputFiles(tempFiles.map(t => t.path));
    console.log(`[vision-ui] setInputFiles: ${tempFiles.length} file(s) → ${tempFiles.map(t => path.basename(t.path)).join(', ')}`);
  } catch (e) {
    console.warn(`[vision-ui] setInputFiles failed: ${e.message} — 可能需要先点 "+" 按钮暴露 input`);
    // 兜底: 尝试点 "添加文件/上传" 按钮, 激活 file input
    try {
      await page.locator('button[aria-label*="附件"], button[aria-label*="上传"], button[aria-label*="添加"], button[aria-label*="Attach"], button[aria-label*="Add"]').first().click({ timeout: 3000 });
      await page.waitForTimeout(500);
      const fileInput2 = page.locator('input[type="file"]').first();
      await fileInput2.setInputFiles(tempFiles.map(t => t.path));
      console.log(`[vision-ui] setInputFiles via + click: ${tempFiles.length} file(s)`);
    } catch (e2) {
      console.warn(`[vision-ui] fallback also failed: ${e2.message}`);
      return tempFiles; // 返回 tempFiles 让上层 cleanup
    }
  }

  // 等上传完成: 页面出现缩略图/附件标记. 不同 Gemini 版本选择器不同, 多选择器 OR.
  const uploaded = await page.waitForFunction(() => {
    const sels = [
      '[aria-label*="附件"]', '[aria-label*="上传"]', '[aria-label*="Attachment"]',
      'img[src^="blob:"]', 'img[src^="data:"]',
      '.file-preview', '.attachment-chip', '[class*="attachment"]', '[class*="preview"]',
    ];
    for (const s of sels) if (document.querySelectorAll(s).length > 0) return true;
    return false;
  }, { timeout: 30000 }).catch(() => false);
  if (!uploaded) console.warn(`[vision-ui] upload confirmation not detected in 30s (可能仍在上传, 继续)`);
  else console.log(`[vision-ui] upload confirmed by DOM`);

  return tempFiles;
}

async function cleanupTempFiles(files) {
  for (const f of files) {
    try { fs.unlinkSync(f.path); } catch {}
  }
}

// ============================================================
// 对话 ID 绑定: OpenAI messages[] 无 session 概念, 我们用首条消息哈希当 sessionKey,
// 映射到 Gemini conversation URL. 同 session → 同 Gemini 对话, AI 有原生历史.
// ============================================================
const convMap = new Map(); // sessionKey → { convId, profileId, lastActivity }
const CONV_TTL_MS = 24 * 60 * 60 * 1000; // 24h
let DEBUG_LOG_REQ_COUNT = parseInt(process.env.DEBUG_LOG_REQ_COUNT || '10', 10); // 前 N 次请求打全量 body 结构, 之后静默

// OpenWebUI 在 /v1/chat/completions body 里带 chat_id (同一聊天窗的所有 sub-request 共用).
// 优先用 chat_id → sidebar 只有一个 Gemini conv. 无 chat_id 回退到首条消息哈希 (兼容纯 OpenAI 客户端).
function sessionKey(body) {
  if (!body) return null;
  const cid =
    body.chat_id ||
    body.chatId ||
    body.session_id ||
    body.sessionId ||
    (body.metadata && (body.metadata.chat_id || body.metadata.session_id)) ||
    null;
  if (typeof cid === 'string' && cid.length > 0) {
    return 'owui-' + cid.replace(/[^a-zA-Z0-9_-]/g, '').slice(0, 32);
  }
  const messages = body.messages || [];
  if (messages.length === 0) return null;
  const first = messages[0];
  const c = typeof first.content === 'string' ? first.content : JSON.stringify(first.content || '');
  const raw = `${first.role || 'user'}|${c}`;
  return crypto.createHash('sha256').update(raw).digest('hex').slice(0, 16);
}

// OpenWebUI 会为每条聊天额外发 title/tags/follow-up 请求. 命中短路返回空内容,
// OpenWebUI 会自动回退 (标题用首句截断, tags/follow-up 为空). 避免污染 Gemini 对话上下文.
const OPENWEBUI_META_PATTERNS = [
  { name: 'title',    re: /###\s*Task:[\s\S]{0,200}(generate|create)[\s\S]{0,40}title/i },
  { name: 'title',    re: /generate a concise.{0,60}title/i },
  { name: 'tags',     re: /###\s*Task:[\s\S]{0,200}(generate|classify)[\s\S]{0,40}tags/i },
  { name: 'tags',     re: /generate 1-?3 broad tags/i },
  { name: 'followup', re: /###\s*Task:[\s\S]{0,200}(suggest|generate)[\s\S]{0,40}follow.?up/i },
  { name: 'followup', re: /suggest 3-?5.{0,40}follow.?up questions/i },
  { name: 'autocomplete', re: /###\s*Task:[\s\S]{0,200}autocompletion/i },
];
function detectOpenWebUIMetaTask(text) {
  if (typeof text !== 'string' || text.length < 20) return null;
  for (const p of OPENWEBUI_META_PATTERNS) {
    if (p.re.test(text)) return p.name;
  }
  return null;
}

function sendMetaTaskStub(res, task, model, stream) {
  const content = ''; // 空内容 → OpenWebUI 触发其内置 fallback (标题=首句截断, tags=[], follow-up=[])
  const base = {
    id: `chatcmpl-meta-${task}-${Date.now()}`,
    created: Math.floor(Date.now() / 1000),
    model,
  };
  if (!stream) {
    return res.json({
      ...base,
      object: 'chat.completion',
      choices: [{ index: 0, message: { role: 'assistant', content }, finish_reason: 'stop' }],
      usage: { prompt_tokens: 0, completion_tokens: 0, total_tokens: 0 },
    });
  }
  res.setHeader('Content-Type', 'text/event-stream');
  res.setHeader('Cache-Control', 'no-cache');
  res.setHeader('Connection', 'keep-alive');
  res.write(`data: ${JSON.stringify({ ...base, object: 'chat.completion.chunk', choices: [{ index: 0, delta: { content }, finish_reason: 'stop' }] })}\n\n`);
  res.write('data: [DONE]\n\n');
  res.end();
}

function getConv(key) {
  if (!key) return null;
  const e = convMap.get(key);
  if (!e) return null;
  if (Date.now() - e.lastActivity > CONV_TTL_MS) {
    convMap.delete(key);
    return null;
  }
  return e;
}

function saveConv(key, convId, profileId, extras) {
  if (!key || !convId) return;
  const prev = convMap.get(key) || {};
  convMap.set(key, {
    convId,
    profileId,
    lastActivity: Date.now(),
    cid: extras?.cid ?? prev.cid,
    rid: extras?.rid ?? prev.rid,
    rcid: extras?.rcid ?? prev.rcid,
    contToken: extras?.contToken ?? prev.contToken,
  });
}

// 从 Gemini 响应里抓 cid/rid/rcid, 用于延续对话
function extractConvIds(rawResponseText) {
  if (!rawResponseText) return {};
  const cid = (rawResponseText.match(/\bc_[0-9a-f]{8,}\b/) || [])[0];
  const rid = (rawResponseText.match(/\br_[0-9a-f]{8,}\b/) || [])[0];
  const rcid = (rawResponseText.match(/\brc_[0-9a-f]{8,}\b/) || [])[0];
  return { cid, rid, rcid };
}

function extractConvId(_rawFirstCandidate, rawResponseText) {
  return extractConvIds(rawResponseText).cid || null;
}

const BIT_API_URL = process.env.BIT_API_URL || 'http://127.0.0.1:54345';
const ENV_PROFILE_IDS = (process.env.BIT_PROFILE_IDS || '').split(',').map(s => s.trim()).filter(Boolean);
// PROFILE_IDS 现在是动态: .env 列出的 + admin 后台 store.accounts (有 platform=gemini 的) 合并去重.
// 启动时 + 每 5min 同步一次, admin 增删账号自动反映到池.
const PROFILE_IDS = [...ENV_PROFILE_IDS];
const PORT = parseInt(process.env.BRIDGE_PORT || '8080', 10);
const HEADLESS = String(process.env.HEADLESS).toLowerCase() === 'true';
const DEFAULT_MODEL = process.env.DEFAULT_MODEL || 'gemini-2.5-flash';
const PUBLIC_BASE = (process.env.PUBLIC_BASE || `http://127.0.0.1:${PORT}`).replace(/\/+$/, '');

import { getStore } from './store.js';
import * as storeMod from './store.js';
import { existsSync, readFileSync as __rfs, watch as fsWatch } from 'node:fs';
import { fileURLToPath as __fu } from 'node:url';
import { dirname as __dn, join as __jn } from 'node:path';
const __BRIDGE_DIR = __dn(__fu(import.meta.url));
const __STORE_PATH = __jn(__BRIDGE_DIR, 'bridge-admin.json');

function syncPoolFromStore() {
  // 重新读 store 文件 (不缓存)
  let store;
  try {
    store = JSON.parse(__rfs(__STORE_PATH, 'utf8'));
  } catch { store = getStore(); }
  const fromStore = Object.entries(store.accounts || {})
    .filter(([, m]) => m.platform === 'gemini')
    .map(([id]) => id);
  const merged = Array.from(new Set([...ENV_PROFILE_IDS, ...fromStore]));
  const before = PROFILE_IDS.join(',');
  PROFILE_IDS.length = 0;
  PROFILE_IDS.push(...merged);
  const after = PROFILE_IDS.join(',');
  if (before !== after) console.log(`[pool] sync: ${PROFILE_IDS.length} profile(s) (.env=${ENV_PROFILE_IDS.length}, store=${fromStore.length})`);
}
syncPoolFromStore();
// 双保险: 文件变化即同步 (admin 改账号), 同时定时兜底 30s
if (existsSync(__STORE_PATH)) {
  let _syncTimer;
  fsWatch(__STORE_PATH, () => {
    clearTimeout(_syncTimer);
    _syncTimer = setTimeout(syncPoolFromStore, 200);   // debounce 200ms
  });
}
setInterval(syncPoolFromStore, 30 * 1000).unref?.();

if (PROFILE_IDS.length === 0) {
  console.warn('[WARN] PROFILE 池为空 — 既没 .env BIT_PROFILE_IDS 也没 admin 注册的 platform=gemini 账号.');
  console.warn('       去 https://gemini-bridge.tejiaapi.com/admin 加账号 (platform 选 gemini) 即可.');
}

// ============================================================
// Bit 浏览器 API 客户端
// ============================================================

async function bitCall(path, body) {
  const r = await fetch(`${BIT_API_URL}${path}`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body ?? {}),
  });
  const j = await r.json();
  if (!r.ok || j.success === false) {
    throw new Error(`Bit API ${path} failed: ${JSON.stringify(j)}`);
  }
  return j.data ?? j;
}

// ============================================================
// Profile 实例管理 (每个 profile 保持一个 long-lived Playwright browser 连接)
// ============================================================

/** 形如: { profileId -> { browser, page, busy } } */
const instances = new Map();

// 弹性池参数 (多账号 × 多 slot 架构):
//   BASE: 每个"已开"账号常驻 slot 数 (热备, 不回收)
//   MAX:  每个账号 slot 硬上限 (+ 近 30min 活跃 slot 软 cap = 也是 MAX)
//   IDLE: 单 slot 空闲多久后回收 (仅 slotIdx >= BASE 才参与回收)
// 账号池轮询: pickSlot 挨个看账号, 任一账号"活跃数(busy||近IDLE内用过) < MAX" 就用它, 否则下个账号.
// 全满 → 懒启新账号. 所有列出账号都满 → 排队.
const BASE_SLOTS_PER_PROFILE = Math.max(1, parseInt(process.env.BRIDGE_SLOT_BASE || '2', 10));
const MAX_SLOTS_PER_PROFILE = Math.max(BASE_SLOTS_PER_PROFILE, parseInt(process.env.BRIDGE_SLOT_MAX || '5', 10));
const SLOT_IDLE_MS = Math.max(60_000, parseInt(process.env.BRIDGE_SLOT_IDLE_MIN || '30', 10) * 60 * 1000);

// SNIFF_BODY=true 时才把响应 body 调出来打印 (默认关 — 调用 cdp.send 跟主 fetch 抢
// CDP 通道 + base64 解码长响应有 CPU 开销, 平时不需要).
const SNIFF_BODY = process.env.BRIDGE_SNIFF_BODY === 'true';
async function attachSniffer(cdp, label) {
  const reqStore = new Map();
  cdp.on('Network.requestWillBeSent', e => {
    if (!e.request.url.includes('StreamGenerate') && !e.request.url.includes('GenerateImage')) return;
    reqStore.set(e.requestId, { url: e.request.url, postData: e.request.postData });
    if (SNIFF_BODY) {
      console.log(`\n[SNIFF→REQ ${label}] ${e.request.method} ${e.request.url.slice(0, 180)}`);
      if (e.request.postData) console.log(`[SNIFF→BODY ${label}] ${e.request.postData.slice(0, 2000)}`);
    }
  });
  cdp.on('Network.responseReceived', e => {
    const r = reqStore.get(e.requestId);
    if (!r) return;
    if (SNIFF_BODY) console.log(`[SNIFF→RES ${label}] ${e.response.status} ${e.response.url.slice(0, 120)}`);
  });
  cdp.on('Network.loadingFinished', async e => {
    const r = reqStore.get(e.requestId);
    if (!r) return;
    if (SNIFF_BODY) {
      try {
        const { body, base64Encoded } = await cdp.send('Network.getResponseBody', { requestId: e.requestId });
        const text = base64Encoded ? Buffer.from(body, 'base64').toString('utf8') : body;
        console.log(`[SNIFF→RES-BODY ${label} first 2000]\n${text.slice(0, 2000)}\n[SNIFF→END ${label} requestId=${e.requestId}]\n`);
      } catch (err) {
        console.log(`[SNIFF→RES-BODY ${label} err] ${err.message}`);
      }
    }
    reqStore.delete(e.requestId);
  });
}

async function createSlot(ctx, profileId, slotIdx) {
  const page = await ctx.newPage();
  await page.goto('https://gemini.google.com/app', { waitUntil: 'domcontentloaded', timeout: 60000 });
  await page.waitForFunction(() => !!(window.WIZ_global_data && window.WIZ_global_data.SNlM0e), { timeout: 30000 })
    .catch(() => { throw new Error(`profile ${profileId} slot ${slotIdx}: WIZ_global_data.SNlM0e 未就绪`); });
  const cdp = await ctx.newCDPSession(page);
  await cdp.send('Network.enable');
  page.__bridgeCdp = cdp;
  await attachSniffer(cdp, `${profileId.slice(0, 6)}#${slotIdx}`);
  const slot = { profileId, slotIdx, page, cdp, busy: false, lastUsedAt: Date.now(), closed: false };
  // 用户在 Bit 浏览器外部关闭这个 tab 时, 自动标 closed 让池里别再挑中它
  page.on('close', () => {
    if (!slot.closed) {
      console.warn(`[pool] page externally closed ${profileId.slice(0, 6)}#${slotIdx} — marking slot dead`);
      slot.closed = true;
      for (const [sk, e] of sessionSlotMap) {
        if (e.profileId === profileId && e.slotIdx === slotIdx) sessionSlotMap.delete(sk);
      }
    }
  });
  return slot;
}

// 给已开的 profile 动态加一个 slot (触发: 现有 slot 全 busy, 且未到 MAX)
async function spawnSlot(inst) {
  const slotIdx = inst.slots.length;
  console.log(`[pool] spawn slot ${inst.profileId.slice(0, 6)}#${slotIdx} (current=${inst.slots.length}, max=${MAX_SLOTS_PER_PROFILE})`);
  const slot = await createSlot(inst.ctx, inst.profileId, slotIdx);
  inst.slots.push(slot);
  return slot;
}

// 关 slot: 清 CDP + 关 page + 从 sessionSlotMap 清粘性 + 从 inst.slots 移除
async function closeSlot(inst, slot) {
  if (slot.closed) return;
  slot.closed = true;
  console.log(`[pool] close slot ${inst.profileId.slice(0, 6)}#${slot.slotIdx} (idle ${Math.round((Date.now() - slot.lastUsedAt) / 1000)}s)`);
  for (const [sk, e] of sessionSlotMap) {
    if (e.profileId === inst.profileId && e.slotIdx === slot.slotIdx) sessionSlotMap.delete(sk);
  }
  try { if (slot.cdp) await slot.cdp.detach().catch(() => {}); } catch {}
  try { if (slot.page) await slot.page.close().catch(() => {}); } catch {}
  inst.slots = inst.slots.filter(s => s !== slot);
}

// 当前活跃 slot 数 (busy 或近 IDLE 内用过) —— 这是账号级 cap 判定依据
function activeSlotCount(inst) {
  const now = Date.now();
  return inst.slots.filter(s => !s.closed && (s.busy || (now - s.lastUsedAt) < SLOT_IDLE_MS)).length;
}

const openingPromises = new Map(); // 防并发首次初始化重复开池 (两个请求同时进来, 都看不到 instances.has → 各自开一个池, 资源翻倍)
async function openProfile(profileId) {
  if (instances.has(profileId)) return instances.get(profileId);
  if (openingPromises.has(profileId)) return openingPromises.get(profileId);

  const promise = (async () => {
    return await doOpenProfile(profileId);
  })();
  openingPromises.set(profileId, promise);
  try {
    return await promise;
  } catch (e) {
    // 关键修复: openProfile 失败 (尤其 SNlM0e 拿不到 = 账号被登出) 也要走 monitor.
    // 否则 borrowPageLoose 反复试同一个挂的 profile, 不触发 heal.
    const errType = monitor.classifyError(e);
    monitor.recordError(profileId, errType, e.message, { phase: 'openProfile' });
    Promise.resolve(monitor.triggerHeal(profileId, __healCtx)).catch(() => {});
    throw e;
  } finally {
    openingPromises.delete(profileId);
  }
}

async function doOpenProfile(profileId) {
  console.log(`[bit] opening profile ${profileId} headless=${HEADLESS} base=${BASE_SLOTS_PER_PROFILE} max=${MAX_SLOTS_PER_PROFILE}`);
  const data = await bitCall('/browser/open', {
    id: profileId,
    args: HEADLESS ? ['--headless=new'] : [],
  });
  const wsEndpoint = data.ws || `ws://127.0.0.1:${data.debuggingPort}/devtools/browser`;
  const browser = await chromium.connectOverCDP(wsEndpoint);
  const ctx = browser.contexts()[0] || await browser.newContext();

  // 复用已经存在的 gemini page 作为 slot 0 (Bit 开浏览器时自动打开的)
  const slots = [];
  const existing = ctx.pages().find(p => p.url().includes('gemini.google.com'));
  if (existing) {
    await existing.waitForFunction(() => !!(window.WIZ_global_data && window.WIZ_global_data.SNlM0e), { timeout: 30000 })
      .catch(() => { throw new Error(`profile ${profileId}: WIZ_global_data.SNlM0e 未就绪, 账号可能没登录`); });
    const cdp = await ctx.newCDPSession(existing);
    await cdp.send('Network.enable');
    existing.__bridgeCdp = cdp;
    await attachSniffer(cdp, `${profileId.slice(0, 6)}#0`);
    slots.push({ profileId, slotIdx: 0, page: existing, cdp, busy: false, lastUsedAt: Date.now(), closed: false });
  }
  // 补到 BASE (不是 MAX). 剩下的 slot 等并发压力来了再 spawnSlot.
  const more = [];
  for (let i = slots.length; i < BASE_SLOTS_PER_PROFILE; i++) more.push(createSlot(ctx, profileId, i));
  const built = await Promise.all(more);
  slots.push(...built);

  const inst = { profileId, browser, ctx, slots };
  instances.set(profileId, inst);
  console.log(`[bit] profile ${profileId.slice(0, 8)} ready with ${slots.length} base slots`);

  browser.on('disconnected', () => {
    console.warn(`[bit] profile ${profileId.slice(0, 8)} CDP disconnected, evicting`);
    instances.delete(profileId);
  });

  return inst;
}

// sessionKey → {profileId, slotIdx} 粘性绑定. 同一 OpenWebUI 聊天始终落到同一 page (conv URL 状态保留).
const sessionSlotMap = new Map();
const SESSION_STICKY_TTL_MS = 6 * 60 * 60 * 1000;
function setSessionSlot(sk, slot) {
  if (!sk) return;
  sessionSlotMap.set(sk, { profileId: slot.profileId, slotIdx: slot.slotIdx, at: Date.now() });
}
function getSessionSlot(sk) {
  if (!sk) return null;
  const e = sessionSlotMap.get(sk);
  if (!e) return null;
  if (Date.now() - e.at > SESSION_STICKY_TTL_MS) { sessionSlotMap.delete(sk); return null; }
  const inst = instances.get(e.profileId);
  const slot = inst?.slots?.find(s => s.slotIdx === e.slotIdx && !s.closed);
  if (!slot) { sessionSlotMap.delete(sk); return null; }
  return slot;
}

let rrIdx = 0;
const PICK_MAX_WAIT_MS = 10 * 60 * 1000;

// pickSlot 逻辑 (多账号弹性池):
// 1. sessionK 已有粘性绑定 → 等那个 slot (保持 conv URL 状态)
// 2. 否则轮询已开账号: 活跃数<MAX 时, 找空闲 slot 或 spawn (slots<MAX 就开新 slot)
// 3. 所有已开账号都满 → 懒启下个没开的账号
// 4. 所有账号都满 → 排队等
// 实时检测 slot 的 page 是否被外部关闭 (Bit 浏览器手动关 tab / 浏览器崩溃), 被关立刻标死
function isSlotAlive(slot) {
  if (!slot || slot.closed) return false;
  try {
    if (slot.page && slot.page.isClosed && slot.page.isClosed()) {
      slot.closed = true;
      for (const [sk, e] of sessionSlotMap) {
        if (e.profileId === slot.profileId && e.slotIdx === slot.slotIdx) sessionSlotMap.delete(sk);
      }
      console.warn(`[pool] detected dead page ${slot.profileId.slice(0, 6)}#${slot.slotIdx} — marking closed, will respawn`);
      return false;
    }
  } catch { slot.closed = true; return false; }
  return true;
}

async function pickSlot(sessionK) {
  const t0 = Date.now();

  // 1) sticky
  const sticky = getSessionSlot(sessionK);
  if (sticky && isSlotAlive(sticky)) {
    while (Date.now() - t0 < PICK_MAX_WAIT_MS) {
      if (!sticky.busy && isSlotAlive(sticky)) {
        sticky.busy = true;
        sticky.lastUsedAt = Date.now();
        return sticky;
      }
      if (!isSlotAlive(sticky)) break; // 被 GC / 外部关闭 → 当新 session 处理
      await new Promise(r => setTimeout(r, 100));
    }
    if (isSlotAlive(sticky)) throw new Error(`pickSlot sticky timeout session=${sessionK}`);
  }

  while (Date.now() - t0 < PICK_MAX_WAIT_MS) {
    // 2) 已开账号里找 (按轮询顺序, 活跃数 < MAX 才用)
    for (let p = 0; p < PROFILE_IDS.length; p++) {
      const id = PROFILE_IDS[(rrIdx + p) % PROFILE_IDS.length];
      if (!monitor.isAvailable(id)) continue;       // 跳过 broken / cooling / needs_manual
      const inst = instances.get(id);
      if (!inst) continue;
      if (activeSlotCount(inst) >= MAX_SLOTS_PER_PROFILE) continue;
      // 先找空闲的 slot (同时实时判活, 外部被关的直接标死)
      let slot = inst.slots.find(s => !s.busy && isSlotAlive(s));
      if (!slot) {
        // 所有存活 slot 都 busy 或已全挂 → 新建 (带 ACTIVE 数判断, 死的不占配额)
        const aliveCount = inst.slots.filter(s => isSlotAlive(s)).length;
        if (aliveCount < MAX_SLOTS_PER_PROFILE) {
          try { slot = await spawnSlot(inst); } catch (e) { console.warn(`[pool] spawn failed: ${e.message}`); }
        }
      }
      if (slot && !slot.busy && isSlotAlive(slot)) {
        slot.busy = true;
        slot.lastUsedAt = Date.now();
        rrIdx = (rrIdx + p + 1) % PROFILE_IDS.length;
        if (sessionK) setSessionSlot(sessionK, slot);
        return slot;
      }
    }
    // 3) 已开账号都满 → 懒启下个未开账号
    for (let p = 0; p < PROFILE_IDS.length; p++) {
      const id = PROFILE_IDS[(rrIdx + p) % PROFILE_IDS.length];
      if (!monitor.isAvailable(id)) continue;       // 同上, 跳过被踢账号
      if (instances.has(id)) continue;
      try {
        const inst = await openProfile(id);
        const slot = inst.slots.find(s => !s.busy && !s.closed);
        if (slot) {
          slot.busy = true;
          slot.lastUsedAt = Date.now();
          rrIdx = (rrIdx + p + 1) % PROFILE_IDS.length;
          if (sessionK) setSessionSlot(sessionK, slot);
          return slot;
        }
      } catch (e) {
        console.warn(`[pool] openProfile ${id.slice(0, 8)} failed: ${e.message} — skip to next`);
      }
    }
    // 4) 全满 → 等
    await new Promise(r => setTimeout(r, 200));
  }
  throw new Error(`pickSlot timeout after ${PICK_MAX_WAIT_MS / 1000}s: all ${PROFILE_IDS.length} account(s) saturated`);
}
const pickInstance = pickSlot;

// 文本路径专用 "借页面" (不锁 busy): fetch 之间不会互相干扰 (HTTP 独立), 一个 page 能扛 N 个并发 fetch.
// 返回任意已开账号的任意存活 slot 的 page. 全没开 → 懒启第一个账号.
let rrIdxBorrow = 0;
async function borrowPageLoose(sessionK) {
  // sticky 仍优先 (conv 状态或偶然的 slot 亲和), 但不等 busy
  const sticky = getSessionSlot(sessionK);
  if (sticky && isSlotAlive(sticky)) return sticky;

  for (let p = 0; p < PROFILE_IDS.length; p++) {
    const id = PROFILE_IDS[(rrIdxBorrow + p) % PROFILE_IDS.length];
    if (!monitor.isAvailable(id)) continue;       // 跳过 broken / cooling
    const inst = instances.get(id);
    if (!inst || inst.slots.length === 0) continue;
    // 任意存活 slot 即可 (无论 busy)
    const alive = inst.slots.find(s => isSlotAlive(s));
    if (alive) {
      rrIdxBorrow = (rrIdxBorrow + p + 1) % PROFILE_IDS.length;
      if (sessionK) setSessionSlot(sessionK, alive);
      return alive;
    }
    // 该 profile 下没有任何存活 slot → 尝试补一个 (用户可能把所有 tab 都关了)
    if (inst.slots.filter(s => isSlotAlive(s)).length === 0) {
      try {
        const fresh = await spawnSlot(inst);
        rrIdxBorrow = (rrIdxBorrow + p + 1) % PROFILE_IDS.length;
        if (sessionK) setSessionSlot(sessionK, fresh);
        console.log(`[pool] borrow auto-respawn ${inst.profileId.slice(0, 6)}#${fresh.slotIdx} (all pages were closed)`);
        return fresh;
      } catch (e) { console.warn(`[pool] borrow auto-respawn failed: ${e.message}`); }
    }
  }
  // 没任何已开账号 → 懒启第一个
  for (const id of PROFILE_IDS) {
    if (!monitor.isAvailable(id)) continue;       // 跳过 broken
    try {
      const inst = await openProfile(id);
      const slot = inst.slots[0];
      if (slot) {
        if (sessionK) setSessionSlot(sessionK, slot);
        return slot;
      }
    } catch (e) { console.warn(`[pool] borrow openProfile ${id.slice(0, 8)} failed: ${e.message}`); }
  }
  throw new Error('borrowPageLoose: no profile available (all broken or open failed)');
}

// GC: 每 60s 扫一遍.
//  a) 把已 closed 的 slot 从 inst.slots 剔除 (page.on('close') 只置 flag, 这里真移除)
//  b) 把 slotIdx>=BASE 且空闲>IDLE 的 slot 关掉. BASE 内的 slot 常驻.
//  c) 如果 BASE 内有 slot 死了, 补齐到 BASE
setInterval(async () => {
  const now = Date.now();
  for (const inst of Array.from(instances.values())) {
    // a) 剔除死 slot
    const deadCount = inst.slots.filter(s => s.closed).length;
    if (deadCount > 0) {
      inst.slots = inst.slots.filter(s => !s.closed);
      console.log(`[pool] gc reaped ${deadCount} dead slot(s) from ${inst.profileId.slice(0, 6)}`);
    }
    // b) 关闲置溢出 slot
    for (const slot of inst.slots.slice()) {
      if (slot.busy || slot.closed) continue;
      if (slot.slotIdx < BASE_SLOTS_PER_PROFILE) continue;
      if ((now - slot.lastUsedAt) < SLOT_IDLE_MS) continue;
      await closeSlot(inst, slot).catch(e => console.warn(`[pool] gc close failed: ${e.message}`));
    }
    // c) 补齐 BASE (被外部关掉的情况)
    const aliveCount = inst.slots.filter(s => !s.closed).length;
    if (aliveCount < BASE_SLOTS_PER_PROFILE) {
      const need = BASE_SLOTS_PER_PROFILE - aliveCount;
      console.log(`[pool] gc refilling ${need} base slot(s) for ${inst.profileId.slice(0, 6)} (alive=${aliveCount})`);
      for (let i = 0; i < need; i++) {
        try { await spawnSlot(inst); } catch (e) { console.warn(`[pool] gc refill failed: ${e.message}`); break; }
      }
    }
  }
}, 60 * 1000);

// ============================================================
// 核心: 在 page 上下文里发 Gemini StreamGenerate 请求
// ============================================================

const IMAGE_MODELS = new Set([
  'gemini-2.5-flash-image-preview',
  'gemini-3-pro-image-preview-11-2025',
  'imagen-3',
]);

// 多媒体生成意图检测 (图/视频/音频共享同一 fetch 路径, prompt 语义决定 Gemini 调哪个工具)
const IMAGE_INTENT_RE = /(画[一二三四五六七八九十百千万零〇两几两张幅个件件副].*?图|画.*图|画个|画张|画幅|生成.*图|生成图|做张图|出图|制作图片|创作图|draw (?:a|an|the|some|me)? ?(?:picture|image|photo)|generate (?:an? )?(?:picture|image|photo)|create (?:an? )?(?:picture|image|photo)|make (?:an? )?(?:picture|image|photo)|imagine (?:an? )?(?:picture|image|photo)?)/i;
const VIDEO_INTENT_RE = /(生成.*视频|做个视频|做一个视频|做段视频|制作视频|拍个视频|拍一段|generate (?:an? )?video|make (?:an? )?video|create (?:an? )?video|veo)/i;
const AUDIO_INTENT_RE = /(生成.*音乐|做段音乐|做个音乐|做首歌|作曲|制作音乐|来段音乐|一首歌|generate (?:an? )?(?:song|music|audio)|make (?:an? )?(?:song|music|audio)|compose|lyria)/i;

function detectImageIntent(prompt) { return IMAGE_INTENT_RE.test(prompt); }
function detectVideoIntent(prompt) { return VIDEO_INTENT_RE.test(prompt); }
function detectAudioIntent(prompt) { return AUDIO_INTENT_RE.test(prompt); }
function detectMediaGenIntent(prompt) { return detectImageIntent(prompt) || detectVideoIntent(prompt) || detectAudioIntent(prompt); }

// 图片模式: UI 驱动 Gemini 的"制作图片"工具 + CDP 监听抓响应
async function chatImageViaUI(page, prompt, profileId) {
  // 每次强制回 /app (干净输入状态, 之前 chat 会让 URL 变成 /app/c_xxx 且工具栏不可见)
  await page.goto('https://gemini.google.com/app', { waitUntil: 'domcontentloaded', timeout: 60000 });
  await page.waitForFunction(() => !!(window.WIZ_global_data && window.WIZ_global_data.SNlM0e), { timeout: 30000 });
  // 等主页上的"🖼️ 制作图片"推荐卡出现 (class=card card-zero-state, 直接点它就进入图片模式)
  const imageCard = page.locator('button.card-zero-state[aria-label*="制作图片"]').first();
  await imageCard.waitFor({ state: 'visible', timeout: 20000 });

  // 启动前先把 pending response promise 准备好 (等下一个 StreamGenerate 响应)
  // 池化后, cdp 直接挂在 page 上 (openProfile 里创建 slot 时 page.__bridgeCdp = cdp).
  // 不再通过 instances.get(profileId).cdp 查, 因为 profile 下有多个 slot, 各有各的 cdp.
  const responsePromise = new Promise((resolve, reject) => {
    const cdp = page.__bridgeCdp;
    if (!cdp) return reject(new Error('no CDP session on page'));
    const handler = async (e) => {
      if (!e.response.url.includes('StreamGenerate')) return;
      cdp.off('Network.responseReceived', handler);
      // 响应流有多个 chunk, 要等 loadingFinished
      const finishHandler = async (f) => {
        if (f.requestId !== e.requestId) return;
        cdp.off('Network.loadingFinished', finishHandler);
        try {
          const { body, base64Encoded } = await cdp.send('Network.getResponseBody', { requestId: e.requestId });
          const text = base64Encoded ? Buffer.from(body, 'base64').toString('utf8') : body;
          resolve(text);
        } catch (err) { reject(err); }
      };
      cdp.on('Network.loadingFinished', finishHandler);
      setTimeout(() => reject(new Error('response timeout 90s')), 90000);
    };
    cdp.on('Network.responseReceived', handler);
    setTimeout(() => {
      cdp.off('Network.responseReceived', handler);
      reject(new Error('no StreamGenerate seen in 60s'));
    }, 60000);
  });

  // 1. 直接点主页的 🖼️ 制作图片 推荐卡 (class=card-zero-state), 一步进入图片模式
  await imageCard.click({ timeout: 10000 });

  // 3. 点输入框 (rich-textarea), 输入 prompt
  const input = page.locator('rich-textarea [contenteditable="true"], div[contenteditable="true"][role="textbox"]').first();
  await input.click();
  await input.fill(prompt);

  // 4. 点发送
  await page.locator('button[aria-label="发送"]').first().click({ timeout: 10000 });

  // 5. 等 CDP 捕获的完整响应
  const rawBody = await responsePromise;
  return parseGeminiResponse(rawBody);
}

// ★ 极简文本 fetch: 不开 UI, 不点按钮, 不等水合. 直接在 page 里 evaluate 一个 fetch 到 StreamGenerate.
// Payload 极简 (只有 prompt + lang 2 字段), 不带 cid/rid/rcid/tool_flag/session_uuid → Gemini 不要 CSRF 签名就接受.
// 续聊靠上层 buildPromptFromMessages 把历史打包进 prompt, Gemini 看到的就是"一次性问答".
// 速度: ~100ms overhead + Gemini 本身推理时间. 比 UI 路径快 5-30 倍, 且一个 page 能 HTTP/2 多路复用多个并发 fetch.
// 极简文本 fetch (无附件). 直接委托给统一 chatViaFetch.
async function chatTextViaFetch(page, prompt, model) {
  return await chatViaFetch(page, prompt, { model });
}
async function _OLD_chatTextViaFetch(page, prompt, model) {
  const result = await page.evaluate(async ({ prompt }) => {
    const at = window.WIZ_global_data && window.WIZ_global_data.SNlM0e;
    if (!at) throw new Error('no SNlM0e token (page not initialized)');
    const bl = (window.WIZ_global_data && (window.WIZ_global_data['cfb2h'] || window.WIZ_global_data['Xf5tMb'])) || 'boq_assistant-bard-web-server';
    const sessionUuid = crypto.randomUUID ? crypto.randomUUID() : 'xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx'.replace(/[xy]/g, c => { const r=Math.random()*16|0; return (c==='x'?r:(r&3|8)).toString(16); });
    const inner = [
      [prompt, 0, null, null, null, null, 0],
      ['zh-CN'],
      ['', '', '', null, null, null, null, null, null, ''],
      null, sessionUuid, null, [1], 1, null, null, 1, 0,
      null, null, null, null, null, [[0]], 0,
      null, null, null, null, null, null, null, null,
      1, null, null, null,                                              // [30] null (无工具)
      null, null, null, null, null, null, null, null, null, null,
      null, null, null, null, null, null, null, null,
      null, null, null, null, 0,
    ];
    const body = new URLSearchParams();
    body.set('at', at);
    body.set('f.req', JSON.stringify([null, JSON.stringify(inner)]));
    const url = `https://gemini.google.com/_/BardChatUi/data/assistant.lamda.BardFrontendService/StreamGenerate?bl=${encodeURIComponent(bl)}&hl=zh-CN&rt=c`;
    const resp = await fetch(url, { method: 'POST', credentials: 'include', body });
    return { status: resp.status, ok: resp.ok, text: await resp.text() };
  }, { prompt });
  if (!result.ok) throw new Error(`textFetch HTTP ${result.status}: ${result.text.slice(0, 300)}`);
  if (!result.text || !result.text.includes('wrb.fr')) throw new Error(`textFetch rejected (no wrb.fr): "${result.text.slice(0, 200)}"`);
  return parseGeminiResponse(result.text);
}

// Gemini model hex IDs — 来源: HanaokaYuzu/Gemini-API constants.py (2026-04 验证).
// hex 是 Gemini 服务端的真实模型标识, 通过 header x-goog-ext-525001261-jspb[4] 传.
// 同一 hex + 不同 capacity (1/2/4) = 同一底层模型不同会员档位.
//   basic    capacity=1  免费账号
//   advanced capacity=2  AI Pro 订阅
//   plus     capacity=4  AI Ultra 订阅
const MODEL_HEX = {
  // —— Gemini 3 系列 (官方最新命名, HanaokaYuzu 维护) ——
  'gemini-3-pro':                    '9d8ca3786ebdfbea',
  'gemini-3-flash':                  'fbb127bbb056c959',
  'gemini-3-flash-thinking':         '5bf011840784117a',
  'gemini-3-pro-plus':               'e6fa609c3fa255c0',
  'gemini-3-flash-plus':             '56fdd199312815e2',
  'gemini-3-flash-thinking-plus':    'e051ce1aa80aa576',
  'gemini-3-pro-advanced':           'e6fa609c3fa255c0',
  'gemini-3-flash-advanced':         '56fdd199312815e2',
  'gemini-3-flash-thinking-advanced':'e051ce1aa80aa576',
  // —— 历史别名 (向后兼容: 我们之前用 2.5 系列命名, hex 跟 3-flash-advanced 等是同一份) ——
  'gemini-2.5-flash':                '56fdd199312815e2',  // = gemini-3-flash-advanced
  'gemini-2.5-pro':                  '9d8ca3786ebdfbea',  // = gemini-3-pro
  'gemini-2.5-thinking':             '5bf011840784117a',  // = gemini-3-flash-thinking
  'gemini-2.5-pro-plus':             'e6fa609c3fa255c0',  // = gemini-3-pro-plus
  'gemini-2.5-thinking-plus':        'e051ce1aa80aa576',  // = gemini-3-flash-thinking-plus
  'gemini-advanced':                 'e6fa609c3fa255c0',  // 老 OpenWebUI 命名 → pro-plus
};
function modelHexFor(modelName) {
  if (!modelName) return null;
  const n = modelName.toLowerCase().replace(/-web$|-preview.*$/g, '');
  return MODEL_HEX[n] || MODEL_HEX['gemini-3-flash-advanced'];
}

// ★★★ 统一 chat fetch: 文本 / 画图 / 识图 / 视频 / 音频 都走这一条路径.
// 核心: 完整 69 字段 payload + inner[30]=[4] 工具标志 → Gemini 根据 prompt 语义自动调 Imagen/Veo/Lyria.
// attachments 可选: 有就塞 inner[0][3] 做识图, 无就纯生成.
// 2026-04-23 验证: inner[3] 留 null 即可通过 CSRF, 不需要 BIG_TOKEN.
async function chatViaFetch(page, prompt, { attachments = [], model } = {}) {
  const modelHex = modelHexFor(model);
  const result = await page.evaluate(async ({ prompt, attachments, modelHex }) => {
    const at = window.WIZ_global_data && window.WIZ_global_data.SNlM0e;
    if (!at) throw new Error('no SNlM0e token');
    const bl = (window.WIZ_global_data && (window.WIZ_global_data['cfb2h'] || window.WIZ_global_data['Xf5tMb'])) || 'boq_assistant-bard-web-server';
    const sessionUuid = crypto.randomUUID ? crypto.randomUUID() : Math.random().toString(36).slice(2);
    const attachEntries = (attachments || []).map(a => [[a.filePath, 1, null, a.mime || 'image/jpeg'], a.fileName || 'img.jpg']);
    // HanaokaYuzu 完整 69 字段结构, 关键索引: [30]=[4] 工具, [41]=[1], [61]=[], [68]=2
    const inner = new Array(69).fill(null);
    inner[0] = [prompt, 0, null, attachEntries.length > 0 ? attachEntries : null, null, null, 0];
    inner[1] = ['zh-CN'];
    inner[2] = ['', '', '', null, null, null, null, null, null, ''];
    inner[3] = null;                // CSRF 签名位, null 即可
    inner[4] = sessionUuid;
    inner[6] = [1];
    inner[10] = 1;
    inner[11] = 0;
    inner[17] = [[0]];
    inner[18] = 0;
    inner[27] = 1;
    inner[30] = [4];                // 工具启用 (图/视频/音频都吃这个)
    inner[41] = [1];
    inner[59] = sessionUuid;
    inner[61] = [];
    inner[68] = 2;

    const body = new URLSearchParams();
    body.set('at', at);
    body.set('f.req', JSON.stringify([null, JSON.stringify(inner)]));
    const url = `https://gemini.google.com/_/BardChatUi/data/assistant.lamda.BardFrontendService/StreamGenerate?bl=${encodeURIComponent(bl)}&hl=zh-CN&rt=c`;
    const headers = {};
    if (modelHex) {
      // Model selection header: x-goog-ext-525001261-jspb 第 4 位是模型 hex ID
      headers['x-goog-ext-525001261-jspb'] = JSON.stringify([1, null, null, null, modelHex, null, null, 0, [4], null, null, 2, null, null, 1, 1]);
    }
    headers['x-goog-ext-525005358-jspb'] = `["${sessionUuid}",1]`;
    const resp = await fetch(url, { method: 'POST', credentials: 'include', body, headers });
    return { status: resp.status, ok: resp.ok, text: await resp.text() };
  }, { prompt, attachments, modelHex });
  if (!result.ok) throw new Error(`chatFetch HTTP ${result.status}: ${result.text.slice(0, 300)}`);
  if (!result.text || !result.text.includes('wrb.fr')) throw new Error(`chatFetch rejected (no wrb.fr): "${result.text.slice(0, 200)}"`);
  if (result.text.includes('[13]') && !result.text.includes('rc_')) {
    throw new Error(`chatFetch error [13]: ${result.text.slice(0, 300)}`);
  }
  return parseGeminiResponse(result.text);
}

// 保留旧名兼容 (chat handler 里用)
const chatWithAttachmentsViaFetch = (page, prompt, attachments) => chatViaFetch(page, prompt, { attachments });

// ★ 真流式: page.evaluate 里 ReadableStream.getReader() 边读边回调.
// Gemini 每 chunk 含的是 *累积* 全文 (不是 incremental), 所以在 Node 侧 parse 当前 buffer
// 与 lastEmittedText 对比, 只 emit 增量 delta. 仅用于纯文本路径; 图/视频/vision 路径
// 仍走非流式 chatViaFetch (它们要做后续 UI/poll 处理, 不能边发边走).
async function streamingChatViaFetch(page, prompt, { model, onStart, onDelta }) {
  const modelHex = modelHexFor(model);
  const cbName = `__bridgeStream_${Date.now()}_${Math.floor(Math.random() * 1e9).toString(36)}`;

  let lastEmittedText = '';
  let lastResult = null;
  let started = false;
  await page.exposeFunction(cbName, async (currentBuffer) => {
    // 第一次拿到含 wrb.fr 的 buffer (通常是占位块, 8 秒沉默前就到) → 立即触发 onStart,
    // 让上层开 SSE 头 + 发空 chunk 让客户端 UI 进入"接收中"状态.
    if (!started && currentBuffer && currentBuffer.includes('wrb.fr')) {
      started = true;
      if (onStart) try { onStart(); } catch {}
    }
    if (!currentBuffer || !currentBuffer.includes('wrb.fr')) return;
    try {
      const partial = parseGeminiResponse(currentBuffer);
      if (!partial) return;
      lastResult = partial;
      const newText = partial.text || '';
      if (newText.length > lastEmittedText.length) {
        const delta = newText.slice(lastEmittedText.length);
        lastEmittedText = newText;
        if (onDelta) {
          // ★ await: onDelta 现在是 async (块间 sleep), 不 await 多个 chunk 会同瞬间发完, sleep 失效
          try { await onDelta(delta); } catch { /* 客户端断开 */ }
        }
      }
    } catch { /* parse 失败 = 这块不完整, 等下一块累计 */ }
  });

  try {
    const result = await page.evaluate(async ({ prompt, modelHex, cbName }) => {
      const at = window.WIZ_global_data && window.WIZ_global_data.SNlM0e;
      if (!at) throw new Error('no SNlM0e token');
      const bl = (window.WIZ_global_data && (window.WIZ_global_data['cfb2h'] || window.WIZ_global_data['Xf5tMb'])) || 'boq_assistant-bard-web-server';
      const sessionUuid = crypto.randomUUID ? crypto.randomUUID() : Math.random().toString(36).slice(2);
      const inner = new Array(69).fill(null);
      inner[0] = [prompt, 0, null, null, null, null, 0];
      inner[1] = ['zh-CN'];
      inner[2] = ['', '', '', null, null, null, null, null, null, ''];
      inner[3] = null;
      inner[4] = sessionUuid;
      inner[6] = [1];
      inner[10] = 1;
      inner[11] = 0;
      inner[17] = [[0]];
      inner[18] = 0;
      inner[27] = 1;
      inner[30] = [4];
      inner[41] = [1];
      inner[59] = sessionUuid;
      inner[61] = [];
      inner[68] = 2;

      const body = new URLSearchParams();
      body.set('at', at);
      body.set('f.req', JSON.stringify([null, JSON.stringify(inner)]));
      const url = `https://gemini.google.com/_/BardChatUi/data/assistant.lamda.BardFrontendService/StreamGenerate?bl=${encodeURIComponent(bl)}&hl=zh-CN&rt=c`;
      const headers = {};
      if (modelHex) {
        headers['x-goog-ext-525001261-jspb'] = JSON.stringify([1, null, null, null, modelHex, null, null, 0, [4], null, null, 2, null, null, 1, 1]);
      }
      headers['x-goog-ext-525005358-jspb'] = `["${sessionUuid}",1]`;

      const resp = await fetch(url, { method: 'POST', credentials: 'include', body, headers });
      if (!resp.ok) {
        const errText = await resp.text();
        return { ok: false, status: resp.status, text: errText };
      }
      // ★ 真流式: ReadableStream 增量读
      const reader = resp.body.getReader();
      const decoder = new TextDecoder();
      let buffer = '';
      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        try { await window[cbName](buffer); } catch { /* expose 异常吞掉, 不打断流 */ }
      }
      return { ok: true, status: resp.status, text: buffer };
    }, { prompt, modelHex, cbName });

    if (!result.ok) throw new Error(`chatStreamFetch HTTP ${result.status}: ${result.text.slice(0, 300)}`);
    if (!result.text || !result.text.includes('wrb.fr')) {
      throw new Error(`chatStreamFetch rejected (no wrb.fr): "${result.text.slice(0, 200)}"`);
    }
    if (result.text.includes('[13]') && !result.text.includes('rc_')) {
      throw new Error(`chatStreamFetch error [13]: ${result.text.slice(0, 300)}`);
    }
    // 终态 parse: 最后一次 callback 算出的 lastResult, 否则 fallback parse 完整 buffer
    return lastResult || parseGeminiResponse(result.text);
  } finally {
    // Playwright 没 unexpose. 用唯一名避免冲突 (每次请求泄一个 binding handle ~几百字节,
    // GC 回收看 Playwright 内部, 长期可定期回收 slot).
  }
}

// 带工具声明的 fetch payload: 在 payload 里塞 [4] (图片生成工具可用),
// 让 Gemini 后端模型自己决定是否调用 (和 OpenAI function calling 一样).
// 结构参考抓包 curl, 但去掉了 1700 字符的签名 token 看 Gemini 是否接受.
async function chatWithToolsViaFetch(page, prompt, model) {
  const result = await page.evaluate(async ({ prompt, model }) => {
    const at = window.WIZ_global_data && window.WIZ_global_data.SNlM0e;
    if (!at) throw new Error('no SNlM0e token');

    // 复刻抓包里的 payload 结构, 关键是在后面位置塞 [4] 声明图片生成工具
    const inner = [
      [prompt, 0, null, null, null, null, 0],         // [0] prompt + flags
      ["zh-CN"],                                        // [1] lang
      ["", "", "", null, null, null, null, null, null, ""], // [2] context (空)
      null,                                             // [3] signed token (试空)
      null,                                             // [4] conversation UUID (null = 新对话)
      null,                                             // [5]
      [0],                                              // [6]
      1, null, null, 1, 0,                             // [7..11]
      null, null, null, null, null,                    // [12..16]
      [[0]],                                            // [17]
      0, null, null, null, null, null, null, null, null, // [18..26]
      1, null, null,                                    // [27..29]
      [4],                                              // [30] ← 关键!!! 声明图片生成工具可用
      null, null, null, null, null, null, null, null, null, null, // [31..40]
      [1], null, null, null, null, null, null, null,   // [41..48]
      14,                                               // [49]
      null, null, null, 0                               // [50..53]
    ];
    const outer = [null, JSON.stringify(inner)];
    const formData = new URLSearchParams();
    formData.set('at', at);
    formData.set('f.req', JSON.stringify(outer));

    const endpoint = 'https://gemini.google.com/_/BardChatUi/data/assistant.lamda.BardFrontendService/StreamGenerate?bl=boq_assistant-bard-web-server&hl=zh-CN&rt=c';
    const resp = await fetch(endpoint, { method: 'POST', body: formData, credentials: 'include' });
    if (!resp.ok) return { ok: false, status: resp.status, body: (await resp.text()).slice(0, 500) };
    return { ok: true, text: await resp.text() };
  }, { prompt, model });

  if (!result.ok) throw new Error(`tools fetch HTTP ${result.status}: ${result.body}`);
  return parseGeminiResponse(result.text);
}

// 新对话 via UI: 到 /app 空白页, 填输入框, 点发送, 等 URL 跳到 /app/c_xxx, 抓响应
// 这样创建的 conv 是"真 UI 对话", 之后导航回来能看到历史
async function chatNewConvViaUI(page, prompt, profileId, imageUrls) {
  // 池化后, cdp 直接挂在 page 上 (openProfile 里创建 slot 时 page.__bridgeCdp = cdp).
  // 不再通过 instances.get(profileId).cdp 查, 因为 profile 下有多个 slot, 各有各的 cdp.
  const responsePromise = new Promise((resolve, reject) => {
    const cdp = page.__bridgeCdp;
    if (!cdp) return reject(new Error('no CDP session on page'));
    const handler = async (e) => {
      if (!e.response.url.includes('StreamGenerate')) return;
      cdp.off('Network.responseReceived', handler);
      const finishHandler = async (f) => {
        if (f.requestId !== e.requestId) return;
        cdp.off('Network.loadingFinished', finishHandler);
        try {
          const { body, base64Encoded } = await cdp.send('Network.getResponseBody', { requestId: e.requestId });
          resolve(base64Encoded ? Buffer.from(body, 'base64').toString('utf8') : body);
        } catch (err) { reject(err); }
      };
      cdp.on('Network.loadingFinished', finishHandler);
      setTimeout(() => reject(new Error('response body timeout')), 90000);
    };
    cdp.on('Network.responseReceived', handler);
    setTimeout(() => {
      cdp.off('Network.responseReceived', handler);
      reject(new Error('no StreamGenerate in 60s'));
    }, 60000);
  });

  await page.goto('https://gemini.google.com/app', { waitUntil: 'domcontentloaded', timeout: 60000 });
  await page.waitForFunction(() => !!(window.WIZ_global_data && window.WIZ_global_data.SNlM0e), { timeout: 30000 });

  const input = page.locator('rich-textarea [contenteditable="true"], div[contenteditable="true"][role="textbox"]').first();
  await input.waitFor({ state: 'visible', timeout: 20000 });

  // 先上传图片 (如果有), 再填文字
  let tempFiles = [];
  if (imageUrls && imageUrls.length > 0) {
    tempFiles = await attachImagesToGeminiUI(page, imageUrls);
  }

  await input.click();
  await input.fill(prompt);
  await page.locator('button[aria-label="发送"]').first().click({ timeout: 10000 });

  const rawBody = await responsePromise;
  await cleanupTempFiles(tempFiles);
  const urlConvId = (page.url().match(/\/app\/([a-f0-9]+)/) || [])[1];
  const parsed = parseGeminiResponse(rawBody);
  const ids = extractConvIds(rawBody);
  return { ...parsed, convId: urlConvId || extractConvId(null, rawBody), cid: ids.cid, rid: ids.rid, rcid: ids.rcid };
}

// 纯 fetch 新对话, 基于抓包的完整 payload 复刻 (80 字段, 关键 inner[30]=[4] 工具标志)
async function chatNewConvViaFetch(page, prompt, attachments) {
  return await page.evaluate(async ({ prompt, attachments }) => {
    const at = window.WIZ_global_data && window.WIZ_global_data.SNlM0e;
    if (!at) throw new Error('no SNlM0e token');
    const attachEntries = (attachments || []).map(a =>
      [[a.filePath, 1, null, a.mime || 'image/jpeg'], a.fileName || 'img.jpg']
    );

    // 生成 UUID v4-like 字符串 (给 inner[4] 用)
    const uuid4 = () => 'xxxxxxxxxxxx4xxxyxxxxxxxxxxxxxxx'.replace(/[xy]/g, c => {
      const r = Math.random() * 16 | 0;
      return (c === 'x' ? r : (r & 0x3 | 0x8)).toString(16);
    });
    const sessionUuid = 'SESSION-' + uuid4().toUpperCase();

    // 复刻抓包 payload, 80 字段长度. 关键位置填正确值, 其他 null.
    const inner = [
      [prompt, 0, null, attachEntries.length > 0 ? attachEntries : null, null, null, 0],  // [0]
      ['zh-CN'],                                                                            // [1]
      ['', '', '', null, null, null, null, null, null, ''],                                 // [2] conv refs (新对话全空)
      null,                                                                                  // [3] big signed token (试 null)
      uuid4(),                                                                                // [4] request UUID
      null,                                                                                   // [5]
      [1],                                                                                   // [6]
      1, null, null, 1, 0,                                                                   // [7..11]
      null, null, null, null, null,                                                          // [12..16]
      [[0]],                                                                                  // [17]
      0, null, null, null, null, null, null, null, null,                                    // [18..26]
      1, null, null,                                                                          // [27..29]
      [4],                                                                                   // [30] ★ 工具标志 (multi-modal)
      null, null, null, null, null, null, null, null, null, null,                          // [31..40]
      [1],                                                                                   // [41]
      null, null, null, null, null, null, null, null, null, null, null,                    // [42..52]
      0,                                                                                     // [53]
      null, null, null, null, null,                                                          // [54..58]
      sessionUuid,                                                                           // [59] session UUID
      null, [], null, null, null, null, null,                                               // [60..66]
      0, 2,                                                                                  // [67..68]
      null, null, null, null, null, null, null, null, null, null,                          // [69..78]
      1,                                                                                     // [79]
    ];
    const outer = [null, JSON.stringify(inner)];
    const formData = new URLSearchParams();
    formData.set('at', at);
    formData.set('f.req', JSON.stringify(outer));
    const endpoint = 'https://gemini.google.com/_/BardChatUi/data/assistant.lamda.BardFrontendService/StreamGenerate?bl=boq_assistant-bard-web-server&hl=zh-CN&rt=c';
    const resp = await fetch(endpoint, {
      method: 'POST',
      body: formData,
      credentials: 'include',
      headers: {
        'x-goog-ext-525001261-jspb': '[1,null,null,null,null,null,null,0,[4],null,null,2,null,null,1]',
        'x-goog-ext-525005358-jspb': `["${sessionUuid}",1]`,
      },
    });
    const bodyText = await resp.text();
    return { ok: resp.ok, status: resp.status, text: bodyText, bodyLen: bodyText.length };
  }, { prompt, attachments });
}

// ★ 纯 fetch 延续对话: 在 page.evaluate 里直接发 StreamGenerate, 带 cid/rid/rcid.
// 比 UI 自动化快 5x + 稳定. 不依赖 DOM 选择器.
async function chatContinueViaFetch(page, convInfo, prompt, imageAttachments) {
  // imageAttachments 格式: [{ filePath: "/contrib_service/ttl_1d/...", fileName: "x.jpg", mime: "image/jpeg" }]
  return await page.evaluate(async ({ prompt, convInfo, attachments }) => {
    const at = window.WIZ_global_data && window.WIZ_global_data.SNlM0e;
    if (!at) throw new Error('no SNlM0e token');

    // Build inner[0] with attachments if any
    const attachEntries = (attachments || []).map(a =>
      [[a.filePath, 1, null, a.mime || 'image/jpeg'], a.fileName || 'img.jpg']
    );
    const innerFirst = [
      prompt,
      0,
      null,
      attachEntries.length > 0 ? attachEntries : null,
      null, null, 0
    ];

    // inner[2] 延续字段
    const convContext = [
      convInfo.cid || '',
      convInfo.rid || '',
      convInfo.rcid || '',
      null, null, null, null, null, null,
      convInfo.contToken || ''
    ];

    const inner = [
      innerFirst,          // [0] prompt + attachments
      ['zh-CN'],           // [1] lang
      convContext,         // [2] 延续上下文 (cid/rid/rcid/contToken)
    ];
    const outer = [null, JSON.stringify(inner)];
    const formData = new URLSearchParams();
    formData.set('at', at);
    formData.set('f.req', JSON.stringify(outer));

    const endpoint = 'https://gemini.google.com/_/BardChatUi/data/assistant.lamda.BardFrontendService/StreamGenerate?bl=boq_assistant-bard-web-server&hl=zh-CN&rt=c';
    const resp = await fetch(endpoint, { method: 'POST', body: formData, credentials: 'include' });
    if (!resp.ok) return { ok: false, status: resp.status, body: (await resp.text()).slice(0, 500) };
    return { ok: true, text: await resp.text() };
  }, { prompt, convInfo, attachments: imageAttachments || [] });
}

// 在已有 Gemini 对话里继续发言: 导航到 /app/<convId>, 填输入框, 点发送, CDP 抓响应
async function chatInExistingConv(page, convId, prompt, profileId, imageUrls) {
  // 池化后, cdp 直接挂在 page 上 (openProfile 里创建 slot 时 page.__bridgeCdp = cdp).
  // 不再通过 instances.get(profileId).cdp 查, 因为 profile 下有多个 slot, 各有各的 cdp.
  const responsePromise = new Promise((resolve, reject) => {
    const cdp = page.__bridgeCdp;
    if (!cdp) return reject(new Error('no CDP session on page'));
    const handler = async (e) => {
      if (!e.response.url.includes('StreamGenerate')) return;
      cdp.off('Network.responseReceived', handler);
      const finishHandler = async (f) => {
        if (f.requestId !== e.requestId) return;
        cdp.off('Network.loadingFinished', finishHandler);
        try {
          const { body, base64Encoded } = await cdp.send('Network.getResponseBody', { requestId: e.requestId });
          resolve(base64Encoded ? Buffer.from(body, 'base64').toString('utf8') : body);
        } catch (err) { reject(err); }
      };
      cdp.on('Network.loadingFinished', finishHandler);
      setTimeout(() => reject(new Error('response body timeout')), 90000);
    };
    cdp.on('Network.responseReceived', handler);
    setTimeout(() => {
      cdp.off('Network.responseReceived', handler);
      reject(new Error('no StreamGenerate in 60s'));
    }, 60000);
  });

  // ★ 关键: 如果 page 已经停在 /app/<convId> (通常是上一轮刚发完, Angular 状态新鲜), 直接 fill+click.
  // Angular 内部的 conv state 还在内存里, Gemini JS 发 StreamGenerate 时会正确带 cid/rid → 同一个 conv.
  // 只在 URL 不对时才 goto, 避免丢失状态.
  const cleanConvId = convId.replace(/^c_/, ''); // URL 是不带 c_ 前缀的 hex
  const curUrl = page.url();
  const onRightPage = curUrl.includes(`/app/${cleanConvId}`);
  if (onRightPage) {
    console.log(`[ui-continue] already on /app/${cleanConvId}, skipping goto (Angular state fresh)`);
  } else {
    console.log(`[ui-continue] navigating to /app/${cleanConvId} (was at ${curUrl})`);
    await page.goto(`https://gemini.google.com/app/${cleanConvId}`, { waitUntil: 'domcontentloaded', timeout: 60000 });
    await page.waitForFunction(() => !!(window.WIZ_global_data && window.WIZ_global_data.SNlM0e), { timeout: 30000 });

    // URL 重定向校验 (conv 过期时 Gemini 退回 /app)
    const afterUrl = page.url();
    if (!afterUrl.includes(`/app/${cleanConvId}`)) {
      throw new Error(`conv ${cleanConvId} stale: URL redirected to ${afterUrl}`);
    }

    // 等历史渲染 (新 page 场景下 Angular 需要时间水合)
    const hydrated = await page.waitForFunction(() => {
      const sels = [
        '.conversation-container',
        '.user-query-bubble-with-background',
        '.response-container',
        'user-query-content',
        'message-content',
        'model-response',
        '[data-test-id="conversation-turn"]',
      ];
      for (const s of sels) if (document.querySelectorAll(s).length > 0) return true;
      return (document.body?.innerText || '').length > 800;
    }, { timeout: 15000 }).catch(() => false);
    if (!hydrated) {
      console.warn(`[ui-continue] conv ${cleanConvId} history not rendered in 15s, extra 3s wait`);
      await page.waitForTimeout(3000);
    }
  }

  const input = page.locator('rich-textarea [contenteditable="true"], div[contenteditable="true"][role="textbox"]').first();
  await input.waitFor({ state: 'visible', timeout: 20000 });

  // 上传图片 (如果有)
  let tempFiles = [];
  if (imageUrls && imageUrls.length > 0) {
    tempFiles = await attachImagesToGeminiUI(page, imageUrls);
  }

  await input.click();
  await input.fill(prompt);
  await page.locator('button[aria-label="发送"]').first().click({ timeout: 10000 });

  const rawBody = await responsePromise;
  await cleanupTempFiles(tempFiles);
  return parseGeminiResponse(rawBody);
}

async function chatViaPage(page, messagesOrPrompt, model, profileId, sessionK, opts = {}) {
  // 兼容旧签名: 传 string 当单条 prompt
  // opts.onDelta(deltaText): 提供则纯文本路径走真流式 (其他路径忽略, vision/image/video 仍非流式)
  const messages = Array.isArray(messagesOrPrompt) ? messagesOrPrompt : [{ role: 'user', content: String(messagesOrPrompt) }];
  const lastMsg = messages[messages.length - 1];
  const lastParsed = extractTextAndImages(lastMsg.content);
  const lastContent = lastParsed.text;
  const imageUrls = lastParsed.imageUrls;

  const isImageIntent = IMAGE_MODELS.has(model) || detectImageIntent(lastContent);
  const existing = sessionK ? getConv(sessionK) : null;

  // Vision-in: 带图输入 → 上传 + chatWithAttachmentsViaFetch (2026-04-23 突破: 不需要 BIG_TOKEN!).
  if (imageUrls && imageUrls.length > 0) {
    console.log(`[chat] vision-in: uploading ${imageUrls.length} image(s)...`);
    const attachments = await uploadImagesGetTokens(page, imageUrls);
    if (attachments.length === 0) {
      console.warn(`[chat] vision upload all failed, falling back to text-only`);
    } else {
      console.log(`[chat] → vision fetch with ${attachments.length} attachment(s), prompt=${lastContent.slice(0, 40)}`);
      try {
        const fullPrompt = buildPromptFromMessages(messages);
        return await chatWithAttachmentsViaFetch(page, fullPrompt, attachments);
      } catch (e) {
        console.warn(`[chat] vision fetch failed: ${e.message} → 降级纯文本`);
      }
    }
  }

  // ★ 视频 / 音频意图 优先于画图模型检测 (用户可能选了 image-preview 模型但 prompt 说"视频")
  const isVideoIntent = detectVideoIntent(lastContent);
  const isAudioIntent = detectAudioIntent(lastContent);

  // ★ 画图意图 → UI 路径 (chatImageViaUI 实测稳)
  if (!isVideoIntent && !isAudioIntent && isImageIntent && imageUrls.length === 0) {
    console.log(`[chat] → image path UI (model=${model}, lastText=${lastContent.slice(0, 40)})`);
    const r = await chatImageViaUI(page, lastContent, profileId);
    const urlConvId = (page.url().match(/\/app\/([a-f0-9]+)/) || [])[1];
    if (sessionK && urlConvId) saveConv(sessionK, urlConvId, profileId);
    return r;
  }

  // ★ 视频 / 音频生成 → fetch + 自动轮询真 URL
  if ((isVideoIntent || isAudioIntent) && imageUrls.length === 0) {
    const kind = isVideoIntent ? 'video' : 'audio';
    console.log(`[chat] → ${kind} gen fetch (model=${model}, lastText=${lastContent.slice(0, 40)})`);
    try {
      const result = await chatViaFetch(page, lastContent, { model });
      // ★ 视频异步: 响应含 video_gen_chip 占位符 = Gemini 已接受生成请求 (配额已扣).
      // 此刻标 __videoAccepted, 上层据此立刻计 1 次, 不必等 5min 轮询结果.
      if (kind === 'video' && result?.text && /video_gen_chip/.test(result.text)) {
        result.__videoAccepted = true;
        const convMatch = result.raw ? JSON.stringify(result.raw).match(/c_[a-f0-9]{10,}/) : null;
        const convId = convMatch?.[0];
        if (convId) {
          console.log(`[chat] video accepted by Gemini, start poll conv=${convId}`);
          const realUrls = await pollVideoCompletion(page, convId, 5 * 60 * 1000, 15000);
          if (realUrls.length > 0) {
            result.videos = (result.videos || []).concat(realUrls.map(u => ({ url: u, mime: 'video/mp4' })));
            // 占位符换成真 URL
            result.text = result.text.replace(VIDEO_GEN_CHIP_RE, realUrls[0]);
            console.log(`[chat] video poll done, ${realUrls.length} real URL(s)`);
          } else {
            console.warn(`[chat] video poll timeout, 返占位符给用户 (让用户等会儿再问一次)`);
            result.text += '\n\n⏳ 视频生成超 5 分钟未完成，请稍后再试或去 Gemini 网页查看。';
          }
        }
      }
      return result;
    } catch (e) {
      console.log(`[chat] ${kind} fetch failed: ${e.message}`);
      throw e;
    }
  }

  // ★ 文本路径 → 统一 fetch (有 onDelta 走真流式版, 边收 Gemini 边 SSE 推; 否则走非流式)
  const fullPrompt = buildPromptFromMessages(messages);
  const useStream = typeof opts.onDelta === 'function';
  console.log(`[chat] → text fetch (session=${sessionK}, msgs=${messages.length}, promptLen=${fullPrompt.length}, stream=${useStream})`);
  try {
    return useStream
      ? await streamingChatViaFetch(page, fullPrompt, { model, onStart: opts.onStart, onDelta: opts.onDelta })
      : await chatViaFetch(page, fullPrompt, { model });
  } catch (e) {
    console.log(`[chat] fetch path failed: ${e.message} → fallback to UI new conv`);
  }

  // Fallback: fetch 失败 (CSRF 突然变严 / bl 版本过期 等) → 回落到 UI 路径
  console.log(`[chat] → new conv via UI (session=${sessionK}, msgs=${messages.length}, fullPromptLen=${fullPrompt.length}, image_inputs=${imageUrls.length})`);
  try {
    const r = await chatNewConvViaUI(page, fullPrompt, profileId, imageUrls);
    if (sessionK && r.convId) {
      saveConv(sessionK, r.convId, profileId, { cid: r.cid, rid: r.rid, rcid: r.rcid });
      console.log(`[chat] saved conv session=${sessionK} → convId=${r.convId} cid=${r.cid} rid=${r.rid} rcid=${r.rcid}`);
    }
    return r;
  } catch (e) {
    console.log(`[chat] new-conv UI failed: ${e.message}, fallback to fetch`);
  }

  // 回落: fetch 路径 (前述方案, 不保证 conv 持久化)
  const currentUrl = page.url();
  if (!/\/app\/?(\?|$)/.test(currentUrl)) {
    await page.goto('https://gemini.google.com/app', { waitUntil: 'domcontentloaded', timeout: 60000 });
    await page.waitForFunction(() => !!(window.WIZ_global_data && window.WIZ_global_data.SNlM0e), { timeout: 30000 });
  }

  // 所有重活在 page.evaluate 里做: Fetch / cookie / TLS / Client Hints 全自动
  const result = await page.evaluate(async ({ prompt, model }) => {
    const at = window.WIZ_global_data && window.WIZ_global_data.SNlM0e;
    if (!at) throw new Error('no SNlM0e token on page');

    // 请求 payload 结构 (和 gemini_service.go 里一致):
    //   inner = [[prompt], null, null, model]
    //   outer = [null, JSON.stringify(inner)]
    //   formData = { at, "f.req": JSON.stringify(outer) }
    const inner = [[prompt], null, null, model || null];
    const outer = [null, JSON.stringify(inner)];
    const formData = new URLSearchParams();
    formData.set('at', at);
    formData.set('f.req', JSON.stringify(outer));

    const endpoint = 'https://gemini.google.com/_/BardChatUi/data/assistant.lamda.BardFrontendService/StreamGenerate?bl=boq_assistant-bard-web-server&rt=c';
    const resp = await fetch(endpoint, {
      method: 'POST',
      body: formData,
      credentials: 'include',
    });

    if (!resp.ok) {
      return { ok: false, status: resp.status, body: (await resp.text()).slice(0, 500) };
    }
    const text = await resp.text();
    return { ok: true, status: 200, text };
  }, { prompt: fullPrompt, model });

  if (!result.ok) {
    throw new Error(`Gemini StreamGenerate HTTP ${result.status}: ${result.body}`);
  }

  // 解析响应
  const parsed = parseGeminiResponse(result.text);
  // 挖新对话 ID 保存, 后续同 session 走 continue 路径
  if (sessionK) {
    const convId = extractConvId(null, result.text);
    if (convId) {
      saveConv(sessionK, convId, profileId);
      console.log(`[chat] saved conv mapping session=${sessionK} → convId=${convId}`);
    }
  }
  return parsed;
}

// 卡片 placeholder 正则: Gemini 股票/新闻/地图等结构化数据返回时,
// 正文槽 (first[1][0]) 被占位符 `http://googleusercontent.com/card_content/N` 替代,
// 真数据散落在 first[] 其他槽位里.
const CARD_PLACEHOLDER_RE = /http:\/\/(?:[a-z0-9.-]+\.)?googleusercontent\.com\/card_content\/\d+/gi;

// 从 first[] 里深度扫数据型字符串 (排除 first[1] 正文槽 / first[12] 图片槽).
// 过滤 URL / UUID / base64 / 内部 tag 等噪声, 保留 CJK / 数字 / 百分比 / 时间戳这类人类可读片段.
function extractCardContent(first) {
  if (!Array.isArray(first)) return [];
  const out = [];
  const seen = new Set();

  function keep(s) {
    const t = s.trim();
    if (t.length < 2) return false;
    if (/^https?:\/\//i.test(t) || /^\/\//.test(t) || /^data:/i.test(t)) return false;
    if (/^[a-f0-9]{20,}$/i.test(t)) return false;                                    // hex hash
    if (/^(c|r|rc|wrb|rid|cid|rcid|rt|chunk)_[a-zA-Z0-9]+$/i.test(t)) return false; // Gemini 内部 ID (c_xxx / r_xxx / rc_xxx)
    if (/^[A-Za-z0-9+/=_-]{60,}$/.test(t) && !/\s/.test(t)) return false;             // base64-ish
    if (/^[A-Z][A-Z0-9_]{2,}$/.test(t)) return false;                                // 内部 ENUM_TAG (STOCK_CARD)
    if (/^[a-z]{2}(-[A-Za-z]+)?$/.test(t)) return false;                             // 语言代码 zh / en / zh-CN / zh-Hani
    if (/^[\p{P}\p{S}\s]+$/u.test(t)) return false;                                  // 纯标点/空白
    if (t.length <= 3 && /^[a-z0-9_]+$/i.test(t)) return false;                      // 短 enum 值 (id / key / zh / 0 之类)
    return true;
  }

  function scan(node) {
    if (node == null) return;
    if (typeof node === 'string') {
      if (!keep(node)) return;
      const t = node.trim();
      if (seen.has(t)) return;
      seen.add(t);
      out.push(t);
      return;
    }
    if (Array.isArray(node)) {
      for (const x of node) scan(x);
      return;
    }
    if (typeof node === 'object') {
      for (const k of Object.keys(node)) scan(node[k]);
    }
  }

  for (let i = 0; i < first.length; i++) {
    if (i === 1 || i === 12) continue; // 跳过正文槽 / 图片槽
    scan(first[i]);
  }
  return out;
}

// 卡片响应存盘 (供后续 miss 场景反向工程). 默认 miss 才存, 设 =all 存所有 placeholder 命中, 设 =false 关闭.
function dumpCardResponse(tag, rawText, firstArr) {
  const mode = (process.env.DEBUG_DUMP_CARD_RESPONSE || 'miss').toLowerCase();
  if (mode === 'false' || mode === 'off') return;
  if (mode === 'miss' && tag !== 'card_miss') return;
  try {
    const dir = path.join(os.tmpdir(), 'gemini-bridge-dumps');
    fs.mkdirSync(dir, { recursive: true });
    const ts = new Date().toISOString().replace(/[:.]/g, '-');
    const file = path.join(dir, `${tag}_${ts}.json`);
    fs.writeFileSync(file, JSON.stringify({ raw: rawText.slice(0, 200000), first: firstArr }, null, 2));
    console.log(`[parse] card dump (${tag}) → ${file}`);
  } catch (e) {
    console.warn(`[parse] dump failed: ${e.message}`);
  }
}

function parseGeminiResponse(text) {
  // Gemini 返回的是流式 wrb.fr 块拼接. 只取最后一个带 candidates 的 block (最终结果)
  // 中间的 data_analysis_tool / 进度事件忽略.
  const lines = text.split('\n').map(s => s.trim()).filter(Boolean);
  let finalResult = null;
  for (const line of lines) {
    const clean = line.replace(/^\)\]\}'/, '');
    let root;
    try { root = JSON.parse(clean); } catch { continue; }
    if (!Array.isArray(root)) continue;
    for (const item of root) {
      if (!Array.isArray(item) || item.length < 3) continue;
      if (item[0] !== 'wrb.fr') continue;
      const payloadStr = item[2];
      if (typeof payloadStr !== 'string') continue;
      let payload;
      try { payload = JSON.parse(payloadStr); } catch { continue; }
      if (!Array.isArray(payload) || payload.length <= 4) continue;
      const candidates = payload[4];
      if (!Array.isArray(candidates) || candidates.length === 0) continue;
      const first = candidates[0];
      if (!Array.isArray(first) || first.length < 2) continue;
      const contentParts = first[1];
      if (!Array.isArray(contentParts) || contentParts.length === 0) continue;
      const resText = contentParts[0];
      if (typeof resText !== 'string') continue;

      // 图片 / 视频 / 音频: 深扫 first[] 找各类媒体 URL
      const images = extractImagesRobust(first[12]);
      const videos = extractVideoURLs(first);
      const audios = extractAudioURLs(first);

      // 卡片数据: 正文槽含 card_content/N placeholder 时, 深扫 first[] 拼接真数据
      let outText = resText;
      if (CARD_PLACEHOLDER_RE.test(resText)) {
        CARD_PLACEHOLDER_RE.lastIndex = 0;
        const cardLines = extractCardContent(first);
        if (cardLines.length > 0) {
          const cardText = cardLines.join('\n');
          outText = resText.replace(CARD_PLACEHOLDER_RE, () => `\n${cardText}\n`);
          console.log(`[parse] card hit: ${cardLines.length} fields extracted`);
          dumpCardResponse('card_hit', text, first);
        } else {
          console.warn(`[parse] card miss: placeholder present but no extractable strings`);
          dumpCardResponse('card_miss', text, first);
        }
      }
      finalResult = { text: outText, images, videos, audios, raw: first };
    }
  }
  if (!finalResult) {
    throw new Error(`parseGeminiResponse failed, sample=${text.slice(0, 500)}`);
  }
  return finalResult;
}

// ★ 视频异步完成轮询: Veo 生成视频是异步的 (返回只说"正在生成" + video_gen_chip 占位符 + job UUID).
// 真 URL 要等 3-5 分钟, 跑完后 conv 里的消息内容会被 Gemini 更新成含真 URL.
// 策略: 周期 goto /app/<convId> → 扫页面找真视频 URL (不含 video_gen_chip) → 找到返, 否则继续等.
const VIDEO_GEN_CHIP_RE = /http:\/\/googleusercontent\.com\/video_gen_chip\/\d+/g;
async function pollVideoCompletion(page, convId, timeoutMs = 5 * 60 * 1000, intervalMs = 15000) {
  const start = Date.now();
  const cleanConvId = convId.replace(/^c_/, '');
  let pollCount = 0;
  while (Date.now() - start < timeoutMs) {
    pollCount++;
    try {
      await page.goto(`https://gemini.google.com/app/${cleanConvId}`, { waitUntil: 'domcontentloaded', timeout: 30000 });
      await page.waitForTimeout(5000); // 等 Angular 水合 + 视频 src 注入
      try { await page.evaluate(() => window.scrollTo(0, document.body.scrollHeight)); } catch {}
      await page.waitForTimeout(3000); // 滚到底触发 lazy load
      const result = await page.evaluate(() => {
        const found = new Set();
        // 优先: <video>/<source> 元素的 src 属性 (最可靠, 无 &amp; 转义)
        document.querySelectorAll('video').forEach(v => {
          if (v.src && !v.src.includes('video_gen_chip')) found.add(v.src);
          v.querySelectorAll('source').forEach(s => { if (s.src && !s.src.includes('video_gen_chip')) found.add(s.src); });
        });
        // 兜底: HTML 扫 .mp4 / Veo / contribution.usercontent CDN
        const html = document.body?.innerHTML || '';
        const patterns = [
          /https?:\/\/[^"'<>\s]+\.mp4[^"'<>\s]*/ig,
          /https?:\/\/[^"'<>\s]+(?:generative-labs|veo|video-generation)[^"'<>\s]*/ig,
          /https?:\/\/contribution\.usercontent\.google\.com\/[^"'<>\s]+/ig,
        ];
        for (const p of patterns) {
          (html.match(p) || []).forEach(m => {
            if (!m.includes('video_gen_chip')) found.add(m.replace(/&amp;/g, '&'));  // HTML decode
          });
        }
        return [...found];
      });
      if (result.length > 0) {
        console.log(`[video-poll] found ${result.length} real URL(s) after ${pollCount} polls (${Math.round((Date.now() - start) / 1000)}s)`);
        return result;
      }
      // 打印进度: 扫页面文字里的 Gemini 状态描述 (如 "生成中 30%" / "排队中" 等)
      const progress = await page.evaluate(() => {
        const body = document.body?.innerText || '';
        const matches = body.match(/(正在生成|生成中|排队|waiting|generating|processing|\d{1,3}\s*%)/gi) || [];
        return matches.slice(0, 3).join(' | ');
      }).catch(() => '');
      const elapsed = Math.round((Date.now() - start) / 1000);
      console.log(`[video-poll] poll #${pollCount} @ ${elapsed}s, status: ${progress || '(no visible progress)'}`);
    } catch (e) {
      console.warn(`[video-poll] poll #${pollCount} error: ${e.message}`);
    }
    await new Promise(r => setTimeout(r, intervalMs));
  }
  console.warn(`[video-poll] timeout after ${Math.round(timeoutMs / 1000)}s, ${pollCount} polls, no real URL`);
  return [];
}

// 从 Gemini 响应深扫视频 URL (Veo 生成的 .mp4 链接, 通常在 generative-labs.googleusercontent.com 域下)
function extractVideoURLs(node) {
  const out = [];
  const seen = new Set();
  function walk(n) {
    if (!n) return;
    if (typeof n === 'string') {
      if (/\.(mp4|webm|mov)(\?|$)/i.test(n) && /^https?:\/\//.test(n)) {
        if (!seen.has(n)) { seen.add(n); out.push({ url: n, mime: n.match(/\.(\w+)(\?|$)/)?.[1] === 'webm' ? 'video/webm' : 'video/mp4' }); }
      }
      // Veo 专用 CDN 路径模式 或 Gemini 的 download?c=...&filename=vid 下载端点
      else if (/generative-labs|veo|video-generation/i.test(n) && /^https?:\/\//.test(n)) {
        if (!seen.has(n)) { seen.add(n); out.push({ url: n, mime: 'video/mp4' }); }
      }
      else if (/download\?c=[^&]+&filename=vid/i.test(n) || /contribution\.usercontent\.google\.com\/download/i.test(n)) {
        const full = (n.startsWith('http') ? n : `https://gemini.google.com${n.startsWith('/') ? '' : '/'}${n}`).replace(/&amp;/g, '&');
        if (!seen.has(full)) { seen.add(full); out.push({ url: full, mime: 'video/mp4' }); }
      }
      return;
    }
    if (Array.isArray(n)) { for (const x of n) walk(x); return; }
    if (typeof n === 'object') { for (const k of Object.keys(n)) walk(n[k]); }
  }
  walk(node);
  return out;
}

// 从 Gemini 响应深扫音频 URL (Lyria 生成的 mp3/wav 链接)
function extractAudioURLs(node) {
  const out = [];
  const seen = new Set();
  function walk(n) {
    if (!n) return;
    if (typeof n === 'string') {
      if (/\.(mp3|wav|ogg|m4a|flac)(\?|$)/i.test(n) && /^https?:\/\//.test(n)) {
        if (!seen.has(n)) { seen.add(n); out.push({ url: n, mime: 'audio/' + (n.match(/\.(\w+)(\?|$)/)?.[1] || 'mpeg') }); }
      }
      else if (/lyria|music-generation|audio-generation/i.test(n) && /^https?:\/\//.test(n)) {
        if (!seen.has(n)) { seen.add(n); out.push({ url: n, mime: 'audio/mpeg' }); }
      }
      return;
    }
    if (Array.isArray(n)) { for (const x of n) walk(x); return; }
    if (typeof n === 'object') { for (const k of Object.keys(n)) walk(n[k]); }
  }
  walk(node);
  return out;
}

// 递归扫描找所有 "https://lh3.googleusercontent.com/..." 类型 URL (兜底)
function deepFindImageURLs(node, out = []) {
  if (!node) return out;
  if (typeof node === 'string') {
    if (/^https:\/\/lh3\.googleusercontent\.com\/gg-dl\//.test(node) ||
        /^https:\/\/[a-z0-9]+\.googleusercontent\.com\/.+generate/i.test(node)) {
      out.push(node);
    }
    return out;
  }
  if (Array.isArray(node)) {
    for (const x of node) deepFindImageURLs(x, out);
  }
  // object 也扫 (结构 A 有 {"8": [...]})
  else if (typeof node === 'object') {
    for (const k of Object.keys(node)) deepFindImageURLs(node[k], out);
  }
  return out;
}

function extractImagesRobust(raw) {
  const out = [];
  if (!raw) return out;

  // 结构 A: raw 是 [obj], obj = {"8": [[groups]]}
  if (Array.isArray(raw) && raw.length > 0 && raw[0] && typeof raw[0] === 'object' && !Array.isArray(raw[0])) {
    const obj = raw[0];
    const key8 = obj['8'];
    if (Array.isArray(key8) && Array.isArray(key8[0])) {
      for (let i = 0; i < key8[0].length; i++) {
        const g = key8[0][i];
        if (!Array.isArray(g)) continue;
        let url = '', mime = '', placeholder = `http://googleusercontent.com/image_generation_content/${i}`;
        if (Array.isArray(g[0])) {
          // variants
          for (const v of g[0]) {
            if (!Array.isArray(v)) continue;
            // meta 可能在 v 里, 也可能在 v[3] 里
            const candidates = [v, v[3]];
            for (const meta of candidates) {
              if (Array.isArray(meta) && meta.length > 3 && typeof meta[3] === 'string' && meta[3].startsWith('https://')) {
                url = meta[3];
                if (typeof meta[12] === 'string') mime = meta[12];
                break;
              }
            }
            if (url) break;
          }
        }
        if (!url) continue;
        // placeholder 有的话更准确 (g[1][0])
        if (Array.isArray(g[1]) && typeof g[1][0] === 'string') placeholder = g[1][0];
        out.push({ url, placeholder, mime });
      }
      if (out.length > 0) return out;
    }
  }

  // 结构 B: raw 是纯数组, 深度扫描找所有 gg-dl URL
  const deep = deepFindImageURLs(raw);
  // 去重 (偶尔同一张图有多版本 URL)
  const seen = new Set();
  for (let i = 0; i < deep.length; i++) {
    const url = deep[i];
    if (seen.has(url)) continue;
    seen.add(url);
    out.push({
      url,
      placeholder: `http://googleusercontent.com/image_generation_content/${out.length}`,
      mime: url.includes('.jpeg') ? 'image/jpeg' : 'image/png',
    });
  }
  return out;
}

// ============================================================
// HTTP API (OpenAI 兼容)
// ============================================================

const app = express();
app.use(express.json({ limit: '10mb' }));

// ============================================================
// Admin gate — 必须在敏感路由 *定义之前* 装载, Express 按源码顺序匹配
// ============================================================
import {
  attachAdmin as __attachAdmin,
  makeAdminGate as __makeAdminGate,
  bitCall as __adminBitCall,
  autoLoginProfile as __adminAutoLogin,
} from './admin.js';
import * as monitor from './monitor.js';
const __healCtx = { bitCall: __adminBitCall, autoLoginProfile: __adminAutoLogin };
const __adminGate = __makeAdminGate();
const __SENSITIVE_PATHS = [
  '/pool',
  '/scan-token', '/install-fetch-hook', '/stolen-tokens',
  '/debug-ui', '/debug',
  '/gemini/convs', '/gemini/conv/delete',
  '/gemini/cleanup-mine', '/gemini/cleanup', '/gemini/nuke-all',
];
__SENSITIVE_PATHS.forEach(p => app.use(p, __adminGate));
// __dump/* 也是诊断端点, 走 admin 鉴权
app.use('/__dump', __adminGate);

// ============================================================
// /v1/* API Key 鉴权 (跳 newapi 直接对接客户端时用).
// 优先 env BRIDGE_API_KEYS (逗号分隔) + admin 后台动态生成的 store.api_keys.
// 两者都没配 = 不校验 (向后兼容: bridge 只有 newapi 在前面挡时仍可用).
// ============================================================
const __v1ApiKeyGate = (req, res, next) => {
  const envKeys = (process.env.BRIDGE_API_KEYS || '').split(',').map(s => s.trim()).filter(Boolean);
  const storeKeys = (storeMod.getStore().api_keys || []).map(k => k.key);
  const allKeys = new Set([...envKeys, ...storeKeys]);
  if (allKeys.size === 0) return next();   // 没配 → 公开 (newapi 在前面挡)
  const auth = (req.headers.authorization || '').replace(/^Bearer\s+/i, '').trim();
  const provided = auth || (req.query.api_key || '').toString();
  if (!provided || !allKeys.has(provided)) {
    return res.status(401).json({ error: { message: 'Invalid API key. Provide via Authorization: Bearer <key>', type: 'auth_error' } });
  }
  // 标记 last_used_at (debounce 1s, 不要每次请求都写盘)
  const k = (storeMod.getStore().api_keys || []).find(x => x.key === provided);
  if (k) {
    const now = Date.now();
    if (!k.__lastWriteAt || now - k.__lastWriteAt > 1000) {
      k.__lastWriteAt = now;
      k.last_used_at = new Date().toISOString();
      k.use_count = (k.use_count || 0) + 1;
      storeMod.saveStore();
    }
  }
  next();
};
app.use('/v1', __v1ApiKeyGate);

// ============================================================
// 图片代理: Gemini 返的 googleusercontent URL 需要带 cookie 才能拉.
// 我们登记 {id -> {url, profileId}}, 通过同一个浏览器页面拉图然后透传.
// ============================================================

const imageCache = new Map(); // id -> {url, profileId, createdAt}
let imgCounter = 0;
const IMAGE_TTL_MS = 30 * 60 * 1000;

function registerImage(url, profileId) {
  imgCounter++;
  const id = `${Date.now().toString(36)}-${imgCounter}`;
  imageCache.set(id, { url, profileId, createdAt: Date.now() });
  return id;
}

// 定期 GC
setInterval(() => {
  const now = Date.now();
  for (const [id, e] of imageCache) {
    if (now - e.createdAt > IMAGE_TTL_MS) imageCache.delete(id);
  }
}, 5 * 60 * 1000);

app.get('/images/:id', async (req, res) => {
  const entry = imageCache.get(req.params.id);
  if (!entry) return res.status(404).type('text/plain').send('image not found or expired');

  const inst = instances.get(entry.profileId);
  if (!inst || !inst.slots || inst.slots.length === 0) return res.status(503).type('text/plain').send('profile instance not alive');

  try {
    // ★ 用 CDP Network.loadNetworkResource: 走浏览器网络栈, 继承代理(Clash/V2Ray/SOCKS)+cookie+TLS, 绕 CORS.
    // Playwright 的 ctx.request.get() 是 Node.js HTTP client, 不继承浏览器代理, 用户机器有 FakeIP 时会超时.
    // 图片拉取不影响 chat, 挑任一 slot 的 cdp 用即可 (优先空闲的以免挤占 chat).
    const slot = inst.slots.find(s => !s.busy) || inst.slots[0];
    const cdp = slot.cdp;
    const frameTree = await cdp.send('Page.getFrameTree');
    const frameId = frameTree.frameTree.frame.id;

    const loaded = await cdp.send('Network.loadNetworkResource', {
      frameId,
      url: entry.url,
      options: { disableCache: false, includeCredentials: true },
    });

    const r = loaded.resource;
    if (!r.success || !r.stream) {
      console.warn(`[img] loadNetworkResource failed id=${req.params.id} netError=${r.netErrorName || r.netError} httpStatus=${r.httpStatusCode}`);
      return res.status(502).type('text/plain').send(`upstream failed: ${r.netErrorName || 'unknown'}`);
    }

    // 流式读完整内容
    const chunks = [];
    while (true) {
      const part = await cdp.send('IO.read', { handle: r.stream });
      chunks.push(part.base64Encoded ? Buffer.from(part.data, 'base64') : Buffer.from(part.data, 'utf8'));
      if (part.eof) break;
    }
    await cdp.send('IO.close', { handle: r.stream });

    const ct = (r.headers && (r.headers['Content-Type'] || r.headers['content-type'])) || 'image/png';
    res.setHeader('Content-Type', ct);
    res.setHeader('Cache-Control', 'public, max-age=3600');
    res.send(Buffer.concat(chunks));
  } catch (e) {
    console.error(`[img] cdp error`, e);
    res.status(500).type('text/plain').send(String(e.message || e));
  }
});

app.get('/health', (_, res) => res.json({ ok: true, profiles: PROFILE_IDS.length, active: [...instances.keys()].map(id => id.slice(0, 8)), cachedImages: imageCache.size }));

// 临时 benchmark: 在 Bit page 内直接 fetch Gemini StreamGenerate, 报告纯 Gemini 时间.
// 用来对比 "bridge 端到端时间" vs "纯 Gemini 时间" — 差额就是 bridge 自身开销.
// 不走 chatViaPage / parseGeminiResponse 等任何包装, 只测网络层.
app.get('/__benchmark/gemini', async (req, res) => {
  const prompt = req.query.q || '用 50 字介绍一下黑洞';
  const model = req.query.model || 'gemini-2.5-flash';
  try {
    const inst = await borrowPageLoose(null);
    const t0 = Date.now();
    const result = await inst.page.evaluate(async ({ prompt, modelHex }) => {
      const at = window.WIZ_global_data && window.WIZ_global_data.SNlM0e;
      const bl = (window.WIZ_global_data && (window.WIZ_global_data['cfb2h'] || window.WIZ_global_data['Xf5tMb'])) || 'boq_assistant-bard-web-server';
      const sessionUuid = crypto.randomUUID ? crypto.randomUUID() : Math.random().toString(36).slice(2);
      const inner = new Array(69).fill(null);
      inner[0] = [prompt, 0, null, null, null, null, 0];
      inner[1] = ['zh-CN'];
      inner[2] = ['', '', '', null, null, null, null, null, null, ''];
      inner[3] = null; inner[4] = sessionUuid; inner[6] = [1]; inner[10] = 1; inner[11] = 0;
      inner[17] = [[0]]; inner[18] = 0; inner[27] = 1; inner[30] = [4]; inner[41] = [1];
      inner[59] = sessionUuid; inner[61] = []; inner[68] = 2;
      const body = new URLSearchParams();
      body.set('at', at);
      body.set('f.req', JSON.stringify([null, JSON.stringify(inner)]));
      const url = `https://gemini.google.com/_/BardChatUi/data/assistant.lamda.BardFrontendService/StreamGenerate?bl=${encodeURIComponent(bl)}&hl=zh-CN&rt=c`;
      const headers = {};
      if (modelHex) headers['x-goog-ext-525001261-jspb'] = JSON.stringify([1, null, null, null, modelHex, null, null, 0, [4], null, null, 2, null, null, 1, 1]);
      headers['x-goog-ext-525005358-jspb'] = `["${sessionUuid}",1]`;
      const fetchT0 = performance.now();
      const resp = await fetch(url, { method: 'POST', credentials: 'include', body, headers });
      const fetchSentMs = performance.now() - fetchT0;
      // 边读边记 ttfb / 首块 / 全完成
      const reader = resp.body.getReader();
      const decoder = new TextDecoder();
      let buffer = '';
      let firstChunkAt = null, firstWrbAt = null, firstTextAt = null;
      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        if (firstChunkAt === null) firstChunkAt = performance.now() - fetchT0;
        buffer += decoder.decode(value, { stream: true });
        if (firstWrbAt === null && buffer.includes('wrb.fr')) firstWrbAt = performance.now() - fetchT0;
        if (firstTextAt === null) {
          // 简单检测: buffer 里某个 wrb.fr block 含 candidate text 字符串
          const m = buffer.match(/"wrb\.fr"[^]*?"\[\\?"([一-龥\w])/);
          if (m) firstTextAt = performance.now() - fetchT0;
        }
      }
      const totalMs = performance.now() - fetchT0;
      return { ok: resp.ok, status: resp.status, bytes: buffer.length, fetchSentMs, firstChunkAt, firstWrbAt, firstTextAt, totalMs };
    }, { prompt, modelHex: modelHexFor(model) });
    const totalMs = Date.now() - t0;
    res.json({ ok: true, browser_total_ms: totalMs, page_metrics: result, profile: inst.profileId.slice(0, 8) });
  } catch (e) {
    res.status(500).json({ ok: false, error: e.message });
  }
});

// ★ Dump Gemini 网页里所有可用模型 — 从已登录 page 的 WIZ_global_data + DOM 里挖.
// 用来找未公开的 model id (image / video / TTS / experimental). admin 鉴权.
app.get('/__dump/gemini-models', async (req, res) => {
  try {
    const inst = await borrowPageLoose(null);
    const dump = await inst.page.evaluate(async () => {
      const out = { wiz_keys: [], hex_candidates: [], model_strings: [], dom_models: [] };

      // 1) WIZ_global_data 全键扫描 + 找含 hex 字符串的字段
      const w = window.WIZ_global_data || {};
      out.wiz_keys = Object.keys(w);
      const hexRe = /\b[a-f0-9]{16}\b/g;
      const modelRe = /\b(?:gemini[-_]?[\w.-]+|imagen[-_]?\d+|veo[-_]?\d+|lyria[-_]?\d+|bard[-_]?[\w.-]+)\b/gi;
      const visited = new WeakSet();
      const walkObj = (obj, depth) => {
        if (depth > 8 || obj === null) return;
        if (typeof obj === 'string') {
          (obj.match(hexRe) || []).forEach(h => out.hex_candidates.push(h));
          (obj.match(modelRe) || []).forEach(m => out.model_strings.push(m));
        } else if (typeof obj === 'object') {
          if (visited.has(obj)) return;
          visited.add(obj);
          for (const k of Object.keys(obj)) {
            try { walkObj(obj[k], depth + 1); } catch {}
          }
        }
      };
      try { walkObj(w, 0); } catch {}

      // 2) 扫页面 HTML 找模型 id (model selector / API spec 露出来)
      try {
        const html = document.documentElement.outerHTML;
        (html.match(modelRe) || []).forEach(m => out.dom_models.push(m));
        (html.match(hexRe) || []).slice(0, 200).forEach(h => out.hex_candidates.push(h));
      } catch {}

      // 3) 试着 fetch /api/models 看 Gemini 有没有暴露公开 model 列表 (通常没, 但试一下)
      try {
        const r = await fetch('https://gemini.google.com/_/BardChatUi/data/assistant.lamda.BardFrontendService/ListSupportedModels', { credentials: 'include' });
        out.list_models_api = { status: r.status, body: (await r.text()).slice(0, 2000) };
      } catch (e) {
        out.list_models_api = { error: e.message };
      }

      // 去重 + 排序
      out.hex_candidates = [...new Set(out.hex_candidates)].sort();
      out.model_strings = [...new Set(out.model_strings)].sort();
      out.dom_models = [...new Set(out.dom_models)].sort();
      return out;
    });

    res.json({
      ok: true,
      profile: inst.profileId.slice(0, 8),
      summary: {
        unique_hex_count: dump.hex_candidates.length,
        unique_model_strings: dump.model_strings.length,
        wiz_keys_count: dump.wiz_keys.length,
      },
      // 我们 bridge 已知的 hex
      known_hex_in_bridge: Object.entries(MODEL_HEX).reduce((acc, [name, hex]) => {
        acc[hex] = (acc[hex] || []).concat(name);
        return acc;
      }, {}),
      // 网页里发现的, 但 bridge 还没收录的 hex (= 潜在新模型!)
      unknown_hex: dump.hex_candidates.filter(h => !Object.values(MODEL_HEX).includes(h)),
      dump,
    });
  } catch (e) {
    res.status(500).json({ ok: false, error: e.message });
  }
});

// 池状态诊断: 展示每个账号的 slots 利用率, 用于排查并发瓶颈
// ============================================================
// Gemini 侧栏管理: 通过 batchexecute 调 RPC 列出 / 删除 conv
// ============================================================
// 已知 rpcids (2026-04-23 用户抓包确认):
//   'aPya6c' - 列出对话, params = []
//   'GzXR5e' - 删除对话, params = ["c_xxx"]  ← 单元素数组, 必须带 c_ 前缀
// 用 env 覆盖: GEMINI_RPCID_LIST / GEMINI_RPCID_DELETE
const RPCID_LIST = process.env.GEMINI_RPCID_LIST || 'aPya6c';
const RPCID_DELETE = process.env.GEMINI_RPCID_DELETE || 'GzXR5e';

async function callBatchExecute(page, rpcid, params) {
  const result = await page.evaluate(async ({ rpcid, params }) => {
    const at = window.WIZ_global_data && window.WIZ_global_data.SNlM0e;
    if (!at) throw new Error('no SNlM0e');
    const bl = (window.WIZ_global_data && window.WIZ_global_data['cfb2h']) || 'boq_assistant-bard-web-server';
    const envelope = [[[rpcid, JSON.stringify(params), null, 'generic']]];
    const body = new URLSearchParams();
    body.set('f.req', JSON.stringify(envelope));
    body.set('at', at);
    const url = `https://gemini.google.com/_/BardChatUi/data/batchexecute?rpcids=${rpcid}&source-path=%2Fapp&bl=${encodeURIComponent(bl)}&hl=zh-CN&rt=c`;
    const resp = await fetch(url, {
      method: 'POST',
      credentials: 'include',
      headers: { 'content-type': 'application/x-www-form-urlencoded;charset=UTF-8' },
      body,
    });
    return { status: resp.status, ok: resp.ok, text: (await resp.text()).slice(0, 5000) };
  }, { rpcid, params });
  return result;
}

// GET /gemini/video-probe/:convId — 诊断: goto 指定 conv, 扫页面里的视频 URL 看正则是否能抓
app.get('/gemini/video-probe/:convId', async (req, res) => {
  try {
    const profileId = req.query.profileId || PROFILE_IDS[0];
    const convId = req.params.convId.replace(/^c_/, '');
    const inst = await openProfile(profileId);
    const slot = inst.slots.find(s => !s.busy) || inst.slots[0];
    if (!slot?.page) return res.status(503).json({ error: 'no page' });
    await slot.page.goto(`https://gemini.google.com/app/${convId}`, { waitUntil: 'domcontentloaded', timeout: 60000 });
    // 等 networkidle 让所有视频资源加载完 + 滚动到底触发 lazy load
    await slot.page.waitForTimeout(5000);
    try { await slot.page.evaluate(() => window.scrollTo(0, document.body.scrollHeight)); } catch {}
    await slot.page.waitForTimeout(3000);
    const scan = await slot.page.evaluate(() => {
      const html = document.body?.innerHTML || '';
      // 抓各种可能的视频 URL 模式
      const urlRegexes = {
        mp4: /https?:\/\/[^"'<>\s]+\.mp4[^"'<>\s]*/ig,
        veo: /https?:\/\/[^"'<>\s]+(?:generative-labs|veo|video-generation)[^"'<>\s]*/ig,
        download: /https?:\/\/gemini\.google\.com\/[^"'<>\s]*download\?c=[^"'<>\s]+filename=vid[^"'<>\s]*/ig,
        downloadRel: /\/_\/BardChatUi\/data\/download\?c=[^"'<>\s]+filename=vid[^"'<>\s]*/ig,
        googleUserContent: /https?:\/\/(?:[a-z0-9-]+\.)*googleusercontent\.com\/[^"'<>\s]+(?:video|mp4)[^"'<>\s]*/ig,
        placeholder: /http:\/\/googleusercontent\.com\/video_gen_chip\/\d+/ig,
      };
      const found = {};
      for (const [name, re] of Object.entries(urlRegexes)) {
        found[name] = [...new Set(html.match(re) || [])].slice(0, 5);
      }
      // 也看 <video> 元素的 src
      const videoSrcs = [];
      document.querySelectorAll('video').forEach(v => {
        if (v.src) videoSrcs.push(v.src);
        v.querySelectorAll('source').forEach(s => { if (s.src) videoSrcs.push(s.src); });
      });
      found.videoElementSrcs = videoSrcs;
      // 粗采样 body 的"视频"附近 200 字看上下文
      const vidIdx = html.indexOf('/download?c=');
      if (vidIdx >= 0) found.downloadContext = html.slice(Math.max(0, vidIdx - 200), vidIdx + 500);
      // 还扫整个 HTML 找包含 video / .mp4 / Veo 关键字的片段
      const anyVidMatches = [];
      const videoContexts = html.match(/[^"'<>\s]{0,50}(?:video|\.mp4|Veo|veo|generation)[^"'<>\s]{0,100}/gi);
      if (videoContexts) anyVidMatches.push(...videoContexts.slice(0, 10));
      found.anyVideoMentions = anyVidMatches;
      // 另外: 看有几个 iframe (视频可能在 iframe 里)
      found.iframeCount = document.querySelectorAll('iframe').length;
      found.iframeSrcs = [...document.querySelectorAll('iframe')].map(f => f.src).filter(s => s && !s.startsWith('about:'));
      // body 总长度
      found.bodyLen = html.length;
      // 输入框 placeholder 有没有 (确认 page 确实加载了 Gemini)
      found.hasInput = !!document.querySelector('rich-textarea, [contenteditable="true"]');
      return found;
    });
    res.json({ convId, url: slot.page.url(), scan });
  } catch (e) { res.status(500).json({ error: String(e.message || e) }); }
});

// GET /gemini/convs?profileId=xxx — 扫 page 全局/DOM 抽出所有 conv IDs (不依赖 RPC)
app.get('/gemini/convs', async (req, res) => {
  try {
    const profileId = req.query.profileId || PROFILE_IDS[0];
    const inst = await openProfile(profileId);
    const page = inst.slots[0]?.page;
    if (!page) return res.status(503).json({ error: 'no slot' });
    // 确保在 /app 主页 (才会渲染侧栏)
    if (!/gemini\.google\.com\/app/.test(page.url()) || /\/app\/[a-f0-9]/.test(page.url())) {
      await page.goto('https://gemini.google.com/app', { waitUntil: 'domcontentloaded', timeout: 60000 });
      await page.waitForFunction(() => !!(window.WIZ_global_data && window.WIZ_global_data.SNlM0e), { timeout: 30000 });
      // 等侧栏渲染
      await page.waitForTimeout(2000);
    }
    const scan = await page.evaluate(() => {
      const found = new Set();
      // 1) 扫整个 body innerHTML 的 c_xxx
      const html = document.body?.innerHTML || '';
      (html.match(/c_[a-f0-9]{10,}/g) || []).forEach(c => found.add(c));
      // 2) 扫 window.WIZ_global_data
      try {
        const w = window.WIZ_global_data || {};
        for (const k of Object.keys(w)) {
          const v = w[k];
          const s = typeof v === 'string' ? v : JSON.stringify(v);
          (s.match(/c_[a-f0-9]{10,}/g) || []).forEach(c => found.add(c));
        }
      } catch {}
      // 3) href 里的 /app/xxx
      document.querySelectorAll('a[href*="/app/"]').forEach(a => {
        const m = a.getAttribute('href').match(/\/app\/([a-f0-9]{10,})/);
        if (m) found.add('c_' + m[1]);
      });
      return [...found];
    });
    res.json({ ok: true, convCount: scan.length, convIds: scan.slice(0, 100) });
  } catch (e) { res.status(500).json({ error: String(e.message || e) }); }
});

// POST /gemini/conv/delete — body: { profileId, convId } 删单个 conv
app.post('/gemini/conv/delete', async (req, res) => {
  try {
    const { profileId = PROFILE_IDS[0], convId } = req.body || {};
    if (!convId) return res.status(400).json({ error: 'convId required' });
    const inst = await openProfile(profileId);
    const page = inst.slots[0]?.page;
    if (!page) return res.status(503).json({ error: 'no slot' });
    const cidWithPrefix = convId.startsWith('c_') ? convId : 'c_' + convId;
    const r = await callBatchExecute(page, RPCID_DELETE, [cidWithPrefix]); // 单元素数组
    res.json(r);
  } catch (e) { res.status(500).json({ error: String(e.message || e) }); }
});

// POST /gemini/cleanup-mine — 基于 bridge 自己 convMap 记录的 convId, 删 Gemini 侧栏我们自己创建的.
// 不依赖"列全部对话"的 rpcid (那个还没逆向到), 只删我们明确知道的 convId. 安全.
app.post('/gemini/cleanup-mine', async (req, res) => {
  try {
    const confirm = req.query.confirm === 'yes';
    const olderThanMin = parseInt(req.query.olderThanMin || '60', 10);  // 默认删 60 分钟前的
    const cutoff = Date.now() - olderThanMin * 60 * 1000;
    const toClean = [];
    for (const [sk, entry] of convMap) {
      if (entry.lastActivity < cutoff) {
        toClean.push({ sessionKey: sk, convId: entry.convId, profileId: entry.profileId, ageMin: Math.round((Date.now() - entry.lastActivity) / 60000) });
      }
    }
    if (!confirm) {
      return res.json({
        dryRun: true,
        olderThanMin,
        convMapTotal: convMap.size,
        toClean: toClean.length,
        sample: toClean.slice(0, 10),
        hint: `POST with ?confirm=yes${olderThanMin !== 60 ? '&olderThanMin=' + olderThanMin : ''} to actually delete`,
      });
    }
    const results = [];
    let okCount = 0;
    for (const c of toClean) {
      try {
        const inst = instances.get(c.profileId);
        if (!inst) { results.push({ ...c, error: 'profile not open' }); continue; }
        const page = inst.slots.find(s => !s.busy && !s.closed)?.page || inst.slots[0]?.page;
        if (!page) { results.push({ ...c, error: 'no page' }); continue; }
        const cidWithPrefix = c.convId.startsWith('c_') ? c.convId : 'c_' + c.convId;
        const r = await callBatchExecute(page, RPCID_DELETE, [cidWithPrefix]);
        if (r.ok) { okCount++; convMap.delete(c.sessionKey); }  // 成功后从 convMap 也清
        results.push({ sessionKey: c.sessionKey, convId: c.convId, ok: r.ok, status: r.status });
        await new Promise(rs => setTimeout(rs, 200));
      } catch (e) {
        results.push({ sessionKey: c.sessionKey, convId: c.convId, error: e.message });
      }
    }
    res.json({ ok: true, attempted: results.length, succeeded: okCount, convMapSizeAfter: convMap.size, results: results.slice(0, 20) });
  } catch (e) { res.status(500).json({ error: String(e.message || e) }); }
});

// POST /gemini/nuke-all?confirm=yes — ★ 核弹级: 删账号下"全部 Gemini 活动记录" (含 MyActivity 训练数据).
// 不同于 /gemini/cleanup (只删 Gemini Web 侧栏 conv), 这个连 Google MyActivity 里保存的也清.
// 逆向自 myactivity.google.com 页面"删除"按钮: RPC=ew4CFb, product_id=57
app.post('/gemini/nuke-all', async (req, res) => {
  try {
    const profileId = req.body?.profileId || req.query.profileId || PROFILE_IDS[0];
    const confirm = req.query.confirm === 'yes';
    if (!confirm) {
      return res.json({
        dryRun: true,
        danger: '★★★ 这会删除该账号在 MyActivity 里"所有"Gemini 历史 (包括训练数据). 不可恢复!',
        hint: 'POST with ?confirm=yes to proceed',
      });
    }
    const inst = await openProfile(profileId);
    const slot = inst.slots.find(s => !s.closed) || inst.slots[0];
    if (!slot?.page) return res.status(503).json({ error: 'no page' });
    // 新开临时 page 专门跑 myactivity (不影响聊天 page 状态)
    const myActPage = await inst.ctx.newPage();
    try {
      await myActPage.goto('https://myactivity.google.com/product/gemini', { waitUntil: 'domcontentloaded', timeout: 60000 });
      await myActPage.waitForFunction(() => !!(window.WIZ_global_data?.SNlM0e), { timeout: 30000 });
      const result = await myActPage.evaluate(async () => {
        const at = window.WIZ_global_data.SNlM0e;
        const bl = window.WIZ_global_data?.cfb2h || 'boq_footprintsmyactivityuiserver';
        // ew4CFb 参数: [null,null,null,1,null,"zh-CN", bundle, 57] (57=Gemini 产品 ID, 1=删全部标志)
        const params = [null, null, null, 1, null, 'zh-CN', bl, 57];
        const body = new URLSearchParams();
        body.set('f.req', JSON.stringify([[['ew4CFb', JSON.stringify(params), null, 'generic']]]));
        body.set('at', at);
        const url = 'https://myactivity.google.com/_/FootprintsMyactivityUi/data/batchexecute?rpcids=ew4CFb&source-path=%2Fproduct%2Fgemini&hl=zh-CN&soc-app=712&soc-platform=1&soc-device=1&rt=c';
        const resp = await fetch(url, { method: 'POST', credentials: 'include', body });
        return { status: resp.status, ok: resp.ok, text: (await resp.text()).slice(0, 2000) };
      });
      res.json(result);
    } finally {
      await myActPage.close().catch(() => {});
    }
  } catch (e) { res.status(500).json({ error: String(e.message || e) }); }
});

// POST /gemini/cleanup?confirm=yes&keep=5 — 批量清理侧栏
// 默认 dry-run. confirm=yes 才真删. keep=N 保留最新 N 条 (0=全删)
app.post('/gemini/cleanup', async (req, res) => {
  try {
    const profileId = req.body?.profileId || req.query.profileId || PROFILE_IDS[0];
    const confirm = req.query.confirm === 'yes';
    const keep = parseInt(req.query.keep || '0', 10);
    const inst = await openProfile(profileId);
    const page = inst.slots[0]?.page;
    if (!page) return res.status(503).json({ error: 'no slot' });
    // 扫 page 里所有 conv IDs (不依赖 RPC)
    if (!/gemini\.google\.com\/app/.test(page.url()) || /\/app\/[a-f0-9]/.test(page.url())) {
      await page.goto('https://gemini.google.com/app', { waitUntil: 'domcontentloaded', timeout: 60000 });
      await page.waitForFunction(() => !!(window.WIZ_global_data && window.WIZ_global_data.SNlM0e), { timeout: 30000 });
      await page.waitForTimeout(2000);
    }
    const convIds = await page.evaluate(() => {
      const found = new Set();
      (document.body?.innerHTML || '').match(/c_[a-f0-9]{10,}/g)?.forEach(c => found.add(c));
      try { const w = window.WIZ_global_data || {}; for (const k of Object.keys(w)) { const s = typeof w[k] === 'string' ? w[k] : JSON.stringify(w[k]); s.match(/c_[a-f0-9]{10,}/g)?.forEach(c => found.add(c)); } } catch {}
      document.querySelectorAll('a[href*="/app/"]').forEach(a => { const m = a.getAttribute('href').match(/\/app\/([a-f0-9]{10,})/); if (m) found.add('c_' + m[1]); });
      return [...found];
    });
    const toDelete = keep > 0 ? convIds.slice(keep) : convIds;
    if (!confirm) {
      return res.json({
        dryRun: true,
        totalConvs: convIds.length,
        keep,
        willDelete: toDelete.length,
        sampleToDelete: toDelete.slice(0, 5),
        hint: `POST with ?confirm=yes${keep > 0 ? '&keep=' + keep : ''} to actually delete`,
      });
    }
    const results = [];
    let okCount = 0;
    for (const cid of toDelete) {
      try {
        const r = await callBatchExecute(page, RPCID_DELETE, [cid]);
        if (r.ok) okCount++;
        results.push({ cid, ok: r.ok, status: r.status });
        await new Promise(rs => setTimeout(rs, 200));
      } catch (e) {
        results.push({ cid, error: e.message });
      }
    }
    res.json({ ok: true, attempted: results.length, succeeded: okCount, results: results.slice(0, 20) });
  } catch (e) { res.status(500).json({ error: String(e.message || e) }); }
});

app.get('/pool', (_, res) => {
  const now = Date.now();
  const out = {
    config: { BASE: BASE_SLOTS_PER_PROFILE, MAX: MAX_SLOTS_PER_PROFILE, IDLE_MIN: SLOT_IDLE_MS / 60000 },
    profilesTotal: PROFILE_IDS.length,
    profilesOpen: instances.size,
    stickySessions: sessionSlotMap.size,
    accounts: [...instances.values()].map(inst => ({
      profileId: inst.profileId.slice(0, 10),
      slotCount: inst.slots.length,
      activeCount: activeSlotCount(inst),
      slots: inst.slots.map(s => ({
        idx: s.slotIdx,
        busy: s.busy,
        idleSec: Math.round((now - s.lastUsedAt) / 1000),
        url: (s.page?.url?.() || '').replace('https://gemini.google.com', ''),
      })),
    })),
  };
  res.json(out);
});

// ★ 扫描 BIG_TOKEN: 看是不是藏在 window 全局/WIZ_global_data/script 文本里 (页面级 → 可复用 → 爆炸加速)
// 同时 hook fetch 抓实时请求里的 inner[3], 对比看 token 是否每次都变 (请求级)
app.get('/scan-token/:profileId', async (req, res) => {
  try {
    const id = req.params.profileId;
    if (!PROFILE_IDS.includes(id)) return res.status(400).json({ error: 'profile not in pool' });
    const inst = await openProfile(id);
    const page = inst.slots[0]?.page;
    if (!page) return res.status(503).json({ error: 'no slot page' });
    const scanResult = await page.evaluate(() => {
      const out = { globals: [], wizKeys: [], wizHits: [], scriptHits: 0, scriptSamples: [] };
      // 1) window 上所有字符串属性, 找 "!..." 1000+ 字符
      try {
        for (const k of Object.keys(window)) {
          try {
            const v = window[k];
            if (typeof v === 'string' && v.length > 800 && v[0] === '!') {
              out.globals.push({ key: k, len: v.length, head: v.slice(0, 80) });
            }
          } catch {}
        }
      } catch {}
      // 2) WIZ_global_data: 所有 key 都扫
      try {
        const w = window.WIZ_global_data || {};
        out.wizKeys = Object.keys(w);
        for (const k of Object.keys(w)) {
          try {
            const v = w[k];
            if (typeof v === 'string' && v.length > 800) {
              out.wizHits.push({ key: k, len: v.length, head: v.slice(0, 80), startsBang: v[0] === '!' });
            } else if (typeof v === 'string' && v.length > 50 && v[0] === '!') {
              out.wizHits.push({ key: k, len: v.length, head: v.slice(0, 80), startsBang: true });
            }
          } catch {}
        }
      } catch {}
      // 3) 所有 <script> 内容搜 "!"+长字符串模式
      try {
        const scripts = document.getElementsByTagName('script');
        for (const s of scripts) {
          const t = s.textContent || '';
          const matches = t.match(/"(![A-Za-z0-9_\-+/=]{500,})"/g);
          if (matches) {
            out.scriptHits += matches.length;
            if (out.scriptSamples.length < 3) out.scriptSamples.push(matches[0].slice(1, 100));
          }
        }
      } catch {}
      return out;
    });
    res.json(scanResult);
  } catch (e) {
    res.status(500).json({ error: String(e.message || e) });
  }
});

// 注 fetch hook: 下次真 UI 发 StreamGenerate 时抓 inner[3] 到 window.__stolenTokens, 用 /stolen-tokens 取
app.post('/install-fetch-hook/:profileId', async (req, res) => {
  try {
    const id = req.params.profileId;
    if (!PROFILE_IDS.includes(id)) return res.status(400).json({ error: 'profile not in pool' });
    const inst = await openProfile(id);
    const page = inst.slots[0]?.page;
    if (!page) return res.status(503).json({ error: 'no slot page' });
    await page.evaluate(() => {
      if (window.__tokenHookInstalled) return 'already installed';
      window.__stolenTokens = [];
      const origFetch = window.fetch;
      window.fetch = function(url, opts) {
        try {
          const u = typeof url === 'string' ? url : (url && url.url) || '';
          if (u.includes('StreamGenerate') && opts && opts.body) {
            let bodyStr;
            if (typeof opts.body === 'string') bodyStr = opts.body;
            else if (opts.body instanceof URLSearchParams) bodyStr = opts.body.toString();
            if (bodyStr) {
              const m = bodyStr.match(/f\.req=([^&]+)/);
              if (m) {
                const fReq = decodeURIComponent(m[1]);
                const outer = JSON.parse(fReq);
                const inner = JSON.parse(outer[1]);
                window.__stolenTokens.push({
                  bigToken: inner[3],
                  bigLen: typeof inner[3] === 'string' ? inner[3].length : 0,
                  cid: inner[2]?.[0] || null,
                  sessionUuid: inner[4] || null,
                  at: (bodyStr.match(/at=([^&]+)/) || [])[1],
                  promptHead: String(inner[0]?.[0] || '').slice(0, 40),
                  capturedAt: Date.now(),
                });
                if (window.__stolenTokens.length > 20) window.__stolenTokens.shift();
              }
            }
          }
        } catch (e) { /* ignore */ }
        return origFetch.apply(this, arguments);
      };
      window.__tokenHookInstalled = true;
      return 'installed';
    });
    res.json({ ok: true, msg: 'fetch hook installed; go click UI in browser to generate requests, then GET /stolen-tokens/:profileId' });
  } catch (e) {
    res.status(500).json({ error: String(e.message || e) });
  }
});

app.get('/stolen-tokens/:profileId', async (req, res) => {
  try {
    const id = req.params.profileId;
    if (!PROFILE_IDS.includes(id)) return res.status(400).json({ error: 'profile not in pool' });
    const inst = instances.get(id);
    if (!inst) return res.status(503).json({ error: 'profile not open' });
    const page = inst.slots[0]?.page;
    if (!page) return res.status(503).json({ error: 'no slot page' });
    const tokens = await page.evaluate(() => window.__stolenTokens || []);
    res.json({ count: tokens.length, tokens });
  } catch (e) {
    res.status(500).json({ error: String(e.message || e) });
  }
});

// 诊断 UI: 扫描页面上可能的"工具/制作图片/发送"按钮
app.get('/debug-ui/:profileId', async (req, res) => {
  try {
    const id = req.params.profileId;
    if (!PROFILE_IDS.includes(id)) return res.status(400).json({ error: 'profile not in pool' });
    const inst = await openProfile(id);
    const page = inst.slots[0]?.page;
    if (!page) return res.status(503).json({ error: 'no slot page' });
    const info = await page.evaluate(() => {
      const out = { url: location.href, buttons: [], menuItems: [] };
      document.querySelectorAll('button').forEach(b => {
        const text = (b.innerText || '').trim().slice(0, 40);
        const aria = b.getAttribute('aria-label') || '';
        const id = b.id || '';
        if (text || aria) out.buttons.push({ text, aria, id });
      });
      // 菜单项: role=menuitem 或 button 里含"制作图片"/"工具"
      document.querySelectorAll('[role="menuitem"], [role="option"]').forEach(m => {
        out.menuItems.push({ text: (m.innerText || '').trim().slice(0, 40), aria: m.getAttribute('aria-label') || '' });
      });
      return out;
    });
    res.json(info);
  } catch (e) {
    res.status(500).json({ error: String(e.message || e) });
  }
});

// 诊断: 看指定 profile 当前页面真实状态
app.get('/debug/:profileId', async (req, res) => {
  try {
    const id = req.params.profileId;
    if (!PROFILE_IDS.includes(id)) return res.status(400).json({ error: 'profile not in pool' });
    const inst = await openProfile(id).catch(e => ({ error: String(e.message || e) }));
    if (inst.error) return res.json({ profile: id, openError: inst.error });
    const page = inst.slots?.[0]?.page;
    if (!page) return res.json({ profile: id, error: 'no slot page' });
    const info = await page.evaluate(() => ({
      url: location.href,
      title: document.title,
      hasSNlM0e: !!(window.WIZ_global_data && window.WIZ_global_data.SNlM0e),
      wizKeys: window.WIZ_global_data ? Object.keys(window.WIZ_global_data).slice(0, 20) : null,
      hasChatInput: !!document.querySelector('rich-textarea, div[contenteditable="true"]'),
      bodyTextSample: (document.body?.innerText || '').slice(0, 400),
    }));
    res.json({ profile: id, ...info });
  } catch (e) {
    res.status(500).json({ error: String(e.message || e) });
  }
});

// 从 OpenAI content 提取纯文本 (content 可能是 string 或 [{type:'text',text},{type:'image_url',...}] 数组)
// 图片部分暂时忽略 (vision 输入后续支持), 先返回文字 + 标记
function extractTextAndImages(content) {
  if (typeof content === 'string') return { text: content, imageUrls: [] };
  if (!Array.isArray(content)) return { text: String(content || ''), imageUrls: [] };
  const texts = [];
  const imageUrls = [];
  for (const part of content) {
    if (!part || typeof part !== 'object') continue;
    if (part.type === 'text' && typeof part.text === 'string') {
      texts.push(part.text);
    } else if (part.type === 'image_url' && part.image_url && typeof part.image_url.url === 'string') {
      imageUrls.push(part.image_url.url);
    }
  }
  return { text: texts.join('\n'), imageUrls };
}

function getMessageText(m) {
  return extractTextAndImages(m.content).text;
}

// 上次请求失败 → OpenWebUI / newapi / bridge 自己会把错误占位符塞进对话历史 (role=assistant).
// 用户重新发消息时整段历史一起发回, Gemini 看到 "抱歉, 先前的回答中出现了错误..." 会被污染.
// 这里把历史里明显的错误占位 assistant 消息过滤掉, 末尾 user 消息(本次请求)绝不动.
const ERROR_HISTORY_PATTERNS = [
  /^抱歉.*(先前的回答|请尝试重新|重新生成|新开对话)/,
  /^❌.*(失败|错误|超时)/,
  /^⏳.*视频生成(已提交|中)/,
  /^openai[_-]error/i,
  /^An?\s+error\s+(occurred|happened)/i,
  /^Error[:：]\s/i,
  /^\{["']?error["']?\s*:/,
  /Sorry.*previous response.*error/i,
];
function sanitizeHistoryMessages(messages) {
  if (!Array.isArray(messages) || messages.length <= 1) return messages;
  const last = messages[messages.length - 1];
  const cleaned = messages.slice(0, -1).filter(m => {
    if (!m || m.role !== 'assistant') return true;     // user/system 保留
    const txt = (getMessageText(m) || '').trim();
    if (!txt) return false;                             // 空 assistant 丢掉
    if (txt.length > 400) return true;                  // 长正常回复, 不可能是错误占位
    return !ERROR_HISTORY_PATTERNS.some(re => re.test(txt));
  });
  if (cleaned.length !== messages.length - 1) {
    console.log(`[chat] sanitize history: dropped ${messages.length - 1 - cleaned.length} error-placeholder assistant msg(s)`);
  }
  return [...cleaned, last];
}

// 粗估 token 数 (New API 非流式路径需要真实 usage, 不然后台看不到输出 token 统计).
// CJK 1 char ≈ 1 token, 其他 ≈ 4 char/token. 宽松估算, 偏保守.
function estimateTokens(text) {
  if (!text) return 0;
  const s = String(text);
  let cjk = 0, other = 0;
  for (const ch of s) {
    const code = ch.codePointAt(0);
    if ((code >= 0x3040 && code <= 0x30FF) ||
        (code >= 0x3400 && code <= 0x9FFF) ||
        (code >= 0xAC00 && code <= 0xD7AF) ||
        (code >= 0xF900 && code <= 0xFAFF)) cjk++;
    else other++;
  }
  return cjk + Math.ceil(other / 4);
}

function estimatePromptTokens(messages) {
  let t = 0;
  for (const m of messages || []) t += estimateTokens(getMessageText(m));
  return t;
}

// 把 OpenAI 的 messages 数组拼成带上下文的单一 prompt.
// ★ 注意: 不在末尾追加任何中文指令 (比如"请回复最后一条"), 那会污染翻译/英文回答等语言意图.
// 靠对话历史本身的"用户:/助手:" 结构 + 最后一条消息的字面要求, 让模型自然理解任务.
function buildPromptFromMessages(messages) {
  if (!messages.length) return '';
  if (messages.length === 1) return getMessageText(messages[0]);
  const roleLabel = { user: 'User', assistant: 'Assistant', system: 'System' }; // 英文标签更语言中性
  const parts = [];
  for (const m of messages) {
    parts.push(`${roleLabel[m.role] || m.role}: ${getMessageText(m)}`);
  }
  return parts.join('\n\n');
}

// ★ OpenAI 兼容 TTS endpoint — 适配 OpenWebUI / Cursor / 其他客户端的"朗读"功能.
// 走 Gemini gemini-2.5-flash-preview-tts 模型 (chat 路径), 拿 audio URL → CDP 拉二进制 → 透传.
// 协议: https://platform.openai.com/docs/api-reference/audio/createSpeech
//   input: 文本; voice: 忽略 (Gemini 没暴露音色); response_format: 默认 mp3, 但实际跟 Gemini CDN 走
app.post('/v1/audio/speech', async (req, res) => {
  const t0 = Date.now();
  try {
    const body = req.body || {};
    const text = (body.input || '').toString().trim();
    if (!text) {
      return res.status(400).json({ error: { message: 'input text required', type: 'invalid_request' } });
    }
    if (text.length > 4000) {
      return res.status(400).json({ error: { message: 'input too long (>4000 chars), split into multiple calls', type: 'invalid_request' } });
    }
    // 强制用 Gemini TTS 模型, 忽略客户端传的 model (tts-1 / tts-1-hd 等 OpenAI 名字 bridge 不认识)
    const model = 'gemini-2.5-flash-preview-tts';
    console.log(`[tts] input="${text.slice(0, 50)}..." voice=${body.voice || 'default'} model=${model}`);

    // 借页面 → 调 chat 拿音频
    const sk = `tts-${Date.now()}-${Math.random().toString(36).slice(2)}`;
    const inst = await borrowPageLoose(sk);
    const result = await chatViaPage(inst.page, [{ role: 'user', content: text }], model, inst.profileId, sk);

    if (!result.audios || result.audios.length === 0) {
      console.warn(`[tts] no audio in response. text head: ${(result.text || '').slice(0, 200)}`);
      return res.status(502).json({
        error: { message: 'Gemini returned no audio. TTS model may be unavailable for this account or rate-limited.', type: 'tts_no_audio' },
      });
    }

    const audioUrl = result.audios[0].url;
    console.log(`[tts] got audio URL: ${audioUrl.slice(0, 100)} (${result.audios.length} total)`);

    // 用 CDP 拉音频 (复用 /images/:id 模式: 走浏览器栈带 cookie + 代理)
    const slot = inst.slots?.find(s => !s.busy) || inst.slots?.[0];
    if (!slot || !slot.cdp) {
      return res.status(500).json({ error: { message: 'no live slot for audio download', type: 'tts_error' } });
    }
    const frameTree = await slot.cdp.send('Page.getFrameTree');
    const loaded = await slot.cdp.send('Network.loadNetworkResource', {
      frameId: frameTree.frameTree.frame.id,
      url: audioUrl,
      options: { disableCache: false, includeCredentials: true },
    });
    const r = loaded.resource;
    if (!r.success || !r.stream) {
      console.warn(`[tts] CDP download fail netError=${r.netErrorName} status=${r.httpStatusCode}`);
      return res.status(502).json({
        error: { message: `audio download failed: ${r.netErrorName || 'unknown'}`, type: 'tts_error' },
      });
    }
    const chunks = [];
    while (true) {
      const part = await slot.cdp.send('IO.read', { handle: r.stream });
      chunks.push(part.base64Encoded ? Buffer.from(part.data, 'base64') : Buffer.from(part.data, 'utf8'));
      if (part.eof) break;
    }
    await slot.cdp.send('IO.close', { handle: r.stream });
    const audioBytes = Buffer.concat(chunks);
    const ct = (r.headers && (r.headers['Content-Type'] || r.headers['content-type'])) || 'audio/mpeg';

    console.log(`[tts] OK ${audioBytes.length} bytes in ${Date.now() - t0}ms (mime=${ct})`);
    res.setHeader('Content-Type', ct);
    res.setHeader('Cache-Control', 'no-cache');
    res.setHeader('X-Bridge-Audio-URL', audioUrl);  // 调试用
    res.send(audioBytes);
  } catch (e) {
    console.error('[tts] error', e);
    res.status(500).json({ error: { message: String(e.message || e), type: 'tts_error' } });
  }
});

app.post('/v1/chat/completions', async (req, res) => {
  const t0 = Date.now();
  // 这两个状态被 try 内启动 SSE 心跳, 也被 catch 兜底用 — 必须提到 try 外.
  let sseStarted = false;
  let heartbeatTimer = null;
  let model = req.body?.model || DEFAULT_MODEL;     // catch 也要 model 拼 SSE error chunk
  try {
    const messages = sanitizeHistoryMessages(req.body?.messages || []);
    const last = messages[messages.length - 1];
    if (!last) {
      return res.status(400).json({ error: { message: 'messages empty' } });
    }
    // 解析最后一条 content (可能是 string 或 OpenAI vision 数组)
    const lastParsed = extractTextAndImages(last.content);
    if (!lastParsed.text && lastParsed.imageUrls.length === 0) {
      return res.status(400).json({ error: { message: 'last message has neither text nor image' } });
    }
    if (lastParsed.imageUrls.length > 0) {
      console.log(`[chat] vision-in: ${lastParsed.imageUrls.length} image(s) will be uploaded to Gemini UI`);
    }
    model = req.body.model || DEFAULT_MODEL;
    // ★ Virtual model 自动路由 (像 Gemini 官网那样: 用户不用选具体模型, bridge 看 prompt 选).
    //   gemini       → 自动: 含图 = vision, "画图" = image-preview, "视频" = 视频路径, 否则 2.5-flash
    //   gemini-fast  → 2.0-flash (快速档)
    //   gemini-pro   → advanced (高级档)
    if (model === 'gemini' || model === 'gemini-auto') {
      const txt = lastParsed.text || '';
      if (lastParsed.imageUrls.length > 0)         model = 'gemini-2.5-flash';            // vision-in 走文本模型
      else if (detectVideoIntent(txt))             model = 'gemini-2.5-flash';            // 视频意图: 文本模型 + bridge 内部走视频路径
      else if (detectImageIntent(txt))             model = 'gemini-2.5-flash-image-preview'; // 画图意图
      else                                          model = 'gemini-2.5-flash';            // 默认文本
      console.log(`[chat] virtual model 'gemini' → ${model} (auto-routed by intent)`);
    } else if (model === 'gemini-fast')  model = 'gemini-2.0-flash';
    else if (model === 'gemini-pro')   model = 'gemini-advanced';
    const stream = !!req.body.stream;

    // DEBUG: 前 N 次请求打印 body top-level keys + chat_id 位置 (调 OpenWebUI 兼容用)
    if (DEBUG_LOG_REQ_COUNT > 0) {
      const keys = Object.keys(req.body || {});
      const cidHit = req.body?.chat_id || req.body?.chatId || req.body?.session_id || req.body?.metadata?.chat_id || null;
      console.log(`[chat:debug] body.keys=${JSON.stringify(keys)} chat_id=${cidHit || '(none)'} first_msg_head=${String(getMessageText(messages[0] || {})).slice(0, 80)}`);
      DEBUG_LOG_REQ_COUNT--;
    }

    // 短路 OpenWebUI 元任务 (title/tags/follow-up/autocompletion) - 不打 Gemini, 避免侧栏多窗口
    const firstText = messages[0] ? getMessageText(messages[0]) : '';
    const lastText = lastParsed.text || '';
    const metaTask = detectOpenWebUIMetaTask(firstText) || detectOpenWebUIMetaTask(lastText);
    if (metaTask) {
      console.log(`[chat] short-circuit OpenWebUI meta task: ${metaTask} (${Date.now() - t0}ms, no Gemini call)`);
      return sendMetaTaskStub(res, metaTask, model, stream);
    }

    // Session key: 优先 OpenWebUI chat_id, 回退首条消息哈希
    const sk = sessionKey(req.body);
    const existingConv = getConv(sk);
    console.log(`[chat] msgs=${messages.length} session=${sk} existingConv=${existingConv ? existingConv.convId : 'NEW'}`);

    // 路径预判: 文本(借页面不锁, 真并发) vs 画图/vision(锁 slot 独占 UI)
    const needsExclusive = IMAGE_MODELS.has(model) || detectImageIntent(lastParsed.text) || lastParsed.imageUrls.length > 0;

    // 请求类型分类 (用于 monitor 统计 — 当天调用了多少文本 / 图片 / 视频)
    const reqType = (() => {
      if (lastParsed.imageUrls.length > 0) return 'vision_in';   // 用户传图分析
      if (/video|imagine-video/i.test(model)) return 'video_gen'; // 视频模型
      if (IMAGE_MODELS.has(model)) return 'image_gen';
      if (detectImageIntent(lastParsed.text)) return 'image_gen';
      return 'text';
    })();

    // ★ 视频意图 → 强制开 SSE 心跳模式 (即使 stream=false 也强转), 避免 newapi/客户端
    // 在等 Veo 异步生成时 (2-5 min) 直接 timeout. 心跳用 SSE 注释 ": keepalive" 行,
    // 客户端解析器会忽略, 但 keep-alive 保住连接.
    const isVideoRequest = reqType === 'video_gen' || detectVideoIntent(lastParsed.text);
    const startSSEHeartbeat = (preludeText) => {
      if (sseStarted) return;
      sseStarted = true;
      res.setHeader('Content-Type', 'text/event-stream');
      res.setHeader('Cache-Control', 'no-cache');
      res.setHeader('Connection', 'keep-alive');
      res.setHeader('X-Accel-Buffering', 'no');   // 让 nginx/cloudflare/newapi 别 buffer
      if (typeof res.flushHeaders === 'function') res.flushHeaders();
      // 首块: 给客户端立刻可见的提示 (delta.content 会被 UI 渲染出来)
      if (preludeText) {
        const startId = `chatcmpl-${Date.now()}`;
        res.write(`data: ${JSON.stringify({
          id: startId, object: 'chat.completion.chunk', created: Math.floor(Date.now() / 1000), model,
          choices: [{ index: 0, delta: { role: 'assistant', content: preludeText }, finish_reason: null }],
        })}\n\n`);
      }
      // 每 10s 一个 SSE 注释心跳 (OpenAI 客户端 / newapi 都忽略, 仅维持 TCP)
      heartbeatTimer = setInterval(() => {
        try { res.write(`: keepalive ${Math.floor((Date.now() - t0) / 1000)}s\n\n`); }
        catch { /* 客户端断开 */ }
      }, 10000);
    };
    if (isVideoRequest) {
      console.log(`[chat] video intent detected → SSE heartbeat mode`);
      startSSEHeartbeat('⏳ 视频生成已提交，Veo 通常需要 2-5 分钟，请保持等待...\n\n');
    }

    // ★ 真流式: 纯文本路径 + stream=true → 边收 Gemini 边 SSE 推 (跟官网网页一样的体感).
    // 实测 Gemini StreamGenerate 是 chunked 传输但文本一次性发 (非 token-level 流), 我们做两件事:
    //   1) onStart: 第一个 wrb.fr 占位 block 到达 (~800ms) 立刻开 SSE 头, 客户端 UI 进入"接收中"
    //   2) onDelta: 大块文本到达时切 30 字小 chunk 快速 emit (TCP 自然 batch, 不加 sleep),
    //              让客户端 UI 渐进渲染 = Gemini 网页那种"打字"效果.
    // 图/视频/vision 不流式 (要做 UI/poll/upload 后处理). retry 一旦 onDelta 触发过, 不能再
    // 换 profile 重试 (会出现重复内容), 用 streamDeltaWritten 锁住.
    const useRealStream = stream && !needsExclusive && !isVideoRequest;
    let streamFirst = true;
    let streamDeltaWritten = false;
    let streamEmittedText = '';
    const streamId = `chatcmpl-${t0}`;
    const ensureSSE = () => {
      if (sseStarted) return;
      sseStarted = true;
      res.setHeader('Content-Type', 'text/event-stream');
      res.setHeader('Cache-Control', 'no-cache');
      res.setHeader('Connection', 'keep-alive');
      res.setHeader('X-Accel-Buffering', 'no');
      if (typeof res.flushHeaders === 'function') res.flushHeaders();
    };
    const writeDeltaChunk = (text, withRole) => {
      const delta = withRole ? { role: 'assistant', content: text } : { content: text };
      try {
        res.write(`data: ${JSON.stringify({
          id: streamId, object: 'chat.completion.chunk',
          created: Math.floor(t0 / 1000), model,
          choices: [{ index: 0, delta, finish_reason: null }],
        })}\n\n`);
      } catch { /* 客户端断开 */ }
    };
    const onStart = useRealStream ? () => {
      ensureSSE();
      // 占位空 chunk: OpenAI 客户端 / OpenWebUI 收到首块就进入"接收中"状态 (光标闪烁 / 加载条).
      writeDeltaChunk('', true);
      streamFirst = false;
    } : undefined;
    const onDelta = useRealStream ? async (deltaText) => {
      if (!deltaText) return;
      ensureSSE();
      streamDeltaWritten = true;
      streamEmittedText += deltaText;
      // 大块切小 + 块间微 sleep: 之前 14 块毫秒级连续 res.write → TCP Nagle 合并成一个包 →
      // 中间层 (gateway aiter_raw / cloudflare / OpenWebUI) 一次拿到全部 → UI 看起来一次性弹出.
      // 加 12ms sleep 让每块单独成包 → 客户端真渐进打字.
      // 200 字 ≈ 7 块 × 12ms ≈ 84ms 总打字时间, 用户感知"打字中"但不慢.
      if (deltaText.length > 30) {
        const pieces = deltaText.match(/[\s\S]{1,30}/g) || [deltaText];
        for (const p of pieces) {
          writeDeltaChunk(p, streamFirst);
          streamFirst = false;
          // 强制刷 socket + sleep 让 TCP 不合并
          if (typeof res.flush === 'function') { try { res.flush(); } catch {} }
          await new Promise(r => setTimeout(r, 12));
        }
      } else {
        writeDeltaChunk(deltaText, streamFirst);
        streamFirst = false;
        if (typeof res.flush === 'function') { try { res.flush(); } catch {} }
      }
    } : undefined;

    // fail-fast retry: 一次请求最多 2 个不同 profile (第一个挂就换下一个).
    // 对当前请求要快, 修复在后台异步.
    const triedProfiles = new Set();
    let inst, result;
    let chatStartT0;
    let lastErr;
    for (let attempt = 0; attempt < 2; attempt++) {
      // 选 slot (pickSlot/borrowPageLoose 已自带跳过 broken)
      try {
        if (needsExclusive) {
          inst = await pickInstance(sk);
        } else {
          inst = await borrowPageLoose(sk);
        }
      } catch (e) {
        lastErr = e;
        break;
      }
      if (triedProfiles.has(inst.profileId)) {
        // 同一 profile 不重试, 释放后退出
        if (needsExclusive) inst.busy = false;
        break;
      }
      triedProfiles.add(inst.profileId);
      console.log(`[chat] attempt ${attempt+1} profile=${inst.profileId.slice(0,6)} slot=${inst.slotIdx} ${needsExclusive ? 'EXCLUSIVE' : 'BORROW'}`);
      chatStartT0 = Date.now();
      try {
        result = await chatViaPage(inst.page, messages, model, inst.profileId, sk, { onStart, onDelta });
        // 成功 → 记 + 跳出
        const latency = Date.now() - chatStartT0;
        // 根据实际输出反推 type: multimodal 模型(gemini-2.0-flash 等)请求侧
        // 看不出意图, 出图/视频后回写真实分类, 不能让 image_gen 永远埋在 text 里.
        let actualType = reqType;
        if ((result.videos?.length || 0) > 0 || result.__videoAccepted) actualType = 'video_gen';
        else if (reqType === 'text') {
          if ((result.images?.length || 0) > 0) actualType = 'image_gen';
          else if ((result.audios?.length || 0) > 0) actualType = 'audio_gen';
        }
        // 视频是异步的 (Veo 5min 轮询). Gemini 接受请求那一刻已扣配额, 即使轮询拿不到真 URL,
        // 也按 "已发起 1 次视频生成" 计数, 不要让 5min 轮询超时把这次"已被接受"的动作丢掉.
        const out_videos = result.__videoAccepted
          ? Math.max(1, result.videos?.length || 0)
          : (result.videos?.length || 0);
        monitor.recordSuccess(inst.profileId, {
          model, latency_ms: latency, type: actualType,
          out_text_chars: result.text?.length || 0,
          out_images: result.images?.length || 0,
          out_videos,
          out_audios: result.audios?.length || 0,
        });
        if (needsExclusive) inst.busy = false;
        inst.lastUsedAt = Date.now();
        break;
      } catch (e) {
        lastErr = e;
        const latency = Date.now() - chatStartT0;
        const errType = monitor.classifyError(e, e?.responseBody);
        monitor.recordError(inst.profileId, errType, e.message, { model, latency_ms: latency, type: reqType });
        // 触发后台 heal (异步, 不 await)
        Promise.resolve(monitor.triggerHeal(inst.profileId, __healCtx)).catch(() => {});
        if (needsExclusive) inst.busy = false;
        inst.lastUsedAt = Date.now();
        // 立即换下一个 profile 重试 (sticky session 失效 → 强制换)
        if (sk) sessionSlotMap.delete(sk);
        console.warn(`[chat] attempt ${attempt+1} fail (${errType}): ${e.message} — try next profile`);
        // 不能 retry 的错误: model 不支持 / 客户端参数错 — 这些不是 profile 问题, 直接抛
        if (errType === 'unknown' && /no such model|invalid|bad request/i.test(e.message)) throw e;
        // 流式已经吐过 delta → 客户端能看到部分内容, 再换 profile 会重复. 抛出由外层 SSE 收尾.
        if (streamDeltaWritten) {
          console.warn(`[chat] mid-stream failure after delta sent, can't retry — abort with SSE error`);
          throw e;
        }
      }
    }
    if (!result) throw lastErr || new Error('chat failed: no profile available');

    const dtMs = Date.now() - t0;
    console.log(`[chat] profile=${inst.profileId} model=${model} text=${result.text.length}ch images=${result.images.length} ${dtMs}ms (attempts=${triedProfiles.size})`);

    // Rewrite 图片: 有占位符且 content 里能匹配到 → inline 替换;
    // 占位符不存在或不匹配 (新格式 0qiql-3 风占位符常错配) → fallback append 到末尾.
    // 最后一步: 清掉所有残留的 image_generation_content 原始 URL (含可选外括号), 避免显示 raw 链接.
    let content = result.text;
    const markdownImgs = [];
    for (const img of result.images) {
      if (!img.url) continue;
      const id = registerImage(img.url, inst.profileId);
      const proxyURL = `${PUBLIC_BASE}/images/${id}`;
      const md = `![image](${proxyURL})`;
      if (img.placeholder && content.includes(img.placeholder)) {
        content = content.split(img.placeholder).join(md);
      } else {
        markdownImgs.push(md);
      }
    }
    // 清掉残留 raw URL (`(http://googleusercontent.com/image_generation_content/xxx)` 这种)
    content = content.replace(
      /\(?\s*https?:\/\/(?:[a-z0-9.-]+\.)?googleusercontent\.com\/image_generation_content\/[\w-]+\s*\)?/gi,
      ''
    ).replace(/\s+\n/g, '\n').trim();
    if (markdownImgs.length > 0) {
      content = (content ? content + '\n\n' : '') + markdownImgs.join('\n\n');
    }
    // 视频 / 音频: 直接用 Gemini CDN URL (不走 bridge 代理, Google CDN 通常无鉴权直连)
    if (result.videos?.length) {
      const videoMd = result.videos.map(v => `\n\n<video src="${v.url}" controls></video>`).join('');
      content = (content || '') + videoMd;
      console.log(`[chat] videos=${result.videos.length}`);
    }
    if (result.audios?.length) {
      const audioMd = result.audios.map(a => `\n\n<audio src="${a.url}" controls></audio>`).join('');
      content = (content || '') + audioMd;
      console.log(`[chat] audios=${result.audios.length}`);
    }
    const promptTokens = estimatePromptTokens(messages);
    const completionTokens = estimateTokens(content);
    const completion = {
      id: `chatcmpl-${Date.now()}`,
      object: 'chat.completion',
      created: Math.floor(Date.now() / 1000),
      model,
      choices: [{
        index: 0,
        message: { role: 'assistant', content },
        finish_reason: 'stop',
      }],
      usage: {
        prompt_tokens: promptTokens,
        completion_tokens: completionTokens,
        total_tokens: promptTokens + completionTokens,
      },
    };

    // SSE 已开 (视频心跳 OR 真流式) → SSE 收尾, 只补 tail diff 不重发已 emit 内容.
    // - 视频心跳: streamEmittedText='', tail=完整 content (跟原行为一致)
    // - 真流式: streamEmittedText 已包含大部分 Gemini 文本, tail=图片/视频 markdown 附加
    if (sseStarted) {
      if (heartbeatTimer) { clearInterval(heartbeatTimer); heartbeatTimer = null; }
      const tail = content.length > streamEmittedText.length
        ? content.slice(streamEmittedText.length)
        : '';
      if (tail) {
        const tailDelta = streamFirst
          ? { role: 'assistant', content: tail }
          : { content: tail };
        res.write(`data: ${JSON.stringify({
          id: completion.id, object: 'chat.completion.chunk', created: completion.created, model,
          choices: [{ index: 0, delta: tailDelta, finish_reason: null }],
        })}\n\n`);
      }
      res.write(`data: ${JSON.stringify({
        id: completion.id, object: 'chat.completion.chunk', created: completion.created, model,
        choices: [{ index: 0, delta: {}, finish_reason: 'stop' }],
        usage: completion.usage,
      })}\n\n`);
      res.write('data: [DONE]\n\n');
      return res.end();
    }

    // ★ 流式但 Gemini 后端没真流 (实测 Gemini StreamGenerate 是 ~6s 沉默 + 一次性发完整 700+ 字,
    // 网页那个"打字效果"是前端 JS 模拟). 我们也在 bridge 端模拟: 把完整 content 快速切小块 SSE 推,
    // 让客户端 UI 立即开始渲染, 看上去像打字. 不加 sleep — 让 TCP/HTTP 自然分块, 总耗时几乎不增.
    if (useRealStream && stream && content) {
      res.setHeader('Content-Type', 'text/event-stream');
      res.setHeader('Cache-Control', 'no-cache');
      res.setHeader('Connection', 'keep-alive');
      res.setHeader('X-Accel-Buffering', 'no');
      if (typeof res.flushHeaders === 'function') res.flushHeaders();
      // 切 30 字/块 — 600 字 ≈ 20 块, 客户端 UI 渐进渲染.
      const chunks = content.match(/[\s\S]{1,30}/g) || [content];
      let isFirst = true;
      for (const c of chunks) {
        const delta = isFirst ? { role: 'assistant', content: c } : { content: c };
        isFirst = false;
        try {
          res.write(`data: ${JSON.stringify({
            id: completion.id, object: 'chat.completion.chunk', created: completion.created, model,
            choices: [{ index: 0, delta, finish_reason: null }],
          })}\n\n`);
        } catch { break; }
      }
      res.write(`data: ${JSON.stringify({
        id: completion.id, object: 'chat.completion.chunk', created: completion.created, model,
        choices: [{ index: 0, delta: {}, finish_reason: 'stop' }],
        usage: completion.usage,
      })}\n\n`);
      res.write('data: [DONE]\n\n');
      return res.end();
    }

    if (!stream) return res.json(completion);

    // 假流式 SSE: bridge 是等 Gemini 完整响应才返, 没法真流. 但客户端要的是 SSE 协议,
    // 所以直接 1 块发完整 content + finish_reason, 不切碎 + 不加 sleep — 凭空延迟
    // 1500 字 = 50 块 × 20ms = 1s, 用户感觉 "比官网慢 2 秒" 主要就是这里.
    res.setHeader('Content-Type', 'text/event-stream');
    res.setHeader('Cache-Control', 'no-cache');
    res.setHeader('Connection', 'keep-alive');
    res.setHeader('X-Accel-Buffering', 'no');
    res.write(`data: ${JSON.stringify({
      id: completion.id, object: 'chat.completion.chunk', created: completion.created, model,
      choices: [{ index: 0, delta: { role: 'assistant', content }, finish_reason: null }],
    })}\n\n`);
    res.write(`data: ${JSON.stringify({
      id: completion.id, object: 'chat.completion.chunk', created: completion.created, model,
      choices: [{ index: 0, delta: {}, finish_reason: 'stop' }],
      usage: completion.usage,
    })}\n\n`);
    res.write('data: [DONE]\n\n');
    res.end();
  } catch (e) {
    console.error('[chat] error', e);
    if (heartbeatTimer) { clearInterval(heartbeatTimer); heartbeatTimer = null; }
    if (sseStarted) {
      // SSE 头已发 → 不能再 status(500), 用 SSE 错误 chunk 收尾让客户端拿到错误信息
      try {
        res.write(`data: ${JSON.stringify({
          id: `chatcmpl-${Date.now()}`, object: 'chat.completion.chunk',
          created: Math.floor(Date.now() / 1000), model,
          choices: [{ index: 0, delta: { content: `\n\n❌ 视频生成失败: ${String(e.message || e)}` }, finish_reason: 'stop' }],
        })}\n\n`);
        res.write('data: [DONE]\n\n');
      } catch {}
      return res.end();
    }
    res.status(500).json({ error: { message: String(e.message || e), type: 'bridge_error' } });
  }
});

app.get('/v1/models', (_, res) => {
  // 友好别名 (像 Gemini 官网那样: 一个 model 自动判断意图分发).
  // - gemini      → 自动路由 (画图/视频意图 → 对应模型, 否则 2.5-flash)
  // - gemini-fast → 快速 (= 2.0-flash, 最快)
  // - gemini-pro  → 高级 (= advanced, 推理能力强)
  // 同时保留所有原始 model 名给"专家用户"显式选用.
  const models = [
    'gemini',                                     // virtual: 自动路由
    'gemini-fast',                                // alias: 2.0-flash
    'gemini-pro',                                 // alias: advanced
    'gemini-2.0-flash', 'gemini-2.5-flash', 'gemini-2.5-flash-preview-04-17',
    'gemini-2.5-flash-preview-05-20', 'gemini-2.5-flash-preview-09-2025',
    'gemini-2.5-flash-image-preview', 'gemini-3-pro-image-preview-11-2025',
    'gemini-advanced', 'gemini-2.5-flash-preview-tts', 'gemini-3-flash-preview',
    'gemini-apps-while-signed-out',
  ];
  res.json({ object: 'list', data: models.map(id => ({ id, object: 'model', owned_by: 'google-web' })) });
});

// ============================================================
// /v1/responses (OpenAI Responses API 兼容层 — 给 codex CLI 用)
// ------------------------------------------------------------
// codex CLI 0.125+ 砍了 wire_api="chat", 强制走 Responses API.
// 这层把 Responses 请求翻译成内部 fetch 到 /v1/chat/completions, 再把
// 响应 / SSE 翻译回 Responses 事件流. tools 字段保留透传 (gemini web 当前
// 不真支持 function calling, 但有则传, 不报错).
// ============================================================

function _responsesInputToChatMessages(input, instructions) {
  const msgs = [];
  if (instructions) msgs.push({ role: 'system', content: String(instructions) });
  if (typeof input === 'string') {
    msgs.push({ role: 'user', content: input });
    return msgs;
  }
  if (!Array.isArray(input)) return msgs;
  for (const item of input) {
    if (!item || typeof item !== 'object') continue;
    const t = item.type || 'message';
    if (t === 'message') {
      // Responses API 用 "developer" 代替老的 "system"; chat completions
      // (DeepSeek/OpenAI 旧版) 仍只认 system/user/assistant/tool, 归一化掉.
      let role = item.role || 'user';
      if (role === 'developer') role = 'system';
      let content = item.content;
      if (Array.isArray(content)) {
        const hasImage = content.some(p => p && (p.type === 'input_image' || p.type === 'image_url'));
        if (hasImage) {
          content = content.map(p => {
            if (!p) return null;
            if (p.type === 'input_text' || p.type === 'output_text' || p.type === 'text') return { type: 'text', text: p.text || '' };
            if (p.type === 'input_image') {
              const url = typeof p.image_url === 'string' ? p.image_url : (p.image_url && p.image_url.url) || '';
              return { type: 'image_url', image_url: { url } };
            }
            return null;
          }).filter(Boolean);
        } else {
          content = content.map(p => p && (p.text || '')).filter(Boolean).join('');
        }
      }
      msgs.push({ role, content: content == null ? '' : content });
    } else if (t === 'function_call') {
      const newCall = {
        id: item.call_id || item.id,
        type: 'function',
        function: { name: item.name, arguments: item.arguments || '' },
      };
      // ★ 合并连续 function_call 到同一个 assistant 消息 (parallel tool calls).
      // OpenAI/DeepSeek Chat 期望: 1 条 assistant {tool_calls:[A,B,C]} 后跟 N 条
      // tool 消息. 拆成 N 条 assistant 各带 1 个 tool_call 会触发 400:
      // "an assistant message with tool_calls must be followed by tool messages
      //  responding to each tool_call_id".
      const last = msgs[msgs.length - 1];
      if (last && last.role === 'assistant' && Array.isArray(last.tool_calls) && last.content == null) {
        last.tool_calls.push(newCall);
      } else {
        msgs.push({ role: 'assistant', content: null, tool_calls: [newCall] });
      }
    } else if (t === 'function_call_output') {
      msgs.push({
        role: 'tool',
        tool_call_id: item.call_id,
        content: typeof item.output === 'string' ? item.output : JSON.stringify(item.output),
      });
    }
    // reasoning / web_search_call 等其他 type 暂时忽略
  }

  // ★ 重排 + 修复 tool 消息. OpenAI/DeepSeek Chat 严格要求:
  //   - 每个 {role:'tool', tool_call_id:X} 必须紧跟在带匹配 tool_calls=[{id:X,...}]
  //     的 assistant 消息之后
  //   - assistant.tool_calls 里每个 call_id 必须有对应 tool 消息
  // codex 实际发的 Responses input 可能 (a) tool_call 和 output 中间夹 assistant
  // 文本; (b) 用户拒绝某个 tool 导致 output 缺失; (c) 出现孤儿 tool. 都修一下:
  //   1. 把所有 tool 消息按 tool_call_id 建查找表
  //   2. 重新走 msgs, 跳过原位 tool 消息; 遇到 assistant.tool_calls 时把对应
  //      tool 消息按 tool_calls 顺序紧贴 emit
  //   3. 缺的 tool 用占位补 (拒绝/中断场景)
  //   4. 没匹配 assistant.tool_calls 的孤儿 tool 直接丢掉
  const toolByCallId = new Map();
  for (const m of msgs) {
    if (m.role === 'tool' && m.tool_call_id) toolByCallId.set(m.tool_call_id, m);
  }
  const repaired = [];
  for (const m of msgs) {
    if (m.role === 'tool') continue;        // 原位 tool 不 emit, 后面按 tool_calls 顺序补
    repaired.push(m);
    if (m.role !== 'assistant' || !Array.isArray(m.tool_calls) || m.tool_calls.length === 0) continue;
    for (const tc of m.tool_calls) {
      if (!tc.id) continue;
      const result = toolByCallId.get(tc.id);
      if (result) {
        repaired.push(result);
        toolByCallId.delete(tc.id);
      } else {
        repaired.push({
          role: 'tool',
          tool_call_id: tc.id,
          content: '(no output: tool call was not completed)',
        });
      }
    }
  }
  // toolByCallId 里剩下的就是孤儿 (没匹配 assistant.tool_calls), 丢掉
  return repaired;
}

function _responsesToolsToChat(tools) {
  if (!Array.isArray(tools)) return undefined;
  const out = [];
  for (const t of tools) {
    if (!t) continue;
    if (t.type === 'function') {
      // Responses 是 flat: {type, name, description, parameters, strict}
      // Chat 套一层: {type, function: {name, description, parameters, strict}}
      out.push({
        type: 'function',
        function: {
          name: t.name,
          description: t.description,
          parameters: t.parameters,
          strict: t.strict,
        },
      });
    }
    // local_shell / web_search 等 codex 内置 tool type 跳过 (chat 不认识)
  }
  return out.length ? out : undefined;
}

app.post('/v1/responses', async (req, res) => {
  const t0 = Date.now();
  const body = req.body || {};
  const stream = !!body.stream;
  const reqModel = body.model || DEFAULT_MODEL;
  const respId = `resp_${Date.now()}_${Math.random().toString(36).slice(2, 10)}`;
  const msgId = `msg_${Date.now()}_${Math.random().toString(36).slice(2, 10)}`;
  const createdAt = Math.floor(Date.now() / 1000);

  console.log(`[/v1/responses] model=${reqModel} stream=${stream} input_items=${Array.isArray(body.input) ? body.input.length : (typeof body.input)}`);

  const writeEvent = (event, data) => {
    res.write(`event: ${event}\n`);
    res.write(`data: ${JSON.stringify(data)}\n\n`);
  };

  try {
    const messages = _responsesInputToChatMessages(body.input, body.instructions);
    const tools = _responsesToolsToChat(body.tools);
    const chatBody = {
      model: reqModel,
      messages,
      stream,
      ...(tools ? { tools } : {}),
      ...(body.tool_choice ? { tool_choice: body.tool_choice } : {}),
      ...(body.temperature !== undefined ? { temperature: body.temperature } : {}),
      ...(body.max_output_tokens !== undefined ? { max_tokens: body.max_output_tokens } : {}),
    };

    // 后端路由: 按 model 名前缀分发. deepseek-* 直连 DeepSeek API (原生 function
    // calling, 给 codex agent 用); 其他走本机 Gemini Web bridge.
    let upstreamUrl, upstreamAuth;
    if (typeof reqModel === 'string' && reqModel.startsWith('deepseek')) {
      const dsKey = process.env.DEEPSEEK_API_KEY;
      if (!dsKey) {
        return res.status(500).json({ error: { message: 'DEEPSEEK_API_KEY env var not set on bridge host', type: 'config_error' } });
      }
      upstreamUrl = 'https://api.deepseek.com/v1/chat/completions';
      upstreamAuth = `Bearer ${dsKey}`;
    } else {
      upstreamUrl = `http://127.0.0.1:${PORT}/v1/chat/completions`;
      upstreamAuth = req.headers.authorization || '';
    }
    console.log(`[/v1/responses] upstream=${upstreamUrl.startsWith('http://127') ? 'local-gemini' : 'deepseek'}`);

    const upstreamResp = await fetch(upstreamUrl, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        ...(upstreamAuth ? { Authorization: upstreamAuth } : {}),
      },
      body: JSON.stringify(chatBody),
    });

    if (!stream) {
      if (!upstreamResp.ok) {
        const errText = await upstreamResp.text();
        return res.status(upstreamResp.status).type('application/json').send(errText);
      }
      const chatJson = await upstreamResp.json();
      const choice = chatJson.choices?.[0] || {};
      const m = choice.message || {};
      const output = [];
      if (m.content) {
        output.push({
          type: 'message', id: msgId, role: 'assistant', status: 'completed',
          content: [{ type: 'output_text', text: String(m.content), annotations: [] }],
        });
      }
      if (Array.isArray(m.tool_calls)) {
        for (const tc of m.tool_calls) {
          output.push({
            type: 'function_call',
            id: `fc_${tc.id || Math.random().toString(36).slice(2, 10)}`,
            call_id: tc.id,
            name: tc.function?.name,
            arguments: tc.function?.arguments || '',
            status: 'completed',
          });
        }
      }
      const resp = {
        id: respId, object: 'response', created_at: createdAt,
        model: chatJson.model || reqModel, status: 'completed', output,
        usage: chatJson.usage ? {
          input_tokens: chatJson.usage.prompt_tokens || 0,
          output_tokens: chatJson.usage.completion_tokens || 0,
          total_tokens: chatJson.usage.total_tokens || 0,
        } : undefined,
      };
      console.log(`[/v1/responses] non-stream done ${Date.now() - t0}ms output=${output.length}`);
      return res.json(resp);
    }

    // ===== 流式: chat SSE → responses SSE 事件序列 =====
    res.setHeader('Content-Type', 'text/event-stream');
    res.setHeader('Cache-Control', 'no-cache');
    res.setHeader('Connection', 'keep-alive');
    res.setHeader('X-Accel-Buffering', 'no');
    if (typeof res.flushHeaders === 'function') res.flushHeaders();

    const baseResp = {
      id: respId, object: 'response', created_at: createdAt, model: reqModel,
      status: 'in_progress', output: [],
    };
    writeEvent('response.created', { type: 'response.created', response: baseResp });
    writeEvent('response.in_progress', { type: 'response.in_progress', response: baseResp });

    if (!upstreamResp.ok || !upstreamResp.body) {
      const errText = upstreamResp.body ? await upstreamResp.text().catch(() => '') : '';
      writeEvent('response.failed', {
        type: 'response.failed',
        response: { ...baseResp, status: 'failed', error: { message: `upstream ${upstreamResp.status}: ${errText.slice(0, 200)}` } },
      });
      return res.end();
    }

    let textStarted = false;
    let textBuf = '';
    let textOutputIndex = -1;
    let nextOutputIndex = 0;
    const toolCalls = new Map(); // idx -> { outIdx, fcId, callId, name, args }
    let usage = null;
    let modelEcho = reqModel;

    const startTextItem = () => {
      if (textStarted) return;
      textStarted = true;
      textOutputIndex = nextOutputIndex++;
      writeEvent('response.output_item.added', {
        type: 'response.output_item.added',
        output_index: textOutputIndex,
        item: { type: 'message', id: msgId, role: 'assistant', status: 'in_progress', content: [] },
      });
      writeEvent('response.content_part.added', {
        type: 'response.content_part.added',
        item_id: msgId, output_index: textOutputIndex, content_index: 0,
        part: { type: 'output_text', text: '', annotations: [] },
      });
    };

    const reader = upstreamResp.body.getReader();
    const decoder = new TextDecoder();
    let buffer = '';

    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      let nlIdx;
      while ((nlIdx = buffer.indexOf('\n\n')) !== -1) {
        const block = buffer.slice(0, nlIdx);
        buffer = buffer.slice(nlIdx + 2);
        const dataLines = block.split('\n').filter(l => l.startsWith('data: ')).map(l => l.slice(6));
        if (dataLines.length === 0) continue;
        const data = dataLines.join('\n').trim();
        if (data === '[DONE]') continue;
        let chunk;
        try { chunk = JSON.parse(data); } catch { continue; }
        if (chunk.model) modelEcho = chunk.model;
        if (chunk.usage) usage = chunk.usage;
        const choice = chunk.choices?.[0];
        if (!choice) continue;
        const delta = choice.delta || {};
        if (typeof delta.content === 'string' && delta.content.length > 0) {
          startTextItem();
          textBuf += delta.content;
          writeEvent('response.output_text.delta', {
            type: 'response.output_text.delta',
            item_id: msgId, output_index: textOutputIndex, content_index: 0,
            delta: delta.content,
          });
        }
        if (Array.isArray(delta.tool_calls)) {
          for (const tcDelta of delta.tool_calls) {
            const k = tcDelta.index ?? 0;
            let tc = toolCalls.get(k);
            if (!tc) {
              tc = {
                outIdx: nextOutputIndex++,
                fcId: `fc_${Date.now()}_${k}`,
                callId: tcDelta.id || `call_${Date.now()}_${k}`,
                name: tcDelta.function?.name || '',
                args: '',
              };
              toolCalls.set(k, tc);
              writeEvent('response.output_item.added', {
                type: 'response.output_item.added',
                output_index: tc.outIdx,
                item: { type: 'function_call', id: tc.fcId, call_id: tc.callId, name: tc.name, arguments: '', status: 'in_progress' },
              });
            }
            if (tcDelta.id && !tc.callId.startsWith('call_')) tc.callId = tcDelta.id;
            else if (tcDelta.id) tc.callId = tcDelta.id;
            if (tcDelta.function?.name && !tc.name) tc.name = tcDelta.function.name;
            if (tcDelta.function?.arguments) {
              tc.args += tcDelta.function.arguments;
              writeEvent('response.function_call_arguments.delta', {
                type: 'response.function_call_arguments.delta',
                item_id: tc.fcId, output_index: tc.outIdx,
                delta: tcDelta.function.arguments,
              });
            }
          }
        }
      }
    }

    const finalOutput = [];
    if (textStarted) {
      writeEvent('response.output_text.done', {
        type: 'response.output_text.done',
        item_id: msgId, output_index: textOutputIndex, content_index: 0, text: textBuf,
      });
      writeEvent('response.content_part.done', {
        type: 'response.content_part.done',
        item_id: msgId, output_index: textOutputIndex, content_index: 0,
        part: { type: 'output_text', text: textBuf, annotations: [] },
      });
      const completedItem = {
        type: 'message', id: msgId, role: 'assistant', status: 'completed',
        content: [{ type: 'output_text', text: textBuf, annotations: [] }],
      };
      writeEvent('response.output_item.done', {
        type: 'response.output_item.done',
        output_index: textOutputIndex, item: completedItem,
      });
      finalOutput.push(completedItem);
    }
    for (const tc of toolCalls.values()) {
      writeEvent('response.function_call_arguments.done', {
        type: 'response.function_call_arguments.done',
        item_id: tc.fcId, output_index: tc.outIdx, arguments: tc.args,
      });
      const fcItem = {
        type: 'function_call', id: tc.fcId, call_id: tc.callId,
        name: tc.name, arguments: tc.args, status: 'completed',
      };
      writeEvent('response.output_item.done', {
        type: 'response.output_item.done',
        output_index: tc.outIdx, item: fcItem,
      });
      finalOutput.push(fcItem);
    }

    const finalResp = {
      id: respId, object: 'response', created_at: createdAt, model: modelEcho,
      status: 'completed', output: finalOutput,
      usage: usage ? {
        input_tokens: usage.prompt_tokens || 0,
        output_tokens: usage.completion_tokens || 0,
        total_tokens: usage.total_tokens || 0,
      } : undefined,
    };
    writeEvent('response.completed', { type: 'response.completed', response: finalResp });
    console.log(`[/v1/responses] stream done ${Date.now() - t0}ms text=${textBuf.length}ch toolCalls=${toolCalls.size}`);
    return res.end();
  } catch (e) {
    console.error('[/v1/responses] error', e);
    if (!res.headersSent) {
      return res.status(500).json({ error: { message: String(e.message || e), type: 'bridge_error' } });
    }
    try {
      writeEvent('response.failed', {
        type: 'response.failed',
        response: { id: respId, status: 'failed', error: { message: String(e.message || e) } },
      });
      res.end();
    } catch {}
  }
});

// ============================================================
// Cloudflared 看门狗: 每 30s 检查公网 URL 健康, 2 次连续失败则杀+重启 cloudflared.
// 原因: cloudflared 跑 >24h tunnel 状态偶尔紊乱, 对外 530 但本地 bridge 正常.
// 可关闭: CF_WATCHDOG=false
// ============================================================
const WATCHDOG_ENABLED = process.env.CF_WATCHDOG !== 'false';
const WATCHDOG_URL = PUBLIC_BASE && PUBLIC_BASE.startsWith('http') ? `${PUBLIC_BASE}/health` : null;
const CLOUDFLARED_PATH = process.env.CLOUDFLARED_PATH || 'C:\\cloudflared\\cloudflared.exe';
const CLOUDFLARED_CONFIG = process.env.CLOUDFLARED_CONFIG || 'C:\\Users\\li\\.cloudflared\\config.yml';
const CLOUDFLARED_TUNNEL = process.env.CLOUDFLARED_TUNNEL || 'gemini-bridge';
let watchdogFails = 0;
let watchdogLastRestart = 0;

async function checkPublicHealth() {
  if (!WATCHDOG_URL) return { ok: true, reason: 'no PUBLIC_BASE' };
  try {
    const ctrl = new AbortController();
    const timer = setTimeout(() => ctrl.abort(), 8000);
    const resp = await fetch(WATCHDOG_URL, { signal: ctrl.signal });
    clearTimeout(timer);
    if (!resp.ok) return { ok: false, reason: `status ${resp.status}` };
    return { ok: true };
  } catch (e) {
    return { ok: false, reason: e.name === 'AbortError' ? 'timeout 8s' : (e.message || String(e)) };
  }
}

async function restartCloudflared() {
  const now = Date.now();
  if (now - watchdogLastRestart < 60_000) {
    console.warn(`[watchdog] skip restart (last attempt ${Math.round((now - watchdogLastRestart) / 1000)}s ago)`);
    return;
  }
  watchdogLastRestart = now;
  console.warn(`[watchdog] RESTARTING cloudflared (${CLOUDFLARED_TUNNEL})`);
  const cp = await import('node:child_process');
  await new Promise(resolve => {
    cp.exec('taskkill /IM cloudflared.exe /F', () => resolve());
  });
  await new Promise(r => setTimeout(r, 2000));
  const proc = cp.spawn(CLOUDFLARED_PATH, ['tunnel', '--config', CLOUDFLARED_CONFIG, 'run', CLOUDFLARED_TUNNEL], {
    detached: true,
    stdio: 'ignore',
    windowsHide: true,
  });
  proc.unref();
  console.log(`[watchdog] spawned cloudflared pid=${proc.pid}`);
}

if (WATCHDOG_ENABLED && WATCHDOG_URL) {
  console.log(`[watchdog] enabled, polling ${WATCHDOG_URL} every 30s`);
  setInterval(async () => {
    const r = await checkPublicHealth();
    if (r.ok) {
      if (watchdogFails > 0) console.log(`[watchdog] recovered after ${watchdogFails} fails`);
      watchdogFails = 0;
      return;
    }
    watchdogFails++;
    console.warn(`[watchdog] check fail #${watchdogFails}: ${r.reason}`);
    if (watchdogFails >= 2) {
      await restartCloudflared().catch(e => console.error(`[watchdog] restart error: ${e.message}`));
      watchdogFails = 0;
    }
  }, 30_000);
}

// 全局崩溃兜底 (之前 "no StreamGenerate in 60s" unhandled rejection 把 node 干挂了)
process.on('unhandledRejection', (reason, p) => {
  console.warn(`[bridge] unhandledRejection (caught): ${reason?.message || reason}`);
});
process.on('uncaughtException', (err) => {
  console.error(`[bridge] uncaughtException (caught): ${err?.message || err}`);
});

// 挂 admin 路由 (/admin/login, /admin, /admin/api/*) — 在 listen 之前, 确保已注册
__attachAdmin(app);

app.listen(PORT, () => {
  console.log(`[bridge] listening on http://127.0.0.1:${PORT}`);
  console.log(`[bridge] profiles: ${PROFILE_IDS.length ? PROFILE_IDS.join(', ') : '(none — manage via /admin)'}`);
  console.log(`[bridge] headless: ${HEADLESS}`);
  console.log(`[bridge] admin URL: ${PUBLIC_BASE}/admin/login (env ADMIN_PASSWORD ${process.env.ADMIN_PASSWORD ? '已配' : '✘ 未配'})`);
});

// 优雅退出
process.on('SIGINT', async () => {
  console.log('\n[bridge] closing...');
  for (const [id, inst] of instances) {
    try { await inst.browser.close(); } catch {}
  }
  process.exit(0);
});
