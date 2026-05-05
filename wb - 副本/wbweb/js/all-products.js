/**
 * 店铺商品：本地库 GET /api/wb/all-products/db + 仓库/价格列异步补全；改价 + 改仓/库存共用同一「保存」，按需提交 inline-price 与 update-stocks
 * 同步：POST /api/wb/all-products/sync + sync-status 轮询
 * 仓库库存入库：POST /api/wb/all-products/stock-sync + stock-sync-status 轮询
 * 价格快照入库：POST /api/wb/all-products/price-sync + price-sync-status 轮询
 * 全部同步：顺序调用上述三个 POST 与对应 status 轮询（后台禁止并行，与单按钮一致）
 * 列表主图：WbWebUtils.productThumbHtml + wb-product-thumb-hover.js（与选品市场/采集发布共用）
 * 删除：POST /api/wb/all-products/delete（WB 回收站 + 本地 wb_shop_products）
 */
(function () {
  "use strict";

  /** 与 all-products.html 表头列数一致（勾选 / 商品信息 / 品牌 / 类目 / 标签 / 价格 / 所在仓库 / 时间） */
  var TABLE_COLSPAN = 8;
  /** 标签下拉与浮层列表：从本地 raw_json.tags 聚合，不调用 WB Content（避免超时） */
  var ALL_PRODUCTS_TAGS_LOCAL_URL = "/api/wb/all-products/tags-local";

  function allProductsTagsLocalQuery(sid) {
    return ALL_PRODUCTS_TAGS_LOCAL_URL + "?seller_sid=" + encodeURIComponent(sid);
  }

  var syncPollTimer = null;
  var stockSyncPollTimer = null;
  var priceSyncPollTimer = null;

  var state = {
    items: [],
    loaded: false,
    loading: false,
    /** 打开「设置仓库」弹窗时对应的行下标 */
    whEditIdx: null,
    dbPage: 1,
    dbTotal: 0,
    dbPageSize: 20,
    /** 本地库分页请求代数，防止快速翻页时旧仓库请求回写 */
    dbLoadSeq: 0,
    /** 第二阶段 Marketplace 仓库是否在加载 */
    dbWhLoading: false,
    /** 第二阶段「Цены и скидки」价格是否在加载 */
    dbPriceLoading: false,
    /** 列表搜索：本地 0 条时仅对该关键词触发一次远程搜索同步，避免循环 */
    remoteSearchTriedQ: "",
    /** 本店卖家仓列表（与 /api/user/shops/warehouses 一致）；null 表示尚未拉取 */
    shopWarehousesList: null,
    shopWarehousesLoading: false,
    /** GET /api/wb/all-products/db 返回的 cny_rub_rate（1 元折合卢布），仅用于展示换算参考 */
    cnyRubRate: null,
    /** 与 loadSellerTags 同步的 WB 标签目录（供表格内浮层复用） */
    sellerTagsList: null,
    /** 当前打开的单元格标签浮层对应的 nm_id；0 表示关闭 */
    tagPopoverNmId: 0,
    tagPopoverBusy: false,
    /** 本地库按价格排序：null 默认同步时间；asc / desc 为库内快照戈比升序、降序 */
    sortPrice: null,
    /** 本地库按时间排序：与 sort_price 互斥；字段由上方「发布时间 / 更新时间」单选决定；默认 desc=按当前字段最新在前（打开页为最新发布） */
    sortTime: "desc",
    /** 与选品市场一致：本页内按相同 imt_id 折叠重复行，不请求后端 */
    frontendMergeImt: false,
  };

  /** 与官方后台色板对齐的预设（hex 提交 WB API，rgb 用于填充） */
  var WB_TAG_COLOR_PRESETS = [
    { hex: "D1CFD7", rgb: "rgb(209, 207, 215)" },
    { hex: "FFECC7", rgb: "rgb(255, 236, 199)" },
    { hex: "DEF1DD", rgb: "rgb(222, 241, 221)" },
    { hex: "E4EAFF", rgb: "rgb(228, 234, 255)" },
    { hex: "ECD7FF", rgb: "rgb(236, 218, 255)" },
    { hex: "FEE0E0", rgb: "rgb(254, 224, 224)" },
  ];

  var wbAllCat = null;

  function redirectLogin() {
    if (typeof WbSession !== "undefined") WbSession.clear();
    location.href = "login.html?next=" + encodeURIComponent("all-products.html");
  }

  /** 与内嵌 Web 管理同源（WB_WEB_API_ORIGIN）或当前页 origin；file:// 时用注入值或默认 8765。 */
  function resolveFetchUrl(path) {
    if (path == null) return "";
    var s = String(path);
    if (/^https?:\/\//i.test(s)) return s;
    var p = s.charAt(0) === "/" ? s : "/" + s;
    var base = "";
    try {
      if (window.location && window.location.protocol && window.location.protocol !== "file:") {
        base = window.location.origin || "";
      }
    } catch (e) {}
    if (!base && typeof window.WB_WEB_API_ORIGIN === "string" && window.WB_WEB_API_ORIGIN) {
      base = String(window.WB_WEB_API_ORIGIN).trim();
    }
    if (!base) {
      base = "http://127.0.0.1:8765";
    }
    return base.replace(/\/$/, "") + p;
  }

  function authFetch(url, options) {
    var resolved = resolveFetchUrl(url);
    var opt = typeof WbSession !== "undefined" ? WbSession.withAuth(options || {}) : options || {};
    var cross = false;
    try {
      cross = new URL(resolved).origin !== (window.location.origin || "");
    } catch (e) {}
    if (!opt.credentials) {
      opt.credentials = cross ? "omit" : "same-origin";
    }
    return fetch(resolved, opt);
  }

  function stopSyncPoll() {
    if (syncPollTimer) {
      clearInterval(syncPollTimer);
      syncPollTimer = null;
    }
  }

  function stopStockSyncPoll() {
    if (stockSyncPollTimer) {
      clearInterval(stockSyncPollTimer);
      stockSyncPollTimer = null;
    }
  }

  function stopPriceSyncPoll() {
    if (priceSyncPollTimer) {
      clearInterval(priceSyncPollTimer);
      priceSyncPollTimer = null;
    }
  }

  function getSyncMaxPagesValue() {
    var el = document.getElementById("wb-all-sync-max-pages");
    if (!el) return 0;
    var raw = String(el.value || "").trim();
    if (raw === "") return 0;
    var n = parseInt(raw, 10);
    if (!isFinite(n) || isNaN(n)) return 0;
    if (n < 0) n = 0;
    if (n > 2000) n = 2000;
    return n;
  }

  function applyMaxPagesToPayload(payload) {
    if (!payload) return payload;
    var mp = getSyncMaxPagesValue();
    // 0 表示全部同步：不传给后端（后端默认全量/上限）
    if (mp > 0) payload.max_pages = mp;
    return payload;
  }

  function showMsg(kind, text) {
    var el = document.getElementById("wb-all-msg");
    if (!el) return;
    el.className = "alert py-2 px-3 small " + (kind === "ok" ? "alert-success" : "alert-danger");
    el.textContent = text || "";
    el.classList.toggle("d-none", !text);
  }

  function esc(s) {
    return WbWebUtils.esc(s);
  }

  /** 顶栏筛选：与 data-analysis 一致用 wb-simple-select，避免 Qt 原生 select 下拉把事件漏到下层缩略图 */
  function wbAllAppendSimpleMenuOption(menu, value, label, maxDispLen) {
    if (!menu) return;
    var ml = typeof maxDispLen === "number" && maxDispLen > 8 ? maxDispLen : 28;
    var li = document.createElement("li");
    var b = document.createElement("button");
    b.type = "button";
    b.className = "wb-simple-option";
    b.setAttribute("data-value", value != null ? String(value) : "");
    var fullLab = label != null ? String(label) : "";
    b.setAttribute("data-label", fullLab);
    b.textContent = fullLab.length > ml ? fullLab.slice(0, ml) + "…" : fullLab;
    li.appendChild(b);
    menu.appendChild(li);
  }

  function wbAllSyncToolbarSimpleSelectBtn(hidEl, btnEl) {
    if (!hidEl || !btnEl) return;
    var v = hidEl.value != null ? String(hidEl.value).trim() : "";
    var menu =
      hidEl.id === "wb-all-tag-filter"
        ? document.getElementById("wb-all-tag-filter-menu")
        : document.getElementById("wb-all-wh-filter-menu");
    if (!menu) return;
    var label = "全部";
    var opts = menu.querySelectorAll("button.wb-simple-option");
    var i;
    for (i = 0; i < opts.length; i++) {
      if (String(opts[i].getAttribute("data-value") || "") === v) {
        var lb = opts[i].getAttribute("data-label");
        if (lb != null && String(lb) !== "") label = String(lb);
        break;
      }
    }
    btnEl.textContent = label.length > 36 ? label.slice(0, 36) + "…" : label;
  }

  /** 主图：接口 main_image，与入库字段一致 */
  function rowMainImageUrl(row) {
    var u = row.main_image != null ? String(row.main_image).trim() : "";
    if (u) return u.split(/\s+/)[0];
    return "";
  }

  function formatRowImtId(row) {
    var v = row.imt_id;
    if (v == null || v === "") return "—";
    var n = parseInt(String(v), 10);
    return !isNaN(n) ? String(n) : "—";
  }

  /** 有效 imt 才参与合并；无效则该行独立展示（与选品市场 imtGroupKey 一致） */
  function allProductsImtGroupKey(row) {
    var v = row && row.imt_id;
    var n = parseInt(String(v != null ? v : ""), 10);
    if (!isNaN(n) && n > 0) return "imt:" + n;
    return null;
  }

  /**
   * 「合并同类SKU」折叠分组：有待同步批次时优先按 batch_id（提交 moveNm 后 imt 尚未一致）；
   * 否则按 imt_id（与官方已合并一致）。
   */
  function allProductsDisplayGroupKey(row) {
    var pb = row && row.merge_pending_batch_id;
    if (pb != null && String(pb).trim() !== "") return "pending:" + String(pb).trim();
    return allProductsImtGroupKey(row);
  }

  function allProductsCountGroupOccurrences(items) {
    var m = {};
    var i, g;
    for (i = 0; i < items.length; i++) {
      g = allProductsDisplayGroupKey(items[i]);
      if (!g) continue;
      m[g] = (m[g] || 0) + 1;
    }
    return m;
  }

  /** @returns {{ row: object, mergeExtra: number, origIdx: number }[]} origIdx 为 state.items 下标，供勾选与批量操作 */
  function allProductsItemsForDisplay() {
    var items = state.items;
    if (!state.frontendMergeImt) {
      return items.map(function (row, idx) {
        return { row: row, mergeExtra: 0, origIdx: idx };
      });
    }
    var counts = allProductsCountGroupOccurrences(items);
    var seen = {};
    var out = [];
    var i, row, g, c;
    for (i = 0; i < items.length; i++) {
      row = items[i];
      g = allProductsDisplayGroupKey(row);
      if (g) {
        if (seen[g]) continue;
        seen[g] = true;
        c = counts[g] || 1;
        out.push({ row: row, mergeExtra: Math.max(0, c - 1), origIdx: i });
      } else {
        out.push({ row: row, mergeExtra: 0, origIdx: i });
      }
    }
    return out;
  }

  /**
   * 合并同类 SKU 开启时：勾选代表行视为选中本页内同组（pending 批次或同 imt）的全部 nm（与选品市场 / 采集发布一致）。
   * checkedInts：当前勾选的 nm_id（整数）。
   */
  function expandNmIdsByAllProductsGroupMergeOnPage(checkedInts, pageItems, mergeOn) {
    var ints = [];
    var j;
    for (j = 0; j < (checkedInts || []).length; j++) {
      var v = parseInt(String(checkedInts[j]), 10);
      if (!isNaN(v) && v > 0) ints.push(v);
    }
    if (!mergeOn || !Array.isArray(pageItems) || !pageItems.length) {
      return ints.filter(function (n) {
        return !isNaN(n) && n > 0;
      });
    }
    var checked = {};
    ints.forEach(function (n) {
      checked[n] = true;
    });
    var takeGroup = {};
    for (j = 0; j < pageItems.length; j++) {
      var row = pageItems[j];
      var nm = row && row.nm_id != null ? parseInt(String(row.nm_id), 10) : NaN;
      if (isNaN(nm) || nm <= 0 || !checked[nm]) continue;
      var g = allProductsDisplayGroupKey(row);
      if (g) takeGroup[g] = true;
    }
    var out = [];
    var seen = {};
    for (j = 0; j < pageItems.length; j++) {
      var r2 = pageItems[j];
      var n2 = r2 && r2.nm_id != null ? parseInt(String(r2.nm_id), 10) : NaN;
      if (isNaN(n2) || n2 <= 0) continue;
      var g2 = allProductsDisplayGroupKey(r2);
      if (g2 && takeGroup[g2]) {
        if (!seen[n2]) {
          seen[n2] = true;
          out.push(n2);
        }
      } else if (!g2 && checked[n2]) {
        if (!seen[n2]) {
          seen[n2] = true;
          out.push(n2);
        }
      }
    }
    return out;
  }

  function syncAllProductsFrontendMergeBtn() {
    var btn = document.getElementById("wb-all-frontend-merge-imt-btn");
    if (!btn) return;
    btn.disabled = state.loading || !state.items.length;
    btn.textContent = state.frontendMergeImt ? "恢复全部行" : "合并同类SKU";
    btn.setAttribute("aria-pressed", state.frontendMergeImt ? "true" : "false");
    btn.classList.toggle("active", state.frontendMergeImt);
  }

  function normalizeTagColorHex(col) {
    var c = col != null ? String(col).trim() : "";
    if (!c) return "";
    if (c.charAt(0) === "#") c = c.slice(1);
    return /^[0-9A-Fa-f]{6}$/.test(c) ? c.toUpperCase() : "";
  }

  function tagColorToChipRgb(colRaw) {
    var hx = normalizeTagColorHex(colRaw);
    if (hx) {
      var i;
      for (i = 0; i < WB_TAG_COLOR_PRESETS.length; i++) {
        if (WB_TAG_COLOR_PRESETS[i].hex === hx) return WB_TAG_COLOR_PRESETS[i].rgb;
      }
      var r = parseInt(hx.slice(0, 2), 16);
      var g = parseInt(hx.slice(2, 4), 16);
      var b = parseInt(hx.slice(4, 6), 16);
      return "rgb(" + r + "," + g + "," + b + ")";
    }
    return WB_TAG_COLOR_PRESETS[0].rgb;
  }

  function findRowByNmId(nmId) {
    var want = parseInt(String(nmId), 10);
    if (isNaN(want) || want < 1) return null;
    var i;
    for (i = 0; i < state.items.length; i++) {
      var r = state.items[i];
      if (r && r.nm_id != null && parseInt(String(r.nm_id), 10) === want) return r;
    }
    return null;
  }

  function getNmTagIdSet(nmId) {
    var s = {};
    var row = findRowByNmId(nmId);
    if (!row || !row.tags || !Array.isArray(row.tags)) return s;
    row.tags.forEach(function (t) {
      if (!t || t.id == null) return;
      var id = parseInt(String(t.id), 10);
      if (!isNaN(id) && id > 0) s[id] = true;
    });
    return s;
  }

  function countTagsOnNm(nmId) {
    var n = 0;
    var k;
    var o = getNmTagIdSet(nmId);
    for (k in o) if (Object.prototype.hasOwnProperty.call(o, k)) n++;
    return n;
  }

  function closeTagCellPopover() {
    var layers = document.getElementById("wb-all-tag-layers");
    if (layers) layers.innerHTML = "";
    state.tagPopoverNmId = 0;
  }

  function positionOfficialTagPopover(el, anchor) {
    if (!el || !anchor) return;
    var rect = anchor.getBoundingClientRect();
    var w = el.offsetWidth || 300;
    var h = el.offsetHeight || 200;
    var left = rect.left;
    var top = rect.bottom + 6;
    if (left + w > window.innerWidth - 12) left = Math.max(12, window.innerWidth - w - 12);
    if (left < 12) left = 12;
    if (top + h > window.innerHeight - 12) top = Math.max(12, rect.top - h - 6);
    el.style.left = left + "px";
    el.style.top = top + "px";
  }

  function positionOfficialTagEditPopover(editEl, nearBtnOrAnchor) {
    if (!editEl || !nearBtnOrAnchor) return;
    var rect = nearBtnOrAnchor.getBoundingClientRect();
    var w = editEl.offsetWidth || 232;
    var left = rect.right + 8;
    var top = rect.top;
    if (left + w > window.innerWidth - 12) left = Math.max(12, rect.left - w - 8);
    if (left < 12) left = 12;
    if (top + editEl.offsetHeight > window.innerHeight - 12) top = Math.max(12, window.innerHeight - editEl.offsetHeight - 12);
    editEl.style.left = left + "px";
    editEl.style.top = top + "px";
  }

  var WB_OFFICIAL_TAG_REMOVE_SVG =
    '<svg fill="none" height="16" viewBox="3 3 24 24" width="16" xmlns="http://www.w3.org/2000/svg"><path clip-rule="evenodd" d="M16.4142 15L22.7782 21.364L21.364 22.7782L15 16.4143L8.63604 22.7782L7.22183 21.364L13.5858 15L7.22183 8.63608L8.63604 7.22187L15 13.5858L21.364 7.22187L22.7782 8.63608L16.4142 15Z" fill="#4e4e53" fill-rule="evenodd"></path></svg>';

  function renderOfficialTagPopoverSelectedChips(mainEl) {
    if (!mainEl || !state.tagPopoverNmId) return;
    var host = mainEl.querySelector("[data-official-tag-selected]");
    if (!host) return;
    host.innerHTML = "";
    var row = findRowByNmId(state.tagPopoverNmId);
    if (!row || !row.tags || !Array.isArray(row.tags)) return;
    row.tags.forEach(function (t) {
      if (!t || t.id == null) return;
      var tid = parseInt(String(t.id), 10);
      if (isNaN(tid) || tid < 1) return;
      var name = t.name != null ? String(t.name).trim() : "";
      if (!name) name = "#" + String(tid);
      var wrap = document.createElement("span");
      wrap.className = "wb-official-tag-pill wb-official-tag-pill--removable";
      wrap.style.background = tagColorToChipRgb(t.color);
      var ptxt = document.createElement("span");
      ptxt.className = "wb-official-tag-pill-text";
      ptxt.textContent = name;
      var rm = document.createElement("button");
      rm.type = "button";
      rm.className = "wb-official-tag-pill-remove";
      rm.setAttribute("aria-label", "remove");
      rm.innerHTML = WB_OFFICIAL_TAG_REMOVE_SVG;
      rm.addEventListener("click", function (ev) {
        ev.preventDefault();
        ev.stopPropagation();
        toggleNmTagFromPopover(tid);
      });
      wrap.appendChild(ptxt);
      wrap.appendChild(rm);
      host.appendChild(wrap);
    });
  }

  function repopulateOfficialTagPopoverOptions(mainEl) {
    if (!mainEl || !state.tagPopoverNmId) return;
    var listHost = mainEl.querySelector("[data-official-tag-list]");
    if (!listHost) return;
    var nmId = state.tagPopoverNmId;
    var onNm = getNmTagIdSet(nmId);
    /* WB 官方：Hint 计数器显示本店标签总数/15（店铺最多 15 个标签） */
    var tagsForCount = Array.isArray(state.sellerTagsList) ? state.sellerTagsList : [];
    var countEl = mainEl.querySelector("[data-official-tag-count]");
    if (countEl) countEl.textContent = String(tagsForCount.length) + "/15";
    renderOfficialTagPopoverSelectedChips(mainEl);
    var qInput = mainEl.querySelector("[data-official-tag-search]");
    var q = qInput ? String(qInput.value || "").trim().toLowerCase() : "";
    var tags = Array.isArray(state.sellerTagsList) ? state.sellerTagsList : [];
    listHost.innerHTML = "";
    var frag = document.createDocumentFragment();
    var i;
    var createName = q;
    var hasExact = false;
    for (i = 0; i < tags.length; i++) {
      (function (tag) {
        if (!tag || tag.id == null) return;
        var name = tag.name != null ? String(tag.name).trim() : "";
        if (!name) name = "#" + String(tag.id);
        if (q && name.toLowerCase().indexOf(q) < 0) return;
        if (q && name.toLowerCase() === q) hasExact = true;
        var opt = document.createElement("div");
        opt.className = "wb-official-tag-option" + (onNm[parseInt(String(tag.id), 10)] ? " wb-official-tag-option--on" : "");
        opt.setAttribute("role", "button");
        opt.tabIndex = 0;
        opt.dataset.tagId = String(tag.id);
        var pill = document.createElement("div");
        pill.className = "wb-official-tag-pill";
        pill.style.background = tagColorToChipRgb(tag.color);
        var ptxt = document.createElement("span");
        ptxt.className = "wb-official-tag-pill-text";
        ptxt.textContent = name;
        pill.appendChild(ptxt);
        var more = document.createElement("button");
        more.type = "button";
        more.className = "wb-official-tag-option-more";
        more.setAttribute("aria-label", "more");
        more.innerHTML =
          '<svg fill="none" height="24" viewBox="-10 -3 24 24" width="24" xmlns="http://www.w3.org/2000/svg"><path clip-rule="evenodd" d="M0 2C0 3.10457 0.89543 4 2 4C3.10457 4 4 3.10457 4 2C4 0.89543 3.10457 0 2 0C0.89543 0 0 0.89543 0 2ZM2 11C0.89543 11 0 10.1046 0 9C0 7.89543 0.89543 7 2 7C3.10457 7 4 7.89543 4 9C4 10.1046 3.10457 11 2 11ZM2 18C0.89543 18 0 17.1046 0 16C0 14.8954 0.89543 14 2 14C3.10457 14 4 14.8954 4 16C4 17.1046 3.10457 18 2 18Z" fill="#4e4e53" fill-rule="evenodd"></path></svg>';
        more.addEventListener("click", function (ev) {
          ev.preventDefault();
          ev.stopPropagation();
          openOfficialTagEditPopover(tag, more);
        });
        opt.addEventListener("click", function (ev) {
          if (ev.target.closest(".wb-official-tag-option-more")) return;
          ev.preventDefault();
          ev.stopPropagation();
          toggleNmTagFromPopover(parseInt(String(tag.id), 10));
        });
        opt.appendChild(pill);
        opt.appendChild(more);
        frag.appendChild(opt);
      })(tags[i]);
    }
    if (createName && createName.length <= 15 && !hasExact) {
      var cr = document.createElement("div");
      cr.className = "wb-official-tag-create-row";
      cr.textContent = "创建「" + createName + "」";
      cr.setAttribute("role", "button");
      cr.tabIndex = 0;
      cr.addEventListener("click", function (ev) {
        ev.preventDefault();
        ev.stopPropagation();
        createTagFromPopoverSearch(createName);
      });
      frag.appendChild(cr);
    }
    if (!frag.childNodes.length) {
      var empty = document.createElement("div");
      empty.className = "wb-official-tag-option";
      empty.style.cursor = "default";
      empty.style.color = "#8b8b93";
      empty.textContent = q ? "无匹配标签" : "暂无标签，请先新建";
      frag.appendChild(empty);
    }
    listHost.appendChild(frag);
  }

  function mountOfficialTagPopoverMain(nmId, anchor, opts) {
    var layers = document.getElementById("wb-all-tag-layers");
    if (!layers) return;
    layers.innerHTML = "";
    var main = document.createElement("div");
    main.className = "wb-official-tag-popover-main";
    main.id = "wb-all-tag-popover-main";
    main.dataset.nmId = String(nmId);
    var searchWrap = document.createElement("div");
    searchWrap.className = "wb-official-tag-search-wrap wb-official-tag-multiselect-wrap";
    var selectedHost = document.createElement("div");
    selectedHost.className = "wb-official-tag-selected-host";
    selectedHost.dataset.officialTagSelected = "1";
    var input = document.createElement("input");
    input.type = "text";
    input.autocomplete = "off";
    input.dataset.officialTagSearch = "1";
    searchWrap.appendChild(selectedHost);
    searchWrap.appendChild(input);
    var hint = document.createElement("div");
    hint.className = "wb-official-tag-hint";
    var h1 = document.createElement("span");
    h1.textContent = "选择一个商品标签或创建一个新商品标签";
    var h2 = document.createElement("span");
    h2.dataset.officialTagCount = "1";
    var _initCnt = Array.isArray(state.sellerTagsList) ? state.sellerTagsList.length : 0;
    h2.textContent = String(_initCnt) + "/15";
    hint.appendChild(h1);
    hint.appendChild(h2);
    var optScroll = document.createElement("div");
    optScroll.className = "wb-official-tag-options";
    var listHost = document.createElement("div");
    listHost.dataset.officialTagList = "1";
    optScroll.appendChild(listHost);
    main.appendChild(searchWrap);
    main.appendChild(hint);
    main.appendChild(optScroll);
    layers.appendChild(main);
    if (opts && opts.loading) {
      var loadRow = document.createElement("div");
      loadRow.className = "wb-official-tag-option";
      loadRow.dataset.officialTagLoading = "1";
      loadRow.style.cursor = "default";
      loadRow.style.color = "#8b8b93";
      loadRow.textContent = "正在加载 WB 官方标签目录…";
      listHost.appendChild(loadRow);
    }
    input.addEventListener("input", function () {
      repopulateOfficialTagPopoverOptions(main);
    });
    input.addEventListener("keydown", function (ev) {
      if (ev.key === "Escape") {
        ev.stopPropagation();
        closeTagCellPopover();
      }
    });
    if (!(opts && opts.loading)) {
      repopulateOfficialTagPopoverOptions(main);
    }
    requestAnimationFrame(function () {
      positionOfficialTagPopover(main, anchor);
      input.focus();
    });
  }

  function openOfficialTagEditPopover(tag, moreBtn) {
    var layers = document.getElementById("wb-all-tag-layers");
    if (!layers) return;
    var old = document.getElementById("wb-all-tag-popover-edit");
    if (old) old.remove();
    var edit = document.createElement("div");
    edit.className = "wb-official-tag-popover-edit";
    edit.id = "wb-all-tag-popover-edit";
    var inp = document.createElement("input");
    inp.type = "text";
    inp.className = "wb-official-tag-form-input";
    inp.value = tag.name != null ? String(tag.name).trim() : "";
    if (!inp.value) inp.value = "#" + String(tag.id);
    inp.maxLength = 15;
    var colors = document.createElement("div");
    colors.className = "wb-official-tag-form-colors";
    var curHex = normalizeTagColorHex(tag.color) || "D1CFD7";
    var pi;
    for (pi = 0; pi < WB_TAG_COLOR_PRESETS.length; pi++) {
      (function (preset) {
        var b = document.createElement("button");
        b.type = "button";
        b.className = "wb-official-tag-form-color";
        if (preset.hex === curHex) b.className += " wb-official-tag-form-color--active";
        b.style.background = preset.rgb;
        b.dataset.hex = preset.hex;
        if (preset.hex === curHex) {
          var chk = document.createElement("div");
          chk.className = "wb-official-tag-form-check";
          chk.innerHTML =
            '<svg fill="none" height="16" viewBox="-4 -6 24 24" width="16" xmlns="http://www.w3.org/2000/svg"><path clip-rule="evenodd" d="M5.56309 9.19988L14.6215 0L16 1.40006L5.56309 12L0 6.35001L1.37853 4.94996L5.56309 9.19988Z" fill="#4e4e53" fill-rule="evenodd"></path></svg>';
          b.appendChild(chk);
        }
        b.addEventListener("click", function (ev) {
          ev.preventDefault();
          var nameUse = String(inp.value || "").trim().slice(0, 15);
          if (!nameUse) {
            showMsg("err", "名称不能为空");
            return;
          }
          saveOfficialTagFromEdit(tag.id, nameUse, preset.hex, edit);
          colors.querySelectorAll(".wb-official-tag-form-color").forEach(function (x) {
            x.classList.remove("wb-official-tag-form-color--active");
            var c = x.querySelector(".wb-official-tag-form-check");
            if (c) c.remove();
          });
          b.classList.add("wb-official-tag-form-color--active");
          var chk2 = document.createElement("div");
          chk2.className = "wb-official-tag-form-check";
          chk2.innerHTML =
            '<svg fill="none" height="16" viewBox="-4 -6 24 24" width="16" xmlns="http://www.w3.org/2000/svg"><path clip-rule="evenodd" d="M5.56309 9.19988L14.6215 0L16 1.40006L5.56309 12L0 6.35001L1.37853 4.94996L5.56309 9.19988Z" fill="#4e4e53" fill-rule="evenodd"></path></svg>';
          b.appendChild(chk2);
        });
        colors.appendChild(b);
      })(WB_TAG_COLOR_PRESETS[pi]);
    }
    var rm = document.createElement("button");
    rm.type = "button";
    rm.className = "wb-official-tag-form-remove";
    rm.innerHTML =
      '<svg fill="none" height="16" viewBox="-2 -1 24 24" width="16" xmlns="http://www.w3.org/2000/svg"><path clip-rule="evenodd" d="M7 0H13C14.1046 0 15 0.89543 15 2V3H18C19.1046 3 20 3.89543 20 5V7C20 8.10457 19.1046 9 18 9H17.9199L17 20C17 21.1046 16.1046 22 15 22H5C3.89543 22 3 21.1046 3.00345 20.083L2.07987 9H2C0.89543 9 0 8.10457 0 7V5C0 3.89543 0.89543 3 2 3H5V2C5 0.89543 5.89543 0 7 0ZM2 5H5H15H18V7H2V5ZM4.08649 9H15.9132L15.0035 19.917L15 20H5L4.08649 9ZM13 2V3H7V2H13Z" fill="#4e4e53" fill-rule="evenodd"></path></svg><span>删除</span>';
    rm.addEventListener("click", function (ev) {
      ev.preventDefault();
      deleteOfficialTagFromEdit(tag);
    });
    edit.appendChild(inp);
    edit.appendChild(colors);
    edit.appendChild(rm);
    layers.appendChild(edit);
    inp.addEventListener("keydown", function (ev) {
      if (ev.key === "Enter") {
        ev.preventDefault();
        var hx = curHex;
        var active = colors.querySelector(".wb-official-tag-form-color--active");
        if (active && active.dataset.hex) hx = active.dataset.hex;
        var nameUse = String(inp.value || "").trim().slice(0, 15);
        if (nameUse) saveOfficialTagFromEdit(tag.id, nameUse, hx, edit);
      }
    });
    requestAnimationFrame(function () {
      positionOfficialTagEditPopover(edit, moreBtn);
      inp.focus();
      inp.select();
    });
  }

  function saveOfficialTagFromEdit(tagId, name, colorHex, editEl) {
    var sid = getSid();
    if (!sid) return;
    authFetch("/api/wb/all-products/tag-update", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ seller_sid: sid, tag_id: tagId, name: name, color: colorHex }),
    })
      .then(function (r) {
        if (r.status === 401) {
          redirectLogin();
          return Promise.reject(new Error("401"));
        }
        return r.json().then(function (data) {
          return { ok: r.ok, data: data };
        });
      })
      .then(function (res) {
        if (!res.ok || !res.data || !res.data.ok) {
          showMsg("err", (res.data && res.data.error) || "保存标签失败");
          return;
        }
        showMsg("ok", "标签已更新。建议「同步商品」以统一本地快照。");
        if (editEl && editEl.parentNode) editEl.parentNode.removeChild(editEl);
        loadSellerTags();
        authFetch(allProductsTagsLocalQuery(sid), {})
          .then(function (r) {
            return r.json();
          })
          .then(function (data) {
            if (data && data.ok && Array.isArray(data.tags)) state.sellerTagsList = data.tags;
            var main = document.getElementById("wb-all-tag-popover-main");
            if (main) repopulateOfficialTagPopoverOptions(main);
            loadDbPage(state.dbPage, "");
          })
          .catch(function (e) {
            if (e && e.message === "401") return;
            loadDbPage(state.dbPage, "");
          });
      })
      .catch(function (e) {
        if (e && e.message === "401") return;
        showMsg("err", (e && e.message) || String(e));
      });
  }

  function deleteOfficialTagFromEdit(tag) {
    var sid = getSid();
    if (!sid) return;
    var name = tag.name != null ? String(tag.name).trim() : "id " + String(tag.id);
    if (!window.confirm("确定删除标签「" + name + "」？")) return;
    authFetch("/api/wb/all-products/tag-delete", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ seller_sid: sid, tag_id: tag.id }),
    })
      .then(function (r) {
        if (r.status === 401) {
          redirectLogin();
          return Promise.reject(new Error("401"));
        }
        return r.json().then(function (data) {
          return { ok: r.ok, data: data };
        });
      })
      .then(function (res) {
        if (!res.ok || !res.data || !res.data.ok) {
          showMsg("err", (res.data && res.data.error) || "删除失败");
          return;
        }
        var ed = document.getElementById("wb-all-tag-popover-edit");
        if (ed && ed.parentNode) ed.parentNode.removeChild(ed);
        var nu = res.data.local_snapshots_updated;
        var extra =
          typeof nu === "number" && nu >= 0 ? " 本地库已从 " + nu + " 条商品快照中移除该标签。" : "";
        showMsg("ok", "已删除标签。" + extra);
        var tagHidDel = document.getElementById("wb-all-tag-filter");
        var tagBtnDel = document.getElementById("wb-all-tag-filter-btn");
        if (tagHidDel && String(tagHidDel.value) === String(tag.id)) {
          tagHidDel.value = "";
          if (tagBtnDel) wbAllSyncToolbarSimpleSelectBtn(tagHidDel, tagBtnDel);
        }
        loadSellerTags();
        state.sellerTagsList = null;
        closeTagCellPopover();
        loadDbPage(1, "");
      })
      .catch(function (e) {
        if (e && e.message === "401") return;
        showMsg("err", (e && e.message) || String(e));
      });
  }

  function createTagFromPopoverSearch(name) {
    var sid = getSid();
    var nmId = state.tagPopoverNmId;
    if (!sid || !nmId) return;
    if (state.tagPopoverBusy) return;
    var nm = String(name || "").trim().slice(0, 15);
    if (!nm) return;
    state.tagPopoverBusy = true;
    authFetch("/api/wb/all-products/tag-create", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ seller_sid: sid, name: nm }),
    })
      .then(function (r) {
        if (r.status === 401) {
          redirectLogin();
          return Promise.reject(new Error("401"));
        }
        return r.json().then(function (data) {
          return { ok: r.ok, data: data };
        });
      })
      .then(function (res) {
        if (!res.ok || !res.data || !res.data.ok || !res.data.tag || res.data.tag.id == null) {
          showMsg("err", (res.data && res.data.error) || "创建标签失败");
          state.tagPopoverBusy = false;
          return;
        }
        var tid = parseInt(String(res.data.tag.id), 10);
        return authFetch("/api/wb/all-products/tag-link", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ seller_sid: sid, nm_ids: [nmId], tag_ids: [tid] }),
        }).then(function (r2) {
          return r2.json().then(function (d2) {
            return { ok: r2.ok, data: d2 };
          });
        });
      })
      .then(function (linkRes) {
        state.tagPopoverBusy = false;
        if (!linkRes) return;
        if (!linkRes.ok || !linkRes.data || !linkRes.data.ok) {
          showMsg("err", (linkRes.data && linkRes.data.error) || "标签已创建但挂到商品失败");
          loadSellerTags();
          return;
        }
        showMsg("ok", "已创建并添加到商品。");
        loadSellerTags();
        authFetch(allProductsTagsLocalQuery(sid), {})
          .then(function (r) {
            return r.json();
          })
          .then(function (data) {
            if (data && data.ok && Array.isArray(data.tags)) state.sellerTagsList = data.tags;
            var main = document.getElementById("wb-all-tag-popover-main");
            if (main) {
              var inp = main.querySelector("[data-official-tag-search]");
              if (inp) inp.value = "";
              repopulateOfficialTagPopoverOptions(main);
            }
            loadDbPage(state.dbPage, "");
          })
          .catch(function () {
            loadDbPage(state.dbPage, "");
          });
      })
      .catch(function (e) {
        state.tagPopoverBusy = false;
        if (e && e.message === "401") return;
        showMsg("err", (e && e.message) || String(e));
      });
  }

  /* 仅重绘给定 nm_id 所在行的"标签"单元格，不触发整表 loadDbPage 重建。
     用于标签加/减成功后保留浮层状态。 */
  function refreshTagsCellDomForNm(nmId) {
    var trg = document.querySelector('.wb-all-tag-cell-trigger[data-nm-id="' + String(nmId) + '"]');
    if (!trg) return;
    var td = trg.closest("td.wb-all-tags-td");
    if (!td) return;
    var row = findRowByNmId(nmId);
    if (!row) return;
    td.innerHTML = buildTagsCellHtml(row);
  }

  function toggleNmTagFromPopover(tagId) {
    var sid = getSid();
    var nmId = state.tagPopoverNmId;
    if (!sid || !nmId || state.tagPopoverBusy) return;
    var row = findRowByNmId(nmId);
    if (!row) return;
    if (!Array.isArray(row.tags)) row.tags = [];
    var tidNum = parseInt(String(tagId), 10);
    if (isNaN(tidNum) || tidNum < 1) return;
    var had = false;
    for (var i = 0; i < row.tags.length; i++) {
      var rt = row.tags[i];
      if (rt && rt.id != null && parseInt(String(rt.id), 10) === tidNum) {
        had = true;
        break;
      }
    }
    if (!had && row.tags.length >= 15) {
      showMsg("err", "该商品标签已达 WB 上限 15 个");
      return;
    }
    /* 乐观更新：立即把标签"跑上去"到浮层顶部的已选 chips，并同步主表单元格。
       后续 POST 走后台保存，失败时回滚。 */
    var prevTags = row.tags.slice();
    var tagMeta = null;
    if (Array.isArray(state.sellerTagsList)) {
      for (var j = 0; j < state.sellerTagsList.length; j++) {
        var stg = state.sellerTagsList[j];
        if (stg && stg.id != null && parseInt(String(stg.id), 10) === tidNum) {
          tagMeta = stg;
          break;
        }
      }
    }
    if (had) {
      row.tags = row.tags.filter(function (t) {
        return !(t && t.id != null && parseInt(String(t.id), 10) === tidNum);
      });
    } else {
      row.tags = row.tags.concat([
        {
          id: tidNum,
          name: tagMeta ? String(tagMeta.name || "").trim() : "",
          color: tagMeta ? String(tagMeta.color || "").trim() : "",
        },
      ]);
    }
    var mainEl = document.getElementById("wb-all-tag-popover-main");
    if (mainEl) repopulateOfficialTagPopoverOptions(mainEl);
    refreshTagsCellDomForNm(nmId);

    var url = had ? "/api/wb/all-products/tag-unlink" : "/api/wb/all-products/tag-link";
    state.tagPopoverBusy = true;
    authFetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ seller_sid: sid, nm_ids: [nmId], tag_ids: [tidNum] }),
    })
      .then(function (r) {
        if (r.status === 401) {
          redirectLogin();
          return Promise.reject(new Error("401"));
        }
        return r.json().then(function (data) {
          return { ok: r.ok, data: data };
        });
      })
      .then(function (res) {
        state.tagPopoverBusy = false;
        var row0 = res && res.data && Array.isArray(res.data.results) ? res.data.results[0] : null;
        if (!res.ok || !res.data || !row0 || !row0.ok) {
          /* 回滚乐观更新 */
          var curRow = findRowByNmId(nmId);
          if (curRow) curRow.tags = prevTags;
          var m2 = document.getElementById("wb-all-tag-popover-main");
          if (m2) repopulateOfficialTagPopoverOptions(m2);
          refreshTagsCellDomForNm(nmId);
          showMsg(
            "err",
            (row0 && row0.error) || (res.data && res.data.error) || "操作失败"
          );
          return;
        }
      })
      .catch(function (e) {
        state.tagPopoverBusy = false;
        if (e && e.message === "401") return;
        /* 回滚乐观更新 */
        var curRow2 = findRowByNmId(nmId);
        if (curRow2) curRow2.tags = prevTags;
        var m3 = document.getElementById("wb-all-tag-popover-main");
        if (m3) repopulateOfficialTagPopoverOptions(m3);
        refreshTagsCellDomForNm(nmId);
        showMsg("err", (e && e.message) || String(e));
      });
  }

  var tagLayerDocCloseBound = false;
  function ensureTagLayerDocClose() {
    if (tagLayerDocCloseBound) return;
    tagLayerDocCloseBound = true;
    document.addEventListener(
      "click",
      function (e) {
        if (!state.tagPopoverNmId) return;
        var layers = document.getElementById("wb-all-tag-layers");
        if (layers && e.target && layers.contains(e.target)) return;
        var trg = e.target.closest(".wb-all-tag-cell-trigger");
        if (trg && parseInt(trg.getAttribute("data-nm-id"), 10) === state.tagPopoverNmId) return;
        closeTagCellPopover();
      },
      true
    );
    document.addEventListener("keydown", function (e) {
      if (e.key === "Escape" && state.tagPopoverNmId) closeTagCellPopover();
    });
    window.addEventListener("resize", function () {
      if (state.tagPopoverNmId) syncOfficialTagPopoverAfterTableRender();
    });
    window.addEventListener(
      "scroll",
      function () {
        if (state.tagPopoverNmId) syncOfficialTagPopoverAfterTableRender();
      },
      true
    );
  }

  function openTagCellPopover(nmId, anchor) {
    ensureTagLayerDocClose();
    var sid = getSid();
    if (!sid) {
      showMsg("err", "请先在左侧栏选择店铺");
      return;
    }
    if (state.loading) return;
    var n = parseInt(String(nmId), 10);
    if (isNaN(n) || n < 1) return;
    if (state.tagPopoverNmId === n) {
      closeTagCellPopover();
      return;
    }
    closeTagCellPopover();
    state.tagPopoverNmId = n;
    /* 每次点 + 都强制从 WB 官方 /content/v2/tags 现拉，避免 state.sellerTagsList 里留着过期/本地快照 */
    state.sellerTagsList = [];
    mountOfficialTagPopoverMain(n, anchor, { loading: true });
    authFetch(allProductsTagsLocalQuery(sid), {})
      .then(function (r) {
        if (r.status === 401) {
          redirectLogin();
          return Promise.reject(new Error("401"));
        }
        return r.json();
      })
      .then(function (data) {
        if (!state.tagPopoverNmId || state.tagPopoverNmId !== n) return;
        if (!data || !data.ok) {
          showMsg("err", (data && data.error) || "无法加载标签");
          closeTagCellPopover();
          return;
        }
        state.sellerTagsList = Array.isArray(data.tags) ? data.tags : [];
        var main = document.getElementById("wb-all-tag-popover-main");
        if (main) {
          main.dataset.tagSource = String(data.source || "");
          var warn = main.querySelector("[data-official-tag-loading]");
          if (warn) warn.remove();
          if (data.source !== "wb_api") {
            var fb = document.createElement("div");
            fb.className = "wb-official-tag-fallback-warn";
            var isOldBackend = !data.source;
            fb.textContent = isOldBackend
              ? "未能获取 WB 官方标签目录（后端未返回 source 字段，可能未重启）。当前为本地快照聚合结果。"
              : "未能获取 WB 官方标签目录"
                + (data.wb_warning ? "（" + String(data.wb_warning).slice(0, 80) + "）" : "")
                + "，当前显示为本地快照聚合结果。";
            var searchHost = main.querySelector(".wb-official-tag-search-wrap");
            if (searchHost && searchHost.parentNode) {
              searchHost.parentNode.insertBefore(fb, searchHost);
            } else {
              main.insertBefore(fb, main.firstChild);
            }
          }
          repopulateOfficialTagPopoverOptions(main);
          requestAnimationFrame(function () {
            positionOfficialTagPopover(main, anchor);
          });
        } else {
          mountOfficialTagPopoverMain(n, anchor);
        }
      })
      .catch(function (e) {
        if (e && e.message === "401") return;
        showMsg("err", (e && e.message) || String(e));
        closeTagCellPopover();
      });
  }

  function syncOfficialTagPopoverAfterTableRender() {
    if (!state.tagPopoverNmId) return;
    var main = document.getElementById("wb-all-tag-popover-main");
    if (!main) {
      closeTagCellPopover();
      return;
    }
    var anchor = document.querySelector('.wb-all-tag-cell-trigger[data-nm-id="' + state.tagPopoverNmId + '"]');
    if (!anchor) {
      closeTagCellPopover();
      return;
    }
    repopulateOfficialTagPopoverOptions(main);
    positionOfficialTagPopover(main, anchor);
    var ed = document.getElementById("wb-all-tag-popover-edit");
    if (ed) ed.remove();
  }

  function buildTagsCellHtml(row) {
    var nmid = row.nm_id != null ? parseInt(String(row.nm_id), 10) : 0;
    if (!nmid) {
      return '<span class="text-muted small">—</span>';
    }
    var tags = row.tags && Array.isArray(row.tags) ? row.tags : [];
    var chipsHtml = "";
    var ti;
    for (ti = 0; ti < tags.length; ti++) {
      var t = tags[ti];
      if (!t || t.id == null) continue;
      var name = t.name != null ? String(t.name).trim() : "";
      if (!name) name = "#" + String(t.id);
      var bg = tagColorToChipRgb(t.color);
      chipsHtml +=
        '<span class="wb-official-tag-pill" style="background:' +
        esc(bg) +
        '"><span class="wb-official-tag-pill-text">' +
        esc(name) +
        "</span></span>";
    }
    var plus = '<span class="wb-official-tag-plus" aria-hidden="true">+</span>';
    var inner =
      (chipsHtml ? '<div class="wb-official-tag-chips">' + chipsHtml + "</div>" : "") + plus;
    return (
      '<div class="wb-all-tag-cell-trigger" tabindex="0" role="button" data-nm-id="' +
      String(nmid) +
      '" title="管理标签">' +
      '<div class="wb-official-tag-cell d-flex flex-wrap align-items-center gap-1">' +
      inner +
      "</div></div>"
    );
  }

  function formatProductTitleCell(title, nmIdVal) {
    var t = title != null ? String(title) : "—";
    return WbWebUtils.productTitleLinkHtml(t, nmIdVal);
  }

  function getSid() {
    return typeof WbGlobalShop !== "undefined" ? WbGlobalShop.getSellerSid() : "";
  }

  /** 商品管理列表搜索关键词（标题 / imt / nmID / 卖家编码）；纯数字时同步接口可作 nm 过滤 */
  function getNmIdQuery() {
    var inp = document.getElementById("wb-all-nmid");
    var t = inp ? String(inp.value || "").trim() : "";
    return t;
  }

  function getCheckedNmIds() {
    var raw = [];
    Array.prototype.forEach.call(
      document.querySelectorAll("#wb-all-tbody input.wb-all-row-check:checked"),
      function (b) {
        var rid = b.getAttribute("data-nm-id");
        if (!rid) return;
        var n = parseInt(String(rid), 10);
        if (!isNaN(n) && n > 0) raw.push(n);
      }
    );
    return expandNmIdsByAllProductsGroupMergeOnPage(raw, state.items, state.frontendMergeImt);
  }

  function syncTagToolbarEnabled() {
    var tagBtn = document.getElementById("wb-all-tag-filter-btn");
    var dis = state.loading || !getSid();
    if (tagBtn) {
      tagBtn.disabled = dis;
    }
  }

  function loadSellerTags() {
    var sid = getSid();
    var hid = document.getElementById("wb-all-tag-filter");
    var btn = document.getElementById("wb-all-tag-filter-btn");
    var menu = document.getElementById("wb-all-tag-filter-menu");
    if (!sid) {
      state.sellerTagsList = null;
      if (menu) {
        menu.innerHTML = "";
        wbAllAppendSimpleMenuOption(menu, "", "全部");
      }
      if (hid) hid.value = "";
      if (hid && btn) wbAllSyncToolbarSimpleSelectBtn(hid, btn);
      syncTagToolbarEnabled();
      return;
    }
    var prevFilter = "";
    if (hid && hid.value && /^\d+$/.test(String(hid.value).trim())) {
      prevFilter = String(hid.value).trim();
    }
    if (menu && btn) {
      menu.innerHTML = "";
      wbAllAppendSimpleMenuOption(menu, "", "加载中…");
      if (hid) hid.value = "";
      btn.textContent = "加载中…";
      btn.disabled = true;
    }
    /* 此处勿调 syncTagToolbarEnabled：state.loading 未置位时会错误放开按钮 */
    var tagFetchOpts = {};
    try {
      if (typeof AbortSignal !== "undefined" && typeof AbortSignal.timeout === "function") {
        tagFetchOpts.signal = AbortSignal.timeout(90000);
      }
    } catch (e0) {}
    authFetch(allProductsTagsLocalQuery(sid), tagFetchOpts)
      .then(function (r) {
        if (r.status === 401) {
          redirectLogin();
          return Promise.reject(new Error("401"));
        }
        return r.json();
      })
      .then(function (data) {
        if (!data || !data.ok) {
          state.sellerTagsList = null;
          if (menu) {
            menu.innerHTML = "";
            wbAllAppendSimpleMenuOption(menu, "", (data && data.error) || "加载标签失败");
          }
          if (hid) hid.value = "";
          if (hid && btn) wbAllSyncToolbarSimpleSelectBtn(hid, btn);
          syncTagToolbarEnabled();
          return;
        }
        var tagsList = Array.isArray(data.tags) ? data.tags : [];
        state.sellerTagsList = tagsList;
        if (menu && hid && btn) {
          menu.innerHTML = "";
          wbAllAppendSimpleMenuOption(menu, "", "全部");
          tagsList.forEach(function (t) {
            if (!t || t.id == null) return;
            var id = String(t.id);
            var lab = t.name != null ? String(t.name).trim() : "";
            if (!lab) lab = "id " + id;
            wbAllAppendSimpleMenuOption(menu, id, lab);
          });
          if (prevFilter && /^\d+$/.test(prevFilter)) {
            hid.value = prevFilter;
            var hasPrev = false;
            menu.querySelectorAll("button.wb-simple-option").forEach(function (optBtn) {
              if (String(optBtn.getAttribute("data-value") || "") === prevFilter) hasPrev = true;
            });
            if (!hasPrev) hid.value = "";
          } else {
            hid.value = "";
          }
          wbAllSyncToolbarSimpleSelectBtn(hid, btn);
        }
        syncTagToolbarEnabled();
        if (data.reconcile_ok === false && data.reconcile_error) {
          showMsg("err", String(data.reconcile_error));
        }
        var pruned = data.pruned_rows;
        if (typeof pruned === "number" && pruned > 0 && state.loaded && getSid() === sid) {
          loadDbPage(state.dbPage, "已按 WB 当前标签目录清理无效标签（更新 " + String(pruned) + " 条商品快照）。");
        }
      })
      .catch(function (e) {
        if (e && e.message === "401") return;
        state.sellerTagsList = null;
        if (menu) {
          menu.innerHTML = "";
          var failLab = "全部";
          if (e && (e.name === "AbortError" || /aborted|timeout/i.test(String(e.message || "")))) {
            failLab = "标签加载超时，请刷新重试";
          }
          wbAllAppendSimpleMenuOption(menu, "", failLab);
        }
        if (hid) hid.value = "";
        if (hid && btn) wbAllSyncToolbarSimpleSelectBtn(hid, btn);
        syncTagToolbarEnabled();
      });
  }

  function refreshAllProductsAfterDelete(summary, deletedCount) {
    var ps = state.dbPageSize || getDbPageSize();
    var guess = Math.max(0, (state.dbTotal || 0) - (deletedCount || 0));
    var maxPg = Math.max(1, Math.ceil(guess / ps) || 1);
    var target = Math.min(state.dbPage || 1, maxPg);
    loadDbPage(target, summary);
  }

  function deleteSelectedProducts() {
    var sid = getSid();
    if (!sid) {
      showMsg("err", "请先在左侧栏选择店铺");
      return;
    }
    if (state.loading) return;
    var nmIds = getCheckedNmIds();
    if (!nmIds.length) {
      showMsg("err", "请先勾选要删除的商品");
      return;
    }
    var n = nmIds.length;
    if (
      !window.confirm(
        "确定删除已选 " +
          n +
          " 个商品？\n将调用 Wildberries 接口移入回收站，并同步移除本地库中的店铺商品快照。"
      )
    ) {
      return;
    }
    var delBtn = document.getElementById("wb-all-delete");
    var batchTagBtn0 = document.getElementById("wb-all-batch-tags");
    var batchEditBtn0 = document.getElementById("wb-all-batch-edit");
    if (delBtn) delBtn.disabled = true;
    if (batchTagBtn0) batchTagBtn0.disabled = true;
    if (batchEditBtn0) batchEditBtn0.disabled = true;
    authFetch("/api/wb/all-products/delete", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ seller_sid: sid, nm_ids: nmIds }),
    })
      .then(function (r) {
        if (r.status === 401) {
          redirectLogin();
          return Promise.reject(new Error("401"));
        }
        return r.json().then(function (data) {
          return { ok: r.ok, data: data };
        });
      })
      .then(function (res) {
        if (delBtn) delBtn.disabled = !getSid() || state.loading;
        if (batchTagBtn0) batchTagBtn0.disabled = !getSid() || state.loading;
        if (batchEditBtn0) batchEditBtn0.disabled = !getSid() || state.loading;
        var d = res.data || {};
        if (!res.ok || !d.ok) {
          var msg = (d && d.error) || "删除失败";
          if (Array.isArray(d.errors) && d.errors.length) {
            msg += "\n" + d.errors.slice(0, 5).join("\n");
          }
          showMsg("err", msg);
          return;
        }
        var wbDel = d.wb_deleted != null ? parseInt(String(d.wb_deleted), 10) : n;
        var dbDel = d.db_deleted != null ? parseInt(String(d.db_deleted), 10) : 0;
        if (isNaN(wbDel)) wbDel = n;
        if (isNaN(dbDel)) dbDel = 0;
        var summary =
          "删除完成：WB 回收站请求 " +
          wbDel +
          " 个 nmID，本地库删除 " +
          dbDel +
          " 条快照。";
        refreshAllProductsAfterDelete(summary, n);
      })
      .catch(function (e) {
        if (delBtn) delBtn.disabled = !getSid() || state.loading;
        if (batchTagBtn0) batchTagBtn0.disabled = !getSid() || state.loading;
        if (batchEditBtn0) batchEditBtn0.disabled = !getSid() || state.loading;
        if (e && e.message === "401") return;
        showMsg("err", e.message || String(e));
      });
  }

  var WB_ALL_BATCH_TAG_BACKDROP_ID = "wb-all-batch-tag-modal-fallback-backdrop";
  var WB_ALL_BATCH_EDIT_BACKDROP_ID = "wb-all-batch-edit-modal-fallback-backdrop";

  function wbAllBootstrapModalCtor() {
    try {
      return typeof window !== "undefined" && window.bootstrap && window.bootstrap.Modal ? window.bootstrap.Modal : null;
    } catch (e) {
      return null;
    }
  }

  function wbAllBatchTagModalShow(modalEl) {
    if (!modalEl) return;
    var M = wbAllBootstrapModalCtor();
    if (M) {
      M.getOrCreateInstance(modalEl).show();
      return;
    }
    modalEl.classList.add("show");
    modalEl.style.display = "block";
    modalEl.removeAttribute("aria-hidden");
    modalEl.setAttribute("aria-modal", "true");
    document.body.classList.add("modal-open");
    modalEl.setAttribute("data-wb-fallback-overflow", document.body.style.overflow || "");
    document.body.style.overflow = "hidden";
    var oldBd = document.getElementById(WB_ALL_BATCH_TAG_BACKDROP_ID);
    if (oldBd) oldBd.remove();
    var backdrop = document.createElement("div");
    backdrop.id = WB_ALL_BATCH_TAG_BACKDROP_ID;
    backdrop.className = "modal-backdrop fade show";
    document.body.appendChild(backdrop);
    backdrop.addEventListener("click", function () {
      wbAllBatchTagModalHide(modalEl);
    });
  }

  function wbAllBatchTagModalHide(modalEl) {
    if (!modalEl) return;
    var applyBtn = document.getElementById("wb-all-batch-tag-apply");
    if (applyBtn) applyBtn.disabled = false;
    var M = wbAllBootstrapModalCtor();
    if (M) {
      try {
        M.getOrCreateInstance(modalEl).hide();
      } catch (e1) {}
      return;
    }
    modalEl.classList.remove("show");
    modalEl.style.display = "none";
    modalEl.setAttribute("aria-hidden", "true");
    modalEl.removeAttribute("aria-modal");
    document.body.classList.remove("modal-open");
    var prevO = modalEl.getAttribute("data-wb-fallback-overflow");
    document.body.style.overflow = prevO != null ? prevO : "";
    modalEl.removeAttribute("data-wb-fallback-overflow");
    var bd = document.getElementById(WB_ALL_BATCH_TAG_BACKDROP_ID);
    if (bd) bd.remove();
  }

  function wbAllBatchEditModalShow(modalEl) {
    if (!modalEl) return;
    var M = wbAllBootstrapModalCtor();
    if (M) {
      M.getOrCreateInstance(modalEl).show();
      return;
    }
    modalEl.classList.add("show");
    modalEl.style.display = "block";
    modalEl.removeAttribute("aria-hidden");
    modalEl.setAttribute("aria-modal", "true");
    document.body.classList.add("modal-open");
    modalEl.setAttribute("data-wb-fallback-overflow", document.body.style.overflow || "");
    document.body.style.overflow = "hidden";
    var oldBd = document.getElementById(WB_ALL_BATCH_EDIT_BACKDROP_ID);
    if (oldBd) oldBd.remove();
    var backdrop = document.createElement("div");
    backdrop.id = WB_ALL_BATCH_EDIT_BACKDROP_ID;
    backdrop.className = "modal-backdrop fade show";
    document.body.appendChild(backdrop);
    backdrop.addEventListener("click", function () {
      wbAllBatchEditModalHide(modalEl);
    });
  }

  function wbAllBatchEditModalHide(modalEl) {
    if (!modalEl) return;
    var cbtn = document.getElementById("wb-all-be-confirm");
    if (cbtn) cbtn.disabled = false;
    var M = wbAllBootstrapModalCtor();
    if (M) {
      try {
        M.getOrCreateInstance(modalEl).hide();
      } catch (e1) {}
      return;
    }
    modalEl.classList.remove("show");
    modalEl.style.display = "none";
    modalEl.setAttribute("aria-hidden", "true");
    modalEl.removeAttribute("aria-modal");
    document.body.classList.remove("modal-open");
    var prevO = modalEl.getAttribute("data-wb-fallback-overflow");
    document.body.style.overflow = prevO != null ? prevO : "";
    modalEl.removeAttribute("data-wb-fallback-overflow");
    var bd = document.getElementById(WB_ALL_BATCH_EDIT_BACKDROP_ID);
    if (bd) bd.remove();
  }

  function _parseNumOrNullBatchEdit(raw) {
    if (raw == null) return null;
    var t = String(raw).trim();
    if (t === "") return null;
    var v = parseFloat(t.replace(",", "."));
    return isFinite(v) ? v : null;
  }

  /** 折扣作用方式：用方形 checkbox 互斥（避免 Qt 内置浏览器下 radio 样式错乱） */
  function syncWbAllBeDiscModeExclusive(which) {
    var strike = document.getElementById("wb-all-be-disc-mode-strike");
    var fin = document.getElementById("wb-all-be-disc-mode-final");
    if (!strike || !fin) return;
    if (which === "strike") {
      if (strike.checked) fin.checked = false;
      else if (!fin.checked) strike.checked = true;
    } else {
      if (fin.checked) strike.checked = false;
      else if (!strike.checked) strike.checked = true;
    }
  }

  /** 品牌清空/指定：同上，checkbox 互斥 */
  function syncWbAllBeBrandModeExclusive(which) {
    var clr = document.getElementById("wb-all-be-brand-clear");
    var set = document.getElementById("wb-all-be-brand-set");
    if (!clr || !set) return;
    if (which === "clear") {
      if (clr.checked) set.checked = false;
      else if (!set.checked) clr.checked = true;
    } else {
      if (set.checked) clr.checked = false;
      else if (!clr.checked) clr.checked = true;
    }
    syncAllProductsBatchEditBrandPanelUi();
  }

  function syncAllProductsBatchEditBrandPanelUi() {
    var mergeCk = document.getElementById("wb-all-be-merge-sku");
    if (mergeCk && mergeCk.checked) {
      var panel0 = document.getElementById("wb-all-be-brand-panel");
      if (panel0) panel0.classList.add("d-none");
      var txt0 = document.getElementById("wb-all-be-brand-text");
      if (txt0) txt0.disabled = true;
      return;
    }
    var ck = document.getElementById("wb-all-be-apply-brand");
    var panel = document.getElementById("wb-all-be-brand-panel");
    var setRd = document.getElementById("wb-all-be-brand-set");
    var txt = document.getElementById("wb-all-be-brand-text");
    var on = !!(ck && ck.checked);
    if (panel) panel.classList.toggle("d-none", !on);
    if (txt) {
      txt.disabled = !on || !(setRd && setRd.checked);
    }
  }

  function syncAllProductsBatchEditStockUi() {
    var mergeCk = document.getElementById("wb-all-be-merge-sku");
    var mergeOn = !!(mergeCk && mergeCk.checked);
    var wh = document.getElementById("wb-all-be-wh");
    var amt = document.getElementById("wb-all-be-amt");
    var stockEnabled = false;
    if (wh && wh.options && wh.options.length) {
      for (var oi = 0; oi < wh.options.length; oi++) {
        if (String(wh.options[oi].value || "").trim() !== "") {
          stockEnabled = true;
          break;
        }
      }
    }
    if (mergeOn) {
      if (wh) wh.disabled = true;
      if (amt) amt.disabled = true;
      return;
    }
    if (wh) wh.disabled = !stockEnabled;
    if (amt) amt.disabled = !stockEnabled;
  }

  function syncAllProductsBatchEditMergeExclusiveUi() {
    var mergeCk = document.getElementById("wb-all-be-merge-sku");
    var mergeOn = !!(mergeCk && mergeCk.checked);
    var mergeExtra = document.getElementById("wb-all-be-merge-extra");
    var mergeTargetImt = document.getElementById("wb-all-be-merge-target-imt");
    if (mergeExtra) mergeExtra.classList.toggle("d-none", !mergeOn);
    if (mergeTargetImt) mergeTargetImt.disabled = !mergeOn;
    ["wb-all-be-percent", "wb-all-be-fixed", "wb-all-be-discount", "wb-all-be-final-cny"].forEach(function (id) {
      var el = document.getElementById(id);
      if (el) el.disabled = mergeOn;
    });
    var whClr = document.getElementById("wb-all-be-wh");
    if (mergeOn && whClr) whClr.value = "";
    var bac = document.getElementById("wb-all-be-apply-brand");
    if (mergeOn && bac) bac.checked = false;
    if (bac) bac.disabled = mergeOn;
    syncAllProductsBatchEditStockUi();
    syncAllProductsBatchEditBrandPanelUi();
  }

  function fillAllProductsBatchEditWarehouseSelect() {
    var sel = document.getElementById("wb-all-be-wh");
    if (!sel) return;
    var list = state.shopWarehousesList;
    sel.innerHTML = "";
    if (!list || !list.length) {
      var o0 = document.createElement("option");
      o0.value = "";
      o0.textContent = list && list.length === 0 ? "无卖家仓缓存，请先同步仓库" : "加载中…";
      sel.appendChild(o0);
      sel.disabled = true;
      syncAllProductsBatchEditStockUi();
      return;
    }
    var ph = document.createElement("option");
    ph.value = "";
    ph.textContent = "请选择仓库";
    sel.appendChild(ph);
    list.forEach(function (w) {
      if (!w || w.id == null) return;
      var o = document.createElement("option");
      o.value = String(w.id);
      o.textContent = w.name != null ? String(w.name).trim() : "仓 " + String(w.id);
      sel.appendChild(o);
    });
    sel.disabled = false;
    syncAllProductsBatchEditStockUi();
  }

  function fetchWarehousesForBatchEditModalThen(thenFn) {
    var sid = getSid();
    if (!sid) {
      if (thenFn) thenFn();
      return;
    }
    if (state.shopWarehousesList !== null) {
      fillAllProductsBatchEditWarehouseSelect();
      if (thenFn) thenFn();
      return;
    }
    authFetch("/api/user/shops/warehouses?seller_sid=" + encodeURIComponent(sid), {})
      .then(function (r) {
        if (r.status === 401) {
          redirectLogin();
          return Promise.reject(new Error("401"));
        }
        return r.json();
      })
      .then(function (data) {
        if (data && data.ok && Array.isArray(data.warehouses)) {
          state.shopWarehousesList = data.warehouses.map(function (w) {
            return {
              id: w.id,
              name: w.name != null ? String(w.name).trim() : "未命名仓库",
            };
          });
        } else {
          state.shopWarehousesList = [];
        }
        fillAllProductsBatchEditWarehouseSelect();
        if (thenFn) thenFn();
      })
      .catch(function (e) {
        if (e && e.message === "401") return;
        state.shopWarehousesList = [];
        fillAllProductsBatchEditWarehouseSelect();
        if (thenFn) thenFn();
      });
  }

  /* ============ 复制到发布列队（集成在批量编辑弹窗内）：仅读改价字段 → clone → batch-price-stock → 加入列队 ============ */

  function _cloneParseNum(v) {
    var s = String(v == null ? "" : v).trim();
    if (s === "") return null;
    var f = parseFloat(s);
    return isNaN(f) ? null : f;
  }

  function _cloneBEShowErr(msg) {
    var el = document.getElementById("wb-all-be-err");
    if (!el) return;
    el.textContent = msg || "";
    el.classList.toggle("d-none", !msg);
  }

  function _cloneBEHideModal() {
    var modalEl = document.getElementById("wb-all-batch-edit-modal");
    if (!modalEl) return;
    try {
      if (typeof bootstrap !== "undefined" && bootstrap.Modal) {
        bootstrap.Modal.getOrCreateInstance(modalEl).hide();
      } else if (typeof wbAllBatchEditModalHide === "function") {
        wbAllBatchEditModalHide(modalEl);
      }
    } catch (e) {}
  }

  /**
   * 从 wb-all-batch-edit-modal 的价格字段读值，构造 batch-price-stock 请求 payload。
   * 跨店复制场景刻意忽略：库存/仓库、品牌、DeepSeek 估包（本店商品已有包装重量）、合并 SKU。
   * 折扣模式（调整折前价 vs 调整折后价）也不传——让后端按默认规则处理。
   */
  function _buildClonePayloadFromBatchEdit(nmIds) {
    var pctVal = _cloneParseNum((document.getElementById("wb-all-be-percent") || {}).value);
    var fixVal = _cloneParseNum((document.getElementById("wb-all-be-fixed") || {}).value);
    var finalVal = _cloneParseNum((document.getElementById("wb-all-be-final-cny") || {}).value);
    var discRaw = String((document.getElementById("wb-all-be-discount") || {}).value || "").trim();
    var discVal = null;
    if (discRaw !== "") {
      var di = parseInt(discRaw, 10);
      if (isNaN(di) || di < 0 || di > 99) return { ok: false, err: "卖家折扣须为 0–99 的整数" };
      discVal = di;
    }
    if (finalVal != null) {
      if (finalVal <= 0) return { ok: false, err: "折后一口价须为大于 0 的数字" };
      if (pctVal != null || fixVal != null)
        return { ok: false, err: "填写折后一口价时请勿同时填写百分比或固定加减" };
    }
    if (pctVal != null && pctVal <= -100) {
      return { ok: false, err: "百分比调整不能 ≤ -100%" };
    }
    /* 加入发布列队必须写入 publish_price_cny —— 用户没填任何价格字段时，
       兜底传 price_percent=0：后端 _anchor_final_cny 会以 price.product（戈比）÷当前汇率
       作为锚点写入 publish_price_cny，避免发布时 sizes_json 无有效价格全部失败。 */
    var userProvidedPrice = pctVal != null || fixVal != null || discVal != null || finalVal != null;
    var usedDefaultPercent = false;
    if (!userProvidedPrice) {
      pctVal = 0;
      usedDefaultPercent = true;
    }
    var payload = {
      nm_ids: nmIds.map(function (x) {
        return parseInt(String(x), 10);
      }),
      apply_price: true,
      price_percent: pctVal,
      price_fixed_add: fixVal,
      publish_discount_pct: discVal,
      apply_stock: false,
      warehouse_id: null,
      warehouse_name: null,
      stock_amount: null,
      apply_package_dims: false,
    };
    if (finalVal != null) payload.publish_final_price_cny = finalVal;
    return { ok: true, payload: payload, usedDefaultPercent: usedDefaultPercent };
  }

  /** 点击批量编辑弹窗底部红字「复制到发布列队」：跨店复制的最终落地入口 */
  function submitCloneFromBatchEdit() {
    var sid = getSid();
    if (!sid) {
      _cloneBEShowErr("请先在左侧栏选择店铺");
      return;
    }
    var nmIds = getCheckedNmIds();
    if (!nmIds.length) {
      _cloneBEShowErr("请先勾选要复制到发布列队的商品");
      return;
    }
    var built = _buildClonePayloadFromBatchEdit(nmIds);
    if (!built.ok) {
      _cloneBEShowErr(built.err);
      return;
    }
    _cloneBEShowErr("");
    var btnClone = document.getElementById("wb-all-be-clone-to-collect");
    var btnSubmit = document.getElementById("wb-all-be-confirm");
    if (btnClone) btnClone.disabled = true;
    if (btnSubmit) btnSubmit.disabled = true;
    showMsg("ok", "正在复制 " + nmIds.length + " 个商品到「我的采集」草稿…");

    // 使用 WbHttp.json —— 统一处理 401（跳 login）/ 503（弹"数据库暂时不可用"）
    var httpOpts = { method: "POST", headers: { "Content-Type": "application/json" } };
    WbHttp.json("/api/wb/all-products/clone-to-collect", Object.assign({}, httpOpts, {
      body: JSON.stringify({ source_seller_sid: sid, nm_ids: nmIds }),
    }))
      .then(function (res) {
        if (!res.ok) throw new Error(res.error || ("clone 失败 HTTP " + res.status));
        var d = res.data || {};
        var priceHint = built.usedDefaultPercent
          ? "未填写价格字段，按当前汇率从 WB 卢布价自动换算人民币发布价…"
          : "正在应用批量改价…";
        showMsg(
          "ok",
          "已复制 " + (d.cloned || 0) +
            " 个；已在草稿中跳过 " + (d.skipped_exists || 0) +
            " 个；源快照缺失 " + (d.missing_in_shop || 0) + " 个。" + priceHint
        );
        return WbHttp.json("/api/collected-products/batch-price-stock", Object.assign({}, httpOpts, {
          body: JSON.stringify(built.payload),
        }));
      })
      .then(function (res2) {
        if (!res2 || !res2.ok) {
          // 全部被跳过时，服务端会把 skipped 放进 data.skipped
          var skipAll2 = (res2 && res2.data && Array.isArray(res2.data.skipped)) ? res2.data.skipped : [];
          var msg2 = (res2 && res2.error) || "批量改价失败";
          if (skipAll2.length) {
            var lines2 = skipAll2.slice(0, 5).map(function (x) { return "  nm_id=" + x.nm_id + "：" + (x.reason || ""); });
            msg2 += "\n" + lines2.join("\n");
          }
          throw new Error(msg2);
        }
        showMsg("ok", "改价已应用，正在加入批量发布列队…");
        // 后端可能部分跳过：优先用 applied_nm_ids
        var data2 = (res2 && res2.data) || {};
        var appliedIds2 = (Array.isArray(data2.applied_nm_ids) && data2.applied_nm_ids.length)
          ? data2.applied_nm_ids.map(function (x) { return parseInt(String(x), 10); }).filter(function (n) { return !isNaN(n) && n > 0; })
          : built.payload.nm_ids;
        window.__wb_clone_skipped = Array.isArray(data2.skipped) ? data2.skipped : [];
        return WbHttp.json("/api/excel-tasks/create", Object.assign({}, httpOpts, {
          body: JSON.stringify({ nm_ids: appliedIds2, title: "跨店复制（来自商品管理）" }),
        }));
      })
      .then(function (res3) {
        if (btnClone) btnClone.disabled = false;
        if (btnSubmit) btnSubmit.disabled = false;
        if (!res3 || !res3.ok) {
          _cloneBEShowErr(res3 && res3.error || "加入列队失败");
          return;
        }
        var taskId = (res3.data && res3.data.task_id) || "";
        var skipList3 = window.__wb_clone_skipped || [];
        var skipTail3 = "";
        if (skipList3.length) {
          var sl3 = skipList3.slice(0, 5).map(function (x) { return "  nm_id=" + x.nm_id + "：" + (x.reason || ""); });
          skipTail3 = "\n已跳过 " + skipList3.length + " 条不符合条件：\n" + sl3.join("\n")
            + (skipList3.length > 5 ? ("\n…+" + (skipList3.length - 5) + " more") : "");
        }
        var finalMsg =
          "已加入批量发布列队" +
          (taskId ? "，任务号：" + taskId : "") +
          "。请到「采集发布 → 批量列队发布」里选择目标店铺并发布。" + skipTail3;
        showMsg("ok", finalMsg);
        try { window.alert(finalMsg); } catch (e) {}
        _cloneBEHideModal();
      })
      .catch(function (e) {
        if (btnClone) btnClone.disabled = false;
        if (btnSubmit) btnSubmit.disabled = false;
        if (e && e.message === "401") return;
        _cloneBEShowErr(e.message || String(e));
      });
  }

  function openAllProductsBatchEditModal() {
    var sid = getSid();
    if (!sid) {
      showMsg("err", "请先在左侧栏选择店铺");
      return;
    }
    var nmIds = getCheckedNmIds();
    if (!nmIds.length) {
      showMsg("err", "请先勾选要批量编辑的商品");
      return;
    }
    var cntEl = document.getElementById("wb-all-be-count");
    if (cntEl) cntEl.textContent = String(nmIds.length);
    var errEl = document.getElementById("wb-all-be-err");
    if (errEl) {
      errEl.textContent = "";
      errEl.classList.add("d-none");
    }
    ["wb-all-be-percent", "wb-all-be-fixed", "wb-all-be-discount", "wb-all-be-final-cny"].forEach(function (id) {
      var el = document.getElementById(id);
      if (el) el.value = "";
    });
    var wh0 = document.getElementById("wb-all-be-wh");
    if (wh0) wh0.value = "";
    var bac = document.getElementById("wb-all-be-apply-brand");
    if (bac) bac.checked = false;
    var clr = document.getElementById("wb-all-be-brand-clear");
    if (clr) clr.checked = true;
    var btxt = document.getElementById("wb-all-be-brand-text");
    if (btxt) btxt.value = "";
    var amt = document.getElementById("wb-all-be-amt");
    if (amt) amt.value = "0";
    var msku = document.getElementById("wb-all-be-merge-sku");
    if (msku) msku.checked = false;
    var dmStrike = document.getElementById("wb-all-be-disc-mode-strike");
    var dmFinal0 = document.getElementById("wb-all-be-disc-mode-final");
    if (dmStrike) dmStrike.checked = true;
    if (dmFinal0) dmFinal0.checked = false;
    var mtim = document.getElementById("wb-all-be-merge-target-imt");
    if (mtim) mtim.value = "";
    syncAllProductsBatchEditMergeExclusiveUi();
    syncAllProductsBatchEditStockUi();
    syncAllProductsBatchEditBrandPanelUi();
    fetchWarehousesForBatchEditModalThen(function () {
      var modalEl = document.getElementById("wb-all-batch-edit-modal");
      wbAllBatchEditModalShow(modalEl);
    });
  }

  function validateAndBuildAllProductsBatchEditPayload(nmIds) {
    var pctVal = _parseNumOrNullBatchEdit((document.getElementById("wb-all-be-percent") || {}).value);
    var fixVal = _parseNumOrNullBatchEdit((document.getElementById("wb-all-be-fixed") || {}).value);
    var finalCnyVal = _parseNumOrNullBatchEdit((document.getElementById("wb-all-be-final-cny") || {}).value);
    var discVal = null;
    var discRaw = String((document.getElementById("wb-all-be-discount") || {}).value || "").trim();
    if (discRaw !== "") {
      var di = parseInt(discRaw, 10);
      if (isNaN(di) || di < 0 || di > 99) {
        return { ok: false, err: "卖家折扣须为 0–99 的整数" };
      }
      discVal = di;
    }
    if (finalCnyVal != null) {
      if (finalCnyVal <= 0) {
        return { ok: false, err: "折后一口价须为大于 0 的数字" };
      }
      if (pctVal != null || fixVal != null) {
        return { ok: false, err: "填写折后一口价时请勿同时填写百分比或固定加减" };
      }
    }
    var discModeFinal = document.getElementById("wb-all-be-disc-mode-final");
    if (discVal != null && discModeFinal && discModeFinal.checked) {
      if (pctVal != null || fixVal != null) {
        return {
          ok: false,
          err: "选择「调整折后」且填写了卖家折扣时，请勿同时填写按百分比或固定加减价",
        };
      }
    }
    var applyMergeSku = !!(document.getElementById("wb-all-be-merge-sku") || {}).checked;
    var applyPrice = pctVal != null || fixVal != null || discVal != null || finalCnyVal != null;
    var wselPre = document.getElementById("wb-all-be-wh");
    var widStrPre = wselPre ? String(wselPre.value || "").trim() : "";
    var doStock = widStrPre !== "";
    var applyBrand = !!(document.getElementById("wb-all-be-apply-brand") || {}).checked;

    if (applyMergeSku) {
      if (applyPrice || doStock || applyBrand) {
        return {
          ok: false,
          err: "已勾选合并 SKU 时，请勿同时填写价格、库存或品牌（请取消合并或清空其它项）",
        };
      }
      if (nmIds.length < 2) {
        return { ok: false, err: "合并 SKU 须至少勾选 2 个商品" };
      }
      if (nmIds.length > 30) {
        return { ok: false, err: "合并 SKU 单次最多 30 个 nmID（官方限制）" };
      }
      var sid = getSid();
      var payloadMerge = {
        seller_sid: sid,
        nm_ids: nmIds.slice(),
        apply_merge_sku: true,
        apply_price: false,
        apply_stock: false,
        apply_brand: false,
      };
      var mtiEl = document.getElementById("wb-all-be-merge-target-imt");
      var mtiRaw = mtiEl ? String(mtiEl.value || "").trim() : "";
      if (mtiRaw !== "") {
        var mti = parseInt(mtiRaw, 10);
        if (isNaN(mti) || mti < 1) {
          return { ok: false, err: "合并目标 imt 须为正整数" };
        }
        payloadMerge.merge_target_imt = mti;
      }
      return {
        ok: true,
        payload: payloadMerge,
      };
    }

    if (applyPrice) {
      if (pctVal != null && pctVal <= -100) {
        return { ok: false, err: "百分比调整不能 ≤ -100%（会导致价格变为非正数）" };
      }
    } else if (!doStock && !applyBrand) {
      return {
        ok: false,
        err: "请至少填写一项价格调整、选择卖家仓库以修改库存、勾选修改品牌或勾选合并 SKU",
      };
    }
    var wid = null;
    var stockAmt = null;
    if (doStock) {
      var wsel = document.getElementById("wb-all-be-wh");
      var widStr = wsel ? String(wsel.value || "").trim() : "";
      if (!widStr) {
        return { ok: false, err: "提交库存修改时请选择一个卖家仓库" };
      }
      wid = parseInt(widStr, 10);
      if (isNaN(wid) || wid < 1) {
        return { ok: false, err: "仓库无效" };
      }
      var amtRaw = String((document.getElementById("wb-all-be-amt") || {}).value || "").trim();
      stockAmt = parseInt(amtRaw, 10);
      if (isNaN(stockAmt) || stockAmt < 0) {
        return { ok: false, err: "库存数量须为 ≥0 的整数" };
      }
    }
    var brandMode = "clear";
    var brandNameOut = "";
    if (applyBrand) {
      var setRd = document.getElementById("wb-all-be-brand-set");
      brandMode = setRd && setRd.checked ? "set" : "clear";
      if (brandMode === "set") {
        var bt = document.getElementById("wb-all-be-brand-text");
        brandNameOut = bt ? String(bt.value || "").trim() : "";
        if (!brandNameOut) {
          return { ok: false, err: "指定品牌时请填写品牌名称" };
        }
        brandNameOut = brandNameOut.slice(0, 200);
      }
    }
    var sid = getSid();
    var payload = {
      seller_sid: sid,
      nm_ids: nmIds.slice(),
      apply_price: applyPrice,
      apply_stock: doStock,
      apply_brand: applyBrand,
    };
    if (pctVal != null) payload.price_percent = pctVal;
    if (fixVal != null) payload.price_fixed_add = fixVal;
    if (discVal != null) {
      payload.publish_discount_pct = discVal;
      payload.publish_discount_price_mode =
        discModeFinal && discModeFinal.checked ? "adjust_final" : "adjust_strike";
    }
    if (finalCnyVal != null) payload.publish_final_price_cny = finalCnyVal;
    if (doStock) {
      payload.warehouse_id = wid;
      payload.stock_amount = stockAmt;
    }
    if (applyBrand) {
      payload.brand_mode = brandMode;
      if (brandMode === "set") {
        payload.brand_name = brandNameOut;
      }
    }
    return { ok: true, payload: payload };
  }

  function submitAllProductsBatchEdit() {
    var sid = getSid();
    if (!sid) {
      showMsg("err", "请先在左侧栏选择店铺");
      return;
    }
    var nmIds = getCheckedNmIds();
    if (!nmIds.length) {
      showMsg("err", "没有已勾选的商品");
      return;
    }
    var errEl = document.getElementById("wb-all-be-err");
    if (errEl) {
      errEl.textContent = "";
      errEl.classList.add("d-none");
    }
    var built = validateAndBuildAllProductsBatchEditPayload(nmIds);
    if (!built.ok) {
      if (errEl) {
        errEl.textContent = built.err;
        errEl.classList.remove("d-none");
      }
      window.alert(built.err + "。");
      return;
    }
    var btn = document.getElementById("wb-all-be-confirm");
    if (btn) btn.disabled = true;
    authFetch("/api/wb/all-products/batch-edit", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(built.payload),
    })
      .then(function (r) {
        if (r.status === 401) {
          redirectLogin();
          return Promise.reject(new Error("401"));
        }
        return r.json().then(function (data) {
          return { ok: r.ok, data: data };
        });
      })
      .then(function (res) {
        if (btn) btn.disabled = false;
        var d = res.data || {};
        if (!res.ok || !d.ok) {
          var msg = (d && d.error) || "批量编辑失败";
          if (errEl) {
            errEl.textContent = msg;
            errEl.classList.remove("d-none");
          }
          window.alert(msg);
          return;
        }
        var modalEl = document.getElementById("wb-all-batch-edit-modal");
        wbAllBatchEditModalHide(modalEl);
        var summary = (d && d.message) || "批量编辑已提交";
        loadDbPage(state.dbPage || 1, summary);
      })
      .catch(function (e) {
        if (btn) btn.disabled = false;
        if (e && e.message === "401") return;
        var msg = (e && e.message) || String(e);
        if (errEl) {
          errEl.textContent = msg;
          errEl.classList.remove("d-none");
        }
        showMsg("err", msg);
      });
  }

  function bindAllProductsBatchEditModalOnce() {
    if (document.body.dataset.wbAllBatchEditBound === "1") return;
    document.body.dataset.wbAllBatchEditBound = "1";
    var bac = document.getElementById("wb-all-be-apply-brand");
    if (bac) {
      bac.addEventListener("change", syncAllProductsBatchEditBrandPanelUi);
    }
    var bclr = document.getElementById("wb-all-be-brand-clear");
    var bset = document.getElementById("wb-all-be-brand-set");
    if (bclr) {
      bclr.addEventListener("change", function () {
        syncWbAllBeBrandModeExclusive("clear");
      });
    }
    if (bset) {
      bset.addEventListener("change", function () {
        syncWbAllBeBrandModeExclusive("set");
      });
    }
    var dmS = document.getElementById("wb-all-be-disc-mode-strike");
    var dmF = document.getElementById("wb-all-be-disc-mode-final");
    if (dmS) {
      dmS.addEventListener("change", function () {
        syncWbAllBeDiscModeExclusive("strike");
      });
    }
    if (dmF) {
      dmF.addEventListener("change", function () {
        syncWbAllBeDiscModeExclusive("final");
      });
    }
    var msku = document.getElementById("wb-all-be-merge-sku");
    if (msku) {
      msku.addEventListener("change", function () {
        if (msku.checked) {
          ["wb-all-be-percent", "wb-all-be-fixed", "wb-all-be-discount", "wb-all-be-final-cny"].forEach(function (id) {
            var el = document.getElementById(id);
            if (el) el.value = "";
          });
        }
        syncAllProductsBatchEditMergeExclusiveUi();
      });
    }
    var mel = document.getElementById("wb-all-batch-edit-modal");
    if (mel) {
      mel.querySelectorAll("[data-bs-dismiss='modal']").forEach(function (b) {
        b.addEventListener("click", function () {
          wbAllBatchEditModalHide(mel);
        });
      });
    }
  }

  /* 批量设置标签 modal 内部的提示条（避免被 modal 遮住看不到）。 */
  function showBatchTagMsg(kind, text) {
    var el = document.getElementById("wb-all-batch-tag-msg");
    if (!el) {
      showMsg(kind, text);
      return;
    }
    if (!text) {
      el.className = "alert py-2 px-3 small mb-0 mt-2 d-none";
      el.textContent = "";
      return;
    }
    var cls = kind === "ok" ? "alert-success" : "alert-danger";
    el.className = "alert py-2 px-3 small mb-0 mt-2 " + cls;
    el.textContent = text;
  }

  function openBatchSetTagsModal() {
    var sid = getSid();
    if (!sid) {
      showMsg("err", "请先在左侧栏选择店铺");
      return;
    }
    var nmIds = getCheckedNmIds();
    if (!nmIds.length) {
      showMsg("err", "请先勾选要设置标签的商品");
      return;
    }
    var tags = Array.isArray(state.sellerTagsList) ? state.sellerTagsList : [];
    if (!tags.length) {
      showMsg("err", "标签目录尚未加载。请稍候或刷新页面后再试。");
      return;
    }
    showBatchTagMsg("", "");
    var host = document.getElementById("wb-all-batch-tag-checkboxes");
    var cntEl = document.getElementById("wb-all-batch-tag-count");
    if (!host) return;
    if (cntEl) cntEl.textContent = String(nmIds.length);
    host.innerHTML = "";
    tags.forEach(function (t) {
      if (!t || t.id == null) return;
      var tid = parseInt(String(t.id), 10);
      if (isNaN(tid) || tid <= 0) return;
      var name = t.name != null ? String(t.name).trim() : "";
      if (!name) name = "id " + String(tid);
      var row = document.createElement("div");
      row.className = "form-check mb-1";
      var inp = document.createElement("input");
      inp.type = "checkbox";
      inp.className = "form-check-input";
      inp.id = "wb-all-batch-tg-" + String(tid);
      inp.value = String(tid);
      var lab = document.createElement("label");
      lab.className = "form-check-label";
      lab.setAttribute("for", inp.id);
      lab.textContent = name.length > 48 ? name.slice(0, 48) + "…" : name;
      row.appendChild(inp);
      row.appendChild(lab);
      host.appendChild(row);
    });
    var modalEl = document.getElementById("wb-all-batch-tag-modal");
    wbAllBatchTagModalShow(modalEl);
  }

  function applyBatchSetTags() {
    var sid = getSid();
    if (!sid) {
      showBatchTagMsg("err", "请先在左侧栏选择店铺");
      return;
    }
    var nmIds = getCheckedNmIds();
    if (!nmIds.length) {
      showBatchTagMsg("err", "没有已勾选的商品，请关闭弹窗后重新勾选");
      return;
    }
    var host = document.getElementById("wb-all-batch-tag-checkboxes");
    if (!host) return;
    var tagIds = [];
    host.querySelectorAll('input[type="checkbox"]:checked').forEach(function (cb) {
      var v = parseInt(String(cb.value), 10);
      if (!isNaN(v) && v > 0) tagIds.push(v);
    });
    tagIds = tagIds.filter(function (x, i, a) {
      return a.indexOf(x) === i;
    });
    if (!tagIds.length) {
      showBatchTagMsg("err", "请至少勾选一个要追加的标签");
      return;
    }
    /* 提交即关窗：校验通过后立刻关闭 modal 并提示"已提交，等待更新..."，响应异步处理。 */
    var modalEl = document.getElementById("wb-all-batch-tag-modal");
    wbAllBatchTagModalHide(modalEl);
    showMsg("ok", "已提交，等待更新…（" + nmIds.length + " 个商品，" + tagIds.length + " 个标签）");
    authFetch("/api/wb/all-products/tag-link", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ seller_sid: sid, nm_ids: nmIds, tag_ids: tagIds }),
    })
      .then(function (r) {
        if (r.status === 401) {
          redirectLogin();
          return Promise.reject(new Error("401"));
        }
        return r.text().then(function (txt) {
          if (!txt) {
            var hint =
              r.status === 404
                ? "后端路由未注册（请重启 WB 服务进程）"
                : "服务器返回空响应 (HTTP " + r.status + ")";
            return { ok: false, data: { error: hint } };
          }
          var data;
          try {
            data = JSON.parse(txt);
          } catch (e) {
            return {
              ok: false,
              data: { error: "响应非 JSON (HTTP " + r.status + "): " + txt.slice(0, 200) },
            };
          }
          return { ok: r.ok, data: data };
        });
      })
      .then(function (res) {
        var d = res.data || {};
        if (!res.ok) {
          showMsg("err", (d && d.error) || "批量设置标签失败");
          return;
        }
        var results = Array.isArray(d.results) ? d.results : [];
        var okn = 0;
        var failn = 0;
        var firstErr = "";
        var i;
        for (i = 0; i < results.length; i++) {
          var x = results[i];
          if (x && x.ok) okn++;
          else {
            failn++;
            if (!firstErr && x && x.error) firstErr = String(x.error);
          }
        }
        if (okn === 0 && failn > 0) {
          showMsg("err", firstErr || "全部商品处理失败");
          return;
        }
        var summ = "已对 " + okn + " 个商品追加标签";
        if (failn > 0) {
          summ += "；失败 " + failn + " 个" + (firstErr ? "（" + firstErr.slice(0, 120) + "）" : "");
        }
        showMsg(failn > 0 ? "err" : "ok", summ + "。正在刷新列表…");
        loadDbPage(state.dbPage, "");
      })
      .catch(function (e) {
        if (e && e.message === "401") return;
        showMsg("err", e.message || String(e));
      });
  }

  /* 清除已勾选商品上的全部标签：调用 /tag-clear 向 WB 发 tagsIDs=[] 权威清空，
     不依赖本地 raw_json.tags 快照（本地快照可能落后或缺失）。 */
  function clearBatchSetTags() {
    var sid = getSid();
    if (!sid) {
      showBatchTagMsg("err", "请先在左侧栏选择店铺");
      return;
    }
    var nmIds = getCheckedNmIds();
    if (!nmIds.length) {
      showBatchTagMsg("err", "没有已勾选的商品，请关闭弹窗后重新勾选");
      return;
    }
    if (!window.confirm("将移除 " + nmIds.length + " 个商品上的全部 WB 标签，确认继续？")) {
      return;
    }
    /* 提交即关窗：确认后立刻关闭 modal 并提示"已提交，等待更新..."，响应异步处理。 */
    var modalEl = document.getElementById("wb-all-batch-tag-modal");
    wbAllBatchTagModalHide(modalEl);
    showMsg("ok", "已提交清除，等待更新…（" + nmIds.length + " 个商品）");
    authFetch("/api/wb/all-products/tag-clear", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ seller_sid: sid, nm_ids: nmIds }),
    })
      .then(function (r) {
        if (r.status === 401) {
          redirectLogin();
          return Promise.reject(new Error("401"));
        }
        return r.text().then(function (txt) {
          if (!txt) {
            var hint =
              r.status === 404
                ? "后端路由 /api/wb/all-products/tag-clear 未注册（请重启 WB 服务进程）"
                : "服务器返回空响应 (HTTP " + r.status + ")";
            return { ok: false, data: { error: hint } };
          }
          var data;
          try {
            data = JSON.parse(txt);
          } catch (e) {
            return {
              ok: false,
              data: { error: "响应非 JSON (HTTP " + r.status + "): " + txt.slice(0, 200) },
            };
          }
          return { ok: r.ok, data: data };
        });
      })
      .then(function (res) {
        var d = res.data || {};
        if (!res.ok) {
          showMsg("err", (d && d.error) || "批量清除标签失败");
          return;
        }
        var results = Array.isArray(d.results) ? d.results : [];
        var okn = 0;
        var failn = 0;
        var firstErr = "";
        for (var i = 0; i < results.length; i++) {
          var x = results[i];
          if (x && x.ok) okn++;
          else {
            failn++;
            if (!firstErr && x && x.error) firstErr = String(x.error);
          }
        }
        if (okn === 0 && failn > 0) {
          showMsg("err", firstErr || "全部商品处理失败");
          return;
        }
        var summ = "已清除 " + okn + " 个商品的全部标签";
        if (failn > 0) {
          summ += "；失败 " + failn + " 个" + (firstErr ? "（" + firstErr.slice(0, 120) + "）" : "");
        }
        showMsg(failn > 0 ? "err" : "ok", summ + "。正在刷新列表…");
        loadDbPage(state.dbPage, "");
      })
      .catch(function (e) {
        if (e && e.message === "401") return;
        showMsg("err", e.message || String(e));
      });
  }

  /** 数据库列表：按卖家仓 ID 筛选，或 0 库存（zero_stock=1，与 warehouse_id 互斥） */
  function getWarehouseFilterQuery() {
    var sel = document.getElementById("wb-all-wh-filter");
    var v = sel && sel.value != null ? String(sel.value).trim() : "";
    if (v === "__zero_stock__") return "&zero_stock=1";
    if (!v || !/^\d+$/.test(v)) return "";
    return "&warehouse_id=" + encodeURIComponent(v);
  }

  /** 本地库列表：按 WB 标签 id 筛选（raw_json.tags） */
  function getTagFilterQuery() {
    var sel = document.getElementById("wb-all-tag-filter");
    var v = sel && sel.value != null ? String(sel.value).trim() : "";
    if (!v || !/^\d+$/.test(v)) return "";
    return "&tag_id=" + encodeURIComponent(v);
  }

  /** 与数据分析「区间」一致：time_field + time_from / time_to（至少填一侧才生效） */
  function getTimeFilterQuery() {
    var fromEl = document.getElementById("wb-all-time-from");
    var toEl = document.getElementById("wb-all-time-to");
    var upd = document.getElementById("wb-all-time-update");
    var from = fromEl && fromEl.value ? String(fromEl.value).trim() : "";
    var to = toEl && toEl.value ? String(toEl.value).trim() : "";
    if (!from && !to) return "";
    var mode = upd && upd.checked ? "update" : "publish";
    var q = "&time_field=" + encodeURIComponent(mode);
    if (from) q += "&time_from=" + encodeURIComponent(from);
    if (to) q += "&time_to=" + encodeURIComponent(to);
    return q;
  }

  /** 与上方时间筛选单选一致：publish / update */
  function getActiveTimeSortField() {
    var upd = document.getElementById("wb-all-time-update");
    return upd && upd.checked ? "update" : "publish";
  }

  /** 与 /api/wb/all-products/db 一致：sort_time + sort_time_field（与 sort_price 互斥，服务端以 sort_time 为准） */
  function getTimeSortQuery() {
    if (state.sortTime === "asc" || state.sortTime === "desc") {
      var f = getActiveTimeSortField();
      return (
        "&sort_time=" +
        encodeURIComponent(state.sortTime) +
        "&sort_time_field=" +
        encodeURIComponent(f)
      );
    }
    return "";
  }

  /** 与 /api/wb/all-products/db 一致：sort_price=asc|desc */
  function getPriceSortQuery() {
    if (state.sortTime === "asc" || state.sortTime === "desc") return "";
    if (state.sortPrice === "asc") return "&sort_price=asc";
    if (state.sortPrice === "desc") return "&sort_price=desc";
    return "";
  }

  function updateTimeSortHeaderUi() {
    var icon = document.getElementById("wb-all-sort-time-icon");
    var btn = document.getElementById("wb-all-sort-time");
    var fieldLabel = getActiveTimeSortField() === "update" ? "更新时间" : "发布时间";
    if (icon) {
      icon.className = "fa";
      if (state.sortTime === "asc") {
        icon.classList.add("fa-sort-asc", "text-primary");
      } else if (state.sortTime === "desc") {
        icon.classList.add("fa-sort-desc", "text-primary");
      } else {
        icon.classList.add("fa-sort", "text-muted");
      }
    }
    if (btn) {
      if (state.sortTime === "asc") {
        btn.title =
          "当前：按" +
          fieldLabel +
          "从早到晚（全库排序后分页）。点击改为从晚到早";
      } else if (state.sortTime === "desc") {
        btn.title = "当前：按" + fieldLabel + "从晚到早。点击恢复默认（按同步时间）";
      } else {
        btn.title =
          "按" +
          fieldLabel +
          "排序（与上方单选一致，全库）。点击：早→晚→晚→早→恢复默认";
      }
    }
  }

  function updatePriceSortHeaderUi() {
    var icon = document.getElementById("wb-all-sort-price-icon");
    var btn = document.getElementById("wb-all-sort-price");
    if (icon) {
      icon.className = "fa";
      if (state.sortPrice === "asc") {
        icon.classList.add("fa-sort-asc", "text-primary");
      } else if (state.sortPrice === "desc") {
        icon.classList.add("fa-sort-desc", "text-primary");
      } else {
        icon.classList.add("fa-sort", "text-muted");
      }
    }
    if (btn) {
      btn.title =
        state.sortPrice === "asc"
          ? "当前：价格从低到高（全库排序后分页）。点击改为从高到低"
          : state.sortPrice === "desc"
            ? "当前：价格从高到低。点击恢复默认（按同步时间）"
            : "按本地库折后价快照排序（全库）。点击：低价→高价→高价→低价→恢复默认";
    }
    updateTimeSortHeaderUi();
  }

  function getWarehouseFilterId() {
    var sel = document.getElementById("wb-all-wh-filter");
    var v = sel && sel.value != null ? String(sel.value).trim() : "";
    if (v && /^\d+$/.test(v)) return v;
    return "";
  }

  function rowWhDisplayText(row) {
    var wh = "";
    if (row.stock_warehouses_text != null && String(row.stock_warehouses_text).trim() !== "") {
      wh = String(row.stock_warehouses_text).trim();
    } else if (row.warehouses_text != null && String(row.warehouses_text).trim() !== "") {
      wh = String(row.warehouses_text).trim();
    } else if (Array.isArray(row.warehouses) && row.warehouses.length) {
      wh = row.warehouses
        .map(function (x) {
          return String(x);
        })
        .join("; ");
    }
    return wh;
  }

  /** 库存展示行「仓名 数量」：取分号前第一条，数量取最后一个空格后纯数字 */
  function parseFirstWhLine(display) {
    var t = String(display || "").trim();
    if (!t) return { name: "", qty: "" };
    var first = t.split(";")[0].trim();
    var lastSpace = first.lastIndexOf(" ");
    if (lastSpace <= 0) return { name: first, qty: "" };
    var namePart = first.slice(0, lastSpace).trim();
    var qtyPart = first.slice(lastSpace + 1).trim();
    if (/^\d+$/.test(qtyPart)) return { name: namePart, qty: qtyPart };
    return { name: first, qty: "" };
  }

  function whLineSeed(row, whText) {
    var parsed = parseFirstWhLine(whText);
    var wid = "";
    var filterId = getWarehouseFilterId();
    if (filterId) {
      wid = filterId;
    } else {
      var list = state.shopWarehousesList || [];
      var n = parsed.name;
      var i;
      for (i = 0; i < list.length; i++) {
        if (String(list[i].name) === String(n)) {
          wid = String(list[i].id);
          break;
        }
      }
      if (!wid && n) {
        for (i = 0; i < list.length; i++) {
          var wn = String(list[i].name);
          if (wn.indexOf(n) >= 0 || n.indexOf(wn) >= 0) {
            wid = String(list[i].id);
            break;
          }
        }
      }
    }
    return { wid: wid, qty: parsed.qty };
  }

  function ensureShopWarehousesLoaded() {
    var sid = getSid();
    if (!sid || !state.items.length) return;
    var need = state.items.some(function (row) {
      var sku = row.sku != null ? String(row.sku).trim() : "";
      var ch = row.chrt_id != null && row.chrt_id !== "" ? parseInt(String(row.chrt_id), 10) : NaN;
      return !!(sku || (!isNaN(ch) && ch >= 1));
    });
    if (!need) return;
    if (state.shopWarehousesList !== null || state.shopWarehousesLoading) return;
    state.shopWarehousesLoading = true;
    authFetch("/api/user/shops/warehouses?seller_sid=" + encodeURIComponent(sid), {})
      .then(function (r) {
        if (r.status === 401) {
          redirectLogin();
          return Promise.reject(new Error("401"));
        }
        return r.json();
      })
      .then(function (data) {
        state.shopWarehousesLoading = false;
        if (data && data.ok && Array.isArray(data.warehouses)) {
          state.shopWarehousesList = data.warehouses.map(function (w) {
            return {
              id: w.id,
              name: w.name != null ? String(w.name).trim() : "未命名仓库",
            };
          });
        } else {
          state.shopWarehousesList = [];
        }
        renderTable();
      })
      .catch(function (e) {
        state.shopWarehousesLoading = false;
        if (e && e.message === "401") return;
        state.shopWarehousesList = [];
        renderTable();
      });
  }

  /** 与 buildWarehouseCell 一致：本行是否在仓库列展示下拉+数量+保存（否则保存只在价格列） */
  function rowCanShowWarehouseInlineSave(row) {
    var chrtForWh = row.chrt_id != null && row.chrt_id !== "" ? parseInt(String(row.chrt_id), 10) : NaN;
    var sku = row.sku != null ? String(row.sku).trim() : "";
    if (!(sku || (!isNaN(chrtForWh) && chrtForWh >= 1))) return false;
    var hasStockSnap =
      row.stock_warehouses_text != null && String(row.stock_warehouses_text).trim() !== "";
    if (state.dbWhLoading && !hasStockSnap) return false;
    if (state.shopWarehousesLoading || state.shopWarehousesList === null) return false;
    if (!state.shopWarehousesList.length) return false;
    return true;
  }

  function buildWarehouseCell(row, idx) {
    var wh = rowWhDisplayText(row);
    var chrtForWh = row.chrt_id != null && row.chrt_id !== "" ? parseInt(String(row.chrt_id), 10) : NaN;
    var sku = row.sku != null ? String(row.sku).trim() : "";
    var canSetWhDb = !!(sku || (!isNaN(chrtForWh) && chrtForWh >= 1));
    var hasStockSnap =
      row.stock_warehouses_text != null && String(row.stock_warehouses_text).trim() !== "";
    if (state.dbWhLoading && !hasStockSnap) {
      return '<span class="text-muted small">加载中…</span>';
    }
    if (!canSetWhDb) {
      if (wh) return '<div class="small">' + esc(wh) + "</div>";
      return "—";
    }
    if (state.shopWarehousesLoading || state.shopWarehousesList === null) {
      return (
        (wh ? '<div class="small text-muted mb-1">' + esc(wh) + "</div>" : "") +
        '<span class="text-muted small">加载仓库列表…</span>'
      );
    }
    if (!state.shopWarehousesList.length) {
      return (
        (wh ? '<div class="small mb-1">' + esc(wh) + "</div>" : "") +
        '<span class="small text-danger">无卖家仓缓存，请在他处同步卖家仓后刷新本页。</span>'
      );
    }
    var seed = whLineSeed(row, wh);
    var opts =
      '<option value="">' +
      esc("请选择仓库") +
      "</option>" +
      state.shopWarehousesList
        .map(function (w) {
          var sel = String(seed.wid) === String(w.id) ? " selected" : "";
          return '<option value="' + esc(String(w.id)) + '"' + sel + ">" + esc(w.name) + "</option>";
        })
        .join("");
    var qtyVal = seed.qty !== "" ? seed.qty : "0";
    var multiHint = "";
    if (wh && String(wh).indexOf(";") >= 0) {
      multiHint =
        '<div class="small text-muted mb-1" title="多仓汇总展示；保存仅针对下方所选仓">' +
        esc(wh) +
        "</div>";
    }
    return (
      multiHint +
      '<div class="wb-all-wh-inline d-flex flex-column gap-1 align-items-start">' +
      '<select class="form-select form-select-sm wb-all-wh-inline-select" style="width:9.5rem;max-width:9.5rem" data-idx="' +
      idx +
      '" title="卖家仓">' +
      opts +
      "</select>" +
      '<div class="d-flex align-items-center gap-1 flex-wrap wb-all-wh-inline-qty-row">' +
      '<span class="small text-muted text-nowrap">库存:</span>' +
      '<input type="number" class="form-control form-control-sm wb-all-wh-inline-amt" style="width:4rem;max-width:4rem" min="0" step="1" data-idx="' +
      idx +
      '" value="' +
      esc(qtyVal) +
      '" title="库存数量" />' +
      "</div>" +
      '<button type="button" class="btn btn-sm btn-outline-primary py-0 px-1 wb-all-row-inline-save" data-idx="' +
      idx +
      '">保存</button>' +
      "</div>"
    );
  }

  function rowBaselineDiscount(row) {
    if (!row) return 0;
    var disc = row.price_api_discount_pct != null ? parseInt(String(row.price_api_discount_pct), 10) : NaN;
    if (isFinite(disc) && !isNaN(disc)) return disc;
    var f = num2(row.price_api_final_cny);
    var b = num2(row.price_api_basic_cny);
    var c = calcDiscountPct(b, f);
    return c != null && isFinite(c) ? c : 0;
  }

  function rowNeedsPriceSave(idx) {
    var row = state.items[idx];
    if (!row || row.nm_id == null || row.nm_id === "") return false;
    var wrap = document.querySelector('.wb-all-price-cell[data-idx="' + idx + '"]');
    if (!wrap) return false;
    var inp = wrap.querySelector(".wb-all-price-inline-cny");
    var discInp = wrap.querySelector(".wb-all-price-inline-disc");
    var raw = inp ? String(inp.value || "").trim().replace(",", ".") : "";
    var v = parseFloat(raw);
    if (!isFinite(v) || v <= 0) return false;
    var finalCny = row.price_api_final_cny != null ? num2(row.price_api_final_cny) : NaN;
    var fallback = row.list_price_cny_main != null ? num2(row.list_price_cny_main) : NaN;
    var baselineCny = isFinite(finalCny) && finalCny > 0 ? finalCny : fallback;
    var cnyDirty = !isFinite(baselineCny) || Math.round(v * 100) !== Math.round(baselineCny * 100);
    /* 折后价有变即需提交；折扣框解析失败时不再拦死整行（否则仅改价也会「没有改动」） */
    if (cnyDirty) return true;
    var dRaw = discInp ? String(discInp.value || "").trim() : "";
    var baseDisc = rowBaselineDiscount(row);
    var domDisc = dRaw === "" ? baseDisc : parseInt(dRaw, 10);
    if (dRaw !== "" && (!isFinite(domDisc) || isNaN(domDisc))) return false;
    if (dRaw === "") domDisc = baseDisc;
    var discDirty = (parseInt(String(baseDisc), 10) || 0) !== (parseInt(String(domDisc), 10) || 0);
    return discDirty;
  }

  function rowNeedsStockSave(idx) {
    var row = state.items[idx];
    if (!row) return false;
    var sku = row.sku != null ? String(row.sku).trim() : "";
    var chrtRaw = row.chrt_id;
    var chrt = chrtRaw != null && chrtRaw !== "" ? parseInt(String(chrtRaw), 10) : NaN;
    if (!sku && (isNaN(chrt) || chrt < 1)) return false;
    var sel = document.querySelector('.wb-all-wh-inline-select[data-idx="' + idx + '"]');
    var inp = document.querySelector('.wb-all-wh-inline-amt[data-idx="' + idx + '"]');
    if (!sel || !inp) return false;
    var wid = String(sel.value || "").trim();
    if (!wid) return false;
    var amt = parseInt(String(inp.value || "").trim(), 10);
    if (isNaN(amt) || amt < 0) return false;
    var wh = rowWhDisplayText(row);
    var seed = whLineSeed(row, wh);
    var widBase = String(seed.wid || "");
    var qtyBase = String(seed.qty !== "" ? seed.qty : "0");
    return String(wid) !== widBase || String(amt) !== qtyBase;
  }

  function _priceInlineSubmitPromise(idx) {
    var row = state.items[idx];
    if (!row) return Promise.reject(new Error("行数据已失效"));
    var sid = getSid();
    if (!sid) return Promise.reject(new Error("请先在左侧栏选择店铺"));
    var nm = row.nm_id;
    if (nm == null || nm === "") return Promise.reject(new Error("该行缺少 nm_id，无法改价"));
    var wrap = document.querySelector('.wb-all-price-cell[data-idx="' + idx + '"]');
    if (!wrap) return Promise.reject(new Error("找不到价格编辑区"));
    var inp = wrap.querySelector(".wb-all-price-inline-cny");
    var discInp = wrap.querySelector(".wb-all-price-inline-disc");
    var raw = inp ? String(inp.value || "").trim().replace(",", ".") : "";
    var v = parseFloat(raw);
    if (!isFinite(v) || v <= 0) return Promise.reject(new Error("请输入大于 0 的人民币金额"));
    var dRaw = discInp ? String(discInp.value || "").trim() : "";
    var baseDisc = rowBaselineDiscount(row);
    var domDisc;
    if (dRaw === "") {
      domDisc = baseDisc;
    } else {
      domDisc = parseInt(dRaw, 10);
      if (!isFinite(domDisc) || isNaN(domDisc) || domDisc < 0 || domDisc > 99) {
        return Promise.reject(new Error("折扣须为 0–99 的整数"));
      }
    }
    var payload = {
      seller_sid: sid,
      nm_id: parseInt(String(nm), 10),
      price_cny: v,
      discount_pct: domDisc,
    };
    return authFetch("/api/wb/all-products/inline-price", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    })
      .then(function (r) {
        if (r.status === 401) {
          redirectLogin();
          return Promise.reject(new Error("401"));
        }
        return r.text().then(function (text) {
          var data = null;
          try {
            data = text ? JSON.parse(text) : null;
          } catch (e) {
            data = {
              ok: false,
              error:
                (text && String(text).slice(0, 200)) ||
                "服务器返回非 JSON（请确认已重启本机 api 并访问与端口一致的地址）",
            };
          }
          return { ok: r.ok, data: data };
        });
      })
      .then(function (res) {
        if (!res.ok || !res.data || !res.data.ok) {
          return Promise.reject(new Error((res.data && res.data.error) || "价格提交失败"));
        }
        var d = res.data;
        if (d.list_price_cny_main != null && isFinite(Number(d.list_price_cny_main))) {
          row.list_price_cny_main = Number(d.list_price_cny_main);
        }
        if (d.price_api_final_cny != null && isFinite(Number(d.price_api_final_cny))) {
          row.price_api_final_cny = Number(d.price_api_final_cny);
        }
        if (d.price_api_basic_cny != null && isFinite(Number(d.price_api_basic_cny))) {
          row.price_api_basic_cny = Number(d.price_api_basic_cny);
        }
        if (d.price_api_discount_pct != null && d.price_api_discount_pct !== "") {
          var dp = parseInt(String(d.price_api_discount_pct), 10);
          if (!isNaN(dp)) row.price_api_discount_pct = dp;
        }
        var t = new Date().toISOString().slice(0, 19).replace("T", " ");
        row.price_synced_at = t;
      });
  }

  function _warehouseStockSubmitPromise(idx) {
    var row = state.items[idx];
    if (!row) return Promise.reject(new Error("行数据已失效"));
    var sid = getSid();
    if (!sid) return Promise.reject(new Error("请先在左侧栏选择店铺"));
    var sku = row.sku != null ? String(row.sku).trim() : "";
    var chrtRaw = row.chrt_id;
    var chrt = chrtRaw != null && chrtRaw !== "" ? parseInt(String(chrtRaw), 10) : NaN;
    if (!sku && (isNaN(chrt) || chrt < 1)) {
      return Promise.reject(new Error("该行缺少条码与 chrtID，无法写入库存"));
    }
    var sel = document.querySelector('.wb-all-wh-inline-select[data-idx="' + idx + '"]');
    var inp = document.querySelector('.wb-all-wh-inline-amt[data-idx="' + idx + '"]');
    var wid = sel ? String(sel.value || "").trim() : "";
    var amt = inp ? parseInt(String(inp.value || "").trim(), 10) : NaN;
    if (!wid) return Promise.reject(new Error("请先选择卖家仓库"));
    if (isNaN(amt) || amt < 0) return Promise.reject(new Error("数量须为大于等于 0 的整数"));
    var line = { amount: amt };
    if (!isNaN(chrt) && chrt >= 1) line.chrtId = chrt;
    else if (sku) line.sku = sku;
    else return Promise.reject(new Error("缺少条码与 chrtID"));
    var stockPayload = {
      seller_sid: sid,
      warehouse_id: parseInt(wid, 10),
      stocks: [line],
    };
    var nmid = row.nm_id != null ? parseInt(String(row.nm_id), 10) : NaN;
    if (!isNaN(nmid) && nmid > 0) stockPayload.nm_id = nmid;
    return authFetch("/api/wb/stock-mgmt/update-stocks", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(stockPayload),
    })
      .then(function (r) {
        if (r.status === 401) {
          redirectLogin();
          return Promise.reject(new Error("401"));
        }
        return r.json().then(function (data) {
          return { ok: r.ok, data: data };
        });
      })
      .then(function (res) {
        if (!res.ok || !res.data || !res.data.ok) {
          return Promise.reject(new Error((res.data && res.data.error) || "库存提交失败"));
        }
        var d = res.data;
        var t = d.stock_warehouses_text != null ? String(d.stock_warehouses_text).trim() : "";
        return { stock_warehouses_text: t || null };
      });
  }

  function submitInlineRowSave(idx, btnEl) {
    var needP = rowNeedsPriceSave(idx);
    var needS = rowNeedsStockSave(idx);
    if (!needP && !needS) {
      showMsg("ok", "没有改动需要保存");
      return;
    }
    var btn = btnEl || null;
    if (btn) btn.disabled = true;
    var chain = Promise.resolve(null);
    if (needP) {
      chain = chain.then(function () {
        return _priceInlineSubmitPromise(idx);
      });
    }
    if (needS) {
      chain = chain.then(function () {
        return _warehouseStockSubmitPromise(idx);
      });
    }
    chain
      .then(function (stockMeta) {
        var row = state.items[idx];
        var parts = [];
        if (needP) parts.push("价格");
        if (needS) parts.push("库存");
        var needFullReload = false;
        if (needS) {
          if (!row) {
            needFullReload = true;
          } else {
            var st =
              stockMeta && stockMeta.stock_warehouses_text
                ? String(stockMeta.stock_warehouses_text).trim()
                : "";
            if (st) {
              row.stock_warehouses_text = st;
            } else {
              needFullReload = true;
            }
          }
        }
        if (needFullReload) {
          showMsg("ok", "已保存" + parts.join("与") + "，正在刷新本页…");
          loadDbPage(state.dbPage);
          return;
        }
        showMsg("ok", "已保存" + parts.join("与") + "。");
        renderTable();
      })
      .catch(function (e) {
        if (e && e.message === "401") return;
        showMsg("err", (e && e.message) || String(e));
      })
      .then(function () {
        if (btn) btn.disabled = false;
      });
  }

  function loadWhFilterOptions() {
    var sid = getSid();
    var hid = document.getElementById("wb-all-wh-filter");
    var btn = document.getElementById("wb-all-wh-filter-btn");
    var menu = document.getElementById("wb-all-wh-filter-menu");
    if (!hid || !btn || !menu) return;
    var prev = hid.value != null ? String(hid.value).trim() : "";
    function menuResetAll() {
      menu.innerHTML = "";
      wbAllAppendSimpleMenuOption(menu, "", "全部", 40);
      wbAllAppendSimpleMenuOption(menu, "__zero_stock__", "0库存", 40);
    }
    menuResetAll();
    hid.value = "";
    btn.disabled = !sid;
    wbAllSyncToolbarSimpleSelectBtn(hid, btn);
    if (!sid) return;
    authFetch("/api/user/shops/warehouses?seller_sid=" + encodeURIComponent(sid), {})
      .then(function (r) {
        if (r.status === 401) {
          redirectLogin();
          return Promise.reject(new Error("401"));
        }
        return r.json();
      })
      .then(function (data) {
        menuResetAll();
        if (!data || !data.ok) {
          wbAllSyncToolbarSimpleSelectBtn(hid, btn);
          return;
        }
        var arr = Array.isArray(data.warehouses) ? data.warehouses : [];
        arr.forEach(function (w) {
          if (!w || w.id == null) return;
          var rawName = w.name != null ? String(w.name).trim() : "";
          var nm = rawName || "未命名仓库";
          wbAllAppendSimpleMenuOption(menu, String(w.id), nm, 40);
        });
        if (prev) {
          var ok = false;
          menu.querySelectorAll("button.wb-simple-option").forEach(function (ob) {
            if (String(ob.getAttribute("data-value") || "") === prev) ok = true;
          });
          if (ok) hid.value = prev;
        }
        wbAllSyncToolbarSimpleSelectBtn(hid, btn);
      })
      .catch(function (e) {
        if (e && e.message === "401") return;
        menuResetAll();
        hid.value = "";
        wbAllSyncToolbarSimpleSelectBtn(hid, btn);
      });
  }

  function resetPagination() {
    state.items = [];
    state.loaded = false;
    state.dbPage = 1;
    state.dbTotal = 0;
    state.cnyRubRate = null;
  }

  function getDbPageSize() {
    var sel = document.getElementById("wb-all-page-size");
    var v = sel ? parseInt(sel.value, 10) : 20;
    if ([20, 50, 100, 300, 500].indexOf(v) < 0) v = 20;
    return v;
  }

  function updatePager() {
    var firstBtn = document.getElementById("wb-all-first");
    var prevBtn = document.getElementById("wb-all-prev");
    var nextBtn = document.getElementById("wb-all-next");
    var info = document.getElementById("wb-all-page-info");
    var dis = state.loading || !getSid();

    if (info) {
      if (!state.loaded) {
        info.textContent = "尚未加载列表";
      } else {
        var tp = Math.max(1, Math.ceil(state.dbTotal / (state.dbPageSize || 20)));
        var hasNext = state.dbPage * state.dbPageSize < state.dbTotal;
        var mergeNote =
          state.frontendMergeImt && state.items.length
            ? " · 合并视图 " +
              allProductsItemsForDisplay().length +
              " 行（本页 " +
              state.items.length +
              " 条 SKU）"
            : "";
        info.textContent =
          state.dbPage +
          " / " +
          tp +
          " 页 · 共 " +
          state.dbTotal +
          " 条" +
          (hasNext ? "" : " · 已到末页") +
          mergeNote;
      }
    }

    if (state.loaded) {
      if (firstBtn) firstBtn.disabled = dis || state.dbPage <= 1;
      if (prevBtn) prevBtn.disabled = dis || state.dbPage <= 1;
      if (nextBtn) nextBtn.disabled = dis || state.dbPage * state.dbPageSize >= state.dbTotal;
    } else {
      if (firstBtn) firstBtn.disabled = true;
      if (prevBtn) prevBtn.disabled = true;
      if (nextBtn) nextBtn.disabled = true;
    }
  }

  /** 仅同步表头价格/时间排序按钮 disabled，不改 state.loading */
  function syncAllProductsSortHeaderDisabled() {
    var dis = !getSid() || state.loading;
    var sortPriceBtn = document.getElementById("wb-all-sort-price");
    var sortTimeBtn = document.getElementById("wb-all-sort-time");
    if (sortPriceBtn) sortPriceBtn.disabled = dis;
    if (sortTimeBtn) sortTimeBtn.disabled = dis;
  }

  function setLoading(on) {
    state.loading = !!on;
    updatePager();
    var syncBtn = document.getElementById("wb-all-sync");
    if (syncBtn) syncBtn.disabled = !getSid() || state.loading;
    var stockSyncBtn = document.getElementById("wb-all-stock-sync");
    if (stockSyncBtn) stockSyncBtn.disabled = !getSid() || state.loading;
    var priceSyncBtn = document.getElementById("wb-all-price-sync");
    if (priceSyncBtn) priceSyncBtn.disabled = !getSid() || state.loading;
    var syncAllBtn = document.getElementById("wb-all-sync-all");
    if (syncAllBtn) syncAllBtn.disabled = !getSid() || state.loading;
    var delBtn = document.getElementById("wb-all-delete");
    if (delBtn) delBtn.disabled = !getSid() || state.loading;
    var batchTagBtn = document.getElementById("wb-all-batch-tags");
    if (batchTagBtn) batchTagBtn.disabled = !getSid() || state.loading;
    var batchEditBtn = document.getElementById("wb-all-batch-edit");
    if (batchEditBtn) batchEditBtn.disabled = !getSid() || state.loading;
    syncAllProductsSortHeaderDisabled();
    syncTagToolbarEnabled();
    syncAllProductsFrontendMergeBtn();
  }

  function fetchDbWarehousesForPage(loadSeq, sid, page1, ps, listSearchQ, baseLineForMsg) {
    if (loadSeq !== state.dbLoadSeq) return;
    var needLive = state.items.some(function (it) {
      return (
        !it ||
        it.stock_warehouses_text == null ||
        String(it.stock_warehouses_text).trim() === ""
      );
    });
    if (!needLive) {
      if (baseLineForMsg) {
        showMsg("ok", baseLineForMsg + "\n仓库列：已使用「同步仓库库存」写入的快照，未再请求 Marketplace。");
      }
      fetchDbPricesForPage(loadSeq, sid, page1, ps, listSearchQ, baseLineForMsg);
      return;
    }
    state.dbWhLoading = true;
    renderTable();
    var url =
      "/api/wb/all-products/db/warehouses?seller_sid=" +
      encodeURIComponent(sid) +
      "&page=" +
      String(page1) +
      "&page_size=" +
      String(ps);
    if (listSearchQ && String(listSearchQ).trim() !== "") {
      url += "&search=" + encodeURIComponent(String(listSearchQ).trim());
    }
    if (wbAllCat) url = wbAllCat.appendSubjectIdsToUrl(url);
    url += getWarehouseFilterQuery();
    url += getTagFilterQuery();
    url += getTimeFilterQuery();
    url += getPriceSortQuery();
    url += getTimeSortQuery();
    authFetch(url, {})
      .then(function (r) {
        if (r.status === 401) {
          redirectLogin();
          return Promise.reject(new Error("401"));
        }
        return r.json();
      })
      .then(function (data) {
        if (loadSeq !== state.dbLoadSeq) return;
        state.dbWhLoading = false;
        if (!data || !data.ok) {
          renderTable();
          if (baseLineForMsg) {
            showMsg(
              "ok",
              baseLineForMsg + "\n仓库列：" + ((data && data.error) || "加载失败")
            );
          }
          fetchDbPricesForPage(loadSeq, sid, page1, ps, listSearchQ, baseLineForMsg);
          return;
        }
        var rows = Array.isArray(data.rows) ? data.rows : [];
        for (var i = 0; i < rows.length && i < state.items.length; i++) {
          var r = rows[i];
          var it = state.items[i];
          if (!it || !r) continue;
          if (r.nm_id != null && it.nm_id != null && String(r.nm_id) !== String(it.nm_id)) continue;
          if (
            it.stock_warehouses_text != null &&
            String(it.stock_warehouses_text).trim() !== ""
          ) {
            continue;
          }
          it.warehouses_text = r.warehouses_text != null ? String(r.warehouses_text) : "";
          it.warehouses = Array.isArray(r.warehouses) ? r.warehouses : [];
          if (r.chrt_id != null && r.chrt_id !== "") it.chrt_id = r.chrt_id;
        }
        renderTable();
        if (baseLineForMsg) {
          var tail = data.hint ? "\n" + String(data.hint) : "";
          showMsg("ok", baseLineForMsg + tail);
        }
        fetchDbPricesForPage(loadSeq, sid, page1, ps, listSearchQ, baseLineForMsg);
      })
      .catch(function (e) {
        if (loadSeq !== state.dbLoadSeq) return;
        if (e && e.message === "401") return;
        state.dbWhLoading = false;
        renderTable();
        if (baseLineForMsg) {
          showMsg("ok", baseLineForMsg + "\n仓库列：" + (e.message || String(e)));
        }
        fetchDbPricesForPage(loadSeq, sid, page1, ps, listSearchQ, baseLineForMsg);
      });
  }

  /** 已有价格快照（全量/本页写入 price_synced_at），不再请求 Prices API */
  function itemHasPriceSyncedAt(row) {
    var t = row && row.price_synced_at != null ? String(row.price_synced_at).trim() : "";
    return t !== "";
  }

  function fetchDbPricesForPage(loadSeq, sid, page1, ps, listSearchQ, baseLineForMsg) {
    if (loadSeq !== state.dbLoadSeq) return;
    var needApi = state.items.some(function (it) {
      return !itemHasPriceSyncedAt(it);
    });
    if (!needApi) {
      if (baseLineForMsg) {
        var el0 = document.getElementById("wb-all-msg");
        var prev0 = el0 && el0.textContent ? el0.textContent.trim() : "";
        showMsg(
          "ok",
          (prev0 || baseLineForMsg) + "\n价格列：均已从本地「价格快照」读取，未再请求「Цены и скидки」。"
        );
      }
      return;
    }
    state.dbPriceLoading = true;
    renderTable();
    var url =
      "/api/wb/all-products/db/prices?seller_sid=" +
      encodeURIComponent(sid) +
      "&page=" +
      String(page1) +
      "&page_size=" +
      String(ps);
    if (listSearchQ && String(listSearchQ).trim() !== "") {
      url += "&search=" + encodeURIComponent(String(listSearchQ).trim());
    }
    if (wbAllCat) url = wbAllCat.appendSubjectIdsToUrl(url);
    url += getWarehouseFilterQuery();
    url += getTagFilterQuery();
    url += getTimeFilterQuery();
    url += getPriceSortQuery();
    url += getTimeSortQuery();
    authFetch(url, {})
      .then(function (r) {
        if (r.status === 401) {
          redirectLogin();
          return Promise.reject(new Error("401"));
        }
        return r.json();
      })
      .then(function (data) {
        if (loadSeq !== state.dbLoadSeq) return;
        state.dbPriceLoading = false;
        if (!data || !data.ok) {
          renderTable();
          if (baseLineForMsg) {
            var elE = document.getElementById("wb-all-msg");
            var prevE = elE && elE.textContent ? elE.textContent.trim() : "";
            showMsg(
              "ok",
              prevE + "\n价格列：" + ((data && data.error) || "加载失败")
            );
          }
          return;
        }
        if (data.cny_rub_rate != null && isFinite(Number(data.cny_rub_rate)) && Number(data.cny_rub_rate) > 0) {
          state.cnyRubRate = Number(data.cny_rub_rate);
        }
        var rows = Array.isArray(data.rows) ? data.rows : [];
        for (var i = 0; i < rows.length && i < state.items.length; i++) {
          var pr = rows[i];
          var it = state.items[i];
          if (!it || !pr) continue;
          if (pr.nm_id != null && it.nm_id != null && String(pr.nm_id) !== String(it.nm_id)) continue;
          if (itemHasPriceSyncedAt(it)) continue;
          if (pr.list_price_cny_main != null && isFinite(Number(pr.list_price_cny_main))) {
            it.list_price_cny_main = Number(pr.list_price_cny_main);
          }
          if (pr.price_api_final_cny != null && isFinite(Number(pr.price_api_final_cny))) {
            it.price_api_final_cny = Number(pr.price_api_final_cny);
          }
          if (pr.price_api_basic_cny != null && isFinite(Number(pr.price_api_basic_cny))) {
            it.price_api_basic_cny = Number(pr.price_api_basic_cny);
          }
          if (pr.price_api_discount_pct != null && pr.price_api_discount_pct !== "") {
            var dp = parseInt(String(pr.price_api_discount_pct), 10);
            if (!isNaN(dp)) it.price_api_discount_pct = dp;
          }
          it.price_synced_at = "本页已写入";
        }
        renderTable();
        if (baseLineForMsg) {
          var tail = data.hint ? "\n" + String(data.hint) : "";
          var elOk = document.getElementById("wb-all-msg");
          var prevOk = elOk && elOk.textContent ? elOk.textContent.trim() : "";
          showMsg("ok", (prevOk || baseLineForMsg) + tail);
        }
      })
      .catch(function (e) {
        if (loadSeq !== state.dbLoadSeq) return;
        if (e && e.message === "401") return;
        state.dbPriceLoading = false;
        renderTable();
        if (baseLineForMsg) {
          var elC = document.getElementById("wb-all-msg");
          var prevC = elC && elC.textContent ? elC.textContent.trim() : "";
          showMsg("ok", prevC + "\n价格列：" + (e.message || String(e)));
        }
      });
  }

  function loadDbPage(page1, msgPrefix) {
    var sid = getSid();
    if (!sid) {
      showMsg("err", "请先在左侧栏选择店铺");
      return;
    }
    var loadSeq = ++state.dbLoadSeq;
    state.dbWhLoading = false;
    state.dbPriceLoading = false;
    var ps = getDbPageSize();
    state.dbPageSize = ps;
    if (page1 < 1) page1 = 1;
    setLoading(true);
    var url =
      "/api/wb/all-products/db?seller_sid=" +
      encodeURIComponent(sid) +
      "&page=" +
      String(page1) +
      "&page_size=" +
      String(ps);
    var q = getNmIdQuery();
    if (q) {
      url += "&search=" + encodeURIComponent(q);
    }
    if (wbAllCat) url = wbAllCat.appendSubjectIdsToUrl(url);
    url += getWarehouseFilterQuery();
    url += getTagFilterQuery();
    url += getTimeFilterQuery();
    url += getPriceSortQuery();
    url += getTimeSortQuery();
    authFetch(url, {})
      .then(function (r) {
        if (r.status === 401) {
          redirectLogin();
          return Promise.reject(new Error("401"));
        }
        return r.json();
      })
      .then(function (data) {
        if (loadSeq !== state.dbLoadSeq) return;
        var tbody = document.getElementById("wb-all-tbody");
        if (!tbody) return;
        if (!data || !data.ok) {
          showMsg("err", (data && data.error) || "加载本地商品失败");
          tbody.innerHTML =
            '<tr><td colspan="' + TABLE_COLSPAN + '" class="p-0">' +
            '<div class="wb-state wb-state--error">' +
            '<div class="wb-state__icon" aria-hidden="true">!</div>' +
            '<div class="wb-state__title">加载失败</div>' +
            '<div class="wb-state__desc">' +
            esc((data && data.error) || "加载失败") +
            "</div></div></td></tr>";
          state.items = [];
          state.loaded = true;
          state.dbTotal = 0;
          setLoading(false);
          updatePager();
          syncAllProductsMasterCheckbox();
          syncTagToolbarEnabled();
          updatePriceSortHeaderUi();
          return;
        }
        state.items = Array.isArray(data.items) ? data.items : [];
        if (data.cny_rub_rate != null && isFinite(Number(data.cny_rub_rate))) {
          state.cnyRubRate = Number(data.cny_rub_rate);
        } else {
          state.cnyRubRate = null;
        }
        state.dbPage = data.page != null ? parseInt(String(data.page), 10) : page1;
        state.dbTotal = data.total != null ? parseInt(String(data.total), 10) : 0;
        state.dbPageSize = data.page_size != null ? parseInt(String(data.page_size), 10) : ps;
        state.loaded = true;
        var psSel = document.getElementById("wb-all-page-size");
        var psBtn = document.getElementById("wb-all-page-size-btn");
        if (psSel) psSel.value = String(state.dbPageSize);
        if (psBtn) psBtn.textContent = String(state.dbPageSize);
        if (state.dbTotal === 0) {
          var qTrim = q != null ? String(q).trim() : "";
          // 仅在“有搜索词”且此前未尝试过该词的远程搜索时，自动触发一次：本地无→远程搜→入库→再加载本地
          if (qTrim && state.remoteSearchTriedQ !== qTrim) {
            state.remoteSearchTriedQ = qTrim;
            tbody.innerHTML =
              '<tr><td colspan="' + TABLE_COLSPAN + '" class="p-0">' +
              '<div class="wb-state wb-state--loading">' +
              '<div class="wb-state__icon" aria-hidden="true"></div>' +
              '<div class="wb-state__title">本地未找到，正在从 Wildberries 搜索并同步…</div>' +
              '</div></td></tr>';
            showMsg("ok", "本地未找到，正在从 Wildberries 搜索并同步…");
            syncProductsByRemoteSearch(qTrim);
            return;
          }
          tbody.innerHTML =
            '<tr><td colspan="' + TABLE_COLSPAN + '" class="p-0">' +
            '<div class="wb-state wb-state--empty">' +
            '<div class="wb-state__icon" aria-hidden="true">○</div>' +
            '<div class="wb-state__title">' +
            (qTrim ? "本地与远程均未找到该关键词对应的商品。" : "本地暂无已同步商品。") +
            '</div><div class="wb-state__desc">' +
            (qTrim ? "换个关键词、类目或仓库再试。" : "请点击「同步商品」从 Wildberries 拉取并写入数据库。") +
            "</div></div></td></tr>";
          state.items = [];
          setLoading(false);
          updatePager();
          showMsg("", "");
          syncAllProductsMasterCheckbox();
          syncTagToolbarEnabled();
          updatePriceSortHeaderUi();
          return;
        }
        // 本地有结果则清空远程尝试标记，避免换关键词后被误判
        state.remoteSearchTriedQ = "";
        var master = document.getElementById("wb-all-bt-select-all");
        if (master) {
          master.checked = false;
          master.indeterminate = false;
        }
        // 必须先 setLoading(false) 再 renderTable()——renderTable 会读 state.loading 决定画占位还是数据。
        // 颠倒顺序时，渲染时 state.loading 仍为 true → 永远画"正在加载数据"占位；
        // 后续 fetchDbWarehousesForPage 在 !needLive 路径不再 render → 占位永久停留。
        setLoading(false);
        renderTable();
        syncTagToolbarEnabled();
        updatePriceSortHeaderUi();
        updatePager();
        var line =
          "已从本地库加载：合计 " +
          state.dbTotal +
          " 条（当前第 " +
          state.dbPage +
          " 页，本页 " +
          state.items.length +
          " 条）。";
        var baseMsg = msgPrefix ? msgPrefix + "\n" + line : line;
        showMsg("ok", baseMsg);
        fetchDbWarehousesForPage(loadSeq, sid, state.dbPage, state.dbPageSize, q, baseMsg);
      })
      .catch(function (e) {
        if (e && e.message === "401") return;
        setLoading(false);
        showMsg("err", e.message || String(e));
        updatePager();
        syncAllProductsMasterCheckbox();
        syncTagToolbarEnabled();
        updatePriceSortHeaderUi();
      });
  }

  function syncProductsByRemoteSearch(q) {
    var sid = getSid();
    var qTrim = q != null ? String(q).trim() : "";
    if (!sid || !qTrim) {
      setLoading(false);
      return;
    }
    stopSyncPoll();
    stopStockSyncPoll();
    stopPriceSyncPoll();
    setLoading(true);
    authFetch("/api/wb/all-products/sync-search", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ seller_sid: sid, q: qTrim }),
    })
      .then(function (r) {
        if (r.status === 401) {
          redirectLogin();
          return Promise.reject(new Error("401"));
        }
        return parseAllProductsPostRes(r);
      })
      .then(function (res) {
        var d = res.data || {};
        if (!res.ok || !d.ok) {
          setLoading(false);
          showMsg("err", d.error || d.note || "远程搜索失败");
          return;
        }
        if (!d.async || d.run_id == null) {
          // 理论上不会走到：后端统一 async
          setLoading(false);
          loadDbPage(1, "远程搜索同步完成。");
          return;
        }
        pollSyncStatus(d.run_id);
      })
      .catch(function (e) {
        if (e && e.message === "401") return;
        setLoading(false);
        showMsg("err", e.message || String(e));
      });
  }

  /** 从 price_display（如「320₽」「1 234₽」）解析主价数字；业务上按人民币金额展示 */
  function parsePriceDisplayLeadingNumber(priceDisplay) {
    if (priceDisplay == null) return NaN;
    var raw = String(priceDisplay).trim();
    if (!raw || raw === "—" || raw === "-") return NaN;
    var s = raw
      .replace(/\u00a0/g, " ")
      .replace(/\s/g, "")
      .replace(/₽/g, "")
      .trim();
    if (!s || s === "-") return NaN;
    var n = parseFloat(s.replace(/,/g, ""));
    return isFinite(n) && n > 0 ? n : NaN;
  }

  function num2(v) {
    var n = Number(v);
    return isFinite(n) ? n : NaN;
  }

  function calcDiscountPct(basicCny, finalCny) {
    var b = num2(basicCny);
    var f = num2(finalCny);
    if (!isFinite(b) || !isFinite(f) || b <= 0 || f <= 0) return null;
    if (b <= f) return 0;
    var pct = Math.round((1 - f / b) * 100);
    if (!isFinite(pct)) return null;
    if (pct < 0) pct = 0;
    if (pct > 99) pct = 99;
    return pct;
  }

  /** 价格列：①折后输入 ②折前¥（由折后+折扣反推，保存后与接口一致）③折扣% */
  function buildPriceCellHtml(row, idx, showStandaloneSave) {
    var finalCny = row && row.price_api_final_cny != null ? num2(row.price_api_final_cny) : NaN;
    var basicCny = row && row.price_api_basic_cny != null ? num2(row.price_api_basic_cny) : NaN;
    var hasAny = isFinite(finalCny) || isFinite(basicCny);
    if (state.dbPriceLoading && !itemHasPriceSyncedAt(row) && !hasAny) {
      return (
        '<div class="fw-semibold text-nowrap text-muted small">加载中…</div>' +
        '<div class="small text-muted">—</div>' +
        '<div class="small text-muted">—</div>'
      );
    }
    var inputVal = isFinite(finalCny) && finalCny > 0 ? finalCny : (row && row.list_price_cny_main != null ? num2(row.list_price_cny_main) : NaN);
    var showBasic = isFinite(basicCny) && basicCny > 0 ? "¥" + basicCny.toFixed(2) : "—";
    var disc = row && row.price_api_discount_pct != null ? parseInt(String(row.price_api_discount_pct), 10) : NaN;
    var discEff = isFinite(disc) ? disc : calcDiscountPct(basicCny, finalCny);
    var discInpVal = discEff != null && isFinite(discEff) ? String(discEff) : "";
    return (
      '<div class="wb-all-price-cell" data-idx="' + idx + '">' +
      '<div class="d-flex flex-wrap align-items-center gap-1">' +
      '<span class="small text-muted">折后 ¥</span>' +
      '<input type="number" class="form-control form-control-sm wb-all-price-inline-cny" style="width:6.25rem" min="0.01" step="0.01" data-idx="' +
      idx +
      '" value="' +
      (isFinite(inputVal) && inputVal > 0 ? esc(inputVal.toFixed(2)) : "") +
      '" title="折后价（人民币）；与折扣%一起反推折前价提交 WB" />' +
      "</div>" +
      '<div class="small text-muted mt-1 d-flex flex-wrap align-items-baseline gap-2">' +
      '<span class="text-nowrap">折前 ' +
      esc(showBasic) +
      "</span>" +
      "</div>" +
      '<div class="d-flex flex-wrap align-items-center gap-1 mt-1">' +
      '<span class="small text-muted">折扣</span>' +
      '<input type="number" class="form-control form-control-sm wb-all-price-inline-disc" style="width:3.35rem" min="0" max="99" step="1" data-idx="' +
      idx +
      '" value="' +
      esc(discInpVal) +
      '" title="卖家折扣 0–99；留空保存时按本行已同步折扣（与折后一起反推折前）" />' +
      '<span class="small text-muted">%</span>' +
      "</div>" +
      (showStandaloneSave
        ? '<div class="mt-1"><button type="button" class="btn btn-sm btn-outline-primary py-0 px-1 wb-all-row-inline-save" data-idx="' +
          idx +
          '">保存</button></div>'
        : "") +
      "</div>"
    );
  }

  function fmtUpdated(v) {
    if (v == null || v === "") return "—";
    if (typeof v === "object") {
      try {
        return esc(JSON.stringify(v));
      } catch (e) {
        return "—";
      }
    }
    return esc(String(v));
  }

  /** 去掉 Z、小数秒，供时间列展示 */
  function stripTimeFracAndZ(v) {
    if (v == null || v === "") return "";
    var s = String(v).trim();
    if (!s) return "";
    s = s.replace(/Z$/i, "");
    s = s.replace(/\.\d+/, "");
    return s.trim();
  }

  /** 同步时间：YYYY-MM-DD HH:mm:ss（时间列第3行） */
  function fmtAllProductsSyncTime(v) {
    var s = stripTimeFracAndZ(v);
    if (!s) return "—";
    s = s.replace(/T/gi, " ");
    if (s.length > 19) s = s.slice(0, 19);
    return s;
  }

  /** 发布/更新时间：YYYY-MM-DDTHH:mm:ss（时间列第1、2行） */
  function fmtAllProductsWbIsoTime(v) {
    var s = stripTimeFracAndZ(v);
    if (!s) return "—";
    if (s.indexOf("T") < 0) s = s.replace(/^(\d{4}-\d{2}-\d{2})\s+(\d{2}:\d{2}:\d{2})/, "$1T$2");
    if (s.length > 19) s = s.slice(0, 19);
    return s;
  }

  /** 时间列：发布时间 / 更新时间 / 同步时间（三行） */
  function buildTimeCellHtml(row) {
    function oneLine(label, shown, withMb) {
      var s = shown == null || shown === "" ? "—" : String(shown);
      return (
        '<div class="text-break lh-sm' +
        (withMb ? " mb-1" : "") +
        '"><span class="text-secondary">' +
        esc(label) +
        "</span> " +
        esc(s) +
        "</div>"
      );
    }
    return (
      '<div class="small text-muted wb-all-time-cell">' +
      oneLine("发布时间", fmtAllProductsWbIsoTime(row && row.wb_created_at), true) +
      oneLine("更新时间", fmtAllProductsWbIsoTime(row && row.wb_updated_at), true) +
      oneLine("同步时间", fmtAllProductsSyncTime(row && row.synced_at), false) +
      "</div>"
    );
  }

  function whModalErr(text) {
    var el = document.getElementById("wb-all-wh-err");
    if (!el) return;
    if (text) {
      el.textContent = text;
      el.classList.remove("d-none");
    } else {
      el.textContent = "";
      el.classList.add("d-none");
    }
  }

  function postJsonWarehousesSync(sid) {
    return authFetch("/api/user/shops/warehouses-sync", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ seller_sid: String(sid || "").trim() }),
    }).then(function (r) {
      if (r.status === 401) {
        redirectLogin();
        return Promise.reject(new Error("401"));
      }
      return r.json().then(function (data) {
        return { ok: r.ok, data: data };
      });
    });
  }

  /** 与采集发布弹窗一致：POST 后由 WB 写入 wb_user_shop_warehouses */
  function syncWarehousesForCurrentShop(sid) {
    var s = String(sid || "").trim();
    if (!s) return Promise.resolve({ ok: false, error: "请先选择店铺" });
    return postJsonWarehousesSync(s).then(function (res) {
      if (!res.ok || !res.data) {
        return { ok: false, error: (res.data && res.data.error) || "同步失败" };
      }
      if (res.data.ok) return { ok: true, message: res.data.message || "同步成功" };
      return { ok: false, error: res.data.error || res.data.message || "同步失败" };
    });
  }

  /**
   * 填充「修改仓库库存」弹窗的下拉（与发布弹窗 loadPublishPresetWarehouses 同源逻辑）：
   * 先读本地缓存；首项固定「如无店铺仓库点击同步」；空缓存提示点「同步仓库」。
   */
  function loadAllProductsWhModalWarehouses(sid) {
    var whHid = document.getElementById("wb-all-wh-warehouse");
    var whBtn = document.getElementById("wb-all-wh-warehouse-btn");
    var whMenu = document.getElementById("wb-all-wh-warehouse-menu");
    var syncBtn = document.getElementById("wb-all-wh-warehouse-sync");
    if (!whHid || !whBtn || !whMenu) return;
    var sidTrim = String(sid || "").trim();
    if (!sidTrim) {
      whModalErr("请先在左侧栏选择店铺");
      return;
    }
    whHid.value = "";
    whBtn.textContent = "加载中…";
    whBtn.disabled = true;
    if (syncBtn) syncBtn.disabled = true;
    whMenu.innerHTML = '<li><span class="small text-muted px-2">正在读取本地仓库缓存…</span></li>';
    whMenu.classList.add("d-none");
    authFetch("/api/user/shops/warehouses?seller_sid=" + encodeURIComponent(sidTrim), {})
      .then(function (r) {
        if (r.status === 401) {
          redirectLogin();
          return Promise.reject(new Error("401"));
        }
        return r.json();
      })
      .then(function (data) {
        whMenu.innerHTML =
          '<li><button type="button" class="wb-simple-option" data-value="" data-label="如无店铺仓库点击同步">如无店铺仓库点击同步</button></li>';
        whHid.value = "";
        whHid.setAttribute("data-has-real-warehouses", "0");
        whBtn.disabled = false;
        if (syncBtn) syncBtn.disabled = false;
        whBtn.textContent = "如无店铺仓库点击同步";
        if (!data || !data.ok) {
          var msg = (data && data.error) || "加载失败";
          whMenu.innerHTML = '<li><span class="small text-muted px-2">' + esc(msg) + "</span></li>";
          whBtn.textContent = msg;
          whBtn.disabled = true;
          whModalErr(msg + "。可点击「同步仓库」从 WB 写入缓存。");
          return;
        }
        var arr = Array.isArray(data.warehouses) ? data.warehouses : [];
        whHid.setAttribute("data-has-real-warehouses", arr.length ? "1" : "0");
        arr.forEach(function (w) {
          if (!w || w.id == null) return;
          var rawName = w.name != null ? String(w.name).trim() : "";
          var txt = rawName || "未命名仓库";
          whMenu.innerHTML +=
            '<li><button type="button" class="wb-simple-option" data-value="' +
            esc(String(w.id)) +
            '" data-label="' +
            esc(txt) +
            '">' +
            esc(txt) +
            "</button></li>";
        });
        if (!arr.length) {
          whModalErr('仓库缓存为空，请点击「同步仓库」。');
        } else {
          whModalErr("");
        }
      })
      .catch(function (e) {
        if (e && e.message === "401") return;
        whMenu.innerHTML = '<li><span class="small text-muted px-2">加载失败</span></li>';
        whBtn.textContent = "加载失败";
        whBtn.disabled = true;
        if (syncBtn) syncBtn.disabled = false;
        whModalErr((e && e.message) || String(e));
      });
  }

  function submitWarehouseStock() {
    whModalErr("");
    var sid = getSid();
    var wid = (document.getElementById("wb-all-wh-warehouse") || {}).value;
    var amtInp = document.getElementById("wb-all-wh-amount");
    var rawAmt = amtInp ? String(amtInp.value || "").trim() : "";
    var amt = parseInt(rawAmt, 10);
    var idx = state.whEditIdx;
    if (idx == null || !state.items[idx]) {
      whModalErr("行数据已失效，请关闭后重新打开");
      return;
    }
    if (!sid || !wid) {
      whModalErr("请选择卖家仓库");
      return;
    }
    if (isNaN(amt) || amt < 1) {
      whModalErr("数量须为大于等于 1 的整数");
      return;
    }
    var row = state.items[idx];
    var sku = row.sku != null ? String(row.sku).trim() : "";
    var chrtRaw = row.chrt_id;
    var chrt = chrtRaw != null && chrtRaw !== "" ? parseInt(String(chrtRaw), 10) : NaN;
    var line = { amount: amt };
    if (!isNaN(chrt) && chrt >= 1) {
      line.chrtId = chrt;
    } else if (sku) {
      line.sku = sku;
    } else {
      whModalErr("缺少条码与 chrtID");
      return;
    }
    var btn = document.getElementById("wb-all-wh-confirm");
    if (btn) btn.disabled = true;
    var stockPayloadModal = {
      seller_sid: sid,
      warehouse_id: parseInt(wid, 10),
      stocks: [line],
    };
    var nmidM = row.nm_id != null ? parseInt(String(row.nm_id), 10) : NaN;
    if (!isNaN(nmidM) && nmidM > 0) stockPayloadModal.nm_id = nmidM;
    authFetch("/api/wb/stock-mgmt/update-stocks", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(stockPayloadModal),
    })
      .then(function (r) {
        if (r.status === 401) {
          redirectLogin();
          return Promise.reject(new Error("401"));
        }
        return r.json().then(function (data) {
          return { ok: r.ok, data: data };
        });
      })
      .then(function (res) {
        if (btn) btn.disabled = false;
        if (!res.ok || !res.data || !res.data.ok) {
          whModalErr((res.data && res.data.error) || "提交失败");
          return;
        }
        var d = res.data;
        var st = d.stock_warehouses_text != null ? String(d.stock_warehouses_text).trim() : "";
        var rowM = state.items[idx];
        if (st && rowM) {
          rowM.stock_warehouses_text = st;
        }
        var el = document.getElementById("wb-all-wh-modal");
        if (el && typeof bootstrap !== "undefined" && bootstrap.Modal) {
          bootstrap.Modal.getOrCreateInstance(el).hide();
        }

        if (st && rowM) {
          showMsg("ok", "已提交库存。");
          renderTable();
        } else {
          showMsg("ok", "已提交库存，正在刷新本页…");
          loadDbPage(state.dbPage);
        }
      })
      .catch(function (e) {
        if (btn) btn.disabled = false;
        if (e && e.message === "401") return;
        whModalErr(e.message || String(e));
      });
  }

  function syncAllProductsMasterCheckbox() {
    var master = document.getElementById("wb-all-bt-select-all");
    var tbody = document.getElementById("wb-all-tbody");
    if (!master || !tbody) return;
    var boxes = tbody.querySelectorAll("input.wb-all-row-check");
    var c = 0;
    var bi;
    for (bi = 0; bi < boxes.length; bi++) {
      if (boxes[bi].checked) c++;
    }
    master.checked = boxes.length > 0 && c === boxes.length;
    master.indeterminate = c > 0 && c < boxes.length;
  }

  function bindAllProductsSelectAllOnce() {
    var table = document.getElementById("wb-all-products-table");
    var master = document.getElementById("wb-all-bt-select-all");
    if (!table || !master || table.dataset.selectAllBound === "1") return;
    table.dataset.selectAllBound = "1";

    function applyAllProductsMasterToRows() {
      var tbody = document.getElementById("wb-all-tbody");
      if (!tbody) return;
      var checked = master.checked;
      var list = tbody.querySelectorAll("input.wb-all-row-check");
      var i;
      for (i = 0; i < list.length; i++) {
        list[i].checked = checked;
      }
      master.indeterminate = false;
      syncTagToolbarEnabled();
    }

    master.addEventListener("change", applyAllProductsMasterToRows);
    master.addEventListener("input", applyAllProductsMasterToRows);
    master.addEventListener("click", function () {
      window.setTimeout(applyAllProductsMasterToRows, 0);
    });

    table.addEventListener("change", function (e) {
      if (e.target && e.target.classList && e.target.classList.contains("wb-all-row-check")) {
        syncAllProductsMasterCheckbox();
        syncTagToolbarEnabled();
      }
    });
  }

  function renderTable() {
    var tbody = document.getElementById("wb-all-tbody");
    if (!tbody) return;
    if (state.loading) {
      tbody.innerHTML =
        '<tr><td colspan="' + TABLE_COLSPAN + '" class="p-0">' +
        '<div class="wb-state wb-state--loading">' +
        '<div class="wb-state__icon" aria-hidden="true"></div>' +
        '<div class="wb-state__title">正在加载数据</div>' +
        '</div></td></tr>';
      syncAllProductsMasterCheckbox();
      closeTagCellPopover();
      syncAllProductsFrontendMergeBtn();
      return;
    }
    /** 整表 innerHTML 会销毁勾选 DOM；异步补全仓库/价格列时会再次 render，须在重绘前后按 nm_id 恢复 */
    var preservedNmIds = {};
    Array.prototype.forEach.call(tbody.querySelectorAll("input.wb-all-row-check:checked"), function (bx) {
      var nid = bx.getAttribute("data-nm-id");
      if (nid != null && String(nid).trim() !== "") preservedNmIds[String(nid)] = true;
    });
    if (!state.items.length) {
      tbody.innerHTML =
        '<tr><td colspan="' + TABLE_COLSPAN + '" class="p-0">' +
        '<div class="wb-state wb-state--empty">' +
        '<div class="wb-state__icon" aria-hidden="true">○</div>' +
        '<div class="wb-state__title">本页无商品</div>' +
        '<div class="wb-state__desc">当前筛选条件下没有结果，试试清除类目、仓库或搜索词</div>' +
        '</div></td></tr>';
      syncAllProductsMasterCheckbox();
      closeTagCellPopover();
      syncAllProductsFrontendMergeBtn();
      return;
    }
    ensureShopWarehousesLoaded();
    tbody.innerHTML = allProductsItemsForDisplay()
      .map(function (disp) {
        var row = disp.row;
        var idx = disp.origIdx;
        var mergeExtra = disp.mergeExtra != null ? disp.mergeExtra : 0;
        var nm = row.nm_id != null ? String(row.nm_id) : "—";
        var nmid = row.nm_id != null ? String(row.nm_id) : "";
        var vc = row.vendor_code != null ? String(row.vendor_code).trim() : "";
        var title = row.title != null ? String(row.title) : "—";
        var brand = row.brand != null ? String(row.brand) : "—";
        var subj = WbWebUtils.resolveSubjectDisplay(row);
        var sku = row.sku != null ? String(row.sku) : "";
        var thumb = rowMainImageUrl(row);
        var thumbHtml = WbWebUtils.productThumbHtml(
          thumb,
          title && String(title).length ? String(title) : "商品主图"
        );
        var imtDisp = formatRowImtId(row);
        var pendT = row.merge_pending_target_imt;
        var pendSeg = "";
        if (pendT != null && String(pendT).trim() !== "") {
          var ptn = parseInt(String(pendT), 10);
          if (!isNaN(ptn) && ptn > 0) {
            pendSeg =
              ' <span class="text-warning">· 合并目标 imt: ' +
              esc(String(ptn)) +
              "（待同步）</span>";
          }
        }
        var lineImtNm =
          '<div class="text-start small text-muted">' +
          '<i class="fa fa-object-group me-1" aria-hidden="true"></i>imt: ' +
          esc(imtDisp) +
          pendSeg +
          "</div>";
        var lineBarcodeNm =
          '<div class="text-start small text-muted mt-1">' +
          '<span class="text-muted">条形码</span> ' +
          esc(sku || "—") +
          ' <span class="text-muted">·</span> ' +
          '<span class="text-muted">nmID</span> ' +
          esc(nm) +
          "</div>";
        var mergeHint =
          mergeExtra > 0
            ? '<div class="text-start small text-primary mt-1 sm-merge-fold-hint">本页同组另 ' +
              esc(String(mergeExtra)) +
              " 条已折叠；勾选本行即选中本页该组全部 SKU。点表头「恢复全部行」可展开逐条勾选。</div>"
            : "";
        var whCell = buildWarehouseCell(row, idx);
        var standalonePriceSave = !rowCanShowWarehouseInlineSave(row);
        return (
          "<tr>" +
          '<td class="text-center align-middle">' +
          '<label class="mb-0 user-select-none d-inline-flex align-items-center justify-content-center">' +
          '<input class="wb-all-row-check" type="checkbox" name="wbAllSelectItem" data-idx="' +
          idx +
          '" data-nm-id="' +
          esc(nmid) +
          '" aria-label="选择该行" />' +
          "</label></td>" +
          '<td class="text-start align-middle" style="min-width:280px;max-width:440px">' +
          '<div class="d-flex align-items-start py-1">' +
          thumbHtml +
          '<div class="flex-fill ms-2 min-w-0">' +
          '<div class="text-start multi-text-truncate collect-product-title" style="max-width:320px">' +
          formatProductTitleCell(title, row.nm_id) +
          "</div>" +
          lineImtNm +
          lineBarcodeNm +
          mergeHint +
          '<div class="text-start small text-muted mt-1">卖家编码: ' +
          esc(vc || "—") +
          "</div>" +
          "</div></div></td>" +
          '<td class="small align-middle">' +
          esc(brand) +
          "</td>" +
          '<td class="small align-middle">' +
          esc(subj) +
          "</td>" +
          '<td class="small align-middle wb-all-tags-td" style="max-width:14rem">' +
          buildTagsCellHtml(row) +
          "</td>" +
          '<td class="small align-middle" style="min-width:9.5rem">' +
          buildPriceCellHtml(row, idx, standalonePriceSave) +
          "</td>" +
          '<td class="small align-middle">' +
          whCell +
          "</td>" +
          '<td class="small text-muted align-middle" style="min-width:11rem">' +
          buildTimeCellHtml(row) +
          "</td>" +
          "</tr>"
        );
      })
      .join("");
    if (Object.keys(preservedNmIds).length) {
      Array.prototype.forEach.call(tbody.querySelectorAll("input.wb-all-row-check"), function (bx) {
        var nid2 = bx.getAttribute("data-nm-id");
        if (nid2 != null && preservedNmIds[String(nid2)]) bx.checked = true;
      });
    }
    syncAllProductsMasterCheckbox();
    syncAllProductsFrontendMergeBtn();
    updatePager();
    if (state.tagPopoverNmId) {
      window.requestAnimationFrame(function () {
        syncOfficialTagPopoverAfterTableRender();
      });
    }
  }

  function formatSyncProgressLine(data) {
    if (!data) return "";
    var page = data.page != null ? String(data.page) : "—";
    var f = data.fetched_count != null ? String(data.fetched_count) : "0";
    var u = data.upsert_count != null ? String(data.upsert_count) : "0";
    var fl = data.failed_count != null ? String(data.failed_count) : "0";
    var sec = data.elapsed_sec != null ? String(Math.round(Number(data.elapsed_sec))) : "0";
    var hint = data.note ? String(data.note) : "";
    return (
      "正在同步商品，请稍候… 当前第 " +
      page +
      " 页 · 累计拉取 " +
      f +
      " 条 · 累计入库 " +
      u +
      " 条 · 失败 " +
      fl +
      " 条 · 已用时 " +
      sec +
      " 秒" +
      (hint ? " · " + hint : "")
    );
  }

  function pollSyncStatus(runId) {
    stopSyncPoll();
    function tick() {
      authFetch(
        "/api/wb/all-products/sync-status?run_id=" + encodeURIComponent(String(runId)),
        {}
      )
        .then(function (r) {
          if (r.status === 401) {
            stopSyncPoll();
            setLoading(false);
            redirectLogin();
            return Promise.reject(new Error("401"));
          }
          return r.json();
        })
        .then(function (data) {
          if (!data || !data.ok) {
            stopSyncPoll();
            setLoading(false);
            showMsg("err", (data && data.error) || "进度查询失败");
            return;
          }
          if (data.running) {
            showMsg("ok", formatSyncProgressLine(data));
            return;
          }
          stopSyncPoll();
          setLoading(false);
          if (data.phase === "failed") {
            showMsg("err", data.note || "同步失败");
            return;
          }
          var tail = data.note && data.note !== "完成" ? " " + data.note : "";
          var syncSummary =
            "同步完成：共处理 " +
            String(data.page || 0) +
            " 页；拉取 " +
            String(data.fetched_count || 0) +
            " 条，入库 " +
            String(data.upsert_count || 0) +
            " 条，失败 " +
            String(data.failed_count || 0) +
            " 条。用时约 " +
            String(Math.round(Number(data.elapsed_sec || 0))) +
            " 秒。" +
            tail;
          loadDbPage(1, syncSummary);
        })
        .catch(function (e) {
          if (e && e.message === "401") return;
          stopSyncPoll();
          setLoading(false);
          showMsg("err", e.message || String(e));
        });
    }
    tick();
    syncPollTimer = setInterval(tick, 650);
  }

  function formatStockSyncProgressLine(data) {
    if (!data) return "";
    var n = data.note ? String(data.note) : "";
    var sec = data.elapsed_sec != null ? String(Math.round(Number(data.elapsed_sec))) : "0";
    var tr = data.total_rows != null ? String(data.total_rows) : "0";
    if (data.running) {
      return (
        "正在同步仓库库存… 本地商品 " + tr + " 条 · 已用时 " + sec + " 秒" + (n ? " · " + n : "")
      );
    }
    var ur = data.updated_rows != null ? String(data.updated_rows) : "0";
    return (
      "仓库库存同步结束 · 更新数据库 " +
      ur +
      " 行 · 用时 " +
      sec +
      " 秒" +
      (n ? " · " + n : "")
    );
  }

  function pollStockSyncStatus(runId) {
    stopStockSyncPoll();
    function tick() {
      authFetch(
        "/api/wb/all-products/stock-sync-status?run_id=" + encodeURIComponent(String(runId)),
        {}
      )
        .then(function (r) {
          if (r.status === 401) {
            stopStockSyncPoll();
            setLoading(false);
            redirectLogin();
            return Promise.reject(new Error("401"));
          }
          return r.json();
        })
        .then(function (data) {
          if (!data || !data.ok) {
            stopStockSyncPoll();
            setLoading(false);
            showMsg("err", (data && data.error) || "进度查询失败");
            return;
          }
          if (data.running) {
            showMsg("ok", formatStockSyncProgressLine(data));
            return;
          }
          stopStockSyncPoll();
          setLoading(false);
          if (data.phase === "failed") {
            showMsg("err", data.note || "同步仓库库存失败");
            return;
          }
          var tail = data.note && data.note !== "完成" ? " " + data.note : "";
          var summ =
            "仓库库存同步完成：共 " +
            String(data.total_rows || 0) +
            " 条商品参与，数据库更新 " +
            String(data.updated_rows || 0) +
            " 行。用时约 " +
            String(Math.round(Number(data.elapsed_sec || 0))) +
            " 秒。" +
            tail;
          loadDbPage(1, summ);
        })
        .catch(function (e) {
          if (e && e.message === "401") return;
          stopStockSyncPoll();
          setLoading(false);
          showMsg("err", e.message || String(e));
        });
    }
    tick();
    stockSyncPollTimer = setInterval(tick, 800);
  }

  function formatPriceSyncProgressLine(data) {
    if (!data) return "";
    var n = data.note ? String(data.note) : "";
    var sec = data.elapsed_sec != null ? String(Math.round(Number(data.elapsed_sec))) : "0";
    var tr = data.total_rows != null ? String(data.total_rows) : "0";
    var pr = data.processed_rows != null ? String(data.processed_rows) : "0";
    if (data.running) {
      return (
        "正在同步价格快照… 本地 nm " +
        tr +
        " 个 · 已处理 " +
        pr +
        " · 已用时 " +
        sec +
        " 秒" +
        (n ? " · " + n : "")
      );
    }
    var ur = data.updated_rows != null ? String(data.updated_rows) : "0";
    return (
      "价格快照同步结束 · 更新数据库 " +
      ur +
      " 行 · 用时 " +
      sec +
      " 秒" +
      (n ? " · " + n : "")
    );
  }

  function pollPriceSyncStatus(runId) {
    stopPriceSyncPoll();
    function tick() {
      authFetch(
        "/api/wb/all-products/price-sync-status?run_id=" + encodeURIComponent(String(runId)),
        {}
      )
        .then(function (r) {
          if (r.status === 401) {
            stopPriceSyncPoll();
            setLoading(false);
            redirectLogin();
            return Promise.reject(new Error("401"));
          }
          return r.json();
        })
        .then(function (data) {
          if (!data || !data.ok) {
            stopPriceSyncPoll();
            setLoading(false);
            showMsg("err", (data && data.error) || "进度查询失败");
            return;
          }
          if (data.running) {
            showMsg("ok", formatPriceSyncProgressLine(data));
            return;
          }
          stopPriceSyncPoll();
          setLoading(false);
          if (data.phase === "failed") {
            showMsg("err", data.note || "同步价格失败");
            return;
          }
          var tail = data.note && data.note !== "完成" ? " " + data.note : "";
          var summ =
            "价格快照同步完成：共 " +
            String(data.total_rows || 0) +
            " 个 nm 参与，数据库更新 " +
            String(data.updated_rows || 0) +
            " 行。用时约 " +
            String(Math.round(Number(data.elapsed_sec || 0))) +
            " 秒。" +
            tail;
          loadDbPage(1, summ);
        })
        .catch(function (e) {
          if (e && e.message === "401") return;
          stopPriceSyncPoll();
          setLoading(false);
          showMsg("err", e.message || String(e));
        });
    }
    tick();
    priceSyncPollTimer = setInterval(tick, 800);
  }

  function pollSyncStatusAsPromise(runId, progressSuffix) {
    return new Promise(function (resolve, reject) {
      stopSyncPoll();
      function tick() {
        authFetch(
          "/api/wb/all-products/sync-status?run_id=" + encodeURIComponent(String(runId)),
          {}
        )
          .then(function (r) {
            if (r.status === 401) {
              stopSyncPoll();
              redirectLogin();
              return Promise.reject(new Error("401"));
            }
            return r.json();
          })
          .then(function (data) {
            if (!data || !data.ok) {
              stopSyncPoll();
              reject(new Error((data && data.error) || "进度查询失败"));
              return;
            }
            if (data.running) {
              var line = formatSyncProgressLine(data);
              if (progressSuffix) line += progressSuffix;
              showMsg("ok", line);
              return;
            }
            stopSyncPoll();
            if (data.phase === "failed") {
              reject(new Error(data.note || "同步失败"));
              return;
            }
            var tail = data.note && data.note !== "完成" ? " " + data.note : "";
            var syncSummary =
              "同步完成：共处理 " +
              String(data.page || 0) +
              " 页；拉取 " +
              String(data.fetched_count || 0) +
              " 条，入库 " +
              String(data.upsert_count || 0) +
              " 条，失败 " +
              String(data.failed_count || 0) +
              " 条。用时约 " +
              String(Math.round(Number(data.elapsed_sec || 0))) +
              " 秒。" +
              tail;
            resolve(syncSummary);
          })
          .catch(function (e) {
            stopSyncPoll();
            if (e && e.message === "401") {
              reject(e);
              return;
            }
            reject(e && e.message ? e : new Error(String(e)));
          });
      }
      tick();
      syncPollTimer = setInterval(tick, 650);
    });
  }

  function pollStockSyncStatusAsPromise(runId, progressSuffix) {
    return new Promise(function (resolve, reject) {
      stopStockSyncPoll();
      function tick() {
        authFetch(
          "/api/wb/all-products/stock-sync-status?run_id=" + encodeURIComponent(String(runId)),
          {}
        )
          .then(function (r) {
            if (r.status === 401) {
              stopStockSyncPoll();
              redirectLogin();
              return Promise.reject(new Error("401"));
            }
            return r.json();
          })
          .then(function (data) {
            if (!data || !data.ok) {
              stopStockSyncPoll();
              reject(new Error((data && data.error) || "进度查询失败"));
              return;
            }
            if (data.running) {
              var line = formatStockSyncProgressLine(data);
              if (progressSuffix) line += progressSuffix;
              showMsg("ok", line);
              return;
            }
            stopStockSyncPoll();
            if (data.phase === "failed") {
              reject(new Error(data.note || "同步仓库库存失败"));
              return;
            }
            var tail = data.note && data.note !== "完成" ? " " + data.note : "";
            var summ =
              "仓库库存同步完成：共 " +
              String(data.total_rows || 0) +
              " 条商品参与，数据库更新 " +
              String(data.updated_rows || 0) +
              " 行。用时约 " +
              String(Math.round(Number(data.elapsed_sec || 0))) +
              " 秒。" +
              tail;
            resolve(summ);
          })
          .catch(function (e) {
            stopStockSyncPoll();
            if (e && e.message === "401") {
              reject(e);
              return;
            }
            reject(e && e.message ? e : new Error(String(e)));
          });
      }
      tick();
      stockSyncPollTimer = setInterval(tick, 800);
    });
  }

  function pollPriceSyncStatusAsPromise(runId, progressSuffix) {
    return new Promise(function (resolve, reject) {
      stopPriceSyncPoll();
      function tick() {
        authFetch(
          "/api/wb/all-products/price-sync-status?run_id=" + encodeURIComponent(String(runId)),
          {}
        )
          .then(function (r) {
            if (r.status === 401) {
              stopPriceSyncPoll();
              redirectLogin();
              return Promise.reject(new Error("401"));
            }
            return r.json();
          })
          .then(function (data) {
            if (!data || !data.ok) {
              stopPriceSyncPoll();
              reject(new Error((data && data.error) || "进度查询失败"));
              return;
            }
            if (data.running) {
              var line = formatPriceSyncProgressLine(data);
              if (progressSuffix) line += progressSuffix;
              showMsg("ok", line);
              return;
            }
            stopPriceSyncPoll();
            if (data.phase === "failed") {
              reject(new Error(data.note || "同步价格失败"));
              return;
            }
            var tail = data.note && data.note !== "完成" ? " " + data.note : "";
            var summ =
              "价格快照同步完成：共 " +
              String(data.total_rows || 0) +
              " 个 nm 参与，数据库更新 " +
              String(data.updated_rows || 0) +
              " 行。用时约 " +
              String(Math.round(Number(data.elapsed_sec || 0))) +
              " 秒。" +
              tail;
            resolve(summ);
          })
          .catch(function (e) {
            stopPriceSyncPoll();
            if (e && e.message === "401") {
              reject(e);
              return;
            }
            reject(e && e.message ? e : new Error(String(e)));
          });
      }
      tick();
      priceSyncPollTimer = setInterval(tick, 800);
    });
  }

  function syncPriceProducts() {
    var sid = getSid();
    if (!sid) {
      showMsg("err", "请先在左侧栏选择店铺");
      return;
    }
    stopSyncPoll();
    stopStockSyncPoll();
    stopPriceSyncPoll();
    setLoading(true);
    showMsg("ok", "正在启动价格快照同步…");
    var payload = applyMaxPagesToPayload({ seller_sid: sid });
    authFetch("/api/wb/all-products/price-sync", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    })
      .then(function (r) {
        if (r.status === 401) {
          redirectLogin();
          return Promise.reject(new Error("401"));
        }
        return r.text().then(function (text) {
          var data = {};
          var body = text || "";
          try {
            data = body ? JSON.parse(body) : {};
          } catch (e) {
            data = {
              ok: false,
              error: "服务器返回非 JSON（HTTP " + r.status + "）：" + body.slice(0, 200),
            };
          }
          if (!r.ok && data && !data.error && !data.note) {
            data.error = "HTTP " + r.status + (body ? "：" + body.slice(0, 200) : "");
          }
          return { ok: r.ok, data: data };
        });
      })
      .then(function (res) {
        var d = res.data || {};
        if (!res.ok || !d.ok) {
          setLoading(false);
          showMsg("err", d.error || d.note || "启动失败");
          return;
        }
        if (!d.async || d.run_id == null) {
          setLoading(false);
          showMsg("ok", d.message || "已完成");
          loadDbPage(1, "");
          return;
        }
        if (d.already_running) {
          showMsg("ok", "该店铺价格快照同步尚未结束，已接上进度…");
        } else {
          showMsg("ok", "价格快照同步已在后台运行…");
        }
        pollPriceSyncStatus(d.run_id);
      })
      .catch(function (e) {
        if (e && e.message === "401") return;
        setLoading(false);
        showMsg("err", e.message || String(e));
      });
  }

  function syncStockProducts() {
    var sid = getSid();
    if (!sid) {
      showMsg("err", "请先在左侧栏选择店铺");
      return;
    }
    stopSyncPoll();
    stopStockSyncPoll();
    stopPriceSyncPoll();
    setLoading(true);
    showMsg("ok", "正在启动仓库库存同步…");
    authFetch("/api/wb/all-products/stock-sync", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ seller_sid: sid }),
    })
      .then(function (r) {
        if (r.status === 401) {
          redirectLogin();
          return Promise.reject(new Error("401"));
        }
        return r.text().then(function (text) {
          var data = {};
          var body = text || "";
          try {
            data = body ? JSON.parse(body) : {};
          } catch (e) {
            data = {
              ok: false,
              error: "服务器返回非 JSON（HTTP " + r.status + "）：" + body.slice(0, 200),
            };
          }
          if (!r.ok && data && !data.error && !data.note) {
            data.error = "HTTP " + r.status + (body ? "：" + body.slice(0, 200) : "");
          }
          return { ok: r.ok, data: data };
        });
      })
      .then(function (res) {
        var d = res.data || {};
        if (!res.ok || !d.ok) {
          setLoading(false);
          showMsg("err", d.error || d.note || "启动失败");
          return;
        }
        if (!d.async || d.run_id == null) {
          setLoading(false);
          showMsg("ok", d.message || "已完成");
          loadDbPage(1, "");
          return;
        }
        if (d.already_running) {
          showMsg("ok", "该店铺仓库库存同步尚未结束，已接上进度…");
        } else {
          showMsg("ok", "仓库库存同步已在后台运行…");
        }
        pollStockSyncStatus(d.run_id);
      })
      .catch(function (e) {
        if (e && e.message === "401") return;
        setLoading(false);
        showMsg("err", e.message || String(e));
      });
  }

  function syncProducts() {
    var sid = getSid();
    if (!sid) {
      showMsg("err", "请先在左侧栏选择店铺");
      return;
    }
    var q = getNmIdQuery();
    var payload = { seller_sid: sid };
    if (q && /^\d+$/.test(String(q).trim())) {
      payload.nm_id = parseInt(String(q).trim(), 10);
    }
    applyMaxPagesToPayload(payload);
    stopSyncPoll();
    stopStockSyncPoll();
    stopPriceSyncPoll();
    setLoading(true);
    showMsg("ok", "正在启动同步…");
    authFetch("/api/wb/all-products/sync", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    })
      .then(function (r) {
        if (r.status === 401) {
          redirectLogin();
          return Promise.reject(new Error("401"));
        }
        return r.text().then(function (text) {
          var data = {};
          var body = text || "";
          try {
            data = body ? JSON.parse(body) : {};
          } catch (e) {
            data = {
              ok: false,
              error: "服务器返回非 JSON（HTTP " + r.status + "）：" + body.slice(0, 200),
            };
          }
          if (!r.ok && data && !data.error && !data.note) {
            data.error = "HTTP " + r.status + (body ? "：" + body.slice(0, 200) : "");
          }
          return { ok: r.ok, data: data };
        });
      })
      .then(function (res) {
        var d = res.data || {};
        if (!res.ok || !d.ok) {
          setLoading(false);
          showMsg("err", d.error || d.note || "同步失败");
          return;
        }
        if (!d.async || d.run_id == null) {
          setLoading(false);
          var summ =
            "同步完成：拉取 " +
            String(d.fetched_count || 0) +
            " 条，入库 " +
            String(d.upsert_count || 0) +
            " 条，失败 " +
            String(d.failed_count || 0) +
            " 条。";
          loadDbPage(1, summ);
          return;
        }
        if (d.already_running) {
          showMsg("ok", "检测到该店铺同步尚未结束，已接上进度…");
        } else {
          showMsg("ok", "同步已在后台运行…");
        }
        pollSyncStatus(d.run_id);
      })
      .catch(function (e) {
        if (e && e.message === "401") return;
        setLoading(false);
        showMsg("err", e.message || String(e));
      });
  }

  function parseAllProductsPostRes(r) {
    return r.text().then(function (text) {
      var data = {};
      var body = text || "";
      try {
        data = body ? JSON.parse(body) : {};
      } catch (e) {
        data = {
          ok: false,
          error: "服务器返回非 JSON（HTTP " + r.status + "）：" + body.slice(0, 200),
        };
      }
      if (!r.ok && data && !data.error && !data.note) {
        data.error = "HTTP " + r.status + (body ? "：" + body.slice(0, 200) : "");
      }
      return { ok: r.ok, data: data };
    });
  }

  function buildProductSyncForChain(sid) {
    var payload = { seller_sid: sid };
    var q = getNmIdQuery();
    if (q && /^\d+$/.test(String(q).trim())) {
      payload.nm_id = parseInt(String(q).trim(), 10);
    }
    applyMaxPagesToPayload(payload);
    return authFetch("/api/wb/all-products/sync", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    })
      .then(function (r) {
        if (r.status === 401) {
          redirectLogin();
          return Promise.reject(new Error("401"));
        }
        return parseAllProductsPostRes(r);
      })
      .then(function (res) {
        var d = res.data || {};
        if (!res.ok || !d.ok) throw new Error(d.error || d.note || "同步失败");
        if (!d.async || d.run_id == null) {
          return (
            "同步完成：拉取 " +
            String(d.fetched_count || 0) +
            " 条，入库 " +
            String(d.upsert_count || 0) +
            " 条，失败 " +
            String(d.failed_count || 0) +
            " 条。"
          );
        }
        if (d.already_running) {
          showMsg("ok", "该店铺商品同步尚未结束，全部同步已接上进度…");
        }
        return pollSyncStatusAsPromise(d.run_id, "（全部同步 1/3 · 同步商品）");
      });
  }

  function buildStockSyncForChain(sid) {
    return authFetch("/api/wb/all-products/stock-sync", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ seller_sid: sid }),
    })
      .then(function (r) {
        if (r.status === 401) {
          redirectLogin();
          return Promise.reject(new Error("401"));
        }
        return parseAllProductsPostRes(r);
      })
      .then(function (res) {
        var d = res.data || {};
        if (!res.ok || !d.ok) throw new Error(d.error || d.note || "启动失败");
        if (!d.async || d.run_id == null) {
          return d.message || "仓库库存同步已完成。";
        }
        if (d.already_running) {
          showMsg("ok", "该店铺仓库库存同步尚未结束，全部同步已接上进度…");
        }
        return pollStockSyncStatusAsPromise(d.run_id, "（全部同步 2/3 · 仓库库存）");
      });
  }

  function buildPriceSyncForChain(sid) {
    var payload = applyMaxPagesToPayload({ seller_sid: sid });
    return authFetch("/api/wb/all-products/price-sync", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    })
      .then(function (r) {
        if (r.status === 401) {
          redirectLogin();
          return Promise.reject(new Error("401"));
        }
        return parseAllProductsPostRes(r);
      })
      .then(function (res) {
        var d = res.data || {};
        if (!res.ok || !d.ok) throw new Error(d.error || d.note || "启动失败");
        if (!d.async || d.run_id == null) {
          return d.message || "价格快照同步已完成。";
        }
        if (d.already_running) {
          showMsg("ok", "该店铺价格快照同步尚未结束，全部同步已接上进度…");
        }
        return pollPriceSyncStatusAsPromise(d.run_id, "（全部同步 3/3 · 同步价格）");
      });
  }

  function syncAllProductsSequential() {
    var sid = getSid();
    if (!sid) {
      showMsg("err", "请先在左侧栏选择店铺");
      return;
    }
    stopSyncPoll();
    stopStockSyncPoll();
    stopPriceSyncPoll();
    setLoading(true);
    showMsg("ok", "全部同步：顺序执行 1/3 同步商品 → 2/3 仓库库存 → 3/3 价格（已启动）…");
    buildProductSyncForChain(sid)
      .then(function (sum1) {
        loadDbPage(1, "「全部同步 1/3」" + sum1);
        showMsg("ok", "全部同步：开始 2/3 同步仓库库存…");
        return buildStockSyncForChain(sid);
      })
      .then(function (sum2) {
        loadDbPage(1, "「全部同步 2/3」" + sum2);
        showMsg("ok", "全部同步：开始 3/3 同步价格…");
        return buildPriceSyncForChain(sid);
      })
      .then(function (sum3) {
        loadDbPage(1, "「全部同步 3/3」" + sum3 + "\n三步已连续完成。");
        setLoading(false);
        showMsg("ok", "全部同步：商品、仓库库存、价格均已完成。");
      })
      .catch(function (e) {
        if (e && e.message === "401") return;
        setLoading(false);
        var msg = e && e.message ? e.message : String(e);
        showMsg("err", "全部同步中断：" + msg);
      });
  }

  function bindAllProductsSimpleControls() {
    if (typeof WbSimpleSelect !== "undefined" && WbSimpleSelect.bindHiddenInputMenu) {
      WbSimpleSelect.bindHiddenInputMenu({
        hiddenId: "wb-all-page-size",
        btnId: "wb-all-page-size-btn",
        menuId: "wb-all-page-size-menu",
      });
      WbSimpleSelect.bindHiddenInputMenu({
        hiddenId: "wb-all-wh-warehouse",
        btnId: "wb-all-wh-warehouse-btn",
        menuId: "wb-all-wh-warehouse-menu",
        dispatchChange: false,
        btnDisabled: function () {
          var b = document.getElementById("wb-all-wh-warehouse-btn");
          return !!(b && b.disabled);
        },
        onAfterPick: function () {
          whModalErr("");
        },
      });
    }
  }

  function bind() {
    bindAllProductsSimpleControls();
    bindAllProductsSelectAllOnce();
    bindAllProductsBatchEditModalOnce();
    var mergeImtBtn = document.getElementById("wb-all-frontend-merge-imt-btn");
    if (mergeImtBtn && mergeImtBtn.dataset.bound !== "1") {
      mergeImtBtn.dataset.bound = "1";
      mergeImtBtn.addEventListener("click", function () {
        if (state.loading || !state.items.length) return;
        if (state.frontendMergeImt) {
          var rawExpand = [];
          Array.prototype.forEach.call(
            document.querySelectorAll("#wb-all-tbody input.wb-all-row-check:checked"),
            function (b) {
              var rid = b.getAttribute("data-nm-id");
              if (!rid) return;
              var n = parseInt(String(rid), 10);
              if (!isNaN(n) && n > 0) rawExpand.push(n);
            }
          );
          var expanded = expandNmIdsByAllProductsGroupMergeOnPage(
            rawExpand,
            state.items,
            true
          );
          var want = {};
          var ei;
          for (ei = 0; ei < expanded.length; ei++) {
            want[expanded[ei]] = true;
          }
          state.frontendMergeImt = false;
          renderTable();
          Array.prototype.forEach.call(
            document.querySelectorAll("#wb-all-tbody input.wb-all-row-check"),
            function (bx) {
              var nid = parseInt(bx.getAttribute("data-nm-id"), 10);
              bx.checked = !isNaN(nid) && nid > 0 && !!want[nid];
            }
          );
          syncAllProductsMasterCheckbox();
          syncTagToolbarEnabled();
        } else {
          state.frontendMergeImt = true;
          renderTable();
        }
      });
    }
    var tbTag = document.getElementById("wb-all-tbody");
    if (tbTag && tbTag.dataset.wbTagCellBound !== "1") {
      tbTag.dataset.wbTagCellBound = "1";
      tbTag.addEventListener("click", function (e) {
        var trg = e.target.closest(".wb-all-tag-cell-trigger");
        if (!trg) return;
        e.preventDefault();
        e.stopPropagation();
        var nm = parseInt(trg.getAttribute("data-nm-id"), 10);
        if (!nm) return;
        openTagCellPopover(nm, trg);
      });
      tbTag.addEventListener("keydown", function (e) {
        if (e.key !== "Enter" && e.key !== " ") return;
        var trg = e.target.closest(".wb-all-tag-cell-trigger");
        if (!trg) return;
        e.preventDefault();
        var nm = parseInt(trg.getAttribute("data-nm-id"), 10);
        if (!nm) return;
        openTagCellPopover(nm, trg);
      });
    }
    /* 表格内「保存」库存：捕获阶段，避免被其它逻辑拦截 */
    if (document.documentElement.dataset.wbAllWhInlineBound !== "1") {
      document.documentElement.dataset.wbAllWhInlineBound = "1";
      document.addEventListener(
        "click",
        function (ev) {
          var el = ev.target;
          if (!el || typeof el.closest !== "function") return;
          var btnRow = el.closest(".wb-all-row-inline-save");
          if (!btnRow) return;
          if (syncPollTimer || stockSyncPollTimer || priceSyncPollTimer) {
            ev.preventDefault();
            showMsg("err", "正在同步商品/仓库/价格，请稍候再保存。");
            return;
          }
          var ixR = parseInt(btnRow.getAttribute("data-idx"), 10);
          if (isNaN(ixR)) return;
          ev.preventDefault();
          submitInlineRowSave(ixR, btnRow);
        },
        true
      );
    }
    if (document.documentElement.dataset.wbAllPriceInputBound !== "1") {
      document.documentElement.dataset.wbAllPriceInputBound = "1";
      document.addEventListener(
        "input",
        function (ev) {
          var t = ev.target;
          if (!t || !t.classList || !t.classList.contains("wb-all-price-inline-cny")) return;
          // 价格列输入仅影响保存值；折扣三行来自同步结果，这里不做即时换算展示
        },
        true
      );
    }
    var whConf = document.getElementById("wb-all-wh-confirm");
    if (whConf) {
      whConf.addEventListener("click", function () {
        submitWarehouseStock();
      });
    }

    var whWarehouseSyncBtn = document.getElementById("wb-all-wh-warehouse-sync");
    if (whWarehouseSyncBtn && whWarehouseSyncBtn.dataset.bound !== "1") {
      whWarehouseSyncBtn.dataset.bound = "1";
      whWarehouseSyncBtn.addEventListener("click", function (e) {
        e.preventDefault();
        var sid = getSid();
        if (!sid) {
          whModalErr("请先在左侧栏选择店铺");
          return;
        }
        var whBtn = document.getElementById("wb-all-wh-warehouse-btn");
        whModalErr("正在同步店铺仓库信息…");
        whWarehouseSyncBtn.disabled = true;
        if (whBtn) whBtn.disabled = true;
        syncWarehousesForCurrentShop(sid)
          .then(function (r) {
            if (!r.ok) {
              whModalErr(r.error || "同步失败");
              loadAllProductsWhModalWarehouses(sid);
              return;
            }
            whModalErr("");
            state.shopWarehousesList = null;
            state.shopWarehousesLoading = false;
            showMsg("ok", (r.message || "仓库已同步") + "，下拉列表已刷新。");
            loadAllProductsWhModalWarehouses(sid);
            loadWhFilterOptions();
            if (state.loaded) renderTable();
          })
          .catch(function (err) {
            if (err && err.message === "401") return;
            whModalErr((err && err.message) || "同步失败");
            loadAllProductsWhModalWarehouses(sid);
          });
      });
    }

    document.addEventListener("change", function (ev) {
      if (!ev.target || ev.target.id !== "wb-global-shop-sid") return;
      stopSyncPoll();
      stopStockSyncPoll();
      stopPriceSyncPoll();
      setLoading(false);
      resetPagination();
      state.frontendMergeImt = false;
      state.shopWarehousesList = null;
      state.shopWarehousesLoading = false;
      var whSel0 = document.getElementById("wb-all-wh-filter");
      var whBtn0 = document.getElementById("wb-all-wh-filter-btn");
      if (whSel0) whSel0.value = "";
      if (whSel0 && whBtn0) wbAllSyncToolbarSimpleSelectBtn(whSel0, whBtn0);
      var tagF0 = document.getElementById("wb-all-tag-filter");
      var tagB0 = document.getElementById("wb-all-tag-filter-btn");
      if (tagF0) tagF0.value = "";
      if (tagF0 && tagB0) wbAllSyncToolbarSimpleSelectBtn(tagF0, tagB0);
      closeTagCellPopover();
      state.sellerTagsList = null;
      state.sortPrice = null;
      state.sortTime = "desc";
      updatePriceSortHeaderUi();
      loadWhFilterOptions();
      var tb = document.getElementById("wb-all-tbody");
      var sid = getSid();
      if (!sid) {
        loadSellerTags();
        if (tb) {
          tb.innerHTML =
            '<tr><td colspan="' + TABLE_COLSPAN + '" class="text-center text-muted py-4">请先在左侧栏选择店铺</td></tr>';
        }
        var m0 = document.getElementById("wb-all-bt-select-all");
        if (m0) {
          m0.checked = false;
          m0.indeterminate = false;
        }
        syncAllProductsMasterCheckbox();
        showMsg("", "");
        updatePager();
        return;
      }
      if (tb) {
        tb.innerHTML =
          '<tr><td colspan="' + TABLE_COLSPAN + '" class="text-center text-muted py-3">正在从本地库加载…</td></tr>';
      }
      var m1 = document.getElementById("wb-all-bt-select-all");
      if (m1) {
        m1.checked = false;
        m1.indeterminate = false;
      }
      syncAllProductsMasterCheckbox();
      showMsg("", "");
      updatePager();
      // 先拉列表再拉标签：wb_browser 单线程处理请求时，tags-local 全表扫 raw_json 会阻塞 db
      loadDbPage(1);
      window.setTimeout(function () {
        loadSellerTags();
      }, 0);
    });

    if (typeof WbSimpleSelect !== "undefined") {
      WbSimpleSelect.bindHiddenInputMenu({
        hiddenId: "wb-all-tag-filter",
        btnId: "wb-all-tag-filter-btn",
        menuId: "wb-all-tag-filter-menu",
      });
      WbSimpleSelect.bindHiddenInputMenu({
        hiddenId: "wb-all-wh-filter",
        btnId: "wb-all-wh-filter-btn",
        menuId: "wb-all-wh-filter-menu",
      });
    }

    var whFilterHid = document.getElementById("wb-all-wh-filter");
    if (whFilterHid) {
      whFilterHid.addEventListener("change", function () {
        if (getSid()) loadDbPage(1);
      });
    }

    var tagFilterHid = document.getElementById("wb-all-tag-filter");
    if (tagFilterHid) {
      tagFilterHid.addEventListener("change", function () {
        if (getSid()) loadDbPage(1);
      });
    }

    function bindTimeFilterReload() {
      if (document.documentElement.dataset.wbAllTimeFilterBound === "1") return;
      document.documentElement.dataset.wbAllTimeFilterBound = "1";
      var tf = document.getElementById("wb-all-time-from");
      var tt = document.getElementById("wb-all-time-to");
      var pub = document.getElementById("wb-all-time-publish");
      var upd = document.getElementById("wb-all-time-update");
      function onTimeFilterChange() {
        updateTimeSortHeaderUi();
        if (getSid()) loadDbPage(1);
      }
      if (tf) tf.addEventListener("change", onTimeFilterChange);
      if (tt) tt.addEventListener("change", onTimeFilterChange);
      if (pub) pub.addEventListener("change", onTimeFilterChange);
      if (upd) upd.addEventListener("change", onTimeFilterChange);
    }
    bindTimeFilterReload();

    function runListSearch() {
      if (!getSid()) {
        showMsg("err", "请先在左侧栏选择店铺");
        return;
      }
      loadDbPage(1, "");
    }
    function clearListSearch() {
      var inp = document.getElementById("wb-all-nmid");
      if (inp) inp.value = "";
      if (!getSid()) return;
      loadDbPage(1, "");
    }
    var searchBtn = document.getElementById("wb-all-search-btn");
    if (searchBtn) {
      searchBtn.addEventListener("click", function () {
        runListSearch();
      });
    }
    var searchCancelBtn = document.getElementById("wb-all-search-cancel");
    if (searchCancelBtn) {
      searchCancelBtn.addEventListener("click", function () {
        clearListSearch();
      });
    }
    var nmidInp = document.getElementById("wb-all-nmid");
    if (nmidInp) {
      nmidInp.addEventListener("keydown", function (ev) {
        if (ev.key === "Enter") {
          ev.preventDefault();
          runListSearch();
        }
      });
    }
    var sortPriceHdr = document.getElementById("wb-all-sort-price");
    if (sortPriceHdr) {
      sortPriceHdr.addEventListener("click", function () {
        if (state.loading) return;
        if (!getSid()) return;
        state.sortTime = null;
        if (!state.sortPrice) state.sortPrice = "asc";
        else if (state.sortPrice === "asc") state.sortPrice = "desc";
        else state.sortPrice = null;
        updatePriceSortHeaderUi();
        loadDbPage(1, "");
      });
    }

    var sortTimeHdr = document.getElementById("wb-all-sort-time");
    if (sortTimeHdr) {
      sortTimeHdr.addEventListener("click", function () {
        if (state.loading) return;
        if (!getSid()) return;
        state.sortPrice = null;
        /* 默认已是 sort_time=desc（新→旧），原逻辑「desc → else → null」首次点击像无响应；改为 desc→asc→null→desc */
        if (state.sortTime === "desc") state.sortTime = "asc";
        else if (state.sortTime === "asc") state.sortTime = null;
        else state.sortTime = "desc";
        updatePriceSortHeaderUi();
        loadDbPage(1, "");
      });
    }

    var syncBtn = document.getElementById("wb-all-sync");
    if (syncBtn) {
      syncBtn.addEventListener("click", function () {
        syncProducts();
      });
    }
    var stockSyncBtn = document.getElementById("wb-all-stock-sync");
    if (stockSyncBtn) {
      stockSyncBtn.addEventListener("click", function () {
        syncStockProducts();
      });
    }
    var priceSyncBtn = document.getElementById("wb-all-price-sync");
    if (priceSyncBtn) {
      priceSyncBtn.addEventListener("click", function () {
        syncPriceProducts();
      });
    }
    var syncAllBtn = document.getElementById("wb-all-sync-all");
    if (syncAllBtn) {
      syncAllBtn.addEventListener("click", function () {
        syncAllProductsSequential();
      });
    }
    var delBtn = document.getElementById("wb-all-delete");
    if (delBtn) {
      delBtn.addEventListener("click", function () {
        deleteSelectedProducts();
      });
    }
    var batchTagsBtn = document.getElementById("wb-all-batch-tags");
    if (batchTagsBtn) {
      batchTagsBtn.addEventListener("click", function () {
        openBatchSetTagsModal();
      });
    }
    var batchEditOpenBtn = document.getElementById("wb-all-batch-edit");
    if (batchEditOpenBtn) {
      batchEditOpenBtn.addEventListener("click", function () {
        openAllProductsBatchEditModal();
      });
    }
    var cloneInBatchEditBtn = document.getElementById("wb-all-be-clone-to-collect");
    if (cloneInBatchEditBtn) {
      cloneInBatchEditBtn.addEventListener("click", function () {
        submitCloneFromBatchEdit();
      });
    }
    var batchEditApply = document.getElementById("wb-all-be-confirm");
    if (batchEditApply) {
      batchEditApply.addEventListener("click", function () {
        submitAllProductsBatchEdit();
      });
    }
    var batchTagApply = document.getElementById("wb-all-batch-tag-apply");
    if (batchTagApply) {
      batchTagApply.addEventListener("click", function () {
        applyBatchSetTags();
      });
    }
    var batchTagClear = document.getElementById("wb-all-batch-tag-clear");
    if (batchTagClear) {
      batchTagClear.addEventListener("click", function () {
        clearBatchSetTags();
      });
    }
    var batchTagModalEl = document.getElementById("wb-all-batch-tag-modal");
    if (batchTagModalEl) {
      batchTagModalEl.addEventListener("hidden.bs.modal", function () {
        var b = document.getElementById("wb-all-batch-tag-apply");
        if (b) b.disabled = false;
        var c = document.getElementById("wb-all-batch-tag-clear");
        if (c) c.disabled = false;
        var m = document.getElementById("wb-all-batch-tag-msg");
        if (m) {
          m.className = "alert py-2 px-3 small mb-0 mt-2 d-none";
          m.textContent = "";
        }
      });
      batchTagModalEl.querySelectorAll("[data-bs-dismiss='modal']").forEach(function (btn) {
        btn.addEventListener("click", function () {
          wbAllBatchTagModalHide(batchTagModalEl);
        });
      });
    }
    if (document.documentElement.dataset.wbAllBatchTagEscBound !== "1") {
      document.documentElement.dataset.wbAllBatchTagEscBound = "1";
      document.addEventListener("keydown", function (ev) {
        if (ev.key !== "Escape") return;
        if (wbAllBootstrapModalCtor()) return;
        var mel = document.getElementById("wb-all-batch-tag-modal");
        if (mel && mel.classList.contains("show")) wbAllBatchTagModalHide(mel);
        var melBe = document.getElementById("wb-all-batch-edit-modal");
        if (melBe && melBe.classList.contains("show")) wbAllBatchEditModalHide(melBe);
      });
    }
    var batchEditModalEl = document.getElementById("wb-all-batch-edit-modal");
    if (batchEditModalEl) {
      batchEditModalEl.addEventListener("hidden.bs.modal", function () {
        var b = document.getElementById("wb-all-be-confirm");
        if (b) b.disabled = false;
      });
    }

    var firstBtn = document.getElementById("wb-all-first");
    if (firstBtn) {
      firstBtn.addEventListener("click", function () {
        loadDbPage(1);
      });
    }

    function onAllProductsPrevPage() {
      if (state.loading) return;
      if (state.dbPage > 1) loadDbPage(state.dbPage - 1);
    }
    function onAllProductsNextPage() {
      if (state.loading) return;
      if (state.dbPage * state.dbPageSize < state.dbTotal) loadDbPage(state.dbPage + 1);
    }
    var prevBtn = document.getElementById("wb-all-prev");
    if (prevBtn) prevBtn.addEventListener("click", onAllProductsPrevPage);

    var nextBtn = document.getElementById("wb-all-next");
    if (nextBtn) nextBtn.addEventListener("click", onAllProductsNextPage);

    var psSel = document.getElementById("wb-all-page-size");
    if (psSel) {
      psSel.addEventListener("change", function () {
        state.dbPageSize = getDbPageSize();
        if (state.loaded && getSid()) loadDbPage(1);
      });
    }
  }

  function init() {
    if (typeof WbSmCategoryFilter !== "undefined") {
      wbAllCat = WbSmCategoryFilter.mount({
        authFetch: authFetch,
        redirectToLogin: redirectLogin,
        onApply: function () {
          state.dbPage = 1;
          if (getSid()) loadDbPage(1, "");
        },
      });
      wbAllCat.bind();
    }
    bind();
    updatePriceSortHeaderUi();
    if (typeof WbGlobalShop !== "undefined") {
      WbGlobalShop.whenReady(function () {
        loadWhFilterOptions();
        updatePager();
        updatePriceSortHeaderUi();
        syncAllProductsSortHeaderDisabled();
      });
    } else {
      updatePager();
      updatePriceSortHeaderUi();
      syncAllProductsSortHeaderDisabled();
    }
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
