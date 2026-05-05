/**
 * WB CDN 路由表（与 services/mediabasket_upstreams.py 同源）：
 * 拉 https://cdn.wbbasket.ru/api/v3/upstreams 拿 mediabasket_route_map，按 vol 找 basket 主机。
 * 缓存到 chrome.storage.local，TTL 1 小时。
 */

const STORAGE_KEY = "wbUpstreams";
const TTL_MS = 60 * 60 * 1000; // 1h
let inMem = null; // { t, ranges }
let inflight = null;

function parseRanges(data) {
  const out = [];
  if (!data || typeof data !== "object") return out;
  for (const branch of ["recommend", "origin"]) {
    const block = data[branch];
    if (!block || typeof block !== "object") continue;
    const mm = block.mediabasket_route_map;
    if (!Array.isArray(mm)) continue;
    for (const entry of mm) {
      if (!entry || typeof entry !== "object") continue;
      if (String(entry.method || "").toLowerCase() !== "range") continue;
      for (const h of entry.hosts || []) {
        if (!h || typeof h !== "object") continue;
        const host = String(h.host || "").trim();
        const vf = parseInt(h.vol_range_from, 10);
        const vt = parseInt(h.vol_range_to, 10);
        if (host && Number.isFinite(vf) && Number.isFinite(vt)) {
          out.push([vf, vt, host]);
        }
      }
    }
    if (out.length) break;
  }
  out.sort((a, b) => a[0] - b[0]);
  return out;
}

async function loadFromStorage() {
  try {
    const obj = await chrome.storage.local.get([STORAGE_KEY]);
    const v = obj && obj[STORAGE_KEY];
    if (v && typeof v === "object" && Array.isArray(v.ranges) && Number.isFinite(v.t)) {
      return v;
    }
  } catch {
    /* 忽略 */
  }
  return null;
}

async function saveToStorage(rec) {
  try {
    await chrome.storage.local.set({ [STORAGE_KEY]: rec });
  } catch {
    /* 忽略 */
  }
}

async function fetchUpstreams() {
  const url = `https://cdn.wbbasket.ru/api/v3/upstreams?t=${Date.now()}`;
  const r = await fetch(url, {
    method: "GET",
    headers: { Accept: "application/json, text/plain, */*" },
    credentials: "omit",
  });
  if (!r.ok) throw new Error(`HTTP ${r.status}`);
  const data = await r.json();
  const ranges = parseRanges(data);
  if (!ranges.length) throw new Error("upstreams 无 mediabasket_route_map");
  return ranges;
}

/** 取当前路由表（缓存优先 + TTL）。失败时返回上次缓存或空数组。 */
export async function getMediabasketRanges() {
  const now = Date.now();
  if (inMem && now - inMem.t < TTL_MS) return inMem.ranges;
  if (inflight) return inflight;
  inflight = (async () => {
    try {
      const stored = await loadFromStorage();
      if (stored && now - stored.t < TTL_MS) {
        inMem = stored;
        return stored.ranges;
      }
      const ranges = await fetchUpstreams();
      inMem = { t: now, ranges };
      await saveToStorage(inMem);
      console.log("[wb-upstreams] 路由表已更新", ranges.length, "段");
      return ranges;
    } catch (e) {
      console.warn("[wb-upstreams] 拉取失败，使用旧缓存（如有）:", e && e.message);
      const stored = await loadFromStorage();
      if (stored) {
        inMem = stored;
        return stored.ranges;
      }
      return [];
    } finally {
      inflight = null;
    }
  })();
  return inflight;
}

/** 按 vol 找匹配 basket 主机；找不到返回 null。 */
export function pickHostForVol(vol, ranges) {
  if (!Array.isArray(ranges)) return null;
  const v = parseInt(vol, 10);
  for (const [vf, vt, host] of ranges) {
    if (v >= vf && v <= vt) return host;
  }
  return null;
}
