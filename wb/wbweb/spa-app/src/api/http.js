/**
 * 轻量 fetch 封装 —— 自动带上 X-Session-Token，统一 JSON 处理。
 * 与 legacy window.WbSession 兼容：读同一份 localStorage['wb_session_token']。
 */
const KEY = "wb_session_token";
const IMPERSONATE_KEY = "wb_impersonate_user_id";

function getToken() {
  try {
    return localStorage.getItem(KEY) || "";
  } catch (e) {
    return "";
  }
}

function setToken(tok) {
  try {
    if (tok) localStorage.setItem(KEY, tok);
    else localStorage.removeItem(KEY);
  } catch (e) {}
}

function getImpersonate() {
  try {
    return localStorage.getItem(IMPERSONATE_KEY) || "";
  } catch (e) {
    return "";
  }
}

async function request(path, opts = {}) {
  const method = (opts.method || "GET").toUpperCase();
  const headers = Object.assign(
    {
      Accept: "application/json",
    },
    opts.headers || {},
  );
  const tok = getToken();
  if (tok) headers["X-Session-Token"] = tok;
  const imp = getImpersonate();
  if (imp) headers["X-Impersonate-User-Id"] = imp;

  let body = opts.body;
  if (body && typeof body === "object" && !(body instanceof FormData)) {
    headers["Content-Type"] = "application/json";
    body = JSON.stringify(body);
  }

  let url = path;
  if (opts.query) {
    const qs = new URLSearchParams(
      Object.fromEntries(
        Object.entries(opts.query).filter(([, v]) => v !== undefined && v !== null && v !== ""),
      ),
    ).toString();
    if (qs) url += (url.indexOf("?") >= 0 ? "&" : "?") + qs;
  }

  const res = await fetch(url, { method, headers, body });
  const ct = res.headers.get("content-type") || "";
  const isJson = ct.indexOf("application/json") >= 0;
  const payload = isJson ? await res.json().catch(() => ({})) : await res.text();

  if (!res.ok) {
    const err = new Error((isJson && (payload.error || payload.message)) || res.statusText || "请求失败");
    err.status = res.status;
    err.payload = payload;
    if (res.status === 401) {
      setToken("");
    }
    throw err;
  }
  return payload;
}

export const http = {
  get: (path, opts = {}) => request(path, { ...opts, method: "GET" }),
  post: (path, body, opts = {}) => request(path, { ...opts, method: "POST", body }),
  put: (path, body, opts = {}) => request(path, { ...opts, method: "PUT", body }),
  del: (path, opts = {}) => request(path, { ...opts, method: "DELETE" }),
};

export const auth = {
  getToken,
  setToken,
  getImpersonate,
  clear() {
    setToken("");
    try {
      localStorage.removeItem(IMPERSONATE_KEY);
    } catch (e) {}
  },
};
