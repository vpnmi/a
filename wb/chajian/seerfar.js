/**
 * 第三方选品页（独立 chrome-extension:// 全屏页面）。
 * 直连 seerfar.cn 登录 + 查询；选中商品后通过 service_worker 加入采集列队。
 */

import {
  getSfCreds,
  setSfCreds,
  sfLogin,
  sfSearch,
  defaultSearchBody,
  mergeBody,
} from "./lib/seerfar_api.js";
import { apiFetch } from "./lib/api.js";

const state = {
  rows: [],
  total: 0,
  pageNumber: 1,
  pageSize: 20,
  searchBusy: false,
  /** 已确认应用的类目：Map<nodeId, {label, leafIds:[number]}>。leafIds 在选中时即查询 leaves-under。 */
  catApplied: new Map(),
  /** modal 内暂存（点确定后才同步到 catApplied） */
  catTemp: new Map(),
  catSearchTimer: null,
  /** modal 内当前层级面包屑：[{id, name}]；空数组 = 顶级 */
  catTrail: [],
  /** 当前左列展示的 items（top-level 或 drill 后的某层） */
  catLeftItems: [],
  /** 左列当前 focus 的节点 id（决定右列展示哪个 parent 的子项） */
  catFocusedLeftId: null,
  /** 右列展示的 items（catFocusedLeftId 的子项） */
  catRightItems: [],
};

// ────── chrome.storage.local 缓存 ──────
const CAT_CACHE_KEY = "wbCatTreeCache";
const CAT_CACHE_TTL_MS = 24 * 60 * 60 * 1000; // 24h
const _catMemCache = { byParent: {}, leavesUnder: {}, fetchedAt: 0 };

async function catCacheLoad() {
  if (_catMemCache.fetchedAt && Date.now() - _catMemCache.fetchedAt < CAT_CACHE_TTL_MS) {
    return _catMemCache;
  }
  try {
    const obj = await chrome.storage.local.get([CAT_CACHE_KEY]);
    const v = obj && obj[CAT_CACHE_KEY];
    if (v && typeof v === "object" && Number.isFinite(v.fetchedAt)) {
      if (Date.now() - v.fetchedAt < CAT_CACHE_TTL_MS) {
        _catMemCache.byParent = v.byParent || {};
        _catMemCache.leavesUnder = v.leavesUnder || {};
        _catMemCache.fetchedAt = v.fetchedAt;
        return _catMemCache;
      }
    }
  } catch {
    /* 忽略 */
  }
  return _catMemCache;
}

function catCachePersist() {
  try {
    chrome.storage.local.set({
      [CAT_CACHE_KEY]: {
        byParent: _catMemCache.byParent,
        leavesUnder: _catMemCache.leavesUnder,
        fetchedAt: _catMemCache.fetchedAt || Date.now(),
      },
    });
  } catch {
    /* 忽略 */
  }
}

function catCacheGetBranches(parentKey) {
  return _catMemCache.byParent[parentKey];
}
function catCachePutBranches(parentKey, items) {
  _catMemCache.byParent[parentKey] = items;
  _catMemCache.fetchedAt = Date.now();
  catCachePersist();
}
function catCacheGetLeaves(parentId) {
  return _catMemCache.leavesUnder[String(parentId)];
}
function catCachePutLeaves(parentId, leafIds) {
  _catMemCache.leavesUnder[String(parentId)] = leafIds;
  _catMemCache.fetchedAt = Date.now();
  catCachePersist();
}

async function fetchBranches(parentId) {
  const key = parentId == null ? "_top" : String(parentId);
  const cached = catCacheGetBranches(key);
  if (Array.isArray(cached)) return { ok: true, items: cached, fromCache: true };
  let url = "/api/wb/subject-catalog/local-branches";
  if (parentId != null) url += "?parent_id=" + encodeURIComponent(parentId);
  const r = await apiJson(url);
  if (r.ok && r.data && r.data.ok && Array.isArray(r.data.items)) {
    catCachePutBranches(key, r.data.items);
    return { ok: true, items: r.data.items, fromCache: false };
  }
  return {
    ok: false,
    items: [],
    error: (r.data && r.data.error) || `HTTP ${r.status}`,
  };
}

async function fetchLeavesUnder(parentId) {
  const cached = catCacheGetLeaves(parentId);
  if (Array.isArray(cached)) return { ok: true, leafIds: cached, fromCache: true };
  const r = await apiJson(
    "/api/wb/subject-catalog/leaves-under?parent_id=" + encodeURIComponent(parentId)
  );
  if (r.ok && r.data && r.data.ok && Array.isArray(r.data.leaf_ids)) {
    catCachePutLeaves(parentId, r.data.leaf_ids);
    return { ok: true, leafIds: r.data.leaf_ids, fromCache: false };
  }
  return {
    ok: false,
    leafIds: [],
    error: (r.data && r.data.error) || `HTTP ${r.status}`,
  };
}

const $ = (id) => document.getElementById(id);
const setText = (id, t) => {
  const el = $(id);
  if (el) el.textContent = t || "";
};

function status(id, msg, cls) {
  const el = $(id);
  if (!el) return;
  el.textContent = msg || "";
  el.className = cls === "err" ? "err" : cls === "ok" ? "ok" : "muted";
}

function tokenize(s) {
  return String(s || "")
    .split(/[\s,，;；]+/)
    .map((x) => x.trim())
    .filter(Boolean);
}

function num(s) {
  const x = parseFloat(String(s).replace(",", "."));
  return Number.isFinite(x) ? x : null;
}

function fmtRub(n) {
  if (n == null || n === "") return "—";
  const x = Number(n);
  if (!Number.isFinite(x)) return "—";
  const i = Math.round(x);
  const s = String(Math.abs(i));
  let out = "";
  for (let k = 0; k < s.length; k++) {
    if (k > 0 && (s.length - k) % 3 === 0) out += " ";
    out += s[k];
  }
  return (i < 0 ? "-" : "") + out + "₽";
}

function rowImageUrl(row) {
  if (!row) return "";
  const fields = ["imageUrl", "imgUrl", "image", "img"];
  for (const f of fields) {
    const v = row[f];
    if (typeof v === "string" && v.trim()) {
      let u = v.trim();
      if (u.startsWith("//")) u = "https:" + u;
      return u;
    }
  }
  // fallback：用 nm 拼 basket（与扩展 wb_card_fetch 一致估算）
  const nm = row.nmId || row.nm_id || row.id;
  if (nm) {
    const n = parseInt(nm, 10);
    if (Number.isFinite(n)) {
      const vol = Math.floor(n / 100000);
      const part = Math.floor(n / 1000);
      const b = Math.min(48, Math.max(1, Math.floor(vol / 170) + 1));
      const bb = String(b).padStart(2, "0");
      return `https://basket-${bb}.wbbasket.ru/vol${vol}/part${part}/${n}/images/c246x328/1.webp`;
    }
  }
  return "";
}

function escHtml(s) {
  return String(s == null ? "" : s)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

// ──────── 配送方式（fulfillment）─────────

/** 卖家类型 → 决定哪些配送方式可见；隐藏项自动取消勾选。 */
function syncFulVisibilityToSellerType() {
  const st = ($("sf-seller-type")?.value || "all").trim();
  document.querySelectorAll(".ful-tag[data-ful-for]").forEach((lab) => {
    const role = lab.getAttribute("data-ful-for") || "";
    const show =
      st === "all" ||
      role === "both" ||
      (st === "crossBorder" && role === "crossBorder") ||
      (st === "local" && role === "local");
    lab.classList.toggle("ful-hidden", !show);
    if (!show) {
      const cb = lab.querySelector(".sf-ful-cb");
      if (cb && cb.checked) cb.checked = false;
    }
  });
}

/** 复选框值 → Seerfar API 字段：FBS(国内直发) → FBS_DOMESTIC；FBS(海外仓) → FBS_OVERSEAS；其它原样。
 *  特殊：sellerType=crossBorder 且只勾「FBS」未勾子项时，扩展为 [FBS, FBS_DOMESTIC, FBS_OVERSEAS]（与官网行为一致）。
 */
function fulfillmentApiValues(checkedValues, sellerType) {
  const seen = Object.create(null);
  const out = [];
  const raw = (checkedValues || []).map((v) => String(v || "").trim()).filter(Boolean);
  for (const v of raw) {
    let api = v;
    if (v === "FBS(国内直发)") api = "FBS_DOMESTIC";
    else if (v === "FBS(海外仓)") api = "FBS_OVERSEAS";
    if (!seen[api]) {
      seen[api] = true;
      out.push(api);
    }
  }
  if (sellerType === "crossBorder" && raw.length === 1 && raw[0] === "FBS") {
    return ["FBS", "FBS_DOMESTIC", "FBS_OVERSEAS"];
  }
  return out;
}

function readCheckedFulfillment() {
  const out = [];
  document.querySelectorAll(".sf-ful-cb").forEach((cb) => {
    const lab = cb.closest(".ful-tag");
    if (lab && lab.classList.contains("ful-hidden")) return;
    if (cb.checked && cb.value) out.push(cb.value);
  });
  return out;
}

async function loadCredsToForm() {
  const c = await getSfCreds();
  if (c.loginName) $("sf-email").value = c.loginName;
  if (c.password) $("sf-pass").value = c.password;
  if (c.bearer) $("sf-bearer").value = c.bearer;
  if (c.visitor) $("sf-visitor").value = c.visitor;
  status(
    "sf-cred-status",
    c.bearer ? `已就绪 · Token ${c.bearer.length} 字节` : "未就绪",
    c.bearer ? "ok" : "muted"
  );
}

$("sf-btn-save-creds")?.addEventListener("click", async () => {
  await setSfCreds({
    loginName: $("sf-email").value.trim(),
    password: $("sf-pass").value,
    bearer: $("sf-bearer").value.trim(),
    visitor: $("sf-visitor").value.trim(),
  });
  status("sf-cred-status", "已保存到本扩展", "ok");
});

$("sf-btn-login")?.addEventListener("click", async () => {
  const loginName = $("sf-email").value.trim();
  const password = $("sf-pass").value;
  if (!loginName || !password) {
    status("sf-cred-status", "请先填写邮箱 + 密码", "err");
    return;
  }
  status("sf-cred-status", "登录中…", "muted");
  const r = await sfLogin({ loginName, password });
  if (!r.ok) {
    status("sf-cred-status", `登录失败：${r.error || "未知"}`, "err");
    return;
  }
  $("sf-bearer").value = r.token;
  await setSfCreds({ loginName, password, bearer: r.token });
  status("sf-cred-status", `登录成功 · Token ${r.token.length} 字节`, "ok");
});

function buildBody(pageNumber, pageSize) {
  const patch = {};
  const pmn = num($("sf-price-min").value);
  const pmx = num($("sf-price-max").value);
  if (pmn != null || pmx != null) patch.price = { min: pmn, max: pmx };
  const gmn = num($("sf-margin-min").value);
  const gmx = num($("sf-margin-max").value);
  if (gmn != null || gmx != null) patch.grossMargin = { min: gmn, max: gmx };
  const wmn = num($("sf-weight-min").value);
  const wmx = num($("sf-weight-max").value);
  if (wmn != null || wmx != null) patch.weight = { min: wmn, max: wmx };

  const st = $("sf-seller-type").value;
  if (st === "local") patch.sellerType = 0;
  else if (st === "crossBorder") patch.sellerType = 1;
  else patch.sellerType = null;

  // 配送方式：复选 → API 数组（隐藏项不计入）
  const checkedFul = readCheckedFulfillment();
  const fulApi = fulfillmentApiValues(checkedFul, st);
  patch.fulfillment = fulApi;

  const snames = tokenize($("sf-seller-names").value);
  if (snames.length) patch.sellerName = snames;

  const tkw = tokenize($("sf-title-kw").value);
  if (tkw.length) patch.titleKeywords = tkw;
  const exkw = tokenize($("sf-exclude-kw").value);
  if (exkw.length) patch.excludeTitleKeywords = exkw;

  const skus = tokenize($("sf-skus").value);
  if (skus.length)
    patch.skus = skus.map((t) => (/^\d+$/.test(t) ? parseInt(t, 10) : t));

  const sd = $("sf-search-date").value;
  if (sd) patch.searchDate = sd;

  // 类目：把已应用的所有节点 → 叶子 id 全展平去重
  if (state.catApplied.size) {
    const all = [];
    const seen = new Set();
    state.catApplied.forEach((meta) => {
      for (const x of meta.leafIds || []) {
        const s = String(x).trim();
        if (s && !seen.has(s)) {
          seen.add(s);
          all.push(s);
        }
      }
    });
    if (all.length) patch.categoryIds = all;
  }

  patch.page = {
    pageNumber,
    pageSize,
    orders: [
      {
        field: $("sf-sort-field").value || "revenue",
        direction: $("sf-sort-dir").value || "DESC",
      },
    ],
  };

  return mergeBody(defaultSearchBody(), patch);
}

async function doSearch(pageNumber) {
  if (state.searchBusy) return;
  const bearer = $("sf-bearer").value.trim();
  if (!bearer) {
    status("sf-search-status", "缺 Bearer Token：先登录或粘贴 Token", "err");
    return;
  }
  state.searchBusy = true;
  setPagerEnabled(false);
  state.pageSize = parseInt($("sf-page-size").value, 10) || 20;
  state.pageNumber = pageNumber || 1;
  status("sf-search-status", `查询中… 第 ${state.pageNumber} 页`, "muted");
  const body = buildBody(state.pageNumber, state.pageSize);
  const visitor = $("sf-visitor").value.trim();
  let r;
  try {
    r = await sfSearch({ bearer, visitor, body });
  } finally {
    state.searchBusy = false;
  }
  if (!r.ok) {
    let userMsg = r.error || "未知";
    // Seerfar 账号配额相关的英文原文 → 给中文提示
    if (/usage.*reached.*maximum|maximum.*limit|exceeded|quota/i.test(userMsg)) {
      userMsg =
        "Seerfar 账号配额已用完（" +
        userMsg +
        "）— 请到 seerfar.cn 官网充值/升级套餐，或换一个有额度的账号";
    } else if (/token.*invalid|token.*expired|unauthorized|401|403/i.test(userMsg)) {
      userMsg = "Token 失效（" + userMsg + "）— 请重新登录或粘贴新 Token";
    } else if (/captcha|滑动/i.test(userMsg)) {
      userMsg =
        "需滑动验证（" + userMsg + "）— 请到 seerfar.cn 官网手动通过验证后复制 Bearer Token 粘贴回来";
    }
    status("sf-search-status", `查询失败：${userMsg}`, "err");
    setPagerEnabled(true);
    return;
  }
  const d = r.data || {};
  // 与 web 端对齐：仅从 data.records 取行，data.total / data.current / data.size 取分页
  const block = (d.data && typeof d.data === "object") ? d.data : d;
  if (!Array.isArray(block.records)) {
    status(
      "sf-search-status",
      "Seerfar 响应缺少 data.records（结构变了，需对齐字段）",
      "err"
    );
    state.rows = [];
    state.total = 0;
    renderResults();
    return;
  }
  // 过滤明显的占位/演示行（nmId=11111 / 标题 Demo data）
  const rows = block.records.filter((row) => {
    const nm = getNmFromRow(row);
    if (nm === 11111) return false;
    const title = String(row.title || row.name || row.productTitle || "").trim();
    if (/^demo\s*data$/i.test(title)) return false;
    return true;
  });
  const tot = parseInt(block.total ?? block.totalCount ?? rows.length, 10) || rows.length;
  // 服务端返回的当前页号优先，避免本地与服务端漂移
  const serverCur = parseInt(
    block.current ?? block.pageNumber ?? state.pageNumber,
    10
  );
  if (Number.isFinite(serverCur) && serverCur > 0) state.pageNumber = serverCur;
  const serverSize = parseInt(block.size ?? block.pageSize ?? state.pageSize, 10);
  if (Number.isFinite(serverSize) && serverSize > 0) state.pageSize = serverSize;
  state.rows = rows;
  state.total = tot;
  renderResults();
  status(
    "sf-search-status",
    `共 ${tot} 条 · 当前第 ${state.pageNumber} 页（${rows.length} 行）`,
    "ok"
  );
}

function getNmFromRow(row) {
  if (!row) return null;
  const cands = [row.nmId, row.nm_id, row.id, row.skuId, row.sku];
  for (const x of cands) {
    const n = parseInt(x, 10);
    if (Number.isFinite(n) && n > 0) return n;
  }
  return null;
}

function totalPagesNum() {
  const sz = state.pageSize || 20;
  return Math.max(1, Math.ceil((state.total || 0) / sz));
}

function setPagerEnabled(enabled) {
  const prev = $("sf-pg-prev");
  const next = $("sf-pg-next");
  if (!enabled) {
    if (prev) prev.disabled = true;
    if (next) next.disabled = true;
    return;
  }
  const tp = totalPagesNum();
  if (prev) prev.disabled = state.pageNumber <= 1;
  if (next) next.disabled = state.pageNumber >= tp;
}

function renderResults() {
  const tb = $("sf-result-tbody");
  if (!tb) return;
  setText("sf-result-summary", `共 ${state.total} 条 · 第 ${state.pageNumber} 页 · 每页 ${state.pageSize}`);
  const totalPages = totalPagesNum();
  setText("sf-pg-info", `第 ${state.pageNumber} / ${totalPages} 页`);
  setPagerEnabled(true);
  if (!state.rows.length) {
    tb.innerHTML = '<tr><td class="muted" colspan="10" style="text-align:center;padding:20px">无结果</td></tr>';
    return;
  }
  const html = state.rows
    .map((row, idx) => {
      const nm = getNmFromRow(row);
      const img = rowImageUrl(row);
      const wbUrl = nm ? `https://www.wildberries.ru/catalog/${nm}/detail.aspx` : "#";
      const title = row.title || row.name || row.productTitle || "";
      const seller = row.sellerName || row.seller || "";
      const cat = row.categoryPath || row.categoryName || row.category || "";
      const price = row.price ?? row.salePrice ?? row.currentPrice;
      const rev = row.monthlyRevenue ?? row.revenue ?? row.monthRevenue;
      const sales = row.monthlySales ?? row.sales ?? row.monthSales;
      const margin = row.grossMargin ?? row.margin;
      return (
        `<tr data-idx="${idx}">` +
        `<td class="checkbox-cell"><input type="checkbox" class="sf-row-cb" data-nm="${nm || ""}" /></td>` +
        `<td>${img ? `<img class="thumb" src="${escHtml(img)}" alt="" loading="lazy" />` : ""}</td>` +
        `<td class="nm-cell"><a href="${escHtml(wbUrl)}" target="_blank">${nm || "—"}</a></td>` +
        `<td>${escHtml(String(title).slice(0, 80))}</td>` +
        `<td>${fmtRub(price)}</td>` +
        `<td>${fmtRub(rev)}</td>` +
        `<td>${sales == null ? "—" : escHtml(String(sales))}</td>` +
        `<td>${margin == null ? "—" : escHtml(String(margin)) + "%"}</td>` +
        `<td>${escHtml(String(seller).slice(0, 30))}</td>` +
        `<td>${escHtml(String(cat).slice(0, 30))}</td>` +
        `</tr>`
      );
    })
    .join("");
  tb.innerHTML = html;
}

// ──────── 按类目筛选 ────────

async function apiJson(path) {
  const r = await apiFetch(path, { method: "GET" });
  const text = await r.text();
  let d = {};
  try {
    d = text ? JSON.parse(text) : {};
  } catch {
    d = { raw: text };
  }
  return { ok: r.ok, status: r.status, data: d };
}

function renderCatChips(targetId, source) {
  const host = $(targetId);
  if (!host) return;
  if (!source.size) {
    host.innerHTML = "";
    return;
  }
  const parts = [];
  source.forEach((meta, nid) => {
    const label = (meta.label || "").slice(0, 30);
    const cnt = (meta.leafIds && meta.leafIds.length) || 0;
    const tail = cnt > 1 ? `（含 ${cnt} 个叶子类目）` : "";
    parts.push(
      `<span class="cat-chip" data-id="${nid}">` +
        escHtml(label) + escHtml(tail) +
        ` <button type="button" data-id="${nid}" aria-label="移除">×</button>` +
        `</span>`
    );
  });
  host.innerHTML = parts.join("");
  host.querySelectorAll("button[data-id]").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      const id = parseInt(btn.getAttribute("data-id"), 10);
      if (Number.isFinite(id)) {
        if (host.id === "sf-cat-modal-selected") {
          state.catTemp.delete(id);
          renderCatChips("sf-cat-modal-selected", state.catTemp);
          refreshAllCheckboxes();
        } else {
          state.catApplied.delete(id);
          renderCatChips("sf-cat-chips", state.catApplied);
          syncCatHiddenField();
        }
      }
    });
  });
}

function syncCatHiddenField() {
  // 把 leafIds 合并去重写入隐藏域，便于调试 / 兼容旧 web 字段
  const all = [];
  const seen = new Set();
  state.catApplied.forEach((meta) => {
    for (const x of meta.leafIds || []) {
      const s = String(x).trim();
      if (s && !seen.has(s)) {
        seen.add(s);
        all.push(s);
      }
    }
  });
  const el = $("sf-category-ids");
  if (el) el.value = all.length ? JSON.stringify(all) : "";
}

async function openCatModal() {
  // 把已确认状态拷贝到临时态供编辑
  state.catTemp = new Map();
  state.catApplied.forEach((v, k) => {
    state.catTemp.set(k, { label: v.label, leafIds: v.leafIds.slice(0) });
  });
  renderCatChips("sf-cat-modal-selected", state.catTemp);
  $("sf-cat-search-input").value = "";
  $("sf-cat-search-results").innerHTML = "";
  $("sf-cat-search-results").style.display = "none";
  $("sf-cat-two-col").style.display = "";
  state.catTrail = [];
  state.catLeftItems = [];
  state.catFocusedLeftId = null;
  state.catRightItems = [];
  $("sf-cat-modal").classList.add("show");
  await catCacheLoad(); // 读 chrome.storage.local 缓存到内存
  loadCatLeftLevel(null);
}

function closeCatModal() {
  $("sf-cat-modal").classList.remove("show");
}

function updateBreadcrumb() {
  const bc = $("sf-cat-breadcrumb");
  if (bc) {
    if (state.catTrail.length === 0) bc.textContent = "全部类目";
    else
      bc.textContent =
        "全部类目 / " + state.catTrail.map((t) => t.name).join(" / ");
  }
  const back = $("sf-cat-back");
  if (back) back.disabled = state.catTrail.length === 0;
}

/** 加载左列：parentId=null 表顶层。 */
async function loadCatLeftLevel(parentId) {
  const list = $("sf-cat-tree-list");
  const right = $("sf-cat-right-list");
  if (!list) return;
  list.innerHTML = '<li class="muted">加载中…</li>';
  if (right) right.innerHTML = '<li class="muted">点左侧任一类目可在此查看子类</li>';
  state.catFocusedLeftId = null;
  state.catRightItems = [];
  const r = await fetchBranches(parentId);
  if (!r.ok) {
    list.innerHTML = `<li class="muted err">加载失败：${escHtml(r.error || "")}</li>`;
    return;
  }
  state.catLeftItems = r.items;
  renderLeftCol();
  updateBreadcrumb();
  if (r.fromCache) {
    status("sf-cat-modal-status", "类目已从本地缓存加载", "ok");
  } else {
    status("sf-cat-modal-status", "类目已更新到本地缓存（24h 有效）", "ok");
  }
}

function renderLeftCol() {
  const list = $("sf-cat-tree-list");
  if (!list) return;
  if (!state.catLeftItems.length) {
    list.innerHTML = '<li class="muted">该层级无类目</li>';
    return;
  }
  list.innerHTML = state.catLeftItems
    .map((it) => {
      const isFolder = !!it.has_children;
      const checked = state.catTemp.has(it.id) ? "checked" : "";
      const focused = state.catFocusedLeftId === it.id ? " focused" : "";
      return (
        `<li class="cat-row${isFolder ? " has-children" : ""}${focused}" ` +
        `data-nid="${it.id}" data-name="${escHtml(it.name)}" data-folder="${isFolder ? "1" : "0"}">` +
        `<input type="checkbox" class="cat-cb" ${checked} />` +
        `<span class="cat-name">${escHtml(it.name)}</span>` +
        (isFolder ? `<span class="cat-arrow">›</span>` : "") +
        `</li>`
      );
    })
    .join("");
  list.querySelectorAll("li.cat-row").forEach((li) => {
    const cb = li.querySelector(".cat-cb");
    const arrow = li.querySelector(".cat-arrow");
    const name = li.querySelector(".cat-name");
    const isFolder = li.getAttribute("data-folder") === "1";
    cb?.addEventListener("click", (e) => {
      e.stopPropagation();
      onCatRowToggle(li);
    });
    if (isFolder) {
      // 点名字 = focus 该项并把它的子项加载到右列
      name?.addEventListener("click", (e) => {
        e.stopPropagation();
        focusLeftItem(li);
      });
      // 点 › = 下钻进去（左列变成它的子层）
      arrow?.addEventListener("click", (e) => {
        e.stopPropagation();
        const id = parseInt(li.getAttribute("data-nid"), 10);
        const lname = li.getAttribute("data-name") || `类目 ${id}`;
        state.catTrail.push({ id, name: lname });
        loadCatLeftLevel(id);
      });
    } else {
      // 叶子：点名字也算 toggle
      name?.addEventListener("click", (e) => {
        e.stopPropagation();
        const inner = li.querySelector(".cat-cb");
        if (inner) inner.checked = !inner.checked;
        onCatRowToggle(li);
      });
    }
  });
}

async function focusLeftItem(li) {
  const id = parseInt(li.getAttribute("data-nid"), 10);
  if (!Number.isFinite(id)) return;
  state.catFocusedLeftId = id;
  // 重画左列以更新 focused 高亮
  renderLeftCol();
  const right = $("sf-cat-right-list");
  if (right) right.innerHTML = '<li class="muted">加载中…</li>';
  const r = await fetchBranches(id);
  if (!r.ok) {
    if (right) right.innerHTML = `<li class="muted err">加载失败：${escHtml(r.error || "")}</li>`;
    return;
  }
  state.catRightItems = r.items;
  renderRightCol();
}

function renderRightCol() {
  const right = $("sf-cat-right-list");
  if (!right) return;
  if (!state.catRightItems.length) {
    right.innerHTML = '<li class="muted">无子类</li>';
    return;
  }
  right.innerHTML = state.catRightItems
    .map((it) => {
      const isFolder = !!it.has_children;
      const checked = state.catTemp.has(it.id) ? "checked" : "";
      return (
        `<li class="cat-row${isFolder ? " has-children" : ""}" data-nid="${it.id}" ` +
        `data-name="${escHtml(it.name)}" data-folder="${isFolder ? "1" : "0"}">` +
        `<input type="checkbox" class="cat-cb" ${checked} />` +
        `<span class="cat-name">${escHtml(it.name)}</span>` +
        (isFolder ? `<span class="cat-arrow">›</span>` : "") +
        `</li>`
      );
    })
    .join("");
  right.querySelectorAll("li.cat-row").forEach((li) => {
    const cb = li.querySelector(".cat-cb");
    const arrow = li.querySelector(".cat-arrow");
    const name = li.querySelector(".cat-name");
    const isFolder = li.getAttribute("data-folder") === "1";
    const toggleHandler = (e) => {
      e.stopPropagation();
      const inner = li.querySelector(".cat-cb");
      if (inner && e.target !== inner) inner.checked = !inner.checked;
      onCatRowToggle(li);
    };
    cb?.addEventListener("click", (e) => {
      e.stopPropagation();
      onCatRowToggle(li);
    });
    name?.addEventListener("click", toggleHandler);
    if (isFolder && arrow) {
      arrow.addEventListener("click", (e) => {
        e.stopPropagation();
        // 右列条目的 › 表示再下钻一层（把它推入 trail，左列变它的子层）
        const id = parseInt(li.getAttribute("data-nid"), 10);
        const lname = li.getAttribute("data-name") || `类目 ${id}`;
        state.catTrail.push({ id, name: lname });
        loadCatLeftLevel(id);
      });
    }
  });
}

async function onCatRowToggle(li) {
  const id = parseInt(li.getAttribute("data-nid"), 10);
  if (!Number.isFinite(id)) return;
  if (state.catTemp.has(id)) {
    state.catTemp.delete(id);
    renderCatChips("sf-cat-modal-selected", state.catTemp);
    // 也更新当前两列的 checkbox 视觉
    refreshAllCheckboxes();
    return;
  }
  const name = li.getAttribute("data-name") || `类目 ${id}`;
  const isFolder = li.getAttribute("data-folder") === "1";
  let leafIds = [id];
  if (isFolder) {
    status("sf-cat-modal-status", `加载「${name}」下的全部叶子…`, "muted");
    const r = await fetchLeavesUnder(id);
    if (r.ok && r.leafIds.length) leafIds = r.leafIds.slice(0);
  }
  state.catTemp.set(id, { label: name, leafIds });
  renderCatChips("sf-cat-modal-selected", state.catTemp);
  refreshAllCheckboxes();
  status(
    "sf-cat-modal-status",
    `已选 ${state.catTemp.size} 个类目（${countLeafIds(state.catTemp)} 个叶子）`,
    "ok"
  );
}

function refreshAllCheckboxes() {
  document
    .querySelectorAll("#sf-cat-tree-list li.cat-row, #sf-cat-right-list li.cat-row, #sf-cat-search-results li.cat-row")
    .forEach((li) => {
      const id = parseInt(li.getAttribute("data-nid"), 10);
      const cb = li.querySelector(".cat-cb");
      if (cb) cb.checked = state.catTemp.has(id);
    });
}

async function searchCategories(q) {
  const twoCol = $("sf-cat-two-col");
  const results = $("sf-cat-search-results");
  if (!results) return;
  // 切到搜索结果视图，隐藏两列
  if (twoCol) twoCol.style.display = "none";
  results.style.display = "";
  results.innerHTML = '<li class="muted">搜索中…</li>';
  const r = await apiJson(
    "/api/wb/subject-catalog/search?q=" + encodeURIComponent(q) + "&limit=120"
  );
  if (!r.ok || !r.data || !r.data.ok) {
    const err = (r.data && r.data.error) || `HTTP ${r.status}`;
    results.innerHTML = `<li class="muted err">搜索失败：${escHtml(err)}</li>`;
    return;
  }
  const items = (r.data.items || []).slice(0, 120);
  if (!items.length) {
    results.innerHTML = '<li class="muted">无匹配类目</li>';
    return;
  }
  results.innerHTML = items
    .map((it) => {
      const isFolder = !!it.has_children;
      const checked = state.catTemp.has(it.id) ? "checked" : "";
      const role = isFolder ? "（含子类）" : "（叶子）";
      return (
        `<li class="cat-row" data-nid="${it.id}" data-name="${escHtml(it.name_zh || it.name)}" data-folder="${isFolder ? "1" : "0"}">` +
        `<input type="checkbox" class="cat-cb" ${checked} />` +
        `<span class="cat-name">${escHtml(it.name_zh || it.name)}</span>` +
        `<span class="role">id ${it.id} ${role}</span>` +
        `</li>`
      );
    })
    .join("");
  results.querySelectorAll("li.cat-row").forEach((li) => {
    const cb = li.querySelector(".cat-cb");
    cb?.addEventListener("click", (e) => {
      e.stopPropagation();
      onCatRowToggle(li);
    });
    li.addEventListener("click", () => {
      const innerCb = li.querySelector(".cat-cb");
      if (innerCb) {
        innerCb.checked = !innerCb.checked;
        onCatRowToggle(li);
      }
    });
  });
}

function backOneLevel() {
  if (!state.catTrail.length) return;
  state.catTrail.pop();
  const top = state.catTrail.length ? state.catTrail[state.catTrail.length - 1].id : null;
  loadCatLeftLevel(top);
}

function countLeafIds(map) {
  const seen = new Set();
  map.forEach((v) => {
    for (const x of v.leafIds || []) seen.add(String(x));
  });
  return seen.size;
}

$("sf-cat-toggle")?.addEventListener("click", openCatModal);
$("sf-cat-clear")?.addEventListener("click", () => {
  state.catApplied = new Map();
  renderCatChips("sf-cat-chips", state.catApplied);
  syncCatHiddenField();
});

$("sf-cat-modal-close")?.addEventListener("click", closeCatModal);
$("sf-cat-modal")?.addEventListener("click", (e) => {
  if (e.target.id === "sf-cat-modal") closeCatModal();
});
$("sf-cat-modal-clear")?.addEventListener("click", () => {
  state.catTemp = new Map();
  renderCatChips("sf-cat-modal-selected", state.catTemp);
  refreshAllCheckboxes();
});
$("sf-cat-modal-confirm")?.addEventListener("click", () => {
  state.catApplied = new Map();
  state.catTemp.forEach((v, k) => {
    state.catApplied.set(k, { label: v.label, leafIds: v.leafIds.slice(0) });
  });
  renderCatChips("sf-cat-chips", state.catApplied);
  syncCatHiddenField();
  closeCatModal();
});
$("sf-cat-search-input")?.addEventListener("input", (e) => {
  const q = String(e.target.value || "").trim();
  if (state.catSearchTimer) {
    clearTimeout(state.catSearchTimer);
    state.catSearchTimer = null;
  }
  if (!q) {
    // 清空搜索 → 回到两列树视图
    const results = $("sf-cat-search-results");
    if (results) {
      results.innerHTML = "";
      results.style.display = "none";
    }
    const twoCol = $("sf-cat-two-col");
    if (twoCol) twoCol.style.display = "";
    return;
  }
  state.catSearchTimer = setTimeout(() => searchCategories(q), 220);
});

$("sf-cat-back")?.addEventListener("click", () => backOneLevel());

$("sf-btn-search")?.addEventListener("click", () => doSearch(1));
$("sf-btn-reset")?.addEventListener("click", () => {
  [
    "sf-price-min", "sf-price-max", "sf-margin-min", "sf-margin-max",
    "sf-weight-min", "sf-weight-max", "sf-seller-names", "sf-title-kw",
    "sf-exclude-kw", "sf-skus",
  ].forEach((id) => {
    const el = $(id);
    if (el) el.value = "";
  });
  $("sf-search-date").value = "";
  $("sf-seller-type").value = "all";
  // 配送方式重置：仅 FBS 勾选
  document.querySelectorAll(".sf-ful-cb").forEach((cb) => {
    cb.checked = cb.id === "sf-ful-fbs";
  });
  syncFulVisibilityToSellerType();
});

$("sf-pg-prev")?.addEventListener("click", () => {
  if (state.searchBusy) return;
  if (state.pageNumber > 1) doSearch(state.pageNumber - 1);
});
$("sf-pg-next")?.addEventListener("click", () => {
  if (state.searchBusy) return;
  if (state.pageNumber < totalPagesNum()) doSearch(state.pageNumber + 1);
});

function setAllChecked(checked) {
  document.querySelectorAll(".sf-row-cb").forEach((cb) => {
    cb.checked = !!checked;
  });
  const th = $("sf-th-cb");
  if (th) th.checked = !!checked;
}
$("sf-btn-select-all")?.addEventListener("click", () => setAllChecked(true));
$("sf-btn-select-none")?.addEventListener("click", () => setAllChecked(false));
$("sf-th-cb")?.addEventListener("change", (e) => setAllChecked(e.target.checked));

$("sf-btn-add-queue")?.addEventListener("click", async () => {
  const checks = document.querySelectorAll(".sf-row-cb:checked");
  const nmIds = [];
  for (const cb of checks) {
    const n = parseInt(cb.getAttribute("data-nm") || "0", 10);
    if (Number.isFinite(n) && n > 0) nmIds.push(n);
  }
  if (!nmIds.length) {
    status("sf-search-status", "请先勾选要采集的商品", "err");
    return;
  }
  status("sf-search-status", `提交中…（${nmIds.length} 个 nm）`, "muted");
  try {
    const r = await chrome.runtime.sendMessage({
      type: "COLLECT_QUEUE_ENQUEUE_NM",
      nm_ids: nmIds,
      label: `第三方选品 ${nmIds.length} 个`,
    });
    if (r && r.ok) {
      status(
        "sf-search-status",
        `已加入采集列队（${r.count || nmIds.length} 个 nm）· 回 popup 点「开始采集」`,
        "ok"
      );
    } else {
      status("sf-search-status", `加入失败：${(r && r.error) || "未知"}`, "err");
    }
  } catch (e) {
    status("sf-search-status", String(e), "err");
  }
});

// 卖家类型变化时联动配送方式可见性
$("sf-seller-type")?.addEventListener("change", syncFulVisibilityToSellerType);

(async () => {
  await loadCredsToForm();
  syncFulVisibilityToSellerType();
})();
