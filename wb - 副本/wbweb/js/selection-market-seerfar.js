/**
 * 选品市场 — Seerfar / WB 热卖搜索（第三方选品）
 * 列表与官网 Bootstrap Table 结构一致：19 列、卢布整数千分位、分页与 loading。
 */
(function () {
  "use strict";

  var API_SF_HOT_SEARCH = "/api/seerfar/wb/search";
  var API_SF_LOGIN = "/api/seerfar/login";
  var API_SF_CREDS = "/api/seerfar/credentials";
  var API_COLLECT_NM_SUBMIT = "/api/collect-nm-queue/submit";
  var SF_BEARER_STORAGE_KEY = "wb_selection_market_sf_bearer_v1";

  function sfPersistBearerToStorage(tok) {
    var t = tok != null ? String(tok).trim() : "";
    if (!t) return;
    try {
      sessionStorage.setItem(SF_BEARER_STORAGE_KEY, t);
    } catch (e) {}
    try {
      localStorage.setItem(SF_BEARER_STORAGE_KEY, t);
    } catch (e2) {}
  }

  function sfClearBearerStorage() {
    try {
      sessionStorage.removeItem(SF_BEARER_STORAGE_KEY);
    } catch (e) {}
    try {
      localStorage.removeItem(SF_BEARER_STORAGE_KEY);
    } catch (e2) {}
  }

  function sfReadBearerFromStorages() {
    try {
      var s = sessionStorage.getItem(SF_BEARER_STORAGE_KEY);
      if (s && String(s).trim()) return String(s).trim();
    } catch (e) {}
    try {
      var l = localStorage.getItem(SF_BEARER_STORAGE_KEY);
      if (l && String(l).trim()) return String(l).trim();
    } catch (e2) {}
    return "";
  }

  function sfWithAuth(req) {
    return typeof WbSession !== "undefined" ? WbSession.withAuth(req) : req;
  }

  /**
   * Seerfar 请求体 categoryIds：一维字符串 id 数组（见官网抓包）。
   * 若手填为旧版嵌套路径 [[a,b],[a,c]]，则展开为去重后的字符串 id 并集。
   */
  function sfNormalizeCategoryIdsForBody(raw) {
    if (raw == null || !Array.isArray(raw) || raw.length === 0) return null;
    var flat = [];
    var i;
    var j;
    var p;
    var seg;
    if (Array.isArray(raw[0])) {
      for (i = 0; i < raw.length; i++) {
        p = raw[i];
        if (!Array.isArray(p)) continue;
        for (j = 0; j < p.length; j++) {
          seg = p[j];
          if (seg != null && String(seg).trim() !== "") flat.push(String(seg).trim());
        }
      }
    } else {
      for (i = 0; i < raw.length; i++) {
        seg = raw[i];
        if (seg != null && String(seg).trim() !== "") flat.push(String(seg).trim());
      }
    }
    var seen = Object.create(null);
    var out = [];
    for (i = 0; i < flat.length; i++) {
      seg = flat[i];
      if (seen[seg]) continue;
      seen[seg] = true;
      out.push(seg);
    }
    return out.length ? out : null;
  }

  function sfDomVal(id) {
    var el = document.getElementById(id);
    return el ? String(el.value || "").trim() : "";
  }

  function sfParseOptionalNumber(s) {
    if (s === "" || s == null) return null;
    var n = Number(s);
    return isFinite(n) ? n : null;
  }

  function sfTokenizeComma(s) {
    return String(s || "")
      .split(/[,，]+/)
      .map(function (x) {
        return x.trim();
      })
      .filter(Boolean);
  }

  function sfTokenizeSkus(s) {
    return String(s || "")
      .split(/[,，\s]+/)
      .map(function (x) {
        return x.trim();
      })
      .filter(Boolean);
  }

  /**
   * 与官网一致：卖家类型决定可见的配送方式；隐藏项取消勾选，避免请求里带上无效组合。
   * data-sf-ful-for: both | crossBorder | local
   */
  function sfPad2(n) {
    return n < 10 ? "0" + n : String(n);
  }

  /**
   * 统计自然月（1–12）对应写入 Seerfar 的 searchDate：该月之下月 1 日（与官网一致）。
   */
  function sfSearchDateValueForStatMonth(y, month1to12) {
    var dt = new Date(y, month1to12, 1);
    return dt.getFullYear() + "-" + sfPad2(dt.getMonth() + 1) + "-" + sfPad2(dt.getDate());
  }

  /**
   * 从当前自然月起往前 12 个月（含当月），新→旧；用于下拉 option。
   */
  function sfBuildLast12StatMonthItems() {
    var now = new Date();
    var items = [];
    var i;
    var d;
    var y;
    var m;
    for (i = 0; i < 12; i++) {
      d = new Date(now.getFullYear(), now.getMonth() - i, 1);
      y = d.getFullYear();
      m = d.getMonth() + 1;
      items.push({
        label: y + "-" + sfPad2(m),
        value: sfSearchDateValueForStatMonth(y, m),
      });
    }
    return items;
  }

  function sfPopulateSearchDateMonthOptions() {
    var og = document.getElementById("sf-search-date-months-og");
    if (!og) return;
    while (og.firstChild) og.removeChild(og.firstChild);
    var items = sfBuildLast12StatMonthItems();
    var i;
    var op;
    for (i = 0; i < items.length; i++) {
      op = document.createElement("option");
      op.value = items[i].value;
      op.textContent = items[i].label;
      og.appendChild(op);
    }
  }

  function sfSyncFulfillmentOptionsToSellerType() {
    var st = sfDomVal("sf-seller-type") || "all";
    document.querySelectorAll(".sf-ful-tag[data-sf-ful-for]").forEach(function (lab) {
      var role = lab.getAttribute("data-sf-ful-for") || "";
      var show =
        st === "all" ||
        role === "both" ||
        (st === "crossBorder" && role === "crossBorder") ||
        (st === "local" && role === "local");
      lab.classList.toggle("d-none", !show);
      var cb = lab.querySelector(".sf-ful-cb");
      if (cb && !show && cb.checked) cb.checked = false;
    });
  }

  /**
   * 与官网 Network 一致：跨境子项映射
   * FBS(国内直发) → FBS_DOMESTIC；FBS(海外仓) → FBS_OVERSEAS；裸 FBS → FBS
   * 仅勾选「FBS」、未勾两个子项时，接口单独传 ["FBS"] 常无结果，与官网「全选 FBS 维度」一致发三项。
   */
  function sfSeerfarFulfillmentApiValues(checkedValues, sellerType) {
    var seen = Object.create(null);
    var out = [];
    var i;
    var v;
    var api;
    var raw = [];
    for (i = 0; i < checkedValues.length; i++) {
      v = String(checkedValues[i] || "").trim();
      if (v) raw.push(v);
    }
    for (i = 0; i < raw.length; i++) {
      v = raw[i];
      api = v;
      if (v === "FBS(国内直发)") api = "FBS_DOMESTIC";
      else if (v === "FBS(海外仓)") api = "FBS_OVERSEAS";
      if (!seen[api]) {
        seen[api] = true;
        out.push(api);
      }
    }
    if (
      sellerType === "crossBorder" &&
      raw.length === 1 &&
      raw[0] === "FBS"
    ) {
      return ["FBS", "FBS_DOMESTIC", "FBS_OVERSEAS"];
    }
    return out;
  }

  /**
   * 与 api_server._wbweb_seerfar_wb_search_body_default 对齐的 search_body 片段，
   * 由后端 _wbweb_deep_merge_dict 与默认合并。
   */
  function buildSfSearchBody(pageNumber, pageSize) {
    var body = {};

    var pmn = sfParseOptionalNumber(sfDomVal("sf-price-min"));
    var pmx = sfParseOptionalNumber(sfDomVal("sf-price-max"));
    if (pmn != null || pmx != null) {
      body.price = { min: pmn, max: pmx };
    }

    var gmn = sfParseOptionalNumber(sfDomVal("sf-margin-min"));
    var gmx = sfParseOptionalNumber(sfDomVal("sf-margin-max"));
    if (gmn != null || gmx != null) {
      body.grossMargin = { min: gmn, max: gmx };
    }

    /* 重量：表单为千克(kg)，与 Seerfar body.weight 一致 */
    var wminKg = sfParseOptionalNumber(sfDomVal("sf-weight-min"));
    var wmaxKg = sfParseOptionalNumber(sfDomVal("sf-weight-max"));
    if (wminKg != null || wmaxKg != null) {
      body.weight = { min: wminKg, max: wmaxKg };
    }

    var st = sfDomVal("sf-seller-type");
    if (st === "local") body.sellerType = 0;
    else if (st === "crossBorder") body.sellerType = 1;
    else if (st === "all") body.sellerType = null;

    var fulfilRaw = [];
    document.querySelectorAll(".sf-ful-cb").forEach(function (cb) {
      if (cb.checked && cb.value) fulfilRaw.push(cb.value);
    });
    body.fulfillment = sfSeerfarFulfillmentApiValues(fulfilRaw, st);

    var snames = sfTokenizeComma(sfDomVal("sf-seller-names"));
    if (snames.length) body.sellerName = snames;

    var bt = parseInt(sfDomVal("sf-brand-type"), 10);
    if (!isFinite(bt)) bt = 0;
    var brands = sfTokenizeComma(sfDomVal("sf-brands"));
    body.brand = { type: bt, brandName: brands };

    var skuTokens = sfTokenizeSkus(sfDomVal("sf-skus"));
    if (skuTokens.length) {
      body.skus = skuTokens.map(function (t) {
        return /^\d+$/.test(t) ? Number(t) : t;
      });
    }

    var tkw = sfTokenizeComma(sfDomVal("sf-title-kw"));
    if (tkw.length) body.titleKeywords = tkw;
    var exkw = sfTokenizeComma(sfDomVal("sf-exclude-kw"));
    if (exkw.length) body.excludeTitleKeywords = exkw;

    /* 日期范围：#sf-search-date 为 select，value 与 seerfar 官网 search-date-range 一致（近30天 = 空串不写 body） */
    var sdate = sfDomVal("sf-search-date");
    if (sdate !== "") body.searchDate = sdate;

    var catRaw = sfDomVal("sf-category-ids");
    if (catRaw !== "") {
      var catParsed = JSON.parse(catRaw);
      var catNorm = sfNormalizeCategoryIdsForBody(catParsed);
      if (catNorm != null) body.categoryIds = catNorm;
    }

    var sortField = sfDomVal("sf-sort-field") || "revenue";
    var sortDir = sfDomVal("sf-sort-dir") || "DESC";
    body.page = {
      pageNumber: pageNumber,
      pageSize: pageSize,
      orders: [{ field: sortField, direction: sortDir }],
    };

    return body;
  }

  /** 卢布整数：千分位空格 + ₽（接口 price/revenue 已为卢布整数） */
  function formatRubWhole(n) {
    if (n == null || n === "") return "—";
    var x = Number(n);
    if (!isFinite(x)) return "—";
    var i = Math.round(x);
    var s = String(Math.abs(i));
    var out = "";
    for (var k = 0; k < s.length; k++) {
      if (k > 0 && (s.length - k) % 3 === 0) out += " ";
      out += s[k];
    }
    return (i < 0 ? "-" : "") + out + "₽";
  }

  function esc(s) {
    return typeof WbWebUtils !== "undefined" && WbWebUtils.esc
      ? WbWebUtils.esc(s)
      : String(s == null ? "" : s)
          .replace(/&/g, "&amp;")
          .replace(/</g, "&lt;")
          .replace(/>/g, "&gt;")
          .replace(/"/g, "&quot;");
  }

  /** 与 seerfar-server index.mjs 解析 WB 商品图字段顺序一致 */
  function sfRowImageUrl(row) {
    if (!row) return "";
    var order = ["imageUrl", "imgUrl", "image", "img"];
    for (var i = 0; i < order.length; i++) {
      var v = row[order[i]];
      if (v != null && String(v).trim() !== "") return String(v).trim();
    }
    return "";
  }

  function sfProductThumbHtml(row, title) {
    var url = sfRowImageUrl(row);
    if (typeof WbWebUtils !== "undefined" && WbWebUtils.productThumbHtml) {
      return WbWebUtils.productThumbHtml(url, title);
    }
    if (!url) {
      return '<div class="wb-product-thumb-wrap wb-product-thumb-wrap--empty flex-shrink-0" aria-hidden="true"></div>';
    }
    var t = url;
    if (typeof WbWebUtils !== "undefined" && WbWebUtils.wbBasketImageUrlForList) {
      t = WbWebUtils.wbBasketImageUrlForList(t);
    }
    var alt = title != null ? String(title) : "";
    if (alt.length > 120) alt = alt.slice(0, 120) + "…";
    return (
      '<div class="wb-product-thumb-wrap flex-shrink-0">' +
      '<img class="wb-product-thumb-img" src="' +
      esc(t) +
      '" alt="' +
      esc(alt || "商品主图") +
      '" loading="lazy" decoding="async" draggable="false" referrerpolicy="no-referrer" />' +
      "</div>"
    );
  }

  function setSfLoading(on) {
    var wrap = document.getElementById("sf-loading");
    if (!wrap) return;
    if (on) {
      wrap.classList.remove("d-none");
      wrap.setAttribute("aria-hidden", "false");
    } else {
      wrap.classList.add("d-none");
      wrap.setAttribute("aria-hidden", "true");
    }
  }

  function updateSfPagination(inner) {
    var info = document.getElementById("sf-pagination-info");
    var sizeLabel = document.getElementById("sf-pagination-size-label");
    var inp = document.getElementById("sf-page-input");
    var curLbl = document.getElementById("sf-page-current-label");
    var prevLi = document.getElementById("sf-page-prev-li");
    var nextLi = document.getElementById("sf-page-next-li");

    var total = inner && inner.total != null ? Number(inner.total) : 0;
    var size = inner && inner.size != null ? Number(inner.size) : 20;
    var cur = inner && inner.current != null ? Number(inner.current) : 1;
    if (!isFinite(total) || total < 0) total = 0;
    if (!isFinite(size) || size < 1) size = 20;
    if (!isFinite(cur) || cur < 1) cur = 1;

    var totalPages = 1;
    if (inner && inner.totalPages != null && isFinite(Number(inner.totalPages))) {
      totalPages = Math.max(1, Number(inner.totalPages));
    } else if (total > 0 && size > 0) {
      totalPages = Math.max(1, Math.ceil(total / size));
    }

    if (info) {
      info.textContent = "共" + total + "条记录,";
    }
    if (sizeLabel) {
      sizeLabel.textContent = String(size);
    }
    if (inp) {
      inp.value = String(cur);
    }
    if (curLbl) {
      curLbl.textContent = String(cur);
    }
    if (prevLi) {
      prevLi.classList.toggle("disabled", cur <= 1);
    }
    if (nextLi) {
      nextLi.classList.toggle("disabled", cur >= totalPages);
    }
  }

  function formatSellerType(v) {
    if (v === 0 || v === "0") return "本土卖家";
    if (v === 1 || v === "1") return "跨境卖家";
    if (v == null || v === "") return "—";
    return esc(String(v));
  }

  function formatFulfillment(arr) {
    if (!arr || !Array.isArray(arr) || arr.length === 0) return "—";
    return esc(arr.join(","));
  }

  function formatCategoryCell(row) {
    var ci = row.categoryInfo;
    var cat = ci && ci.category ? ci.category : null;
    var cn = cat && cat.cnTitle ? String(cat.cnTitle) : "";
    var ru = cat && cat.title ? String(cat.title) : "";
    var pathZh = "";
    var pathRu = "";
    if (ci) {
      if (ci.cnTitlePath) pathZh = String(ci.cnTitlePath);
      if (ci.titlePath) pathRu = String(ci.titlePath);
    }
    var dataTitle = esc(pathZh + (pathRu ? " | " + pathRu : ""));
    var line1 = cn || "—";
    var line2 = ru
      ? '<span class="text-muted multi-text-truncate ps-1 mt-2" style="-webkit-line-clamp:1">' +
        esc(ru) +
        "</span>"
      : "";
    return (
      '<span class="multi-text-truncate ps-1" style="-webkit-line-clamp:1" data-title="' +
      dataTitle +
      '"><a class="category-title" href="javascript:void(0);">' +
      esc(line1) +
      "</a></span>" +
      line2
    );
  }

  function formatUpTimeCell(row) {
    var ms = row.upTime;
    if (ms == null) return "—";
    var d = new Date(Number(ms));
    if (isNaN(d.getTime())) return "—";
    var y = d.getFullYear();
    var m = String(d.getMonth() + 1).padStart(2, "0");
    var day = String(d.getDate()).padStart(2, "0");
    var dateStr = y + "-" + m + "-" + day;
    var days = row.upDays;
    var months = row.upMonths;
    var sub = "";
    if (months != null && months !== "") {
      sub =
        '<br><span class="up-time-info" style="color:grey;" data-title="' +
        esc(String(days != null ? days + " 天" : "")) +
        '" aria-expanded="false">' +
        esc(String(months)) +
        " 个月</span>";
    } else if (days != null) {
      sub =
        '<br><span class="up-time-info" style="color:grey;" aria-expanded="false">' +
        esc(String(days)) +
        " 天</span>";
    }
    return esc(dateStr) + sub;
  }

  function growthBlock(rate) {
    if (rate == null || rate === "") return "";
    var n = Number(rate);
    if (!isFinite(n)) return "";
    var sign = n >= 0 ? "+" : "";
    return (
      '<div class="mt-2" style="color:#47B5A0"><span class="action-link fw-bold" aria-expanded="false">' +
      esc(sign + n + "%") +
      "</span></div>"
    );
  }

  function renderSfRows(records, inner) {
    var tbody = document.getElementById("sf-tbody");
    if (!tbody) return;

    var page = inner && inner.current != null ? Number(inner.current) : 1;
    var size = inner && inner.size != null ? Number(inner.size) : 20;
    if (!isFinite(page) || page < 1) page = 1;
    if (!isFinite(size) || size < 1) size = 20;
    var base = (page - 1) * size;

    if (!records || records.length === 0) {
      tbody.innerHTML =
        '<tr><td colspan="19" class="text-center text-muted py-4">暂无数据</td></tr>';
      syncSfSelectAll(false);
      return;
    }

    var rowsHtml = records.map(function (row, idx) {
      var rank = base + idx + 1;
      var sku = row.sku != null ? String(row.sku) : "";
      var skuTrim = sku.trim();
      var nmDataAttr = /^\d+$/.test(skuTrim) ? skuTrim : "";
      var title = row.title != null ? String(row.title) : "";
      var thumbHtml = sfProductThumbHtml(row, title);
      var brandName = row.brandName != null ? String(row.brandName) : "";
      var sellerName = row.sellerName != null ? String(row.sellerName) : "";
      var priceStr = formatRubWhole(row.price);
      var salesStr = row.sales != null ? esc(String(row.sales)) : "—";
      var revenueStr = formatRubWhole(row.revenue);
      var gm =
        row.grossMargin != null && row.grossMargin !== ""
          ? esc(String(row.grossMargin)) + "%"
          : "—";
      var variantsStr =
        row.variants != null ? esc(String(row.variants)) : "—";
      var reviewCountStr =
        row.reviewCount != null ? esc(String(row.reviewCount)) : "—";
      var ratingStr =
        row.reviewRating != null ? esc(String(row.reviewRating)) : "—";
      var weightStr =
        row.weight != null && row.weight !== "" ? esc(String(row.weight)) : "—";
      var volStr =
        row.volume != null && row.volume !== ""
          ? esc(String(row.volume)) + " L"
          : "—";
      var qaStr =
        row.questionsAndAnswers != null
          ? esc(String(row.questionsAndAnswers))
          : "—";

      return (
        "<tr data-index=\"" +
        idx +
        "\">" +
        "<td class=\"bs-checkbox\" style=\"width: 36px\"><label>" +
        '<input type="checkbox" name="sfSelectItem" data-index="' +
        idx +
        '" data-sf-nm="' +
        esc(nmDataAttr) +
        '" />' +
        "<span></span></label></td>" +
        '<td class="p-0">' +
        esc(String(rank)) +
        "</td>" +
        '<td class="text-center">' +
        '<div class="d-flex align-items-center" style="font-size: 0.7rem;">' +
        '<div class="cursor-pointer position-relative product-img">' +
        thumbHtml +
        "</div>" +
        '<div class="flex-fill ms-2">' +
        '<div class="mb-3 text-start">' +
        '<a href="javascript:void(0)" class="multi-text-truncate product-title" style="max-width:200px;">' +
        esc(title) +
        "</a></div>" +
        '<div class="text-start text-truncate">' +
        "<span>" +
        esc(sku) +
        "</span>" +
        '<span class="ms-1">|&nbsp;</span>' +
        '<a class="cursor-pointer brand-name" data-title="' +
        esc(brandName) +
        '">' +
        esc(brandName || "—") +
        "</a></div></div></div></td>" +
        '<td class="text-start ps-2">' +
        formatCategoryCell(row) +
        "</td>" +
        '<td class="text-nowrap text-end">' +
        priceStr +
        "</td>" +
        '<td class="text-end">' +
        salesStr +
        growthBlock(row.salesRate) +
        "</td>" +
        '<td class="text-nowrap text-end">' +
        revenueStr +
        growthBlock(row.revenueRate) +
        "</td>" +
        '<td class="text-nowrap cursor-pointer text-end">' +
        gm +
        "</td>" +
        '<td class="text-end">' +
        variantsStr +
        "</td>" +
        '<td class="text-end">' +
        reviewCountStr +
        "</td>" +
        '<td class="text-end">' +
        ratingStr +
        "</td>" +
        '<td class="text-nowrap text-end">' +
        formatUpTimeCell(row) +
        "</td>" +
        '<td class="text-nowrap text-end">' +
        weightStr +
        "</td>" +
        '<td class="text-nowrap text-end">' +
        volStr +
        "</td>" +
        '<td class="text-start"><div class="d-flex align-items-center">' +
        '<a class="text-truncate d-inline-block seller-name" style="max-width:120px;" href="javascript:void(0)">' +
        esc(sellerName || "—") +
        "</a></div></td>" +
        '<td class="text-start">' +
        formatSellerType(row.sellerType) +
        "</td>" +
        '<td class="text-start">' +
        formatFulfillment(row.fulfillment) +
        "</td>" +
        '<td class="text-end text-uppercase">' +
        qaStr +
        "</td>" +
        '<td class="text-nowrap">' +
        '<a href="javascript:void(0)" class="action-link" data-sf-act="placeholder">—</a>' +
        "</td></tr>"
      );
    });

    tbody.innerHTML = rowsHtml.join("");
    bindSfRowCheckboxes();
    syncSfSelectAll(false);
  }

  function getSfRowCheckboxes() {
    return document.querySelectorAll('input[name="sfSelectItem"]');
  }

  function syncSfSelectAll(checked) {
    var all = document.getElementById("sf-select-all");
    if (!all) return;
    var boxes = getSfRowCheckboxes();
    if (boxes.length === 0) {
      all.checked = false;
      all.indeterminate = false;
      return;
    }
    var n = 0;
    boxes.forEach(function (b) {
      if (b.checked) n++;
    });
    if (n === 0) {
      all.checked = false;
      all.indeterminate = false;
    } else if (n === boxes.length) {
      all.checked = true;
      all.indeterminate = false;
    } else {
      all.checked = false;
      all.indeterminate = true;
    }
    if (typeof checked === "boolean" && checked && boxes.length) {
      all.checked = true;
      all.indeterminate = false;
    }
  }

  function bindSfRowCheckboxes() {
    getSfRowCheckboxes().forEach(function (cb) {
      cb.addEventListener("change", function () {
        syncSfSelectAll();
      });
    });
  }

  function bindSfSelectAll() {
    var all = document.getElementById("sf-select-all");
    if (!all) return;
    all.addEventListener("change", function () {
      var on = all.checked;
      getSfRowCheckboxes().forEach(function (cb) {
        cb.checked = on;
      });
      all.indeterminate = false;
    });
  }

  function fetchSfHotSearch(page) {
    var tbody = document.getElementById("sf-tbody");
    var current = page != null ? page : 1;
    var size = 20;
    var psz = document.getElementById("sf-page-size");
    if (psz && psz.value) {
      var ps = parseInt(String(psz.value).trim(), 10);
      if (isFinite(ps) && ps > 0) size = ps;
    }

    var bearer = sfDomVal("sf-bearer");
    if (!bearer) {
      if (tbody) {
        tbody.innerHTML =
          '<tr><td colspan="19" class="text-center text-danger py-4">' +
          esc("请先填写 Bearer Token（登录 Seerfar 或手动粘贴）") +
          "</td></tr>";
      }
      updateSfPagination({ total: 0, current: 1, size: size });
      return;
    }

    var search_body;
    try {
      search_body = buildSfSearchBody(current, size);
    } catch (e) {
      if (tbody) {
        tbody.innerHTML =
          '<tr><td colspan="19" class="text-center text-danger py-4">' +
          esc(e && e.message ? e.message : String(e)) +
          "</td></tr>";
      }
      return;
    }

    var payload = {
      seerfar_bearer: bearer,
      search_body: search_body,
    };
    var visitor = sfDomVal("sf-visitor");
    if (visitor) payload.seerfar_visitor_id = visitor;

    setSfLoading(true);
    if (
      tbody &&
      (!tbody.querySelector("tr") ||
        tbody.textContent.indexOf("暂无") >= 0 ||
        tbody.textContent.indexOf("尚无") >= 0 ||
        tbody.textContent.indexOf("加载中") >= 0)
    ) {
      tbody.innerHTML =
        '<tr><td colspan="19" class="text-center text-muted py-4">加载中…</td></tr>';
    }

    var req = {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    };
    fetch(API_SF_HOT_SEARCH, sfWithAuth(req))
      .then(function (r) {
        return r.json().then(function (body) {
          return { okHttp: r.ok, status: r.status, body: body };
        });
      })
      .then(function (pack) {
        setSfLoading(false);
        var root = pack.body;
        if (!pack.okHttp || !root || root.ok === false) {
          var msg =
            root && root.error
              ? String(root.error)
              : "请求失败 HTTP " + pack.status;
          if (root && root.detail) {
            msg = msg + " " + String(root.detail);
          }
          if (tbody) {
            tbody.innerHTML =
              '<tr><td colspan="19" class="text-center text-danger py-4">' +
              esc(msg) +
              "</td></tr>";
          }
          updateSfPagination({ total: 0, current: 1, size: size });
          return;
        }
        if (!root.data || typeof root.data !== "object") {
          if (tbody) {
            tbody.innerHTML =
              '<tr><td colspan="19" class="text-center text-danger py-4">' +
              esc("代理返回缺少 data") +
              "</td></tr>";
          }
          updateSfPagination({ total: 0, current: 1, size: size });
          return;
        }
        var apiData = root.data;
        if (apiData.code != null && Number(apiData.code) !== 200) {
          var biz =
            apiData.msg != null
              ? String(apiData.msg)
              : apiData.message != null
                ? String(apiData.message)
                : "Seerfar 业务错误";
          if (tbody) {
            tbody.innerHTML =
              '<tr><td colspan="19" class="text-center text-danger py-4">' +
              esc(biz) +
              "</td></tr>";
          }
          updateSfPagination({ total: 0, current: 1, size: size });
          return;
        }
        var pageBlock = apiData.data;
        if (!pageBlock || typeof pageBlock !== "object" || !Array.isArray(pageBlock.records)) {
          if (tbody) {
            tbody.innerHTML =
              '<tr><td colspan="19" class="text-center text-danger py-4">' +
              esc("Seerfar 响应中缺少 data.records（与抓包结构不一致时可再对齐字段）") +
              "</td></tr>";
          }
          updateSfPagination({ total: 0, current: 1, size: size });
          return;
        }
        var records = pageBlock.records;
        var inner = {
          records: records,
          total: pageBlock.total != null ? pageBlock.total : records.length,
          current:
            pageBlock.current != null
              ? pageBlock.current
              : pageBlock.pageNumber != null
                ? pageBlock.pageNumber
                : current,
          size:
            pageBlock.size != null
              ? pageBlock.size
              : pageBlock.pageSize != null
                ? pageBlock.pageSize
                : size,
          totalPages: pageBlock.totalPages != null ? pageBlock.totalPages : pageBlock.pages,
        };
        updateSfPagination(inner);
        renderSfRows(records, inner);
      })
      .catch(function (e) {
        setSfLoading(false);
        if (tbody) {
          tbody.innerHTML =
            '<tr><td colspan="19" class="text-center text-danger py-4">' +
            esc(e && e.message ? e.message : String(e)) +
            "</td></tr>";
        }
      });
  }

  function sfSetStatusLine(text) {
    var st = document.getElementById("sf-status");
    if (st) st.textContent = text != null ? String(text) : "";
  }

  function sfRestoreBearerFromStorage() {
    var inp = document.getElementById("sf-bearer");
    if (!inp || String(inp.value || "").trim() !== "") return;
    var s = sfReadBearerFromStorages();
    if (s) inp.value = s;
  }

  function sfFetchCredsFromServer(done) {
    var req = { method: "GET", headers: {} };
    fetch(API_SF_CREDS, sfWithAuth(req))
      .then(function (r) {
        return r.json().then(function (body) {
          return { okHttp: r.ok, status: r.status, body: body };
        });
      })
      .then(function (pack) {
        if (!pack.okHttp || !pack.body || !pack.body.ok) {
          if (done) done(false);
          return;
        }
        var b = pack.body;
        var em = document.getElementById("sf-email");
        var pw = document.getElementById("sf-password");
        var br = document.getElementById("sf-bearer");
        var vi = document.getElementById("sf-visitor");
        if (em != null && b.login_name) em.value = b.login_name;
        if (pw != null && b.password != null) pw.value = b.password;
        if (br != null && b.bearer_token) {
          br.value = b.bearer_token;
          sfPersistBearerToStorage(b.bearer_token);
        }
        if (vi != null && b.visitor_id) vi.value = b.visitor_id;
        var had =
          !!(b.login_name && String(b.login_name).trim()) ||
          !!(b.password && String(b.password)) ||
          !!(b.bearer_token && String(b.bearer_token).trim()) ||
          !!(b.visitor_id && String(b.visitor_id).trim());
        if (had) {
          sfSetStatusLine("已从数据库恢复当前账号保存的 Seerfar 凭据。");
        }
        if (done) done(true);
      })
      .catch(function () {
        if (done) done(false);
      });
  }

  function sfSaveCredsToServer(done) {
    var email = sfDomVal("sf-email");
    var pwdEl = document.getElementById("sf-password");
    var pwd = pwdEl ? String(pwdEl.value || "") : "";
    var bearer = sfDomVal("sf-bearer");
    var visitor = sfDomVal("sf-visitor");
    var req = {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        login_name: email,
        password: pwd,
        bearer_token: bearer,
        visitor_id: visitor,
      }),
    };
    fetch(API_SF_CREDS, sfWithAuth(req))
      .then(function (r) {
        return r.json().then(function (body) {
          return { okHttp: r.ok, status: r.status, body: body };
        });
      })
      .then(function (pack) {
        var ok = !!(pack.okHttp && pack.body && pack.body.ok);
        var err =
          pack.body && pack.body.error
            ? String(pack.body.error)
            : !pack.okHttp
              ? "HTTP " + pack.status
              : "保存失败";
        if (done) done(ok, ok ? "" : err);
      })
      .catch(function (e) {
        if (done) done(false, e && e.message ? e.message : String(e));
      });
  }

  function sfGetSelectedNmIdsFromTable() {
    var out = [];
    var seen = Object.create(null);
    getSfRowCheckboxes().forEach(function (cb) {
      if (!cb || !cb.checked) return;
      var s = cb.getAttribute("data-sf-nm");
      s = s != null ? String(s).trim() : "";
      if (!/^\d+$/.test(s)) return;
      if (seen[s]) return;
      seen[s] = true;
      out.push(parseInt(s, 10));
    });
    return out;
  }

  function bindSfEnqueueCollectBtn() {
    var b = document.getElementById("sf-enqueue-collect-btn");
    if (!b) return;
    b.addEventListener("click", function () {
      var ids = sfGetSelectedNmIdsFromTable();
      if (!ids.length) {
        sfSetStatusLine("请先在表格中勾选要加入列队的商品（需有效 nmId / SKU）。");
        alert("请先勾选要加入列队的商品");
        return;
      }
      var prev = b.textContent;
      b.disabled = true;
      b.textContent = "提交中…";
      var req = {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ nm_ids: ids, source: "seerfar_web" }),
      };
      fetch(API_COLLECT_NM_SUBMIT, sfWithAuth(req))
        .then(function (r) {
          return r.json().then(function (body) {
            return { okHttp: r.ok, status: r.status, body: body };
          });
        })
        .then(function (pack) {
          b.disabled = false;
          b.textContent = prev;
          var root = pack.body;
          if (!pack.okHttp || !root || !root.ok) {
            var msg =
              root && root.error
                ? String(root.error)
                : "请求失败 HTTP " + pack.status;
            sfSetStatusLine("加入采集列队失败：" + msg);
            alert(msg);
            return;
          }
          sfSetStatusLine(
            "已提交 " +
              ids.length +
              " 个 nm 到服务器。请在桌面「采集管理」点「刷新列队」拉取本任务。"
          );
          alert(
            "已加入采集列队（任务 id：" +
              (root.task_id != null ? root.task_id : "?") +
              "）。请在桌面「采集管理」点击「刷新列队」同步后再「开始采集」。"
          );
        })
        .catch(function (e) {
          b.disabled = false;
          b.textContent = prev;
          var m = e && e.message ? e.message : String(e);
          sfSetStatusLine("提交失败：" + m);
          alert(m);
        });
    });
  }

  function bindSfBearerInputPersist() {
    var inp = document.getElementById("sf-bearer");
    if (!inp) return;
    inp.addEventListener("blur", function () {
      var v = String(inp.value || "").trim();
      if (v) sfPersistBearerToStorage(v);
      else sfClearBearerStorage();
    });
  }

  function bindSfSaveCredsBtn() {
    var b = document.getElementById("sf-save-creds-btn");
    if (!b) return;
    b.addEventListener("click", function () {
      var prev = b.textContent;
      b.disabled = true;
      b.textContent = "保存中…";
      sfSaveCredsToServer(function (ok, err) {
        b.disabled = false;
        b.textContent = prev;
        if (ok) {
          sfPersistBearerToStorage(sfDomVal("sf-bearer"));
          sfSetStatusLine("已保存到数据库（与当前采集台登录账号绑定）。");
        } else {
          sfSetStatusLine("保存失败：" + err);
          alert("保存失败：" + err);
        }
      });
    });
  }

  function bindSfLogin() {
    var btn = document.getElementById("sf-login-btn");
    if (!btn) return;
    btn.addEventListener("click", function () {
      var email = sfDomVal("sf-email");
      var pwdEl = document.getElementById("sf-password");
      var pwd = pwdEl ? String(pwdEl.value || "").trim() : "";
      if (!email || !pwd) {
        sfSetStatusLine("请填写邮箱（或手机号）与密码后再登录。");
        alert("请填写邮箱（或手机号）与密码");
        return;
      }
      var bearerInp = document.getElementById("sf-bearer");
      var prevText = btn.textContent;
      btn.disabled = true;
      btn.textContent = "登录中…";
      sfSetStatusLine("正在请求本机代理登录 Seerfar…");

      var req = {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ login_name: email, password: pwd }),
      };
      fetch(API_SF_LOGIN, sfWithAuth(req))
        .then(function (r) {
          return r.json().then(function (body) {
            return { okHttp: r.ok, status: r.status, body: body };
          });
        })
        .then(function (pack) {
          btn.disabled = false;
          btn.textContent = prevText;
          var root = pack.body;
          if (!pack.okHttp || !root || root.ok === false) {
            var msg =
              root && root.error
                ? String(root.error)
                : "请求失败 HTTP " + pack.status;
            if (root && root.need_captcha) {
              msg += "（需滑动验证：请到 seerfar.cn 官网登录后，将 Bearer Token 手动粘贴到右侧输入框）";
            }
            sfSetStatusLine(msg);
            alert(msg);
            return;
          }
          var tok = root.token != null ? String(root.token).trim() : "";
          if (!tok) {
            sfSetStatusLine("登录成功但未返回 token，请手动粘贴 Token。");
            alert("登录成功但未返回 token");
            return;
          }
          if (bearerInp) bearerInp.value = tok;
          sfPersistBearerToStorage(tok);
          sfSetStatusLine("登录成功，正在写入数据库…");
          sfSaveCredsToServer(function (ok, err) {
            if (ok) {
              sfSetStatusLine("登录成功，Token 已填入并已保存到数据库；可点「搜索」。");
            } else {
              sfSetStatusLine(
                "登录成功，Token 已填入；保存数据库失败：" + err + "（可点「保存凭据到数据库」重试）"
              );
            }
          });
        })
        .catch(function (e) {
          btn.disabled = false;
          btn.textContent = prevText;
          var m = e && e.message ? e.message : String(e);
          sfSetStatusLine("登录请求失败：" + m);
          alert("登录请求失败：" + m);
        });
    });
  }

  function bindSfActions() {
    sfPopulateSearchDateMonthOptions();
    sfFetchCredsFromServer(function () {
      sfRestoreBearerFromStorage();
    });
    bindSfBearerInputPersist();
    bindSfLogin();
    bindSfSaveCredsBtn();
    bindSfEnqueueCollectBtn();

    var form = document.getElementById("sf-filters");
    if (form) {
      form.addEventListener("submit", function (e) {
        e.preventDefault();
        fetchSfHotSearch(1);
      });
    }

    var searchBtn = document.getElementById("sf-search-btn");
    if (searchBtn) {
      searchBtn.addEventListener("click", function () {
        fetchSfHotSearch(1);
      });
    }

    var sellerTypeSel = document.getElementById("sf-seller-type");
    if (sellerTypeSel) {
      sellerTypeSel.addEventListener("change", sfSyncFulfillmentOptionsToSellerType);
      sfSyncFulfillmentOptionsToSellerType();
    }
    window.sfSyncFulfillmentOptionsToSellerType = sfSyncFulfillmentOptionsToSellerType;

    var prev = document.getElementById("sf-page-prev");
    var next = document.getElementById("sf-page-next");
    var jump = document.getElementById("sf-page-jump");
    var inp = document.getElementById("sf-page-input");

    function readState() {
      var info = document.getElementById("sf-pagination-info");
      var total = 0;
      if (info && info.textContent) {
        var m = info.textContent.match(/共(\d+)条/);
        if (m) total = parseInt(m[1], 10);
      }
      var size = 20;
      var sl = document.getElementById("sf-pagination-size-label");
      if (sl && sl.textContent) {
        var sz = parseInt(sl.textContent.trim(), 10);
        if (isFinite(sz) && sz > 0) size = sz;
      }
      var cur = 1;
      if (inp && inp.value) {
        var c = parseInt(String(inp.value).trim(), 10);
        if (isFinite(c) && c > 0) cur = c;
      }
      var totalPages =
        total > 0 && size > 0 ? Math.max(1, Math.ceil(total / size)) : 1;
      return { total: total, size: size, current: cur, totalPages: totalPages };
    }

    if (prev) {
      prev.addEventListener("click", function (e) {
        e.preventDefault();
        var st = readState();
        if (st.current <= 1) return;
        fetchSfHotSearch(st.current - 1);
      });
    }
    if (next) {
      next.addEventListener("click", function (e) {
        e.preventDefault();
        var st = readState();
        if (st.current >= st.totalPages) return;
        fetchSfHotSearch(st.current + 1);
      });
    }
    if (jump && inp) {
      jump.addEventListener("click", function (e) {
        e.preventDefault();
        var st = readState();
        var p = parseInt(String(inp.value).trim(), 10);
        if (!isFinite(p) || p < 1) p = 1;
        if (p > st.totalPages) p = st.totalPages;
        fetchSfHotSearch(p);
      });
    }

    bindSfSelectAll();
  }

  document.addEventListener("DOMContentLoaded", function () {
    bindSfActions();
  });
})();
