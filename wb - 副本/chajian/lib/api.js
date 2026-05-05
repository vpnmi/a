/**
 * 与采集台 HTTP API 通信（Bearer 与 Web 相同）。
 *
 * 在 HTTPS 站点内嵌的扩展 iframe（如 WB 顶栏面板）里，对 http:// 的直接 fetch
 * 会触发 Mixed Content 被拦截；非 Service Worker 环境统一经 background 代发。
 */

function isServiceWorkerScope() {
  try {
    return (
      typeof ServiceWorkerGlobalScope !== "undefined" &&
      self instanceof ServiceWorkerGlobalScope
    );
  } catch {
    return false;
  }
}

function flattenHeaders(h) {
  const out = {};
  if (!h) return out;
  if (h instanceof Headers) {
    h.forEach((v, k) => {
      out[k] = v;
    });
    return out;
  }
  if (Array.isArray(h)) {
    for (const [k, v] of h) out[k] = v;
    return out;
  }
  return { ...h };
}

function normalizeBody(body) {
  if (body === undefined || body === null) return undefined;
  if (typeof body === "string" || body instanceof ArrayBuffer) return body;
  return String(body);
}

function proxyFetchViaBackground(url, init = {}) {
  const method = (init.method || "GET").toUpperCase();
  const headers = flattenHeaders(init.headers);
  const body = normalizeBody(init.body);

  return new Promise((resolve, reject) => {
    chrome.runtime.sendMessage(
      {
        type: "PROXY_FETCH",
        url,
        method,
        headers,
        body,
      },
      (resp) => {
        const le = chrome.runtime.lastError;
        if (le) {
          reject(new Error(le.message));
          return;
        }
        if (!resp) {
          reject(new Error("PROXY_FETCH 无响应"));
          return;
        }
        if (resp.error) {
          reject(new Error(resp.error));
          return;
        }
        resolve(
          new Response(resp.body, {
            status: resp.status,
            statusText: resp.statusText,
            headers: new Headers(resp.headers || {}),
          })
        );
      }
    );
  });
}

export async function getServerBase() {
  const { serverBaseUrl } = await chrome.storage.local.get(["serverBaseUrl"]);
  const raw = (serverBaseUrl || "http://81.68.81.201:8765").trim().replace(/\/+$/, "");
  return raw;
}

export async function setServerBaseUrl(url) {
  const raw = (url || "").trim().replace(/\/+$/, "");
  if (raw) await chrome.storage.local.set({ serverBaseUrl: raw });
  return raw || (await getServerBase());
}

export async function getSessionToken() {
  const { sessionToken } = await chrome.storage.local.get(["sessionToken"]);
  return (sessionToken || "").trim();
}

export async function setSessionToken(token) {
  await chrome.storage.local.set({ sessionToken: (token || "").trim() });
}

export async function apiFetch(path, options = {}) {
  const base = await getServerBase();
  const token = await getSessionToken();
  const headers = {
    Accept: "application/json",
    ...(options.headers || {}),
  };
  if (token) headers.Authorization = `Bearer ${token}`;
  const url = path.startsWith("http") ? path : `${base}${path.startsWith("/") ? path : `/${path}`}`;
  const init = { ...options, headers };

  if (isServiceWorkerScope()) {
    return fetch(url, init);
  }
  return proxyFetchViaBackground(url, init);
}

export async function apiPostJson(path, body) {
  const r = await apiFetch(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body || {}),
  });
  const text = await r.text();
  let data = {};
  try {
    data = text ? JSON.parse(text) : {};
  } catch {
    data = { ok: false, error: "响应非 JSON", raw: text.slice(0, 200) };
  }
  return { ok: r.ok, status: r.status, data };
}

export async function loginRequest(username, password) {
  const base = await getServerBase();
  const url = `${base}/api/auth/login`;
  const init = {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ username, password: password || "" }),
  };
  const r = isServiceWorkerScope()
    ? await fetch(url, init)
    : await proxyFetchViaBackground(url, init);
  const data = await r.json().catch(() => ({}));
  return { ok: r.ok, status: r.status, data };
}
