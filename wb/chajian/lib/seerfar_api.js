/**
 * 直连 seerfar.cn（绕开本地后端代理）。
 * 凭据持久化在 chrome.storage.local：{ sfLoginName, sfBearerToken, sfVisitorId }
 *
 * 与 wbweb/api_server.py 后端代理同源逻辑：
 *   登录: POST https://www.seerfar.cn/user-center/login/v2 → 解析 token
 *   搜索: POST https://www.seerfar.cn/product-report/product/wb/search
 *         Authorization: Bearer <token>
 */

const KEY = {
  loginName: "sfLoginName",
  password: "sfPassword",
  bearer: "sfBearerToken",
  visitor: "sfVisitorId",
};

const SF_HEADERS_BASE = {
  Accept: "application/json, text/plain, */*",
  "Client-Language": "zh-CN",
  Origin: "https://seerfar.cn",
  Referer: "https://seerfar.cn/",
  "User-Agent":
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
};

export async function getSfCreds() {
  const obj = await chrome.storage.local.get([
    KEY.loginName,
    KEY.password,
    KEY.bearer,
    KEY.visitor,
  ]);
  return {
    loginName: obj[KEY.loginName] || "",
    password: obj[KEY.password] || "",
    bearer: obj[KEY.bearer] || "",
    visitor: obj[KEY.visitor] || "",
  };
}

export async function setSfCreds({ loginName, password, bearer, visitor }) {
  const patch = {};
  if (loginName != null) patch[KEY.loginName] = String(loginName);
  if (password != null) patch[KEY.password] = String(password);
  if (bearer != null) patch[KEY.bearer] = String(bearer);
  if (visitor != null) patch[KEY.visitor] = String(visitor);
  if (Object.keys(patch).length) await chrome.storage.local.set(patch);
}

export async function clearSfBearer() {
  await chrome.storage.local.remove([KEY.bearer]);
}

/** 解析 Seerfar 登录响应里的 token。与后端 _handle_seerfar_login 一致：data.data.token。 */
function extractToken(data) {
  if (!data || typeof data !== "object") return "";
  const cands = [
    data.data && data.data.token,
    data.data && data.data.accessToken,
    data.token,
    data.accessToken,
    data.result && data.result.token,
  ];
  for (const c of cands) {
    if (typeof c === "string" && c.trim()) return c.trim();
  }
  return "";
}

/** Seerfar 业务码：200 = 成功；4042 = 需滑动验证；其它皆失败。 */
function isSeerfarSuccessCode(c) {
  // 兼容 code 缺失（少数接口直接返回 data 在顶层）：缺 code 时不主动判失败，交给 token 检查
  if (c == null) return true;
  const n = typeof c === "number" ? c : parseInt(c, 10);
  if (!Number.isFinite(n)) return true;
  return n === 200 || n === 0;
}

function seerfarErrorMessage(data) {
  if (!data || typeof data !== "object") return "";
  return String(data.msg || data.message || data.error || "").trim();
}

export async function sfLogin({ loginName, password, captchaVO, fingerprint }) {
  const url = "https://www.seerfar.cn/user-center/login/v2";
  const body = {
    loginName: String(loginName || "").trim(),
    password: String(password || "").trim(),
    type: 0,
    clientType: "BROWSER",
  };
  if (captchaVO && typeof captchaVO === "object") body.captchaVO = captchaVO;
  if (fingerprint && typeof fingerprint === "object") body.fingerprint = fingerprint;
  const r = await fetch(url, {
    method: "POST",
    headers: {
      ...SF_HEADERS_BASE,
      "Content-Type": "application/json; charset=utf-8",
      Referer: "https://www.seerfar.cn/admin/sign-in.html",
    },
    body: JSON.stringify(body),
    credentials: "include",
  });
  const text = await r.text();
  let data = null;
  try {
    data = text ? JSON.parse(text) : null;
  } catch {
    data = null;
  }
  if (!r.ok) {
    return { ok: false, status: r.status, error: seerfarErrorMessage(data) || `HTTP ${r.status}`, data };
  }
  const code = data && data.code;
  const token = extractToken(data);
  if (token && isSeerfarSuccessCode(code)) {
    return { ok: true, status: r.status, token, data };
  }
  // 失败分支：拿不到 token，或 code 表示失败
  let err = seerfarErrorMessage(data) || (code != null ? `code=${code}` : "未知错误");
  if (code === 4042 || /captcha|滑动/i.test(err)) {
    err += "（需滑动验证：到 seerfar.cn 网页登录后手动粘贴 Bearer Token）";
  }
  if (!token && isSeerfarSuccessCode(code)) {
    err = "登录响应未找到 Token（response: " + JSON.stringify(data).slice(0, 200) + ")";
  }
  return { ok: false, status: r.status, error: err, code, data };
}

export async function sfSearch({ bearer, visitor, body }) {
  const tok = String(bearer || "").trim();
  if (!tok) return { ok: false, status: 0, error: "缺 Bearer Token" };
  const url = "https://www.seerfar.cn/product-report/product/wb/search";
  const headers = {
    ...SF_HEADERS_BASE,
    "Content-Type": "application/json; charset=utf-8",
    Authorization: tok.toLowerCase().startsWith("bearer ") ? tok : `Bearer ${tok}`,
  };
  if (visitor) headers.visitorId = visitor;
  const r = await fetch(url, {
    method: "POST",
    headers,
    body: JSON.stringify(body || {}),
    credentials: "include",
  });
  const text = await r.text();
  let data = null;
  try {
    data = text ? JSON.parse(text) : null;
  } catch {
    data = null;
  }
  if (!r.ok) {
    return { ok: false, status: r.status, error: seerfarErrorMessage(data) || `HTTP ${r.status}`, data };
  }
  const code = data && data.code;
  if (!isSeerfarSuccessCode(code)) {
    let err = seerfarErrorMessage(data) || `code=${code}`;
    if (code === 401 || code === 403) err += "（Token 失效，请重新登录或粘贴新 Token）";
    return { ok: false, status: r.status, error: err, code, data };
  }
  return { ok: true, status: r.status, data };
}

/** 默认 search body —— 与 _wbweb_seerfar_wb_search_body_default 对齐。 */
export function defaultSearchBody() {
  return {
    reviewCount: { min: null, max: null },
    reviewRating: { min: null, max: null },
    questionsAndAnswers: { min: null, max: null },
    price: { min: null, max: null },
    monthlyRevenue: { min: null, max: null },
    monthlySales: { min: null, max: null },
    monthlySalesRate: { min: null, max: null },
    sellers: { min: null, max: null },
    weight: { min: null, max: null },
    volume: { min: null, max: null },
    ratingsRate: { min: null, max: null },
    grossMargin: { min: null, max: null },
    variants: { min: null, max: null },
    creationDate: null,
    categoryIds: null,
    fulfillment: [],
    titleKeywords: [],
    excludeTitleKeywords: [],
    skus: [],
    sellerName: [],
    brand: { type: 0, brandName: [] },
    variationsMerge: 0,
    searchDate: "",
    sellerType: 0,
    filterRemoveProduct: true,
    page: {
      pageNumber: 1,
      pageSize: 20,
      orders: [{ field: "revenue", direction: "DESC" }],
    },
  };
}

/** 在 obj 上覆盖 patch，仅对值非 null/空数组的字段生效（深合并简化版）。 */
export function mergeBody(base, patch) {
  const out = JSON.parse(JSON.stringify(base));
  if (!patch || typeof patch !== "object") return out;
  for (const k of Object.keys(patch)) {
    const v = patch[k];
    if (v && typeof v === "object" && !Array.isArray(v) && out[k] && typeof out[k] === "object" && !Array.isArray(out[k])) {
      out[k] = mergeBody(out[k], v);
    } else {
      out[k] = v;
    }
  }
  return out;
}
