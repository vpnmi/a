// 事件驱动监控 — 不主动轮询, 只在真实请求中记录状态.
//
// 流程:
//   /v1/chat/completions 成功 → recordSuccess(profile_id) → 清 broken/cooldown
//   /v1/chat/completions 失败 → classifyError → recordError(profile_id, type, msg)
//                                → 设 cooldown 或标 broken
//                                → 异步 triggerHeal (浏览器在不在? 不在就开 + autoLogin + 探活)
//   pickSlot/borrowPageLoose 调用前先 isAvailable(id) 跳过 broken / cooling
//
// 错误类型:
//   quota_exceeded  — 429 / "rate limit" / "quota exceeded"      → 退避: 1h, 4h, 24h
//   model_limit     — "daily limit" / Pro 100 用满              → 到次日 UTC 0 点
//   auth_lost       — 登录失效 / SNlM0e 拿不到                  → 立即 heal (autoLogin)
//   network         — timeout / 502 / ECONN*                     → 短退避: 1m, 5m, 15m
//   unknown         — 其他, 小心一点也短退避

import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { getStore, saveStore } from './store.js';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const LOG_PATH = path.join(__dirname, 'bridge-request-log.ndjson');

// ============================================================
// 错误归类
// ============================================================
export function classifyError(err, raw) {
  const m = String(err?.message || err || '').toLowerCase();
  const t = String(raw || '').toLowerCase();
  const all = m + ' ' + t;

  if (/\b429\b|rate.?limit|quota.?exceeded|too.?many.?requests/.test(all)) return 'quota_exceeded';
  if (/snlm0e|未登录|sign.?in|not.?signed|login.?required|未授权|unauthor/.test(all)) return 'auth_lost';
  if (/daily.?limit|per.?day|reach.?(your )?limit|model.?cap/.test(all)) return 'model_limit';
  if (/timeout|econn|enetunreach|503|502|504|socket.?hang|tunnel/.test(all)) return 'network';
  return 'unknown';
}

// ============================================================
// 退避策略
// ============================================================
function nextCooldownMs(error_type, consecutiveFailures) {
  const idx = Math.max(0, Math.min(consecutiveFailures - 1, 3));
  switch (error_type) {
    case 'quota_exceeded': return [60*60*1000, 4*60*60*1000, 24*60*60*1000, 24*60*60*1000][idx];
    case 'network':
    case 'unknown':        return [60*1000, 5*60*1000, 15*60*1000, 30*60*1000][idx];
    case 'auth_lost':      return 0;          // 立即 heal, 不等
    case 'model_limit': {
      const t = new Date(); t.setUTCHours(24, 0, 0, 0);
      return Math.max(60*1000, t - Date.now());
    }
    default: return 60*1000;
  }
}

function _ensureStatus(profile_id) {
  const s = getStore().profile_status;
  if (!s[profile_id]) {
    s[profile_id] = {
      broken: false,
      cooldown_until: null,
      consecutive_failures: 0,
      total_requests: 0,
      total_errors: 0,
      needs_manual: false,
      heal_attempts: 0,
      last_success_at: null,
      last_error_at: null,
      last_error_type: null,
      last_error_msg: null,
    };
  }
  return s[profile_id];
}

// ============================================================
// 状态记录
// ============================================================
export function recordSuccess(profile_id, meta = {}) {
  const s = _ensureStatus(profile_id);
  s.last_success_at = new Date().toISOString();
  s.consecutive_failures = 0;
  s.total_requests = (s.total_requests || 0) + 1;
  s.broken = false;
  s.cooldown_until = null;
  s.needs_manual = false;
  saveStore();
  appendLog({ profile_id, status: 'success', ...meta });
}

export function recordError(profile_id, error_type, error_msg, meta = {}) {
  const s = _ensureStatus(profile_id);
  s.last_error_at = new Date().toISOString();
  s.last_error_type = error_type;
  s.last_error_msg = String(error_msg || '').slice(0, 500);
  s.consecutive_failures = (s.consecutive_failures || 0) + 1;
  s.total_requests = (s.total_requests || 0) + 1;
  s.total_errors = (s.total_errors || 0) + 1;

  const ms = nextCooldownMs(error_type, s.consecutive_failures);
  s.cooldown_until = ms > 0 ? new Date(Date.now() + ms).toISOString() : null;
  s.broken = true;

  // quota 连续 4 次以上 / unknown 连续 5 次 → 标记需人工
  if (error_type === 'quota_exceeded' && s.consecutive_failures >= 4) s.needs_manual = true;
  if (s.consecutive_failures >= 8) s.needs_manual = true;

  saveStore();
  appendLog({ profile_id, status: 'failed', error_type, error_msg: s.last_error_msg, ...meta });
}

export function clearBroken(profile_id) {
  const s = _ensureStatus(profile_id);
  s.broken = false;
  s.cooldown_until = null;
  s.consecutive_failures = 0;
  s.needs_manual = false;
  saveStore();
}

export function isAvailable(profile_id) {
  const s = getStore().profile_status?.[profile_id];
  if (!s) return true;                              // 没记录过 = 可用
  if (s.needs_manual) return false;                 // 标记人工 = 永久踢出
  if (!s.broken) return true;
  // broken: 看 cooldown 是否到期 — 到期了乐观放行 (下次失败再重新 broken)
  if (!s.cooldown_until) return false;              // broken 但无 cooldown (auth_lost) 等 heal
  return new Date(s.cooldown_until) <= new Date();
}

export function getStatus(profile_id) {
  return getStore().profile_status?.[profile_id] || null;
}

// ============================================================
// Append-only NDJSON log (一行一条 JSON)
// ============================================================
export function appendLog(entry) {
  const line = JSON.stringify({ ts: Date.now(), ...entry }) + '\n';
  fs.appendFile(LOG_PATH, line, () => {});
}

/**
 * 聚合"当天"调用统计.
 * @param {string} profile_id 不传则全 profile 合计
 * @param {string} dateStr 'YYYY-MM-DD' (本地时区), 不传 = 今天
 */
export function getDailyStats(profile_id = null, dateStr = null) {
  const stats = {
    date: dateStr || _todayLocal(),
    profile_id,
    total: 0, success: 0, failed: 0,
    by_type: { text: 0, image_gen: 0, video_gen: 0, audio_gen: 0, vision_in: 0, other: 0 },
    out_images: 0, out_videos: 0, out_audios: 0, out_text_chars: 0,
    by_error_type: {},
    by_model: {},
  };
  if (!fs.existsSync(LOG_PATH)) return stats;
  const day = stats.date;
  const dayStart = new Date(day + 'T00:00:00').getTime();
  const dayEnd = dayStart + 86400 * 1000;
  let data;
  try { data = fs.readFileSync(LOG_PATH, 'utf8'); } catch { return stats; }
  for (const line of data.split('\n')) {
    const t = line.trim();
    if (!t) continue;
    let e;
    try { e = JSON.parse(t); } catch { continue; }
    if (e.ts < dayStart || e.ts >= dayEnd) continue;
    if (profile_id && e.profile_id !== profile_id) continue;
    stats.total++;
    if (e.status === 'success') stats.success++;
    else if (e.status === 'failed') stats.failed++;
    // 后修正: 老日志 type=text 但实际出了图/视频, 按输出反推真实分类.
    // (新日志 bridge.js 写入时已修正, 这里兜底处理历史数据.)
    let tp = e.type || 'other';
    if (tp === 'text' || tp === 'other') {
      if ((e.out_videos || 0) > 0) tp = 'video_gen';
      else if ((e.out_images || 0) > 0) tp = 'image_gen';
      else if ((e.out_audios || 0) > 0) tp = 'audio_gen';
    }
    stats.by_type[tp] = (stats.by_type[tp] || 0) + 1;
    stats.out_images += e.out_images || 0;
    stats.out_videos += e.out_videos || 0;
    stats.out_audios += e.out_audios || 0;
    stats.out_text_chars += e.out_text_chars || 0;
    if (e.error_type) stats.by_error_type[e.error_type] = (stats.by_error_type[e.error_type] || 0) + 1;
    if (e.model) stats.by_model[e.model] = (stats.by_model[e.model] || 0) + 1;
  }
  return stats;
}

function _todayLocal() {
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
}

export function readRecentLogs(filter = {}, limit = 100) {
  if (!fs.existsSync(LOG_PATH)) return [];
  // 简单从尾部读 (生产 N 大可改成 tail-by-bytes; 当前简单 readFileSync 够用 < 10MB)
  let data;
  try { data = fs.readFileSync(LOG_PATH, 'utf8'); } catch { return []; }
  const lines = data.split('\n');
  const out = [];
  for (let i = lines.length - 1; i >= 0; i--) {
    const line = lines[i].trim();
    if (!line) continue;
    try {
      const e = JSON.parse(line);
      if (filter.profile_id && e.profile_id !== filter.profile_id) continue;
      if (filter.error_type && e.error_type !== filter.error_type) continue;
      if (filter.status && e.status !== filter.status) continue;
      out.push(e);
      if (out.length >= limit) break;
    } catch {}
  }
  return out;
}

// ============================================================
// Heal worker — 异步触发, 同 profile dedupe
// ============================================================
const _healInflight = new Map(); // profile_id -> Promise

/**
 * 修复一个标 broken 的 profile.
 * @param {string} profile_id
 * @param {object} ctx { bitCall, autoLoginProfile }  — bridge.js 注入
 * @returns Promise<{ok, error?}>
 */
export async function triggerHeal(profile_id, ctx) {
  if (_healInflight.has(profile_id)) return _healInflight.get(profile_id);
  const p = (async () => {
    const s = _ensureStatus(profile_id);
    s.heal_attempts = (s.heal_attempts || 0) + 1;
    s.last_heal_at = new Date().toISOString();
    saveStore();

    try {
      const acc = getStore().accounts[profile_id];

      // 1. 浏览器在不在? Bit /browser/list status=1 在跑
      const list = await ctx.bitCall('/browser/list', { page: 0, pageSize: 200 });
      const profile = (list.list || []).find(p => p.id === profile_id);
      if (!profile) throw new Error('Bit profile 不存在');

      // 2. 不在 → 启动
      if (profile.status !== 1) {
        await ctx.bitCall('/browser/open', { id: profile_id, args: [] });
        await new Promise(r => setTimeout(r, 3000));
      }

      // 3. 有账号信息 → autoLogin (会自动检测已登录态, 已登录直接跳过)
      if (acc?.email && acc?.password && ctx.autoLoginProfile) {
        await ctx.autoLoginProfile(profile_id, acc);
      } else {
        // 没存账号 → 只能开浏览器, 让人手动登
        s.needs_manual = true;
        s.last_heal_error = '没存邮箱/密码, 无法自动登录';
        saveStore();
        return { ok: false, error: 'no credentials' };
      }

      // 4. 成功 → 清 broken
      s.broken = false;
      s.cooldown_until = null;
      s.consecutive_failures = 0;
      s.needs_manual = false;
      s.last_heal_success_at = new Date().toISOString();
      s.last_heal_error = null;
      saveStore();
      console.log(`[heal] ${profile_id.slice(0, 8)} OK`);
      return { ok: true };
    } catch (e) {
      const s2 = _ensureStatus(profile_id);
      s2.last_heal_error = String(e.message || e).slice(0, 500);
      if (s2.heal_attempts >= 3) s2.needs_manual = true;
      saveStore();
      console.warn(`[heal] ${profile_id.slice(0, 8)} fail: ${e.message}`);
      return { ok: false, error: e.message };
    }
  })().finally(() => _healInflight.delete(profile_id));
  _healInflight.set(profile_id, p);
  return p;
}

export function isHealing(profile_id) { return _healInflight.has(profile_id); }
