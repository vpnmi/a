/**
 * 按 nm_id 拉 ru/card.json：先用 upstreams 路由表精确定位，失败再做受限 basket 扫描兜底。
 * 与 services/card_fetch.py:42 candidate URLs 算法对齐；每个 fetch 必带 try/catch，
 * DNS 失败 / 网络错误不会让整个 nm 直接挂掉。
 */

import { getMediabasketRanges, pickHostForVol } from "./wb_upstreams.js";

const WB_CARD_HEADERS = {
  Accept: "application/json, text/plain, */*",
  "Accept-Language": "ru-RU,ru;q=0.9,en;q=0.5",
  Referer: "https://www.wildberries.ru/",
  Origin: "https://www.wildberries.ru",
};

function nmVolPart(n) {
  const nm = typeof n === "number" ? n : parseInt(String(n), 10);
  if (!Number.isFinite(nm) || nm <= 0) return null;
  return { nm, vol: Math.floor(nm / 100000), part: Math.floor(nm / 1000) };
}

function cardPath(nm, vol, part) {
  return `/vol${vol}/part${part}/${nm}/info/ru/card.json`;
}

function normalizeHost(h) {
  let s = String(h || "").trim().replace(/\/+$/, "");
  if (!s) return "";
  if (!/^https?:\/\//i.test(s)) s = "https://" + s;
  return s;
}

function extractBasketNumberFromHost(host) {
  const m = String(host || "").match(/basket-(\d+)\./i);
  if (!m) return null;
  const n = parseInt(m[1], 10);
  return Number.isFinite(n) ? n : null;
}

/**
 * 受限候选 URL 列表：
 *  1) upstreams 路由表里 vol→host 的精确主机（最稳）
 *  2) 同编号在 wbcontent.net / wbbasket.ru 的双域兜底
 *  3) 仅扫前后 2 个 basket（est±2），不再 1..48 全扫，避免 DNS 暴雷
 */
async function buildCandidateUrls(nm, vol, part) {
  const path = cardPath(nm, vol, part);
  const out = [];
  const seen = new Set();
  function push(u) {
    if (u && !seen.has(u)) {
      seen.add(u);
      out.push(u);
    }
  }
  let primaryB = null;
  try {
    const ranges = await getMediabasketRanges();
    const host = pickHostForVol(vol, ranges);
    if (host) {
      const h = normalizeHost(host);
      push(`${h}${path}`);
      const b = extractBasketNumberFromHost(host);
      if (b) {
        primaryB = b;
        const bb = String(b).padStart(2, "0");
        push(`https://basket-${bb}.wbcontent.net${path}`);
        push(`https://basket-${bb}.wbbasket.ru${path}`);
      }
    }
  } catch {
    /* 忽略，继续兜底 */
  }
  // 兜底：估算 + 邻近 2 个 basket（与 Python 估算保持一致）
  const maxB = 48;
  const estByVol = Math.min(maxB, Math.max(1, Math.floor(vol / 170) + 1));
  const order = [primaryB, estByVol, estByVol + 1, estByVol - 1, estByVol + 2, estByVol - 2];
  const seenB = new Set();
  if (primaryB) seenB.add(primaryB);
  for (const b of order) {
    if (!Number.isFinite(b)) continue;
    if (b < 1 || b > maxB) continue;
    if (seenB.has(b)) continue;
    seenB.add(b);
    const bb = String(b).padStart(2, "0");
    push(`https://basket-${bb}.wbcontent.net${path}`);
    push(`https://basket-${bb}.wbbasket.ru${path}`);
  }
  return out;
}

async function safeFetchJson(url) {
  try {
    const r = await fetch(url, {
      method: "GET",
      headers: WB_CARD_HEADERS,
      credentials: "omit",
    });
    if (!r.ok) return { ok: false, status: r.status, error: `HTTP ${r.status}` };
    const text = await r.text();
    if (!text || text[0] !== "{") return { ok: false, status: r.status, error: "非 JSON" };
    let json = null;
    try {
      json = JSON.parse(text);
    } catch {
      return { ok: false, status: r.status, error: "JSON 解析失败" };
    }
    if (!json || typeof json !== "object") return { ok: false, status: r.status, error: "非 object" };
    return { ok: true, status: r.status, json };
  } catch (e) {
    // DNS 失败 / 网络错误 / 超时 — 关键：捕获后继续试下一个候选
    return { ok: false, status: 0, error: String(e && e.message ? e.message : e) };
  }
}

export async function fetchBasketCardJson(nmId) {
  const p = nmVolPart(nmId);
  if (!p) throw new Error(`nm 无效：${nmId}`);
  const urls = await buildCandidateUrls(p.nm, p.vol, p.part);
  let lastErr = "no-candidates";
  for (const u of urls) {
    const r = await safeFetchJson(u);
    if (r.ok && r.json) {
      // 校验 nm_id 一致性，避免错乱
      const inId = r.json.nm_id || r.json.nmId ||
        (r.json.data && (r.json.data.nm_id || r.json.data.nmId));
      if (inId != null && parseInt(inId, 10) !== p.nm) {
        lastErr = `nm 不匹配 (${inId})`;
        continue;
      }
      return { card: r.json, url: u };
    }
    lastErr = r.error || `HTTP ${r.status}`;
  }
  const err = new Error(`card.json 全部候选失败 nm=${p.nm}（最后：${lastErr}）`);
  err.lastError = lastErr;
  throw err;
}
