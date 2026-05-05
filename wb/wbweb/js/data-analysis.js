/**
 * Web 数据分析：复用桌面同源 wb_api.get_sales_funnel_analytics / get_cards_trash / delete_cards_trash
 */
(function () {
  "use strict";

  var state = {
    mode: "funnel", // funnel | trash
    compareOn: false,
    /** 漏斗列表是否已通过「查询」成功拉取过（换店/重置/改类目后需重新点查询） */
    funnelQueried: false,
  };

  var wbDaCatFilter = null;

  function currentSellerSid() {
    return typeof WbGlobalShop !== "undefined" ? WbGlobalShop.getSellerSid() : "";
  }

  function esc(s) {
    return WbWebUtils.esc(s);
  }

  function setSimpleSelectValue(hid, btn, menu, value) {
    var v = String(value || "").trim();
    if (!hid || !btn || !menu) return;
    var it = null;
    menu.querySelectorAll("button.wb-simple-option[data-value]").forEach(function (b) {
      if (String(b.getAttribute("data-value") || "").trim() === v) it = b;
    });
    if (!it) return;
    hid.value = v;
    btn.textContent = String(it.getAttribute("data-label") || it.textContent || "").trim();
  }

  function bindDataAnalysisSimpleControls() {
    if (typeof WbSimpleSelect !== "undefined") {
      WbSimpleSelect.bindSimpleSelect(
        document.getElementById("da-order-field-btn"),
        document.getElementById("da-order-field-menu")
      );
      WbSimpleSelect.bindSimpleSelect(
        document.getElementById("da-order-mode-btn"),
        document.getElementById("da-order-mode-menu")
      );
    }
    var ofMenu = document.getElementById("da-order-field-menu");
    if (ofMenu && ofMenu.dataset.daBound !== "1") {
      ofMenu.dataset.daBound = "1";
      ofMenu.addEventListener("click", function (e) {
        var it = e.target && e.target.closest ? e.target.closest("button.wb-simple-option[data-value]") : null;
        if (!it) return;
        e.preventDefault();
        var hid = document.getElementById("da-order-field");
        var btn = document.getElementById("da-order-field-btn");
        var v = String(it.getAttribute("data-value") || "").trim();
        var lb = String(it.getAttribute("data-label") || "").trim();
        if (hid) hid.value = v;
        if (btn) btn.textContent = lb;
        ofMenu.classList.add("d-none");
      });
    }
    var omMenu = document.getElementById("da-order-mode-menu");
    if (omMenu && omMenu.dataset.daBound !== "1") {
      omMenu.dataset.daBound = "1";
      omMenu.addEventListener("click", function (e) {
        var it = e.target && e.target.closest ? e.target.closest("button.wb-simple-option[data-value]") : null;
        if (!it) return;
        e.preventDefault();
        var hid = document.getElementById("da-order-mode");
        var btn = document.getElementById("da-order-mode-btn");
        var v = String(it.getAttribute("data-value") || "").trim();
        var lb = String(it.getAttribute("data-label") || "").trim();
        if (hid) hid.value = v;
        if (btn) btn.textContent = lb;
        omMenu.classList.add("d-none");
      });
    }
  }

  function authFetch(url, options) {
    return fetch(url, typeof WbSession !== "undefined" ? WbSession.withAuth(options || {}) : options || {});
  }

  function redirectToLogin() {
    if (typeof WbSession !== "undefined") WbSession.clear();
    location.href = "login.html?next=" + encodeURIComponent("data-analysis.html");
  }

  function setStatus(text, isErr) {
    var el = document.getElementById("da-status");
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

  function initDateRange() {
    var e = document.getElementById("da-end");
    var s = document.getElementById("da-start");
    var ps = document.getElementById("da-past-start");
    var pe = document.getElementById("da-past-end");
    var ck = document.getElementById("da-compare-on");
    if (!e || !s) return;
    var now = new Date();
    var oneDay = 24 * 3600 * 1000;
    var start = new Date(now.getTime() - 30 * oneDay);
    // 对比区间默认取“当前区间”向前平移同等天数，避免显示为空白。
    var spanDays = Math.max(1, Math.round((now.getTime() - start.getTime()) / oneDay) + 1);
    var pastEnd = new Date(start.getTime() - oneDay);
    var pastStart = new Date(pastEnd.getTime() - (spanDays - 1) * oneDay);
    e.value = ymd(now);
    s.value = ymd(start);
    var on = ck ? !!ck.checked : false;
    state.compareOn = on;
    if (ps) ps.value = on ? ymd(pastStart) : "";
    if (pe) pe.value = on ? ymd(pastEnd) : "";
    toggleCompareInputs(on);
  }

  function getCheckedNmIds() {
    var ids = [];
    document.querySelectorAll("#da-tbody input.da-row-check:checked").forEach(function (x) {
      var raw = (x.getAttribute("data-nm-id") || "").trim();
      var n = parseInt(raw, 10);
      if (!isNaN(n) && n > 0) ids.push(n);
    });
    return ids;
  }

  function _v(x) {
    return x == null || x === "" ? "—" : String(x);
  }

  /** 数据分析：列表用小图 URL；无图无 nm 则空串 */
  function daListThumbSrcForHover(prod, nmStr) {
    if (!window.WbWebUtils) return "";
    var photo0 = WbWebUtils.extractProductFirstPhotoUrl(prod);
    if (photo0) {
      return WbWebUtils.wbBasketImageUrlForList(WbWebUtils.wbAbsolutizeMediaUrl(photo0));
    }
    if (nmStr && nmStr !== "" && nmStr !== "—") {
      var leg = WbWebUtils.wbBasketLegacyBigWebpFromNm(nmStr);
      if (leg) return WbWebUtils.wbBasketImageUrlForList(leg);
    }
    return "";
  }

  /** 有悬停主图时不生成 <a title>，避免浏览器黄字条挡住预览；无图时保留默认 title */
  function daTitleWithHoverThumb(prod, titleCellHtml, nmStr, listSrc) {
    if (!titleCellHtml) return titleCellHtml;
    if (!listSrc || !String(listSrc).trim()) return titleCellHtml;
    if (!window.WbWebUtils || typeof WbWebUtils.escapeAttr !== "function") return titleCellHtml;
    return (
      '<span class="wb-da-title-thumb-hover d-inline-block text-start" style="max-width:100%" data-wb-hover-img="' +
      WbWebUtils.escapeAttr(listSrc) +
      '">' +
      titleCellHtml +
      "</span>"
    );
  }

  /** 漏斗 API 通常不带发布日期；服务端会合并 wb_shop_products.wb_created_at → releaseDate */
  function prodReleaseDate(prod) {
    if (!prod || typeof prod !== "object") return "—";
    var rd = (prod.releaseDate || "").trim();
    if (rd) return rd;
    var keys = ["createdAt", "created_at", "publishDate", "publishedAt", "firstPublishedAt", "productPublishDate"];
    for (var i = 0; i < keys.length; i++) {
      var v = prod[keys[i]];
      if (v == null || v === "") continue;
      var s = String(v).trim();
      if (s.length >= 10 && s.charAt(4) === "-" && s.charAt(7) === "-") return s.slice(0, 10);
      if (s) return s.length > 19 ? s.slice(0, 19) : s;
    }
    return "—";
  }

  function isYmd(s) {
    if (!s) return false;
    if (!/^\d{4}-\d{2}-\d{2}$/.test(s)) return false;
    var d = new Date(s + "T00:00:00");
    return !isNaN(d.getTime());
  }

  function toNum(v) {
    if (v == null || v === "") return null;
    var n = Number(v);
    return Number.isFinite(n) ? n : null;
  }

  function setSummaryCell(id, text) {
    var el = document.getElementById(id);
    if (el) el.textContent = text;
  }

  var SUMMARY_METRIC_IDS = [
    "da-sum-open",
    "da-sum-cart",
    "da-sum-order",
    "da-sum-order-sum",
    "da-sum-buyout",
    "da-sum-buyout-sum",
    "da-sum-cancel",
    "da-sum-cancel-sum",
    "da-sum-avg",
    "da-sum-wish",
    "da-sum-pct-cart",
    "da-sum-pct-order",
    "da-sum-pct-buyout",
  ];

  function clearSummaryMetrics() {
    var i;
    for (i = 0; i < SUMMARY_METRIC_IDS.length; i++) {
      setSummaryCell(SUMMARY_METRIC_IDS[i], "—");
    }
  }

  function updateSummaryTitle() {
    var titleEl = document.getElementById("da-summary-title");
    if (!titleEl) return;
    titleEl.textContent = state.compareOn ? "本页合计（当前区间）" : "本页合计";
  }

  /** 与 initDateRange 一致：按当前「统计区间」天数，把对比区间平移到紧邻上一段。 */
  function syncPastPeriodFromSelectedRange() {
    var oneDay = 24 * 3600 * 1000;
    var ck = document.getElementById("da-compare-on");
    var ps = document.getElementById("da-past-start");
    var pe = document.getElementById("da-past-end");
    if (!ck || !ck.checked || !ps || !pe) return;
    var sEl = document.getElementById("da-start");
    var eEl = document.getElementById("da-end");
    var sv = ((sEl && sEl.value) || "").trim();
    var ev = ((eEl && eEl.value) || "").trim();
    if (!isYmd(sv) || !isYmd(ev)) return;
    var ds = new Date(sv + "T12:00:00");
    var de = new Date(ev + "T12:00:00");
    var spanDays = Math.max(1, Math.round((de.getTime() - ds.getTime()) / oneDay) + 1);
    var pastEnd = new Date(ds.getTime() - oneDay);
    var pastStart = new Date(pastEnd.getTime() - (spanDays - 1) * oneDay);
    ps.value = ymd(pastStart);
    pe.value = ymd(pastEnd);
  }

  /** 本地日历日的中午，避免夏令时/边界问题。 */
  function localDateNoon(y, m, d) {
    return new Date(y, m, d, 12, 0, 0, 0);
  }

  function todayLocalNoon() {
    var n = new Date();
    return localDateNoon(n.getFullYear(), n.getMonth(), n.getDate());
  }

  function calendarAddDays(dateNoon, deltaDays) {
    return localDateNoon(dateNoon.getFullYear(), dateNoon.getMonth(), dateNoon.getDate() + deltaDays);
  }

  /** 本页合计行：快捷区间 — 写入选中起止、同步对比区间、回到第 1 页并拉漏斗。 */
  function applyDaQuickRange(preset) {
    var sEl = document.getElementById("da-start");
    var eEl = document.getElementById("da-end");
    if (!sEl || !eEl) return;
    var t0 = todayLocalNoon();
    var startD;
    var endD;
    if (preset === "today") {
      startD = endD = t0;
    } else if (preset === "yesterday") {
      startD = endD = calendarAddDays(t0, -1);
    } else if (preset === "d3") {
      endD = t0;
      startD = calendarAddDays(t0, -2);
    } else if (preset === "d7") {
      endD = t0;
      startD = calendarAddDays(t0, -6);
    } else if (preset === "m1") {
      endD = t0;
      startD = calendarAddDays(t0, -29);
    } else {
      return;
    }
    sEl.value = ymd(startD);
    eEl.value = ymd(endD);
    syncPastPeriodFromSelectedRange();
    var offEl = document.getElementById("da-offset");
    if (offEl) offEl.value = "0";
    loadFunnel();
  }

  /** 本页汇总：与表格同源，累加当前区间 selected 数值；对比开启时亦为当前区间（与单元格左侧当前值一致）。 */
  function updatePageSummaryRow(items, fromTrash) {
    var row = document.getElementById("da-summary-row");
    if (!row) return;
    if (fromTrash) {
      row.classList.add("d-none");
      updateSummaryTitle();
      return;
    }
    row.classList.remove("d-none");
    updateSummaryTitle();
    if (!items.length) {
      clearSummaryMetrics();
      return;
    }

    var open = 0;
    var openAny = false;
    var cart = 0;
    var cartAny = false;
    var ord = 0;
    var ordAny = false;
    var orderSum = 0;
    var orderSumAny = false;
    var buyout = 0;
    var buyoutAny = false;
    var buyoutSum = 0;
    var buyoutSumAny = false;
    var cancel = 0;
    var cancelAny = false;
    var cancelSum = 0;
    var cancelSumAny = false;
    var wish = 0;
    var wishAny = false;
    var sumAvgBuyout = 0;
    var buyoutForAvg = 0;
    var i;
    var n;
    var bc;
    for (i = 0; i < items.length; i++) {
      var it = items[i];
      var statWrap = it.statistic || it.statistics || {};
      var selected = statWrap.selected || statWrap || {};
      if (!selected || typeof selected !== "object") selected = {};

      n = toNum(selected.openCount);
      if (n != null) {
        open += n;
        openAny = true;
      }
      n = toNum(selected.cartCount);
      if (n != null) {
        cart += n;
        cartAny = true;
      }
      n = toNum(selected.orderCount);
      if (n != null) {
        ord += n;
        ordAny = true;
      }
      n = toNum(selected.orderSum);
      if (n != null) {
        orderSum += n;
        orderSumAny = true;
      }
      n = toNum(selected.buyoutCount);
      if (n != null) {
        buyout += n;
        buyoutAny = true;
      }
      n = toNum(selected.buyoutSum);
      if (n != null) {
        buyoutSum += n;
        buyoutSumAny = true;
      }
      n = toNum(selected.cancelCount);
      if (n != null) {
        cancel += n;
        cancelAny = true;
      }
      n = toNum(selected.cancelSum);
      if (n != null) {
        cancelSum += n;
        cancelSumAny = true;
      }
      n = toNum(selected.addToWishlist);
      if (n != null) {
        wish += n;
        wishAny = true;
      }

      n = toNum(selected.avgPrice);
      bc = toNum(selected.buyoutCount);
      if (n != null && bc != null && bc > 0) {
        sumAvgBuyout += n * bc;
        buyoutForAvg += bc;
      }
    }

    function fmtInt(v) {
      return String(Math.round(v));
    }
    function fmtMoney(v) {
      return v.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 });
    }
    function fmtPct(ratio) {
      if (ratio == null || !Number.isFinite(ratio)) return "—";
      return (ratio * 100).toFixed(2) + "%";
    }

    setSummaryCell("da-sum-open", openAny ? fmtInt(open) : "—");
    setSummaryCell("da-sum-cart", cartAny ? fmtInt(cart) : "—");
    setSummaryCell("da-sum-order", ordAny ? fmtInt(ord) : "—");
    setSummaryCell("da-sum-order-sum", orderSumAny ? fmtMoney(orderSum) : "—");
    setSummaryCell("da-sum-buyout", buyoutAny ? fmtInt(buyout) : "—");
    setSummaryCell("da-sum-buyout-sum", buyoutSumAny ? fmtMoney(buyoutSum) : "—");
    setSummaryCell("da-sum-cancel", cancelAny ? fmtInt(cancel) : "—");
    setSummaryCell("da-sum-cancel-sum", cancelSumAny ? fmtMoney(cancelSum) : "—");
    setSummaryCell(
      "da-sum-avg",
      buyoutForAvg > 0 ? fmtMoney(sumAvgBuyout / buyoutForAvg) : "—"
    );
    setSummaryCell("da-sum-wish", wishAny ? fmtInt(wish) : "—");
    setSummaryCell("da-sum-pct-cart", openAny && open > 0 ? fmtPct(cart / open) : "—");
    setSummaryCell("da-sum-pct-order", cartAny && cart > 0 ? fmtPct(ord / cart) : "—");
    setSummaryCell("da-sum-pct-buyout", ordAny && ord > 0 ? fmtPct(buyout / ord) : "—");
  }

  /** 紧凑对比：大＞小↑差=环比%；小＜大↓差=环比%（环比可为负） */
  function fmtCompact(cur, past) {
    var c = toNum(cur);
    var p = toNum(past);
    if (c == null) return "—";
    if (p == null) return String(cur);
    var curS = String(cur);
    var pastS = String(past);
    if (c === p) return curS + "=" + pastS + "=0%";
    if (c > p) {
      var du = c - p;
      var pctStr = p === 0 ? "∞" : ((du / p) * 100).toFixed(2);
      var dShow =
        Math.abs(du - Math.round(du)) < 1e-9 ? String(Math.round(du)) : String(du.toFixed(2)).replace(/\.?0+$/, "");
      return curS + "＞" + pastS + "↑" + dShow + "=" + pctStr + "%";
    }
    var dd = p - c;
    var pctStr2 = p === 0 ? "—" : (((c - p) / p) * 100).toFixed(2);
    var dShow2 =
      Math.abs(dd - Math.round(dd)) < 1e-9 ? String(Math.round(dd)) : String(dd.toFixed(2)).replace(/\.?0+$/, "");
    return curS + "＜" + pastS + "↓" + dShow2 + "=" + pctStr2 + "%";
  }

  function renderIdlePlaceholder() {
    var tbody = document.getElementById("da-tbody");
    if (!tbody) return;
    updatePageSummaryRow([], false);
    tbody.innerHTML =
      '<tr><td colspan="18" class="p-0">' +
      '<div class="wb-state wb-state--empty">' +
      '<div class="wb-state__icon" aria-hidden="true">○</div>' +
      '<div class="wb-state__title">请先点击查询</div>' +
      '<div class="wb-state__desc">选择店铺、日期和筛选条件后再执行查询</div>' +
      '</div></td></tr>';
  }

  function renderTableRows(items, fromTrash) {
    var tbody = document.getElementById("da-tbody");
    if (!tbody) return;
    if (!items.length) {
      updatePageSummaryRow([], fromTrash);
      tbody.innerHTML =
        '<tr><td colspan="18" class="p-0">' +
        '<div class="wb-state wb-state--empty">' +
        '<div class="wb-state__icon" aria-hidden="true">○</div>' +
        '<div class="wb-state__title">暂无数据</div>' +
        '<div class="wb-state__desc">当前区间没有可展示的数据</div>' +
        '</div></td></tr>';
      return;
    }
    tbody.innerHTML = items
      .map(function (it) {
        var prod = fromTrash ? (it.nomenclature || it.card || {}) : (it.product || it);
        if (!prod || typeof prod !== "object") prod = {};
        var statWrap = fromTrash ? {} : (it.statistic || it.statistics || {});
        var selected = fromTrash ? {} : (statWrap.selected || statWrap || {});
        var past = fromTrash ? {} : (statWrap.past || {});
        var conv = fromTrash ? {} : (selected.conversions || {});
        var convPast = fromTrash ? {} : (past.conversions || {});
        var showCompare = !!state.compareOn;
        function cell(cur, prev) {
          if (!showCompare) return _v(cur);
          return fmtCompact(cur, prev);
        }
        var nm = prod.nmId != null ? prod.nmId : (prod.nmID != null ? prod.nmID : "");
        var imt = prod.imtId != null ? prod.imtId : (prod.imtID != null ? prod.imtID : (prod.imt_id != null ? prod.imt_id : null));
        var title = prod.title || prod.imt_name || prod.imtName || "";
        var subject = WbWebUtils.resolveSubjectDisplay({
          subject_display: prod.subjectDisplay,
          subject_name_zh: prod.subjectNameZh,
          subject_name: prod.subjectName || prod.subject,
          subject_id:
            prod.subjectID != null
              ? prod.subjectID
              : prod.subjectId != null
                ? prod.subjectId
                : prod.subject_id,
        });
        var nmStr = nm === "" || nm == null ? "" : String(nm).trim();
        var listSrcDa = daListThumbSrcForHover(prod, nmStr);
        try {
          if (typeof console !== "undefined" && console.log) {
            console.log(
              "[da-table] nm=" +
                nmStr +
                " listSrc(data-wb-hover-img)=" +
                (listSrcDa || "(空)") +
                " firstPhoto=" +
                (window.WbWebUtils && typeof WbWebUtils.extractProductFirstPhotoUrl === "function"
                  ? WbWebUtils.extractProductFirstPhotoUrl(prod) || "(无)"
                  : "(WbWebUtils?)")
            );
          }
        } catch (eDaLog) {
          /* ignore */
        }
        var linkTitleOpt = listSrcDa ? false : undefined;
        var titleCell =
          nmStr && nmStr !== "—"
            ? WbWebUtils.productTitleLinkHtml(title || nmStr, nm, linkTitleOpt)
            : WbWebUtils.productTitleLinkHtml(title, "", linkTitleOpt);
        var titleCellOut = daTitleWithHoverThumb(prod, titleCell, nmStr, listSrcDa);
        return (
          "<tr>" +
          '<td><input class="da-row-check" type="checkbox" data-nm-id="' +
          esc(nm) +
          '"></td>' +
          '<td class="d-none" aria-hidden="true">' +
          esc(_v(imt)) +
          "</td>" +
          '<td class="text-start">' +
          titleCellOut +
          "</td>" +
          "<td>" +
          esc(subject) +
          "</td>" +
          "<td>" +
          esc(prodReleaseDate(prod)) +
          "</td>" +
          "<td>" + esc(cell(selected.openCount, past.openCount)) + "</td>" +
          "<td>" + esc(cell(selected.cartCount, past.cartCount)) + "</td>" +
          "<td>" + esc(cell(selected.orderCount, past.orderCount)) + "</td>" +
          "<td>" + esc(cell(selected.orderSum, past.orderSum)) + "</td>" +
          "<td>" + esc(cell(selected.buyoutCount, past.buyoutCount)) + "</td>" +
          "<td>" + esc(cell(selected.buyoutSum, past.buyoutSum)) + "</td>" +
          "<td>" + esc(cell(selected.cancelCount, past.cancelCount)) + "</td>" +
          "<td>" + esc(cell(selected.cancelSum, past.cancelSum)) + "</td>" +
          "<td>" + esc(cell(selected.avgPrice, past.avgPrice)) + "</td>" +
          "<td>" + esc(cell(selected.addToWishlist, past.addToWishlist)) + "</td>" +
          "<td>" + esc(cell(conv.addToCartPercent, convPast.addToCartPercent)) + "</td>" +
          "<td>" + esc(cell(conv.cartToOrderPercent, convPast.cartToOrderPercent)) + "</td>" +
          "<td>" + esc(cell(conv.buyoutPercent, convPast.buyoutPercent)) + "</td>" +
          "</tr>"
        );
      })
      .join("");
    updatePageSummaryRow(items, fromTrash);
  }

  function toggleCompareInputs(on) {
    var ps = document.getElementById("da-past-start");
    var pe = document.getElementById("da-past-end");
    if (ps) ps.disabled = !on;
    if (pe) pe.disabled = !on;
    if (!on) {
      if (ps) ps.value = "";
      if (pe) pe.value = "";
    }
  }

  function collectParams() {
    function csvText(id) {
      var v = ((document.getElementById(id) || {}).value || "").trim();
      if (!v) return null;
      return v.split(",").map(function (x) { return x.trim(); }).filter(Boolean);
    }
    function csvInts(id) {
      var arr = csvText(id);
      if (!arr) return null;
      return arr.map(function (x) { return parseInt(x, 10); }).filter(function (n) { return !isNaN(n); });
    }
    var start = ((document.getElementById("da-start") || {}).value || "").trim();
    var end = ((document.getElementById("da-end") || {}).value || "").trim();
    var pastStart = ((document.getElementById("da-past-start") || {}).value || "").trim();
    var pastEnd = ((document.getElementById("da-past-end") || {}).value || "").trim();
    var compareOn = !!((document.getElementById("da-compare-on") || {}).checked);
    state.compareOn = compareOn;
    var lim = parseInt(((document.getElementById("da-limit") || {}).value || "100"), 10);
    lim = isNaN(lim) ? 100 : Math.max(1, Math.min(1000, lim));
    var off = parseInt(((document.getElementById("da-offset") || {}).value || "0"), 10);
    off = isNaN(off) ? 0 : Math.max(0, off);
    var skipDeleted = !!((document.getElementById("da-skip-deleted") || {}).checked);
    var orderField = (((document.getElementById("da-order-field") || {}).value || "").trim()) || "openCard";
    var orderMode = (((document.getElementById("da-order-mode") || {}).value || "").trim()) || "desc";
    function mergeSubjectIdLists(a, b) {
      var seen = {};
      var out = [];
      function pushArr(arr) {
        if (!arr) return;
        for (var i = 0; i < arr.length; i++) {
          var n = arr[i];
          if (typeof n !== "number" || isNaN(n) || n <= 0) continue;
          if (!seen[n]) {
            seen[n] = true;
            out.push(n);
          }
        }
      }
      pushArr(a);
      pushArr(b);
      return out.length ? out : null;
    }
    var pickerSubj =
      wbDaCatFilter && typeof wbDaCatFilter.getSelectedLeafIds === "function"
        ? wbDaCatFilter.getSelectedLeafIds()
        : [];
    var mergedSubj = mergeSubjectIdLists(pickerSubj, csvInts("da-subjects"));
    return {
      seller_sid: currentSellerSid(),
      selected_start: start,
      selected_end: end,
      past_start: compareOn ? (pastStart || null) : null,
      past_end: compareOn ? (pastEnd || null) : null,
      nm_ids: csvInts("da-nmids"),
      brand_names: csvText("da-brands"),
      subject_ids: mergedSubj,
      tag_ids: csvInts("da-tags"),
      skip_deleted_nm: skipDeleted,
      limit: lim,
      offset: off,
      order_by_field: orderField,
      order_by_mode: orderMode,
    };
  }

  function loadFunnel() {
    if (!currentSellerSid()) {
      setStatus("请先在左侧栏选择店铺", true);
      return;
    }
    state.mode = "funnel";
    setStatus("查询中…", false);
    var body = collectParams();
    if (!isYmd(body.selected_start) || !isYmd(body.selected_end)) {
      setStatus("统计区间格式错误，请使用 YYYY-MM-DD", true);
      return;
    }
    if ((body.past_start && !body.past_end) || (!body.past_start && body.past_end)) {
      setStatus("对比区间需要同时填写起止日期", true);
      return;
    }
    if (body.past_start && body.past_end && (!isYmd(body.past_start) || !isYmd(body.past_end))) {
      setStatus("对比区间格式错误，请使用 YYYY-MM-DD", true);
      return;
    }
    authFetch("/api/analytics/funnel", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    })
      .then(function (r) { return r.json(); })
      .then(function (data) {
        if (!data || !data.ok) {
          state.funnelQueried = false;
          setStatus((data && data.error) || "查询失败", true);
          renderIdlePlaceholder();
          return;
        }
        var items = ((data.data || {}).products || []);
        items = Array.isArray(items) ? items : [];
        state.funnelQueried = true;
        function afterFunnelRender() {
          renderTableRows(items, false);
          var compareOn = !!state.compareOn;
          setStatus("本页 " + items.length + " 条" + (compareOn ? "（对比：当前＞/＜对比↑/↓差=环比%）" : "（仅当前区间）"), false);
          var p = document.getElementById("da-page");
          if (p) {
            var lim = Math.max(1, parseInt(body.limit, 10) || 100);
            var page = Math.floor((parseInt(body.offset, 10) || 0) / lim) + 1;
            p.textContent = "第 " + page + " 页，每页 " + lim + " 条";
          }
        }
        if (window.WbWebUtils && typeof WbWebUtils.wbEnsureMediabasketRanges === "function") {
          WbWebUtils.wbEnsureMediabasketRanges(afterFunnelRender);
        } else {
          afterFunnelRender();
        }
      })
      .catch(function (e) {
        state.funnelQueried = false;
        setStatus(e.message || String(e), true);
        renderIdlePlaceholder();
      });
  }

  function loadTrash() {
    var sid = currentSellerSid();
    if (!sid) {
      setStatus("请先在左侧栏选择店铺", true);
      return;
    }
    state.mode = "trash";
    setStatus("加载回收站…", false);
    authFetch("/api/analytics/trash?seller_sid=" + encodeURIComponent(sid) + "&limit=200", {})
      .then(function (r) { return r.json(); })
      .then(function (data) {
        if (!data || !data.ok) {
          setStatus((data && data.error) || "回收站加载失败", true);
          renderTableRows([], true);
          return;
        }
        var rows = Array.isArray(data.data) ? data.data : [];
        function afterTrashRender() {
          renderTableRows(rows, true);
          setStatus("回收站 " + rows.length + " 条", false);
          var p = document.getElementById("da-page");
          if (p) p.textContent = "";
        }
        if (window.WbWebUtils && typeof WbWebUtils.wbEnsureMediabasketRanges === "function") {
          WbWebUtils.wbEnsureMediabasketRanges(afterTrashRender);
        } else {
          afterTrashRender();
        }
      })
      .catch(function (e) {
        setStatus(e.message || String(e), true);
        renderTableRows([], true);
      });
  }

  function doDeleteSelected() {
    var ids = getCheckedNmIds();
    if (!ids.length) {
      setStatus("请先勾选要删除的商品", true);
      return;
    }
    var sidDel = currentSellerSid();
    if (!sidDel) {
      setStatus("请先在左侧栏选择店铺", true);
      return;
    }
    setStatus("正在删除 " + ids.length + " 条…", false);
    authFetch("/api/analytics/trash-delete", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ seller_sid: sidDel, nm_ids: ids }),
    })
      .then(function (r) { return r.json(); })
      .then(function (data) {
        if (!data || !data.ok) {
          setStatus((data && data.error) || "删除失败", true);
          return;
        }
        setStatus("删除完成：成功 " + (data.deleted || 0) + "，失败 " + (data.failed || 0), false);
        if (state.mode === "trash") {
          loadTrash();
        } else {
          // 删除当前页后自动翻到下一页，避免停留在已删页面重复操作。
          var lim = parseInt(((document.getElementById("da-limit") || {}).value || "100"), 10);
          lim = isNaN(lim) ? 100 : Math.max(1, lim);
          var offEl = document.getElementById("da-offset");
          var off = parseInt((offEl && offEl.value) || "0", 10);
          off = isNaN(off) ? 0 : off + lim;
          if (offEl) offEl.value = String(off);
          loadFunnel();
        }
      })
      .catch(function (e) {
        setStatus(e.message || String(e), true);
      });
  }

  function bind() {
    bindDataAnalysisSimpleControls();
    document.addEventListener("change", function (ev) {
      if (!ev.target || ev.target.id !== "wb-global-shop-sid") return;
      if (state.mode === "funnel") {
        state.funnelQueried = false;
        var pg = document.getElementById("da-page");
        if (pg) pg.textContent = "";
        renderIdlePlaceholder();
        setStatus(currentSellerSid() ? "请先点击查询" : "请先在左侧栏选择店铺", !currentSellerSid());
      } else if (state.mode === "trash") {
        loadTrash();
      }
    });
    var q = document.getElementById("da-query");
    if (q) q.addEventListener("click", function () { loadFunnel(); });
    var compareCk = document.getElementById("da-compare-on");
    if (compareCk) {
      compareCk.addEventListener("change", function () {
        state.compareOn = !!compareCk.checked;
        toggleCompareInputs(state.compareOn);
        updateSummaryTitle();
      });
    }
    var daTable = document.getElementById("da-table");
    if (daTable) {
      daTable.addEventListener("click", function (e) {
        var btn = e.target && e.target.closest ? e.target.closest("button[data-da-quick]") : null;
        if (!btn || !daTable.contains(btn)) return;
        e.preventDefault();
        var preset = String(btn.getAttribute("data-da-quick") || "").trim();
        if (!preset) return;
        applyDaQuickRange(preset);
      });
    }
    var reset = document.getElementById("da-reset");
    if (reset) {
      reset.addEventListener("click", function () {
        var cmp = document.getElementById("da-compare-on");
        if (cmp) cmp.checked = false;
        state.compareOn = false;
        toggleCompareInputs(false);
        initDateRange();
        var ids = document.getElementById("da-nmids"); if (ids) ids.value = "";
        var b = document.getElementById("da-brands"); if (b) b.value = "";
        var s = document.getElementById("da-subjects"); if (s) s.value = "";
        if (wbDaCatFilter && typeof wbDaCatFilter.clear === "function") wbDaCatFilter.clear(true);
        var t = document.getElementById("da-tags"); if (t) t.value = "";
        var ck = document.getElementById("da-skip-deleted"); if (ck) ck.checked = true;
        var of = document.getElementById("da-order-field");
        var ofBtn = document.getElementById("da-order-field-btn");
        var ofMenu = document.getElementById("da-order-field-menu");
        if (of && ofBtn && ofMenu) setSimpleSelectValue(of, ofBtn, ofMenu, "openCard");
        var om = document.getElementById("da-order-mode");
        var omBtn = document.getElementById("da-order-mode-btn");
        var omMenu = document.getElementById("da-order-mode-menu");
        if (om && omBtn && omMenu) setSimpleSelectValue(om, omBtn, omMenu, "desc");
        var l = document.getElementById("da-limit"); if (l) l.value = "100";
        var o = document.getElementById("da-offset"); if (o) o.value = "0";
        var p = document.getElementById("da-page"); if (p) p.textContent = "";
        state.funnelQueried = false;
        renderIdlePlaceholder();
        setStatus("请先点击查询", false);
      });
    }
    var prev = document.getElementById("da-prev");
    if (prev) prev.addEventListener("click", function () {
      if (state.mode === "trash") return;
      if (!state.funnelQueried) {
        setStatus("请先点击查询", true);
        return;
      }
      var lim = parseInt(((document.getElementById("da-limit") || {}).value || "100"), 10);
      lim = isNaN(lim) ? 100 : Math.max(1, lim);
      var offEl = document.getElementById("da-offset");
      var off = parseInt((offEl && offEl.value) || "0", 10);
      off = isNaN(off) ? 0 : Math.max(0, off - lim);
      if (offEl) offEl.value = String(off);
      loadFunnel();
    });
    var next = document.getElementById("da-next");
    if (next) next.addEventListener("click", function () {
      if (state.mode === "trash") return;
      if (!state.funnelQueried) {
        setStatus("请先点击查询", true);
        return;
      }
      var lim = parseInt(((document.getElementById("da-limit") || {}).value || "100"), 10);
      lim = isNaN(lim) ? 100 : Math.max(1, lim);
      var offEl = document.getElementById("da-offset");
      var off = parseInt((offEl && offEl.value) || "0", 10);
      off = isNaN(off) ? 0 : off + lim;
      if (offEl) offEl.value = String(off);
      loadFunnel();
    });
    var trash = document.getElementById("da-trash");
    if (trash) trash.addEventListener("click", function () { loadTrash(); });
    var del = document.getElementById("da-delete");
    if (del) del.addEventListener("click", doDeleteSelected);
    var all = document.getElementById("da-check-all");
    if (all) {
      all.addEventListener("change", function () {
        var on = !!all.checked;
        document.querySelectorAll("#da-tbody input.da-row-check").forEach(function (x) { x.checked = on; });
      });
    }
    var toggle = document.getElementById("da-toggle-all");
    if (toggle) {
      toggle.addEventListener("click", function () {
        var boxes = Array.prototype.slice.call(document.querySelectorAll("#da-tbody input.da-row-check"));
        if (!boxes.length) return;
        var allOn = boxes.every(function (x) { return x.checked; });
        boxes.forEach(function (x) { x.checked = !allOn; });
        var h = document.getElementById("da-check-all");
        if (h) h.checked = !allOn;
      });
    }
  }

  function init() {
    if (typeof WbSmCategoryFilter !== "undefined") {
      wbDaCatFilter = WbSmCategoryFilter.mount({
        authFetch: authFetch,
        redirectToLogin: redirectToLogin,
        onApply: function () {
          var offEl = document.getElementById("da-offset");
          if (offEl) offEl.value = "0";
          if (state.mode !== "funnel") return;
          state.funnelQueried = false;
          var pg = document.getElementById("da-page");
          if (pg) pg.textContent = "";
          renderIdlePlaceholder();
          setStatus(
            currentSellerSid() ? "类目已更新，请先点击查询" : "请先在左侧栏选择店铺",
            !currentSellerSid()
          );
        },
      });
      wbDaCatFilter.bind();
    }
    bind();
    initDateRange();
    state.funnelQueried = false;
    renderIdlePlaceholder();
    setStatus(
      currentSellerSid() ? "请先点击查询" : "请先在左侧栏选择店铺",
      !currentSellerSid()
    );
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init);
  else init();
})();

