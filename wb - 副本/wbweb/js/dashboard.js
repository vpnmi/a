/**
 * 数据看板（dashboard.html）
 * 数据来源：本地 MySQL（由后台 scheduler 按 4 定点拉取；用户手动刷新插队）。
 *   - 打开页面 → POST /api/dashboard/register（登记活跃店铺；新店触发 90 天回填）
 *   - 查询 → GET /api/dashboard/summary + /api/dashboard/orders + /api/dashboard/sales + /api/dashboard/stocks
 *   - 手动刷新 → POST /api/dashboard/refresh（入 P1 任务），轮询 /api/dashboard/sync-status 到完成
 */
(function () {
  "use strict";

  var state = {
    summary: null,
    orders: null,
    sales: null,
    stocks: null,
    syncLog: null,           // { endpoint: { last_success_at, last_error, ... } }
    overallLastSuccess: null,
    pendingTasks: 0,
    compareOn: true,
    lastSid: "",
    lastRange: { start: "", end: "" },
    registeredSids: {},      // sid -> true
    manualRefreshPolling: false,
    globalStats: null,       // { active_shops, pending_tasks, running_tasks, unavailable_shops, failed_recent }
  };

  var chartTrend = null;
  var chartFunnel = null;
  var chartTop = null;
  var chartPie = null;

  function currentSellerSid() {
    return typeof WbGlobalShop !== "undefined" ? WbGlobalShop.getSellerSid() : "";
  }

  function authFetch(url, options) {
    return fetch(url, typeof WbSession !== "undefined" ? WbSession.withAuth(options || {}) : options || {});
  }

  function setStatus(text, isErr) {
    var el = document.getElementById("dash-status");
    if (!el) return;
    el.textContent = text || "";
    el.className = "small " + (isErr ? "text-danger" : "text-muted");
  }

  function ymd(d) {
    var y = d.getFullYear();
    var m = String(d.getMonth() + 1).padStart(2, "0");
    var day = String(d.getDate()).padStart(2, "0");
    return y + "-" + m + "-" + day;
  }

  function parseYmd(s) {
    if (!s) return null;
    var m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(String(s).trim());
    if (!m) return null;
    var d = new Date(Number(m[1]), Number(m[2]) - 1, Number(m[3]));
    return isNaN(d.getTime()) ? null : d;
  }

  function parseIsoLoose(s) {
    if (!s) return null;
    try {
      var v = String(s).replace(" ", "T");
      var d = new Date(v);
      return isNaN(d.getTime()) ? null : d;
    } catch (e) {
      return null;
    }
  }

  function fmtAge(seconds) {
    var s = Number(seconds) || 0;
    if (s < 60) return "刚刚";
    if (s < 3600) return Math.floor(s / 60) + " 分钟前";
    if (s < 86400) return Math.floor(s / 3600) + " 小时前";
    return Math.floor(s / 86400) + " 天前";
  }

  function applyQuickRange(kind) {
    var now = new Date();
    var start, end;
    if (kind === "today") {
      start = end = now;
    } else if (kind === "yesterday") {
      var y = new Date(now.getTime() - 86400000);
      start = end = y;
    } else {
      var days = 30;
      if (kind === "d7") days = 7;
      else if (kind === "d30") days = 30;
      else if (kind === "d90") days = 90;
      start = new Date(now.getTime() - (days - 1) * 86400000);
      end = now;
    }
    document.getElementById("dash-start").value = ymd(start);
    document.getElementById("dash-end").value = ymd(end);
  }

  function initDateRange() {
    if (!document.getElementById("dash-start").value) applyQuickRange("d30");
  }

  function fmtMoney(v) {
    var n = Number(v) || 0;
    return n.toLocaleString(undefined, { maximumFractionDigits: 0 });
  }

  function fmtInt(v) {
    var n = Number(v) || 0;
    return n.toLocaleString(undefined, { maximumFractionDigits: 0 });
  }

  function fmtPct(v) {
    var n = Number(v);
    if (!isFinite(n)) return "—";
    return n.toFixed(2) + "%";
  }

  var KPI_FORMAT = {
    orderSum: fmtMoney,
    buyoutSum: fmtMoney,
    orderCount: fmtInt,
    buyoutCount: fmtInt,
    openCount: fmtInt,
    cartCount: fmtInt,
    addToCartPercent: fmtPct,
    buyoutPercent: fmtPct,
    avgOrderPrice: fmtMoney,
  };

  function renderKpi(kpi, past) {
    Object.keys(KPI_FORMAT).forEach(function (k) {
      var el = document.getElementById("kpi-" + k);
      if (!el) return;
      var cur = kpi ? kpi[k] : null;
      el.textContent = cur == null ? "—" : KPI_FORMAT[k](cur);
      var deltaEl = document.getElementById("kpi-" + k + "-delta");
      if (!deltaEl) return;
      if (!past || past[k] == null || !state.compareOn) {
        deltaEl.textContent = "";
        deltaEl.className = "dash-kpi-delta";
        return;
      }
      var a = Number(cur) || 0;
      var b = Number(past[k]) || 0;
      var diff = a - b;
      var pct = b === 0 ? (a === 0 ? 0 : null) : (diff / b) * 100;
      var arrow = diff > 0 ? "↑" : diff < 0 ? "↓" : "=";
      var cls = diff > 0 ? "up" : diff < 0 ? "down" : "flat";
      var pctStr = pct == null ? "∞" : pct.toFixed(2) + "%";
      deltaEl.textContent = "对比 " + KPI_FORMAT[k](b) + " " + arrow + " " + pctStr;
      deltaEl.className = "dash-kpi-delta " + cls;
    });
  }

  function ensureChart(id, instanceRef) {
    var el = document.getElementById(id);
    if (!el) return null;
    if (instanceRef && !instanceRef.isDisposed()) return instanceRef;
    return window.echarts.init(el);
  }

  function renderFunnel(funnel) {
    chartFunnel = ensureChart("dash-chart-funnel", chartFunnel);
    if (!chartFunnel) return;
    var data = (funnel || []).map(function (it) {
      return { name: it.name, value: Number(it.value) || 0 };
    });
    chartFunnel.setOption({
      tooltip: { trigger: "item", formatter: "{b}: {c}" },
      series: [
        {
          type: "funnel",
          left: "10%",
          top: 10,
          bottom: 10,
          width: "80%",
          minSize: "10%",
          sort: "descending",
          gap: 2,
          label: { show: true, position: "inside", formatter: "{b}\n{c}" },
          labelLine: { show: false },
          itemStyle: { borderColor: "#fff", borderWidth: 1 },
          data: data,
        },
      ],
    });
  }

  function renderTop(topProducts, metric) {
    chartTop = ensureChart("dash-chart-top", chartTop);
    if (!chartTop) return;
    var m = metric || "orderSum";
    var sorted = (topProducts || []).slice().sort(function (a, b) {
      return (Number(b[m]) || 0) - (Number(a[m]) || 0);
    });
    var top = sorted.slice(0, 10);
    var labels = top
      .map(function (p) {
        var name = (p.title || p.brand || ("nm " + p.nmId)) + "";
        if (name.length > 20) name = name.slice(0, 18) + "…";
        return name + (p.nmId ? " (" + p.nmId + ")" : "");
      })
      .reverse();
    var values = top
      .map(function (p) {
        return Number(p[m]) || 0;
      })
      .reverse();
    var isPct = m === "buyoutPercent" || m === "addToCartPercent";
    chartTop.setOption({
      tooltip: {
        trigger: "axis",
        axisPointer: { type: "shadow" },
        formatter: function (params) {
          if (!params || !params.length) return "";
          var p = params[0];
          return p.name + "<br/>" + p.marker + p.seriesName + "：" + (isPct ? p.value.toFixed(2) + "%" : fmtMoney(p.value));
        },
      },
      grid: { left: 8, right: 20, top: 10, bottom: 20, containLabel: true },
      xAxis: {
        type: "value",
        axisLabel: {
          formatter: function (v) {
            return isPct ? v + "%" : fmtMoney(v);
          },
        },
      },
      yAxis: {
        type: "category",
        data: labels,
        axisLabel: { width: 180, overflow: "truncate" },
      },
      series: [
        {
          name: document.getElementById("dash-top-metric-btn").textContent.trim() || "指标",
          type: "bar",
          data: values,
          itemStyle: { color: "#4f8dfd" },
          label: {
            show: true,
            position: "right",
            formatter: function (p) {
              return isPct ? (Number(p.value) || 0).toFixed(2) + "%" : fmtMoney(p.value);
            },
          },
        },
      ],
    });
  }

  function groupDailyFromOrders(orders, selectedStart, selectedEnd) {
    var buckets = {};
    var allDates = enumerateDates(selectedStart, selectedEnd);
    allDates.forEach(function (d) {
      buckets[d] = { orderCount: 0, orderSum: 0 };
    });
    (orders || []).forEach(function (o) {
      if (!o || !o.date) return;
      var day = String(o.date).slice(0, 10);
      if (!buckets[day]) return;
      if (!o.isCancel) {
        buckets[day].orderCount += 1;
        buckets[day].orderSum += Number(o.priceWithDisc || o.finishedPrice || o.totalPrice || 0);
      }
    });
    return { dates: allDates, buckets: buckets };
  }

  function mergeDailyFromSales(dailyMap, sales) {
    Object.keys(dailyMap.buckets).forEach(function (d) {
      dailyMap.buckets[d].buyoutCount = 0;
      dailyMap.buckets[d].buyoutSum = 0;
    });
    (sales || []).forEach(function (s) {
      if (!s || !s.date) return;
      var day = String(s.date).slice(0, 10);
      if (!dailyMap.buckets[day]) return;
      if (s.isReturn) return;
      dailyMap.buckets[day].buyoutCount += 1;
      dailyMap.buckets[day].buyoutSum += Number(s.forPay || s.priceWithDisc || 0);
    });
  }

  function enumerateDates(startStr, endStr) {
    var s = parseYmd(startStr);
    var e = parseYmd(endStr);
    if (!s || !e) return [];
    var out = [];
    var cur = new Date(s.getTime());
    while (cur.getTime() <= e.getTime()) {
      out.push(ymd(cur));
      cur = new Date(cur.getTime() + 86400000);
    }
    return out.slice(0, 180);
  }

  function renderTrend(metric) {
    chartTrend = ensureChart("dash-chart-trend", chartTrend);
    if (!chartTrend) return;
    var start = document.getElementById("dash-start").value;
    var end = document.getElementById("dash-end").value;
    if (!state.orders && !state.sales) {
      chartTrend.clear();
      chartTrend.setOption({
        title: {
          text: "暂无趋势数据（尚未完成同步）",
          left: "center",
          top: "center",
          textStyle: { color: "#9ca3af", fontSize: 13, fontWeight: "normal" },
        },
      });
      return;
    }
    var daily = groupDailyFromOrders(state.orders || [], start, end);
    mergeDailyFromSales(daily, state.sales || []);
    var m = metric || "orderCount";
    var values = daily.dates.map(function (d) {
      return Number((daily.buckets[d] || {})[m]) || 0;
    });
    var isMoney = m === "orderSum" || m === "buyoutSum";
    chartTrend.setOption({
      tooltip: { trigger: "axis" },
      grid: { left: 8, right: 16, top: 20, bottom: 24, containLabel: true },
      xAxis: { type: "category", data: daily.dates, boundaryGap: false },
      yAxis: {
        type: "value",
        axisLabel: {
          formatter: function (v) {
            return isMoney ? fmtMoney(v) : v;
          },
        },
      },
      series: [
        {
          name: document.getElementById("dash-trend-metric-btn").textContent.trim() || "值",
          type: "line",
          smooth: true,
          data: values,
          areaStyle: { opacity: 0.15 },
          itemStyle: { color: "#4f8dfd" },
          lineStyle: { color: "#4f8dfd" },
        },
      ],
    });
  }

  function renderPie(kind) {
    chartPie = ensureChart("dash-chart-pie", chartPie);
    if (!chartPie) return;
    var data = [];
    var title = "";
    if (kind === "by_subject") {
      data = (state.summary && state.summary.by_subject) || [];
      title = "类目销售占比";
    } else if (kind === "by_brand") {
      data = (state.summary && state.summary.by_brand) || [];
      title = "品牌销售占比";
    } else if (kind === "by_warehouse") {
      data = aggregateStocksByWarehouse(state.stocks || []);
      title = "各仓库库存占比";
    } else if (kind === "by_region") {
      data = aggregateOrdersByRegion(state.orders || []);
      title = "各区域订单占比";
    }
    if (!data.length) {
      chartPie.clear();
      chartPie.setOption({
        title: {
          text: "暂无 " + title + " 数据",
          left: "center",
          top: "center",
          textStyle: { color: "#9ca3af", fontSize: 13, fontWeight: "normal" },
        },
      });
      return;
    }
    chartPie.setOption({
      tooltip: { trigger: "item", formatter: "{b}: {c} ({d}%)" },
      legend: { type: "scroll", bottom: 0 },
      series: [
        {
          name: title,
          type: "pie",
          radius: ["35%", "65%"],
          avoidLabelOverlap: true,
          label: { formatter: "{b}\n{d}%", fontSize: 11 },
          labelLine: { length: 8, length2: 8 },
          data: data,
        },
      ],
    });
  }

  function aggregateStocksByWarehouse(stocks) {
    var map = {};
    stocks.forEach(function (s) {
      if (!s) return;
      var k = (s.warehouseName || "(未知仓库)").trim();
      var qty = Number(s.quantity) || 0;
      if (qty <= 0) return;
      map[k] = (map[k] || 0) + qty;
    });
    return Object.keys(map)
      .map(function (k) {
        return { name: k, value: map[k] };
      })
      .sort(function (a, b) {
        return b.value - a.value;
      })
      .slice(0, 15);
  }

  function aggregateOrdersByRegion(orders) {
    var map = {};
    orders.forEach(function (o) {
      if (!o || o.isCancel) return;
      var k = (o.oblastOkrugName || o.regionName || o.countryName || "(未知区域)").trim();
      map[k] = (map[k] || 0) + 1;
    });
    return Object.keys(map)
      .map(function (k) {
        return { name: k, value: map[k] };
      })
      .sort(function (a, b) {
        return b.value - a.value;
      })
      .slice(0, 15);
  }

  function computePastRange(startStr, endStr) {
    var s = parseYmd(startStr);
    var e = parseYmd(endStr);
    if (!s || !e) return { past_start: "", past_end: "" };
    var span = Math.round((e.getTime() - s.getTime()) / 86400000) + 1;
    var pastEnd = new Date(s.getTime() - 86400000);
    var pastStart = new Date(pastEnd.getTime() - (span - 1) * 86400000);
    return { past_start: ymd(pastStart), past_end: ymd(pastEnd) };
  }

  // ============================================================
  // 同步状态徽标
  // ============================================================

  function renderSyncBadge() {
    var badge = document.getElementById("dash-sync-badge");
    var text = document.getElementById("dash-sync-text");
    if (!badge || !text) return;
    badge.classList.remove("fresh", "stale", "very-stale", "error", "never");
    var last = state.overallLastSuccess ? parseIsoLoose(state.overallLastSuccess) : null;
    var pending = state.pendingTasks || 0;
    if (pending > 0 && state.manualRefreshPolling) {
      text.textContent = "正在同步… 排队 " + pending + " 个任务";
      badge.classList.add("stale");
      return;
    }
    if (!last) {
      text.textContent = "尚未同步过数据" + (pending > 0 ? "（" + pending + " 任务排队中）" : "");
      badge.classList.add("never");
      return;
    }
    var age = Math.floor((Date.now() - last.getTime()) / 1000);
    var agoText = fmtAge(age);
    var timeText = last.toLocaleString();
    var cls = "fresh";
    if (age > 12 * 3600) cls = "very-stale";
    else if (age > 4 * 3600) cls = "stale";
    // 若有端点报错 → error
    var hasErr = false;
    if (state.syncLog) {
      Object.keys(state.syncLog).forEach(function (ep) {
        if (state.syncLog[ep] && state.syncLog[ep].last_error) hasErr = true;
      });
    }
    if (hasErr) cls = "error";
    badge.classList.add(cls);
    var statusLabel = cls === "error" ? "同步异常" : cls === "very-stale" ? "已过久未同步" : cls === "stale" ? "建议刷新" : "最新";
    text.textContent = "📡 " + statusLabel + " · " + agoText + "（" + timeText + "）";
  }

  function renderSyncDetail() {
    var box = document.getElementById("dash-sync-detail");
    var body = document.getElementById("dash-sync-detail-body");
    if (!box || !body) return;
    var log = state.syncLog || {};
    var eps = ["orders", "sales", "stocks", "funnel_daily"];
    var epLabel = {
      orders: "订单",
      sales: "销售",
      stocks: "库存",
      funnel_daily: "漏斗KPI",
    };
    var rows = eps.map(function (ep) {
      var info = log[ep] || {};
      var last = info.last_success_at ? parseIsoLoose(info.last_success_at) : null;
      var age = last ? Math.floor((Date.now() - last.getTime()) / 1000) : null;
      var ageText = last ? fmtAge(age) + "（" + last.toLocaleString() + "）" : "从未同步";
      var errText = info.last_error ? "<div class=\"small text-danger\">最近错误：" + esc(info.last_error) + "</div>" : "";
      var rowCls = info.last_error ? "dash-sync-row error" : "dash-sync-row";
      return (
        '<div class="' + rowCls + '">' +
        '<div class="ep">' + epLabel[ep] + '</div>' +
        '<div class="t">' + esc(ageText) + errText + '</div>' +
        '<div class="small text-muted">重试 ' + (info.retry_count || 0) + '</div>' +
        '</div>'
      );
    });
    rows.push(
      '<div class="dash-sync-row">' +
      '<div class="ep">任务队列</div>' +
      '<div class="t">' + (state.pendingTasks || 0) + ' 个待执行任务</div>' +
      '<div></div>' +
      '</div>'
    );
    body.innerHTML = rows.join("");
  }

  function esc(s) {
    if (typeof WbWebUtils !== "undefined" && WbWebUtils.esc) return WbWebUtils.esc(s);
    return String(s == null ? "" : s).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  }

  // ============================================================
  // API 调用
  // ============================================================

  function registerShopOnce(sid) {
    if (!sid || state.registeredSids[sid]) return Promise.resolve({ backfill_pending: false });
    state.registeredSids[sid] = true;
    return authFetch("/api/dashboard/register", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ seller_sid: sid }),
    })
      .then(function (r) { return r.json(); })
      .then(function (d) {
        if (d && d.backfill_pending) {
          setStatus("首次使用：已启动 90 天历史回填（后台约 4-5 分钟，期间数据会逐步到位）", false);
        }
        if (d && d.other_shops_registered > 0) {
          console.log("[dashboard] 已为当前账号 " + d.other_shops_registered + " 个其他店铺启用自动同步");
        }
        return d || {};
      })
      .catch(function () { return {}; });
  }

  function loadGlobalStatus() {
    return authFetch("/api/dashboard/global-status", {})
      .then(function (r) { return r.json(); })
      .then(function (d) {
        if (!d || !d.ok) return;
        state.globalStats = d.stats || {};
        renderGlobalBadge();
      })
      .catch(function () {});
  }

  function renderGlobalBadge() {
    var el = document.getElementById("dash-global-text");
    if (!el) return;
    var s = state.globalStats || {};
    if (!s.active_shops) {
      el.textContent = "—";
      return;
    }
    var parts = [];
    parts.push(s.active_shops + " 店铺同步中");
    if (s.pending_tasks > 0) {
      var running = s.running_tasks || 0;
      parts.push("队列 " + s.pending_tasks + (running ? " (运行 " + running + ")" : ""));
    }
    if (s.unavailable_shops > 0) parts.push(s.unavailable_shops + " 店铺不可用");
    if (s.failed_recent > 0) parts.push("24h 内 " + s.failed_recent + " 失败");
    el.textContent = parts.join(" · ");
  }

  function loadSyncStatus(sid) {
    return authFetch("/api/dashboard/sync-status?seller_sid=" + encodeURIComponent(sid), {})
      .then(function (r) { return r.json(); })
      .then(function (d) {
        if (!d || !d.ok) return;
        state.syncLog = d.log || {};
        state.overallLastSuccess = d.overall_last_success_at || null;
        state.pendingTasks = Number(d.pending_tasks) || 0;
        renderSyncBadge();
        renderSyncDetail();
      })
      .catch(function () {});
  }

  function loadSummary(sid, start, end) {
    var url = "/api/dashboard/summary?seller_sid=" + encodeURIComponent(sid)
      + "&start=" + encodeURIComponent(start) + "&end=" + encodeURIComponent(end);
    if (state.compareOn) {
      var p = computePastRange(start, end);
      url += "&past_start=" + encodeURIComponent(p.past_start) + "&past_end=" + encodeURIComponent(p.past_end);
    }
    return authFetch(url, {})
      .then(function (r) { return r.json(); })
      .then(function (d) {
        if (!d || !d.ok) throw new Error((d && d.error) || "summary 失败");
        state.summary = d.data || {};
        // 顺便刷新同步状态
        if (d.sync) {
          state.syncLog = d.sync.per_endpoint || state.syncLog;
          state.overallLastSuccess = d.sync.last_success_at || state.overallLastSuccess;
          state.pendingTasks = Number(d.sync.pending_tasks) || 0;
        }
        renderKpi(state.summary.kpi, state.summary.kpi_past);
        renderFunnel(state.summary.funnel);
        renderTop(state.summary.top_products, document.getElementById("dash-top-metric").value || "orderSum");
        renderPie(document.getElementById("dash-pie-metric").value || "by_subject");
      });
  }

  function loadRangeEndpoint(urlPath, stateKey, sid, start, end) {
    var url = urlPath + "?seller_sid=" + encodeURIComponent(sid)
      + "&start=" + encodeURIComponent(start) + "&end=" + encodeURIComponent(end);
    return authFetch(url, {})
      .then(function (r) { return r.json(); })
      .then(function (d) {
        if (!d || !d.ok) throw new Error((d && d.error) || stateKey + " 失败");
        state[stateKey] = d.data || [];
      });
  }

  function loadStocks(sid) {
    return authFetch("/api/dashboard/stocks?seller_sid=" + encodeURIComponent(sid), {})
      .then(function (r) { return r.json(); })
      .then(function (d) {
        if (!d || !d.ok) throw new Error((d && d.error) || "stocks 失败");
        state.stocks = d.data || [];
      });
  }

  function loadDashboard() {
    var sid = currentSellerSid();
    var start = document.getElementById("dash-start").value.trim();
    var end = document.getElementById("dash-end").value.trim();
    if (!sid) { setStatus("请先在左侧栏选择店铺", true); return; }
    if (!start || !end) { setStatus("请选择日期区间", true); return; }
    if (!parseYmd(start) || !parseYmd(end)) { setStatus("日期格式应为 YYYY-MM-DD", true); return; }

    state.lastSid = sid;
    state.lastRange = { start: start, end: end };
    setStatus("加载中…", false);

    registerShopOnce(sid).then(function () {
      var summaryP = loadSummary(sid, start, end);
      var ordersP = loadRangeEndpoint("/api/dashboard/orders", "orders", sid, start, end).catch(function () { state.orders = state.orders || []; });
      var salesP = loadRangeEndpoint("/api/dashboard/sales", "sales", sid, start, end).catch(function () { state.sales = state.sales || []; });
      var stocksP = loadStocks(sid).catch(function () { state.stocks = state.stocks || []; });
      var globalP = loadGlobalStatus();

      return Promise.all([summaryP, ordersP, salesP, stocksP, globalP]);
    })
      .then(function () {
        renderTrend(document.getElementById("dash-trend-metric").value || "orderCount");
        renderPie(document.getElementById("dash-pie-metric").value || "by_subject");
        renderSyncBadge();
        renderSyncDetail();
        var s = state.summary || {};
        var pc = s.product_count || 0;
        var pcs = s.product_count_with_sales || 0;
        var pcv = s.product_count_with_views || 0;
        setStatus(
          "加载完成 · 商品 " + pc + " 条（有销售 " + pcs + " · 有曝光 " + pcv + "）· 订单 "
            + ((state.orders || []).length) + " 条 · 销售 " + ((state.sales || []).length) + " 条",
          false
        );
      })
      .catch(function (e) {
        setStatus((e && e.message) || "加载失败", true);
      });
  }

  // ============================================================
  // 手动刷新（触发后台拉 WB）
  // ============================================================

  function triggerManualRefresh() {
    var sid = currentSellerSid();
    if (!sid) { alert("请先在左侧栏选择店铺"); return; }
    var btn = document.getElementById("dash-manual-refresh");
    if (btn) btn.disabled = true;
    setStatus("正在请求后台同步 WB…", false);
    authFetch("/api/dashboard/refresh", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ seller_sid: sid }),
    })
      .then(function (r) { return r.json(); })
      .then(function (d) {
        if (!d || !d.ok) {
          setStatus((d && d.error) || "刷新失败", true);
          if (btn) btn.disabled = false;
          return;
        }
        if (Number(d.enqueued) === 0) {
          setStatus(d.message || "数据已是最新", false);
          if (btn) btn.disabled = false;
          loadSyncStatus(sid);
          return;
        }
        setStatus(d.message || "已加入后台队列，正在同步 WB…", false);
        // 开始轮询
        state.manualRefreshPolling = true;
        pollSyncUntilDone(sid, Date.now(), function () {
          state.manualRefreshPolling = false;
          if (btn) btn.disabled = false;
          setStatus("同步完成，正在刷新图表…", false);
          loadDashboard();
        });
      })
      .catch(function (e) {
        setStatus(e && e.message || String(e), true);
        if (btn) btn.disabled = false;
      });
  }

  function pollSyncUntilDone(sid, startedAt, onDone) {
    if (Date.now() - startedAt > 10 * 60 * 1000) {
      // 超时 10 min 放弃轮询，用户可手动再看
      if (onDone) onDone();
      return;
    }
    Promise.all([loadSyncStatus(sid), loadGlobalStatus()]).then(function () {
      if (state.pendingTasks === 0) {
        if (onDone) onDone();
        return;
      }
      setTimeout(function () { pollSyncUntilDone(sid, startedAt, onDone); }, 4000);
    });
  }

  // ============================================================
  // 绑定
  // ============================================================

  function bindSimpleSelect(btnId, menuId, hidId, onChange) {
    var btn = document.getElementById(btnId);
    var menu = document.getElementById(menuId);
    var hid = document.getElementById(hidId);
    if (!btn || !menu || !hid) return;
    if (typeof WbSimpleSelect !== "undefined") {
      WbSimpleSelect.bindSimpleSelect(btn, menu);
    }
    if (menu.dataset.dashBound === "1") return;
    menu.dataset.dashBound = "1";
    menu.addEventListener("click", function (e) {
      var it = e.target && e.target.closest ? e.target.closest("button.wb-simple-option[data-value]") : null;
      if (!it) return;
      e.preventDefault();
      var v = String(it.getAttribute("data-value") || "").trim();
      var lb = String(it.getAttribute("data-label") || "").trim();
      hid.value = v;
      btn.textContent = lb;
      menu.classList.add("d-none");
      if (typeof onChange === "function") onChange(v);
    });
  }

  function bind() {
    document.addEventListener("change", function (ev) {
      if (!ev.target || ev.target.id !== "wb-global-shop-sid") return;
      // 店铺切换 → 清缓存 → 自动登记 + 加载
      state.summary = null;
      state.orders = null;
      state.sales = null;
      state.stocks = null;
      state.syncLog = null;
      state.overallLastSuccess = null;
      state.pendingTasks = 0;
      state.lastSid = "";
      renderSyncBadge();
      var sid = currentSellerSid();
      if (sid) loadDashboard();
      else setStatus("请先在左侧栏选择店铺", true);
    });

    var q = document.getElementById("dash-query");
    if (q) q.addEventListener("click", loadDashboard);

    var mr = document.getElementById("dash-manual-refresh");
    if (mr) mr.addEventListener("click", triggerManualRefresh);

    var badge = document.getElementById("dash-sync-badge");
    if (badge) {
      badge.addEventListener("click", function () {
        var box = document.getElementById("dash-sync-detail");
        if (!box) return;
        box.classList.toggle("d-none");
      });
    }

    var cmp = document.getElementById("dash-compare-on");
    if (cmp) {
      cmp.addEventListener("change", function () {
        state.compareOn = !!cmp.checked;
        if (state.summary) renderKpi(state.summary.kpi, state.summary.kpi_past);
      });
    }

    document.querySelectorAll("button[data-dash-quick]").forEach(function (btn) {
      btn.addEventListener("click", function (e) {
        e.preventDefault();
        applyQuickRange(btn.getAttribute("data-dash-quick"));
        // 点击快捷区间自动触发查询
        if (currentSellerSid()) loadDashboard();
      });
    });

    bindSimpleSelect("dash-trend-metric-btn", "dash-trend-metric-menu", "dash-trend-metric", function (v) {
      renderTrend(v);
    });
    bindSimpleSelect("dash-top-metric-btn", "dash-top-metric-menu", "dash-top-metric", function (v) {
      if (state.summary) renderTop(state.summary.top_products, v);
    });
    bindSimpleSelect("dash-pie-metric-btn", "dash-pie-metric-menu", "dash-pie-metric", function (v) {
      renderPie(v);
    });

    window.addEventListener("resize", function () {
      [chartTrend, chartFunnel, chartTop, chartPie].forEach(function (c) {
        if (c && !c.isDisposed()) c.resize();
      });
    });

    // 定时刷新徽标（每 30s 更新一次"X 分钟前" + 拉一次全局状态）
    setInterval(function () {
      renderSyncBadge();
      loadGlobalStatus();
    }, 30000);

    // 顶部标签页切换：看板总览 / 数据分析
    document.querySelectorAll("button[data-dash-tab]").forEach(function (btn) {
      btn.addEventListener("click", function (e) {
        e.preventDefault();
        var kind = btn.getAttribute("data-dash-tab");
        switchTab(kind);
      });
    });
  }

  function switchTab(kind) {
    var btns = document.querySelectorAll("button[data-dash-tab]");
    btns.forEach(function (b) {
      b.classList.toggle("active", b.getAttribute("data-dash-tab") === kind);
    });
    var overview = document.getElementById("dash-tab-overview");
    var analysis = document.getElementById("dash-tab-analysis");
    if (!overview || !analysis) return;
    if (kind === "analysis") {
      overview.classList.add("d-none");
      analysis.classList.remove("d-none");
      // iframe 懒加载
      var iframe = document.getElementById("dash-analysis-iframe");
      if (iframe && (!iframe.src || iframe.src === "about:blank" || /about:blank$/.test(iframe.src))) {
        iframe.src = "data-analysis.html";
      }
    } else {
      analysis.classList.add("d-none");
      overview.classList.remove("d-none");
      // 切回看板 → 强制 echarts 重算尺寸
      setTimeout(function () {
        [chartTrend, chartFunnel, chartTop, chartPie].forEach(function (c) {
          if (c && !c.isDisposed()) c.resize();
        });
      }, 50);
    }
  }

  function init() {
    if (typeof window.echarts === "undefined") {
      setStatus("ECharts 未加载，请确认 vendor/echarts/echarts.min.js 存在", true);
      return;
    }
    initDateRange();
    bind();
    var trySid = currentSellerSid();
    if (trySid) {
      loadDashboard();
    } else {
      document.addEventListener(
        "wb-global-shop-ready",
        function () {
          if (currentSellerSid()) loadDashboard();
        },
        { once: true }
      );
    }
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
