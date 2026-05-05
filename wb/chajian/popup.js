import {
  apiFetch,
  getServerBase,
  getSessionToken,
  loginRequest,
  setServerBaseUrl,
  setSessionToken,
} from "./lib/api.js";

function setMsg(text, cls) {
  const el = document.getElementById("msg");
  if (!el) return;
  el.textContent = text || "";
  el.className = cls || "";
}

function originPattern(base) {
  const u = new URL(base);
  return `${u.origin}/*`;
}

async function refreshAuthStatus() {
  const el = document.getElementById("auth-status");
  if (!el) return;
  const base = await getServerBase();
  const tok = await getSessionToken();
  if (!tok) {
    el.className = "auth-status logged-out";
    el.textContent = `未登录 · ${base}`;
    return;
  }
  try {
    const r = await apiFetch("/api/auth/me", { method: "GET" });
    const data = await r.json();
    const name =
      (data?.user && (data.user.username || data.user.display_name)) || "已登录";
    el.className = "auth-status logged-in";
    el.textContent = `${name} · ${base}`;
  } catch {
    el.className = "auth-status logged-in";
    el.textContent = `已登录（会话有效） · ${base}`;
  }
}

async function loadFormFromStorage() {
  const base = await getServerBase();
  const sb = document.getElementById("server-base");
  if (sb) sb.value = base;
  const { lastUsername } = await chrome.storage.local.get(["lastUsername"]);
  const un = document.getElementById("username");
  if (un && lastUsername) un.value = lastUsername;
}

document.getElementById("open-options")?.addEventListener("click", (e) => {
  e.preventDefault();
  if (chrome.runtime.openOptionsPage) chrome.runtime.openOptionsPage();
});

document.getElementById("btn-login")?.addEventListener("click", async () => {
  setMsg("");
  const baseRaw = document.getElementById("server-base")?.value?.trim() || "";
  let base = baseRaw.replace(/\/+$/, "");
  try {
    new URL(base);
  } catch {
    setMsg("请先填写有效的服务器根地址（含 http:// 或 https://）", "err");
    return;
  }
  await setServerBaseUrl(base);
  try {
    await chrome.permissions.request({ origins: [originPattern(base)] });
  } catch {
    /* 可能已在 manifest 中授权 */
  }
  const username = document.getElementById("username")?.value?.trim() || "";
  const password = document.getElementById("password")?.value || "";
  if (!username) {
    setMsg("请填写用户名", "err");
    return;
  }
  const { ok, data } = await loginRequest(username, password);
  if (ok && data?.token) {
    await setSessionToken(data.token);
    await chrome.storage.local.set({ lastUsername: username });
    setMsg("登录成功", "ok");
    await refreshAuthStatus();
  } else {
    setMsg(data?.error || "登录失败", "err");
    await refreshAuthStatus();
  }
});

document.getElementById("btn-logout")?.addEventListener("click", async () => {
  setMsg("");
  const tok = await getSessionToken();
  if (tok) {
    try {
      await apiFetch("/api/auth/logout", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ token: tok }),
      });
    } catch {
      /* 忽略 */
    }
  }
  await setSessionToken("");
  setMsg("已退出", "muted");
  await refreshAuthStatus();
});

async function ensureToken() {
  const t = await getSessionToken();
  if (!t) {
    setMsg("请先在上方填写服务器地址、账号密码并点击「登录」。", "err");
    return null;
  }
  return t;
}

document.getElementById("btn-from-tab")?.addEventListener("click", async () => {
  setMsg("");
  const t = await ensureToken();
  if (!t) return;
  try {
    const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
    const u = tab?.url || "";
    const m = u.match(/catalog\/(\d+)\/detail\.aspx/i) || u.match(/\/(\d{6,})\/detail/i);
    const card = u.match(/wildberries\.ru\/.*?\/(\d{6,})\//i);
    const n = m ? m[1] : card ? card[1] : "";
    if (!n) {
      setMsg("当前标签页未识别到 WB 商品 nm_id。", "err");
      return;
    }
    document.getElementById("nm-input").value = n;
    setMsg(`已填入 nm_id=${n}`, "ok");
  } catch (e) {
    setMsg(String(e), "err");
  }
});

document.getElementById("btn-collect")?.addEventListener("click", async () => {
  setMsg("采集中…", "muted");
  const t = await ensureToken();
  if (!t) return;
  const raw = document.getElementById("nm-input")?.value?.trim() || "";
  const nm = parseInt(raw, 10);
  if (!Number.isFinite(nm) || nm <= 0) {
    setMsg("请输入有效 nm_id", "err");
    return;
  }
  try {
    const res = await chrome.runtime.sendMessage({ type: "COLLECT_NM", nmId: nm });
    if (res?.ok) {
      setMsg(res.data?.message || "采集成功", "ok");
    } else {
      const err = res?.data?.error || res?.error || "采集失败";
      setMsg(err, "err");
    }
  } catch (e) {
    setMsg(String(e), "err");
  }
});

function parseNmList(text) {
  const s = (text || "").replace(/,/g, " ").split(/\s+/);
  const out = [];
  for (const x of s) {
    const n = parseInt(x, 10);
    if (Number.isFinite(n) && n > 0) out.push(n);
  }
  return [...new Set(out)];
}

// （已回滚）搜索/列队采集相关逻辑

document.getElementById("btn-load-shops")?.addEventListener("click", async () => {
  setMsg("");
  const t = await ensureToken();
  if (!t) return;
  try {
    const r = await apiFetch("/api/user/shops", { method: "GET" });
    const data = await r.json();
    if (!data?.ok) {
      setMsg(data?.error || "拉取店铺失败", "err");
      return;
    }
    const sel = document.getElementById("shop-select");
    if (!sel) return;
    sel.innerHTML = '<option value="">— 选择店铺 —</option>';
    for (const sh of data.shops || []) {
      const sid = String(sh.seller_sid || "").trim();
      if (!sid) continue;
      const name = (sh.shop_name || sid).slice(0, 80);
      const opt = document.createElement("option");
      opt.value = sid;
      opt.textContent = `${name} (${sid})`;
      sel.appendChild(opt);
    }
    setMsg(`已加载 ${sel.options.length - 1} 个店铺`, "ok");
  } catch (e) {
    setMsg(String(e), "err");
  }
});

document.getElementById("shop-select")?.addEventListener("change", () => {
  const sel = document.getElementById("shop-select");
  const v = sel?.value || "";
  const inp = document.getElementById("seller-sid");
  if (inp && v) inp.value = v;
});

function formatWbDirectTestRows(rows) {
  if (!Array.isArray(rows)) return String(rows);
  const lines = [];
  for (const r of rows) {
    lines.push(r.step || "");
    lines.push(
      `  连通:${r.reachable ? "是" : "否"} HTTP:${r.httpStatus ?? "—"} ${r.okHint || ""}`
    );
    if (r.detail) lines.push(`  ${r.detail.slice(0, 600)}${r.detail.length > 600 ? "…" : ""}`);
    lines.push("");
  }
  return lines.join("\n").trim();
}

document.getElementById("btn-wb-api-test")?.addEventListener("click", async () => {
  setMsg("");
  const t = await ensureToken();
  if (!t) return;
  const sel = document.getElementById("shop-select");
  const sid =
    (sel?.value || "").trim() ||
    (document.getElementById("seller-sid")?.value || "").trim();
  if (!sid) {
    setMsg("请先「拉取我的店铺」并选择一家，或在 seller_sid 输入框填写。", "err");
    return;
  }
  setMsg("正在从服务器取 WB Token 并测试直连…", "muted");
  try {
    const r = await apiFetch(`/api/chajian/wb-token?seller_sid=${encodeURIComponent(sid)}`);
    const rawText = await r.text();
    let j = {};
    try {
      j = rawText ? JSON.parse(rawText) : {};
    } catch {
      j = {};
    }
    if (r.status === 404) {
      setMsg(
        "接口不存在：请把采集台更新到含 GET /api/chajian/wb-token 的版本并重启服务。也可在扩展「选项页」用手动 Token 测试。",
        "err"
      );
      return;
    }
    if (!j?.ok || !j.wb_api_token) {
      setMsg(j?.error || `拉取 WB Token 失败（HTTP ${r.status}）`, "err");
      return;
    }
    const res = await chrome.runtime.sendMessage({
      type: "WB_DIRECT_API_TEST",
      token: j.wb_api_token,
    });
    if (chrome.runtime.lastError) {
      setMsg(chrome.runtime.lastError.message || "后台测试失败", "err");
      return;
    }
    if (!res?.ok) {
      setMsg(res?.error || "WB 直连测试失败", "err");
      return;
    }
    setMsg(formatWbDirectTestRows(res.rows) || "无明细", "ok");
  } catch (e) {
    setMsg(String(e), "err");
  }
});

document.getElementById("btn-publish")?.addEventListener("click", async () => {
  setMsg("发布请求已提交，耗时可能数分钟，请勿关闭浏览器…", "muted");
  const t = await ensureToken();
  if (!t) return;
  const ids = parseNmList(document.getElementById("publish-ids")?.value || "");
  const seller_sid = document.getElementById("seller-sid")?.value?.trim() || "";
  if (!ids.length) {
    setMsg("请填写要发布的 nm_id", "err");
    return;
  }
  if (!seller_sid) {
    setMsg("请填写或选择 seller_sid", "err");
    return;
  }
  try {
    const res = await chrome.runtime.sendMessage({
      type: "PUBLISH",
      nm_ids: ids,
      seller_sid,
    });
    if (res?.ok) {
      const lines = [res.data?.message || "发布完成"];
      const wd = res.data?.wb_details;
      if (Array.isArray(wd) && wd.length) {
        for (const d of wd.slice(0, 8)) {
          lines.push(`nm ${d.nm_id} → ${d.row_ok ? "OK" : "失败"} ${d.seller_nm_id || ""} ${d.row_error || ""}`);
        }
        if (wd.length > 8) lines.push(`… 共 ${wd.length} 条见 wb_details`);
      }
      setMsg(lines.join("\n"), "ok");
    } else {
      const err = res?.data?.error || res?.error || "发布失败";
      setMsg(err, "err");
    }
  } catch (e) {
    setMsg(String(e), "err");
  }
});

// ──────── 搜索词列队采集（扩展前端跑） ────────

const cqState = {
  pollTimer: 0,
  logSince: 0,
};

function escapeHtml(s) {
  return String(s == null ? "" : s)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function fmtStatusZh(s) {
  return ({ queued: "待执行", running: "采集中", done: "已完成", error: "失败", cancelled: "已取消" })[s] || s;
}

function renderQueueAndLog(state) {
  const ul = document.getElementById("cq-tasks");
  if (ul) {
    if (!state.queue || !state.queue.length) {
      ul.innerHTML = '<li class="empty">暂无任务</li>';
    } else {
      ul.innerHTML = state.queue
        .slice()
        .reverse()
        .map((t) => {
          const total = (t.nm_ids && t.nm_ids.length) || 0;
          const kw = (t.keyword || "").slice(0, 40);
          return (
            `<li><span class="st-${t.status}">${fmtStatusZh(t.status)}</span> · ` +
            `${escapeHtml(kw)}${t.kw_ru ? " → " + escapeHtml(t.kw_ru) : ""} · ` +
            `${t.processed || 0} / ${total}（入库 ${t.saved || 0}） · 页 ${t.max_pages}</li>`
          );
        })
        .join("");
    }
  }
  const rt = document.getElementById("cq-runtime");
  if (rt) {
    if (state.running && state.paused) rt.textContent = "已暂停（当前 nm 完成后停住）";
    else if (state.running) rt.textContent = "运行中" + (state.currentTaskId ? "（task=" + String(state.currentTaskId).slice(0, 10) + ")" : "");
    else rt.textContent = "未启动";
  }
  if (state.lines && state.lines.length) {
    const pre = document.getElementById("cq-log");
    if (pre) {
      if (pre.dataset.placeholder !== "0") {
        pre.textContent = "";
        pre.dataset.placeholder = "0";
      }
      let buf = "";
      for (const ln of state.lines) {
        const d = new Date(ln.ts || Date.now());
        const hh = String(d.getHours()).padStart(2, "0");
        const mm = String(d.getMinutes()).padStart(2, "0");
        const ss = String(d.getSeconds()).padStart(2, "0");
        buf += `[${hh}:${mm}:${ss}] ${ln.msg || ""}\n`;
        if (ln.seq && ln.seq > cqState.logSince) cqState.logSince = ln.seq;
      }
      pre.textContent += buf;
      pre.scrollTop = pre.scrollHeight;
    }
  }
  if (typeof state.latest_seq === "number" && state.latest_seq > cqState.logSince) {
    cqState.logSince = state.latest_seq;
  }
}

async function cqRefresh() {
  try {
    const r = await chrome.runtime.sendMessage({
      type: "COLLECT_QUEUE_STATE",
      since: cqState.logSince,
    });
    if (r && r.ok) renderQueueAndLog(r);
  } catch {
    /* 忽略 */
  }
}

document.getElementById("cq-enqueue")?.addEventListener("click", async () => {
  const t = await ensureToken();
  if (!t) return;
  const raw = (document.getElementById("cq-keyword")?.value || "").trim();
  const pages = parseInt(document.getElementById("cq-pages")?.value || "2", 10) || 2;
  if (!raw) {
    setMsg("请填写关键词或 URL", "err");
    return;
  }
  const lc = raw.toLowerCase();
  const looksUrl =
    lc.startsWith("http://") ||
    lc.startsWith("https://") ||
    lc.startsWith("//") ||
    lc.includes("wildberries.ru");
  const body = { type: "COLLECT_QUEUE_ENQUEUE", max_pages: pages };
  if (looksUrl) body.page_url = raw;
  else body.keyword = raw;
  setMsg("已加入列队", "ok");
  try {
    const r = await chrome.runtime.sendMessage(body);
    if (r && r.ok) {
      const inEl = document.getElementById("cq-keyword");
      if (inEl) inEl.value = "";
      cqRefresh();
    } else {
      setMsg((r && r.error) || "加入列队失败", "err");
    }
  } catch (e) {
    setMsg(String(e), "err");
  }
});

document.getElementById("cq-start")?.addEventListener("click", async () => {
  // 兼顾「启动 worker」与「从暂停恢复」
  await chrome.runtime.sendMessage({ type: "COLLECT_QUEUE_RESUME" });
  await chrome.runtime.sendMessage({ type: "COLLECT_QUEUE_START" });
  cqRefresh();
});
document.getElementById("cq-pause")?.addEventListener("click", async () => {
  await chrome.runtime.sendMessage({ type: "COLLECT_QUEUE_PAUSE" });
  cqRefresh();
});
document.getElementById("cq-clear")?.addEventListener("click", async () => {
  if (!confirm("确认清空所有「待执行」任务？正在跑的不受影响。")) return;
  await chrome.runtime.sendMessage({ type: "COLLECT_QUEUE_CLEAR" });
  cqRefresh();
});
document.getElementById("cq-open-seerfar")?.addEventListener("click", () => {
  try {
    chrome.tabs.create({ url: chrome.runtime.getURL("seerfar.html") });
  } catch (e) {
    setMsg(String(e), "err");
  }
});
document.getElementById("cq-log-clear")?.addEventListener("click", async () => {
  await chrome.runtime.sendMessage({ type: "COLLECT_QUEUE_LOG_CLEAR" });
  const pre = document.getElementById("cq-log");
  if (pre) {
    pre.textContent = "（已清空）";
    pre.dataset.placeholder = "1";
  }
});
document.getElementById("cq-keyword")?.addEventListener("keydown", (e) => {
  if (e.key === "Enter") {
    e.preventDefault();
    document.getElementById("cq-enqueue")?.click();
  }
});

(async () => {
  await loadFormFromStorage();
  await refreshAuthStatus();
  // 启动列队 UI 轮询
  cqRefresh();
  cqState.pollTimer = setInterval(cqRefresh, 2000);
})();
