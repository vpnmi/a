// ============================================================
// gemini-bridge admin module
//
// 提供:
//   - /admin/login (HTML 登录页) + POST /admin/login (验密码 → session cookie)
//   - /admin (主管理页 HTML)
//   - /admin/api/* (JSON API: Bit 浏览器增删改查 / 启动 / 关闭 / 自动登录)
//   - 中间件 requireAdmin: 把指定的现有端点加 admin 鉴权
//
// 数据持久化: bridge-admin.json (放 bridge.js 同级目录)
//   存账号元数据 (email/password/totp/notes 等), Bit profile 列表实时调 Bit API 拉.
//
// 鉴权:
//   ADMIN_PASSWORD env (PBKDF2 hash 比对) + cookie session_token (24h, fs 存 sessions)
// ============================================================

import crypto from 'node:crypto';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { chromium } from 'playwright';
import express from 'express';
import { getStore, saveStore } from './store.js';
import * as monitor from './monitor.js';

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);

// store/persist 透到旧代码 (老变量名向后兼容)
const store = getStore();
function persist() { saveStore(); }

// ============================================================
// 密码 hash + session
// ============================================================
function hashPassword(plain) {
  const salt = crypto.randomBytes(16);
  const hash = crypto.pbkdf2Sync(plain, salt, 100_000, 32, 'sha256');
  return `pbkdf2$${salt.toString('hex')}$${hash.toString('hex')}`;
}

function verifyPassword(plain, encoded) {
  if (!encoded || !encoded.startsWith('pbkdf2$')) return false;
  const [, saltHex, hashHex] = encoded.split('$');
  const salt = Buffer.from(saltHex, 'hex');
  const expected = Buffer.from(hashHex, 'hex');
  const got = crypto.pbkdf2Sync(plain, salt, 100_000, 32, 'sha256');
  return crypto.timingSafeEqual(got, expected);
}

const SESSION_TTL_MS = 24 * 60 * 60 * 1000;

function newSession() {
  const token = crypto.randomBytes(32).toString('hex');
  store.sessions[token] = { createdAt: Date.now(), expiresAt: Date.now() + SESSION_TTL_MS };
  persist();
  return token;
}

function isValidSession(token) {
  if (!token) return false;
  const s = store.sessions[token];
  if (!s) return false;
  if (s.expiresAt < Date.now()) {
    delete store.sessions[token];
    persist();
    return false;
  }
  return true;
}

function revokeSession(token) {
  if (token && store.sessions[token]) {
    delete store.sessions[token];
    persist();
  }
}

// 定期清过期 session
setInterval(() => {
  const now = Date.now();
  let dirty = false;
  for (const [t, s] of Object.entries(store.sessions)) {
    if (s.expiresAt < now) { delete store.sessions[t]; dirty = true; }
  }
  if (dirty) persist();
}, 60 * 60 * 1000).unref?.();

// ============================================================
// Cookie 解析
// ============================================================
function parseCookies(req) {
  const out = {};
  const raw = req.headers.cookie || '';
  raw.split(';').forEach(part => {
    const idx = part.indexOf('=');
    if (idx < 0) return;
    const k = part.slice(0, idx).trim();
    const v = part.slice(idx + 1).trim();
    if (k) out[k] = decodeURIComponent(v);
  });
  return out;
}

// ============================================================
// 中间件 — 必须 admin 才能调
// ============================================================
function requireAdmin(req, res, next) {
  const cookies = parseCookies(req);
  if (isValidSession(cookies.admin_session)) return next();
  // 浏览器 (HTML 期望) 跳登录页, API 期望 401 JSON
  if ((req.headers.accept || '').includes('text/html')) {
    return res.redirect('/admin/login');
  }
  res.status(401).json({ error: 'admin auth required', login: '/admin/login' });
}

// ============================================================
// Bit Browser API 客户端 (复用 bridge.js 的 BIT_API_URL env)
// ============================================================
const BIT_API_URL = process.env.BIT_API_URL || 'http://127.0.0.1:54345';

export async function bitCall(p, body) {
  const r = await fetch(`${BIT_API_URL}${p}`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body ?? {}),
  });
  const j = await r.json().catch(() => ({}));
  if (!r.ok || j.success === false) {
    const msg = j.msg || j.message || JSON.stringify(j);
    throw new Error(`Bit API ${p}: ${msg}`);
  }
  return j.data ?? j;
}

// ============================================================
// 自动登录 (Playwright 接管 Bit 已开浏览器, 找输入框填邮箱密码)
// 支持: Google (gemini.google.com 走 accounts.google.com), Anthropic (claude.ai),
//       OpenAI (chatgpt.com). 不同站点 selector 不同, 用 platform 字段判断.
//
// 注意: Google 反 bot, 即使 Bit Browser 指纹真实, 频繁脚本登录仍可能触发风控.
// 推荐: 第一次登录手动走, 之后 cookie 持续, 这里的 auto-login 主要用于:
//   - cookie 过期重登
//   - 2FA TOTP 自动填 (用户密码已对, 只剩 6 位码)
// ============================================================
// 极简 TOTP 实现 (HMAC-SHA1, 30s 时间窗, 6 位) — 手写不引入外部依赖
function generateTotp(secret) {
  if (!secret) return null;
  // base32 解码
  const alphabet = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ234567';
  const clean = secret.replace(/[^A-Z2-7]/gi, '').toUpperCase();
  let bits = '';
  for (const c of clean) {
    const v = alphabet.indexOf(c);
    if (v < 0) continue;
    bits += v.toString(2).padStart(5, '0');
  }
  const bytes = [];
  for (let i = 0; i + 8 <= bits.length; i += 8) bytes.push(parseInt(bits.slice(i, i + 8), 2));
  const key = Buffer.from(bytes);
  const counter = Math.floor(Date.now() / 1000 / 30);
  const cb = Buffer.alloc(8);
  cb.writeBigUInt64BE(BigInt(counter));
  const hmac = crypto.createHmac('sha1', key).update(cb).digest();
  const off = hmac[19] & 0xf;
  const code = ((hmac[off] & 0x7f) << 24 | (hmac[off + 1] & 0xff) << 16 | (hmac[off + 2] & 0xff) << 8 | (hmac[off + 3] & 0xff)) % 1000000;
  return String(code).padStart(6, '0');
}

const PLATFORM_CONFIGS = {
  gemini: {
    loginUrl: 'https://accounts.google.com/ServiceLogin?service=gemini&continue=https://gemini.google.com/',
    homeUrl: 'https://gemini.google.com/',
    emailSelector: 'input[type=email], input#identifierId',
    emailNextSelector: '#identifierNext button, button[jsname=LgbsSe]',
    passwordSelector: 'input[type=password], input[name=Passwd]',
    passwordNextSelector: '#passwordNext button, button[jsname=LgbsSe]',
    totpSelector: 'input[type=tel][name=totpPin], input#totpPin, input[id*=totp i]',
    totpNextSelector: '#totpNext button, button[jsname=LgbsSe]',
    successCheck: { url: /gemini\.google\.com/, timeoutMs: 30000 },
  },
  claude: {
    loginUrl: 'https://claude.ai/login',
    homeUrl: 'https://claude.ai/',
    emailSelector: 'input[type=email], input[name=email]',
    emailNextSelector: 'button[type=submit]',
    passwordSelector: 'input[type=password]',
    passwordNextSelector: 'button[type=submit]',
    totpSelector: 'input[autocomplete=one-time-code], input[name*=otp i], input[id*=otp i]',
    totpNextSelector: 'button[type=submit]',
    successCheck: { url: /claude\.ai\/(chat|chats|new|projects)/, timeoutMs: 30000 },
    // 第三方登录: 浏览器里已有 Google session 时一键 OAuth (无需密码/2FA).
    googleButtonSelector: 'button:has-text("Continue with Google"), button:has-text("Google で続ける"), button[data-provider=google]',
  },
  chatgpt: {
    loginUrl: 'https://chatgpt.com/auth/login',
    homeUrl: 'https://chatgpt.com/',
    emailSelector: 'input[type=email], input[name=username]',
    emailNextSelector: 'button[type=submit], button[name=action]',
    passwordSelector: 'input[type=password], input[name=password]',
    passwordNextSelector: 'button[type=submit], button[name=action]',
    totpSelector: 'input[autocomplete=one-time-code], input[name*=otp i]',
    totpNextSelector: 'button[type=submit]',
    successCheck: { url: /chatgpt\.com/, timeoutMs: 30000 },
    googleButtonSelector: 'button[data-provider=google], button:has-text("Continue with Google"), button:has-text("使用 Google 继续")',
  },
};

export async function autoLoginProfile(profileId, account) {
  const cfg = PLATFORM_CONFIGS[account.platform];
  if (!cfg) throw new Error(`unsupported platform: ${account.platform}`);
  if (!account.email || !account.password) throw new Error('email/password 未填');

  // 1. 调 Bit /browser/open 启动浏览器
  const data = await bitCall('/browser/open', { id: profileId, args: [] });
  const wsEndpoint = data.ws || `ws://127.0.0.1:${data.debuggingPort}/devtools/browser`;
  const browser = await chromium.connectOverCDP(wsEndpoint);

  let page;
  try {
    const ctx = browser.contexts()[0] || await browser.newContext();

    // 2. 复用一个 about:blank 或开新 page
    const existing = ctx.pages().find(p => p.url() === 'about:blank' || p.url() === '');
    page = existing || await ctx.newPage();
    await page.goto(cfg.loginUrl, { waitUntil: 'load', timeout: 30000 });
    await page.waitForTimeout(1500);

    // 3. 已登录? 跳过
    const url0 = page.url();
    if (cfg.successCheck.url.test(url0) && !/login|signin|accounts\.google\.com\/(ServiceLogin|signin)/i.test(url0)) {
      return { ok: true, alreadyLoggedIn: true, finalUrl: url0 };
    }

    // 4. 填 email
    await page.locator(cfg.emailSelector).first().waitFor({ timeout: 10000 });
    await page.locator(cfg.emailSelector).first().fill(account.email);
    await page.waitForTimeout(500);
    await page.locator(cfg.emailNextSelector).first().click();

    // 5. 填密码
    await page.locator(cfg.passwordSelector).first().waitFor({ timeout: 15000 });
    await page.locator(cfg.passwordSelector).first().fill(account.password);
    await page.waitForTimeout(500);
    await page.locator(cfg.passwordNextSelector).first().click();

    // 6. 2FA: 30s 内出现 TOTP 输入框就填
    if (account.totp_secret) {
      try {
        await page.locator(cfg.totpSelector).first().waitFor({ timeout: 30000 });
        const code = generateTotp(account.totp_secret);
        if (!code) throw new Error('TOTP 生成失败 (secret 格式错?)');
        await page.locator(cfg.totpSelector).first().fill(code);
        await page.waitForTimeout(500);
        await page.locator(cfg.totpNextSelector).first().click();
      } catch (e) {
        // TOTP 框没出现 — 可能账号没开 2FA, 或登录报错了, 不当致命
      }
    }

    // 7. 等跳转到主站 (登录成功标志)
    await page.waitForURL(cfg.successCheck.url, { timeout: cfg.successCheck.timeoutMs });
    return { ok: true, alreadyLoggedIn: false, finalUrl: page.url() };
  } finally {
    // 不关浏览器 (用户后续可继续用), 只断我们的 CDP 连接
    try { await browser.close(); } catch {}
  }
}

// ChatGPT / Claude 等支持 Google OAuth 的平台: 浏览器里已登 Google 时一键授权.
// 不依赖账号密码/2FA, 只点 "Continue with Google" → 选已登录 Google 账号 → 跳回.
export async function googleLoginProfile(profileId, platform) {
  const cfg = PLATFORM_CONFIGS[platform];
  if (!cfg) throw new Error(`unsupported platform: ${platform}`);
  if (!cfg.googleButtonSelector) throw new Error(`platform ${platform} 不支持 Google 授权登录`);

  const data = await bitCall('/browser/open', { id: profileId, args: [] });
  const wsEndpoint = data.ws || `ws://127.0.0.1:${data.debuggingPort}/devtools/browser`;
  const browser = await chromium.connectOverCDP(wsEndpoint);

  let page;
  try {
    const ctx = browser.contexts()[0] || await browser.newContext();
    const existing = ctx.pages().find(p => p.url() === 'about:blank' || p.url() === '');
    page = existing || await ctx.newPage();
    await page.goto(cfg.loginUrl, { waitUntil: 'load', timeout: 30000 });
    await page.waitForTimeout(1500);

    // 已登录 → 跳过
    const url0 = page.url();
    if (cfg.successCheck.url.test(url0) && !/login|signin|accounts\.google\.com\/(ServiceLogin|signin)/i.test(url0)) {
      return { ok: true, alreadyLoggedIn: true, finalUrl: url0 };
    }

    // 点 "Continue with Google". OAuth 同页跳 → 跟着 navigation; 弹窗 → 等 popup.
    const popupP = page.waitForEvent('popup', { timeout: 5000 }).catch(() => null);
    await page.locator(cfg.googleButtonSelector).first().waitFor({ timeout: 15000 });
    await page.locator(cfg.googleButtonSelector).first().click();
    const popup = await popupP;

    // 选 Google 账号: 同页或 popup. 浏览器里已登的话, Google 显"选账号"列表 → 自动点第一个.
    const target = popup || page;
    try {
      await target.waitForURL(/accounts\.google\.com/, { timeout: 10000 });
      // "选择一个账号" 页 → 点第一个非 "使用其他账号" 的项
      const acctSel = 'div[data-identifier], li[data-identifier], div[role=link][data-email], a[data-identifier]';
      await target.locator(acctSel).first().waitFor({ timeout: 8000 }).catch(() => {});
      const accts = await target.locator(acctSel).all();
      if (accts.length > 0) await accts[0].click();
    } catch {
      // 没跳到 accounts.google.com → 可能直接拿了 cookie 跳回平台, 或者浏览器里没 Google session
    }

    // 等回到目标平台主站
    await page.waitForURL(cfg.successCheck.url, { timeout: cfg.successCheck.timeoutMs });
    return { ok: true, alreadyLoggedIn: false, finalUrl: page.url() };
  } finally {
    try { await browser.close(); } catch {}
  }
}

// ============================================================
// 模板 (HTML) — 简单内嵌, 不用模板引擎
// ============================================================
function loginPageHtml(err) {
  return `<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><title>Bridge Admin · 登录</title>
<meta name="viewport" content="width=device-width,initial-scale=1">
<style>
*{box-sizing:border-box;margin:0;padding:0;font-family:-apple-system,"PingFang SC","Microsoft YaHei",sans-serif}
body{min-height:100vh;display:flex;align-items:center;justify-content:center;background:linear-gradient(135deg,#667eea,#764ba2)}
.card{background:#fff;padding:40px 36px;border-radius:12px;box-shadow:0 20px 60px rgba(0,0,0,.18);width:360px}
h1{font-size:22px;margin-bottom:6px}
.sub{color:#666;font-size:13px;margin-bottom:24px}
.field{margin-bottom:16px}
label{display:block;font-size:13px;color:#555;margin-bottom:6px}
.pwd-wrap{position:relative}
input{width:100%;padding:10px 12px;border:1px solid #ddd;border-radius:8px;font-size:14px}
input:focus{outline:none;border-color:#667eea}
.pwd-wrap input{padding-right:40px}
.eye{position:absolute;right:8px;bottom:6px;background:none;border:none;padding:6px;cursor:pointer;color:#999}
.eye:hover{color:#667eea}
button.primary{width:100%;padding:12px;background:#667eea;color:#fff;border:none;border-radius:8px;font-size:14px;cursor:pointer}
button.primary:hover{background:#5568d3}
button.primary:disabled{background:#aaa;cursor:not-allowed}
.err{color:#d33;font-size:13px;margin-top:12px;min-height:18px}
</style></head><body>
<div class="card">
<h1>🌉 Bridge Admin</h1>
<div class="sub">Gemini-Bridge 管理后台</div>
<form method="POST" action="/admin/login">
  <div class="field">
    <label for="password">管理员密码</label>
    <div class="pwd-wrap">
      <input id="password" name="password" type="password" required autofocus>
      <button type="button" class="eye" onclick="(function(b){var i=b.previousElementSibling;i.type=i.type==='password'?'text':'password';b.textContent=i.type==='password'?'👁':'🙈'})(this)">👁</button>
    </div>
  </div>
  <button type="submit" class="primary">登录</button>
  <div class="err">${err ? escapeHtml(err) : ''}</div>
</form>
</div></body></html>`;
}

function escapeHtml(s) {
  return String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
}

// 主管理页 — 单页 SPA, 全部 fetch /admin/api/*
function adminPageHtml() {
  // 读静态文件; 找不到则 fallback 内嵌占位
  const p = path.join(__dirname, 'admin', 'admin.html');
  try { return fs.readFileSync(p, 'utf8'); } catch { return '<h1>admin/admin.html 缺失</h1>'; }
}

// ============================================================
// 路由挂载
// ============================================================
export function attachAdmin(app) {
  // ---- 登录 / 登出 ----
  app.get('/admin/login', (req, res) => {
    res.set('Content-Type', 'text/html; charset=utf-8');
    res.send(loginPageHtml());
  });

  app.post('/admin/login', express.urlencoded({ extended: false }), (req, res) => {
    const password = (req.body?.password || '').toString();
    const expected = process.env.ADMIN_PASSWORD || '';
    if (!expected) {
      res.set('Content-Type', 'text/html; charset=utf-8');
      return res.status(500).send(loginPageHtml('服务器未配置 ADMIN_PASSWORD env'));
    }
    // 支持明文 env (推荐线上换成 hash 在 store 里)
    const ok = password && password === expected;
    if (!ok) {
      res.set('Content-Type', 'text/html; charset=utf-8');
      return res.status(401).send(loginPageHtml('密码错误'));
    }
    const token = newSession();
    res.set('Set-Cookie', `admin_session=${token}; Path=/; HttpOnly; Max-Age=${Math.floor(SESSION_TTL_MS / 1000)}; SameSite=Lax`);
    res.redirect('/admin');
  });

  app.post('/admin/logout', (req, res) => {
    const cookies = parseCookies(req);
    revokeSession(cookies.admin_session);
    res.set('Set-Cookie', 'admin_session=; Path=/; Max-Age=0');
    res.redirect('/admin/login');
  });

  // ---- 主页 (HTML) ----
  app.get('/admin', requireAdmin, (req, res) => {
    res.set('Content-Type', 'text/html; charset=utf-8');
    res.send(adminPageHtml());
  });

  app.get('/admin/', requireAdmin, (req, res) => res.redirect('/admin'));

  // ---- API: 当前会话信息 ----
  app.get('/admin/api/me', requireAdmin, (req, res) => {
    res.json({ ok: true, has_admin_password: !!process.env.ADMIN_PASSWORD });
  });

  // ---- API: 列 Bit 浏览器窗口 + merge 我们 store 的元数据 ----
  // platform 参数: 仅看绑定到该平台的账号 (从我们 store 过滤). 模式 1: platform=gemini.
  // 不传 platform 时走 Bit 原生分页.
  app.get('/admin/api/browsers', requireAdmin, async (req, res) => {
    try {
      const page = parseInt(req.query.page || '0', 10);
      const pageSize = Math.min(parseInt(req.query.pageSize || '50', 10), 200);
      const groupId = req.query.groupId || undefined;
      const name = req.query.name || undefined;
      const platform = (req.query.platform || '').trim();

      let list = [];
      let totalNum = 0;

      if (platform) {
        // 平台筛选模式: 从 store 找绑定该平台的 id, 逐个拉 Bit detail
        const ids = Object.entries(store.accounts)
          .filter(([, m]) => m.platform === platform)
          .map(([id]) => id);
        const details = (await Promise.all(
          ids.map(id => bitCall('/browser/detail', { id }).catch(() => null))
        )).filter(Boolean);
        // 应用 name / groupId 筛选 (在 detail 上)
        let filtered = details;
        if (name) filtered = filtered.filter(d => (d.name || '').toLowerCase().includes(name.toLowerCase()));
        if (groupId) filtered = filtered.filter(d => d.groupId === groupId);
        totalNum = filtered.length;
        const start = page * pageSize;
        list = filtered.slice(start, start + pageSize);
      } else {
        // 默认走 Bit 原生分页
        const data = await bitCall('/browser/list', { page, pageSize, groupId, name });
        list = data.list || [];
        totalNum = data.totalNum ?? list.length;
      }
      const out = list.map(b => {
        const meta = store.accounts[b.id] || {};
        const ms = monitor.getStatus(b.id) || {};
        return {
          // —— Bit 原生字段, 跟官方 UI 对齐 ——
          id: b.id,
          seq: b.seq,
          name: b.name,
          remark: b.remark,
          group_id: b.groupId,
          group_name: b.groupName,
          // 是否在跑 (Bit 内置 status 字段: 1=开, 0=关)
          is_open: b.status === 1,
          // proxy
          proxy_method: b.proxyMethod,    // 0=直连 1=自定义 2=提取 IP
          proxy_type: b.proxyType,        // http / socks5 / ssh / no_proxy
          proxy_host: b.host,
          proxy_port: b.port,
          last_ip: b.lastIp,
          last_country: b.lastCountry,
          // tags
          tags: (b.browserTags || []).map(t => t.tagName || t.name || t).filter(Boolean),
          // timestamps
          created_time: b.createdTime,
          last_open_time: b.operTime,
          close_time: b.closeTime,
          // config (用于 配置 列)
          os: b.os,
          ostype: b.ostype,
          core_product: b.coreProduct,    // chrome / firefox
          core_version: b.coreVersion,    // 134
          // Bit 内置账号字段 (auto-fill on login page)
          bit_username: b.userName || '',
          bit_has_password: !!b.password,
          bit_has_2fa: !!b.faSecretKey,
          // —— 我们 store 的元数据 (跟 bit 内置可能重叠, 我们用来跟踪 platform / status / notes) ——
          platform: meta.platform || null,
          email: meta.email || null,
          has_password: !!meta.password,
          has_totp: !!meta.totp_secret,
          notes: meta.notes || null,
          status: meta.status || 'unknown',
          last_login_at: meta.last_login_at || null,
          last_error: meta.last_error || null,
          // —— 当日调用统计 (从 NDJSON 日志聚合) ——
          today: monitor.getDailyStats(b.id),
          // —— 监控状态 (来自 monitor.js, 事件驱动) ——
          mon: {
            broken: !!ms.broken,
            cooldown_until: ms.cooldown_until || null,
            consecutive_failures: ms.consecutive_failures || 0,
            total_requests: ms.total_requests || 0,
            total_errors: ms.total_errors || 0,
            needs_manual: !!ms.needs_manual,
            last_success_at: ms.last_success_at || null,
            last_error_at: ms.last_error_at || null,
            last_error_type: ms.last_error_type || null,
            last_error_msg: ms.last_error_msg || null,
            healing: monitor.isHealing(b.id),
            heal_attempts: ms.heal_attempts || 0,
            last_heal_error: ms.last_heal_error || null,
          },
        };
      });
      res.json({
        list: out,
        total: totalNum,
        page,
        pageSize,
      });
    } catch (e) {
      res.status(502).json({ error: e.message });
    }
  });

  // 列出所有"在用平台" (我们 store 里有过的 platform 枚举值, 用来填筛选下拉)
  app.get('/admin/api/platforms-in-use', requireAdmin, (req, res) => {
    const counts = {};
    for (const m of Object.values(store.accounts)) {
      const p = m.platform;
      if (!p) continue;
      counts[p] = (counts[p] || 0) + 1;
    }
    res.json({ platforms: Object.entries(counts).map(([code, count]) => ({ code, count })) });
  });

  // ---- API: 增量轮询指定 id 的状态 (轻量, 给 admin 自动刷新用) ----
  // body: { ids: ["xxx", "yyy"] }
  // 返回: { list: [{id, is_open, status, mon}], failed: [...] }
  // 比 /browser/list 便宜得多 — 只 N 个 id 并发拉 detail, 不分页扫整库.
  app.post('/admin/api/browsers/poll-status', requireAdmin, async (req, res) => {
    const ids = Array.isArray(req.body?.ids) ? req.body.ids.filter(Boolean) : [];
    if (!ids.length) return res.json({ list: [], failed: [] });
    const ms = new Map();  // 本地 monitor 状态
    for (const id of ids) {
      const m = monitor.getStatus(id) || {};
      ms.set(id, {
        broken: !!m.broken,
        cooldown_until: m.cooldown_until || null,
        consecutive_failures: m.consecutive_failures || 0,
        total_requests: m.total_requests || 0,
        total_errors: m.total_errors || 0,
        needs_manual: !!m.needs_manual,
        last_success_at: m.last_success_at || null,
        last_error_at: m.last_error_at || null,
        last_error_type: m.last_error_type || null,
        last_error_msg: m.last_error_msg || null,
        healing: monitor.isHealing(id),
        heal_attempts: m.heal_attempts || 0,
        last_heal_error: m.last_heal_error || null,
      });
    }
    const failed = [];
    const list = (await Promise.all(ids.map(async (id) => {
      try {
        const d = await bitCall('/browser/detail', { id });
        return {
          id,
          is_open: d.status === 1,
          status: d.status,
          last_open_time: d.operTime || null,
          close_time: d.closeTime || null,
          mon: ms.get(id),
        };
      } catch (e) {
        failed.push({ id, error: e.message });
        return null;
      }
    }))).filter(Boolean);
    res.json({ list, failed });
  });

  // ---- API: 列分组 (用于左侧筛选) ----
  app.get('/admin/api/groups', requireAdmin, async (req, res) => {
    try {
      const data = await bitCall('/group/list', { page: 0, pageSize: 200 });
      res.json({ list: data.list || [] });
    } catch (e) {
      res.status(502).json({ error: e.message });
    }
  });

  // ---- API: 创建 Bit profile + 注册账号元数据 ----
  // 账号信息 (email/password/totp_secret) 只存我们 DB, 不写 Bit profile.
  app.post('/admin/api/browsers', requireAdmin, async (req, res) => {
    try {
      const b = req.body || {};
      const bitPayload = {
        name: b.name || 'unnamed',
        remark: b.remark || '',
        proxyMethod: b.proxyMethod ?? 0,        // 0=直连
        proxyType: b.proxyType || 'noproxy',
        host: b.proxyHost || '',
        port: b.proxyPort || '',
        proxyUserName: b.proxyUser || '',
        proxyPassword: b.proxyPassword || '',
        os: b.os || 'PC',
        userAgent: b.userAgent || '',
        browserFingerPrint: b.browserFingerPrint || { ostype: 'PC', os: 'Win32' },
      };
      const data = await bitCall('/browser/update', bitPayload);
      const newId = data.id || data;
      store.accounts[newId] = {
        platform: b.platform || 'gemini',
        email: b.email || '',
        password: b.password || '',
        totp_secret: b.totp_secret || '',
        notes: b.notes || '',
        status: b.email ? 'login_required' : 'unconfigured',
        created_at: new Date().toISOString(),
      };
      persist();
      res.json({ ok: true, id: newId });
    } catch (e) {
      res.status(500).json({ error: e.message });
    }
  });

  // ---- API: 更新元数据 (账号信息 — Bit 那边的 name/proxy 暂不在这里改, 后续可加) ----
  app.put('/admin/api/browsers/:id', requireAdmin, async (req, res) => {
    const id = req.params.id;
    const b = req.body || {};
    const cur = store.accounts[id] || {};
    const updated = {
      ...cur,
      platform: b.platform ?? cur.platform ?? 'gemini',
      email: b.email ?? cur.email ?? '',
      password: b.password !== undefined ? b.password : (cur.password ?? ''),
      totp_secret: b.totp_secret !== undefined ? b.totp_secret : (cur.totp_secret ?? ''),
      notes: b.notes ?? cur.notes ?? '',
      status: cur.status || (b.email ? 'login_required' : 'unconfigured'),
    };
    store.accounts[id] = updated;
    persist();

    // Bit /browser/update 即使只改部分字段也强制要 browserFingerPrint —
    // 所以"读 + 改 + 写"完整 payload 同步 name/remark 到 Bit (账号信息不写 Bit, 只存我们 DB).
    if (b.name !== undefined || b.remark !== undefined) {
      try {
        const detail = await bitCall('/browser/detail', { id });
        const merged = { ...detail };
        if (b.name !== undefined) merged.name = b.name;
        if (b.remark !== undefined) merged.remark = b.remark;
        await bitCall('/browser/update', merged);
      } catch (e) {
        return res.status(500).json({ error: 'Bit name/remark 同步失败: ' + e.message, partial: true });
      }
    }
    res.json({ ok: true });
  });

  // ---- API: 删除 ----
  app.delete('/admin/api/browsers/:id', requireAdmin, async (req, res) => {
    const id = req.params.id;
    try {
      await bitCall('/browser/delete', { id });
      delete store.accounts[id];
      persist();
      res.json({ ok: true });
    } catch (e) {
      res.status(500).json({ error: e.message });
    }
  });

  // ---- API: 启动 / 关闭 浏览器 ----
  // 启动成功后乐观 clearBroken — 假设用户手动启动 = 已修复. 下次 chat 失败会重新标 broken.
  app.post('/admin/api/browsers/:id/open', requireAdmin, async (req, res) => {
    try {
      const data = await bitCall('/browser/open', { id: req.params.id, args: [] });
      monitor.clearBroken(req.params.id);   // 乐观清状态
      res.json({ ok: true, ws: data.ws, debuggingPort: data.debuggingPort, status_cleared: true });
    } catch (e) {
      res.status(500).json({ error: e.message });
    }
  });

  // 无头启动: args=--headless=new 是 Chromium 真无头开关 (无 GPU/无窗口),
  // loadExtensions=false 是绕过 Bit 134 内核启动时 CRX 扩展联网验证 (本机 fake-ip 代理常拦死).
  // 缺 args → 浏览器带 UI 启动 (Bit body 字段 headless 实测被忽略);
  // 缺 loadExtensions=false → 老内核 (134) 启动失败 "打开窗口失败".
  // 两者必须同时传, 实测 MainWindowHandle=0 = 真无窗口.
  app.post('/admin/api/browsers/:id/open-headless', requireAdmin, async (req, res) => {
    try {
      const data = await bitCall('/browser/open', {
        id: req.params.id,
        args: ['--headless=new'],
        loadExtensions: false,
      });
      monitor.clearBroken(req.params.id);
      res.json({ ok: true, ws: data.ws, debuggingPort: data.debuggingPort, headless: true, status_cleared: true });
    } catch (e) {
      res.status(500).json({ error: e.message });
    }
  });

  // ---- API: 主动探活 (Playwright 连进去检查 Gemini SNlM0e token) ----
  // 比 open 更彻底: 验证账号确实登录了, 才 clearBroken
  app.post('/admin/api/browsers/:id/probe', requireAdmin, async (req, res) => {
    const id = req.params.id;
    try {
      const data = await bitCall('/browser/open', { id, args: [] });
      const wsEndpoint = data.ws || `ws://127.0.0.1:${data.debuggingPort}/devtools/browser`;
      const browser = await chromium.connectOverCDP(wsEndpoint);
      try {
        const ctx = browser.contexts()[0] || await browser.newContext();
        let page = ctx.pages().find(p => p.url().includes('gemini.google.com'));
        if (!page) {
          page = await ctx.newPage();
          await page.goto('https://gemini.google.com/', { timeout: 20000, waitUntil: 'load' });
        }
        await page.waitForFunction(
          () => !!(window.WIZ_global_data && window.WIZ_global_data.SNlM0e),
          { timeout: 15000 }
        );
        monitor.clearBroken(id);
        monitor.recordSuccess(id, { phase: 'manual_probe' });
        res.json({ ok: true, login_ok: true, message: '账号已登录, 状态已清' });
      } finally {
        try { await browser.close(); } catch {}
      }
    } catch (e) {
      // 探活失败 = 浏览器开了但账号未登录 / Gemini 拿不到 SNlM0e
      const errType = monitor.classifyError(e);
      monitor.recordError(id, errType, e.message, { phase: 'manual_probe' });
      res.status(500).json({ ok: false, login_ok: false, error: e.message, error_type: errType });
    }
  });

  app.post('/admin/api/browsers/:id/close', requireAdmin, async (req, res) => {
    try {
      await bitCall('/browser/close', { id: req.params.id });
      res.json({ ok: true });
    } catch (e) {
      res.status(500).json({ error: e.message });
    }
  });

  // ---- API: 自动登录 ----
  app.post('/admin/api/browsers/:id/auto-login', requireAdmin, async (req, res) => {
    const id = req.params.id;
    const acc = store.accounts[id];
    if (!acc) return res.status(404).json({ error: '账号元数据不存在, 先填邮箱密码' });
    try {
      const result = await autoLoginProfile(id, acc);
      acc.last_login_at = new Date().toISOString();
      acc.status = 'active';
      persist();
      monitor.clearBroken(id);                          // 同步清监控状态
      monitor.recordSuccess(id, { phase: 'autoLogin' }); // 计入一次成功
      res.json({ ok: true, ...result });
    } catch (e) {
      acc.status = 'login_failed';
      acc.last_error = e.message;
      persist();
      const errType = monitor.classifyError(e);
      monitor.recordError(id, errType, e.message, { phase: 'autoLogin' });
      res.status(500).json({ error: e.message });
    }
  });

  // Google 一键授权登录 (chatgpt / claude — 浏览器里已有 Google session 时点 Continue with Google)
  app.post('/admin/api/browsers/:id/google-login', requireAdmin, async (req, res) => {
    const id = req.params.id;
    const platform = (req.body?.platform || store.accounts[id]?.platform || '').toString();
    if (!platform) return res.status(400).json({ error: '缺 platform' });
    try {
      const result = await googleLoginProfile(id, platform);
      const acc = store.accounts[id] || {};
      acc.platform = platform;
      acc.last_login_at = new Date().toISOString();
      acc.status = 'active';
      acc.auth_method = 'google_oauth';
      store.accounts[id] = acc;
      persist();
      monitor.clearBroken(id);
      monitor.recordSuccess(id, { phase: 'googleLogin' });
      res.json({ ok: true, ...result });
    } catch (e) {
      const errType = monitor.classifyError(e);
      monitor.recordError(id, errType, e.message, { phase: 'googleLogin' });
      res.status(500).json({ error: e.message });
    }
  });

  // ---- API: 监控相关 ----
  // 触发 heal (手动恢复 profile, 异步执行)
  app.post('/admin/api/browsers/:id/heal', requireAdmin, async (req, res) => {
    const id = req.params.id;
    if (!store.accounts[id]) return res.status(404).json({ error: '没账号元数据, 先填邮箱密码再 heal' });
    // 异步, 不 await — 立即返回, admin 通过 status 端点轮询结果
    monitor.triggerHeal(id, { bitCall, autoLoginProfile });
    res.json({ ok: true, msg: 'heal 已触发, 后台异步执行 (查 status 轮询)' });
  });

  // 清 broken 标记 (手动判断"其实没问题, 别再踢出池了")
  app.post('/admin/api/browsers/:id/clear-broken', requireAdmin, (req, res) => {
    monitor.clearBroken(req.params.id);
    res.json({ ok: true });
  });

  // 单个 profile 状态
  app.get('/admin/api/browsers/:id/status', requireAdmin, (req, res) => {
    const s = monitor.getStatus(req.params.id) || {};
    res.json({ status: s, healing: monitor.isHealing(req.params.id) });
  });

  // ---- API: API Key 管理 (跳 newapi 直连 bridge 用) ----
  app.get('/admin/api/keys', requireAdmin, (req, res) => {
    const keys = (store.api_keys || []).map(k => ({
      // 脱敏: 只显示首 6 + 末 4 字符
      key_masked: k.key.length > 12 ? `${k.key.slice(0, 6)}...${k.key.slice(-4)}` : k.key,
      key: k.key,                                  // 完整 key (admin 已登录)
      name: k.name || '',
      created_at: k.created_at || null,
      last_used_at: k.last_used_at || null,
      use_count: k.use_count || 0,
    }));
    const baseUrl = process.env.PUBLIC_BASE || 'https://gemini-bridge.tejiaapi.com';
    res.json({ keys, base_url: baseUrl, env_keys_count: (process.env.BRIDGE_API_KEYS || '').split(',').filter(Boolean).length });
  });

  app.post('/admin/api/keys', requireAdmin, (req, res) => {
    const name = (req.body?.name || '').toString().trim() || 'Untitled';
    // 32 字节随机, hex 化 = 64 字符. sk-bridge- 前缀让用户一眼认出
    const buf = crypto.randomBytes(32);
    const key = 'sk-bridge-' + buf.toString('hex');
    const entry = { key, name, created_at: new Date().toISOString(), last_used_at: null, use_count: 0 };
    if (!Array.isArray(store.api_keys)) store.api_keys = [];
    store.api_keys.push(entry);
    persist();
    res.json({ ok: true, key, name });
  });

  app.delete('/admin/api/keys/:key', requireAdmin, (req, res) => {
    const k = req.params.key;
    if (!Array.isArray(store.api_keys)) store.api_keys = [];
    const before = store.api_keys.length;
    store.api_keys = store.api_keys.filter(x => x.key !== k);
    persist();
    res.json({ ok: true, deleted: before - store.api_keys.length });
  });

  // 编辑弹窗按需拉明文凭据 (列表接口只返 has_password/has_totp 布尔, 避免凭据
  // 在每次 list 都序列化出去). admin 已登录, 这里直接返明文给编辑预填.
  app.get('/admin/api/browsers/:id/credentials', requireAdmin, (req, res) => {
    const meta = store.accounts[req.params.id] || {};
    res.json({
      email: meta.email || '',
      password: meta.password || '',
      totp_secret: meta.totp_secret || '',
    });
  });

  // 当天 (或指定日期) 调用统计 — 文本/图/视频/vision 各多少次
  app.get('/admin/api/browsers/:id/stats', requireAdmin, (req, res) => {
    const date = req.query.date || null;   // 'YYYY-MM-DD'
    res.json({ stats: monitor.getDailyStats(req.params.id, date) });
  });

  // 全局当天总览 (不分 profile)
  app.get('/admin/api/stats/today', requireAdmin, (req, res) => {
    res.json({ stats: monitor.getDailyStats(null, req.query.date || null) });
  });

  // 请求日志 (可按 profile_id / error_type / status 过滤)
  app.get('/admin/api/request-log', requireAdmin, (req, res) => {
    const filter = {};
    if (req.query.profile_id) filter.profile_id = req.query.profile_id;
    if (req.query.error_type) filter.error_type = req.query.error_type;
    if (req.query.status)     filter.status = req.query.status;
    const limit = Math.min(parseInt(req.query.limit || '100', 10), 1000);
    const logs = monitor.readRecentLogs(filter, limit);
    res.json({ logs });
  });

  console.log('[admin] mounted /admin/* (auth: ADMIN_PASSWORD env)');
}

// ============================================================
// 给 bridge.js 用的 — 把现有敏感端点上 admin auth
// 用法: const adminGate = makeAdminGate(); app.use(['/pool','/debug',...], adminGate);
// ============================================================
export function makeAdminGate() { return requireAdmin; }
