/**
 * 选品市场：view=all，勾选批量认领、过滤已归集
 */
(function () {
  "use strict";

  /**
   * true：第 1 页不请求 count_only（总条数显示「统计中」）。
   * false：第 1 页额外请求总数（远程库 COUNT 可能较慢，与列表同条件）。
   */
  var SM_SKIP_TOTAL_COUNT = false;

  /**
   * true：忽略「过滤已归集」勾选，请求不传 hide_imported（仅排查用）。
   * false：勾选时传 hide_imported=1，与后端 NOT EXISTS 一致。
   */
  var SM_SKIP_HIDE_IMPORTED_FOR_REQUEST = false;

  /**
   * true：omit_wh_display=1，发货仓列不查目录（快）。
   * false：正常解析并发货仓展示文案。
   */
  var SM_OMIT_WH_DISPLAY = false;

  var COLSPAN = 7;

  function formatSourceImtId(row) {
    var v = row && row.imt_id;
    if (v == null || v === "") return "—";
    var n = parseInt(String(v), 10);
    return !isNaN(n) ? String(n) : "—";
  }

  /** 有效上家 imt 才参与合并；无效则返回 null（该行独立展示） */
  function imtGroupKey(it) {
    var v = it && it.imt_id;
    var n = parseInt(String(v != null ? v : ""), 10);
    if (!isNaN(n) && n > 0) return "imt:" + n;
    return null;
  }

  function countImtOccurrencesOnPage(items) {
    var m = {};
    var i, g;
    for (i = 0; i < items.length; i++) {
      g = imtGroupKey(items[i]);
      if (!g) continue;
      m[g] = (m[g] || 0) + 1;
    }
    return m;
  }

  /**
   * 合并显示时：勾选代表行视为选中本页内该上家 imt 的全部 nm（与采集发布一致）。
   */
  function expandNmIdsByImtMergeOnPageSm(checkedInts, pageItems, mergeOn) {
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
    var takeImt = {};
    for (j = 0; j < pageItems.length; j++) {
      var row = pageItems[j];
      var nm =
        row && row.nm_id != null ? parseInt(String(row.nm_id), 10) : NaN;
      if (isNaN(nm) || nm <= 0 || !checked[nm]) continue;
      var g = imtGroupKey(row);
      if (g) takeImt[g] = true;
    }
    var out = [];
    var seen = {};
    for (j = 0; j < pageItems.length; j++) {
      var r2 = pageItems[j];
      var n2 =
        r2 && r2.nm_id != null ? parseInt(String(r2.nm_id), 10) : NaN;
      if (isNaN(n2) || n2 <= 0) continue;
      var g2 = imtGroupKey(r2);
      if (g2 && takeImt[g2]) {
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

  /** @returns {{ it: object, mergeExtra: number }[]} */
  function itemsForDisplay() {
    var items = state.items;
    if (!state.frontendMergeImt) {
      return items.map(function (it) {
        return { it: it, mergeExtra: 0 };
      });
    }
    var counts = countImtOccurrencesOnPage(items);
    var seen = {};
    var out = [];
    var i, it, g, c;
    for (i = 0; i < items.length; i++) {
      it = items[i];
      g = imtGroupKey(it);
      if (g) {
        if (seen[g]) continue;
        seen[g] = true;
        c = counts[g] || 1;
        out.push({ it: it, mergeExtra: Math.max(0, c - 1) });
      } else {
        out.push({ it: it, mergeExtra: 0 });
      }
    }
    return out;
  }

  /** 发货仓：有译文/地址用文案；无则显示 wh_id（与弹层 office_id 同源的可读 id） */
  function formatWarehouseCell(it) {
    var t = it && it.warehouse_region != null ? String(it.warehouse_region).trim() : "";
    if (t) return t;
    var wid = it && it.warehouse_wh_id;
    var n = parseInt(String(wid != null ? wid : ""), 10);
    if (!isNaN(n) && n > 0) return String(n);
    return "—";
  }

  var SM_WH_VISIBLE_CHARS = 6;

  /** 发货仓单元格：默认最多 6 个 Unicode 字符，超出加 …；全文仅浏览器 title 悬停提示，格内不展开 */
  function warehouseCellHtml(it) {
    var full = formatWarehouseCell(it);
    var chars = Array.from(full);
    if (full === "—" || chars.length <= SM_WH_VISIBLE_CHARS) {
      return '<span class="sm-wh-cell sm-wh-single">' + esc(full) + "</span>";
    }
    var short = chars.slice(0, SM_WH_VISIBLE_CHARS).join("") + "…";
    return (
      '<span class="sm-wh-cell sm-wh-truncated" title="' +
      esc(full) +
      '" aria-label="' +
      esc(full) +
      '">' +
      esc(short) +
      "</span>"
    );
  }

  var state = {
    page: 1,
    pageSize: 20,
    total: 0,
    /** 是否已从接口得到准确 total（第 1 页会并行 count_only，未返回前为 false） */
    totalKnown: false,
    items: [],
    loading: false,
    error: "",
    hideImported: false,
    /** 选品市场：优先 warehouse_office_id；否则 warehouse_name（旧兼容） */
    warehouseOfficeId: 0,
    warehouseName: "",
    warehouseChipLabel: "",
    batchBusy: false,
    loadSeq: 0,
    /** 选品列表排序：pk=主键倒序（快，默认）；time_desc/time_asc=按采集时间（仅手动点三角） */
    timeSort: "pk",
    /** 前端合并：本页已加载数据后，按相同 imt_id 只显示首行（不请求后端） */
    frontendMergeImt: false,
  };

  function authPageNext() {
    var parts = (location.pathname || "").split("/");
    return parts[parts.length - 1] || "selection-market.html";
  }

  function redirectToLogin() {
    if (typeof WbSession !== "undefined") WbSession.clear();
    location.replace("/login.html?next=" + encodeURIComponent(location.pathname + location.search));
  }

  function esc(s) {
    return WbWebUtils.esc(s);
  }

  /** 人民币参考价展示：固定两位小数（与采集发布列表一致） */
  function formatFinalPriceCny(v) {
    var n = Number(v);
    if (!isFinite(n) || n <= 0) return "";
    return n.toFixed(2);
  }

  function authFetch(url, options) {
    return fetch(url, typeof WbSession !== "undefined" ? WbSession.withAuth(options || {}) : options || {});
  }

  function enabledCheckboxes() {
    var tbody = document.getElementById("sm-tbody");
    if (!tbody) return [];
    return Array.prototype.slice.call(tbody.querySelectorAll("input.sm-row-cb:not(:disabled)"));
  }

  function syncSelectAllHeader() {
    var head = document.getElementById("sm-select-all");
    if (!head) return;
    var boxes = enabledCheckboxes();
    if (!boxes.length) {
      head.checked = false;
      head.indeterminate = false;
      return;
    }
    var n = boxes.filter(function (b) {
      return b.checked;
    }).length;
    head.checked = n === boxes.length;
    head.indeterminate = n > 0 && n < boxes.length;
  }

  function updateBatchButton() {
    var btn = document.getElementById("sm-batch-import");
    if (!btn) return;
    if (state.batchBusy) {
      btn.disabled = true;
      return;
    }
    var eff = selectedNmIds().length;
    btn.disabled = eff < 1;
  }

  function setAllRowChecks(checked) {
    var tbody = document.getElementById("sm-tbody");
    if (!tbody) return;
    tbody.querySelectorAll("input.sm-row-cb:not(:disabled)").forEach(function (b) {
      b.checked = !!checked;
    });
    syncSelectAllHeader();
    updateBatchButton();
  }

  function smRowTrHtml(it, mergeExtra) {
    var extra = mergeExtra != null ? mergeExtra : 0;
    var can = it.can_batch_collect === true;
    var nm = it.nm_id != null ? String(it.nm_id) : "";
    var sku = it.sku != null ? String(it.sku) : nm;
    var title = it.title != null ? String(it.title) : "";
    var thumb = it.thumb != null ? String(it.thumb).trim() : "";
    var thumbHtml = WbWebUtils.productThumbHtml(thumb, title);
    var titleHtml = WbWebUtils.productTitleLinkHtml(title, nm);
    var cb =
      "<input type='checkbox' class='sm-row-cb sm-table-native-cb' data-nm='" +
      esc(nm) +
      "' " +
      (can ? "" : "disabled ") +
      "/>";
    return (
      '<tr data-sm-rep-nm="' +
      esc(nm) +
      '">' +
      "<td class='text-center'>" +
      cb +
      "</td>" +
      '<td class="text-start" style="max-width:420px">' +
      '<div class="d-flex align-items-start">' +
      thumbHtml +
      '<div class="flex-fill ms-2">' +
      '<div class="text-start mb-0 multi-text-truncate collect-product-title" style="max-width:300px">' +
      titleHtml +
      "</div>" +
      '<div class="text-start small">SKU: ' +
      esc(sku) +
      '</div><div class="text-start small text-muted mt-1"><i class="fa fa-object-group me-1" aria-hidden="true"></i>上家 imt: ' +
      esc(formatSourceImtId(it)) +
      "</div>" +
      (extra > 0
        ? '<div class="text-start small text-primary mt-1 sm-merge-fold-hint">本页同 imt 另 ' +
          esc(String(extra)) +
          " 条已折叠；勾选本行即选中本页该 imt 全部 SKU。点表头「恢复全部行」可展开逐条勾选。</div>"
        : "") +
      "</div></div></td>" +
      "<td>" +
      esc(WbWebUtils.resolveSubjectDisplay(it)) +
      "</td>" +
      '<td class="sm-wh-td">' + warehouseCellHtml(it) + "</td>" +
      "<td>" +
      esc(it.collect_origin != null && it.collect_origin !== "" ? it.collect_origin : "—") +
      "</td>" +
      "<td>" +
      '<div class="fw-semibold">' +
      esc(
        it.collect_price_display != null && it.collect_price_display !== ""
          ? it.collect_price_display
          : it.price_display || "—"
      ) +
      "</div>" +
      (it.collect_price_cny != null && it.collect_price_cny !== ""
        ? '<div class="small text-danger">¥' + esc(formatFinalPriceCny(it.collect_price_cny)) + "</div>"
        : '<div class="small text-muted">—</div>') +
      "</td>" +
      "<td>" +
      esc(it.time || "") +
      "</td>" +
      "</tr>"
    );
  }

  function render() {
    var tbody = document.getElementById("sm-tbody");
    var pageInfo = document.getElementById("sm-page-info");
    var prev = document.getElementById("sm-prev");
    var next = document.getElementById("sm-next");
    if (!tbody || !pageInfo || !prev || !next) return;

    if (state.loading) {
      tbody.innerHTML =
        '<tr><td colspan="' +
        COLSPAN +
        '" class="p-0">' +
        '<div class="wb-state wb-state--loading">' +
        '<div class="wb-state__icon" aria-hidden="true"></div>' +
        '<div class="wb-state__title">正在加载数据</div>' +
        "</div></td></tr>";
      pageInfo.textContent = "加载中…";
      prev.disabled = true;
      next.disabled = true;
      syncSmFrontendMergeBtn();
      return;
    }
    if (state.error) {
      tbody.innerHTML =
        '<tr><td colspan="' +
        COLSPAN +
        '" class="p-0">' +
        '<div class="wb-state wb-state--error">' +
        '<div class="wb-state__icon" aria-hidden="true">!</div>' +
        '<div class="wb-state__title">加载失败</div>' +
        '<div class="wb-state__desc">' +
        esc(state.error) +
        "</div></div></td></tr>";
      pageInfo.textContent = "加载失败";
      prev.disabled = true;
      next.disabled = true;
      syncSmFrontendMergeBtn();
      return;
    }

    var disp = itemsForDisplay();
    if (!state.items.length) {
      tbody.innerHTML =
        '<tr><td colspan="' +
        COLSPAN +
        '" class="p-0">' +
        '<div class="wb-state wb-state--empty">' +
        '<div class="wb-state__icon" aria-hidden="true">○</div>' +
        '<div class="wb-state__title">暂无数据</div>' +
        '<div class="wb-state__desc">换个筛选条件或清除已选类目/仓库后重试</div>' +
        "</div></td></tr>";
    } else {
      tbody.innerHTML = disp
        .map(function (row) {
          return smRowTrHtml(row.it, row.mergeExtra);
        })
        .join("");
    }

    var from =
      state.items.length === 0 ? 0 : (state.page - 1) * state.pageSize + 1;
    var to = (state.page - 1) * state.pageSize + state.items.length;
    var mergeNote =
      state.frontendMergeImt && state.items.length
        ? " · 合并视图 " + disp.length + " 行（本页 " + state.items.length + " 条 SKU）"
        : "";
    if (state.totalKnown) {
      to = Math.min(state.page * state.pageSize, state.total);
      pageInfo.textContent =
        "显示第 " + from + " 到第 " + to + " 条，共 " + state.total + " 条" + mergeNote;
    } else {
      pageInfo.textContent =
        "显示第 " + from + " 到第 " + to + " 条，共 … 条（统计中）" + mergeNote;
    }

    var totalPages;
    if (state.totalKnown) {
      totalPages = Math.max(1, Math.ceil(state.total / state.pageSize));
    } else {
      totalPages = Math.max(
        1,
        state.page + (state.items.length >= state.pageSize ? 1 : 0)
      );
    }
    prev.disabled = state.page <= 1;
    next.disabled = state.totalKnown
      ? state.page >= totalPages
      : state.items.length < state.pageSize;

    syncSelectAllHeader();
    updateBatchButton();
    syncTimeSortHeader();
    syncSmFrontendMergeBtn();
  }

  function syncSmFrontendMergeBtn() {
    var btn = document.getElementById("sm-frontend-merge-imt-btn");
    if (!btn) return;
    btn.disabled = state.loading;
    btn.textContent = state.frontendMergeImt ? "恢复全部行" : "合并同类SKU";
    btn.setAttribute("aria-pressed", state.frontendMergeImt ? "true" : "false");
    btn.classList.toggle("active", state.frontendMergeImt);
  }

  var smCatApi =
    typeof WbSmCategoryFilter !== "undefined"
      ? WbSmCategoryFilter.mount({
          authFetch: authFetch,
          redirectToLogin: redirectToLogin,
          onApply: function () {
            state.page = 1;
            load();
          },
        })
      : null;

  /**
   * Seerfar 官网抓包：categoryIds 为一维字符串数组，如 ["1590","1444","811"]；
   * 与返回里 categoryInfo.fullCategoryId（根→叶路径）不同，请求不要发 [[路径],[路径]]。
   * 选品叶子 subject id 直接 String 化写入即可（与官网多选类目 id 列表一致）。
   */
  function sfDedupeCategoryIdStrings(ids) {
    var seen = Object.create(null);
    var out = [];
    var i;
    var s;
    for (i = 0; i < ids.length; i++) {
      s = ids[i];
      if (s === "" || s == null) continue;
      if (seen[s]) continue;
      seen[s] = true;
      out.push(s);
    }
    return out;
  }

  var sfCatApi = null;
  if (typeof WbSmCategoryFilter !== "undefined") {
    sfCatApi = WbSmCategoryFilter.mount({
      prefix: "sf",
      authFetch: authFetch,
      redirectToLogin: redirectToLogin,
      onApply: function () {
        var inp = document.getElementById("sf-category-ids");
        if (!inp || !sfCatApi) return;
        var ids = sfCatApi.getSelectedLeafIds();
        if (!ids.length) {
          inp.value = "";
          return;
        }
        var sorted = ids.slice().sort(function (a, b) {
          return a - b;
        });
        var flat = sfDedupeCategoryIdStrings(sorted.map(String));
        inp.value = JSON.stringify(flat);
      },
    });
  }

  var whApi =
    typeof WbSmWarehouseFilter !== "undefined"
      ? WbSmWarehouseFilter.mount({
          authFetch: authFetch,
          esc: esc,
          redirectToLogin: redirectToLogin,
          getChipText: function () {
            if (state.warehouseOfficeId > 0) {
              return state.warehouseChipLabel || state.warehouseName;
            }
            return state.warehouseName;
          },
          applyWarehouseSelection: function (sel) {
            var oid = parseInt(String(sel && sel.officeId != null ? sel.officeId : 0), 10);
            state.warehouseOfficeId = !isNaN(oid) && oid > 0 ? oid : 0;
            state.warehouseName = String((sel && sel.name) || "").trim();
            state.warehouseChipLabel = String(
              (sel && (sel.chipLabel != null ? sel.chipLabel : sel.label)) || state.warehouseName || ""
            ).trim();
          },
          clearWarehouseSelection: function () {
            state.warehouseOfficeId = 0;
            state.warehouseName = "";
            state.warehouseChipLabel = "";
          },
          onApplied: function () {
            state.page = 1;
            load();
          },
        })
      : null;

  function appendSmSortParams(q) {
    if (state.timeSort === "time_desc") {
      q += "&sm_created_sort=desc";
    } else if (state.timeSort === "time_asc") {
      q += "&sm_created_sort=asc";
    } else {
      q += "&sm_pk_order=1";
    }
    return q;
  }

  function syncTimeSortHeader() {
    var btnAsc = document.getElementById("sm-sort-time-asc");
    var btnDesc = document.getElementById("sm-sort-time-desc");
    if (!btnAsc || !btnDesc) return;
    btnAsc.classList.toggle("is-active", state.timeSort === "time_asc");
    btnDesc.classList.toggle("is-active", state.timeSort === "time_desc");
    btnAsc.setAttribute("aria-pressed", state.timeSort === "time_asc" ? "true" : "false");
    btnDesc.setAttribute("aria-pressed", state.timeSort === "time_desc" ? "true" : "false");
  }

  function listUrl() {
    var q =
      "/api/collected-products?view=all&scope=all_accounts&page=" +
      encodeURIComponent(String(state.page)) +
      "&page_size=" +
      encodeURIComponent(String(state.pageSize)) +
      "&omit_total=1";
    if (!SM_SKIP_HIDE_IMPORTED_FOR_REQUEST && state.hideImported) q += "&hide_imported=1";
    if (SM_OMIT_WH_DISPLAY) q += "&omit_wh_display=1";
    q = appendSmSortParams(q);
    if (state.warehouseOfficeId > 0) {
      q += "&warehouse_office_id=" + encodeURIComponent(String(state.warehouseOfficeId));
    } else if (state.warehouseName && String(state.warehouseName).trim() !== "") {
      q += "&warehouse_name=" + encodeURIComponent(String(state.warehouseName).trim());
    }
    return smCatApi ? smCatApi.appendSubjectIdsToUrl(q) : q;
  }

  function countUrl() {
    var q =
      "/api/collected-products?view=all&scope=all_accounts&count_only=1&page=1&page_size=1";
    if (!SM_SKIP_HIDE_IMPORTED_FOR_REQUEST && state.hideImported) q += "&hide_imported=1";
    if (SM_OMIT_WH_DISPLAY) q += "&omit_wh_display=1";
    q = appendSmSortParams(q);
    if (state.warehouseOfficeId > 0) {
      q += "&warehouse_office_id=" + encodeURIComponent(String(state.warehouseOfficeId));
    } else if (state.warehouseName && String(state.warehouseName).trim() !== "") {
      q += "&warehouse_name=" + encodeURIComponent(String(state.warehouseName).trim());
    }
    return smCatApi ? smCatApi.appendSubjectIdsToUrl(q) : q;
  }

  function load() {
    state.loading = true;
    state.error = "";
    var seq = ++state.loadSeq;
    var needCount = state.page === 1;
    if (needCount) {
      state.totalKnown = false;
    }
    render();

    function fetchTotalAfterList() {
      if (!needCount) return;
      authFetch(countUrl(), {})
        .then(function (r) {
          if (r.status === 401) {
            redirectToLogin();
            return Promise.reject(new Error("401"));
          }
          if (r.status === 503) {
            return Promise.reject(new Error("503"));
          }
          if (!r.ok) throw new Error("HTTP " + r.status);
          return r.json();
        })
        .then(function (data) {
          if (seq !== state.loadSeq) return;
          if (data && data.ok && typeof data.total === "number" && !isNaN(data.total)) {
            state.total = data.total;
            state.totalKnown = true;
            var tp = Math.max(1, Math.ceil(state.total / state.pageSize));
            if (state.page > tp) state.page = tp;
            render();
          }
        })
        .catch(function (e) {
          if (e && e.message === "401") return;
          if (seq !== state.loadSeq) return;
          // count 失败时不改 totalKnown/total，保留旧值继续用 items.length 判断翻页
          render();
        });
    }

    authFetch(listUrl(), {})
      .then(function (r) {
        if (r.status === 401) {
          redirectToLogin();
          return Promise.reject(new Error("401"));
        }
        if (r.status === 503) {
          return r.json().then(function (d) {
            throw new Error((d && d.error) || "数据库暂时不可用，请稍后重试");
          }, function () {
            throw new Error("数据库暂时不可用，请稍后重试");
          });
        }
        if (!r.ok) throw new Error("HTTP " + r.status);
        return r.json();
      })
      .then(function (data) {
        if (seq !== state.loadSeq) return;
        state.loading = false;
        if (!data || !data.ok) {
          state.error = (data && data.error) || "接口返回失败";
          state.items = [];
          // 不重置 total/totalKnown，保留已知翻页状态
        } else {
          state.items = Array.isArray(data.items) ? data.items : [];
          if (typeof data.total === "number" && !isNaN(data.total)) {
            state.total = data.total;
            state.totalKnown = true;
          }
          if (state.totalKnown) {
            var tp2 = Math.max(1, Math.ceil(state.total / state.pageSize));
            if (state.page > tp2) state.page = tp2;
          }
        }
        render();
        if (!SM_SKIP_TOTAL_COUNT) {
          fetchTotalAfterList();
        }
      })
      .catch(function (e) {
        if (seq !== state.loadSeq) return;
        state.loading = false;
        if (e && e.message === "401") return;
        state.error = e.message || String(e);
        state.items = [];
        // 不重置 total/totalKnown，保留已知翻页状态，避免"共 0 条"误导
        render();
      });
  }

  function selectedNmIds() {
    var raw = enabledCheckboxes()
      .filter(function (b) {
        return b.checked;
      })
      .map(function (b) {
        return parseInt(b.getAttribute("data-nm"), 10);
      })
      .filter(function (n) {
        return !isNaN(n) && n > 0;
      });
    return expandNmIdsByImtMergeOnPageSm(raw, state.items, state.frontendMergeImt);
  }

  function batchImport() {
    var ids = selectedNmIds();
    if (!ids.length || state.batchBusy) return;
    state.batchBusy = true;
    updateBatchButton();
    authFetch("/api/collected-products/batch-import-from-market", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ nm_ids: ids }),
    })
      .then(function (r) {
        if (r.status === 401) {
          redirectToLogin();
          return Promise.reject(new Error("401"));
        }
        return r.json().then(function (data) {
          return { ok: r.ok, data: data };
        });
      })
      .then(function (res) {
        state.batchBusy = false;
        var data = res.data || {};
        if (!res.ok || !data.ok) {
          alert((data && data.error) || "批量认领失败");
          return;
        }
        var st = data.stats || {};
        var msg =
          "新增 " +
          (st.imported != null ? st.imported : 0) +
          " 条；已在采集箱跳过 " +
          (st.skipped_exists != null ? st.skipped_exists : 0) +
          "；总表无此 nm " +
          (st.skipped_not_found != null ? st.skipped_not_found : 0);
        alert(msg);
        setAllRowChecks(false);
        load();
      })
      .catch(function (e) {
        state.batchBusy = false;
        if (e && e.message === "401") return;
        alert(e.message || String(e));
        updateBatchButton();
      });
  }

  /**
   * 表头全选：Qt WebEngine 下部分版本对 thead 内 checkbox 不派发 change，但原生已勾上；
   * 仅用 change 时 tbody 不同步。补充 input + click 后 setTimeout(0) 再读 master.checked（与 Chromium 讨论一致）。
   */
  function bindSmTableSelectAllOnce() {
    var table = document.getElementById("sm-table");
    var master = document.getElementById("sm-select-all");
    if (!table || !master || table.dataset.smSelectAllBound === "1") return;
    table.dataset.smSelectAllBound = "1";

    function applyMasterToRows() {
      var tbody = document.getElementById("sm-tbody");
      if (!tbody) return;
      var on = !!master.checked;
      tbody.querySelectorAll("input.sm-row-cb:not(:disabled)").forEach(function (b) {
        b.checked = on;
      });
      master.indeterminate = false;
      updateBatchButton();
    }

    master.addEventListener("change", applyMasterToRows);
    master.addEventListener("input", applyMasterToRows);
    master.addEventListener("click", function () {
      window.setTimeout(applyMasterToRows, 0);
    });

    table.addEventListener("change", function (e) {
      var t = e.target;
      if (t && t.classList && t.classList.contains("sm-row-cb")) {
        syncSelectAllHeader();
        updateBatchButton();
      }
    });
  }

  function bindSmPageSizeSimple() {
    if (typeof WbSimpleSelect !== "undefined" && WbSimpleSelect.bindHiddenInputMenu) {
      WbSimpleSelect.bindHiddenInputMenu({
        hiddenId: "sm-page-size",
        btnId: "sm-page-size-btn",
        menuId: "sm-page-size-menu",
      });
    }
  }

  /** 与采集发布顶栏 Tab 一致：刷新后恢复上次选中的主视图 */
  var WB_SM_MAIN_TAB_STORAGE_KEY = "wb_selection_market_main_tab_v1";

  function readStoredSmMainTab() {
    try {
      var v = localStorage.getItem(WB_SM_MAIN_TAB_STORAGE_KEY);
      if (v === "market" || v === "seerfar") return v;
    } catch (e) {}
    return "market";
  }

  function persistSmMainTab(which) {
    if (which !== "market" && which !== "seerfar") return;
    try {
      localStorage.setItem(WB_SM_MAIN_TAB_STORAGE_KEY, which);
    } catch (e) {}
  }

  /** 精选市场 / 第三方选品（Seerfar）主标签切换 */
  function setSmMainTab(which) {
    var w = which === "seerfar" ? "seerfar" : "market";
    persistSmMainTab(w);
    var market = document.getElementById("sm-panel-market");
    var seerfar = document.getElementById("sm-panel-seerfar");
    var tabM = document.getElementById("sm-tab-market");
    var tabS = document.getElementById("sm-tab-seerfar");
    var isMarket = w === "market";
    if (market) market.classList.toggle("d-none", !isMarket);
    if (seerfar) seerfar.classList.toggle("d-none", isMarket);
    if (tabM) {
      tabM.classList.toggle("active", isMarket);
      tabM.setAttribute("aria-selected", isMarket ? "true" : "false");
    }
    if (tabS) {
      tabS.classList.toggle("active", !isMarket);
      tabS.setAttribute("aria-selected", !isMarket ? "true" : "false");
    }
    if (!isMarket && typeof window.sfSyncFulfillmentOptionsToSellerType === "function") {
      window.sfSyncFulfillmentOptionsToSellerType();
    }
  }

  function bindSmMainTabsOnce() {
    var root = document.querySelector(".wb-sm-main-tabs");
    if (!root || root.dataset.smMainTabsBound === "1") return;
    root.dataset.smMainTabsBound = "1";
    root.addEventListener("click", function (e) {
      var btn = e.target && e.target.closest && e.target.closest("[data-sm-main-tab]");
      if (!btn || !root.contains(btn)) return;
      var w = btn.getAttribute("data-sm-main-tab");
      if (w === "market" || w === "seerfar") setSmMainTab(String(w));
    });
  }

  function bind() {
    bindSmMainTabsOnce();
    bindSmPageSizeSimple();
    bindSmTableSelectAllOnce();
    var refresh = document.getElementById("sm-refresh");
    var prev = document.getElementById("sm-prev");
    var next = document.getElementById("sm-next");
    var size = document.getElementById("sm-page-size");
    var batch = document.getElementById("sm-batch-import");
    var hide = document.getElementById("sm-hide-imported");
    if (refresh) refresh.addEventListener("click", load);
    if (batch) batch.addEventListener("click", batchImport);
    var mergeBtn = document.getElementById("sm-frontend-merge-imt-btn");
    if (mergeBtn) {
      mergeBtn.addEventListener("click", function () {
        if (state.loading || !state.items.length) return;
        state.frontendMergeImt = !state.frontendMergeImt;
        render();
      });
    }
    if (hide) {
      hide.checked = state.hideImported;
      hide.addEventListener("change", function () {
        state.hideImported = !!hide.checked;
        state.page = 1;
        load();
      });
    }
    if (prev)
      prev.addEventListener("click", function () {
        if (state.page <= 1) return;
        state.page -= 1;
        load();
      });
    if (next)
      next.addEventListener("click", function () {
        state.page += 1;
        load();
      });
    if (size)
      size.addEventListener("change", function () {
        var n = parseInt(String(size.value || "20"), 10);
        state.pageSize = isNaN(n) ? 20 : Math.max(1, Math.min(100, n));
        state.page = 1;
        load();
      });

    var btnSortAsc = document.getElementById("sm-sort-time-asc");
    var btnSortDesc = document.getElementById("sm-sort-time-desc");
    if (btnSortDesc) {
      btnSortDesc.addEventListener("click", function () {
        if (state.timeSort === "time_desc") {
          state.timeSort = "pk";
        } else {
          state.timeSort = "time_desc";
        }
        state.page = 1;
        syncTimeSortHeader();
        load();
      });
    }
    if (btnSortAsc) {
      btnSortAsc.addEventListener("click", function () {
        if (state.timeSort === "time_asc") {
          state.timeSort = "pk";
        } else {
          state.timeSort = "time_asc";
        }
        state.page = 1;
        syncTimeSortHeader();
        load();
      });
    }
    syncTimeSortHeader();
  }

  function init() {
    if (smCatApi) smCatApi.bind();
    if (sfCatApi) sfCatApi.bind();
    if (whApi) whApi.bind();
    bind();
    setSmMainTab(readStoredSmMainTab());
    load();
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
