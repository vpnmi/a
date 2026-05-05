import { apiFetch, loginRequest } from "./lib/api.js";

const msg = (text, cls) => {
  const el = document.getElementById("msg");
  if (!el) return;
  el.textContent = text || "";
  el.className = cls || "";
};

async function load() {
  const { serverBaseUrl, sessionToken } = await chrome.storage.local.get(["serverBaseUrl", "sessionToken"]);
  document.getElementById("server-base").value = serverBaseUrl || "http://81.68.81.201:8765";
  if (sessionToken) msg("当前已保存登录令牌，可直接使用弹窗采集/发布。", "ok");
}

function originPattern(base) {
  const u = new URL(base);
  return `${u.origin}/*`;
}

document.getElementById("btn-save-url")?.addEventListener("click", async () => {
  msg("");
  let base = document.getElementById("server-base").value.trim().replace(/\/+$/, "");
  try {
    new URL(base);
  } catch {
    msg("URL 无效", "err");
    return;
  }
  const pat = originPattern(base);
  try {
    const granted = await chrome.permissions.request({ origins: [pat] });
    if (!granted) {
      msg("未授予权限，扩展可能无法访问该服务器。", "err");
    }
  } catch (e) {
    msg(`权限请求: ${e}`, "err");
  }
  await chrome.storage.local.set({ serverBaseUrl: base });
  msg(`已保存 ${base}`, "ok");
});

document.getElementById("btn-login")?.addEventListener("click", async () => {
  msg("");
  const base = document.getElementById("server-base").value.trim().replace(/\/+$/, "");
  await chrome.storage.local.set({ serverBaseUrl: base });
  const username = document.getElementById("username").value.trim();
  const password = document.getElementById("password").value;
  const { ok, data } = await loginRequest(username, password);
  if (ok && data?.token) {
    await chrome.storage.local.set({ sessionToken: data.token });
    msg("登录成功", "ok");
  } else {
    msg(data?.error || "登录失败", "err");
  }
});

document.getElementById("btn-ping")?.addEventListener("click", async () => {
  msg("");
  const base = document.getElementById("server-base").value.trim().replace(/\/+$/, "");
  await chrome.storage.local.set({ serverBaseUrl: base });
  try {
    const r = await apiFetch("/api/chajian/ping");
    const j = await r.json();
    msg(JSON.stringify(j), r.ok ? "ok" : "err");
  } catch (e) {
    msg(String(e), "err");
  }
});

function formatWbTestRows(rows) {
  if (!Array.isArray(rows)) return String(rows);
  const lines = [];
  for (const r of rows) {
    lines.push(r.step || "");
    lines.push(
      `  连通: ${r.reachable ? "是" : "否"} · HTTP: ${r.httpStatus ?? "—"} · ${r.okHint || ""}`
    );
    if (r.detail) lines.push(`  详情: ${r.detail}`);
    lines.push("");
  }
  return lines.join("\n");
}

async function runWbDirectTestWithToken(token) {
  const outEl = document.getElementById("wb-test-out");
  if (outEl) outEl.textContent = "";
  const t = (token || "").trim();
  if (!t) {
    msg("没有可用的 WB Token", "err");
    return;
  }
  msg("WB 直连测试中…", "");
  try {
    const res = await chrome.runtime.sendMessage({ type: "WB_DIRECT_API_TEST", token: t });
    if (chrome.runtime.lastError) {
      msg(chrome.runtime.lastError.message || "扩展消息失败", "err");
      return;
    }
    if (!res?.ok) {
      msg(res?.error || "测试失败", "err");
      return;
    }
    msg("WB 直连测试完成，见下方详情。", "ok");
    if (outEl) outEl.textContent = formatWbTestRows(res.rows);
  } catch (e) {
    msg(String(e), "err");
  }
}

async function refreshWbShopSelect() {
  const sel = document.getElementById("wb-shop-for-test");
  if (!sel) return;
  sel.innerHTML = '<option value="">加载中…</option>';
  try {
    const r = await apiFetch("/api/user/shops");
    const j = await r.json();
    if (!j?.ok || !Array.isArray(j.shops)) {
      sel.innerHTML = '<option value="">未登录或无店铺（请先登录）</option>';
      msg(j?.error || "拉取店铺列表失败", "err");
      return;
    }
    sel.innerHTML = '<option value="">— 选择已绑定店铺 —</option>';
    for (const sh of j.shops) {
      const sid = String(sh.seller_sid || "").trim();
      if (!sid) continue;
      const name = String(sh.shop_name || sid).slice(0, 80);
      const opt = document.createElement("option");
      opt.value = sid;
      opt.textContent = `${name} (${sid})`;
      sel.appendChild(opt);
    }
    msg(`已加载 ${j.shops.length} 个店铺`, "ok");
  } catch (e) {
    sel.innerHTML = '<option value="">加载失败</option>';
    msg(String(e), "err");
  }
}

document.getElementById("btn-refresh-wb-shops")?.addEventListener("click", async () => {
  msg("");
  await refreshWbShopSelect();
});

document.getElementById("btn-wb-test-from-server")?.addEventListener("click", async () => {
  msg("");
  const sel = document.getElementById("wb-shop-for-test");
  const sid = sel?.value?.trim() || "";
  if (!sid) {
    msg("请先刷新并选择店铺", "err");
    return;
  }
  try {
    const r = await apiFetch(
      `/api/chajian/wb-token?seller_sid=${encodeURIComponent(sid)}`
    );
    const j = await r.json();
    if (!j?.ok || !j.wb_api_token) {
      msg(j?.error || "服务器未返回 Token", "err");
      return;
    }
    await runWbDirectTestWithToken(j.wb_api_token);
  } catch (e) {
    msg(String(e), "err");
  }
});

document.getElementById("btn-wb-direct-test")?.addEventListener("click", async () => {
  msg("");
  const token = document.getElementById("wb-token-test")?.value?.trim() || "";
  if (!token) {
    msg("请填写 WB API Token，或使用上方「拉取 Token」", "err");
    return;
  }
  await runWbDirectTestWithToken(token);
});

load().then(() => refreshWbShopSelect());
