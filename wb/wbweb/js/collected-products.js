/**
 * WB 采集箱 — 我的采集 / 已编辑 / 批量列队发布（python api_server.py）
 */

(function () {
  "use strict";

  /** 发布请求超时（毫秒）；超时后由服务端标为「发布失败」，原因「超时失败」 */
  var PUBLISH_REQUEST_TIMEOUT_MS = 15 * 60 * 1000;

  function authPageNext() {
    var parts = (location.pathname || "").split("/");
    return parts[parts.length - 1] || "collected-products.html";
  }

  function redirectToLogin() {
    if (typeof WbSession !== "undefined") WbSession.clear();
    location.href = "login.html?next=" + encodeURIComponent(authPageNext());
  }

  var state = {
    collectingItems: [],
    collectingError: null,
    collectingLoading: false,
    collectingTotal: 0,
    collectingPage: 1,
    collectingPageSize: 20,
    total: 0,
    page: 1,
    pageSize: 20,
    items: [],
    error: null,
    loading: false,
    boundShops: [],
    shopNameBySid: {},
    /** 批量价+库存：当前勾选 nm_id 列表（打开弹窗时写入） */
    batchPspNmIds: [],
    batchPspSellerSid: "",
    /** 批量弹窗加载的卖家仓库列表（用于写 claimed_warehouse_name） */
    batchPspWarehouses: [],
    /** 批量价库弹窗来源：draft | edited（成功后刷新对应列表） */
    batchListSource: "edited",
    /** 批量弹窗内勾选商品是否同一 subject_id（用于改品牌） */
    batchPspUniformSubjectId: null,
    /** WB 品牌列表分页：下一页游标（来自接口 next） */
    batchBrandNextCursor: null,
    batchBrandTotal: null,
    /** 发布预设弹窗：nm_ids + extra（如 merge_publish）或 excel 任务 */
    publishPresetDraft: { nmIds: [], extra: {} },
    /** Excel 列队发布 FIFO：队首正在请求，其后「排队中」；队列会写入 localStorage，刷新后恢复 */
    excelPublishQueue: [],
    excelPublishInFlight: false,
    /** 内存缓存：每个 task_id 上一轮的 details（nm_id → {row_ok, seller_nm_id, ...}），用于客户端兜底过滤补发。
        后端新路径也会做同样过滤；这里是防止后端未重启/旧版部署时仍能只发失败子集。*/
    lastPublishDetailsByTask: {},
    /** 本页内按相同上家 imt 折叠（仅前端展示，不请求后端） */
    collectingFrontendMergeImt: false,
    unclaimedFrontendMergeImt: false,
  };

  var EXCEL_PUBLISH_QUEUE_STORAGE_KEY = "wb_excel_publish_queue_v1";

  function persistExcelPublishQueueToStorage() {
    try {
      var q = state.excelPublishQueue || [];
      if (!q.length) {
        localStorage.removeItem(EXCEL_PUBLISH_QUEUE_STORAGE_KEY);
        return;
      }
      localStorage.setItem(EXCEL_PUBLISH_QUEUE_STORAGE_KEY, JSON.stringify(q));
    } catch (e) {}
  }

  /** 批量列队发布：表格上方日志区（#wb-excel-publish-log） */
  function excelPublishLogReset() {
    var el = document.getElementById("wb-excel-publish-log");
    if (el) el.textContent = "";
  }

  function excelPublishLogLine(msg) {
    var el = document.getElementById("wb-excel-publish-log");
    if (!el) return;
    var t = new Date();
    function pad(n) {
      return ("0" + n).slice(-2);
    }
    var ts = pad(t.getHours()) + ":" + pad(t.getMinutes()) + ":" + pad(t.getSeconds());
    el.textContent += "[" + ts + "] " + String(msg || "").trim() + "\n";
    el.scrollTop = el.scrollHeight;
  }

  /** 类目多选筛选（与选品市场同源） */
  var wbCollectedCat = null;
  /** 进页时侧栏店铺若尚未恢复，待 wb-global-shop-ready 后再补拉已编辑（带上 exclude_published_seller_sid） */
  var wbCollectedAwaitShopSidForEdited = false;
  /** 取消上一次「已编辑」列表请求，避免慢响应覆盖新结果 */
  var wbUnclaimedListAbort = null;
  /** Tab 统计：防抖合并短窗口内多次调用，避免「先无类目 1160、再有类目 0」串行覆盖；reqId 丢弃过期响应 */
  var wbTabCountsDebounceTimer = null;
  var wbTabCountsReqId = 0;
  var WB_TAB_COUNTS_DEBOUNCE_MS = 260;
  var WB_TAB_COUNTS_COOLDOWN_MS = 4000;
  var wbTabCountsLastKey = "";
  var wbTabCountsLastAt = 0;

  function globalSellerSid() {
    return typeof WbGlobalShop !== "undefined" ? WbGlobalShop.getSellerSid() : "";
  }

  function globalWarehouseId() {
    return typeof WbGlobalWarehouse !== "undefined" ? WbGlobalWarehouse.getWarehouseId() : "";
  }

  function globalWarehouseName() {
    return typeof WbGlobalWarehouse !== "undefined" ? WbGlobalWarehouse.getWarehouseName() : "";
  }

  function refreshActiveListAfterCategory() {
    state.collectingPage = 1;
    state.page = 1;
    loadActiveTabListFromApi();
  }

  /** 按当前选中的页签拉列表（与 bindStatusRadios change 逻辑一致） */
  function loadActiveTabListFromApi() {
    var t = getActiveTabValue();
    if (t === "0") loadUnclaimedFromApi();
    else if (t === "4") loadCollectingFromApi();
    else if (t === "5") {
      loadExcelTasksPlaceholder();
    } else if (t === "9") {
      activateCollectWbTab();
    }
  }

  function activateCollectWbTab() {
    if (window.WbCollectWb && typeof window.WbCollectWb.activate === "function") {
      try { window.WbCollectWb.activate(); } catch (e) {}
    }
  }
  function deactivateCollectWbTab() {
    if (window.WbCollectWb && typeof window.WbCollectWb.deactivate === "function") {
      try { window.WbCollectWb.deactivate(); } catch (e) {}
    }
  }

  var PANEL_MAP = {
    "9": "wb-collect-wb-content",
    "4": "wb-collecting-content",
    "0": "wb-unclaimed-content",
    "5": "wb-excel-tasks-content",
  };

  /** 顶栏「我的采集 / 已编辑 / 批量列队发布」选中项，刷新或重新进入本页后恢复 */
  var WB_COLLECT_TAB_STORAGE_KEY = "wb_collect_active_tab_v1";

  function readStoredCollectTab() {
    try {
      var v = localStorage.getItem(WB_COLLECT_TAB_STORAGE_KEY);
      if (v && Object.prototype.hasOwnProperty.call(PANEL_MAP, v)) return v;
    } catch (e) {}
    return "";
  }

  function persistCollectActiveTab(tabValue) {
    var v = String(tabValue || "");
    if (!Object.prototype.hasOwnProperty.call(PANEL_MAP, v)) return;
    try {
      localStorage.setItem(WB_COLLECT_TAB_STORAGE_KEY, v);
    } catch (e) {}
  }

  function normalizeStatusRadios(preferredValue) {
    var radios = Array.prototype.slice.call(
      document.querySelectorAll('input[name="wb-collect-status"]')
    );
    if (!radios.length) return "0";

    var validPreferred = Object.prototype.hasOwnProperty.call(PANEL_MAP, String(preferredValue || ""))
      ? String(preferredValue)
      : "";
    var active = validPreferred;
    if (!active) {
      var checked = radios.filter(function (r) {
        return !!r.checked;
      });
      if (checked.length) active = checked[0].value;
    }
    if (!Object.prototype.hasOwnProperty.call(PANEL_MAP, active)) active = "0";

    // 强制单选：修复 WebEngine 恢复表单状态导致多个 radio 同时 checked 的情况
    radios.forEach(function (r) {
      r.checked = r.value === active;
    });
    return active;
  }

  function getActiveTabValue() {
    return normalizeStatusRadios("");
  }

  /** 当前 Tab 对应的每页条数（与全局条控件同步） */
  function getActiveListPageSize() {
    var t = getActiveTabValue();
    if (t === "4") return state.collectingPageSize;
    if (t === "0") return state.pageSize;
    return state.pageSize;
  }

  /** 顶栏：分页摘要 + 上一页/下一页（与当前 Tab 的 state 同步） */
  function updateGlobalPaginationChrome() {
    var summary = document.getElementById("wb-global-pagination-summary");
    var prev = document.getElementById("wb-global-prev");
    var next = document.getElementById("wb-global-next");
    if (!summary || !prev || !next) return;
    var t = getActiveTabValue();
    if (t === "5" || t === "9") {
      summary.textContent = "";
      prev.disabled = true;
      next.disabled = true;
      return;
    }
    if (t === "4") {
      if (state.collectingLoading) {
        summary.textContent = "加载中…";
        prev.disabled = true;
        next.disabled = true;
        return;
      }
      var cPs = Number(state.collectingPageSize || 20);
      var cPg = Number(state.collectingPage || 1);
      var cN = Array.isArray(state.collectingItems) ? state.collectingItems.length : 0;
      var cTotalKnown = typeof state.collectingTotal === "number";
      var cDispN =
        state.collectingFrontendMergeImt && cN > 0
          ? collectedItemsForDisplay(state.collectingItems, true).length
          : cN;
      var cMergeNote =
        state.collectingFrontendMergeImt && cN > 0
          ? " · 合并视图 " + cDispN + " 行（本页 " + cN + " 条 SKU）"
          : "";
      if (!cTotalKnown) {
        var cFromU = cN === 0 ? 0 : (cPg - 1) * cPs + 1;
        var cToU = cN === 0 ? 0 : (cPg - 1) * cPs + cN;
        summary.textContent =
          "显示第 " +
          cFromU +
          " 到第 " +
          cToU +
          " 条（未统计总数；满页表示可能还有下一页）" +
          cMergeNote;
        prev.disabled = cPg <= 1;
        next.disabled = cN < cPs;
        return;
      }
      var cTotal = Number(state.collectingTotal || 0);
      var cFrom = cTotal === 0 ? 0 : (cPg - 1) * cPs + 1;
      var cTo = Math.min(cPg * cPs, cTotal);
      summary.textContent =
        "显示第 " + cFrom + " 到第 " + cTo + " 条，共 " + cTotal + " 条" + cMergeNote;
      var cTp = Math.max(1, Math.ceil(cTotal / cPs));
      prev.disabled = cPg <= 1;
      next.disabled = cPg >= cTp;
      return;
    }
    if (t === "0") {
      if (state.loading) {
        summary.textContent = "加载中…";
        prev.disabled = true;
        next.disabled = true;
        return;
      }
      var uPs = Number(state.pageSize || 20);
      var uPg = Number(state.page || 1);
      var uN = Array.isArray(state.items) ? state.items.length : 0;
      var uTotalKnown = typeof state.total === "number";
      var uDispN =
        state.unclaimedFrontendMergeImt && uN > 0
          ? collectedItemsForDisplay(state.items, true).length
          : uN;
      var uMergeNote =
        state.unclaimedFrontendMergeImt && uN > 0
          ? " · 合并视图 " + uDispN + " 行（本页 " + uN + " 条 SKU）"
          : "";
      if (!uTotalKnown) {
        var uFromU = uN === 0 ? 0 : (uPg - 1) * uPs + 1;
        var uToU = uN === 0 ? 0 : (uPg - 1) * uPs + uN;
        summary.textContent =
          "显示第 " +
          uFromU +
          " 到第 " +
          uToU +
          " 条（未统计总数；满页表示可能还有下一页）" +
          uMergeNote;
        prev.disabled = uPg <= 1;
        next.disabled = uN < uPs;
        return;
      }
      var uTotal = Number(state.total || 0);
      var uFrom = uTotal === 0 ? 0 : (uPg - 1) * uPs + 1;
      var uTo = Math.min(uPg * uPs, uTotal);
      summary.textContent =
        "显示第 " + uFrom + " 到第 " + uTo + " 条，共 " + uTotal + " 条" + uMergeNote;
      var uTp = Math.max(1, Math.ceil(uTotal / uPs));
      prev.disabled = uPg <= 1;
      next.disabled = uPg >= uTp;
      return;
    }
  }

  /** 批量列队 Tab 无分页条；其余 Tab 将「每页」挂到操作行右上锚点 */
  function syncGlobalPageSizeBar() {
    var bar = document.getElementById("wb-global-page-size-bar");
    if (!bar) return;
    var t = getActiveTabValue();
    if (t === "5" || t === "9") {
      bar.classList.add("d-none");
      updateGlobalPaginationChrome();
      return;
    }
    bar.classList.remove("d-none");
    var anchors = {
      "4": document.getElementById("wb-global-page-size-anchor-collecting"),
      "0": document.getElementById("wb-global-page-size-anchor-unclaimed"),
    };
    var host =
      anchors[t] || document.getElementById("wb-global-page-size-host-fallback");
    if (host && bar.parentNode !== host) {
      host.appendChild(bar);
    }
    var lbl = document.getElementById("wb-global-page-size-label");
    if (lbl) {
      lbl.textContent = String(getActiveListPageSize());
    }
    updateGlobalPaginationChrome();
  }

  /** 创建列队任务后：切到「批量列队发布」并刷新列表 */
  function navigateToExcelTasksTab() {
    var radio = document.getElementById("wb-excel-tasks");
    if (radio) radio.checked = true;
    var active = normalizeStatusRadios("5");
    syncStatusButtonsVisual(active);
    var panelId = PANEL_MAP[active];
    Object.keys(PANEL_MAP).forEach(function (k) {
      var panel = document.getElementById(PANEL_MAP[k]);
      if (panel) panel.classList.toggle("d-none", PANEL_MAP[k] !== panelId);
    });
    loadExcelTasksPlaceholder();
    fetchTabCounts();
    syncGlobalPageSizeBar();
    persistCollectActiveTab(active);
  }

  function syncStatusButtonsVisual(activeValue) {
    var labels = Array.prototype.slice.call(
      document.querySelectorAll(
        'label[for^="wb-collect"], label[for="wb-unclaimed"], label[for="wb-excel-tasks"]'
      )
    );
    labels.forEach(function (lb) {
      lb.classList.remove("wb-status-active");
    });
    var idMap = {
      "4": "wb-collecting",
      "0": "wb-unclaimed",
      "5": "wb-excel-tasks",
    };
    var targetId = idMap[String(activeValue || "")] || "";
    if (!targetId) return;
    var tgt = document.querySelector('label[for="' + targetId + '"]');
    if (tgt) tgt.classList.add("wb-status-active");
  }

  function excelPublishQueueIndex(taskId) {
    var tid = String(taskId || "").trim();
    var q = state.excelPublishQueue || [];
    for (var i = 0; i < q.length; i++) {
      if (String((q[i] && q[i].task_id) || "").trim() === tid) {
        return i;
      }
    }
    return -1;
  }

  /** 将 Excel 发布请求加入本页队列，串行调用接口；与后端同用户互斥锁配合，避免多标签挤在一起。 */
  function enqueueExcelTaskPublish(job) {
    var tid = String((job && job.task_id) || "").trim();
    if (!tid) {
      return;
    }
    if (excelPublishQueueIndex(tid) >= 0) {
      window.alert("该任务已在发布队列中，请勿重复加入");
      return;
    }
    state.excelPublishQueue.push(job);
    persistExcelPublishQueueToStorage();
    loadExcelTasksPlaceholder();
    drainExcelPublishQueue();
  }

  function drainExcelPublishQueue() {
    if (state.excelPublishInFlight) {
      return;
    }
    var q = state.excelPublishQueue;
    if (!q || !q.length) {
      return;
    }
    state.excelPublishInFlight = true;
    var job = q[0];
    excelPublishLogReset();
    excelPublishLogLine(
      "队列：开始任务 " +
        job.task_id +
        "（seller_sid=" +
        String(job.seller_sid || "") +
        "，当前队列共 " +
        q.length +
        " 项）"
    );
    var jobBody = {
      task_id: job.task_id,
      seller_sid: job.seller_sid,
      warehouse_id: job.warehouse_id,
      warehouse_name: job.warehouse_name,
      pending_stock_amount: job.pending_stock_amount,
      smart_continue: !!job.smart_continue,
    };

    function excelPublishResultToLog(resp) {
      if (!resp || typeof resp !== "object") return;
      var msg = resp.message != null ? String(resp.message).trim() : "";
      if (msg) excelPublishLogLine(msg);
      var details = Array.isArray(resp.details) ? resp.details : [];
      if (!details.length) return;
      excelPublishLogLine("明细（" + details.length + " 条）：");
      for (var di = 0; di < details.length; di++) {
        var x = details[di];
        var pd =
          x.prices_discount_ok === true
            ? " 折扣OK"
            : x.prices_discount_ok === false
              ? " 折扣失败"
              : "";
        var st =
          x.stock_ok === true
            ? " 库存OK"
            : x.stock_ok === false
              ? " 库存失败"
              : x.seller_nm_id != null
                ? " 库存跳过"
                : "";
        var mg =
          x.media_save_ok === true
            ? " 挂图OK"
            : x.media_save_ok === false
              ? " 挂图失败"
              : "";
        var line =
          "nm " +
          x.nm_id +
          " " +
          (x.row_ok ? "OK" : "失败") +
          " " +
          (x.vendor_code || "") +
          (x.seller_nm_id ? " →卖家nm " + x.seller_nm_id : "") +
          pd +
          st +
          mg +
          (x.row_error ? " " + x.row_error : "");
        excelPublishLogLine(line.slice(0, 1200));
      }
    }

    var tokenUrl =
      "/api/chajian/wb-token?seller_sid=" + encodeURIComponent(String(job.seller_sid || ""));
    excelPublishLogLine("读取店铺 WB API Token…");

    /* 封装"跑一次 prep→run→finish"为一个 promise，便于失败时自动重试一轮（smart_continue）。
       repeat 是 Retry 计数，>=1 即为自动重试轮次，用于避免无限循环。*/
    var savedToken = "";

    /* 客户端兜底过滤：当 smart_continue=true 且内存里有上一轮 details 时，
       从 prep 返回结果里剔除"row_ok=true 且各 stage 未 false"的 nm。
       后端新代码也会做相同过滤；前端这一层是防止后端旧版部署未重启时仍能只跑失败子集。*/
    function applyClientFilterForRetry(prepData, taskId) {
      if (!prepData || !taskId) return prepData;
      if (!prepData.smart_continue) return prepData;
      var prev = state.lastPublishDetailsByTask[taskId];
      if (!prev || typeof prev !== "object") return prepData;
      function stageNotFailed(v) { return v !== false; }
      function fullyOk(s) {
        if (!s || typeof s !== "object") return false;
        if (!s.row_ok) return false;
        if (!stageNotFailed(s.prices_discount_ok)) return false;
        if (!stageNotFailed(s.stock_ok)) return false;
        if (!stageNotFailed(s.media_save_ok)) return false;
        return true;
      }
      var dropped = [];
      function keep(nmId) {
        var snap = prev[String(nmId)] || prev[parseInt(String(nmId), 10)];
        if (snap && fullyOk(snap)) {
          dropped.push(parseInt(String(nmId), 10));
          return false;
        }
        return true;
      }
      var origNmIds = Array.isArray(prepData.nm_ids) ? prepData.nm_ids.slice() : [];
      var filteredNmIds = origNmIds.filter(keep);
      if (filteredNmIds.length === origNmIds.length) return prepData;  // 没可过滤
      var newPrep = Object.assign({}, prepData);
      newPrep.nm_ids = filteredNmIds;
      if (Array.isArray(prepData.work_entries)) {
        newPrep.work_entries = prepData.work_entries.filter(function (e) { return keep(e.nm_id); });
      }
      if (Array.isArray(prepData.cards_batches)) {
        /* 每个 batch 是 {payload, entries}；过滤其 entries，同时从 payload.cards 里剔除对应 variants。*/
        newPrep.cards_batches = prepData.cards_batches.map(function (b) {
          if (!b || !Array.isArray(b.entries)) return b;
          var keepSet = {};
          var newEntries = b.entries.filter(function (en) {
            if (!keep(en.nm_id)) return false;
            keepSet[String(en.nm_id)] = true;
            return true;
          });
          var newPayload = b.payload;
          if (newPayload && Array.isArray(newPayload.cards)) {
            newPayload = Object.assign({}, newPayload);
            newPayload.cards = newPayload.cards.filter(function (card) {
              var vc = card && card.vendorCode ? String(card.vendorCode) : "";
              /* 用 entries 里匹配 vendor/nm_id 是最稳；退而用 vendorCode 逐行比对 */
              for (var i2 = 0; i2 < newEntries.length; i2++) {
                if (String(newEntries[i2].vendor || "") === vc) return true;
              }
              return false;
            });
          }
          return { payload: newPayload, entries: newEntries };
        }).filter(function (b) { return b && Array.isArray(b.entries) && b.entries.length > 0; });
      }
      excelPublishLogLine(
        "前端过滤：跳过上次已完全成功的 " + dropped.length +
          " 个 nm（ids: " + dropped.slice(0, 20).join(", ") +
          (dropped.length > 20 ? ", …" : "") + "）"
      );
      return newPrep;
    }

    function runOnePublishRound(bodyForPrep, repeat) {
      return postJson("/api/excel-tasks/publish-prep", bodyForPrep)
        .then(function (prepRes) {
          if (!prepRes.ok || !prepRes.data || !prepRes.data.ok) {
            var errMsg = (prepRes.data && prepRes.data.error) || "publish-prep 失败";
            /* 重试轮次里 prep 如果回"补发无事可做"是合法终态，不当错误抛出 */
            if (repeat >= 1 && /补发无事可做|均已发布成功/.test(errMsg)) {
              excelPublishLogLine("自动重试：所有失败项已被其它流程修复，无需再试（" + errMsg.slice(0, 120) + "）");
              return null;
            }
            throw new Error(errMsg);
          }
          var prepData = applyClientFilterForRetry(prepRes.data, bodyForPrep.task_id);
          if (!prepData.nm_ids || !prepData.nm_ids.length) {
            excelPublishLogLine("前端过滤后无需要补发的 nm（上轮全部已成功）。");
            return null;
          }
          var nNm = prepData.nm_ids.length;
          excelPublishLogLine(
            (repeat >= 1 ? "自动重试 #" + repeat + "：" : "") +
              "publish-prep 成功（nm " + nNm + " 个），浏览器直连 Wildberries…"
          );
          if (
            typeof WbExcelPublishClient === "undefined" ||
            !WbExcelPublishClient.runExcelClientPublish
          ) {
            throw new Error("页面缺少 excel_publish_client.js，请强制刷新缓存（Ctrl+F5）后重试");
          }
          return WbExcelPublishClient.runExcelClientPublish(
            prepData,
            savedToken,
            postJson,
            excelPublishLogLine
          );
        })
        .then(function (runOut) {
          if (!runOut) return null;
          excelPublishLogLine("提交 publish-finish（落库）…");
          return postJson("/api/excel-tasks/publish-finish", runOut.finishBody);
        })
        .then(function (finRes) {
          if (!finRes) return null;
          if (!finRes.ok || !finRes.data) {
            throw new Error((finRes.data && finRes.data.error) || "publish-finish 失败");
          }
          excelPublishLogLine("publish-finish 成功，结果已写入上方日志");
          excelPublishResultToLog(finRes.data);
          /* 把本轮 details 缓存进内存：nm_id → 详情，供下次 smart_continue 过滤参考。
             合并式更新（补发只覆盖参与本轮的 nm，不丢失以前成功的）。*/
          var tid = bodyForPrep.task_id;
          if (tid && finRes.data.details && Array.isArray(finRes.data.details)) {
            if (!state.lastPublishDetailsByTask[tid]) state.lastPublishDetailsByTask[tid] = {};
            for (var di = 0; di < finRes.data.details.length; di++) {
              var d = finRes.data.details[di];
              if (d && d.nm_id != null) {
                state.lastPublishDetailsByTask[tid][String(d.nm_id)] = d;
              }
            }
          }
          return finRes.data;
        });
    }

    authFetch(tokenUrl, { method: "GET", cache: "no-store" })
      .then(function (r) {
        if (r.status === 401) {
          redirectToLogin();
          return Promise.reject(new Error("401"));
        }
        return r.json().then(function (j) {
          return { r: r, j: j };
        });
      })
      .then(function (o) {
        if (!o.j || !o.j.ok || !String(o.j.wb_api_token || "").trim()) {
          return Promise.reject(
            new Error(
              (o.j && o.j.error) ||
                "未取到该店铺 WB API Token；请在全局设置中为该店铺配置 Token。"
            )
          );
        }
        savedToken = String(o.j.wb_api_token).trim();
        return runOnePublishRound(jobBody, 0);
      })
      .then(function (finalData1) {
        /* 收尾时若仍有失败 → 自动触发一轮 smart_continue 补发（仅失败子集）。
           只重试一次，避免无限循环；如果本次就是补发进来，仍允许再自动跟一轮。*/
        if (!finalData1 || typeof finalData1 !== "object") return;
        var fail1 = parseInt(String(finalData1.fail_count || 0), 10) || 0;
        if (fail1 <= 0) return;
        excelPublishLogLine("发布收尾发现 " + fail1 + " 条失败，自动重试一轮（smart_continue 仅失败子集）…");
        var retryBody = Object.assign({}, jobBody, { smart_continue: true });
        return runOnePublishRound(retryBody, 1);
      })
      .catch(function (e) {
        if (e && e.message === "401") {
          return;
        }
        excelPublishLogLine("发布失败：" + (e && e.message ? e.message : String(e)));
        window.alert(e.message || String(e));
      })
      .finally(function () {
        excelPublishLogLine("— 本任务结束，队首已移除；若队列还有下一项将自动继续 —");
        state.excelPublishQueue.shift();
        state.excelPublishInFlight = false;
        persistExcelPublishQueueToStorage();
        loadExcelTasksPlaceholder();
        fetchTabCounts();
        drainExcelPublishQueue();
      });
  }

  /** 刷新后恢复未跑完的发布队列（须已登录；登出时 session.js 会清此键） */
  function loadExcelPublishQueueFromStorage() {
    try {
      if (typeof WbSession !== "undefined" && !WbSession.get()) {
        localStorage.removeItem(EXCEL_PUBLISH_QUEUE_STORAGE_KEY);
        return;
      }
      var raw = localStorage.getItem(EXCEL_PUBLISH_QUEUE_STORAGE_KEY);
      if (!raw) {
        return;
      }
      var arr = JSON.parse(raw);
      if (!Array.isArray(arr) || !arr.length) {
        localStorage.removeItem(EXCEL_PUBLISH_QUEUE_STORAGE_KEY);
        return;
      }
      var next = [];
      for (var i = 0; i < arr.length; i++) {
        var j = arr[i];
        if (!j || typeof j !== "object") {
          continue;
        }
        var tid = String(j.task_id || "").trim();
        var sid = String(j.seller_sid || "").trim();
        if (!tid || !sid) {
          continue;
        }
        var wid = j.warehouse_id;
        var wnum = typeof wid === "number" ? wid : parseInt(String(wid || ""), 10);
        if (isNaN(wnum) || wnum <= 0) {
          continue;
        }
        var ps = j.pending_stock_amount;
        var psn = typeof ps === "number" ? ps : parseInt(String(ps || ""), 10);
        if (isNaN(psn) || psn < 1) {
          psn = 1;
        }
        next.push({
          task_id: tid,
          seller_sid: sid,
          warehouse_id: wnum,
          warehouse_name: j.warehouse_name != null ? String(j.warehouse_name) : null,
          pending_stock_amount: psn,
          smart_continue: !!j.smart_continue,
        });
      }
      if (!next.length) {
        localStorage.removeItem(EXCEL_PUBLISH_QUEUE_STORAGE_KEY);
        return;
      }
      state.excelPublishQueue = next;
      state.excelPublishInFlight = false;
      setTimeout(function () {
        if (document.getElementById("wb-excel-task-tbody")) {
          loadExcelTasksPlaceholder();
        }
        drainExcelPublishQueue();
      }, 0);
    } catch (e) {
      try {
        localStorage.removeItem(EXCEL_PUBLISH_QUEUE_STORAGE_KEY);
      } catch (e2) {}
    }
  }

  /** 「批量列队发布」Tab 下始终显示批量删除按钮；未勾选时禁用。其他 Tab 隐藏。 */
  function syncExcelTaskBatchDeleteButton() {
    var btn = document.getElementById("wb-excel-task-batch-delete");
    if (!btn) return;
    if (getActiveTabValue() !== "5") {
      btn.classList.add("d-none");
      return;
    }
    btn.classList.remove("d-none");
    var host = document.getElementById("wb-excel-tasks-content");
    var ids = [];
    if (host) {
      host.querySelectorAll("input.wb-excel-task-select:checked").forEach(function (inp) {
        var tid = inp.getAttribute("data-excel-task-id");
        if (tid) ids.push(String(tid).trim());
      });
    }
    ids = ids.filter(function (x) {
      return x;
    });
    btn.disabled = ids.length === 0;
    btn.textContent = ids.length ? "批量删除任务 (" + ids.length + ")" : "批量删除任务";
  }

  function loadExcelTasksPlaceholder() {
    var tbody = document.getElementById("wb-excel-task-tbody");
    if (!tbody) return;
    tbody.innerHTML =
      '<tr><td class="text-center text-muted py-4" colspan="11">加载中…</td></tr>';
    syncExcelTaskBatchDeleteButton();
    var sidCur = globalSellerSid() || "";
    var listUrl = "/api/excel-tasks/list";
    if (sidCur) listUrl += "?seller_sid=" + encodeURIComponent(sidCur);
    // 30s 超时：原代码无 timeout，后端慢查询时浏览器无限「加载中…」。AbortController 触发
    // 后落到下面的 .catch() 显式报错给用户，方便排查。
    var ctrl = (typeof AbortController !== "undefined") ? new AbortController() : null;
    var timer = ctrl ? setTimeout(function () { try { ctrl.abort(); } catch (e) {} }, 30000) : 0;
    var fetchOpts = { cache: "no-store" };
    if (ctrl) fetchOpts.signal = ctrl.signal;
    authFetch(listUrl, fetchOpts)
      .then(function (r) {
        if (timer) clearTimeout(timer);
        if (r.status === 401) {
          redirectToLogin();
          return Promise.reject(new Error("401"));
        }
        // 用 r.text() 而不是 r.json() —— 后端 500 时会回 HTML/纯文本错误页，r.json() 直接 throw SyntaxError
        // 然后整条 promise 链静默挂掉、表格永远停在「加载中…」（用户看到的「一直加载打不开」）。
        return r.text().then(function (txt) {
          var data = null;
          try { data = txt ? JSON.parse(txt) : null; } catch (e) { data = null; }
          return { status: r.status, data: data, raw: txt };
        });
      })
      .then(function (env) {
        var data = env.data;
        if (!data || !data.ok) {
          var msg =
            (data && (data.error || data.message)) ||
            ("HTTP " + env.status + (env.raw ? "：" + (env.raw || "").slice(0, 200) : "（响应非 JSON）"));
          tbody.innerHTML =
            '<tr><td class="text-center text-danger py-4" colspan="11">加载失败：' +
            esc(msg) +
            "</td></tr>";
          syncExcelTaskBatchDeleteButton();
          return;
        }
        var arr = Array.isArray(data.tasks) ? data.tasks : [];
        if (!arr.length) {
          tbody.innerHTML =
            '<tr><td class="text-center text-muted py-4" colspan="11">暂无任务</td></tr>';
          syncExcelTaskBatchDeleteButton();
          return;
        }
        tbody.innerHTML = arr
          .map(function (t) {
            var id = t.task_id != null ? String(t.task_id) : "";
            var st = t.status != null ? String(t.status) : "";
            var title = t.title != null ? String(t.title) : "";
            var ct = t.created_at != null ? String(t.created_at) : "";
            var n =
              t.total != null && String(t.total).trim() !== ""
                ? parseInt(String(t.total), 10)
                : t.nm_count != null && String(t.nm_count).trim() !== ""
                  ? parseInt(String(t.nm_count), 10)
                  : Array.isArray(t.nm_ids)
                    ? t.nm_ids.length
                    : 0;
            if (isNaN(n) || n < 0) n = 0;
            var stZh =
              st === "uploaded"
                ? "已上传"
                : st === "created"
                  ? "待处理"
                  : st === "publishing"
                    ? "发布中"
                    : st === "success"
                      ? "成功"
                      : st === "partial_success"
                        ? "部分成功"
                        : st === "failed"
                          ? "失败"
                          : st || "—";
            var scT = t.success_count != null ? parseInt(String(t.success_count), 10) : NaN;
            var fcT = t.fail_count != null ? parseInt(String(t.fail_count), 10) : NaN;
            var totT = t.total != null ? parseInt(String(t.total), 10) : NaN;
            if (isNaN(fcT) && !isNaN(scT) && !isNaN(totT) && totT >= scT) {
              fcT = totT - scT;
            }
            var countSuffix = "";
            if (!isNaN(scT) && !isNaN(fcT)) {
              countSuffix =
                '<div class="small text-muted text-nowrap" title="本条任务最近一次发布结果条数">' +
                esc(String(scT)) +
                " 成 · " +
                esc(String(fcT)) +
                " 败</div>";
            } else if (!isNaN(scT) && !isNaN(totT) && totT > 0) {
              countSuffix =
                '<div class="small text-muted text-nowrap">' + esc(String(scT)) + "/" + esc(String(totT)) + "</div>";
            }
            var invFail = t.inventory_fail_count != null ? parseInt(String(t.inventory_fail_count), 10) : NaN;
            if (!isNaN(invFail) && invFail > 0) {
              countSuffix +=
                '<div class="small text-warning text-nowrap" title="按发布快照：行维度列表成功但 Marketplace 库存未写入">' +
                "库存未写入 " +
                esc(String(invFail)) +
                " 条</div>";
            }
            var stClass =
              st === "failed"
                ? "text-danger"
                : st === "partial_success"
                  ? "text-warning"
                  : st === "success"
                    ? "text-success"
                    : st === "publishing"
                      ? "text-info"
                      : "text-secondary";
            var qPos = excelPublishQueueIndex(id);
            var qPub = state.excelPublishQueue || [];
            var headTid =
              qPub.length && qPub[0] && qPub[0].task_id != null
                ? String(qPub[0].task_id).trim()
                : "";
            if (qPos === 0) {
              stZh = "发布中";
              stClass = "text-info";
            } else if (qPos > 0) {
              stZh = "排队中";
              stClass = "text-secondary";
              countSuffix = "";
            } else if (headTid && st === "publishing" && String(id) !== headTid) {
              /* 本地队列以队首为准串行发布；其余行若库内仍为 publishing（未入队或陈旧状态），避免与队首并列显示「发布中」 */
              stZh = "排队中";
              stClass = "text-secondary";
              countSuffix = "";
            }
            var statusCell =
              '<div class="' +
              stClass +
              ' fw-semibold text-nowrap">' +
              esc(stZh) +
              "</div>" +
              countSuffix;
            var nms = Array.isArray(t.nm_ids) ? t.nm_ids.slice(0) : [];
            var nmText = nms
              .map(function (x) {
                return String(x);
              })
              .join(", ");
            var countCell =
              '<button type="button" class="btn btn-sm btn-link p-0" data-excel-task-toggle="' +
              esc(id) +
              '" style="text-decoration:none">' +
              esc(String(n)) +
              "</button>";
            var publishBtn =
              '<button type="button" class="btn btn-sm btn-outline-primary" data-excel-task-publish="' +
              esc(id) +
              '" data-excel-task-item-count="' +
              esc(String(n)) +
              '" title="无图发布：写入任务号_序号 卖家编码；发布后将自动挂图（WB 官方 OpenAPI media/save）">发布</button>';
            var republishBtn =
              '<button type="button" class="btn btn-sm btn-outline-primary" data-excel-task-republish="' +
              esc(id) +
              '" data-excel-task-item-count="' +
              esc(String(n)) +
              '" title="智能续跑补发：沿用任务卖家编码（库内已写 task_序号），跳过已成功步骤">补发</button>';
            var shopSyncCell =
              '<div style="display:flex;align-items:center;gap:.25rem;flex-wrap:nowrap;min-width:10rem;white-space:nowrap" title="从 WB 店铺商品列表默认顺序（新到旧）同步指定页数到本地，每页最多 100 条">' +
              '<input type="number" class="form-control form-control-sm" style="width:5rem;flex:0 0 auto" min="1" max="2000" step="1" value="1" inputmode="numeric" aria-label="同步页数" />' +
              '<button type="button" class="btn btn-sm btn-outline-secondary" style="flex:0 0 auto" data-excel-task-sync="' +
              esc(id) +
              '">同步</button>' +
              "</div>";
            // 轻量列表：不拉 publish_history（大字段），发布记录在展开后按需获取。
            var lastMsg = t.last_message != null ? String(t.last_message) : "";
            var pubHistCell = lastMsg
              ? '<div class="small text-muted" style="max-width:15rem;max-height:6rem;overflow:auto" title="发布摘要（展开查看明细）">' +
                esc(lastMsg) +
                "</div>"
              : '<span class="text-muted small">—</span>';
            var remarkText = t.manual_remark != null ? String(t.manual_remark) : "";
            var remarkCell =
              '<textarea class="form-control form-control-sm wb-excel-task-remark" rows="2" style="min-width:10rem;max-width:14rem;font-size:0.8125rem" maxlength="2000" data-excel-task-id="' +
              esc(id) +
              '" title="失焦后自动保存到数据库">' +
              esc(remarkText) +
              "</textarea>";
            var toggleBtn =
              '<button type="button" class="btn btn-sm btn-outline-secondary" data-excel-task-toggle="' +
              esc(id) +
              '">展开</button>';
            var delTaskBtn =
              '<button type="button" class="btn btn-sm btn-outline-danger" data-excel-task-delete="' +
              esc(id) +
              '">删除</button>';
            var selCell =
              '<input type="checkbox" class="form-check-input wb-excel-task-select" data-excel-task-id="' +
              esc(id) +
              '" aria-label="选择任务 ' +
              esc(id) +
              '" />';
            var detailRow =
              "<tr class=\"wb-excel-task-detail d-none\" data-excel-task-detail=\"" +
              esc(id) +
              "\">" +
              "<td colspan=\"11\" class=\"text-start small\">" +
              "<div class=\"text-muted mb-2\">说明：" +
              esc(title || "—") +
              " · 创建：" +
              esc(ct || "—") +
              "</div>" +
              '<div class="d-flex flex-wrap gap-2 align-items-center mb-2">' +
              '<button type="button" class="btn btn-sm btn-outline-primary" data-excel-task-action="combined_release" data-excel-task-id="' +
              esc(id) +
              '">合并发布</button>' +
              '<button type="button" class="btn btn-sm btn-outline-primary" data-excel-task-action="batch-publish-edited" data-excel-task-id="' +
              esc(id) +
              '">批量发布</button>' +
              '<button type="button" class="btn btn-sm btn-outline-secondary" data-excel-task-action="edited-batch-edit" data-excel-task-id="' +
              esc(id) +
              '">批量编辑</button>' +
              '<button type="button" class="btn btn-sm btn-outline-danger" data-excel-task-action="batch-delete" data-excel-task-id="' +
              esc(id) +
              '">批量删除</button>' +
              "</div>" +
              "<div class=\"wb-excel-task-items\" data-excel-task-items=\"" +
              esc(id) +
              "\">" +
              "<div class=\"text-muted\">点击“展开”加载商品列表…</div>" +
              "</div>" +
              "</td></tr>";
            return (
              "<tr>" +
              '<td class="text-nowrap">' +
              selCell +
              "</td>" +
              '<td class="text-nowrap">' +
              esc(id) +
              "</td>" +
              '<td class="text-nowrap">' +
              countCell +
              "</td>" +
              '<td class="text-nowrap">' +
              statusCell +
              "</td>" +
              '<td class="text-nowrap">' +
              publishBtn +
              "</td>" +
              '<td class="text-nowrap">' +
              republishBtn +
              "</td>" +
              '<td class="text-nowrap">' +
              shopSyncCell +
              "</td>" +
              '<td class="text-nowrap">' +
              pubHistCell +
              "</td>" +
              '<td class="text-nowrap">' +
              remarkCell +
              "</td>" +
              '<td class="text-nowrap">' +
              toggleBtn +
              "</td>" +
              '<td class="text-nowrap">' +
              delTaskBtn +
              "</td>" +
              "</tr>" +
              detailRow
            );
          })
          .join("");
        tbody.querySelectorAll("textarea.wb-excel-task-remark").forEach(function (el) {
          el.setAttribute("data-last-saved", el.value != null ? String(el.value) : "");
        });
        syncExcelTaskBatchDeleteButton();
      })
      .catch(function (e) {
        if (e && e.message === "401") return;
        tbody.innerHTML =
          '<tr><td class="text-center text-muted py-4" colspan="11">' +
          esc(e.message || String(e)) +
          "</td></tr>";
        syncExcelTaskBatchDeleteButton();
      });
  }

  function esc(s) {
    return WbWebUtils.esc(s);
  }

  /** 复用“已编辑”列表的行渲染：展开区只展示，控件禁用避免误操作。 */
  function renderUnclaimedRowHtmlReadOnly(row) {
    var nm = row && row.nm_id != null ? String(row.nm_id) : "";
    var sku = row && row.sku != null ? String(row.sku) : nm;
    var title = row && row.title != null ? String(row.title) : "";
    var collectPriceRub =
      row && row.collect_price_display != null && String(row.collect_price_display).trim() !== ""
        ? String(row.collect_price_display)
        : "—";
    var collectPriceCny =
      row && row.collect_price_cny != null && row.collect_price_cny !== ""
        ? formatFinalPriceCny(row.collect_price_cny)
        : "";
    var cnyInit =
      row && row.publish_price_cny != null && row.publish_price_cny !== ""
        ? formatFinalPriceCny(row.publish_price_cny)
        : "";
    var time = row && row.time != null ? String(row.time) : "";
    var rm = row && row.remark != null ? String(row.remark) : "";
    var pubRec = formatPublishedShopsShopNamesOnly(row);
    var thumb = row && row.thumb != null ? String(row.thumb).trim() : "";
    var thumbHtml = WbWebUtils.productThumbHtml(thumb, title);
    return (
      '<tr data-nm-id="' +
      esc(nm) +
      '">' +
      '<td class="bs-checkbox" style="width:36px">' +
      '<label><input data-nm-id="' +
      esc(nm) +
      '" name="btSelectItem" type="checkbox" disabled /><span></span></label>' +
      "</td>" +
      '<td class="text-start" style="width:400px">' +
      '<div class="d-flex align-items-start">' +
      thumbHtml +
      '<div class="flex-fill ms-2">' +
      '<div class="text-start mb-3 multi-text-truncate collect-product-title" data-title="' +
      esc(title) +
      '" style="max-width:300px" aria-expanded="false">' +
      WbWebUtils.productTitleLinkHtml(title, nm) +
      "</div>" +
      '<div class="text-start">SKU: ' +
      esc(sku) +
      '</div><div class="text-start small text-muted mt-1"><i class="fa fa-object-group me-1" aria-hidden="true"></i>上家 imt: ' +
      esc(formatSourceImtId(row)) +
      "</div>" +
      "</div></div></td>" +
      '<td class="text-nowrap">' +
      esc(WbWebUtils.resolveSubjectDisplay(row)) +
      "</td>" +
      '<td class="text-nowrap">' +
      '<div class="fw-semibold">' +
      esc(collectPriceRub) +
      "</div>" +
      (collectPriceCny
        ? '<div class="small text-danger">¥' + esc(collectPriceCny) + "</div>"
        : '<div class="small text-muted">—</div>') +
      "</td>" +
      '<td class="text-nowrap">' +
      '<input type="number" min="0.01" step="0.01" class="form-control form-control-sm d-inline-block wb-final-price-cny-input" ' +
      'style="max-width:8rem" inputmode="decimal" data-nm-id="' +
      esc(nm) +
      '" data-initial-cny="' +
      esc(cnyInit) +
      '" value="' +
      esc(cnyInit) +
      '" disabled />' +
      "</td>" +
      '<td class="text-end text-nowrap small">' +
      esc(rm || "—") +
      "</td>" +
      '<td class="text-end text-nowrap">' +
      esc(time) +
      "</td>" +
      '<td class="text-start small">' +
      esc(pubRec) +
      "</td>" +
      '<td class="text-nowrap">' +
      '<a class="btn btn-sm btn-outline-primary me-1 disabled" href="javascript:void(0)" aria-disabled="true">编辑</a>' +
      '<button type="button" class="btn btn-sm btn-primary" disabled>发布</button>' +
      "</td>" +
      '<td class="text-nowrap">' +
      '<button type="button" class="btn btn-sm btn-outline-danger" disabled>删除</button>' +
      "</td></tr>"
    );
  }

  /** 列队展开店铺价单元格用：数值解析（不再展示卢布换算，仅人民币） */
  function excelPriceNum2(v) {
    var n = Number(v);
    return isFinite(n) ? n : NaN;
  }
  /**
   * 批量列队「店铺数据」展开：优先用已从 WB 同步的 price_api_final_cny；
   * 否则用采集箱 publish_price_cny（与 /api/excel-tasks/items 非 success 分支的列表项一致）。
   * 仅认 API 价会导致批量改价落库后此处仍显示「—」。
   */
  function excelShopRowFinalCny(row) {
    var api = row && row.price_api_final_cny != null ? excelPriceNum2(row.price_api_final_cny) : NaN;
    if (isFinite(api) && api > 0) return api;
    var pub = row && row.publish_price_cny != null ? excelPriceNum2(row.publish_price_cny) : NaN;
    return isFinite(pub) && pub > 0 ? pub : NaN;
  }
  function excelCalcDiscountPct(basicCny, finalCny) {
    var b = excelPriceNum2(basicCny);
    var f = excelPriceNum2(finalCny);
    if (!isFinite(b) || !isFinite(f) || b <= 0 || f <= 0) return null;
    if (b <= f) return 0;
    var pct = Math.round((1 - f / b) * 100);
    if (!isFinite(pct)) return null;
    if (pct < 0) pct = 0;
    if (pct > 99) pct = 99;
    return pct;
  }

  /**
   * 与 api_server._wb_inline_task_price_discount_from_discounted_cny 一致：
   * 折后元 → 四舍五入为整数 sale_int；有折扣时 strike_int = round(sale_int / (1 - disc%))。
   * @returns {number|null} 折前整数（元），无效输入返回 null
   */
  function excelStrikeIntFromDiscountedCny(priceCny, discountPct) {
    var saleInt = Math.round(Number(priceCny));
    if (!isFinite(saleInt) || !isFinite(Number(priceCny))) return null;
    if (saleInt < 1) saleInt = 1;
    var disc = parseInt(String(discountPct), 10);
    if (!isFinite(disc) || isNaN(disc)) disc = 0;
    disc = Math.max(0, Math.min(99, disc));
    if (disc <= 0) return saleInt;
    var factor = 1 - disc / 100;
    if (factor <= 1e-6) factor = 1;
    var strikeInt = Math.round(saleInt / factor);
    if (strikeInt < saleInt) strikeInt = saleInt;
    return strikeInt;
  }

  /** 列队展开：根据折后输入 + 折扣（空则用 data-baseline-discount）更新「折前 ¥」展示 */
  function updateExcelShopPriceBasicPreview(wrap) {
    if (!wrap || !wrap.querySelector) return;
    var span = wrap.querySelector(".wb-excel-price-inline-basic-display");
    if (!span) return;
    var inp = wrap.querySelector(".wb-excel-price-inline-cny");
    var discInp = wrap.querySelector(".wb-excel-price-inline-disc");
    var raw = inp ? String(inp.value || "").trim().replace(",", ".") : "";
    var v = parseFloat(raw);
    if (!isFinite(v) || v <= 0) {
      span.textContent = "—";
      return;
    }
    var dRaw = discInp ? String(discInp.value || "").trim() : "";
    var baseRaw = wrap.getAttribute("data-baseline-discount");
    var baseDisc = parseInt(String(baseRaw != null ? baseRaw : "0"), 10);
    if (!isFinite(baseDisc) || isNaN(baseDisc)) baseDisc = 0;
    baseDisc = Math.max(0, Math.min(99, baseDisc));
    var domDisc;
    if (dRaw === "") {
      domDisc = baseDisc;
    } else {
      domDisc = parseInt(dRaw, 10);
      if (!isFinite(domDisc) || isNaN(domDisc)) {
        span.textContent = "—";
        return;
      }
      domDisc = Math.max(0, Math.min(99, domDisc));
    }
    var strike = excelStrikeIntFromDiscountedCny(v, domDisc);
    if (strike == null) {
      span.textContent = "—";
      return;
    }
    span.textContent = "¥" + Number(strike).toFixed(2);
  }
  function excelItemHasPriceSyncedAt(row) {
    var t = row && row.price_synced_at != null ? String(row.price_synced_at).trim() : "";
    return t !== "" && t !== "—";
  }

  function excelRowSellerNmId(row) {
    var snm = row && row.publish_seller_nm_id != null ? parseInt(String(row.publish_seller_nm_id), 10) : NaN;
    return isFinite(snm) && snm > 0 ? snm : NaN;
  }

  function excelRowHasAnyPriceField(row) {
    if (!row) return false;
    var finalCny = excelShopRowFinalCny(row);
    var basicCny = row && row.price_api_basic_cny != null ? excelPriceNum2(row.price_api_basic_cny) : NaN;
    var hasListMain = row && row.list_price_cny_main != null && isFinite(excelPriceNum2(row.list_price_cny_main));
    return (isFinite(finalCny) && finalCny > 0) || (isFinite(basicCny) && basicCny > 0) || hasListMain;
  }

  function scheduleExcelExpandPriceBackfill(itemsHost, tid0, its) {
    if (!itemsHost || itemsHost._wbExcelPriceBackfillScheduled) return;
    itemsHost._wbExcelPriceBackfillScheduled = true;
    setTimeout(function () {
      try {
        if (!itemsHost || !Array.isArray(its) || !its.length) return;
        var sid = globalSellerSid() || "";
        if (!sid) return;
        var need = [];
        for (var i = 0; i < its.length; i++) {
          var row = its[i];
          var snm = excelRowSellerNmId(row);
          if (!isFinite(snm) || snm < 1) continue;
          if (excelItemHasPriceSyncedAt(row)) continue;
          if (excelRowHasAnyPriceField(row)) continue;
          need.push(snm);
        }
        if (!need.length) return;
        // 去重 + 限量，避免一次 URL 过长
        var seen = {};
        var uniq = [];
        for (var j = 0; j < need.length; j++) {
          var k = String(need[j]);
          if (seen[k]) continue;
          seen[k] = true;
          uniq.push(need[j]);
          if (uniq.length >= 800) break;
        }
        var url =
          "/api/wb/all-products/db/prices?seller_sid=" +
          encodeURIComponent(String(sid)) +
          "&nm_ids=" +
          encodeURIComponent(uniq.join(","));
        authFetch(url, {})
          .then(function (r) {
            if (r.status === 401) {
              redirectToLogin();
              return Promise.reject(new Error("401"));
            }
            return r.json();
          })
          .then(function (data) {
            if (!data || !data.ok || !Array.isArray(data.rows)) return;
            var byNm = {};
            for (var x = 0; x < data.rows.length; x++) {
              var pr = data.rows[x];
              if (!pr || pr.nm_id == null) continue;
              byNm[String(pr.nm_id)] = pr;
            }
            var changed = false;
            for (var y = 0; y < its.length; y++) {
              var row0 = its[y];
              var snm0 = excelRowSellerNmId(row0);
              if (!isFinite(snm0) || snm0 < 1) continue;
              var got = byNm[String(snm0)];
              if (!got) continue;
              if (got.list_price_cny_main != null && isFinite(excelPriceNum2(got.list_price_cny_main))) {
                row0.list_price_cny_main = excelPriceNum2(got.list_price_cny_main);
              }
              if (got.price_api_final_cny != null && isFinite(excelPriceNum2(got.price_api_final_cny))) {
                row0.price_api_final_cny = excelPriceNum2(got.price_api_final_cny);
              }
              if (got.price_api_basic_cny != null && isFinite(excelPriceNum2(got.price_api_basic_cny))) {
                row0.price_api_basic_cny = excelPriceNum2(got.price_api_basic_cny);
              }
              if (got.price_api_discount_pct != null && got.price_api_discount_pct !== "") {
                var dp = parseInt(String(got.price_api_discount_pct), 10);
                if (!isNaN(dp)) row0.price_api_discount_pct = dp;
              }
              row0.price_synced_at = "本次已写入";
              changed = true;
            }
            if (!changed) return;
            var noteHtml = itemsHost._wbExcelNoteHtml || "";
            var cnyRate = itemsHost._wbExcelLastCnyRate;
            renderExcelTaskItemsTable(
              itemsHost,
              tid0,
              its,
              noteHtml,
              cnyRate != null && isFinite(Number(cnyRate)) ? Number(cnyRate) : null
            );
          })
          .catch(function () {});
      } catch (e) {}
    }, 0);
  }

  /**
   * 与商品管理 all-products.js `rowWhDisplayText` 同源：优先 stock_warehouses_text → warehouses_text → warehouses[]；
   * 仍无则回退 claimed_warehouse_name + pending_stock_amount（与商品管理展示规则一致，不按发布快照隐藏数量）。
   */
  function excelRowWhDisplayText(row) {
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
    if (!wh && row && row.claimed_warehouse_name != null && String(row.claimed_warehouse_name).trim() !== "") {
      var ps = row.pending_stock_amount;
      var pq =
        ps != null && String(ps).trim() !== ""
          ? parseInt(String(ps).trim(), 10)
          : NaN;
      var nm = String(row.claimed_warehouse_name).trim();
      if (!isNaN(pq) && pq >= 0) {
        wh = nm + " " + String(pq);
      } else {
        wh = nm;
      }
    }
    return wh;
  }
  function excelParseFirstWhLine(display) {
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
  function excelWhLineSeed(row, whText, whList) {
    var parsed = excelParseFirstWhLine(whText);
    var wid = "";
    var list = whList || [];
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
    return { wid: wid, qty: parsed.qty };
  }
  function excelRowNeedsWhUi(row) {
    var chrtRaw = row && row.chrt_id;
    var chrt = chrtRaw != null && chrtRaw !== "" ? parseInt(String(chrtRaw), 10) : NaN;
    var sku = row && row.sku != null ? String(row.sku).trim() : "";
    return !!(sku || (!isNaN(chrt) && chrt >= 1));
  }
  function excelRowCanShowWhInline(row, whList, whLoading) {
    if (!excelRowNeedsWhUi(row)) return false;
    if (whLoading || whList === null) return false;
    return whList.length > 0;
  }

  function buildExcelShopPriceCellHtml(row, idx, showStandaloneSave) {
    var snm = row && row.publish_seller_nm_id != null ? parseInt(String(row.publish_seller_nm_id), 10) : NaN;
    if (!isFinite(snm) || snm < 1) {
      return '<div class="small text-muted">—</div>';
    }
    var finalCny = excelShopRowFinalCny(row);
    var basicCny = row && row.price_api_basic_cny != null ? excelPriceNum2(row.price_api_basic_cny) : NaN;
    var hasListMain = row && row.list_price_cny_main != null && isFinite(excelPriceNum2(row.list_price_cny_main));
    var hasAny = isFinite(finalCny) || isFinite(basicCny) || hasListMain;
    if (!excelItemHasPriceSyncedAt(row) && !hasAny) {
      return (
        '<div class="fw-semibold text-nowrap text-muted small">—</div>' +
        '<div class="small text-muted">—</div>' +
        '<div class="small text-muted">—</div>'
      );
    }
    var inputVal =
      isFinite(finalCny) && finalCny > 0
        ? finalCny
        : row && row.list_price_cny_main != null
          ? excelPriceNum2(row.list_price_cny_main)
          : NaN;
    var showBasic = isFinite(basicCny) && basicCny > 0 ? "¥" + basicCny.toFixed(2) : "—";
    var disc = row && row.price_api_discount_pct != null ? parseInt(String(row.price_api_discount_pct), 10) : NaN;
    var discEff = isFinite(disc) ? disc : excelCalcDiscountPct(basicCny, finalCny);
    var discInpVal = discEff != null && isFinite(discEff) ? String(discEff) : "";
    var baselineDiscAttr =
      discEff != null && isFinite(discEff) ? Math.max(0, Math.min(99, parseInt(String(discEff), 10) || 0)) : 0;
    return (
      '<div class="wb-excel-price-cell" data-seller-nm-id="' +
      esc(String(snm)) +
      '" data-excel-row-idx="' +
      esc(String(idx)) +
      '" data-baseline-discount="' +
      esc(String(baselineDiscAttr)) +
      '">' +
      '<div class="d-flex flex-wrap align-items-center gap-1">' +
      '<span class="small text-muted">折后 ¥</span>' +
      '<input type="number" class="form-control form-control-sm wb-excel-price-inline-cny" style="width:6.25rem" min="0.01" step="0.01" ' +
      'value="' +
      (isFinite(inputVal) && inputVal > 0 ? esc(inputVal.toFixed(2)) : "") +
      '" title="折后价（人民币）；与折扣%一起反推折前价后提交 Wildberries" />' +
      "</div>" +
      '<div class="small text-muted mt-1">' +
      '<span class="text-nowrap">折前 <span class="wb-excel-price-inline-basic-display">' +
      esc(showBasic) +
      "</span></span>" +
      "</div>" +
      '<div class="d-flex flex-wrap align-items-center gap-1 mt-1">' +
      '<span class="small text-muted">折扣</span>' +
      '<input type="number" class="form-control form-control-sm wb-excel-price-inline-disc" style="width:3.35rem" min="0" max="99" step="1" ' +
      'value="' +
      esc(discInpVal) +
      '" title="卖家折扣 0–99，即减百分之几；留空则使用本地库已同步的折扣%" />' +
      '<span class="small text-muted">%</span>' +
      "</div>" +
      (showStandaloneSave
        ? '<div class="mt-1"><button type="button" class="btn btn-sm btn-outline-primary py-0 px-1 wb-excel-row-inline-save" data-excel-row-idx="' +
          esc(String(idx)) +
          '">保存</button></div>'
        : "") +
      "</div>"
    );
  }

  function buildExcelShopWarehouseCellHtml(
    row,
    idx,
    whList,
    whLoading,
    whApiSync,
    whSyncAttempted,
    stockSyncPending
  ) {
    whApiSync = !!whApiSync;
    whSyncAttempted = !!whSyncAttempted;
    stockSyncPending = !!stockSyncPending;
    var wh = excelRowWhDisplayText(row);
    var ts = row && row.stock_synced_at != null ? String(row.stock_synced_at).trim() : "";
    var canInline = excelRowCanShowWhInline(row, whList, whLoading);
    var needsUi = excelRowNeedsWhUi(row);
    if (!needsUi) {
      if (!wh) return '<div class="small text-muted">—</div>';
      return (
        '<div class="small">' +
        esc(wh) +
        "</div>" +
        (ts ? '<div class="small text-muted mt-1">同步: ' + esc(ts) + "</div>" : "")
      );
    }
    if (whLoading || whList === null) {
      return (
        (wh ? '<div class="small text-muted mb-1">' + esc(wh) + "</div>" : "") +
        '<span class="text-muted small">加载仓库列表…</span>'
      );
    }
    if (!whList.length) {
      var baseWh = wh ? '<div class="small text-muted mb-1">' + esc(wh) + "</div>" : "";
      if (whApiSync) {
        return baseWh + '<span class="text-muted small">正在从 WB 同步卖家仓库…</span>';
      }
      if (stockSyncPending && !wh) {
        return '<span class="text-muted small">正在同步 Marketplace 库存到本地…</span>';
      }
      if (whSyncAttempted) {
        return baseWh + '<span class="small text-muted">无</span>';
      }
      return (
        (wh ? '<div class="small mb-1">' + esc(wh) + "</div>" : "") +
        '<span class="small text-muted">无卖家仓缓存，将自动从 WB 拉取…</span>'
      );
    }
    var seed = excelWhLineSeed(row, wh, whList);
    var opts =
      '<option value="">' +
      esc("请选择仓库") +
      "</option>" +
      whList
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
      '<div class="wb-excel-wh-inline d-flex flex-column gap-1 align-items-start">' +
      '<select class="form-select form-select-sm wb-excel-wh-inline-select" style="width:9.5rem;max-width:9.5rem" data-excel-row-idx="' +
      esc(String(idx)) +
      '" title="卖家仓">' +
      opts +
      "</select>" +
      '<div class="d-flex align-items-center gap-1 flex-wrap wb-excel-wh-inline-qty-row">' +
      '<span class="small text-muted text-nowrap">库存:</span>' +
      '<input type="number" class="form-control form-control-sm wb-excel-wh-inline-amt" style="width:4rem;max-width:4rem" min="0" step="1" data-excel-row-idx="' +
      esc(String(idx)) +
      '" value="' +
      esc(qtyVal) +
      '" title="库存数量" />' +
      "</div>" +
      (canInline
        ? '<button type="button" class="btn btn-sm btn-outline-primary py-0 px-1 wb-excel-row-inline-save" data-excel-row-idx="' +
          esc(String(idx)) +
          '">保存</button>'
        : "") +
      (ts ? '<div class="small text-muted mt-1">同步: ' + esc(ts) + "</div>" : "") +
      "</div>"
    );
  }

  /** 批量列队展开：按 publish_snapshot 显示该行发布是否成功（需接口合并 excel_publish_row_ok）。 */
  function buildExcelPublishResultCellHtml(row) {
    var v = row && row.excel_publish_row_ok;
    if (v === undefined || v === null) {
      return '<td class="text-nowrap small text-muted">—</td>';
    }
    var ok = !!v;
    var stockBad = row && row.excel_publish_stock_ok === false;
    var priceBad = row && row.excel_publish_prices_discount_ok === false;
    var mediaBad = row && row.excel_publish_media_save_ok === false;
    var anySubFail = !!(stockBad || priceBad || mediaBad);
    var err = row && row.excel_publish_row_error != null ? String(row.excel_publish_row_error).trim() : "";
    var vc = row && row.excel_publish_vendor_code != null ? String(row.excel_publish_vendor_code).trim() : "";
    var hint = row && row.excel_publish_detail_hint != null ? String(row.excel_publish_detail_hint).trim() : "";
    var badge = !ok
      ? '<span class="badge bg-danger">失败</span>'
      : anySubFail
        ? '<span class="badge bg-warning text-dark">部分成功</span>'
        : '<span class="badge bg-success">成功</span>';
    var tip = err || hint || (vc ? "卖家编码 " + vc : "");
    var sub =
      vc !== ""
        ? '<div class="small text-muted text-truncate mt-1" style="max-width:7.5rem" title="' +
          esc(vc) +
          '">' +
          esc(vc) +
          "</div>"
        : "";
    return (
      '<td class="text-nowrap small" title="' + esc(tip) + '">' + badge + (hint && ok ? '<div class="small text-warning mt-1">' + esc(hint) + "</div>" : "") + sub + "</td>"
    );
  }

  /** 批量列队发布展开：与“已编辑”列表完全一致的行渲染（可编辑/可发布/可删除）。 */
  function renderUnclaimedRowHtmlInteractive(row, opts) {
    opts = opts || {};
    var shopMode = !!opts.shopMode;
    var cnyRubRate = opts.cnyRubRate != null && isFinite(Number(opts.cnyRubRate)) ? Number(opts.cnyRubRate) : null;
    var rowIx = opts.rowIndex != null ? opts.rowIndex : 0;
    var whList = opts.whList;
    var whLoading = !!opts.whLoading;
    var whApiSync = !!opts.whApiSync;
    var whSyncAttempted = !!opts.whSyncAttempted;
    var stockSyncPending = !!opts.stockSyncPending;
    var showPublishCol = !!opts.showPublishCol;
    var nm = row && row.nm_id != null ? String(row.nm_id) : "";
    var sku = row && row.sku != null ? String(row.sku) : nm;
    var title = row && row.title != null ? String(row.title) : "";
    var collectPriceRub =
      row && row.collect_price_display != null && String(row.collect_price_display).trim() !== ""
        ? String(row.collect_price_display)
        : "—";
    var collectPriceCny =
      row && row.collect_price_cny != null && row.collect_price_cny !== ""
        ? formatFinalPriceCny(row.collect_price_cny)
        : "";
    var cnyInit =
      row && row.publish_price_cny != null && row.publish_price_cny !== ""
        ? formatFinalPriceCny(row.publish_price_cny)
        : "";
    var thumb = row && row.thumb != null ? String(row.thumb).trim() : "";
    var thumbHtml = WbWebUtils.productThumbHtml(thumb, title);
    var titleLinkNmId = nm;
    if (shopMode) {
      var snmForLink = row && row.publish_seller_nm_id;
      var snmInt = parseInt(String(snmForLink != null ? snmForLink : ""), 10);
      titleLinkNmId =
        !isNaN(snmInt) && snmInt > 0 ? String(snmInt) : "";
    }
    var shopNmLine =
      formatPublishSellerNmCell(row) !== "—"
        ? '<div class="text-start small text-success mt-1">本店 nmID: ' + esc(formatPublishSellerNmCell(row)) + "</div>"
        : "";
    var priceCols;
    if (shopMode) {
      var canWh = excelRowCanShowWhInline(row, whList, whLoading);
      priceCols =
        '<td class="text-nowrap">' +
        buildExcelShopPriceCellHtml(row, rowIx, !canWh) +
        "</td>" +
        '<td class="text-nowrap">' +
        buildExcelShopWarehouseCellHtml(
          row,
          rowIx,
          whList,
          whLoading,
          whApiSync,
          whSyncAttempted,
          stockSyncPending
        ) +
        "</td>";
    } else {
      priceCols =
        '<td class="text-nowrap">' +
        '<div class="fw-semibold">' +
        esc(collectPriceRub) +
        "</div>" +
        (collectPriceCny
          ? '<div class="small text-danger">¥' + esc(collectPriceCny) + "</div>"
          : '<div class="small text-muted">—</div>') +
        "</td>" +
        '<td class="text-nowrap">' +
        '<input type="number" min="0.01" step="0.01" class="form-control form-control-sm d-inline-block wb-final-price-cny-input" ' +
        'style="max-width:8rem" inputmode="decimal" data-nm-id="' +
        esc(nm) +
        '" data-initial-cny="' +
        esc(cnyInit) +
        '" value="' +
        esc(cnyInit) +
        '" title="人民币最终成交价；失焦保存。点「发布」或弹窗内确认发布前会自动写入数据库，与编辑页保存并发布所用价格一致" />' +
        "</td>";
    }
    return (
      '<tr data-nm-id="' +
      esc(nm) +
      '">' +
      '<td class="bs-checkbox" style="width:36px">' +
      '<label><input data-nm-id="' +
      esc(nm) +
      '" name="btSelectItem" type="checkbox" /><span></span></label>' +
      "</td>" +
      '<td class="text-start" style="width:400px">' +
      '<div class="d-flex align-items-start">' +
      thumbHtml +
      '<div class="flex-fill ms-2">' +
      '<div class="text-start mb-3 multi-text-truncate collect-product-title" data-title="' +
      esc(title) +
      '" style="max-width:300px" aria-expanded="false">' +
      WbWebUtils.productTitleLinkHtml(title, titleLinkNmId) +
      "</div>" +
      '<div class="text-start">SKU: ' +
      esc(sku) +
      '</div><div class="text-start small text-muted mt-1"><i class="fa fa-object-group me-1" aria-hidden="true"></i>上家 imt: ' +
      esc(formatSourceImtId(row)) +
      "</div>" +
      shopNmLine +
      "</div></div></td>" +
      '<td class="text-nowrap">' +
      esc(
        shopMode &&
          row.subject_display != null &&
          String(row.subject_display).trim() !== ""
          ? String(row.subject_display).trim()
          : WbWebUtils.resolveSubjectDisplay(row)
      ) +
      "</td>" +
      (showPublishCol ? buildExcelPublishResultCellHtml(row) : "") +
      priceCols +
      '<td class="text-nowrap">' +
      '<a class="btn btn-sm btn-outline-primary me-1" href="edit-product.html?nm_id=' +
      encodeURIComponent(nm) +
      '">编辑</a>' +
      '<button type="button" class="btn btn-sm btn-primary wb-btn-publish" data-nm-id="' +
      esc(nm) +
      '">发布</button>' +
      "</td>" +
      '<td class="text-nowrap">' +
      '<button type="button" class="btn btn-sm btn-outline-danger wb-claimed-row-delete" data-nm-id="' +
      esc(nm) +
      '" title="从采集箱删除本条记录">删除</button>' +
      "</td></tr>"
    );
  }

  /** 列表接口 `imt_id`：上家 Wildberries 卡片的 imtID，同款多 SKU 常相同 */
  function formatSourceImtId(row) {
    var v = row && row.imt_id;
    if (v == null || v === "") return "—";
    var n = parseInt(String(v), 10);
    return !isNaN(n) ? String(n) : "—";
  }

  /** 有效上家 imt 才参与合并；无效则该行独立展示（与选品市场一致） */
  function collectedImtGroupKey(it) {
    var v = it && it.imt_id;
    var n = parseInt(String(v != null ? v : ""), 10);
    if (!isNaN(n) && n > 0) return "imt:" + n;
    return null;
  }

  function collectedCountImtOccurrencesOnPage(items) {
    var m = {};
    var i, g;
    for (i = 0; i < items.length; i++) {
      g = collectedImtGroupKey(items[i]);
      if (!g) continue;
      m[g] = (m[g] || 0) + 1;
    }
    return m;
  }

  /** @returns {{ it: object, mergeExtra: number }[]} */
  function collectedItemsForDisplay(items, mergeOn) {
    var arr = Array.isArray(items) ? items : [];
    if (!mergeOn) {
      return arr.map(function (it) {
        return { it: it, mergeExtra: 0 };
      });
    }
    var counts = collectedCountImtOccurrencesOnPage(arr);
    var seen = {};
    var out = [];
    var i, it, g, c;
    for (i = 0; i < arr.length; i++) {
      it = arr[i];
      g = collectedImtGroupKey(it);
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

  /**
   * 合并同类 SKU 显示开启时：勾选代表行视为选中本页内该上家 imt 的全部 nm（与选品市场逻辑一致）。
   * checkedIds：当前勾选的 data-nm-id（字符串或数字均可）。
   */
  function expandNmIdsByImtMergeOnPage(checkedIds, pageItems, mergeOn) {
    var ints = [];
    var j;
    for (j = 0; j < (checkedIds || []).length; j++) {
      var v = parseInt(String(checkedIds[j]), 10);
      if (!isNaN(v) && v > 0) ints.push(v);
    }
    if (!mergeOn || !Array.isArray(pageItems) || !pageItems.length) {
      return ints.map(function (n) {
        return String(n);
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
      var g = collectedImtGroupKey(row);
      if (g) takeImt[g] = true;
    }
    var out = [];
    var seen = {};
    for (j = 0; j < pageItems.length; j++) {
      var r2 = pageItems[j];
      var n2 =
        r2 && r2.nm_id != null ? parseInt(String(r2.nm_id), 10) : NaN;
      if (isNaN(n2) || n2 <= 0) continue;
      var g2 = collectedImtGroupKey(r2);
      if (g2 && takeImt[g2]) {
        if (!seen[n2]) {
          seen[n2] = true;
          out.push(String(n2));
        }
      } else if (!g2 && checked[n2]) {
        if (!seen[n2]) {
          seen[n2] = true;
          out.push(String(n2));
        }
      }
    }
    return out;
  }

  function syncCollectingMergeBtn() {
    var btn = document.getElementById("wb-collecting-merge-imt-btn");
    if (!btn) return;
    btn.disabled = state.collectingLoading;
    btn.textContent = state.collectingFrontendMergeImt ? "恢复全部行" : "合并同类SKU";
    btn.setAttribute("aria-pressed", state.collectingFrontendMergeImt ? "true" : "false");
    btn.classList.toggle("active", state.collectingFrontendMergeImt);
  }

  function syncUnclaimedMergeBtn() {
    var btn = document.getElementById("wb-unclaimed-merge-imt-btn");
    if (!btn) return;
    btn.disabled = state.loading;
    btn.textContent = state.unclaimedFrontendMergeImt ? "恢复全部行" : "合并同类SKU";
    btn.setAttribute("aria-pressed", state.unclaimedFrontendMergeImt ? "true" : "false");
    btn.classList.toggle("active", state.unclaimedFrontendMergeImt);
  }

  function setText(selector, text) {
    var el = document.querySelector(selector);
    if (el) el.textContent = text;
  }

  function authFetch(url, options) {
    return fetch(url, typeof WbSession !== "undefined" ? WbSession.withAuth(options || {}) : options || {});
  }

  function postJson(url, body) {
    return authFetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    }).then(function (r) {
      if (r.status === 401) {
        redirectToLogin();
        return Promise.reject(new Error("401"));
      }
      return r.json().then(function (data) {
        return { ok: r.ok, status: r.status, data: data };
      });
    });
  }

  // 已移除：导入 Cookie 相关功能

  function bindExcelTasksActionsOnce() {
    var host = document.getElementById("wb-excel-tasks-content");
    if (!host || host.dataset.bound === "1") return;
    host.dataset.bound = "1";

    function _selectedExcelTaskIds() {
      var out = [];
      host.querySelectorAll("input.wb-excel-task-select:checked").forEach(function (inp) {
        var tid = inp.getAttribute("data-excel-task-id");
        if (tid) out.push(String(tid).trim());
      });
      return out.filter(function (x) {
        return x;
      });
    }

    host.addEventListener("change", function (ev) {
      var t = ev.target;
      if (t && t.classList && t.classList.contains("wb-excel-task-select")) {
        syncExcelTaskBatchDeleteButton();
      }
    });

    var chkAll = document.getElementById("wb-excel-task-select-all");
    if (chkAll) {
      chkAll.addEventListener("change", function () {
        var on = !!chkAll.checked;
        host.querySelectorAll("input.wb-excel-task-select").forEach(function (inp) {
          inp.checked = on;
        });
        syncExcelTaskBatchDeleteButton();
      });
    }

    var btnBatchDel = document.getElementById("wb-excel-task-batch-delete");
    if (btnBatchDel) {
      btnBatchDel.addEventListener("click", function () {
        var ids = _selectedExcelTaskIds();
        if (!ids.length) {
          alert("请先勾选要删除的任务");
          return;
        }
        if (
          !confirm(
            "确定批量删除已勾选任务？\n仅删除任务记录，不会删除采集箱商品。\n\n任务数：" + ids.length
          )
        ) {
          return;
        }

        function withTimeout(promise, ms, label) {
          var t = null;
          var to = new Promise(function (_resolve, reject) {
            t = setTimeout(function () {
              reject(new Error((label || "请求") + "超时"));
            }, typeof ms === "number" && ms > 0 ? ms : 8000);
          });
          return Promise.race([promise, to]).finally(function () {
            if (t) clearTimeout(t);
          });
        }

        // ─── 乐观删除：先把表格里这些行立刻摘掉，UI 即时反馈 ───
        // 任务号绝大多数是纯数字，但为保险用 CSS.escape；不支持时就简单兜底（替换问号/引号）
        var _esc =
          (typeof CSS !== "undefined" && typeof CSS.escape === "function")
            ? CSS.escape
            : function (s) { return String(s || "").replace(/["\\]/g, "\\$&"); };
        var tbody = document.getElementById("wb-excel-task-tbody");
        if (tbody) {
          ids.forEach(function (tid) {
            // 主行
            var chk = tbody.querySelector(
              '.wb-excel-task-select[data-excel-task-id="' + _esc(tid) + '"]'
            );
            var mainTr = chk ? chk.closest("tr") : null;
            if (mainTr) mainTr.remove();
            // 该任务的 detail 行（如有展开）
            var detailTr = tbody.querySelector(
              'tr[data-excel-task-detail="' + _esc(tid) + '"]'
            );
            if (detailTr) detailTr.remove();
          });
          if (!tbody.querySelector("tr")) {
            tbody.innerHTML =
              '<tr><td class="text-center text-muted py-4" colspan="11">暂无任务</td></tr>';
          }
        }
        // 同步从本地发布队列中移除
        var q0 = state.excelPublishQueue || [];
        var rmSet = {};
        ids.forEach(function (x) { rmSet[String(x)] = true; });
        var nextQ = q0.filter(function (j) {
          var t = String((j && j.task_id) || "").trim();
          return !rmSet[t];
        });
        if (nextQ.length !== q0.length) {
          state.excelPublishQueue = nextQ;
          state.excelPublishInFlight = false;
          persistExcelPublishQueueToStorage();
        }
        try { if (chkAll) chkAll.checked = false; } catch (e2) {}
        syncExcelTaskBatchDeleteButton();
        btnBatchDel.disabled = true;
        btnBatchDel.textContent = "删除中…(0/" + ids.length + ")";

        // ─── 后台并发发 DELETE：最多 6 路并发，单条 8s 超时 ───
        var done = 0;
        var failed = [];
        var CONCURRENCY = 6;
        var queue = ids.slice();

        function pump() {
          if (!queue.length) return Promise.resolve();
          var tid = queue.shift();
          return withTimeout(
            postJson("/api/excel-tasks/delete", { task_id: tid }),
            8000,
            "删除任务 " + tid
          )
            .then(function (res) {
              if (!res.ok || !res.data || !res.data.ok) {
                var err = (res.data && res.data.error) || "HTTP " + (res.status || "?");
                failed.push({ tid: tid, err: err });
              }
            })
            .catch(function (e) {
              failed.push({ tid: tid, err: e.message || String(e) });
            })
            .finally(function () {
              done += 1;
              try {
                btnBatchDel.textContent = "删除中…(" + done + "/" + ids.length + ")";
              } catch (e3) {}
              return pump();
            });
        }

        var workers = [];
        for (var w = 0; w < Math.min(CONCURRENCY, ids.length); w++) {
          workers.push(pump());
        }
        Promise.all(workers).finally(function () {
          btnBatchDel.disabled = false;
          syncExcelTaskBatchDeleteButton();
          if (failed.length) {
            var sample = failed
              .slice(0, 5)
              .map(function (f) { return f.tid + "（" + f.err + "）"; })
              .join("\n");
            window.alert(
              "删除完成：成功 " + (ids.length - failed.length) + " / 失败 " + failed.length +
              "\n\n失败示例：\n" + sample +
              (failed.length > 5 ? "\n…还有 " + (failed.length - 5) + " 条" : "") +
              "\n\n稍后将刷新最新列表以同步状态。"
            );
            // 失败的任务前台已被乐观摘掉，但服务端仍存在 → 拉一次最新列表把它们补回去显示
            loadExcelTasksPlaceholder();
          } else {
            try { btnBatchDel.textContent = "批量删除任务"; } catch (e4) {}
          }
        });
      });
    }

    function onExcelShopPricePreviewEv(ev) {
      var t = ev.target;
      if (!t || !t.classList) return;
      if (
        !t.classList.contains("wb-excel-price-inline-cny") &&
        !t.classList.contains("wb-excel-price-inline-disc")
      ) {
        return;
      }
      var wrap = t.closest(".wb-excel-price-cell");
      if (wrap) updateExcelShopPriceBasicPreview(wrap);
    }
    host.addEventListener("input", onExcelShopPricePreviewEv);
    host.addEventListener("change", onExcelShopPricePreviewEv);

    var excelShopWarehousesList = null;
    var excelShopWarehousesLoading = false;
    var excelShopWarehousesSid = "";

    function findExcelTaskDetailRowById(taskId) {
      var tid = String(taskId || "").trim();
      if (!tid) return null;
      var rows = host.querySelectorAll("tr.wb-excel-task-detail");
      for (var i = 0; i < rows.length; i++) {
        if (String(rows[i].getAttribute("data-excel-task-detail") || "").trim() === tid) return rows[i];
      }
      return null;
    }

    function findExcelTaskItemsHostById(taskId) {
      var det = findExcelTaskDetailRowById(taskId);
      if (!det) return null;
      return det.querySelector(".wb-excel-task-items");
    }

    /** 与 excel-tasks/items 并行拉仓库列表，避免店铺模式下二次串行等待 */
    function prefetchExcelExpandWarehouses(sid) {
      var s = String(sid || "").trim();
      if (!s) {
        excelShopWarehousesLoading = false;
        return Promise.resolve(null);
      }
      excelShopWarehousesLoading = true;
      return authFetch("/api/user/shops/warehouses?seller_sid=" + encodeURIComponent(s), {})
        .then(function (r) {
          if (r.status === 401) {
            redirectToLogin();
            return Promise.reject(new Error("401"));
          }
          return r.json();
        })
        .then(function (data) {
          excelShopWarehousesLoading = false;
          if (data && data.ok && Array.isArray(data.warehouses)) {
            excelShopWarehousesList = data.warehouses.map(function (w) {
              return {
                id: w.id,
                name: w.name != null ? String(w.name).trim() : "未命名仓库",
              };
            });
          } else {
            excelShopWarehousesList = [];
          }
          excelShopWarehousesSid = s;
          return data;
        })
        .catch(function (e) {
          excelShopWarehousesLoading = false;
          excelShopWarehousesList = [];
          excelShopWarehousesSid = s;
          if (e && e.message === "401") return Promise.reject(e);
          return null;
        });
    }

    /** 删除采集箱记录后刷新批量列队展开表格（与首次展开拉取 items 一致，不含 missing 同步轮询） */
    function reloadExcelTaskItemsIntoHost(itemsHostEl, tid0) {
      if (!itemsHostEl || !tid0) return;
      var tidStr = String(tid0).trim();
      if (!tidStr) return;
      itemsHostEl._wbExcelWhBackfillScheduled = false;
      itemsHostEl._wbExcelWhApiSyncing = false;
      itemsHostEl._wbExcelWhSyncAttempted = false;
      itemsHostEl._wbExcelPriceBackfillScheduled = false;
      var sidWh = globalSellerSid() || "";
      Promise.all([
        postJson("/api/excel-tasks/items", { task_id: tidStr, seller_sid: sidWh }),
        prefetchExcelExpandWarehouses(sidWh),
      ])
        .then(function (pair) {
          var res = pair[0];
          if (!res.ok || !res.data || !res.data.ok) return;
          var its = Array.isArray(res.data.items) ? res.data.items : [];
          var cnyRate =
            res.data.cny_rub_rate != null && isFinite(Number(res.data.cny_rub_rate))
              ? Number(res.data.cny_rub_rate)
              : null;
          renderExcelTaskItemsTable(itemsHostEl, tidStr, its, "", cnyRate);
          scheduleExcelExpandWarehouseBackfill(itemsHostEl, tidStr, its, "", cnyRate, sidWh);
          scheduleExcelExpandPriceBackfill(itemsHostEl, tidStr, its);
        })
        .catch(function () {});
    }

    function pollExcelExpandStockSyncUntilDone(runId) {
      return new Promise(function (resolve, reject) {
        var tries = 0;
        function tick() {
          tries += 1;
          authFetch(
            "/api/wb/all-products/stock-sync-status?run_id=" + encodeURIComponent(String(runId)),
            {}
          )
            .then(function (r) {
              if (r.status === 401) {
                redirectToLogin();
                return Promise.reject(new Error("401"));
              }
              return r.json();
            })
            .then(function (data) {
              if (!data || !data.ok) {
                reject(new Error((data && data.error) || "库存同步进度查询失败"));
                return;
              }
              if (data.running) {
                if (tries < 900) {
                  setTimeout(tick, 800);
                } else {
                  reject(new Error("库存同步超时"));
                }
                return;
              }
              if (data.phase === "failed") {
                reject(new Error(data.note || "库存同步失败"));
                return;
              }
              resolve(data);
            })
            .catch(function (e) {
              reject(e && e.message ? e : new Error(String(e)));
            });
        }
        setTimeout(tick, 400);
      });
    }

    function runExcelExpandStockBackfill(itemsHost, tid0, its, noteHtml, cnyRate, sidForWh) {
      if (!itemsHost || !sidForWh || itemsHost._wbExcelStockBackfillRunning) return;
      itemsHost._wbExcelStockBackfillRunning = true;
      itemsHost._wbExcelStockSyncPending = true;
      itemsHost._wbExcelLastCnyRate = cnyRate;
      itemsHost._wbExcelNoteHtml = noteHtml || "";
      renderExcelTaskItemsTable(itemsHost, tid0, its, itemsHost._wbExcelNoteHtml, cnyRate);

      postJson("/api/wb/all-products/stock-sync", { seller_sid: sidForWh })
        .then(function (res) {
          if (!res.ok || !res.data || !res.data.ok) {
            throw new Error((res.data && (res.data.error || res.data.note)) || "库存同步启动失败");
          }
          var d = res.data;
          if (!d.async || d.run_id == null) {
            return postJson("/api/excel-tasks/items", { task_id: tid0, seller_sid: sidForWh });
          }
          return pollExcelExpandStockSyncUntilDone(d.run_id).then(function () {
            return postJson("/api/excel-tasks/items", { task_id: tid0, seller_sid: sidForWh });
          });
        })
        .then(function (res2) {
          itemsHost._wbExcelStockBackfillRunning = false;
          itemsHost._wbExcelStockSyncPending = false;
          if (!res2 || !res2.ok || !res2.data || !res2.data.ok) return;
          var its2 = Array.isArray(res2.data.items) ? res2.data.items : [];
          var cnyRate2 =
            res2.data.cny_rub_rate != null && isFinite(Number(res2.data.cny_rub_rate))
              ? Number(res2.data.cny_rub_rate)
              : cnyRate;
          itemsHost._wbExcelLastCnyRate = cnyRate2;
          itemsHost._wbExcelItemsSnapshot = its2.slice();
          renderExcelTaskItemsTable(itemsHost, tid0, its2, itemsHost._wbExcelNoteHtml || "", cnyRate2);
        })
        .catch(function (e) {
          itemsHost._wbExcelStockBackfillRunning = false;
          itemsHost._wbExcelStockSyncPending = false;
          if (e && e.message === "401") return;
          renderExcelTaskItemsTable(itemsHost, tid0, its, itemsHost._wbExcelNoteHtml || "", cnyRate);
        });
    }

    function runExcelExpandWarehouseBackfillAfterRenderInner(itemsHost, tid0, its, sidForWh) {
      if (!itemsHost || !sidForWh) return;
      var shopMode =
        its && its.length && String((its[0] && its[0].remark) || "").indexOf("店铺数据") >= 0;
      if (!shopMode) return;

      var whArr = excelShopWarehousesList || [];
      var needSellerWh = whArr.length === 0;

      var needStockTxt = false;
      var i;
      for (i = 0; i < its.length; i++) {
        var row = its[i];
        if (!excelRowNeedsWhUi(row)) continue;
        if (excelRowWhDisplayText(row)) continue;
        var snm = row && row.publish_seller_nm_id;
        var sn = snm != null ? parseInt(String(snm), 10) : NaN;
        if (!isNaN(sn) && sn > 0) needStockTxt = true;
      }

      var cnyRate = itemsHost._wbExcelLastCnyRate;
      var noteHtml = itemsHost._wbExcelNoteHtml || "";

      function rerender() {
        renderExcelTaskItemsTable(
          itemsHost,
          tid0,
          its,
          noteHtml,
          cnyRate != null && isFinite(Number(cnyRate)) ? Number(cnyRate) : null
        );
      }

      function afterWhResolved() {
        itemsHost._wbExcelWhApiSyncing = false;
        itemsHost._wbExcelWhSyncAttempted = true;
        rerender();
        if (needStockTxt) {
          runExcelExpandStockBackfill(itemsHost, tid0, its, noteHtml, cnyRate, sidForWh);
        }
      }

      if (needSellerWh) {
        itemsHost._wbExcelWhApiSyncing = true;
        itemsHost._wbExcelWhSyncAttempted = false;
        rerender();
        postJson("/api/user/shops/warehouses-sync", { seller_sid: sidForWh })
          .then(function () {
            return prefetchExcelExpandWarehouses(sidForWh);
          })
          .then(function () {
            afterWhResolved();
          })
          .catch(function () {
            afterWhResolved();
          });
      } else {
        itemsHost._wbExcelWhSyncAttempted = true;
        rerender();
        if (needStockTxt) {
          runExcelExpandStockBackfill(itemsHost, tid0, its, noteHtml, cnyRate, sidForWh);
        }
      }
    }

    function scheduleExcelExpandWarehouseBackfill(itemsHost, tid0, its, noteHtml, cnyRate, sidForWh) {
      if (!itemsHost || itemsHost._wbExcelWhBackfillScheduled) return;
      itemsHost._wbExcelWhBackfillScheduled = true;
      itemsHost._wbExcelNoteHtml = noteHtml || "";
      itemsHost._wbExcelLastCnyRate = cnyRate;
      setTimeout(function () {
        runExcelExpandWarehouseBackfillAfterRenderInner(itemsHost, tid0, its, sidForWh);
      }, 0);
    }

    function renderExcelTaskItemsTable(itemsHostEl, tid, its, noteHtml, cnyRubRate) {
      if (!itemsHostEl) return;
      itemsHostEl._wbExcelNoteHtml = noteHtml || "";
      var whApiSF = !!itemsHostEl._wbExcelWhApiSyncing;
      var whAttF = !!itemsHostEl._wbExcelWhSyncAttempted;
      var stPenF = !!itemsHostEl._wbExcelStockSyncPending;
      var shopMode =
        its &&
        its.length &&
        String((its[0] && its[0].remark) || "").indexOf("店铺数据") >= 0;
      if (shopMode) {
        var sidCur = globalSellerSid() || "";
        if (excelShopWarehousesSid !== sidCur) {
          excelShopWarehousesList = null;
          excelShopWarehousesSid = sidCur;
        }
        if (excelShopWarehousesList === null && !excelShopWarehousesLoading && sidCur) {
          excelShopWarehousesLoading = true;
          authFetch("/api/user/shops/warehouses?seller_sid=" + encodeURIComponent(sidCur), {})
            .then(function (r) {
              if (r.status === 401) {
                redirectToLogin();
                return Promise.reject(new Error("401"));
              }
              return r.json();
            })
            .then(function (data) {
              excelShopWarehousesLoading = false;
              if (data && data.ok && Array.isArray(data.warehouses)) {
                excelShopWarehousesList = data.warehouses.map(function (w) {
                  return {
                    id: w.id,
                    name: w.name != null ? String(w.name).trim() : "未命名仓库",
                  };
                });
              } else {
                excelShopWarehousesList = [];
              }
              renderExcelTaskItemsTable(itemsHostEl, tid, its, noteHtml, cnyRubRate);
            })
            .catch(function (e) {
              excelShopWarehousesLoading = false;
              excelShopWarehousesList = [];
              if (e && e.message === "401") return;
              renderExcelTaskItemsTable(itemsHostEl, tid, its, noteHtml, cnyRubRate);
            });
        }
      }
      var rate = cnyRubRate != null && isFinite(Number(cnyRubRate)) ? Number(cnyRubRate) : null;
      var showPublishCol = (its || []).some(function (it) {
        return it && typeof it.excel_publish_row_ok === "boolean";
      });
      var rows = (its || [])
        .map(function (it, ix) {
          return renderUnclaimedRowHtmlInteractive(it, {
            shopMode: shopMode,
            cnyRubRate: rate,
            rowIndex: ix,
            whList: excelShopWarehousesList,
            whLoading: excelShopWarehousesLoading,
            whApiSync: whApiSF,
            whSyncAttempted: whAttF,
            stockSyncPending: stPenF,
            showPublishCol: showPublishCol,
          });
        })
        .join("");
      var publishTh = showPublishCol
        ? '<th class="text-nowrap text-transform-none" style="min-width:5.5rem"><div class="th-inner">发布结果</div></th>'
        : "";
      var priceHeader = shopMode
        ? '<th class="text-nowrap text-transform-none"><div class="th-inner">价格</div></th>' +
          '<th class="text-nowrap text-transform-none"><div class="th-inner">所在仓库</div></th>'
        : '<th class="text-nowrap text-transform-none"><div class="th-inner">采集价格</div></th>' +
          '<th class="text-nowrap text-transform-none"><div class="th-inner">最终价格（¥）</div></th>';
      var colspanEmpty = (shopMode ? 7 : 8) + (showPublishCol ? 1 : 0);
      itemsHostEl.innerHTML =
        (noteHtml ? noteHtml : "") +
        '<div class="bootstrap-table bootstrap5">' +
        '<div class="fixed-table-container border rounded overflow-hidden">' +
        '<table class="table table-hover table-center table-vcenter mb-0">' +
        '<thead class="table-light"><tr>' +
        '<th class="bs-checkbox text-transform-none" style="width:36px"><div class="th-inner"><label><input type="checkbox" data-excel-task-master="' +
        esc(tid) +
        '" /><span></span></label></div></th>' +
        '<th class="text-start text-transform-none" style="width:400px"><div class="th-inner">商品信息</div></th>' +
        '<th class="text-nowrap text-transform-none"><div class="th-inner">类目</div></th>' +
        publishTh +
        priceHeader +
        '<th class="text-nowrap text-transform-none" style="min-width:200px"><div class="th-inner">操作</div></th>' +
        '<th class="text-nowrap text-transform-none" style="min-width:72px"><div class="th-inner">删除</div></th>' +
        "</tr></thead>" +
        "<tbody>" +
        (rows ||
          '<tr><td class="text-center text-muted py-4" colspan="' +
          String(colspanEmpty) +
          '">无商品</td></tr>') +
        "</tbody></table></div></div>";
      if (shopMode) {
        itemsHostEl._wbExcelItemsSnapshot = (its || []).slice();
        itemsHostEl.querySelectorAll(".wb-excel-price-cell").forEach(function (w) {
          updateExcelShopPriceBasicPreview(w);
        });
      } else {
        itemsHostEl._wbExcelItemsSnapshot = null;
      }
    }

    function excelExpandRowBaselineDiscount(row) {
      var disc =
        row && row.price_api_discount_pct != null ? parseInt(String(row.price_api_discount_pct), 10) : NaN;
      if (isFinite(disc) && !isNaN(disc)) return disc;
      var f = excelShopRowFinalCny(row);
      var b = excelPriceNum2(row && row.price_api_basic_cny);
      var c = excelCalcDiscountPct(b, f);
      return c != null && isFinite(c) ? c : 0;
    }
    function excelExpandRowNeedsPriceSave(root, idx, row) {
      if (!row || row.publish_seller_nm_id == null) return false;
      var wrap = root.querySelector('.wb-excel-price-cell[data-excel-row-idx="' + String(idx) + '"]');
      if (!wrap) return false;
      var inp = wrap.querySelector(".wb-excel-price-inline-cny");
      var discInp = wrap.querySelector(".wb-excel-price-inline-disc");
      var raw = inp ? String(inp.value || "").trim().replace(",", ".") : "";
      var v = parseFloat(raw);
      if (!isFinite(v) || v <= 0) return false;
      var finalCny = excelShopRowFinalCny(row);
      var fallback = row.list_price_cny_main != null ? excelPriceNum2(row.list_price_cny_main) : NaN;
      var baselineCny = isFinite(finalCny) && finalCny > 0 ? finalCny : fallback;
      var cnyDirty = !isFinite(baselineCny) || Math.round(v * 100) !== Math.round(baselineCny * 100);
    if (cnyDirty) return true;
    var dRaw = discInp ? String(discInp.value || "").trim() : "";
    var baseDisc = excelExpandRowBaselineDiscount(row);
    var domDisc = dRaw === "" ? baseDisc : parseInt(dRaw, 10);
    if (dRaw !== "" && (!isFinite(domDisc) || isNaN(domDisc))) return false;
    if (dRaw === "") domDisc = baseDisc;
    var discDirty = (parseInt(String(baseDisc), 10) || 0) !== (parseInt(String(domDisc), 10) || 0);
    return discDirty;
  }
    function excelExpandRowNeedsStockSave(root, idx, row) {
      if (!row) return false;
      var sku = row.sku != null ? String(row.sku).trim() : "";
      var chrtRaw = row.chrt_id;
      var chrt = chrtRaw != null && chrtRaw !== "" ? parseInt(String(chrtRaw), 10) : NaN;
      if (!sku && (isNaN(chrt) || chrt < 1)) return false;
      var sel = root.querySelector('.wb-excel-wh-inline-select[data-excel-row-idx="' + String(idx) + '"]');
      var inp = root.querySelector('.wb-excel-wh-inline-amt[data-excel-row-idx="' + String(idx) + '"]');
      if (!sel || !inp) return false;
      var wid = String(sel.value || "").trim();
      if (!wid) return false;
      var amt = parseInt(String(inp.value || "").trim(), 10);
      if (isNaN(amt) || amt < 0) return false;
      var wh = excelRowWhDisplayText(row);
      var seed = excelWhLineSeed(row, wh, excelShopWarehousesList || []);
      var widBase = String(seed.wid || "");
      var qtyBase = String(seed.qty !== "" ? seed.qty : "0");
      return String(wid) !== widBase || String(amt) !== qtyBase;
    }
    function excelExpandPriceSubmitPromise(root, idx, row, sellerSid) {
      var wrap = root.querySelector('.wb-excel-price-cell[data-excel-row-idx="' + String(idx) + '"]');
      if (!wrap) return Promise.reject(new Error("找不到价格编辑区"));
      var inp = wrap.querySelector(".wb-excel-price-inline-cny");
      var discInp = wrap.querySelector(".wb-excel-price-inline-disc");
      var raw = inp ? String(inp.value || "").trim().replace(",", ".") : "";
      var v = parseFloat(raw);
      if (!isFinite(v) || v <= 0) return Promise.reject(new Error("请输入大于 0 的人民币金额"));
      var nm = parseInt(String(row.publish_seller_nm_id), 10);
      if (!isFinite(nm) || nm < 1) return Promise.reject(new Error("缺少本店 nmID"));
      var dRaw = discInp ? String(discInp.value || "").trim() : "";
      var baseRaw = wrap.getAttribute("data-baseline-discount");
      var baseDisc = parseInt(String(baseRaw != null ? baseRaw : "0"), 10);
      if (!isFinite(baseDisc) || isNaN(baseDisc)) baseDisc = 0;
      baseDisc = Math.max(0, Math.min(99, baseDisc));
      var domDisc;
      if (dRaw === "") {
        domDisc = baseDisc;
      } else {
        domDisc = parseInt(dRaw, 10);
        if (!isFinite(domDisc) || isNaN(domDisc) || domDisc < 0 || domDisc > 99) {
          return Promise.reject(new Error("折扣须为 0–99 的整数"));
        }
      }
      var payload = { seller_sid: sellerSid, nm_id: nm, price_cny: v, discount_pct: domDisc };
      return authFetch("/api/wb/all-products/inline-price", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      }).then(function (r) {
        if (r.status === 401) {
          redirectToLogin();
          return Promise.reject(new Error("401"));
        }
        return r.text().then(function (text) {
          var data = null;
          try {
            data = text ? JSON.parse(text) : null;
          } catch (e) {
            data = { ok: false, error: (text && String(text).slice(0, 200)) || "非 JSON" };
          }
          return { ok: r.ok, data: data };
        });
      }).then(function (res) {
        if (!res.ok || !res.data || !res.data.ok) {
          return Promise.reject(new Error((res.data && (res.data.error || res.data.note)) || "价格提交失败"));
        }
      });
    }
    function excelExpandStockSubmitPromise(root, idx, row, sellerSid) {
      var sku = row.sku != null ? String(row.sku).trim() : "";
      var chrtRaw = row.chrt_id;
      var chrt = chrtRaw != null && chrtRaw !== "" ? parseInt(String(chrtRaw), 10) : NaN;
      if (!sku && (isNaN(chrt) || chrt < 1)) {
        return Promise.reject(new Error("该行缺少条码与 chrtID，无法写入库存"));
      }
      var sel = root.querySelector('.wb-excel-wh-inline-select[data-excel-row-idx="' + String(idx) + '"]');
      var inp = root.querySelector('.wb-excel-wh-inline-amt[data-excel-row-idx="' + String(idx) + '"]');
      var wid = sel ? String(sel.value || "").trim() : "";
      var amt = inp ? parseInt(String(inp.value || "").trim(), 10) : NaN;
      if (!wid) return Promise.reject(new Error("请先选择卖家仓库"));
      if (isNaN(amt) || amt < 0) return Promise.reject(new Error("数量须为大于等于 0 的整数"));
      var line = { amount: amt };
      if (!isNaN(chrt) && chrt >= 1) line.chrtId = chrt;
      else if (sku) line.sku = sku;
      else return Promise.reject(new Error("缺少条码与 chrtID"));
      var stockPayload = {
        seller_sid: sellerSid,
        warehouse_id: parseInt(wid, 10),
        stocks: [line],
      };
      /* 与店铺商品表 nm_id 一致，供服务端回写 stock_warehouses_json（勿用采集箱 nm_id） */
      var snmStock = row.publish_seller_nm_id != null ? parseInt(String(row.publish_seller_nm_id), 10) : NaN;
      if (!isNaN(snmStock) && snmStock > 0) stockPayload.nm_id = snmStock;
      return authFetch("/api/wb/stock-mgmt/update-stocks", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(stockPayload),
      }).then(function (r) {
        if (r.status === 401) {
          redirectToLogin();
          return Promise.reject(new Error("401"));
        }
        return r.json().then(function (data) {
          return { ok: r.ok, data: data };
        });
      }).then(function (res) {
        if (!res.ok || !res.data || !res.data.ok) {
          return Promise.reject(new Error((res.data && res.data.error) || "库存提交失败"));
        }
      });
    }
    function submitExcelExpandRowInlineSave(saveBtn) {
      var idx = parseInt(String(saveBtn.getAttribute("data-excel-row-idx") || "").trim(), 10);
      if (isNaN(idx)) return;
      var root = saveBtn.closest(".wb-excel-task-items");
      if (!root) return;
      var snap = root._wbExcelItemsSnapshot;
      if (!snap || !snap[idx]) {
        window.alert("行数据未就绪，请收起展开后重新打开再试。");
        return;
      }
      var row = snap[idx];
      var tidR = String(root.getAttribute("data-excel-task-items") || "").trim();
      if (!tidR) {
        window.alert("缺少任务编号，无法保存。");
        return;
      }
      var sid = globalSellerSid();
      if (!sid) {
        window.alert("请先在左侧栏选择当前店铺");
        return;
      }
      var needP = excelExpandRowNeedsPriceSave(root, idx, row);
      var needS = excelExpandRowNeedsStockSave(root, idx, row);
      if (!needP && !needS) {
        window.alert("没有改动需要保存");
        return;
      }
      saveBtn.disabled = true;
      var chain = Promise.resolve();
      if (needP) {
        chain = chain.then(function () {
          return excelExpandPriceSubmitPromise(root, idx, row, sid);
        });
      }
      if (needS) {
        chain = chain.then(function () {
          return excelExpandStockSubmitPromise(root, idx, row, sid);
        });
      }
      chain
        .then(function () {
          return postJson("/api/excel-tasks/items", { task_id: tidR, seller_sid: sid });
        })
        .then(function (r2) {
          if (!r2.ok || !r2.data || !r2.data.ok) {
            window.alert((r2.data && r2.data.error) || "刷新列表失败");
            return;
          }
          var its2 = Array.isArray(r2.data.items) ? r2.data.items : [];
          var rate2 =
            r2.data.cny_rub_rate != null && isFinite(Number(r2.data.cny_rub_rate))
              ? Number(r2.data.cny_rub_rate)
              : null;
          renderExcelTaskItemsTable(root, tidR, its2, "", rate2);
        })
        .catch(function (e) {
          if (e && e.message === "401") return;
          window.alert((e && e.message) || String(e));
        })
        .then(function () {
          saveBtn.disabled = false;
        });
    }

    host.addEventListener("click", function (ev) {
      var rowDelClaimed = ev.target && ev.target.closest ? ev.target.closest("button.wb-claimed-row-delete") : null;
      if (rowDelClaimed) {
        ev.preventDefault();
        var nmd = rowDelClaimed.getAttribute("data-nm-id");
        if (!nmd) return;
        if (
          !confirm(
            "确定从采集箱删除 nm_id=" +
              nmd +
              "？\n本地数据库中的该条采集记录将被永久删除（不影响 WB 卖家后台已有商品）。"
          )
        )
          return;
        var itemsRootForRefresh = rowDelClaimed.closest(".wb-excel-task-items");
        var tidForRefresh = itemsRootForRefresh
          ? String(itemsRootForRefresh.getAttribute("data-excel-task-items") || "").trim()
          : "";
        deleteClaimedOne(nmd, function () {
          if (itemsRootForRefresh && tidForRefresh) {
            reloadExcelTaskItemsIntoHost(itemsRootForRefresh, tidForRefresh);
          }
        });
        return;
      }
      var rowSave = ev.target && ev.target.closest ? ev.target.closest("button.wb-excel-row-inline-save") : null;
      if (rowSave) {
        ev.preventDefault();
        submitExcelExpandRowInlineSave(rowSave);
        return;
      }
      var pub = ev.target && ev.target.closest ? ev.target.closest("button[data-excel-task-publish]") : null;
      if (pub) {
        ev.preventDefault();
        var tidp = String(pub.getAttribute("data-excel-task-publish") || "").trim();
        if (tidp) {
          var cntRaw = pub.getAttribute("data-excel-task-item-count");
          var ic = parseInt(String(cntRaw || "").trim(), 10);
          openExcelTaskPublishPresetModal(tidp, !isNaN(ic) ? ic : 0, { republish: false });
        }
        return;
      }
      var rpub = ev.target && ev.target.closest ? ev.target.closest("button[data-excel-task-republish]") : null;
      if (rpub) {
        ev.preventDefault();
        var tidR = String(rpub.getAttribute("data-excel-task-republish") || "").trim();
        if (tidR) {
          var cntR = rpub.getAttribute("data-excel-task-item-count");
          var icR = parseInt(String(cntR || "").trim(), 10);
          openExcelTaskPublishPresetModal(tidR, !isNaN(icR) ? icR : 0, { republish: true });
        }
        return;
      }
      var tgl = ev.target && ev.target.closest ? ev.target.closest("button[data-excel-task-toggle]") : null;
      if (tgl) {
        ev.preventDefault();
        var tid0 = String(tgl.getAttribute("data-excel-task-toggle") || "").trim();
        if (!tid0) return;
        var det = findExcelTaskDetailRowById(tid0);
        if (det) det.classList.toggle("d-none");
        if (det && !det.classList.contains("d-none")) {
          var itemsHost = findExcelTaskItemsHostById(tid0);
          if (itemsHost && itemsHost.getAttribute("data-loaded") !== "1") {
            itemsHost.setAttribute("data-loaded", "1");
            itemsHost.innerHTML = '<div class="text-muted">加载中…</div>';
            itemsHost._wbExcelWhBackfillScheduled = false;
            itemsHost._wbExcelWhApiSyncing = false;
            itemsHost._wbExcelWhSyncAttempted = false;
            itemsHost._wbExcelStockBackfillRunning = false;
            itemsHost._wbExcelStockSyncPending = false;
            itemsHost._wbExcelPriceBackfillScheduled = false;

            function loadItemsFromDbThenMaybeSyncMissing() {
              var sidWh = globalSellerSid() || "";
              Promise.all([
                postJson("/api/excel-tasks/items", { task_id: tid0, seller_sid: sidWh }),
                prefetchExcelExpandWarehouses(sidWh),
              ])
                .then(function (pair) {
                  var res = pair[0];
                  if (!res.ok || !res.data || !res.data.ok) {
                    itemsHost.innerHTML =
                      '<div class="text-muted">' + esc((res.data && res.data.error) || "加载失败") + "</div>";
                    return;
                  }
                  var its = Array.isArray(res.data.items) ? res.data.items : [];
                  var missing = Array.isArray(res.data.missing_seller_nm_ids) ? res.data.missing_seller_nm_ids : [];
                  var cnyRate =
                    res.data.cny_rub_rate != null && isFinite(Number(res.data.cny_rub_rate))
                      ? Number(res.data.cny_rub_rate)
                      : null;
                  if (!missing.length) {
                    renderExcelTaskItemsTable(itemsHost, tid0, its, "", cnyRate);
                    scheduleExcelExpandWarehouseBackfill(itemsHost, tid0, its, "", cnyRate, sidWh);
                    scheduleExcelExpandPriceBackfill(itemsHost, tid0, its);
                    return;
                  }
                  var noteHtml =
                    '<div class="alert alert-info py-2 mb-2 small">' +
                    "本地店铺商品列表缺少 " +
                    esc(String(missing.length)) +
                    " 条，正在后台补齐同步…（完成后自动刷新）" +
                    "</div>";
                  renderExcelTaskItemsTable(itemsHost, tid0, its, noteHtml, cnyRate);
                  scheduleExcelExpandPriceBackfill(itemsHost, tid0, its);

                  postJson("/api/excel-tasks/items/sync-missing", {
                    task_id: tid0,
                    seller_sid: globalSellerSid() || "",
                  })
                    .then(function (r2) {
                      if (!r2.ok || !r2.data || !r2.data.ok) {
                        return;
                      }
                      var runId = r2.data.run_id;
                      if (!runId) return;
                      var tries = 0;
                      function poll() {
                        tries += 1;
                        authFetch("/api/wb/all-products/sync-status?run_id=" + encodeURIComponent(String(runId)), {})
                          .then(function (r3) {
                            if (!r3.ok || !r3.data || !r3.data.ok) return;
                            var running = !!r3.data.running;
                            var phase = String(r3.data.phase || "");
                            if (!running && (phase === "done" || phase === "failed")) {
                              loadItemsFromDbThenMaybeSyncMissing();
                              return;
                            }
                            if (tries < 180) {
                              setTimeout(poll, 1000);
                            }
                          })
                          .catch(function () {});
                      }
                      setTimeout(poll, 800);
                    })
                    .catch(function () {});
                })
                .catch(function (e) {
                  if (e && e.message === "401") return;
                  itemsHost.innerHTML = '<div class="text-muted">' + esc(e.message || String(e)) + "</div>";
                });
            }

            loadItemsFromDbThenMaybeSyncMissing();
          }
        }
        return;
      }
      var syncB = ev.target && ev.target.closest ? ev.target.closest("button[data-excel-task-sync]") : null;
      if (syncB) {
        ev.preventDefault();
        var tidSync = String(syncB.getAttribute("data-excel-task-sync") || "").trim();
        if (!tidSync) return;
        var sid0 = globalSellerSid();
        function _syncBtnFlash(txt, ms) {
          try {
            var oldTxt = syncB.textContent;
            syncB.textContent = String(txt || "");
            setTimeout(function () {
              try {
                syncB.textContent = oldTxt;
              } catch (e0) {}
            }, typeof ms === "number" && ms > 0 ? ms : 1200);
          } catch (e1) {}
        }
        if (!sid0) {
          _syncBtnFlash("请选择店铺", 1600);
          return;
        }
        var wrap0 = syncB.closest("div.input-group");
        var inp0 = wrap0 ? wrap0.querySelector('input[type="number"]') : null;
        var pages0 = inp0 ? parseInt(String(inp0.value || "").trim(), 10) : NaN;
        // 不弹窗：无效则默认 1，超限则截断到 2000
        if (isNaN(pages0) || pages0 < 1) pages0 = 1;
        if (pages0 > 2000) pages0 = 2000;
        if (inp0) inp0.value = String(pages0);
        syncB.disabled = true;
        syncB.textContent = "同步中…";
        postJson("/api/wb/all-products/sync", { seller_sid: sid0, max_pages: pages0 })
          .then(function (res) {
            syncB.disabled = false;
            syncB.textContent = "同步";
            if (!res.ok || !res.data || !res.data.ok) {
              _syncBtnFlash("失败", 1400);
              return;
            }
            var d0 = res.data || {};
            var msg0 =
              (d0.message && String(d0.message)) ||
              (d0.already_running
                ? "该店铺已有同步正在进行，可在「全部商品」页查看进度。"
                : "同步已在后台开始");
            _syncBtnFlash(d0.already_running ? "已在跑" : "已启动", 1400);
          })
          .catch(function (e) {
            syncB.disabled = false;
            syncB.textContent = "同步";
            if (e && e.message === "401") return;
            _syncBtnFlash("失败", 1400);
          });
        return;
      }
    });

    function getSelectedExcelTaskNmIds(taskId) {
      var tid = String(taskId || "").trim();
      if (!tid) return [];
      var itemsHost = findExcelTaskItemsHostById(tid);
      if (!itemsHost) return [];
      var out = [];
      itemsHost.querySelectorAll('input[name="btSelectItem"]:checked').forEach(function (inp) {
        var id = inp.getAttribute("data-nm-id");
        if (id) out.push(id);
      });
      return out;
    }

    host.addEventListener("click", function (ev) {
      var actBtn = ev.target && ev.target.closest ? ev.target.closest("button[data-excel-task-action]") : null;
      if (!actBtn) return;
      ev.preventDefault();
      var act = actBtn.getAttribute("data-excel-task-action") || "";
      var tid = actBtn.getAttribute("data-excel-task-id") || "";
      var ids = getSelectedExcelTaskNmIds(tid);
      if (act === "combined_release") {
        publishMerge(ids);
        return;
      }
      if (act === "batch-publish-edited") {
        publishBatch(ids);
        return;
      }
      if (act === "edited-batch-edit") {
        openBatchPriceStockModalForNmIds(ids, "excel-queue");
        return;
      }
      if (act === "batch-delete") {
        if (!ids.length) {
          alert("请先勾选要删除的商品");
          return;
        }
        if (
          !confirm(
            "确定批量删除已勾选商品？\n仅删除当前账号采集箱中的对应关系，不会删除选品市场总表。"
          )
        ) {
          return;
        }
        deleteClaimedBatch(ids, function () {
          var ih = findExcelTaskItemsHostById(tid);
          if (ih) reloadExcelTaskItemsIntoHost(ih, tid);
        });
      }
    });

    host.addEventListener("click", function (ev) {
      var delBtn = ev.target && ev.target.closest ? ev.target.closest("button[data-excel-task-delete]") : null;
      if (!delBtn) return;
      ev.preventDefault();
      var tid = String(delBtn.getAttribute("data-excel-task-delete") || "").trim();
      if (!tid) return;
      if (!confirm("确定删除该 批量列队发布任务？\n任务编号：" + tid + "\n仅删除任务记录，不会删除采集箱商品。")) return;
      delBtn.disabled = true;
      postJson("/api/excel-tasks/delete", { task_id: tid })
        .then(function (res) {
          delBtn.disabled = false;
          if (!res.ok || !res.data || !res.data.ok) {
            window.alert((res.data && res.data.error) || "删除失败");
            return;
          }
          var q = state.excelPublishQueue || [];
          var nextQ = q.filter(function (j) {
            return String((j && j.task_id) || "").trim() !== tid;
          });
          if (nextQ.length !== q.length) {
            state.excelPublishQueue = nextQ;
            state.excelPublishInFlight = false;
            persistExcelPublishQueueToStorage();
          }
          loadExcelTasksPlaceholder();
        })
        .catch(function (e) {
          delBtn.disabled = false;
          if (e && e.message === "401") return;
          window.alert(e.message || String(e));
        });
    });

    host.addEventListener("change", function (ev) {
      var m = ev.target && ev.target.getAttribute ? ev.target.getAttribute("data-excel-task-master") : null;
      if (!m) return;
      var tid = String(m).trim();
      if (!tid) return;
      var det = ev.target && ev.target.closest ? ev.target.closest("tr.wb-excel-task-detail") : null;
      if (!det) det = findExcelTaskDetailRowById(tid);
      var itemsHost = det ? det.querySelector(".wb-excel-task-items") : findExcelTaskItemsHostById(tid);
      if (!itemsHost) return;
      var on = !!ev.target.checked;
      itemsHost.querySelectorAll('input[name="btSelectItem"]').forEach(function (inp) {
        inp.checked = on;
      });
    });

    host.addEventListener("focusout", function (ev) {
      var ta = ev.target;
      if (ta && ta.classList && ta.classList.contains("wb-excel-task-remark")) {
        if (ta.getAttribute("data-remark-saving") === "1") return;
        var tidR = String(ta.getAttribute("data-excel-task-id") || "").trim();
        if (!tidR) return;
        var vR = ta.value != null ? String(ta.value) : "";
        if (vR.length > 2000) vR = vR.slice(0, 2000);
        var prevR = ta.getAttribute("data-last-saved");
        if (prevR !== null && vR === prevR) return;
        ta.setAttribute("data-remark-saving", "1");
        postJson("/api/excel-tasks/remark", { task_id: tidR, manual_remark: vR })
          .then(function (res) {
            ta.removeAttribute("data-remark-saving");
            if (!res.ok || !res.data || !res.data.ok) {
              window.alert((res.data && res.data.error) || "备注保存失败");
              return;
            }
            ta.setAttribute("data-last-saved", vR);
          })
          .catch(function (errR) {
            ta.removeAttribute("data-remark-saving");
            if (errR && errR.message === "401") return;
            window.alert(errR.message || String(errR));
          });
        return;
      }
      var inp = ev.target;
      if (!inp || !inp.classList || !inp.classList.contains("wb-final-price-cny-input")) return;
      // 复用已编辑的失焦保存逻辑：直接调用同接口
      var nmd = inp.getAttribute("data-nm-id");
      if (!nmd) return;
      var raw = String(inp.value || "").trim();
      if (raw === "") {
        inp.value = inp.getAttribute("data-initial-cny") || "";
        return;
      }
      var cny = Number(raw);
      if (!isFinite(cny) || cny <= 0) {
        window.alert("最终价格须为大于 0 的人民币金额");
        inp.value = inp.getAttribute("data-initial-cny") || "";
        return;
      }
      var cnyNorm = formatFinalPriceCny(cny);
      if (!cnyNorm) {
        window.alert("最终价格金额无效");
        inp.value = inp.getAttribute("data-initial-cny") || "";
        return;
      }
      var prev = inp.getAttribute("data-initial-cny") || "";
      if (cnyNorm === prev) return;
      inp.disabled = true;
      postJson("/api/collected-products/publish-price", {
        nm_id: parseInt(nmd, 10),
        price_cny: cny,
      })
        .then(function (res) {
          inp.disabled = false;
          if (!res.ok || !res.data || !res.data.ok) {
            var err = (res.data && res.data.error) || "保存失败";
            window.alert(err);
            inp.value = inp.getAttribute("data-initial-cny") || "";
            return;
          }
          inp.setAttribute("data-initial-cny", cnyNorm);
          inp.value = cnyNorm;
        })
        .catch(function (err) {
          inp.disabled = false;
          if (err && err.message === "401") return;
          window.alert(err.message || String(err));
          inp.value = inp.getAttribute("data-initial-cny") || "";
        });
    });
  }

  /** 人民币最终价展示：固定两位小数 */
  function formatFinalPriceCny(v) {
    var n = Number(v);
    if (!isFinite(n) || n <= 0) return "";
    return n.toFixed(2);
  }

  /**
   * 已编辑列表：把当前输入框里的「最终价格(¥)」写入库（与失焦保存同接口），再发布。
   * 避免用户改价后直接点「发布」未 blur，服务端仍用旧 publish_price_cny / sizes_json（与编辑页「保存并发布」不一致）。
   */
  function flushUnclaimedFinalPriceInputs(nmIds) {
    var ids = (nmIds || [])
      .map(function (x) {
        return parseInt(String(x), 10);
      })
      .filter(function (n) {
        return !isNaN(n) && n > 0;
      });
    var tbody = document.getElementById("wb-unclaimed-tbody");
    if (!tbody || !ids.length) return Promise.resolve({ ok: true });
    var pending = [];
    var i;
    for (i = 0; i < ids.length; i++) {
      var nid = ids[i];
      var nm = String(nid);
      var inp = tbody.querySelector(
        'input.wb-final-price-cny-input[data-nm-id="' + nm + '"]'
      );
      if (!inp) continue;
      var raw = String(inp.value || "").trim();
      if (raw === "") continue;
      var cny = Number(raw);
      if (!isFinite(cny) || cny <= 0) {
        try {
          window.alert("nm_id=" + nm + "：最终价格须为大于 0 的人民币金额");
        } catch (e0) {}
        return Promise.resolve({ ok: false });
      }
      var cnyNorm = formatFinalPriceCny(cny);
      if (!cnyNorm) {
        try {
          window.alert("nm_id=" + nm + "：最终价格金额无效");
        } catch (e1) {}
        return Promise.resolve({ ok: false });
      }
      var prev = inp.getAttribute("data-initial-cny") || "";
      if (cnyNorm === prev) continue;
      pending.push({ nid: nid, nm: nm, inp: inp, cny: cny, cnyNorm: cnyNorm });
    }
    if (!pending.length) return Promise.resolve({ ok: true });
    return Promise.all(
      pending.map(function (p) {
        p.inp.disabled = true;
        return postJson("/api/collected-products/publish-price", {
          nm_id: p.nid,
          price_cny: p.cny,
        }).then(function (res) {
          p.inp.disabled = false;
          if (!res.ok || !res.data || !res.data.ok) {
            throw new Error(
              (res.data && res.data.error) || "保存列表最终价失败 nm_id=" + p.nm
            );
          }
          p.inp.setAttribute("data-initial-cny", p.cnyNorm);
          p.inp.value = p.cnyNorm;
          var j;
          for (j = 0; j < state.items.length; j++) {
            if (String(state.items[j].nm_id) === p.nm) {
              state.items[j].publish_price_cny = p.cnyNorm;
              break;
            }
          }
        });
      })
    )
      .then(function () {
        return { ok: true };
      })
      .catch(function (e) {
        pending.forEach(function (p) {
          try {
            p.inp.disabled = false;
          } catch (e2) {}
        });
        var msg = e && e.message ? e.message : String(e);
        try {
          window.alert(msg);
        } catch (e3) {}
        return { ok: false };
      });
  }

  function claimedShopLabel(row) {
    var sid =
      row && row.claimed_seller_sid != null
        ? String(row.claimed_seller_sid).trim()
        : "";
    if (!sid) return "—";
    var name = state.shopNameBySid[sid];
    return name ? String(name) : sid;
  }

  function findRowByNmInLists(nm) {
    var id = String(nm);
    var i;
    for (i = 0; i < state.collectingItems.length; i++) {
      if (String(state.collectingItems[i].nm_id) === id) return state.collectingItems[i];
    }
    for (i = 0; i < state.items.length; i++) {
      if (String(state.items[i].nm_id) === id) return state.items[i];
    }
    return null;
  }

  /** 已编辑列表「发布记录」：仅店铺展示名，去重；无发布记录但已有卖家 nmID 时显示 nmID（Excel 发布落库） */
  function formatPublishedShopsShopNamesOnly(row) {
    var arr = row && Array.isArray(row.published_shops) ? row.published_shops : [];
    if (!arr.length) {
      var snm = formatPublishSellerNmCell(row);
      return snm !== "—" ? "卖家 nmID " + snm : "—";
    }
    var seen = {};
    var names = [];
    for (var i = 0; i < arr.length; i++) {
      var it = arr[i];
      if (!it) continue;
      var psid = it.seller_sid != null ? String(it.seller_sid).trim() : "";
      var shopNm = psid ? state.shopNameBySid[psid] || psid : "";
      if (!shopNm) continue;
      if (!seen[shopNm]) {
        seen[shopNm] = true;
        names.push(shopNm);
      }
    }
    return names.length ? names.join("；") : "—";
  }

  /** 已编辑列表「发布记录」展开：每条发布记录的仓库名、仓库 ID、卖家 nm */
  function formatPublishedShopsWarehouseDetail(row) {
    var arr = row && Array.isArray(row.published_shops) ? row.published_shops : [];
    if (!arr.length) return "—";
    return arr
      .map(function (it) {
        if (!it) return "";
        var wh = it.warehouse_name != null ? String(it.warehouse_name).trim() : "";
        var wid = it.warehouse_id != null ? String(it.warehouse_id).trim() : "";
        var line = "";
        if (wh) {
          line = wid ? wh + " (ID " + wid + ")" : wh;
        } else if (wid) {
          line = "仓库ID " + wid;
        } else {
          line = "—";
        }
        var snm = it.seller_nm_id != null ? parseInt(String(it.seller_nm_id), 10) : NaN;
        if (!isNaN(snm) && snm > 0) {
          line += " · 卖家nm " + snm;
        }
        return line;
      })
      .filter(function (s) {
        return s;
      })
      .join("； ");
  }

  function syncPublishPresetShopFromGlobal() {
    var sel = document.getElementById("wb-publish-preset-shop");
    var selectEl = document.getElementById("wb-publish-preset-shop-select");
    var sid = String(globalSellerSid() || "").trim();
    var shops = Array.isArray(state.boundShops) ? state.boundShops : [];
    if (selectEl) {
      // 渲染下拉选项：当前店铺置顶 + 其他名下店铺
      var opts = ['<option value="">请选择发布店铺</option>'];
      shops.forEach(function (sh) {
        if (!sh) return;
        var s = sh.seller_sid != null ? String(sh.seller_sid).trim() : "";
        if (!s) return;
        var nm = String(sh.shop_name || s);
        var tail = s.length > 6 ? " (" + s.slice(0, 6) + "…)" : " (" + s + ")";
        opts.push(
          '<option value="' + esc(s) + '">' + esc(nm) + esc(tail) + "</option>",
        );
      });
      selectEl.innerHTML = opts.join("");
      selectEl.value = sid;
      if (selectEl.dataset.wbBound !== "1") {
        selectEl.dataset.wbBound = "1";
        selectEl.addEventListener("change", function () {
          var newSid = String(selectEl.value || "").trim();
          if (sel) sel.value = newSid;
          publishPresetErr("");
          loadPublishPresetWarehouses(newSid);
        });
      }
    }
    if (sel) sel.value = sid;
  }

  function loadPublishPresetWarehouses(sellerSid) {
    var sel = document.getElementById("wb-publish-preset-wh");
    var btn = document.getElementById("wb-publish-preset-wh-btn");
    var menu = document.getElementById("wb-publish-preset-wh-menu");
    if (!sel || !btn || !menu) return;
    var sid = (sellerSid || "").trim();
    publishPresetErr("");
    if (!sid) {
      sel.value = "";
      sel.setAttribute("data-label", "请先选择发布店铺");
      sel.disabled = true;
      btn.disabled = true;
      btn.textContent = "请先选择发布店铺";
      menu.innerHTML = '<li><span class="small text-muted px-2">请先选择发布店铺</span></li>';
      return;
    }
    sel.value = "";
    sel.setAttribute("data-label", "加载中…");
    sel.disabled = true;
    btn.disabled = true;
    btn.textContent = "加载中…";
    menu.innerHTML = '<li><span class="small text-muted px-2">加载中…</span></li>';
    authFetch("/api/user/shops/warehouses?seller_sid=" + encodeURIComponent(sid), {})
      .then(function (r) {
        if (r.status === 401) {
          redirectToLogin();
          return Promise.reject(new Error("401"));
        }
        return r.json();
      })
      .then(function (data) {
        menu.innerHTML =
          '<li><button type="button" class="wb-simple-option" data-value="" data-label="如无店铺仓库点击同步">如无店铺仓库点击同步</button></li>';
        sel.value = "";
        sel.setAttribute("data-label", "如无店铺仓库点击同步");
        sel.disabled = false;
        btn.disabled = false;
        btn.textContent = "如无店铺仓库点击同步";
        if (!data || !data.ok) {
          var msg = (data && data.error) || "加载失败";
          sel.value = "";
          sel.setAttribute("data-label", msg);
          sel.disabled = true;
          btn.disabled = true;
          btn.textContent = msg;
          menu.innerHTML = '<li><span class="small text-muted px-2">' + esc(msg) + "</span></li>";
          publishPresetErr((data && data.error) || "无法加载仓库缓存，请先到全局设置同步店铺仓库信息");
          return;
        }
        var arr = Array.isArray(data.warehouses) ? data.warehouses : [];
        sel.setAttribute("data-has-real-warehouses", arr.length ? "1" : "0");
        arr.forEach(function (w) {
          if (!w || w.id == null) return;
          var txt = (w.name || String(w.id)) + " (ID " + w.id + ")";
          menu.innerHTML +=
            '<li><button type="button" class="wb-simple-option" data-value="' +
            esc(String(w.id)) +
            '" data-label="' +
            esc(txt) +
            '">' +
            esc(txt) +
            "</button></li>";
        });
        var gwid = String(globalWarehouseId() || "").trim();
        if (gwid) {
          for (var j = 0; j < arr.length; j++) {
            var wj = arr[j];
            if (!wj || wj.id == null) continue;
            var idj = String(wj.id).trim();
            if (idj !== gwid) continue;
            var txtj = (wj.name || String(wj.id)) + " (ID " + wj.id + ")";
            sel.value = idj;
            sel.setAttribute("data-label", txtj);
            if (btn) btn.textContent = txtj;
            break;
          }
        }
        if (!arr.length) {
          publishPresetErr("仓库缓存为空，请点击“同步仓库”。");
        }
      })
      .catch(function (e) {
        if (e && e.message === "401") return;
        sel.value = "";
        sel.setAttribute("data-label", "加载失败");
        sel.disabled = true;
        btn.disabled = true;
        btn.textContent = "加载失败";
        menu.innerHTML = '<li><span class="small text-muted px-2">加载失败</span></li>';
        publishPresetErr(e.message || String(e));
      });
  }

  function fillAllShopDropdowns() {
    syncPublishPresetShopFromGlobal();
  }

  function loadBoundShops(thenReloadUnclaimed) {
    authFetch("/api/user/shops", {})
      .then(function (r) {
        if (r.status === 401) {
          redirectToLogin();
          return Promise.reject(new Error("401"));
        }
        return r.json();
      })
      .then(function (data) {
        if (!data || !data.ok) {
          state.boundShops = [];
          state.shopNameBySid = {};
        } else {
          state.boundShops = Array.isArray(data.shops) ? data.shops : [];
          state.shopNameBySid = {};
          state.boundShops.forEach(function (sh) {
            var sid = sh.seller_sid != null ? String(sh.seller_sid).trim() : "";
            if (sid && sh.shop_name) state.shopNameBySid[sid] = String(sh.shop_name);
          });
        }
        fillAllShopDropdowns();
        if (thenReloadUnclaimed && getActiveTabValue() === "0") {
          loadUnclaimedFromApi();
        }
      })
      .catch(function (e) {
        if (e && e.message === "401") return;
        state.boundShops = [];
        state.shopNameBySid = {};
        fillAllShopDropdowns();
      });
  }

  function buildPublishResultSummary(data, draftNmIds) {
    if (!data) return "无有效返回";
    var msg = data.message || "已发布";
    var ids = draftNmIds || [];
    if (data.failed_nm_ids && data.failed_nm_ids.length) {
      msg += "\n另有 " + data.failed_nm_ids.length + " 条发布失败（见弹窗错误信息或数据库标记）。";
    }
    if (data.auto_merge_from_batch) {
      msg += "\n（服务端已按同 imt 自动改为一次合并上传）";
    }
    var wd = data.wb_details;
    if (wd && wd.length) {
      msg +=
        "\n" +
        wd
          .map(function (d2) {
            return (
              "nm " +
              d2.nm_id +
              " → 卖家 nm " +
              (d2.seller_nm_id != null ? d2.seller_nm_id : "—") +
              (d2.attach_publish ? "（挂接）" : "")
            );
          })
          .join("\n");
    }
    if (data.published_nm_ids && data.published_nm_ids.length) {
      msg += "\n本批成功 nm_id：" + data.published_nm_ids.join(", ");
    } else if (ids.length && (!data.published_nm_ids || !data.published_nm_ids.length)) {
      msg += "\n提交条数：" + ids.length;
    }
    return msg;
  }

  function publishPostWithTimeout(nmIds, body) {
    var ids = (nmIds || [])
      .map(function (x) {
        return parseInt(String(x), 10);
      })
      .filter(function (n) {
        return !isNaN(n) && n > 0;
      });
    var ac = new AbortController();
    var tid = setTimeout(function () {
      ac.abort();
    }, PUBLISH_REQUEST_TIMEOUT_MS);
    var baseOpts = {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
      signal: ac.signal,
    };
    var opts = typeof WbSession !== "undefined" ? WbSession.withAuth(baseOpts) : baseOpts;
    return authFetch("/api/collected-products/publish", opts)
      .then(function (r) {
        clearTimeout(tid);
        if (r.status === 401) {
          redirectToLogin();
          return Promise.reject(new Error("401"));
        }
        return r.json().then(function (data) {
          return { ok: r.ok, status: r.status, data: data };
        });
      })
      .catch(function (e) {
        clearTimeout(tid);
        if (e && e.name === "AbortError") {
          return postJson("/api/collected-products/mark-publish-failed", {
            nm_ids: ids,
            reason: "超时失败",
          }).then(function (mr) {
            if (mr && mr.ok && mr.data && mr.data.ok) {
              return Promise.reject(new Error("超时失败"));
            }
            var em = (mr && mr.data && mr.data.error) || "标记超时失败未成功";
            return Promise.reject(new Error(em));
          });
        }
        return Promise.reject(e);
      });
  }

  function runFetchTabCountsOnce() {
    var reqId = ++wbTabCountsReqId;
    var countUrl = "/api/collected-counts";
    var cq = [];
    var countExSid = globalSellerSid();
    if (countExSid) {
      cq.push("exclude_published_seller_sid=" + encodeURIComponent(String(countExSid)));
      cq.push("seller_sid=" + encodeURIComponent(String(countExSid)));
    }
    if (cq.length) countUrl += "?" + cq.join("&");
    if (wbCollectedCat) {
      if (countUrl.indexOf("?") < 0) countUrl += "?";
      countUrl = wbCollectedCat.appendSubjectIdsToUrl(countUrl);
    }
    var now = Date.now();
    if (wbTabCountsLastKey === countUrl && now - wbTabCountsLastAt < WB_TAB_COUNTS_COOLDOWN_MS) {
      return;
    }
    wbTabCountsLastKey = countUrl;
    wbTabCountsLastAt = now;
    authFetch(countUrl, {})
      .then(function (r) {
        if (r.status === 401) {
          redirectToLogin();
          return Promise.reject(new Error("401"));
        }
        return r.json();
      })
      .then(function (data) {
        if (reqId !== wbTabCountsReqId) return;
        if (!data || !data.ok) return;
        setText(".collecting-num", String(data.draft != null ? data.draft : data.collecting));
        setText(".unclaimed-num", String(data.edited != null ? data.edited : data.unclaimed));
      })
      .catch(function () {});
  }

  /** 与 loadCollectingFromApi 等同：类目/店铺稳定后再打一次 counts，避免两次 URL 不一致盖住角标 */
  function fetchTabCounts() {
    if (wbTabCountsDebounceTimer) clearTimeout(wbTabCountsDebounceTimer);
    wbTabCountsDebounceTimer = setTimeout(function () {
      wbTabCountsDebounceTimer = null;
      runFetchTabCountsOnce();
    }, WB_TAB_COUNTS_DEBOUNCE_MS);
  }

  function getSelectedUnclaimedNmIds() {
    var tbody = document.getElementById("wb-unclaimed-tbody");
    if (!tbody) return [];
    var raw = [];
    tbody.querySelectorAll('input[name="btSelectItem"]:checked').forEach(function (inp) {
      var id = inp.getAttribute("data-nm-id");
      if (id) raw.push(id);
    });
    return expandNmIdsByImtMergeOnPage(raw, state.items, state.unclaimedFrontendMergeImt);
  }

  function copyTextToClipboard(text) {
    var t = String(text || "");
    if (!t) {
      alert("没有可复制的内容");
      return;
    }
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(t).then(
        function () {
          alert("已复制到剪贴板（" + t.length + " 字符）");
        },
        function () {
          window.prompt("复制失败，请手动复制：", t);
        }
      );
      return;
    }
    window.prompt("请手动复制：", t);
  }

  function formatPublishSellerNmCell(row) {
    var v = row && row.publish_seller_nm_id;
    if (v == null || v === "") return "—";
    var n = parseInt(String(v), 10);
    return !isNaN(n) && n > 0 ? String(n) : "—";
  }

  function formatSubjectIdPubCell(row) {
    var v = row && row.subject_id;
    if (v == null || v === "") return "—";
    var n = parseInt(String(v), 10);
    return !isNaN(n) ? String(n) : "—";
  }

  function sellerNmAttrForCheckbox(row) {
    var v = row && row.publish_seller_nm_id;
    if (v == null || v === "") return "";
    var n = parseInt(String(v), 10);
    return !isNaN(n) && n > 0 ? String(n) : "";
  }

  /** 发布请求体骨架；seller_sid 在发布弹窗内选择后写入 */
  function buildPublishBody(nmIds, extra) {
    var o = {};
    if (extra && typeof extra === "object") {
      for (var k in extra) {
        if (Object.prototype.hasOwnProperty.call(extra, k)) o[k] = extra[k];
      }
    }
    o.nm_ids = nmIds;
    return o;
  }

  function publishPresetErr(text) {
    var el = document.getElementById("wb-publish-preset-err");
    if (!el) return;
    if (text) {
      el.textContent = text;
      el.classList.remove("d-none");
    } else {
      el.textContent = "";
      el.classList.add("d-none");
    }
  }

  function syncWarehousesForPublishShop(sellerSid) {
    var sid = (sellerSid || "").trim();
    if (!sid) return Promise.resolve({ ok: false, error: "请先选择发布店铺" });
    return postJson("/api/user/shops/warehouses-sync", { seller_sid: sid }).then(function (res) {
      if (!res.ok || !res.data) {
        return { ok: false, error: (res.data && res.data.error) || "同步失败" };
      }
      if (res.data.ok) return { ok: true, message: res.data.message || "同步成功" };
      return { ok: false, error: res.data.error || res.data.message || "同步失败" };
    });
  }

  function wbModalBackdropRemove() {
    document.querySelectorAll(".modal-backdrop").forEach(function (el) {
      if (el.parentNode) el.parentNode.removeChild(el);
    });
    document.body.classList.remove("modal-open");
    try {
      document.body.style.removeProperty("padding-right");
    } catch (eRm) {}
  }

  /** vendor/bootstrap JS 未加载时，用固定层 + 遮罩打开弹窗（与 Bootstrap Modal 行为一致） */
  function wbModalOpenNative(modalEl) {
    if (!modalEl) return;
    if (!document.querySelector(".modal-backdrop")) {
      var b = document.createElement("div");
      b.className = "modal-backdrop";
      document.body.appendChild(b);
    }
    document.body.classList.add("modal-open");
    modalEl.classList.add("show");
    modalEl.style.display = "block";
    modalEl.removeAttribute("aria-hidden");
    modalEl.setAttribute("aria-modal", "true");
  }

  function wbModalCloseNative(modalEl) {
    if (!modalEl) return;
    modalEl.classList.remove("show");
    modalEl.style.display = "none";
    modalEl.setAttribute("aria-hidden", "true");
    modalEl.removeAttribute("aria-modal");
    wbModalBackdropRemove();
  }

  function closePublishPresetModal() {
    var modalEl = document.getElementById("wb-publish-preset-modal");
    if (!modalEl) return;
    if (typeof bootstrap !== "undefined" && bootstrap.Modal) {
      try {
        bootstrap.Modal.getOrCreateInstance(modalEl).hide();
      } catch (e) {}
    }
    wbModalCloseNative(modalEl);
  }

  /** 与列队表格「发布」按钮相同：打开仓库/库存预设后走 /api/excel-tasks/publish；opts.republish 为真时自动 smart_continue（补发，无界面勾选） */
  function openExcelTaskPublishPresetModal(taskId, itemCount, opts) {
    opts = opts || {};
    var republish = !!opts.republish;
    var tid = String(taskId || "").trim();
    if (!tid) return;
    publishPresetErr("");
    var sid = globalSellerSid();
    if (!sid) {
      window.alert("请先在左侧栏选择当前店铺");
      return;
    }
    var ic = parseInt(String(itemCount), 10);
    var nLine =
      republish && !isNaN(ic) && ic >= 0
        ? "补发（智能续跑）批量列队任务 " + tid + "，共 " + ic + " 条商品。"
        : republish
          ? "补发（智能续跑）批量列队任务 " + tid + "。"
          : !isNaN(ic) && ic >= 0
            ? "即将发布 批量列队发布任务 " + tid + "，共 " + ic + " 条商品。"
            : "即将发布 批量列队发布任务 " + tid + "。";
    state.publishPresetDraft = {
      mode: "excel",
      taskId: tid,
      itemCount: !isNaN(ic) && ic >= 0 ? ic : 0,
      nmIds: [],
      extra: {},
      republish: republish,
    };
    syncPublishPresetShopFromGlobal();
    var sum = document.getElementById("wb-publish-preset-summary");
    if (sum) {
      sum.textContent =
        nLine +
        (republish
          ? " 补发：不建卡、不改写采集表卖家编码（请用界面上已有商家编码）；无本地卖家 nm 时凭该编码扫列表；随后价折、库存与挂图。请选仓库与计划上架数量。"
          : " 无图发布：卖家编码为 " +
            tid +
            "_1、" +
            tid +
            "_2 …；相同上家 imt 的多条会合并为一次建卡（多规格），其余按组依次提交。发布后会自动按图片 URL 挂图（WB 官方 OpenAPI media/save）。请确认左侧栏当前店铺，并选择卖家仓库与计划上架数量。");
    }
    var amt = document.getElementById("wb-publish-preset-amt");
    if (amt) amt.value = "999";
    loadPublishPresetWarehouses(sid);
    var modalEl = document.getElementById("wb-publish-preset-modal");
    if (modalEl && typeof bootstrap !== "undefined" && bootstrap.Modal) {
      bootstrap.Modal.getOrCreateInstance(modalEl).show();
    } else if (modalEl) {
      wbModalOpenNative(modalEl);
    }
  }

  function openPublishPresetModal(nmIds, extra) {
    publishPresetErr("");
    var ids = (nmIds || [])
      .map(function (x) {
        return parseInt(String(x), 10);
      })
      .filter(function (n) {
        return !isNaN(n) && n > 0;
      });
    if (!ids.length) {
      alert("没有有效的商品 nm_id");
      return;
    }
    state.publishPresetDraft = {
      nmIds: ids.slice(),
      extra: extra && typeof extra === "object" ? extra : {},
    };
    syncPublishPresetShopFromGlobal();
    var sid = globalSellerSid();
    var sum = document.getElementById("wb-publish-preset-summary");
    var merge = state.publishPresetDraft.extra && state.publishPresetDraft.extra.merge_publish;
    if (sum) {
      sum.textContent = merge
        ? "合并发布：共 " +
          ids.length +
          " 条（按上家 imt + subject 分组后依次上传）。请确认左侧栏当前店铺，并选择仓库与计划上架数量。"
        : "即将发布 " + ids.length + " 条。请确认左侧栏当前店铺，并选择卖家仓库与计划上架数量。";
    }
    var amt = document.getElementById("wb-publish-preset-amt");
    if (amt) amt.value = "999";
    loadPublishPresetWarehouses(sid);
    var modalEl = document.getElementById("wb-publish-preset-modal");
    if (modalEl && typeof bootstrap !== "undefined" && bootstrap.Modal) {
      bootstrap.Modal.getOrCreateInstance(modalEl).show();
    } else if (modalEl) {
      wbModalOpenNative(modalEl);
    }
  }

  function confirmPublishPreset() {
    publishPresetErr("");
    // 优先用弹窗下拉里选中的发布店铺；为空再退回左侧栏全局店铺
    var hid = document.getElementById("wb-publish-preset-shop");
    var pubSid = hid ? String(hid.value || "").trim() : "";
    if (!pubSid) pubSid = globalSellerSid();
    if (!pubSid) {
      publishPresetErr("请先选择发布店铺");
      return;
    }
    var sel = document.getElementById("wb-publish-preset-wh");
    var wid = sel && !sel.disabled ? String(sel.value || "").trim() : "";
    if (!wid) wid = String(globalWarehouseId() || "").trim();
    var amtInp = document.getElementById("wb-publish-preset-amt");
    var amtRaw = amtInp ? String(amtInp.value || "").trim() : "";
    var ps = parseInt(amtRaw, 10);
    if (!wid) {
      publishPresetErr("请选择卖家仓库");
      return;
    }
    if (isNaN(ps) || ps < 1) {
      publishPresetErr("计划上架数量须为 ≥1 的整数");
      return;
    }
    var wInt = parseInt(wid, 10);
    if (isNaN(wInt) || wInt <= 0) {
      publishPresetErr("仓库无效");
      return;
    }
    var wname = "";
    if (sel) wname = String(sel.getAttribute("data-label") || "").trim();
    if (!wname) wname = String(globalWarehouseName() || "").trim();
    var d = state.publishPresetDraft || { nmIds: [], extra: {} };
    if (d.mode === "excel") {
      var tidEx = String(d.taskId || "").trim();
      if (!tidEx) {
        publishPresetErr("任务编号无效");
        return;
      }
      var btnEx = document.getElementById("wb-publish-preset-confirm");
      if (btnEx) btnEx.disabled = true;
      closePublishPresetModal();
      var smartContinue = !!d.republish;
      state.publishPresetDraft = { nmIds: [], extra: {} };
      if (btnEx) btnEx.disabled = false;
      enqueueExcelTaskPublish({
        task_id: tidEx,
        seller_sid: pubSid,
        warehouse_id: wInt,
        warehouse_name: wname || null,
        pending_stock_amount: ps,
        smart_continue: smartContinue,
      });
      return;
    }
    var body = buildPublishBody(d.nmIds.slice(), d.extra || {});
    body.seller_sid = pubSid;
    body.warehouse_id = wInt;
    body.warehouse_name = wname || null;
    body.pending_stock_amount = ps;
    var btn = document.getElementById("wb-publish-preset-confirm");
    if (btn) btn.disabled = true;
    flushUnclaimedFinalPriceInputs(d.nmIds || []).then(function (fr) {
      if (!fr || !fr.ok) {
        if (btn) btn.disabled = false;
        return;
      }
      closePublishPresetModal();
      publishPostWithTimeout(d.nmIds || [], body)
        .then(function (res) {
          if (btn) btn.disabled = false;
          if (!res.ok || !res.data || res.data.ok !== true) {
            var err =
              (res.data && (res.data.error || res.data.message)) ||
              (res.status ? "HTTP " + res.status : "") ||
              "发布失败";
            fetchTabCounts();
            if (typeof console !== "undefined" && console.error) {
              console.error("[publish-preset] failed", {
                status: res.status,
                ok: res.ok,
                response: res.data,
                request: body,
              });
            }
            publishPresetErr(err);
            try {
              window.alert(err);
            } catch (eAlert) {}
            return;
          }
          var msg = buildPublishResultSummary(res.data, d.nmIds || []);
          if (typeof WbShopSelect !== "undefined") {
            if (typeof WbShopSelect.writeStoredLastShopUi === "function") {
              var pubNm = state.shopNameBySid[pubSid] || pubSid;
              WbShopSelect.writeStoredLastShopUi(pubSid, pubNm, "");
            } else {
              WbShopSelect.writeStoredLastSellerSid(pubSid);
            }
          }
          fetchTabCounts();
          loadUnclaimedFromApi();
          try {
            window.alert(msg);
          } catch (eOk) {}
        })
        .catch(function (e) {
          if (btn) btn.disabled = false;
          if (e && e.message === "401") return;
          var t = (e && (e.error || e.message)) || String(e);
          fetchTabCounts();
          publishPresetErr(t);
          try {
            window.alert(t);
          } catch (eAlert2) {}
        });
    });
  }

  function publishBatch(nmIds) {
    var ids = (nmIds || []).map(function (x) {
      return parseInt(String(x), 10);
    }).filter(function (n) {
      return !isNaN(n) && n > 0;
    });
    if (!ids.length) {
      alert("请先勾选要发布的商品");
      return;
    }
    flushUnclaimedFinalPriceInputs(ids).then(function (r) {
      if (!r || !r.ok) return;
      postJson("/api/excel-tasks/create", {
        nm_ids: ids,
        title: ids.length === 1 ? "单独发布" : "已编辑批量发布",
      })
        .then(function (res) {
          if (!res.ok || !res.data || !res.data.ok) {
            window.alert((res.data && res.data.error) || "加入列队失败");
            return;
          }
          var tid = String((res.data && res.data.task_id) || "").trim();
          if (!tid) {
            window.alert("创建任务成功但未返回任务编号");
            return;
          }
          navigateToExcelTasksTab();
          openExcelTaskPublishPresetModal(tid, ids.length, { republish: false });
        })
        .catch(function (e) {
          if (e && e.message === "401") return;
          window.alert(e.message || String(e));
        });
    });
  }

  function publishMerge(nmIds) {
    var ids = (nmIds || []).map(function (x) {
      return parseInt(String(x), 10);
    }).filter(function (n) {
      return !isNaN(n) && n > 0;
    });
    if (ids.length < 2) {
      alert("同款合并发布请至少勾选 2 条商品");
      return;
    }
    flushUnclaimedFinalPriceInputs(ids).then(function (r) {
      if (!r || !r.ok) return;
      openPublishPresetModal(ids, { merge_publish: true });
    });
  }

  function publishOne(nm) {
    if (!nm) return;
    publishBatch([nm]);
  }

  function deleteClaimedOne(nm, afterOk) {
    postJson("/api/collected-products/delete", { nm_ids: [nm] })
      .then(function (res) {
        if (!res.data || !res.data.ok) {
          alert((res.data && res.data.error) || "删除失败");
          return;
        }
        alert(res.data.message || "已删除");
        fetchTabCounts();
        loadUnclaimedFromApi();
        if (typeof afterOk === "function") afterOk();
      })
      .catch(function (e) {
        if (e && e.message === "401") return;
        alert(e.message || String(e));
      });
  }

  function deleteClaimedBatch(nmIds, afterOk) {
    var ids = (nmIds || [])
      .map(function (x) {
        return parseInt(String(x), 10);
      })
      .filter(function (n) {
        return !isNaN(n) && n > 0;
      });
    if (!ids.length) {
      alert("请先勾选要删除的商品");
      return;
    }
    postJson("/api/collected-products/delete", { nm_ids: ids })
      .then(function (res) {
        if (!res.data || !res.data.ok) {
          alert((res.data && res.data.error) || "批量删除失败");
          return;
        }
        alert(res.data.message || ("已删除 " + ids.length + " 条"));
        loadUnclaimedFromApi();
        fetchTabCounts();
        if (typeof afterOk === "function") afterOk();
      })
      .catch(function (e) {
        if (e && e.message === "401") return;
        alert(e.message || String(e));
      });
  }

  function batchPriceStockModalErr(text) {
    var el = document.getElementById("wb-batch-psp-err");
    if (!el) return;
    var okEl = document.getElementById("wb-batch-psp-ok");
    if (okEl) {
      okEl.textContent = "";
      okEl.classList.add("d-none");
    }
    if (text) {
      el.textContent = text;
      el.classList.remove("d-none");
      try {
        el.scrollIntoView({ block: "nearest", behavior: "smooth" });
      } catch (e2) {}
    } else {
      el.textContent = "";
      el.classList.add("d-none");
    }
  }

  function batchPriceStockModalOk(text) {
    var el = document.getElementById("wb-batch-psp-ok");
    var errEl = document.getElementById("wb-batch-psp-err");
    if (errEl) {
      errEl.textContent = "";
      errEl.classList.add("d-none");
    }
    if (!el) return;
    if (text) {
      el.textContent = text;
      el.classList.remove("d-none");
      try {
        el.scrollIntoView({ block: "nearest", behavior: "smooth" });
      } catch (e3) {}
    } else {
      el.textContent = "";
      el.classList.add("d-none");
    }
  }

  function getCollectingTargetSellerSid() {
    return globalSellerSid();
  }

  function getUniformClaimedSellerSidForNmIds(nmIds) {
    var distinct = [];
    var seen = {};
    for (var i = 0; i < nmIds.length; i++) {
      var row = findRowByNmInLists(nmIds[i]);
      var s = row && row.claimed_seller_sid != null ? String(row.claimed_seller_sid).trim() : "";
      if (s && !seen[s]) {
        seen[s] = true;
        distinct.push(s);
      }
    }
    if (distinct.length > 1) {
      return { ok: false, error: "批量保存计划库存需所选商品为同一店铺" };
    }
    if (distinct.length === 1) {
      return { ok: true, seller_sid: distinct[0] };
    }
    if (state.batchListSource === "draft" || state.batchListSource === "excel-queue") {
      var ds = getCollectingTargetSellerSid();
      if (!ds) {
        return { ok: false, error: "请先在左侧栏选择当前店铺" };
      }
      return { ok: true, seller_sid: ds };
    }
    return { ok: false, error: "勾选行缺少店铺（nm_id=" + nmIds[0] + "）" };
  }

  function _parseNumOrNull(raw) {
    var s = String(raw || "").trim();
    if (!s) return null;
    var n = parseFloat(s.replace(",", "."));
    return isNaN(n) || !isFinite(n) ? null : n;
  }

  function setBatchStockControlsEnabled(on) {
    var wh = document.getElementById("wb-batch-psp-wh");
    var amt = document.getElementById("wb-batch-psp-amt");
    if (wh) wh.disabled = !on;
    if (amt) amt.disabled = !on;
  }

  function loadBatchModalWarehouses() {
    var sel = document.getElementById("wb-batch-psp-wh");
    if (!sel) return;
    var u = getUniformClaimedSellerSidForNmIds(state.batchPspNmIds);
    if (!u.ok) {
      sel.innerHTML = '<option value="">' + esc(u.error) + "</option>";
      sel.disabled = true;
      batchPriceStockModalErr(u.error);
      return;
    }
    state.batchPspSellerSid = u.seller_sid;
    sel.innerHTML = '<option value="">加载中…</option>';
    sel.disabled = true;
    batchPriceStockModalErr("");
    authFetch("/api/user/shops/warehouses?seller_sid=" + encodeURIComponent(u.seller_sid), {})
      .then(function (r) {
        if (r.status === 401) {
          redirectToLogin();
          return Promise.reject(new Error("401"));
        }
        return r.json();
      })
      .then(function (data) {
        sel.innerHTML = '<option value="">请选择仓库</option>';
        sel.disabled = false;
        if (!data || !data.ok) {
          sel.innerHTML =
            '<option value="">' + esc((data && data.error) || "加载失败") + "</option>";
          sel.disabled = true;
          batchPriceStockModalErr((data && data.error) || "无法加载仓库缓存，请先到全局设置同步");
          return;
        }
        var arr = Array.isArray(data.warehouses) ? data.warehouses : [];
        state.batchPspWarehouses = arr.slice();
        var hintWid = null;
        if (state.batchPspNmIds.length === 1) {
          var one = findRowByNmInLists(state.batchPspNmIds[0]);
          if (one && one.claimed_warehouse_id != null) {
            var hw = parseInt(String(one.claimed_warehouse_id), 10);
            if (!isNaN(hw) && hw > 0) hintWid = hw;
          }
        }
        arr.forEach(function (w) {
          if (!w || w.id == null) return;
          var opt = document.createElement("option");
          opt.value = String(w.id);
          opt.textContent = (w.name || String(w.id)) + " (ID " + w.id + ")";
          if (hintWid != null && parseInt(String(w.id), 10) === hintWid) opt.selected = true;
          sel.appendChild(opt);
        });
        if (!arr.length) {
          batchPriceStockModalErr("仓库缓存为空，请先到全局设置同步店铺仓库信息。");
        }
      })
      .catch(function (e) {
        if (e && e.message === "401") return;
        sel.innerHTML = '<option value="">加载失败</option>';
        sel.disabled = true;
        batchPriceStockModalErr(e.message || String(e));
      });
  }

  function openBatchPriceStockModalForNmIds(ids, listSource) {
    if (!ids || !ids.length) {
      alert("请先勾选要处理的商品");
      return;
    }
    if (listSource === "draft") {
      state.batchListSource = "draft";
    } else if (listSource === "excel-queue") {
      state.batchListSource = "excel-queue";
    } else {
      state.batchListSource = "edited";
    }
    state.batchPspNmIds = ids.slice();
    state.batchPspSellerSid = "";
    state.batchPspWarehouses = [];
    batchPriceStockModalErr("");
    batchPriceStockModalOk("");
    var titleEl = document.getElementById("wb-batch-price-stock-modal-title");
    var stockSec = document.getElementById("wb-batch-psp-stock-section");
    var btnEnqueue = document.getElementById("wb-batch-psp-enqueue-excel");
    if (btnEnqueue) {
      // 草稿/已编辑：都允许直接加入 Excel 列队（无需先切到“已编辑”）
      btnEnqueue.classList.remove("d-none");
    }
    if (state.batchListSource === "excel-queue") {
      if (stockSec) stockSec.classList.remove("d-none");
      if (titleEl) titleEl.textContent = "批量编辑";
    } else if (state.batchListSource === "edited") {
      if (stockSec) stockSec.classList.add("d-none");
      if (titleEl) titleEl.textContent = "批量编辑";
    } else {
      if (stockSec) stockSec.classList.add("d-none");
      if (titleEl) titleEl.textContent = "批量编辑";
    }
    var pctInp = document.getElementById("wb-batch-psp-percent");
    var fixInp = document.getElementById("wb-batch-psp-fixed");
    var discInp = document.getElementById("wb-batch-psp-discount");
    var finalInp = document.getElementById("wb-batch-psp-final-cny");
    if (pctInp) pctInp.value = "";
    if (fixInp) fixInp.value = "";
    if (discInp) discInp.value = "";
    if (finalInp) finalInp.value = "";
    var doSt = document.getElementById("wb-batch-psp-do-stock");
    if (doSt) doSt.checked = false;
    var dsD = document.getElementById("wb-batch-psp-deepseek-dims");
    if (dsD) dsD.checked = true;
    var sel = document.getElementById("wb-batch-psp-wh");
    if (sel) {
      sel.innerHTML = '<option value="">请先勾选上方「保存计划库存」</option>';
      sel.disabled = true;
    }
    setBatchStockControlsEnabled(false);
    var amt = document.getElementById("wb-batch-psp-amt");
    if (amt) amt.value = "1";
    resetBatchPspBrandControls();
    syncBatchPspBrandUi(ids);
    var modalEl = document.getElementById("wb-batch-price-stock-modal");
    if (modalEl && typeof bootstrap !== "undefined" && bootstrap.Modal) {
      bootstrap.Modal.getOrCreateInstance(modalEl).show();
    } else if (modalEl) {
      wbModalOpenNative(modalEl);
    }
  }

  function resetBatchPspBrandControls() {
    var ck = document.getElementById("wb-batch-psp-apply-brand");
    var pan = document.getElementById("wb-batch-psp-brand-panel");
    var disReason = document.getElementById("wb-batch-psp-brand-disabled-reason");
    var clr = document.getElementById("wb-batch-brand-mode-clear");
    var setRd = document.getElementById("wb-batch-brand-mode-set");
    var wrap = document.getElementById("wb-batch-brand-set-wrap");
    var sel = document.getElementById("wb-batch-brand-select");
    var hint = document.getElementById("wb-batch-brand-load-hint");
    state.batchPspUniformSubjectId = null;
    if (ck) ck.checked = false;
    if (pan) pan.classList.add("d-none");
    if (disReason) {
      disReason.textContent = "";
      disReason.classList.add("d-none");
    }
    if (clr) clr.checked = true;
    if (setRd) setRd.checked = false;
    if (wrap) wrap.classList.add("d-none");
    if (sel) {
      sel.innerHTML = '<option value="">请先加载品牌</option>';
      sel.disabled = true;
    }
    if (hint) hint.textContent = "";
    state.batchBrandNextCursor = null;
    state.batchBrandTotal = null;
    var lm = document.getElementById("wb-batch-brand-load-more");
    if (lm) {
      lm.classList.add("d-none");
      lm.disabled = true;
    }
  }

  function batchBrandHasMoreCursor(nxt) {
    if (nxt === undefined || nxt === null || nxt === false) return false;
    if (typeof nxt === "number") return nxt > 0;
    var s = String(nxt).replace(/^\s+|\s+$/g, "");
    if (!s) return false;
    var num = parseInt(s, 10);
    return !isNaN(num) && num > 0;
  }

  function updateBatchBrandLoadMoreButton() {
    var lm = document.getElementById("wb-batch-brand-load-more");
    if (!lm) return;
    var hasNext = batchBrandHasMoreCursor(state.batchBrandNextCursor);
    lm.disabled = !hasNext;
  }

  /** 与 api_server「单次最多 N 条」一致，整页上万品牌需分多次 POST */
  var WB_BRAND_TRANSLATE_CHUNK = 120;

  function _mergeBrandTranslateItemsIntoSelect(sel, items) {
    if (!sel || !Array.isArray(items)) return;
    var bySource = {};
    var j;
    for (j = 0; j < items.length; j++) {
      var it = items[j];
      if (it && it.source != null) {
        bySource[String(it.source)] = it.display != null ? String(it.display) : String(it.source);
      }
    }
    var i;
    for (i = 0; i < sel.options.length; i++) {
      var op = sel.options[i];
      var raw = op.getAttribute("data-wb-brand-raw");
      if (!raw) continue;
      var d = bySource[raw];
      if (d) {
        op.textContent = d.length > 120 ? d.slice(0, 120) + "…" : d;
      }
    }
  }

  function applyBatchBrandTranslateToOptions(names) {
    var sel = document.getElementById("wb-batch-brand-select");
    if (!sel || !names || !names.length) return Promise.resolve();
    var n = WB_BRAND_TRANSLATE_CHUNK;
    var seq = Promise.resolve();
    var c;
    for (c = 0; c < names.length; c += n) {
      (function (part) {
        seq = seq.then(function () {
          return postJson("/api/wb/content-brands/translate", { names: part }).then(function (res) {
            if (!res || res.data === undefined) return;
            if (res.status === 401) {
              redirectToLogin();
              return;
            }
            if (!res.ok || !res.data || !res.data.ok) return;
            _mergeBrandTranslateItemsIntoSelect(sel, res.data.items);
          });
        });
      })(names.slice(c, c + n));
    }
    return seq.catch(function () {});
  }

  function syncBatchPspBrandUi(nmIds) {
    var ck = document.getElementById("wb-batch-psp-apply-brand");
    var disReason = document.getElementById("wb-batch-psp-brand-disabled-reason");
    var setRd = document.getElementById("wb-batch-brand-mode-set");
    var clr = document.getElementById("wb-batch-brand-mode-clear");
    var wrap = document.getElementById("wb-batch-brand-set-wrap");
    if (!ck) return;
    var subs = {};
    var bad = false;
    var i;
    for (i = 0; i < (nmIds || []).length; i++) {
      var row = findRowByNmInLists(nmIds[i]);
      if (!row) {
        bad = true;
        break;
      }
      var si = parseInt(String(row.subject_id != null ? row.subject_id : ""), 10);
      if (isNaN(si) || si <= 0) {
        bad = true;
        break;
      }
      subs[si] = true;
    }
    var keys = Object.keys(subs);
    var ok = !bad && keys.length === 1;
    state.batchPspUniformSubjectId = ok ? parseInt(keys[0], 10) : null;
    // 清空品牌不依赖类目一致性：不再禁用“修改品牌”总开关；
    // 但“选择品牌(set)”仍要求所选商品同一末级类目。
    if (setRd) setRd.disabled = !ok;
    if (!ok) {
      if (setRd && setRd.checked) setRd.checked = false;
      if (clr) clr.checked = true;
      if (wrap) wrap.classList.add("d-none");
    }
    if (disReason) {
      if (ok || !(nmIds && nmIds.length)) {
        disReason.textContent = "";
        disReason.classList.add("d-none");
      } else {
        disReason.textContent =
          "当前勾选商品末级类目不一致/未设置类目：仍可【清空品牌】；如要【选择品牌】请筛选为同一末级类目。";
        disReason.classList.remove("d-none");
      }
    }
  }

  function onBatchPspApplyBrandChange() {
    var ck = document.getElementById("wb-batch-psp-apply-brand");
    var pan = document.getElementById("wb-batch-psp-brand-panel");
    if (!ck || !pan) return;
    pan.classList.toggle("d-none", !ck.checked || ck.disabled);
  }

  function onBatchBrandModeChange() {
    var setRd = document.getElementById("wb-batch-brand-mode-set");
    var wrap = document.getElementById("wb-batch-brand-set-wrap");
    if (!wrap) return;
    if (setRd && setRd.checked && setRd.disabled) {
      setRd.checked = false;
      var clr = document.getElementById("wb-batch-brand-mode-clear");
      if (clr) clr.checked = true;
    }
    wrap.classList.toggle("d-none", !(setRd && setRd.checked));
  }

  function loadBatchBrandListForModal(opts) {
    opts = opts || {};
    var append = !!opts.append;
    var subj = state.batchPspUniformSubjectId;
    var hint = document.getElementById("wb-batch-brand-load-hint");
    var sel = document.getElementById("wb-batch-brand-select");
    var shopSid = globalSellerSid();
    var btnLoad = document.getElementById("wb-batch-brand-load");
    var btnMore = document.getElementById("wb-batch-brand-load-more");
    if (!subj) {
      if (hint) hint.textContent = "无法解析统一类目。";
      return;
    }
    if (!shopSid) {
      if (hint) hint.textContent = "请先在左侧栏选择当前店铺（用于读取店铺 API Token）。";
      return;
    }
    if (append) {
      if (!batchBrandHasMoreCursor(state.batchBrandNextCursor)) {
        if (hint) hint.textContent = "当前没有更多分页（接口未返回 next）。";
        updateBatchBrandLoadMoreButton();
        return;
      }
    }
    if (hint) hint.textContent = append ? "正在加载下一页…" : "加载中…";
    if (btnLoad) btnLoad.disabled = true;
    if (btnMore) btnMore.disabled = true;
    var url =
      "/api/wb/content-brands?subject_id=" +
      encodeURIComponent(String(subj)) +
      "&seller_sid=" +
      encodeURIComponent(shopSid);
    if (append && batchBrandHasMoreCursor(state.batchBrandNextCursor)) {
      url += "&next=" + encodeURIComponent(String(state.batchBrandNextCursor));
    }
    authFetch(url, {})
      .then(function (r) {
        if (r.status === 401) {
          redirectToLogin();
          return Promise.reject(new Error("401"));
        }
        return r.text().then(function (text) {
          var ct = (r.headers.get("content-type") || "").toLowerCase();
          if (ct.indexOf("application/json") === -1 && text && /^\s*</.test(text)) {
            throw new Error(
              "接口返回了网页而非 JSON（多为 404）：请完全退出占用 8765 端口的旧 API 进程后重启桌面端或 api_server，再试「加载品牌列表」。"
            );
          }
          try {
            return text ? JSON.parse(text) : {};
          } catch (eParse) {
            throw new Error(
              (eParse && eParse.message) ||
                "响应不是合法 JSON（若含 DOCTYPE 请重启本机 API 服务）"
            );
          }
        });
      })
      .then(function (data) {
        if (btnLoad) btnLoad.disabled = false;
        if (btnMore) btnMore.disabled = false;
        if (!data || !data.ok) {
          if (hint) hint.textContent = (data && data.error) || "加载失败";
          updateBatchBrandLoadMoreButton();
          return;
        }
        var brands = Array.isArray(data.brands) ? data.brands : [];
        if (!sel) return;
        if (!append) {
          sel.innerHTML = '<option value="">请选择品牌</option>';
          state.batchBrandNextCursor = null;
          state.batchBrandTotal = data.total != null ? data.total : null;
        }
        state.batchBrandNextCursor = data.next != null ? data.next : null;
        var namesThisPage = [];
        brands.forEach(function (b) {
          if (!b || b.name == null) return;
          var nm = String(b.name).trim();
          if (!nm) return;
          namesThisPage.push(nm);
          var opt = document.createElement("option");
          opt.value = nm.slice(0, 200);
          opt.setAttribute("data-wb-brand-raw", nm);
          if (b.id != null && String(b.id).trim() !== "") {
            opt.setAttribute("data-wb-brand-id", String(b.id).trim());
          }
          opt.textContent = nm.length > 80 ? nm.slice(0, 80) + "…" : nm;
          sel.appendChild(opt);
        });
        sel.disabled = sel.options.length <= 1;
        var totalOpt = sel.options.length - 1;
        if (btnMore) btnMore.classList.remove("d-none");
        updateBatchBrandLoadMoreButton();
        if (hint) {
          var totalHint =
            state.batchBrandTotal != null ? "；接口 total=" + state.batchBrandTotal : "";
          var pageNote = batchBrandHasMoreCursor(state.batchBrandNextCursor)
            ? "；可点「加载下一页」继续拉取（不一次拉全量）。"
            : "；已无下一页。";
          if (brands.length === 0 && !append) {
            hint.textContent = "该类目下未返回品牌，或 Token 无 Content 权限。";
            if (btnMore) btnMore.classList.add("d-none");
          } else if (brands.length === 0 && append) {
            hint.textContent = "本页无新数据" + totalHint + pageNote;
          } else {
            hint.textContent =
              "本页 " +
              brands.length +
              " 条，下拉里共 " +
              totalOpt +
              " 条可选品牌" +
              totalHint +
              pageNote +
              " 译文来自库缓存，未命中才请求 DeepSeek。";
          }
        }
        return applyBatchBrandTranslateToOptions(namesThisPage).catch(function () {});
      })
      .catch(function (e) {
        if (btnLoad) btnLoad.disabled = false;
        if (btnMore) {
          btnMore.disabled = false;
          updateBatchBrandLoadMoreButton();
        }
        if (e && e.message === "401") return;
        if (hint) hint.textContent = e.message || String(e);
      });
  }

  function bindBatchPspBrandModalOnce() {
    if (document.body.dataset.batchPspBrandBound === "1") return;
    document.body.dataset.batchPspBrandBound = "1";
    var ck = document.getElementById("wb-batch-psp-apply-brand");
    if (ck) {
      ck.addEventListener("change", onBatchPspApplyBrandChange);
    }
    document.querySelectorAll('input[name="wb-batch-brand-mode"]').forEach(function (r) {
      r.addEventListener("change", onBatchBrandModeChange);
    });
    var lb = document.getElementById("wb-batch-brand-load");
    if (lb) {
      lb.addEventListener("click", function (e) {
        e.preventDefault();
        loadBatchBrandListForModal({ append: false });
      });
    }
    var lbm = document.getElementById("wb-batch-brand-load-more");
    if (lbm) {
      lbm.addEventListener("click", function (e) {
        e.preventDefault();
        loadBatchBrandListForModal({ append: true });
      });
    }
  }

  /**
   * 与「保存到已编辑」共用校验与 payload；成功返回 { ok: true, payload }，失败 { ok: false, err }。
   */
  function validateAndBuildBatchPriceStockPayload() {
    var pctVal = _parseNumOrNull((document.getElementById("wb-batch-psp-percent") || {}).value);
    var fixVal = _parseNumOrNull((document.getElementById("wb-batch-psp-fixed") || {}).value);
    var finalCnyVal = _parseNumOrNull((document.getElementById("wb-batch-psp-final-cny") || {}).value);
    var discVal = null;
    var discRaw = String((document.getElementById("wb-batch-psp-discount") || {}).value || "").trim();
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
    var doStock = !!(document.getElementById("wb-batch-psp-do-stock") || {}).checked;
    var applyDeepseek = !!(document.getElementById("wb-batch-psp-deepseek-dims") || {}).checked;
    var ckBrandEl = document.getElementById("wb-batch-psp-apply-brand");
    var applyBrand = !!(ckBrandEl && ckBrandEl.checked && !ckBrandEl.disabled);
    var brandMode = "clear";
    var brandNameOut = "";
    var wbBrandIdOut = null;
    if (applyBrand) {
      var setRd = document.getElementById("wb-batch-brand-mode-set");
      brandMode = setRd && setRd.checked ? "set" : "clear";
      if (brandMode === "set") {
        var bsel = document.getElementById("wb-batch-brand-select");
        var opt =
          bsel && bsel.selectedIndex >= 0 ? bsel.options[bsel.selectedIndex] : null;
        if (!opt || !String(opt.value || "").trim()) {
          return { ok: false, err: "请先点击「加载品牌列表」并选择一项品牌" };
        }
        brandNameOut = String(opt.value || "").trim().slice(0, 200);
        var idAttr = opt.getAttribute("data-wb-brand-id");
        if (idAttr != null && String(idAttr).trim() !== "") {
          var bi = parseInt(String(idAttr).trim(), 10);
          if (!isNaN(bi)) {
            wbBrandIdOut = bi;
          }
        }
      }
    }
    var userProvidedPrice = pctVal != null || fixVal != null || discVal != null || finalCnyVal != null;
    if (userProvidedPrice) {
      if (pctVal != null && pctVal <= -100) {
        return { ok: false, err: "百分比调整不能 ≤ -100%（会导致价格变为非正数）" };
      }
    } else if (!doStock && !applyDeepseek && !applyBrand) {
      return {
        ok: false,
        err: "请在百分比、固定加减、卖家折扣、折后一口价中至少填写一项（填 0 表示按 0 处理；不填表示跳过该项）；或勾选「保存计划库存」并留空价格；或仅勾选「DeepSeek 估算包装」；或勾选「修改品牌」。",
      };
    }
    /* 兜底：用户没填任何价格字段 → 传 price_percent=0 强制写入 publish_price_cny。
       后端 _anchor_final_cny 会以 price.product（戈比）÷ 当前 CNY/RUB 汇率作为锚点；
       已有 publish_price_cny 的行会保留原值（percent=0 不改数），未写过的会被初始化。
       目的是让「加入发布列队 / 加入已编辑」都能同时保存人民币价格，避免后续发布时 sizes_json 无有效价。 */
    var applyPrice = true;
    var usedDefaultPercent = false;
    if (!userProvidedPrice) {
      pctVal = 0;
      usedDefaultPercent = true;
    }
    var wid = (document.getElementById("wb-batch-psp-wh") || {}).value;
    var amtRaw = String((document.getElementById("wb-batch-psp-amt") || {}).value || "").trim();
    var stockAmt = parseInt(amtRaw, 10);
    if (doStock) {
      if (!wid) {
        return {
          ok: false,
          err: "保存计划库存时请选择一个卖家仓库（须先勾选「保存计划库存」并等待列表加载）",
        };
      }
      if (isNaN(stockAmt) || stockAmt < 1) {
        return { ok: false, err: "库存数量须为 ≥1 的整数" };
      }
      var chk = getUniformClaimedSellerSidForNmIds(state.batchPspNmIds);
      if (!chk.ok) {
        return { ok: false, err: chk.error };
      }
      state.batchPspSellerSid = chk.seller_sid;
    }

    var nmList = state.batchPspNmIds.slice();
    var wInt = null;
    var wname = null;
    if (doStock) {
      wInt = parseInt(String(wid), 10);
      wname = "";
      var arr = state.batchPspWarehouses || [];
      for (var wi = 0; wi < arr.length; wi++) {
        var w = arr[wi];
        if (w && parseInt(String(w.id), 10) === wInt) {
          wname = w.name != null ? String(w.name).trim() : "";
          break;
        }
      }
    }

    var payload = {
      nm_ids: nmList.map(function (x) {
        return parseInt(String(x), 10);
      }),
      apply_price: applyPrice,
      price_percent: pctVal,
      price_fixed_add: fixVal,
      publish_discount_pct: discVal,
      apply_stock: doStock,
      warehouse_id: doStock ? wInt : null,
      warehouse_name: doStock ? wname || null : null,
      stock_amount: doStock ? stockAmt : null,
      apply_package_dims: applyDeepseek,
    };
    if (finalCnyVal != null) {
      payload.publish_final_price_cny = finalCnyVal;
    }
    if (doStock && state.batchPspSellerSid) {
      payload.seller_sid = state.batchPspSellerSid;
    }
    if (doStock && state.batchListSource === "excel-queue") {
      payload.sync_to_wb = true;
    }
    if (applyBrand) {
      payload.apply_brand = true;
      payload.brand_mode = brandMode;
      if (brandMode === "set") {
        payload.brand_name = brandNameOut;
        if (wbBrandIdOut != null) {
          payload.wb_brand_id = wbBrandIdOut;
        }
      }
    }
    return { ok: true, payload: payload, usedDefaultPercent: usedDefaultPercent };
  }

  function submitBatchPriceStock() {
    if (typeof console !== "undefined" && console.log) {
      console.log("[batch-edit] click execute", {
        source: state.batchListSource,
        selected_nm_ids: (state.batchPspNmIds || []).slice(),
      });
    }
    batchPriceStockModalErr("");
    batchPriceStockModalOk("");
    var built = validateAndBuildBatchPriceStockPayload();
    if (!built.ok) {
      batchPriceStockModalErr(built.err);
      window.alert(built.err + "。");
      return;
    }
    var payload = built.payload;
    if (typeof console !== "undefined" && console.log) {
      console.log("[batch-edit] request payload", payload);
    }

    var btn = document.getElementById("wb-batch-psp-confirm");
    if (btn) btn.disabled = true;
    if (built.usedDefaultPercent) {
      batchPriceStockModalOk("未填写价格字段，将按当前汇率自动从 WB 卢布价换算并写入人民币发布价…");
    }

    postJson("/api/collected-products/batch-price-stock", payload)
      .then(function (res) {
        if (typeof console !== "undefined" && console.log) {
          console.log("[batch-edit] response", res);
        }
        if (btn) btn.disabled = false;
        if (!res.ok || !res.data || !res.data.ok) {
          var err = (res.data && res.data.error) || "批量更新失败";
          batchPriceStockModalErr(err);
          window.alert(err);
          return;
        }
        var msg = (res.data && res.data.message) || "已批量更新";
        batchPriceStockModalOk(msg);
        try {
          window.alert(msg);
        } catch (eAlert) {}
        var modalEl = document.getElementById("wb-batch-price-stock-modal");
        if (modalEl && typeof bootstrap !== "undefined" && bootstrap.Modal) {
          try {
            bootstrap.Modal.getOrCreateInstance(modalEl).hide();
          } catch (eHide) {}
        }
        wbModalCloseNative(modalEl);
        batchPriceStockModalOk("");
        if (state.batchListSource === "draft") {
          loadCollectingFromApi();
          loadUnclaimedFromApi();
        } else if (state.batchListSource === "excel-queue") {
          loadExcelTasksPlaceholder();
          loadUnclaimedFromApi();
        } else {
          loadUnclaimedFromApi();
        }
        fetchTabCounts();
      })
      .catch(function (e) {
        if (btn) btn.disabled = false;
        if (e && e.message === "401") return;
        var t = e.message || String(e);
        batchPriceStockModalErr(t);
        window.alert(t);
      });
  }

  /** 批量编辑弹窗 → "保存到 Excel"：导出 WB 批量建卡 xlsx（跨类目通用），用户手动上传到 WB bulk 页。 */
  function exportBulkXlsxFromBatchModal() {
    batchPriceStockModalErr("");
    batchPriceStockModalOk("");
    // 复用批量编辑表单当前值（价格/折扣/最终人民币、修改品牌），仅用于内存覆盖后导出,不入库
    var built = validateAndBuildBatchPriceStockPayload();
    if (!built.ok) {
      batchPriceStockModalErr(built.err);
      return;
    }
    var formPayload = built.payload || {};
    var nmList = (formPayload.nm_ids || state.batchPspNmIds || []).slice()
      .map(function (x) { return parseInt(String(x), 10); })
      .filter(function (n) { return !isNaN(n) && n > 0; });
    if (!nmList.length) {
      batchPriceStockModalErr("没有可导出的 nm_id");
      return;
    }
    // 拼 export 专用请求体：只要价格 + 品牌相关覆盖,不要库存/仓库/DeepSeek 包装
    var payload = {
      nm_ids: nmList,
      apply_price: !!formPayload.apply_price,
      price_percent: formPayload.price_percent != null ? formPayload.price_percent : null,
      price_fixed_add: formPayload.price_fixed_add != null ? formPayload.price_fixed_add : null,
      publish_discount_pct: formPayload.publish_discount_pct != null ? formPayload.publish_discount_pct : null,
      apply_brand: !!formPayload.apply_brand,
      brand_mode: formPayload.brand_mode || null,
      brand_name: formPayload.brand_name || null,
      wb_brand_id: formPayload.wb_brand_id != null ? formPayload.wb_brand_id : null,
    };
    if (formPayload.publish_final_price_cny != null) {
      payload.publish_final_price_cny = formPayload.publish_final_price_cny;
    }

    var btn = document.getElementById("wb-batch-psp-export-bulk-xlsx");
    if (btn) btn.disabled = true;
    batchPriceStockModalOk("正在生成 WB 批量建卡 Excel …");

    // 复用项目现成的 authFetch（自动带 X-Session-Token + X-Impersonate-User-Id）
    authFetch("/api/collected-products/export-bulk-xlsx", {
      method: "POST",
      headers: { "Content-Type": "application/json", Accept: "application/json, */*" },
      body: JSON.stringify(payload),
    })
      .then(function (r) {
        if (r.status === 401) {
          redirectToLogin();
          throw new Error("401");
        }
        var ct = r.headers.get("content-type") || "";
        if (!r.ok || ct.indexOf("application/vnd.openxmlformats") < 0) {
          return r.json().then(function (j) {
            throw new Error((j && j.error) || "导出失败(HTTP " + r.status + ")");
          }, function () {
            throw new Error("导出失败(HTTP " + r.status + ")");
          });
        }
        var cd = r.headers.get("content-disposition") || "";
        var m = /filename\*=UTF-8''([^;]+)/i.exec(cd);
        if (!m) m = /filename="?([^";]+)"?/i.exec(cd);
        var fname = m ? decodeURIComponent(m[1]) : ("wb_bulk_" + nmList.length + ".xlsx");
        return r.blob().then(function (blob) { return { blob: blob, fname: fname }; });
      })
      .then(function (out) {
        if (btn) btn.disabled = false;
        var url = URL.createObjectURL(out.blob);
        var a = document.createElement("a");
        a.href = url;
        a.download = out.fname;
        document.body.appendChild(a);
        a.click();
        setTimeout(function () {
          document.body.removeChild(a);
          URL.revokeObjectURL(url);
        }, 400);
        batchPriceStockModalOk(
          "已生成 Excel (" + nmList.length + " 条) → 到 WB 后台 /new-goods/bulk/table 页上传此文件，点「保存」即可批量建卡"
        );
      })
      .catch(function (e) {
        if (btn) btn.disabled = false;
        if (e && e.message === "401") return;
        batchPriceStockModalErr((e && e.message) || "导出失败");
      });
  }

  /** 与「保存到已编辑」相同校验与保存，成功后加入批量列队发布任务队列（占位版）。 */
  function submitBatchPriceStockEnqueueExcel() {
    if (typeof console !== "undefined" && console.log) {
      console.log("[batch-edit] enqueue excel + save", {
        source: state.batchListSource,
        selected_nm_ids: (state.batchPspNmIds || []).slice(),
      });
    }
    batchPriceStockModalErr("");
    batchPriceStockModalOk("");
    var built = validateAndBuildBatchPriceStockPayload();
    if (!built.ok) {
      batchPriceStockModalErr(built.err);
      window.alert(built.err + "。");
      return;
    }
    var payload = built.payload;
    var btnEx = document.getElementById("wb-batch-psp-enqueue-excel");
    var btnOk = document.getElementById("wb-batch-psp-confirm");
    function finishBtns() {
      if (btnEx) btnEx.disabled = false;
      if (btnOk) btnOk.disabled = false;
    }
    if (btnEx) btnEx.disabled = true;
    if (btnOk) btnOk.disabled = true;
    if (built.usedDefaultPercent) {
      batchPriceStockModalOk("未填写价格字段，将按当前汇率自动从 WB 卢布价换算并写入人民币发布价…");
    }

    postJson("/api/collected-products/batch-price-stock", payload)
      .then(function (res) {
        if (!res.ok || !res.data || !res.data.ok) {
          finishBtns();
          var err = (res.data && res.data.error) || "批量更新失败";
          // 全部不满足时服务端会附 skipped 明细，展示前若干条给用户
          var skipAll = (res.data && Array.isArray(res.data.skipped)) ? res.data.skipped : [];
          if (skipAll.length) {
            var lines = skipAll.slice(0, 8).map(function (x) {
              return "  nm_id=" + x.nm_id + "：" + (x.reason || "");
            });
            err += "\n" + lines.join("\n") + (skipAll.length > 8 ? ("\n…+" + (skipAll.length - 8) + " more") : "");
          }
          batchPriceStockModalErr(err);
          window.alert(err);
          return;
        }
        var msg = (res.data && res.data.message) || "已批量更新";
        // 后端可能部分跳过：仅用实际应用成功的 nm_ids 加入列队
        var appliedIds = (res.data && Array.isArray(res.data.applied_nm_ids) && res.data.applied_nm_ids.length)
          ? res.data.applied_nm_ids.map(function (x) { return parseInt(String(x), 10); }).filter(function (n) { return !isNaN(n) && n > 0; })
          : payload.nm_ids.slice();
        var skipList = (res.data && Array.isArray(res.data.skipped)) ? res.data.skipped : [];
        // 只在"已编辑"来源做列表最终价强制写回（草稿列表没有该输入框，且用户要求可直接入队跳过已编辑）。
        var pre = Promise.resolve({ ok: true });
        if (state.batchListSource === "edited") {
          // 发布/建卡读取 sizes_json.publish_price_cny；避免用户改了列表最终价但未 blur 未入库。
          pre = flushUnclaimedFinalPriceInputs(appliedIds);
        }
        return pre.then(function (fr) {
          if (!fr || !fr.ok) {
            finishBtns();
            batchPriceStockModalErr("列表最终价写入失败或金额无效（请检查「最终价格(¥)」并保存后再发布）");
            return;
          }
          return postJson("/api/excel-tasks/create", {
            nm_ids: appliedIds,
            title: "补图任务（批量编辑后）",
          });
        }).then(function (r2) {
          finishBtns();
          if (!r2.ok || !r2.data || !r2.data.ok) {
            var err2 = (r2.data && r2.data.error) || "加入队列失败";
            batchPriceStockModalErr(err2);
            window.alert(err2);
            return;
          }
          var taskId = r2.data.task_id || "";
          var skipTail = "";
          if (skipList.length) {
            var sl = skipList.slice(0, 5).map(function (x) { return "  nm_id=" + x.nm_id + "：" + (x.reason || ""); });
            skipTail = "\n已跳过 " + skipList.length + " 条不符合条件：\n" + sl.join("\n")
              + (skipList.length > 5 ? ("\n…+" + (skipList.length - 5) + " more") : "");
          }
          try {
            window.alert(msg + "\n已加入 Excel 列队" + (taskId ? "，任务号：" + taskId : "") + "。" + skipTail);
          } catch (eAl) {}
          var modalEl = document.getElementById("wb-batch-price-stock-modal");
          if (modalEl && typeof bootstrap !== "undefined" && bootstrap.Modal) {
            try {
              bootstrap.Modal.getOrCreateInstance(modalEl).hide();
            } catch (eHide2) {}
          }
          wbModalCloseNative(modalEl);
          batchPriceStockModalOk("");
          // 入队后直接跳到“批量列队发布”，不强制要求先去“已编辑”
          navigateToExcelTasksTab();
          loadExcelTasksPlaceholder();
          if (state.batchListSource === "draft") {
            loadCollectingFromApi();
          } else if (state.batchListSource === "edited") {
            loadUnclaimedFromApi();
          }
          fetchTabCounts();
        });
      })
      .catch(function (e) {
        finishBtns();
        if (e && e.message === "401") return;
        var t = e.message || String(e);
        batchPriceStockModalErr(t);
        window.alert(t);
      });
  }

  function renderUnclaimedBody() {
    var tbody = document.getElementById("wb-unclaimed-tbody");
    if (!tbody) return;

    var colspan = 10;

    if (state.loading) {
      tbody.innerHTML =
        '<tr><td colspan="' + colspan + '" class="p-0">' +
        '<div class="wb-state wb-state--loading">' +
        '<div class="wb-state__icon" aria-hidden="true"></div>' +
        '<div class="wb-state__title">正在加载数据</div>' +
        '</div></td></tr>';
      syncUnclaimedMergeBtn();
      return;
    }

    if (state.error) {
      tbody.innerHTML =
        '<tr><td colspan="' + colspan + '" class="p-0">' +
        '<div class="wb-state wb-state--error">' +
        '<div class="wb-state__icon" aria-hidden="true">!</div>' +
        '<div class="wb-state__title">加载失败</div>' +
        '<div class="wb-state__desc">加载失败：' +
        esc(state.error) +
        '<br/><small>请在本目录运行 <code>python api_server.py</code>，并检查 <code>wb_config.json</code> 是否已配置 <code>db</code>、已安装 <code>pymysql</code>。</small></div>' +
        '</div></td></tr>';
      syncUnclaimedMergeBtn();
      return;
    }

    if (!state.items.length) {
      tbody.innerHTML =
        '<tr><td colspan="' + colspan + '" class="p-0">' +
        '<div class="wb-state wb-state--empty">' +
        '<div class="wb-state__icon" aria-hidden="true">○</div>' +
        '<div class="wb-state__title">暂无已编辑记录</div>' +
        '<div class="wb-state__desc">先从「未编辑」页把商品加入采集箱，再到这里继续处理</div>' +
        '</div></td></tr>';
      syncUnclaimedMergeBtn();
      return;
    }

    var disp = collectedItemsForDisplay(state.items, state.unclaimedFrontendMergeImt);
    tbody.innerHTML = disp
      .map(function (pack) {
        var row = pack.it;
        var mergeExtra = pack.mergeExtra != null ? pack.mergeExtra : 0;
        var nm = row.nm_id != null ? String(row.nm_id) : "";
        var sku = row.sku != null ? String(row.sku) : nm;
        var title = row.title != null ? String(row.title) : "";
        var collectPriceRub =
          row.collect_price_display != null && String(row.collect_price_display).trim() !== ""
            ? String(row.collect_price_display)
            : "—";
        var collectPriceCny =
          row.collect_price_cny != null && row.collect_price_cny !== ""
            ? formatFinalPriceCny(row.collect_price_cny)
            : "";
        var cnyInit =
          row.publish_price_cny != null && row.publish_price_cny !== ""
            ? formatFinalPriceCny(row.publish_price_cny)
            : "";
        var time = row.time != null ? String(row.time) : "";
        var rm = row.remark != null ? String(row.remark) : "";
        var pubRec = formatPublishedShopsShopNamesOnly(row);
        var thumb = row.thumb != null ? String(row.thumb).trim() : "";
        var thumbHtml = WbWebUtils.productThumbHtml(thumb, title);
        return (
          '<tr data-nm-id="' +
          esc(nm) +
          '">' +
          '<td class="bs-checkbox" style="width:36px">' +
          '<label><input data-nm-id="' +
          esc(nm) +
          '" name="btSelectItem" type="checkbox" /><span></span></label>' +
          "</td>" +
          '<td class="text-start" style="width:400px">' +
          '<div class="d-flex align-items-start">' +
          thumbHtml +
          '<div class="flex-fill ms-2">' +
          '<div class="text-start mb-3 multi-text-truncate collect-product-title" data-title="' +
          esc(title) +
          '" style="max-width:300px" aria-expanded="false">' +
          WbWebUtils.productTitleLinkHtml(title, nm) +
          "</div>" +
          '<div class="text-start">SKU: ' +
          esc(sku) +
          '</div><div class="text-start small text-muted mt-1"><i class="fa fa-object-group me-1" aria-hidden="true"></i>上家 imt: ' +
          esc(formatSourceImtId(row)) +
          "</div>" +
          (mergeExtra > 0
            ? '<div class="text-start small text-primary mt-1 sm-merge-fold-hint">本页同 imt 另 ' +
              esc(String(mergeExtra)) +
              " 条已折叠；勾选本行即选中本页该 imt 全部 SKU。点表头「恢复全部行」可展开逐条勾选。</div>"
            : "") +
          "</div></div></td>" +
          '<td class="text-nowrap">' +
          esc(WbWebUtils.resolveSubjectDisplay(row)) +
          "</td>" +
          '<td class="text-nowrap">' +
          '<div class="fw-semibold">' +
          esc(collectPriceRub) +
          "</div>" +
          (collectPriceCny
            ? '<div class="small text-danger">¥' + esc(collectPriceCny) + "</div>"
            : '<div class="small text-muted">—</div>') +
          "</td>" +
          '<td class="text-nowrap">' +
          '<input type="number" min="0.01" step="0.01" class="form-control form-control-sm d-inline-block wb-final-price-cny-input" ' +
          'style="max-width:8rem" inputmode="decimal" data-nm-id="' +
          esc(nm) +
          '" data-initial-cny="' +
          esc(cnyInit) +
          '" value="' +
          esc(cnyInit) +
          '" title="人民币最终成交价；失焦保存。点「发布」或弹窗内确认发布前会自动写入数据库，与编辑页保存并发布所用价格一致" />' +
          "</td>" +
          '<td class="text-end text-nowrap small">' +
          esc(rm || "—") +
          "</td>" +
          '<td class="text-end text-nowrap">' +
          esc(time) +
          "</td>" +
          '<td class="text-start small">' +
          esc(pubRec) +
          "</td>" +
          '<td class="text-nowrap">' +
          '<a class="btn btn-sm btn-outline-primary me-1" href="edit-product.html?nm_id=' +
          encodeURIComponent(nm) +
          '">编辑</a>' +
          '<button type="button" class="btn btn-sm btn-primary wb-btn-publish" data-nm-id="' +
          esc(nm) +
          '">发布</button>' +
          "</td>" +
          '<td class="text-nowrap">' +
          '<button type="button" class="btn btn-sm btn-outline-danger wb-claimed-row-delete" data-nm-id="' +
          esc(nm) +
          '" title="从采集箱删除本条记录">删除</button>' +
          "</td></tr>"
        );
      })
      .join("");
    syncUnclaimedMergeBtn();
    syncMasterCheckbox();
    syncBatchButtons();
  }

  function getSelectedCollectingNmIds() {
    var tbody = document.querySelector("#wb-collecting-table tbody");
    if (!tbody) return [];
    var raw = [];
    Array.prototype.forEach.call(
      tbody.querySelectorAll("input.wb-collecting-row-check:checked"),
      function (inp) {
        var id = inp.getAttribute("data-nm-id");
        if (id) raw.push(id);
      }
    );
    return expandNmIdsByImtMergeOnPage(
      raw,
      state.collectingItems,
      state.collectingFrontendMergeImt
    );
  }

  function syncCollectingBatchButtons() {
    var effN = getSelectedCollectingNmIds().length;
    var dis = effN === 0;
    Array.prototype.forEach.call(
      document.querySelectorAll(
        "#wb-collecting-content button[data-type='batch-delete-draft'], #wb-collecting-content button[data-type='batch-draft-edit']"
      ),
      function (b) {
        b.disabled = dis;
        b.classList.toggle("disabled", dis);
      }
    );
  }

  function syncCollectingMasterCheckbox() {
    var master = document.getElementById("wb-collecting-bt-select-all");
    var tbody = document.querySelector("#wb-collecting-table tbody");
    if (!master || !tbody) return;
    var boxes = tbody.querySelectorAll("input.wb-collecting-row-check");
    var n = boxes.length;
    var c = 0;
    for (var i = 0; i < n; i++) {
      if (boxes[i].checked) c++;
    }
    master.checked = n > 0 && c === n;
    master.indeterminate = c > 0 && c < n;
    syncCollectingBatchButtons();
  }

  function collectingDraftRowTrHtml(row, mergeExtra) {
    var extra = mergeExtra != null ? mergeExtra : 0;
    var nm = row && row.nm_id != null ? String(row.nm_id) : "";
    var sku = row && row.sku != null ? String(row.sku) : nm;
    var title = row && row.title != null ? String(row.title) : "";
    var thumb = row && row.thumb != null ? String(row.thumb).trim() : "";
    var thumbHtml = WbWebUtils.productThumbHtml(thumb, title);
    var catalogHref = WbWebUtils.wbCatalogDetailUrl(nm);
    return (
      '<tr data-wb-rep-nm="' +
      esc(nm) +
      '">' +
      '<td class="text-center">' +
      '<label><input class="wb-collecting-row-check" type="checkbox" data-nm-id="' +
      esc(nm) +
      '" /><span></span></label>' +
      "</td>" +
      "<td class='text-start'>" +
      '<div class="d-flex align-items-start">' +
      thumbHtml +
      '<div class="flex-fill ms-2">' +
      '<div class="text-start mb-1 multi-text-truncate collect-product-title" data-title="' +
      esc(title) +
      '" style="max-width:300px" aria-expanded="false">' +
      WbWebUtils.productTitleLinkHtml(title, nm) +
      "</div>" +
      '<div class="text-start">nmID: ' +
      esc(sku) +
      '</div><div class="text-start small text-muted mt-1"><i class="fa fa-object-group me-1" aria-hidden="true"></i>上家 imt: ' +
      esc(formatSourceImtId(row)) +
      "</div>" +
      (extra > 0
        ? '<div class="text-start small text-primary mt-1 sm-merge-fold-hint">本页同 imt 另 ' +
          esc(String(extra)) +
          " 条已折叠；勾选本行即选中本页该 imt 全部 SKU。点表头「恢复全部行」可展开逐条勾选。</div>"
        : "") +
      "</div></div>" +
      "</td>" +
      "<td>" +
      esc(
        row && row.collect_origin != null && row.collect_origin !== ""
          ? row.collect_origin
          : "—"
      ) +
      "</td>" +
      "<td>" +
      esc(
        row && row.collect_time_display != null && row.collect_time_display !== ""
          ? row.collect_time_display
          : "—"
      ) +
      "</td>" +
      "<td>" +
      esc(WbWebUtils.resolveSubjectDisplay(row)) +
      "</td>" +
      "<td>" +
      esc((row && row.status) || "") +
      "</td>" +
      "<td>" +
      '<div class="fw-semibold">' +
      esc(
        (row && row.collect_price_display != null && row.collect_price_display !== ""
          ? row.collect_price_display
          : (row && row.price_display) || "—")
      ) +
      "</div>" +
      ((row && row.collect_price_cny != null && row.collect_price_cny !== "")
        ? '<div class="small text-danger">¥' + esc(formatFinalPriceCny(row.collect_price_cny)) + "</div>"
        : '<div class="small text-muted">—</div>') +
      "</td>" +
      "<td>" +
      (catalogHref
        ? '<a href="' +
          esc(catalogHref) +
          '" target="_blank" rel="noopener noreferrer">查看</a>'
        : "—") +
      "</td>" +
      "</tr>"
    );
  }

  function renderCollectingBody() {
    var table = document.getElementById("wb-collecting-table");
    if (!table) return;
    var thead = table.querySelector("thead");
    var tbody = table.querySelector("tbody");
    if (!thead || !tbody) return;
    var colspan = 8;
    thead.innerHTML =
      "<tr>" +
      '<th class="bs-checkbox text-center" style="width:40px">' +
      '<label class="mb-0"><input type="checkbox" id="wb-collecting-bt-select-all" /><span></span></label>' +
      "</th>" +
      '<th class="text-start">' +
      '<div class="th-inner d-flex align-items-center flex-wrap gap-2">' +
      "<span>商品信息</span>" +
      '<button type="button" class="btn btn-sm btn-outline-secondary" id="wb-collecting-merge-imt-btn" ' +
      'title="本页已加载数据；按相同上家 imt 折叠重复行，不请求服务器">' +
      "合并同类SKU</button>" +
      "</div></th>" +
      '<th class="text-nowrap">来源</th>' +
      '<th class="text-nowrap">采集时间</th>' +
      '<th class="text-nowrap">类目</th>' +
      '<th class="text-nowrap">状态</th>' +
      '<th class="text-nowrap">采集价格</th>' +
      '<th class="text-nowrap">商品链接</th>' +
      "</tr>";

    if (state.collectingLoading) {
      tbody.innerHTML =
        '<tr><td colspan="' + colspan + '" class="p-0">' +
        '<div class="wb-state wb-state--loading">' +
        '<div class="wb-state__icon" aria-hidden="true"></div>' +
        '<div class="wb-state__title">正在加载数据</div>' +
        '</div></td></tr>';
      syncCollectingMergeBtn();
      syncCollectingMasterCheckbox();
      return;
    }
    if (state.collectingError) {
      tbody.innerHTML =
        '<tr><td colspan="' + colspan + '" class="p-0">' +
        '<div class="wb-state wb-state--error">' +
        '<div class="wb-state__icon" aria-hidden="true">!</div>' +
        '<div class="wb-state__title">加载失败</div>' +
        '<div class="wb-state__desc">' +
        esc(state.collectingError) +
        '</div></div></td></tr>';
      syncCollectingMergeBtn();
      syncCollectingMasterCheckbox();
      return;
    }
    if (!state.collectingItems.length) {
      tbody.innerHTML =
        '<tr><td colspan="' + colspan + '" class="p-0">' +
        '<div class="wb-state wb-state--empty">' +
        '<div class="wb-state__icon" aria-hidden="true">○</div>' +
        '<div class="wb-state__title">暂无数据</div>' +
        '<div class="wb-state__desc">先在选品市场或其他入口加入采集箱，再来这里继续处理</div>' +
        '</div></td></tr>';
      syncCollectingMergeBtn();
      syncCollectingMasterCheckbox();
      return;
    }
    var cDisp = collectedItemsForDisplay(state.collectingItems, state.collectingFrontendMergeImt);
    tbody.innerHTML = cDisp
      .map(function (pack) {
        return collectingDraftRowTrHtml(pack.it, pack.mergeExtra);
      })
      .join("");
    syncCollectingMergeBtn();
    syncCollectingMasterCheckbox();
  }

  function updateCollectingPaginationInfo() {
    updateGlobalPaginationChrome();
  }

  function loadCollectingFromApi() {
    state.collectingLoading = true;
    state.collectingError = null;
    renderCollectingBody();
    updateCollectingPaginationInfo();
    var draftUrl =
      "/api/collected-products?view=draft&omit_total=1&page=" +
      encodeURIComponent(String(state.collectingPage)) +
      "&page_size=" +
      encodeURIComponent(String(state.collectingPageSize));
    if (wbCollectedCat) draftUrl = wbCollectedCat.appendSubjectIdsToUrl(draftUrl);
    authFetch(draftUrl, {})
      .then(function (r) {
        if (r.status === 401) {
          state.collectingLoading = false;
          redirectToLogin();
          return Promise.reject(new Error("401"));
        }
        if (!r.ok) throw new Error("HTTP " + r.status);
        return r.json();
      })
      .then(function (data) {
        state.collectingLoading = false;
        if (!data || !data.ok) {
          state.collectingError = (data && data.error) || "接口返回失败";
          state.collectingItems = [];
          state.collectingTotal = 0;
        } else {
          state.collectingItems = Array.isArray(data.items) ? data.items : [];
          if (typeof data.total === "number") {
            state.collectingTotal = data.total;
            var ctp = Math.max(1, Math.ceil(state.collectingTotal / state.collectingPageSize));
            if (state.collectingPage > ctp) state.collectingPage = ctp;
          } else {
            state.collectingTotal = null;
          }
          state.collectingError = null;
        }
        renderCollectingBody();
        updateCollectingPaginationInfo();
      })
      .catch(function (e) {
        state.collectingLoading = false;
        if (e && e.message === "401") return;
        state.collectingError = e.message || String(e);
        state.collectingItems = [];
        state.collectingTotal = 0;
        renderCollectingBody();
        updateCollectingPaginationInfo();
      });
  }

  function updatePaginationInfo() {
    updateGlobalPaginationChrome();
  }

  function syncBatchButtons() {
    var tbody = document.getElementById("wb-unclaimed-tbody");
    if (!tbody) return;
    var effN = getSelectedUnclaimedNmIds().length;
    var disabled = effN === 0;
    document.querySelectorAll("#wb-unclaimed-content .action-btn").forEach(function (btn) {
      if (btn.classList.contains("template-btn")) return;
      btn.disabled = disabled;
      btn.classList.toggle("disabled", disabled);
    });
  }

  function getUnclaimedTbody() {
    return document.getElementById("wb-unclaimed-tbody");
  }

  function syncMasterCheckbox() {
    var master = document.getElementById("wb-bt-select-all");
    var tbody = getUnclaimedTbody();
    if (!master || !tbody) return;
    var boxes = tbody.querySelectorAll('input[name="btSelectItem"]');
    var c = 0;
    boxes.forEach(function (b) {
      if (b.checked) c++;
    });
    master.checked = boxes.length > 0 && c === boxes.length;
    master.indeterminate = c > 0 && c < boxes.length;
    syncBatchButtons();
  }

  function bindSelectAllOnce() {
    var table = document.getElementById("wb-unclaimed-table");
    var master = document.getElementById("wb-bt-select-all");
    if (!table || !master || table.dataset.selectBound === "1") return;
    table.dataset.selectBound = "1";

    function applyUnclaimedMasterToRows() {
      var tbody = getUnclaimedTbody();
      if (!tbody) return;
      var checked = master.checked;
      tbody.querySelectorAll('input[name="btSelectItem"]').forEach(function (b) {
        b.checked = checked;
      });
      syncBatchButtons();
    }

    master.addEventListener("change", applyUnclaimedMasterToRows);
    master.addEventListener("input", applyUnclaimedMasterToRows);
    master.addEventListener("click", function () {
      window.setTimeout(applyUnclaimedMasterToRows, 0);
    });

    table.addEventListener("change", function (e) {
      if (e.target && e.target.name === "btSelectItem") syncMasterCheckbox();
    });
  }

  function afterTableRefresh() {
    var master = document.getElementById("wb-bt-select-all");
    if (master) {
      master.checked = false;
      master.indeterminate = false;
    }
    renderUnclaimedBody();
    syncMasterCheckbox();
    updatePaginationInfo();
  }

  function loadUnclaimedFromApi() {
    if (wbUnclaimedListAbort) {
      try {
        wbUnclaimedListAbort.abort();
      } catch (e) {}
      wbUnclaimedListAbort = null;
    }
    var ac = typeof AbortController !== "undefined" ? new AbortController() : null;
    wbUnclaimedListAbort = ac;
    var signal = ac ? ac.signal : undefined;

    state.loading = true;
    state.error = null;
    renderUnclaimedBody();
    updateGlobalPaginationChrome();

    var url =
      "/api/collected-products?view=edited&omit_total=1&page=" +
      encodeURIComponent(String(state.page)) +
      "&page_size=" +
      encodeURIComponent(String(state.pageSize));
    var exSid = globalSellerSid();
    if (exSid) {
      url += "&exclude_published_seller_sid=" + encodeURIComponent(String(exSid));
    }
    if (wbCollectedCat) url = wbCollectedCat.appendSubjectIdsToUrl(url);

    var opts = signal ? { signal: signal } : {};
    authFetch(url, opts)
      .then(function (r) {
        if (r.status === 401) {
          state.loading = false;
          redirectToLogin();
          return Promise.reject(new Error("401"));
        }
        if (!r.ok) throw new Error("HTTP " + r.status);
        return r.json();
      })
      .then(function (data) {
        if (ac && wbUnclaimedListAbort !== ac) return;
        state.loading = false;
        if (!data.ok) {
          state.error = data.error || "接口返回失败";
          state.items = [];
          state.total = 0;
        } else {
          state.items = Array.isArray(data.items) ? data.items : [];
          state.error = null;
          if (typeof data.total === "number") {
            state.total = data.total;
            var utp = Math.max(1, Math.ceil(state.total / state.pageSize));
            if (state.page > utp) state.page = utp;
          } else {
            state.total = null;
          }
        }
        afterTableRefresh();
      })
      .catch(function (e) {
        if (ac && wbUnclaimedListAbort !== ac) return;
        state.loading = false;
        if (e && e.name === "AbortError") return;
        if (e && e.message === "401") return;
        state.error = e.message || String(e);
        state.items = [];
        state.total = 0;
        afterTableRefresh();
      });
  }

  function bindStatusRadios() {
    document.querySelectorAll('input[name="wb-collect-status"]').forEach(function (radio) {
      radio.addEventListener("change", function () {
        if (!radio.checked) return;
        var active = normalizeStatusRadios(radio.value);
        persistCollectActiveTab(active);
        syncStatusButtonsVisual(active);
        var id = PANEL_MAP[active];
        Object.keys(PANEL_MAP).forEach(function (k) {
          var panel = document.getElementById(PANEL_MAP[k]);
          if (panel) panel.classList.toggle("d-none", PANEL_MAP[k] !== id);
        });
        if (active === "0") {
          wbCollectedAwaitShopSidForEdited = false;
          fetchTabCounts();
          loadUnclaimedFromApi();
        }
        if (active === "4") {
          fetchTabCounts();
          loadCollectingFromApi();
        }
        if (active === "5") {
          loadExcelTasksPlaceholder();
        }
        if (active === "9") {
          activateCollectWbTab();
        } else {
          deactivateCollectWbTab();
        }
        syncExcelTaskBatchDeleteButton();
        syncGlobalPageSizeBar();
      });
    });
  }

  function bindPagination() {
    document.querySelectorAll(".wb-global-page-size-opt").forEach(function (link) {
      if (link.dataset.bound === "1") return;
      link.dataset.bound = "1";
      link.addEventListener("click", function (e) {
        e.preventDefault();
        var sz = parseInt(link.getAttribute("data-size"), 10);
        if (isNaN(sz)) return;
        sz = Math.max(1, Math.min(100, sz));
        state.collectingPageSize = sz;
        state.pageSize = sz;
        state.collectingPage = 1;
        state.page = 1;
        var lbl = document.getElementById("wb-global-page-size-label");
        if (lbl) lbl.textContent = String(sz);
        document.querySelectorAll(".dropdown-menu.show").forEach(function (m) {
          m.classList.remove("show");
        });
        var t = getActiveTabValue();
        if (t === "0") loadUnclaimedFromApi();
        else if (t === "4") loadCollectingFromApi();
      });
    });
  }

  function bindUnclaimedActionsOnce() {
    var box = document.getElementById("wb-unclaimed-content");
    if (!box || box.dataset.actionsBound === "1") return;
    box.dataset.actionsBound = "1";

    box.addEventListener("click", function (e) {
      var mergeUn = e.target.closest("#wb-unclaimed-merge-imt-btn");
      if (mergeUn) {
        e.preventDefault();
        state.unclaimedFrontendMergeImt = !state.unclaimedFrontendMergeImt;
        syncUnclaimedMergeBtn();
        renderUnclaimedBody();
        updateGlobalPaginationChrome();
        return;
      }
      var batchEdit = e.target.closest("button[data-type='edited-batch-edit']");
      if (batchEdit) {
        e.preventDefault();
        openBatchPriceStockModalForNmIds(getSelectedUnclaimedNmIds(), "edited");
        return;
      }
      var batchDel = e.target.closest("button[data-type='batch-delete']");
      if (batchDel) {
        e.preventDefault();
        var idsDel = getSelectedUnclaimedNmIds();
        if (!idsDel.length) {
          alert("请先勾选要删除的商品");
          return;
        }
        if (
          !confirm(
            "确定批量删除已勾选商品？\n仅删除当前账号采集箱中的对应关系，不会删除选品市场总表。"
          )
        ) {
          return;
        }
        deleteClaimedBatch(idsDel);
        return;
      }
      var delBtn = e.target.closest("button.wb-claimed-row-delete");
      if (delBtn) {
        e.preventDefault();
        var nmd = delBtn.getAttribute("data-nm-id");
        if (!nmd) return;
        if (
          !confirm(
            "确定从采集箱删除 nm_id=" +
              nmd +
              "？\n本地数据库中的该条采集记录将被永久删除（不影响 WB 卖家后台已有商品）。"
          )
        )
          return;
        deleteClaimedOne(nmd);
        return;
      }
      var btn = e.target.closest("button.wb-btn-publish");
      if (btn) {
        e.preventDefault();
        var nm = btn.getAttribute("data-nm-id");
        if (!nm) return;
        publishOne(nm);
        return;
      }
      var del = e.target.closest("a.del-product");
      if (del) {
        e.preventDefault();
        alert("删除功能尚未接入，请直接在数据库中维护。");
      }
    });

    box.addEventListener("focusout", function (e) {
      var inp = e.target;
      if (!inp || !inp.classList || !inp.classList.contains("wb-final-price-cny-input")) return;
      var nmd = inp.getAttribute("data-nm-id");
      if (!nmd) return;
      var raw = String(inp.value || "").trim();
      if (raw === "") {
        inp.value = inp.getAttribute("data-initial-cny") || "";
        return;
      }
      var cny = Number(raw);
      if (!isFinite(cny) || cny <= 0) {
        window.alert("最终价格须为大于 0 的人民币金额");
        inp.value = inp.getAttribute("data-initial-cny") || "";
        return;
      }
      var cnyNorm = formatFinalPriceCny(cny);
      if (!cnyNorm) {
        window.alert("最终价格金额无效");
        inp.value = inp.getAttribute("data-initial-cny") || "";
        return;
      }
      var prev = inp.getAttribute("data-initial-cny") || "";
      if (cnyNorm === prev) return;
      inp.disabled = true;
      postJson("/api/collected-products/publish-price", {
        nm_id: parseInt(nmd, 10),
        price_cny: cny,
      })
        .then(function (res) {
          inp.disabled = false;
          if (!res.ok || !res.data || !res.data.ok) {
            var err = (res.data && res.data.error) || "保存失败";
            window.alert(err);
            inp.value = inp.getAttribute("data-initial-cny") || "";
            return;
          }
          inp.setAttribute("data-initial-cny", cnyNorm);
          inp.value = cnyNorm;
          var j;
          for (j = 0; j < state.items.length; j++) {
            if (String(state.items[j].nm_id) === String(nmd)) {
              state.items[j].publish_price_cny = cnyNorm;
              break;
            }
          }
        })
        .catch(function (err) {
          inp.disabled = false;
          if (err && err.message === "401") return;
          window.alert(err.message || String(err));
          inp.value = inp.getAttribute("data-initial-cny") || "";
        });
    });
  }

  function bindCollectingBatchOnce() {
    var box = document.getElementById("wb-collecting-content");
    if (!box || box.dataset.collectPspBound === "1") return;
    box.dataset.collectPspBound = "1";
    box.addEventListener("click", function (e) {
      var mergeCol = e.target.closest("#wb-collecting-merge-imt-btn");
      if (mergeCol) {
        e.preventDefault();
        state.collectingFrontendMergeImt = !state.collectingFrontendMergeImt;
        syncCollectingMergeBtn();
        renderCollectingBody();
        updateGlobalPaginationChrome();
        return;
      }
      var batchDraftEdit = e.target.closest("button[data-type='batch-draft-edit']");
      if (batchDraftEdit) {
        e.preventDefault();
        openBatchPriceStockModalForNmIds(getSelectedCollectingNmIds(), "draft");
        return;
      }
      var batchDel = e.target.closest("button[data-type='batch-delete-draft']");
      if (batchDel) {
        e.preventDefault();
        var idsDel = getSelectedCollectingNmIds();
        if (!idsDel.length) {
          alert("请先勾选要删除的商品");
          return;
        }
        if (
          !confirm(
            "确定批量删除已勾选草稿商品？\n仅删除当前账号采集箱中的对应关系，不会删除选品市场总表。"
          )
        ) {
          return;
        }
        postJson("/api/collected-products/delete", { nm_ids: idsDel })
          .then(function (res) {
            if (!res.data || !res.data.ok) {
              alert((res.data && res.data.error) || "批量删除失败");
              return;
            }
            alert(res.data.message || ("已删除 " + idsDel.length + " 条"));
            fetchTabCounts();
            loadCollectingFromApi();
          })
          .catch(function (err) {
            if (err && err.message === "401") return;
            alert(err.message || String(err));
          });
        return;
      }
      var clearAll = e.target.closest("button[data-type='clear-all-draft-collection']");
      if (clearAll) {
        e.preventDefault();
        var hintTotalKnown = typeof state.collectingTotal === "number";
        var hintTotal = hintTotalKnown ? Number(state.collectingTotal || 0) : 0;
        var extraHint = "";
        if (hintTotalKnown && hintTotal > 0) {
          extraHint =
            "当前列表统计约 " +
            hintTotal +
            " 条（与库中待删条数可能略有出入）。\n\n";
        } else if (!hintTotalKnown) {
          extraHint = "当前列表未加载精确总数，仍以全量符合条件记录为准。\n\n";
        }
        var hint =
          "将一次性删除您账号下与「我的采集」列表条件相同的所有记录（未保存过编辑、且非发布失败），不限于当前页。\n" +
          "不会删除选品市场总表。\n" +
          "此操作不可恢复。\n\n" +
          extraHint +
          "确定要清除吗？";
        if (!confirm(hint)) return;
        postJson("/api/collected-products/clear-draft-collection", {})
          .then(function (res) {
            if (!res.data || !res.data.ok) {
              alert((res.data && res.data.error) || "清除失败");
              return;
            }
            alert(res.data.message || ("已清除 " + (res.data.deleted != null ? res.data.deleted : "?") + " 条"));
            fetchTabCounts();
            loadCollectingFromApi();
          })
          .catch(function (err) {
            if (err && err.message === "401") return;
            alert(err.message || String(err));
          });
        return;
      }
    });
    var table = document.getElementById("wb-collecting-table");
    if (table && table.dataset.collectCheckBound !== "1") {
      table.dataset.collectCheckBound = "1";
      table.addEventListener("change", function (e) {
        var t = e.target;
        if (t && t.classList && t.classList.contains("wb-collecting-row-check")) {
          syncCollectingMasterCheckbox();
        }
        if (t && t.id === "wb-collecting-bt-select-all") {
          var tbody = table.querySelector("tbody");
          if (!tbody) return;
          var on = t.checked;
          Array.prototype.forEach.call(
            tbody.querySelectorAll("input.wb-collecting-row-check"),
            function (inp) {
              inp.checked = on;
            }
          );
          syncCollectingMasterCheckbox();
        }
      });
    }
  }

  function ensureWbGlobalShopReadyHookForEdited() {
    if (document.documentElement.dataset.wbCollectedShopReadyHook === "1") return;
    document.documentElement.dataset.wbCollectedShopReadyHook = "1";
    document.addEventListener("wb-global-shop-ready", function () {
      try {
        if (getActiveTabValue() !== "0") return;
        if (!wbCollectedAwaitShopSidForEdited) return;
        wbCollectedAwaitShopSidForEdited = false;
        loadUnclaimedFromApi();
      } catch (e) {}
    });
  }

  function init() {
    loadExcelPublishQueueFromStorage();
    ensureWbGlobalShopReadyHookForEdited();
    if (typeof WbSmCategoryFilter !== "undefined") {
      wbCollectedCat = WbSmCategoryFilter.mount({
        authFetch: authFetch,
        redirectToLogin: redirectToLogin,
        onApply: refreshActiveListAfterCategory,
      });
      wbCollectedCat.bind();
    }
    normalizeStatusRadios(readStoredCollectTab());
    var activeInit = getActiveTabValue();
    syncStatusButtonsVisual(activeInit);
    var panelIdInit = PANEL_MAP[activeInit];
    Object.keys(PANEL_MAP).forEach(function (k) {
      var panel = document.getElementById(PANEL_MAP[k]);
      if (panel) panel.classList.toggle("d-none", PANEL_MAP[k] !== panelIdInit);
    });
    syncExcelTaskBatchDeleteButton();
    if (activeInit !== "0") {
      loadActiveTabListFromApi();
    } else {
      var shopHidInit = document.getElementById("wb-global-shop-sid");
      if (!shopHidInit) {
        wbCollectedAwaitShopSidForEdited = true;
      } else {
        wbCollectedAwaitShopSidForEdited = !globalSellerSid();
        if (!wbCollectedAwaitShopSidForEdited) {
          loadUnclaimedFromApi();
        }
        if (
          wbCollectedAwaitShopSidForEdited &&
          typeof window !== "undefined" &&
          window.__wbGlobalShopReady &&
          globalSellerSid()
        ) {
          wbCollectedAwaitShopSidForEdited = false;
          loadUnclaimedFromApi();
        }
      }
    }
    syncGlobalPageSizeBar();
    bindStatusRadios();
    bindSelectAllOnce();
    bindCollectingBatchOnce();
    bindBatchPspBrandModalOnce();
    bindPagination();
    syncGlobalPageSizeBar();
    bindUnclaimedActionsOnce();
    bindExcelTasksActionsOnce();
    fetchTabCounts();
    loadBoundShops(false);

    var publishWhSel = document.getElementById("wb-publish-preset-wh");
    var publishWhBtn = document.getElementById("wb-publish-preset-wh-btn");
    var publishWhMenu = document.getElementById("wb-publish-preset-wh-menu");
    if (typeof WbSimpleSelect !== "undefined") WbSimpleSelect.bindSimpleSelect(publishWhBtn, publishWhMenu);
    var publishWhSyncBtn = document.getElementById("wb-publish-preset-wh-sync");
    if (publishWhSel && publishWhSel.dataset.syncBound !== "1") {
      publishWhSel.dataset.syncBound = "1";
      var doSyncFromWhSelect = function () {
        var sid = globalSellerSid();
        publishPresetErr("正在同步店铺仓库信息…");
        publishWhSel.disabled = true;
        if (publishWhBtn) publishWhBtn.disabled = true;
        syncWarehousesForPublishShop(sid)
          .then(function (r) {
            if (!r.ok) {
              publishPresetErr(r.error || "同步失败");
              loadPublishPresetWarehouses(sid);
              return;
            }
            publishPresetErr("仓库同步成功，已刷新列表。");
            loadPublishPresetWarehouses(sid);
          })
          .catch(function (e) {
            if (e && e.message === "401") return;
            publishPresetErr((e && e.message) || "同步失败");
            loadPublishPresetWarehouses(sid);
          });
      };
      if (publishWhSyncBtn && publishWhSyncBtn.dataset.bound !== "1") {
        publishWhSyncBtn.dataset.bound = "1";
        publishWhSyncBtn.addEventListener("click", function (e) {
          e.preventDefault();
          doSyncFromWhSelect();
        });
      }
      if (publishWhMenu && publishWhMenu.dataset.bound !== "1") {
        publishWhMenu.dataset.bound = "1";
        publishWhMenu.addEventListener("click", function (e) {
          var it = e.target && e.target.closest ? e.target.closest("button.wb-simple-option[data-value]") : null;
          if (!it) return;
          e.preventDefault();
          if (publishWhSel.disabled) return;
          var v = String(it.getAttribute("data-value") || "").trim();
          var lb = String(it.getAttribute("data-label") || "").trim() || "请选择卖家仓库";
          publishWhSel.value = v;
          publishWhSel.setAttribute("data-label", lb);
          if (publishWhBtn) publishWhBtn.textContent = lb;
          if (publishWhMenu) publishWhMenu.classList.add("d-none");
        });
      }
    }

    document.addEventListener("change", function (ev) {
      if (!ev.target || ev.target.id !== "wb-global-shop-sid") return;
      syncPublishPresetShopFromGlobal();
      state.page = 1;
      state.collectingPage = 1;
      var t = getActiveTabValue();
      if (t === "0") {
        wbCollectedAwaitShopSidForEdited = false;
        loadUnclaimedFromApi();
      } else if (t === "4") loadCollectingFromApi();
      else if (t === "5") loadExcelTasksPlaceholder();
      fetchTabCounts();
    });

    var r = document.getElementById("wb-refresh-unclaimed");
    if (r) {
      r.addEventListener("click", function () {
        loadBoundShops(false);
        loadUnclaimedFromApi();
        fetchTabCounts();
      });
    }

    var rCollect = document.querySelector("#wb-collecting-content .refresh-btn");
    if (rCollect) {
      rCollect.addEventListener("click", function () {
        state.collectingPage = 1;
        loadBoundShops(false);
        loadCollectingFromApi();
        fetchTabCounts();
      });
    }
    var gPrev = document.getElementById("wb-global-prev");
    if (gPrev && gPrev.dataset.bound !== "1") {
      gPrev.dataset.bound = "1";
      gPrev.addEventListener("click", function () {
        var t = getActiveTabValue();
        if (t === "4") {
          if (state.collectingPage <= 1) return;
          state.collectingPage -= 1;
          loadCollectingFromApi();
        } else if (t === "0") {
          if (state.page <= 1) return;
          state.page -= 1;
          loadUnclaimedFromApi();
        }
      });
    }
    var gNext = document.getElementById("wb-global-next");
    if (gNext && gNext.dataset.bound !== "1") {
      gNext.dataset.bound = "1";
      gNext.addEventListener("click", function () {
        var t = getActiveTabValue();
        if (t === "4") {
          if (typeof state.collectingTotal === "number") {
            var cTp = Math.max(1, Math.ceil(state.collectingTotal / state.collectingPageSize));
            if (state.collectingPage >= cTp) return;
          } else if (state.collectingItems.length < state.collectingPageSize) {
            return;
          }
          state.collectingPage += 1;
          loadCollectingFromApi();
        } else if (t === "0") {
          if (typeof state.total === "number") {
            var uTp = Math.max(1, Math.ceil(state.total / state.pageSize));
            if (state.page >= uTp) return;
          } else if (state.items.length < state.pageSize) {
            return;
          }
          state.page += 1;
          loadUnclaimedFromApi();
        }
      });
    }

    var batchPspConfirm = document.getElementById("wb-batch-psp-confirm");
    if (batchPspConfirm) {
      batchPspConfirm.addEventListener("click", function () {
        submitBatchPriceStock();
      });
    }
    var batchPspEnqueueExcel = document.getElementById("wb-batch-psp-enqueue-excel");
    if (batchPspEnqueueExcel) {
      batchPspEnqueueExcel.addEventListener("click", function () {
        submitBatchPriceStockEnqueueExcel();
      });
    }
    var batchPspExportBulkXlsx = document.getElementById("wb-batch-psp-export-bulk-xlsx");
    if (batchPspExportBulkXlsx) {
      batchPspExportBulkXlsx.addEventListener("click", function () {
        exportBulkXlsxFromBatchModal();
      });
    }

    var publishPresetConfirm = document.getElementById("wb-publish-preset-confirm");
    if (publishPresetConfirm) {
      publishPresetConfirm.addEventListener("click", function () {
        confirmPublishPreset();
      });
    }

    var doStockCk = document.getElementById("wb-batch-psp-do-stock");
    if (doStockCk) {
      doStockCk.addEventListener("change", function () {
        var on = doStockCk.checked;
        setBatchStockControlsEnabled(on);
        batchPriceStockModalErr("");
        if (on) loadBatchModalWarehouses();
        else {
          var sel = document.getElementById("wb-batch-psp-wh");
          if (sel) {
            sel.innerHTML = '<option value="">请先勾选上方「保存计划库存」</option>';
            sel.disabled = true;
          }
        }
      });
    }
    // 价格模式改为“百分比 + 固定加减”双输入，可组合使用；无需监听旧的 radio

    if (document.body.dataset.wbModalDismissBound !== "1") {
      document.body.dataset.wbModalDismissBound = "1";
      document.body.addEventListener(
        "click",
        function (ev) {
          var btn = ev.target && ev.target.closest && ev.target.closest('[data-bs-dismiss="modal"]');
          if (!btn) return;
          var modal = btn.closest(".modal");
          if (!modal) return;
          if (typeof bootstrap !== "undefined" && bootstrap.Modal) {
            return;
          }
          ev.preventDefault();
          wbModalCloseNative(modal);
        },
        true
      );
    }

    if (document.body.dataset.wbDropdownShimBound !== "1") {
      document.body.dataset.wbDropdownShimBound = "1";
      document.body.addEventListener(
        "click",
        function (ev) {
          if (typeof bootstrap !== "undefined" && bootstrap.Dropdown) {
            return;
          }
          var toggle =
            ev.target && ev.target.closest && ev.target.closest('[data-bs-toggle="dropdown"]');
          if (!toggle) {
            document.querySelectorAll(".dropdown-menu.show").forEach(function (m) {
              m.classList.remove("show");
            });
            return;
          }
          ev.preventDefault();
          var parent = toggle.parentElement;
          if (!parent) return;
          var menu = parent.querySelector(".dropdown-menu");
          if (!menu) return;
          var wasOpen = menu.classList.contains("show");
          document.querySelectorAll(".dropdown-menu.show").forEach(function (m) {
            m.classList.remove("show");
          });
          if (!wasOpen) {
            menu.classList.add("show");
          }
        },
        true
      );
    }
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
