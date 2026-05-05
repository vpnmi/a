/**
 * 浏览器扩展侧 v18/search 列表拉取（与 wb_v4_http.py 同款逻辑精简版）。
 * 因扩展 host_permissions 已含 https://*.wildberries.ru/*，service_worker fetch
 * 受授信宿主管控、且 credentials:'include' 时会带上用户当前的 wildberries.ru Cookie。
 */

const V18_BASE =
  "https://www.wildberries.ru/__internal/u-search/exactmatch/ru/common/v18/search";

const V18_DEFAULTS = {
  ab_testid: "dis_cb",
  appType: "1",
  curr: "rub",
  dest: "-1257786",
  hide_vflags: "4294967296",
  lang: "ru",
  resultset: "catalog",
  spp: "30",
  suppressSpellcheck: "false",
  sort: "popular",
};

const V18_DEFAULT_SPP = parseInt(V18_DEFAULTS.spp, 10) || 30;

const V18_FILTER_KEYS = new Set([
  "f1", "f2", "f3", "f4", "f5", "f6", "f7", "f8", "f9",
  "fdlvr", "fdlvr_excluded", "fwh", "fb", "fbrand", "fcategory", "fcolor", "fprice", "fsize",
  "meta_charcs",
]);

function v18MergedHasFilters(merged) {
  for (const k of Object.keys(merged)) {
    if (V18_FILTER_KEYS.has(k.toLowerCase())) return true;
    if (k.toLowerCase().startsWith("f") && /^f\d+$/.test(k)) return true;
  }
  return false;
}

function buildV18UrlFromSearchAspx(pageUrl, catalogPage) {
  const u = new URL(pageUrl, "https://www.wildberries.ru/");
  const merged = {};
  u.searchParams.forEach((v, k) => {
    merged[k] = v;
  });
  if ("search" in merged) {
    merged.query = decodeURIComponent(merged.search.replace(/\+/g, " ")).trim();
    delete merged.search;
  }
  const qv = (merged.query || "").trim();
  if (!qv) {
    throw new Error("缺 search/query：v18 不接受空 query");
  }
  delete merged.page;
  delete merged.targeturl;
  for (const [k, v] of Object.entries(V18_DEFAULTS)) {
    if (merged[k] == null) merged[k] = v;
  }
  merged.resultset = "catalog";
  const cp = Math.max(1, parseInt(catalogPage, 10) || 1);
  if (cp <= 1) {
    delete merged.page;
    if (merged.inheritFilters == null) {
      merged.inheritFilters = v18MergedHasFilters(merged) ? "true" : "false";
    }
  } else {
    merged.page = String(cp);
    delete merged.inheritFilters;
  }
  const params = new URLSearchParams();
  Object.keys(merged).sort().forEach((k) => {
    params.append(k, merged[k]);
  });
  return `${V18_BASE}?${params.toString()}`;
}

export function buildV18UrlForKeyword(keywordRu, catalogPage) {
  const kw = (keywordRu || "").trim();
  const synthetic = `https://www.wildberries.ru/catalog/0/search.aspx?search=${encodeURIComponent(kw)}`;
  return buildV18UrlFromSearchAspx(synthetic, catalogPage);
}

export function buildV18UrlFromAnyUrl(pageUrl, catalogPage) {
  return buildV18UrlFromSearchAspx(pageUrl, catalogPage);
}

const V18_HEADERS = {
  Accept: "application/json, text/plain, */*",
  "Accept-Language": "ru-RU,ru;q=0.9,en;q=0.5",
  "X-Requested-With": "XMLHttpRequest",
};

async function fetchV18Once(absoluteUrl, refererUrl) {
  const headers = { ...V18_HEADERS };
  if (refererUrl) headers.Referer = refererUrl;
  const r = await fetch(absoluteUrl, {
    method: "GET",
    headers,
    credentials: "include",
    mode: "cors",
  });
  const text = await r.text();
  let json = null;
  if (text && (text[0] === "{" || text[0] === "[")) {
    try {
      json = JSON.parse(text);
    } catch {
      json = null;
    }
  }
  return { status: r.status, ok: r.ok, body: text, json };
}

function nmIdsFromV18Json(json) {
  const out = [];
  const products = json && json.data && Array.isArray(json.data.products)
    ? json.data.products
    : Array.isArray(json && json.products)
    ? json.products
    : [];
  for (const p of products) {
    if (!p) continue;
    const id = p.id;
    const n = parseInt(id, 10);
    if (Number.isFinite(n) && n > 0) out.push(n);
  }
  return out;
}

function v18CatalogTotal(json) {
  const t = json && json.data && json.data.total;
  const n = parseInt(t, 10);
  return Number.isFinite(n) && n > 0 ? n : null;
}

/**
 * 多页拉取并合并去重 nm。返回 { nmIds, errors }。
 * pageUrl 可以是 search.aspx?search=… 或类目路径；空 query 会抛错。
 */
export async function collectSearchNmIdsPages(pageUrl, maxPages, log) {
  const merged = [];
  const seen = new Set();
  const errors = [];
  const lim = Math.max(1, Math.min(20, parseInt(maxPages, 10) || 2));
  for (let pg = 1; pg <= lim; pg++) {
    let url;
    try {
      url = buildV18UrlFromAnyUrl(pageUrl, pg);
    } catch (e) {
      errors.push(`第${pg}页 URL 构造失败: ${e && e.message ? e.message : e}`);
      if (typeof log === "function") log(`第 ${pg} 页 URL 构造失败: ${e && e.message ? e.message : e}`);
      break;
    }
    if (typeof log === "function") log(`v18/search 拉第 ${pg} 页 …`);
    let res;
    try {
      res = await fetchV18Once(url, "https://www.wildberries.ru/");
    } catch (e) {
      const msg = e && e.message ? e.message : String(e);
      errors.push(`第${pg}页 fetch 失败: ${msg}`);
      if (typeof log === "function") log(`第 ${pg} 页 fetch 失败: ${msg}`);
      continue;
    }
    if (!res.ok) {
      errors.push(`第${pg}页 HTTP ${res.status}`);
      if (typeof log === "function") log(`第 ${pg} 页 HTTP ${res.status}（可能 Cookie 失效或 antibot）`);
      continue;
    }
    if (!res.json) {
      errors.push(`第${pg}页 非 JSON`);
      if (typeof log === "function") log(`第 ${pg} 页 返回非 JSON（可能 antibot HTML）`);
      continue;
    }
    const chunk = nmIdsFromV18Json(res.json);
    if (typeof log === "function") log(`第 ${pg} 页：${chunk.length} 个 nm`);
    for (const x of chunk) {
      if (!seen.has(x)) {
        seen.add(x);
        merged.push(x);
      }
    }
    const tot = v18CatalogTotal(res.json);
    if (tot != null && seen.size >= tot) {
      if (typeof log === "function") log(`已收齐 total=${tot}，不再请求后续页`);
      break;
    }
    if (tot != null && pg * V18_DEFAULT_SPP >= tot) break;
  }
  return { nmIds: merged, errors };
}
