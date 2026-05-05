/**
 * 批量列队发布：浏览器持 Token 直连 Wildberries（建卡 / 列表 / 价折 / 库存 / 挂图）。
 * 依赖服务端 /api/excel-tasks/publish-prep、publish-assemble、publish-finish 组装资料与落库。
 */
(function () {
  "use strict";

  var CARDS_LIST_URL = "https://content-api.wildberries.ru/content/v2/get/cards/list";
  var CARDS_UPLOAD_URL = "https://content-api.wildberries.ru/content/v2/cards/upload";
  var PRICES_UPLOAD_TASK_URL =
    "https://discounts-prices-api.wildberries.ru/api/v2/upload/task";
  var MARKETPLACE_API_BASE = "https://marketplace-api.wildberries.ru";
  var MEDIA_SAVE_URL = "https://content-api.wildberries.ru/content/v3/media/save";

  function wbAuthHeaders(token) {
    var t = String(token || "").trim();
    var auth = t.indexOf("eyJ") === 0 ? "Bearer " + t : "ApiKey " + t;
    return {
      "Content-Type": "application/json",
      Authorization: auth,
    };
  }

  function sleepMs(ms) {
    return new Promise(function (resolve) {
      setTimeout(resolve, ms);
    });
  }

  function normalizeVendorCode(s) {
    return String(s || "")
      .trim()
      .normalize("NFKC");
  }

  function directVendorStrings(d) {
    if (!d || typeof d !== "object") return [];
    var out = [];
    var keys = [
      "vendorCode",
      "vendor_code",
      "supplierVendorCode",
      "supplierArticle",
      "article",
      "articleNumber",
    ];
    for (var ki = 0; ki < keys.length; ki++) {
      var v = d[keys[ki]];
      if (v == null) continue;
      var t = String(v).trim();
      if (t) out.push(t);
    }
    var skus = d.skus;
    if (Array.isArray(skus)) {
      for (var i = 0; i < skus.length; i++) {
        var x = skus[i];
        if (x == null) continue;
        var s = String(x).trim();
        if (s) out.push(s);
      }
    } else if (d.sku != null) {
      var s2 = String(d.sku).trim();
      if (s2) out.push(s2);
    }
    return out;
  }

  function vendorStringMatchesWant(code, want) {
    var w = normalizeVendorCode(want);
    var t = normalizeVendorCode(code);
    if (!w || !t) return false;
    if (t === w) return true;
    if (/^\d+$/.test(t) && /^\d+$/.test(w)) {
      try {
        if (parseInt(t, 10) === parseInt(w, 10)) return true;
      } catch (e) {}
    }
    if (t.indexOf(w + "-") === 0 || t.indexOf(w + "_") === 0) return true;
    return false;
  }

  function vendorStringsMatchWant(strings, want) {
    for (var i = 0; i < strings.length; i++) {
      if (vendorStringMatchesWant(strings[i], want)) return true;
    }
    return false;
  }

  function extractNmIdFromListCard(card, wantVendor) {
    if (!card || typeof card !== "object") return null;
    var parentNm = null;
    for (var pi = 0; pi < 2; pi++) {
      var k = pi === 0 ? "nmID" : "nmId";
      if (!(k in card)) continue;
      try {
        parentNm = parseInt(String(card[k]), 10);
        if (!isNaN(parentNm)) break;
      } catch (e) {}
      parentNm = null;
    }
    var arrKeys = ["sizes", "nomenclatures", "variants"];
    for (var ai = 0; ai < arrKeys.length; ai++) {
      var arr = card[arrKeys[ai]];
      if (!Array.isArray(arr)) continue;
      for (var ri = 0; ri < arr.length; ri++) {
        var row = arr[ri];
        if (!row || typeof row !== "object") continue;
        if (!vendorStringsMatchWant(directVendorStrings(row), wantVendor)) continue;
        for (var ki = 0; ki < 2; ki++) {
          var kk = ki === 0 ? "nmID" : "nmId";
          if (!(kk in row)) continue;
          try {
            var n = parseInt(String(row[kk]), 10);
            if (!isNaN(n) && n > 0) return n;
          } catch (e2) {}
        }
        if (parentNm != null && !isNaN(parentNm)) return parentNm;
      }
    }
    if (vendorStringsMatchWant(directVendorStrings(card), wantVendor)) {
      return parentNm;
    }
    return null;
  }

  function cardMatchesVendorInListItem(card, wantVendor) {
    if (!card || typeof card !== "object") return false;
    if (vendorStringsMatchWant(directVendorStrings(card), wantVendor)) return true;
    var arrKeys = ["sizes", "nomenclatures", "variants"];
    for (var ai = 0; ai < arrKeys.length; ai++) {
      var arr = card[arrKeys[ai]];
      if (!Array.isArray(arr)) continue;
      for (var ri = 0; ri < arr.length; ri++) {
        var row = arr[ri];
        if (row && vendorStringsMatchWant(directVendorStrings(row), wantVendor)) return true;
      }
    }
    return false;
  }

  function jsonObjContainsNmId(obj, target) {
    if (obj == null) return false;
    if (Array.isArray(obj)) {
      for (var i = 0; i < obj.length; i++) {
        if (jsonObjContainsNmId(obj[i], target)) return true;
      }
      return false;
    }
    if (typeof obj !== "object") return false;
    var v = obj.nmID != null ? obj.nmID : obj.nmId;
    if (v != null) {
      try {
        if (parseInt(String(v), 10) === target) return true;
      } catch (e) {}
    }
    for (var k in obj) {
      if (Object.prototype.hasOwnProperty.call(obj, k) && jsonObjContainsNmId(obj[k], target))
        return true;
    }
    return false;
  }

  function pickCardWithNmId(rows, target) {
    for (var i = 0; i < rows.length; i++) {
      var card = rows[i];
      if (card && typeof card === "object" && jsonObjContainsNmId(card, target)) return card;
    }
    return null;
  }

  /**
   * 与 wb_api._cards_from_wb_get_cards_list_body 对齐：网关/版本可能返回
   * 顶层 cards、data 为分组数组（每项含嵌套 cards[]）、或 data.{cards,products,items}。
   * 仅认 data 为数组即卡片会在分组格式下把「类目桶」误当卡片，导致货号永远匹配不到。
   */
  function cardsFromGetCardsListBody(out) {
    if (!out || typeof out !== "object") return [];
    var top = out.cards;
    if (Array.isArray(top)) return top;
    var data = out.data;
    if (Array.isArray(data)) {
      if (!data.length) return [];
      var acc = [];
      for (var gi = 0; gi < data.length; gi++) {
        var x = data[gi];
        if (!x || typeof x !== "object") continue;
        var inner = x.cards;
        if (Array.isArray(inner) && inner.length) {
          for (var ij = 0; ij < inner.length; ij++) acc.push(inner[ij]);
        }
      }
      if (acc.length) return acc;
      return data;
    }
    if (data && typeof data === "object") {
      var dk = ["cards", "products", "items", "nomenclatures"];
      for (var ki = 0; ki < dk.length; ki++) {
        var arr = data[dk[ki]];
        if (Array.isArray(arr)) return arr;
      }
    }
    return [];
  }

  function cursorFromGetCardsListBody(out) {
    if (!out || typeof out !== "object") return null;
    var c = out.cursor;
    if (c && typeof c === "object") return c;
    var data = out.data;
    if (data && typeof data === "object" && !Array.isArray(data)) {
      var c2 = data.cursor;
      if (c2 && typeof c2 === "object") return c2;
    }
    return null;
  }

  async function getProductList(token, opts) {
    var limit = (opts && opts.limit) || 100;
    var cursorNext = opts && opts.cursor_next != null ? opts.cursor_next : null;
    var textSearch = opts && opts.text_search != null ? opts.text_search : null;
    var withPhoto = opts && opts.with_photo != null ? opts.with_photo : -1;
    var sortAscending = opts && opts.sort_ascending;
    var flt = {};
    if (withPhoto != null) flt.withPhoto = withPhoto;
    if (textSearch && String(textSearch).trim()) flt.textSearch = String(textSearch).trim();
    var body = {
      settings: {
        cursor: cursorNext || { limit: limit },
        filter: flt,
        sort: { ascending: !!sortAscending },
      },
    };
    /* 429 时指数退避重试：WB 的 "per seller global limiter" 在短时间内多次 cards/list
       很容易触发，之前是单次失败直接 break，导致剩余待匹配 vendor 全部落空。*/
    var backoffs = [3000, 6000, 12000];
    var r, raw, httpStatus;
    for (var attI = 0; attI < backoffs.length + 1; attI++) {
      r = await fetch(CARDS_LIST_URL, {
        method: "POST",
        headers: wbAuthHeaders(token),
        body: JSON.stringify(body),
      });
      raw = await r.text();
      httpStatus = r.status;
      if (httpStatus !== 429) break;
      if (attI >= backoffs.length) break;
      await sleepMs(backoffs[attI]);
    }
    var parsed = null;
    try {
      parsed = raw ? JSON.parse(raw) : {};
    } catch (e) {
      return {
        success: false,
        data: [],
        cursor: null,
        error: "响应非 JSON",
        http_status: httpStatus,
      };
    }
    var cards = cardsFromGetCardsListBody(parsed);
    var cursor = cursorFromGetCardsListBody(parsed);
    if (!r.ok) {
      return {
        success: false,
        data: [],
        cursor: null,
        error: "HTTP " + httpStatus + ": " + raw.slice(0, 800),
        http_status: httpStatus,
      };
    }
    return {
      success: true,
      data: cards,
      cursor: cursor,
      error: "",
      http_status: httpStatus,
    };
  }

  async function findSellerCardByNm(token, nmId, maxPages) {
    var target = parseInt(String(nmId), 10);
    if (isNaN(target) || target <= 0) return { card: null, err: "nmID 无效" };
    var mp = Math.max(1, parseInt(String(maxPages || 20), 10) || 20);

    async function paginateFind(withPhoto) {
      var cursorNext = null;
      var lastErr = "";
      for (var pg = 0; pg < mp; pg++) {
        var result = await getProductList(token, {
          limit: 100,
          cursor_next: cursorNext,
          with_photo: withPhoto,
        });
        if (!result.success) {
          lastErr = result.error || "获取商品列表失败";
          return { card: null, err: lastErr };
        }
        var rows = result.data || [];
        var hit = pickCardWithNmId(rows, target);
        if (hit) return { card: hit, err: "" };
        if (!rows.length) break;
        var cur = result.cursor || {};
        if (!cur || typeof cur !== "object") break;
        var nmC = cur.nmID != null ? cur.nmID : cur.nmId;
        var ua = cur.updatedAt;
        if (nmC == null && ua == null) break;
        cursorNext = { limit: 100, nmID: nmC, updatedAt: ua };
      }
      return { card: null, err: "" };
    }

    var rTs = await getProductList(token, {
      limit: 100,
      cursor_next: null,
      text_search: String(target),
      with_photo: -1,
    });
    if (rTs.success) {
      var hit0 = pickCardWithNmId(rTs.data || [], target);
      if (hit0) return { card: hit0, err: "" };
    }
    for (var wp = 0; wp < 2; wp++) {
      var withP = wp === 0 ? 1 : 0;
      var pr = await paginateFind(withP);
      if (pr.card) return pr;
      if (pr.err) return { card: null, err: pr.err };
    }
    return {
      card: null,
      err:
        "未在卖家商品列表中找到 nmID=" +
        target +
        "（已尝试 textSearch 与 withPhoto=1/0 分页，每类最多 " +
        mp +
        " 页）",
    };
  }

  function inferExcelTaskPrefix(vendors) {
    if (!vendors || !vendors.length) return "";
    var v0 = String(vendors[0] || "").trim();
    if (v0.indexOf("_") >= 0) {
      var cand = v0.split("_", 1)[0].trim();
      if (cand) {
        var ok = true;
        for (var i = 0; i < vendors.length; i++) {
          if (String(vendors[i] || "").trim().indexOf(cand + "_") !== 0) {
            ok = false;
            break;
          }
        }
        if (ok) return cand.slice(0, 64);
      }
    }
    var lcp = v0;
    for (var j = 1; j < vendors.length; j++) {
      var s = String(vendors[j] || "").trim();
      var k = 0;
      var m = Math.min(lcp.length, s.length);
      while (k < m && lcp.charAt(k) === s.charAt(k)) k++;
      lcp = lcp.slice(0, k);
      if (!lcp) break;
    }
    lcp = lcp.replace(/_+$/, "");
    while (lcp.length && /\d/.test(lcp.charAt(lcp.length - 1))) {
      lcp = lcp.slice(0, -1);
    }
    lcp = lcp.replace(/_+$/, "").trim();
    return lcp.slice(0, 64);
  }

  function excelTextSearchCandidates(vendors) {
    var cands = [];
    var seenQ = {};
    function addQ(q) {
      var t = String(q || "").trim();
      if (!t || seenQ[t]) return;
      seenQ[t] = true;
      cands.push(t.slice(0, 64));
    }
    var prefix = inferExcelTaskPrefix(vendors);
    if (prefix && prefix.length >= 6) {
      addQ(prefix);
      if (prefix.length >= 8) addQ(prefix.slice(-8));
    }
    for (var i = 0; i < Math.min(2, vendors.length); i++) {
      var v0s = String(vendors[i] || "").trim();
      if (!v0s) continue;
      addQ(v0s);
      if (v0s.indexOf("_") >= 0) {
        var head = v0s.split("_", 1)[0].trim();
        if (head) {
          addQ(head);
          if (head.length >= 8) addQ(head.slice(-8));
        }
      }
    }
    return cands.slice(0, 3);
  }

  async function resolveVendorCodesUnifiedListScan(token, vendorCodes, cfg, deadlineMs) {
    var uniq = [];
    var seen = {};
    for (var i = 0; i < vendorCodes.length; i++) {
      var s = String(vendorCodes[i] || "").trim();
      if (!s || seen[s]) continue;
      seen[s] = true;
      uniq.push(s);
    }
    var remaining = {};
    for (var u = 0; u < uniq.length; u++) remaining[uniq[u]] = true;
    var found = {};
    var maxPg = Math.max(1, Math.min(50, parseInt(String(cfg.unified_list_max_pages || 5), 10) || 5));
    var cursor = null;
    var pagesDone = 0;
    var lastErr = "";

    function pastDeadline() {
      return deadlineMs != null && Date.now() >= deadlineMs;
    }

    var preCands = excelTextSearchCandidates(uniq);
    for (var qi = 0; qi < preCands.length; qi++) {
      var keys = Object.keys(remaining);
      if (!keys.length) break;
      if (pastDeadline()) {
        lastErr = "nmID 查找超时";
        return { found: found, pagesDone: pagesDone, listErr: lastErr };
      }
      var q = preCands[qi];
      var r0 = await getProductList(token, {
        limit: 100,
        cursor_next: null,
        text_search: q,
        with_photo: -1,
      });
      if (!r0.success) {
        lastErr = String(r0.error || lastErr || "list failed");
        /* 429 已在 getProductList 里指数退避重试过 3 次仍失败，这里继续下一种查询策略，
           不直接 break，避免剩余 vendor 全部因为一次限流就落空。*/
        continue;
      }
      var cards0 = r0.data || [];
      for (var ci = 0; ci < cards0.length; ci++) {
        var c = cards0[ci];
        if (!c || typeof c !== "object") continue;
        for (var ri = 0; ri < keys.length; ri++) {
          var v = keys[ri];
          if (!remaining[v]) continue;
          var nmHit = extractNmIdFromListCard(c, v);
          if (nmHit != null) {
            found[v] = { nmId: nmHit, card: c };
            delete remaining[v];
          }
        }
      }
    }

    var remKeys = Object.keys(remaining);
    var fallbackMaxPg = maxPg;
    if (remKeys.length && remKeys.length <= 3) fallbackMaxPg = Math.min(maxPg, 2);

    for (var pg = 0; pg < fallbackMaxPg; pg++) {
      remKeys = Object.keys(remaining);
      if (!remKeys.length) break;
      if (pastDeadline()) {
        lastErr = "nmID 查找超时";
        break;
      }
      var r = await getProductList(token, {
        limit: 100,
        cursor_next: cursor,
        text_search: null,
        with_photo: -1,
      });
      pagesDone = pg + 1;
      if (!r.success) {
        lastErr = String(r.error || "list failed");
        break;
      }
      var cards = r.data || [];
      for (var cj = 0; cj < cards.length; cj++) {
        var c2 = cards[cj];
        if (!c2 || typeof c2 !== "object") continue;
        remKeys = Object.keys(remaining);
        for (var rk = 0; rk < remKeys.length; rk++) {
          var v2 = remKeys[rk];
          if (!remaining[v2]) continue;
          var nmHit2 = extractNmIdFromListCard(c2, v2);
          if (nmHit2 != null) {
            found[v2] = { nmId: nmHit2, card: c2 };
            delete remaining[v2];
          }
        }
      }
      remKeys = Object.keys(remaining);
      if (!remKeys.length) break;
      cursor = r.cursor;
      if (!cards.length || !cursor) break;
    }

    return { found: found, pagesDone: pagesDone, listErr: lastErr };
  }

  function cardsUploadBodyHasError(body) {
    if (!body || typeof body !== "object") return { bad: false, msg: "" };
    if (body.error === true)
      return { bad: true, msg: String(body.errorText || body.message || JSON.stringify(body)).slice(0, 2000) };
    var data = body.data;
    if (data && typeof data === "object" && data.error === true)
      return { bad: true, msg: String(data.errorText || JSON.stringify(data)).slice(0, 2000) };
    return { bad: false, msg: "" };
  }

  function cardsUploadBusinessNotices(body) {
    var lines = [];
    var blocking = false;
    if (!body || typeof body !== "object") return { lines: lines, blocking: blocking };
    function consumeAe(ae, prefix) {
      if (ae == null) return;
      if (Array.isArray(ae) && ae.length === 0) return;
      if (typeof ae === "object" && !Array.isArray(ae)) {
        try {
          if (Object.keys(ae).length === 0) return;
        } catch (eKeys) {}
      }
      blocking = true;
      if (typeof ae === "object" && !Array.isArray(ae)) {
        for (var k in ae) {
          if (Object.prototype.hasOwnProperty.call(ae, k)) lines.push(prefix + "[" + k + "]: " + ae[k]);
        }
      } else {
        try {
          lines.push(prefix + ": " + JSON.stringify(ae).slice(0, 3500));
        } catch (e) {
          lines.push(prefix + ": " + String(ae).slice(0, 3500));
        }
      }
    }
    if (typeof body.errorText === "string" && body.errorText.trim()) {
      lines.push("errorText: " + body.errorText.trim());
      blocking = true;
    }
    consumeAe(body.additionalErrors, "additionalErrors");
    var data = body.data;
    if (data && typeof data === "object") {
      if (typeof data.errorText === "string" && data.errorText.trim()) {
        lines.push("data.errorText: " + data.errorText.trim());
        blocking = true;
      }
      consumeAe(data.additionalErrors, "data.additionalErrors");
    }
    return { lines: lines, blocking: blocking };
  }

  async function contentCardsUpload(token, payload) {
    var r = await fetch(CARDS_UPLOAD_URL, {
      method: "POST",
      headers: wbAuthHeaders(token),
      body: JSON.stringify(payload),
    });
    var raw = await r.text();
    var httpStatus = r.status;
    var body = null;
    try {
      body = raw ? JSON.parse(raw) : {};
    } catch (e) {
      return {
        success: false,
        data: null,
        error: "cards/upload 响应非 JSON: " + raw.slice(0, 400),
        http_status: httpStatus,
        raw: raw,
      };
    }
    if (!r.ok) {
      return {
        success: false,
        data: body,
        error: "HTTP " + httpStatus + ": " + raw.slice(0, 1200),
        http_status: httpStatus,
        raw: raw,
      };
    }
    var he = cardsUploadBodyHasError(body);
    if (he.bad) {
      return {
        success: false,
        data: body,
        error: he.msg || "cards/upload 返回错误",
        http_status: httpStatus,
        raw: raw,
      };
    }
    var bn = cardsUploadBusinessNotices(body);
    if (bn.blocking) {
      var joined = bn.lines.join(" | ").slice(0, 2000);
      return {
        success: false,
        data: body,
        error: "cards/upload 返回业务校验信息: " + joined,
        http_status: httpStatus,
        raw: raw,
      };
    }
    return { success: true, data: body, error: "", http_status: httpStatus, raw: raw };
  }

  function pricesAlreadySet(parsed) {
    if (!parsed || typeof parsed !== "object") return false;
    var et = String(parsed.errorText || "").toLowerCase();
    if (et.indexOf("specified prices and discounts are already set") >= 0) return true;
    return et.indexOf("already set") >= 0 && et.indexOf("price") >= 0 && et.indexOf("discount") >= 0;
  }

  async function discountsPricesUploadTaskChunk(token, goods) {
    var r = await fetch(PRICES_UPLOAD_TASK_URL, {
      method: "POST",
      headers: wbAuthHeaders(token),
      body: JSON.stringify({ data: goods }),
    });
    var raw = await r.text();
    var httpStatus = r.status;
    var out = null;
    try {
      out = raw ? JSON.parse(raw) : {};
    } catch (e) {
      return { success: false, error: "价折响应非 JSON", http_status: httpStatus };
    }
    if (out && out.error === true) {
      if (pricesAlreadySet(out)) return { success: true, error: "", http_status: httpStatus };
      return {
        success: false,
        error: String(out.errorText || JSON.stringify(out)).slice(0, 2000),
        http_status: httpStatus,
      };
    }
    if (!r.ok) {
      if (pricesAlreadySet(out)) return { success: true, error: "", http_status: httpStatus };
      return {
        success: false,
        error: "HTTP " + httpStatus + ": " + raw.slice(0, 2000),
        http_status: httpStatus,
      };
    }
    return { success: true, error: "", http_status: httpStatus };
  }

  async function putMarketplaceStocks(token, warehouseId, stocks) {
    var wid = parseInt(String(warehouseId), 10);
    var url = MARKETPLACE_API_BASE + "/api/v3/stocks/" + wid;
    var r = await fetch(url, {
      method: "PUT",
      headers: wbAuthHeaders(token),
      body: JSON.stringify({ stocks: stocks }),
    });
    var raw = await r.text();
    var code = r.status;
    if (code === 200 || code === 204) return { success: true, error: "", http_status: code };
    return {
      success: false,
      error: "HTTP " + code + ": " + raw.slice(0, 800),
      http_status: code,
    };
  }

  async function contentMediaSaveForNm(token, nmId, urls) {
    var nid = parseInt(String(nmId), 10);
    var ulist = (urls || [])
      .map(function (u) {
        return String(u || "")
          .trim()
          .split(/\s+/)[0];
      })
      .filter(function (u) {
        return u.indexOf("http") === 0;
      })
      .slice(0, 30);
    if (!ulist.length) return { success: false, error: "无有效图片 URL" };
    var r = await fetch(MEDIA_SAVE_URL, {
      method: "POST",
      headers: wbAuthHeaders(token),
      body: JSON.stringify({ nmId: nid, data: ulist }),
    });
    var raw = await r.text();
    var httpStatus = r.status;
    var parsed = null;
    try {
      parsed = raw ? JSON.parse(raw) : {};
    } catch (e) {
      return { success: false, error: raw.slice(0, 500), http_status: httpStatus };
    }
    if (parsed && parsed.error === true) {
      return {
        success: false,
        error: String(parsed.errorText || JSON.stringify(parsed)).slice(0, 2000),
        http_status: httpStatus,
      };
    }
    if (!r.ok) {
      return {
        success: false,
        error: "HTTP " + httpStatus + ": " + raw.slice(0, 800),
        http_status: httpStatus,
      };
    }
    return { success: true, error: "", http_status: httpStatus };
  }

  function rowPublishSellerNmId(row) {
    if (!row || typeof row !== "object") return 0;
    var v = row.publish_seller_nm_id;
    if (v == null || String(v).trim() === "") return 0;
    var n = parseInt(String(v), 10);
    return !isNaN(n) && n > 0 ? n : 0;
  }

  /**
   * 从采集行中提取"真正的图片 URL"。
   *
   * 之前的实现是递归扫整行所有 http 字符串，结果会把商品详情页 / 店铺主页 / 描述里的
   * 超链接都当图链提交到 WB /content/v3/media/save；WB 拉回 text/html 即报
   * "Невалидный файл: неподдерживаемый mime-тип 'text/html'" 全部失败。
   *
   * 现在只读白名单字段：main_image、images_json、raw_json.photos（WB 卡片 photos 数组），
   * 并校验每个 URL 是图片（按扩展名或已知 WB 图片 CDN 白名单）。
   */
  function _looksLikeImageUrl(u) {
    if (typeof u !== "string") return false;
    var s = u.trim();
    if (s.indexOf("http") !== 0) return false;
    var low = s.toLowerCase().split("?")[0].split("#")[0];
    if (/\.(jpe?g|png|webp|gif|bmp|tiff?)$/i.test(low)) return true;
    /* WB 自家图片 CDN：basket-XX.wbbasket.ru、images.wbstatic.net、wbcontent.net 等 */
    if (/(^|\/\/|\.)wbbasket\.ru\//.test(low)) return true;
    if (/(^|\/\/|\.)wbstatic\.net\//.test(low)) return true;
    if (/(^|\/\/|\.)wbcontent(\.net|\.ru)?\//.test(low)) return true;
    return false;
  }

  function _pushImageUrl(out, seen, raw) {
    if (typeof raw !== "string") return;
    var u = raw.trim();
    if (!u) return;
    if (u.indexOf("//") === 0) u = "https:" + u;
    if (!_looksLikeImageUrl(u)) return;
    var key = u.split("#")[0];
    if (seen[key]) return;
    seen[key] = true;
    out.push(u);
  }

  function _parseMaybeJson(x) {
    if (x == null) return null;
    if (typeof x === "object") return x;
    if (typeof x !== "string") return null;
    var s = x.trim();
    if (!s) return null;
    if (s[0] !== "{" && s[0] !== "[") return null;
    try { return JSON.parse(s); } catch (e) { return null; }
  }

  function collectRowImageUrls(row, limit) {
    var lim = limit != null ? parseInt(String(limit), 10) : 30;
    if (isNaN(lim) || lim < 1) lim = 30;
    var out = [];
    var seen = {};
    if (!row || typeof row !== "object") return out;

    /* 1) raw_json.photos：WB 官方卡片 photos 数组，按 big→hq→c516x688→... 优先取 */
    var rawJson = _parseMaybeJson(row.raw_json);
    var photos = null;
    if (rawJson && typeof rawJson === "object") {
      photos = rawJson.photos || rawJson.Photos;
      if (!photos && rawJson.data && typeof rawJson.data === "object") {
        photos = rawJson.data.photos || rawJson.data.Photos;
      }
    }
    if (Array.isArray(photos)) {
      var keyPrio = ["big", "hq", "c516x688", "c246x328", "square", "tm", "webp", "url"];
      for (var pi = 0; pi < photos.length && out.length < lim; pi++) {
        var ph = photos[pi];
        if (typeof ph === "string") {
          _pushImageUrl(out, seen, ph);
        } else if (ph && typeof ph === "object") {
          for (var kpi = 0; kpi < keyPrio.length; kpi++) {
            var v = ph[keyPrio[kpi]];
            if (typeof v === "string" && v.trim()) {
              _pushImageUrl(out, seen, v);
              break;
            }
          }
        }
      }
    }

    /* 2) images_json：本地维护的图片 URL 列表（可能是 JSON 字符串也可能是数组） */
    if (out.length < lim) {
      var imgs = _parseMaybeJson(row.images_json);
      if (Array.isArray(imgs)) {
        for (var ii = 0; ii < imgs.length && out.length < lim; ii++) {
          var ij = imgs[ii];
          if (typeof ij === "string") {
            _pushImageUrl(out, seen, ij);
          } else if (ij && typeof ij === "object") {
            /* 有的实现把 url 挂在 {url:...}/{big:...} 对象里 */
            var cand = ij.url || ij.big || ij.hq || ij.webp;
            if (typeof cand === "string") _pushImageUrl(out, seen, cand);
          }
        }
      }
    }

    /* 3) main_image：主图兜底 */
    if (out.length < lim && typeof row.main_image === "string") {
      _pushImageUrl(out, seen, row.main_image);
    }

    return out.slice(0, lim);
  }

  /**
   * @param {object} prep — publish-prep 响应 JSON
   * @param {string} token — WB API Token
   * @param {function} postJson — (url, body) => Promise<{ok,data}>
   * @param {function} [logFn] — 可选 (msg: string) => void，用于页面发布日志区
   */
  async function runExcelClientPublish(prep, token, postJson, logFn) {
    if (!prep || !prep.ok) throw new Error((prep && prep.error) || "prep 失败");
    var log =
      typeof logFn === "function"
        ? function (m) {
            try {
              logFn(String(m || ""));
            } catch (eLog) {}
          }
        : function () {};
    var cfg = prep.config || {};
    var taskId = prep.task_id;
    var sellerSid = prep.seller_sid;
    var nmIds = prep.nm_ids || [];
    var smartContinue = !!prep.smart_continue;
    var pubWhId = prep.pub_wh_id;
    var pubPsI = prep.pub_ps_i;
    var detailByNm = {};
    function mergeDetail(one) {
      if (!one || one.nm_id == null) return;
      var nid = parseInt(String(one.nm_id), 10);
      if (isNaN(nid)) return;
      var prev = detailByNm[nid] || {};
      detailByNm[nid] = Object.assign({}, prev, one);
    }
    (prep.initial_details || []).forEach(mergeDetail);

    log(
      "任务 " +
        taskId +
        "：开始浏览器发布，nm 共 " +
        nmIds.length +
        " 个" +
        (smartContinue ? "（补发·跳过建卡）" : "")
    );

    var maxAttempts = Math.max(1, parseInt(String(cfg.unified_list_max_attempts || 3), 10) || 3);
    var retrySleepMs = Math.max(0, parseInt(String(cfg.unified_list_retry_sleep_ms || 3000), 10) || 0);
    var budgetSec = parseFloat(String(cfg.list_scan_budget_sec != null ? cfg.list_scan_budget_sec : "180"));
    if (isNaN(budgetSec)) budgetSec = 180;
    var deadlineMs = budgetSec > 0 ? Date.now() + budgetSec * 1000 : null;
    var lastListErr = "";

    var pending = [];

    /* smart_continue 时：
       - work_entries 里的条目上次已经建卡（有 seller_nm_id），直接进 pending 跳过建卡
       - cards_batches 非空则是上次建卡失败的那部分，仍然要走 cards/upload 再进 pending
       非 smart_continue（全新发布）：只有 cards_batches，work_entries 为空，按旧逻辑即可。*/
    if (smartContinue) {
      var entries = prep.work_entries || [];
      for (var wi = 0; wi < entries.length; wi++) {
        var we = entries[wi];
        pending.push({
          nm_id: we.nm_id,
          vendor: String(we.vendor || "").trim(),
          one: Object.assign({}, we.one || {}),
          row: we.row || {},
        });
      }
      var reupN = Array.isArray(prep.cards_batches) ? prep.cards_batches.length : 0;
      log(
        "补发：上次已建卡直进 " +
          pending.length +
          " 行；上次建卡失败需重建 " +
          (prep.reupload_count != null ? prep.reupload_count : "?") +
          " 行（共 " +
          reupN +
          " 批 cards/upload）"
      );
    }
    {
      var batches = prep.cards_batches || [];
      var interMs = Math.max(0, parseInt(String(cfg.cards_upload_inter_batch_sleep_ms || 0), 10) || 0);
      if (!smartContinue) log("建卡：共 " + batches.length + " 批 cards/upload");
      for (var bi = 0; bi < batches.length; bi++) {
        var batch = batches[bi];
        var payload = batch.payload;
        var entList = batch.entries || [];
        log("建卡上传 第 " + (bi + 1) + "/" + batches.length + " 批…");
        var up = await contentCardsUpload(token, payload);
        if (!up.success) {
          var errMsg = (up.error || "cards/upload 失败").slice(0, 1200);
          for (var ei = 0; ei < entList.length; ei++) {
            var en = entList[ei];
            var o1 = Object.assign({}, en.one || {}, {
              row_ok: false,
              row_error: errMsg,
              vendor_code: (en.one && en.one.vendor_code) || en.vendor,
            });
            mergeDetail(o1);
          }
          log("建卡上传 第 " + (bi + 1) + "/" + batches.length + " 批 失败：" + errMsg.slice(0, 280));
        } else {
          for (var ej = 0; ej < entList.length; ej++) {
            var en2 = entList[ej];
            pending.push({
              nm_id: en2.nm_id,
              vendor: String(en2.vendor || "").trim(),
              one: Object.assign({}, en2.one || {}),
              row: en2.row || {},
            });
          }
          log("建卡上传 第 " + (bi + 1) + "/" + batches.length + " 批 成功，本批 " + entList.length + " 行");
        }
        if (interMs > 0 && bi + 1 < batches.length) await sleepMs(interMs);
      }
      if (batches.length > 0 || !smartContinue) {
        log("建卡阶段结束，待列表比对 " + pending.length + " 行");
      }
    }

    var postMs = Math.max(0, parseInt(String(cfg.post_upload_sleep_ms || 0), 10) || 0);
    if (!smartContinue && pending.length && postMs > 0) {
      log("post_upload_sleep_ms=" + postMs + "，等待中…");
      await sleepMs(postMs);
    }

    for (var attempt = 0; attempt < maxAttempts; attempt++) {
      var needVendors = [];
      for (var pi = 0; pi < pending.length; pi++) {
        var pitem = pending[pi];
        var rowR = pitem.row || {};
        var snm0 = rowPublishSellerNmId(rowR);
        var vc = String((pitem.one && pitem.one.vendor_code) || pitem.vendor || "").trim();
        if (snm0 > 0) continue;
        if (vc && needVendors.indexOf(vc) < 0) needVendors.push(vc);
      }
      if (!needVendors.length) break;
      log(
        "列表比对 第 " +
          (attempt + 1) +
          "/" +
          maxAttempts +
          " 轮：待匹配卖家编码 " +
          needVendors.length +
          " 个"
      );
      var scan = await resolveVendorCodesUnifiedListScan(token, needVendors, cfg, deadlineMs);
      if (scan.listErr) lastListErr = scan.listErr;
      for (var pj = 0; pj < pending.length; pj++) {
        var p2 = pending[pj];
        var row2 = p2.row || {};
        var snmR = rowPublishSellerNmId(row2);
        var vck = String((p2.one && p2.one.vendor_code) || p2.vendor || "").trim();
        var one2 = p2.one;
        if (snmR > 0) {
          one2.seller_nm_id = snmR;
          one2.row_ok = true;
          one2.row_error = "";
          var hitL = scan.found[vck];
          p2.list_card = hitL && hitL.card ? hitL.card : p2.list_card;
          mergeDetail(one2);
          continue;
        }
        var hit = scan.found[vck];
        if (!hit) continue;
        one2.seller_nm_id = hit.nmId;
        one2.row_ok = true;
        one2.row_error = "";
        p2.list_card = hit.card;
        mergeDetail(one2);
      }
      var still = [];
      for (var pk = 0; pk < pending.length; pk++) {
        var p3 = pending[pk];
        var row3 = p3.row || {};
        var snm3 = rowPublishSellerNmId(row3);
        var v3 = String((p3.one && p3.one.vendor_code) || p3.vendor || "").trim();
        if (snm3 > 0) continue;
        if (!scan.found[v3]) still.push(v3);
      }
      var hitRound = 0;
      for (var hr = 0; hr < needVendors.length; hr++) {
        if (scan.found[needVendors[hr]]) hitRound++;
      }
      log(
        "列表比对 第 " +
          (attempt + 1) +
          " 轮结束：本轮命中 " +
          hitRound +
          "/" +
          needVendors.length +
          "，翻页 " +
          scan.pagesDone +
          (scan.listErr ? "，备注：" + String(scan.listErr).slice(0, 200) : "")
      );
      if (!still.length) break;
      if (attempt + 1 < maxAttempts && retrySleepMs > 0) await sleepMs(retrySleepMs);
    }

    for (var px = 0; px < pending.length; px++) {
      var pz = pending[px];
      var rowZ = pz.row || {};
      var snmZ = rowPublishSellerNmId(rowZ);
      var vz = String((pz.one && pz.one.vendor_code) || pz.vendor || "").trim();
      var oneZ = pz.one;
      if (oneZ.row_ok) continue;
      if (snmZ > 0) {
        oneZ.seller_nm_id = snmZ;
        oneZ.row_ok = true;
        oneZ.row_error = "";
        mergeDetail(oneZ);
        continue;
      }
      var tail = lastListErr || "列表未匹配到卖家编码";
      oneZ.row_error = ("统一列表扫描未匹配到卖家编码 " + JSON.stringify(vz) + "（" + tail + "）").slice(0, 1200);
      oneZ.row_ok = false;
      mergeDetail(oneZ);
    }

    var rowOkCnt = 0;
    for (var rc = 0; rc < pending.length; rc++) {
      if (pending[rc].one && pending[rc].one.row_ok) rowOkCnt++;
    }
    log("列表比对结束：行成功 " + rowOkCnt + "/" + pending.length);

    var assemblePending = [];
    for (var pa = 0; pa < pending.length; pa++) {
      var paIt = pending[pa];
      var oa = paIt.one;
      assemblePending.push({
        nm_id: paIt.nm_id,
        vendor_code: oa.vendor_code || paIt.vendor,
        seller_nm_id: oa.seller_nm_id,
        row_ok: !!oa.row_ok,
        row: paIt.row,
        list_card: paIt.list_card || null,
      });
    }

    log("publish-assemble：请求服务端组装价折与库存行…");
    var ass = await postJson("/api/excel-tasks/publish-assemble", {
      seller_sid: sellerSid,
      pending: assemblePending,
      pub_wh_id: pubWhId,
      pub_ps_i: pubPsI,
    });
    if (!ass.ok || !ass.data || !ass.data.ok) {
      throw new Error((ass.data && ass.data.error) || ass.error || "publish-assemble 失败");
    }
    var ad = ass.data;
    var goods = ad.goods || [];
    var goodsErr = ad.goods_err_by_nm || {};
    var maxGoods = Math.max(1, Math.min(1000, parseInt(String(cfg.prices_upload_max_goods || 1000), 10) || 1000));
    var pricesOk = true;
    var pricesMsg = "";
    if (goods.length) {
      var goodsChunks = Math.ceil(goods.length / maxGoods);
      log("价折：upload/task，goods " + goods.length + " 条，分 " + goodsChunks + " 次提交");
      for (var gi = 0; gi < goods.length; gi += maxGoods) {
        var chunk = goods.slice(gi, gi + maxGoods);
        var chunkIdx = Math.floor(gi / maxGoods) + 1;
        log("价折 upload/task 第 " + chunkIdx + "/" + goodsChunks + " 次（本批 " + chunk.length + " 条）…");
        var pr = await discountsPricesUploadTaskChunk(token, chunk);
        if (!pr.success) {
          pricesOk = false;
          pricesMsg = pr.error || "prices/discount 失败";
          log("价折 upload/task 第 " + chunkIdx + " 次 失败：" + String(pricesMsg).slice(0, 280));
          break;
        }
        log("价折 upload/task 第 " + chunkIdx + " 次 成功");
      }
    } else {
      log("价折：无 goods 条目，跳过 upload/task");
    }
    for (var pd = 0; pd < pending.length; pd++) {
      var pRow = pending[pd].one;
      if (!pRow.row_ok) continue;
      var snmP = parseInt(String(pRow.seller_nm_id || 0), 10);
      if (!(snmP > 0)) continue;
      var gk = String(snmP);
      var inGoods = false;
      for (var gx = 0; gx < goods.length; gx++) {
        var ggx = goods[gx];
        if (ggx && parseInt(String(ggx.nmID), 10) === snmP) {
          inGoods = true;
          break;
        }
      }
      if (goodsErr[gk]) {
        pRow.prices_discount_ok = false;
        pRow.prices_discount_log = String(goodsErr[gk]).slice(0, 2000);
      } else if (!inGoods) {
        pRow.prices_discount_ok = true;
        pRow.prices_discount_log = "跳过 prices/discount（本 nm 未进入 upload/task）";
      } else if (goods.length) {
        pRow.prices_discount_ok = pricesOk;
        pRow.prices_discount_log = (
          pricesOk ? pricesMsg || "已批量提交 upload/task" : pricesMsg || "prices/discount 批量失败"
        ).slice(0, 2000);
      } else {
        pRow.prices_discount_ok = true;
        pRow.prices_discount_log = "无 upload/task 条目，跳过";
      }
      mergeDetail(pRow);
    }

    var stockOk = true;
    var stockMsg = "";
    if (ad.has_warehouse && pubWhId != null && pubPsI != null) {
      var stocksAll = ad.stocks_all || [];
      var maxLines = Math.max(1, Math.min(5000, parseInt(String(cfg.marketplace_put_max_lines || 500), 10) || 500));
      if (stocksAll.length) {
        var stChunks = Math.ceil(stocksAll.length / maxLines);
        log("库存：PUT /api/v3/stocks，共 " + stocksAll.length + " 行，分 " + stChunks + " 次");
        for (var si = 0; si < stocksAll.length; si += maxLines) {
          var stChunk = stocksAll.slice(si, si + maxLines);
          var stPart = Math.floor(si / maxLines) + 1;
          log("库存写入 第 " + stPart + "/" + stChunks + " 次（本批 " + stChunk.length + " 行）…");
          var sr = await putMarketplaceStocks(token, pubWhId, stChunk);
          if (!sr.success) {
            stockOk = false;
            stockMsg = sr.error || "库存写入失败";
            log("库存写入 第 " + stPart + " 次 失败：" + String(stockMsg).slice(0, 280));
            break;
          }
          log("库存写入 第 " + stPart + " 次 成功");
        }
      } else {
        log("库存：无主库存行，检查 fallback…");
      }
      var fallbackNms = ad.fallback_seller_nms || [];
      var maxCardPg = Math.max(1, parseInt(String(cfg.stock_card_list_max_pages || 20), 10) || 20);
      if (stockOk && fallbackNms.length) {
        log("库存 fallback：需拉卡 " + fallbackNms.length + " 个卖家 nm");
        var fbStocks = [];
        for (var fi = 0; fi < fallbackNms.length; fi++) {
          var fnm = parseInt(String(fallbackNms[fi]), 10);
          if (!(fnm > 0)) continue;
          log("库存 fallback 拉卡 nmID=" + fnm + "（" + (fi + 1) + "/" + fallbackNms.length + "）…");
          var fc = await findSellerCardByNm(token, fnm, maxCardPg);
          if (!fc.card) {
            stockOk = false;
            stockMsg = (fc.err || "拉卡失败").slice(0, 500);
            log("库存 fallback 拉卡失败 nmID=" + fnm + "：" + String(stockMsg).slice(0, 200));
            break;
          }
          var card = fc.card;
          var chrts = [];
          function collectChrt(o) {
            if (!o || typeof o !== "object") return;
            var cid = o.chrtID != null ? o.chrtID : o.chrtId != null ? o.chrtId : o.chrt_id;
            if (cid != null) {
              try {
                var ci = parseInt(String(cid), 10);
                if (!isNaN(ci) && ci > 0) chrts.push(ci);
              } catch (e) {}
            }
            for (var k in o) {
              if (Object.prototype.hasOwnProperty.call(o, k)) collectChrt(o[k]);
            }
          }
          collectChrt(card);
          var seenC = {};
          if (chrts.length) {
            for (var ci2 = 0; ci2 < chrts.length; ci2++) {
              if (seenC[chrts[ci2]]) continue;
              seenC[chrts[ci2]] = true;
              fbStocks.push({ chrtId: chrts[ci2], amount: parseInt(String(pubPsI), 10) });
            }
          } else {
            var skus = [];
            function collectSku(o) {
              if (!o || typeof o !== "object") return;
              var sk = o.skus;
              if (Array.isArray(sk)) {
                for (var s = 0; s < sk.length; s++) {
                  var t = String(sk[s] || "").trim();
                  if (t && skus.indexOf(t) < 0) skus.push(t);
                }
              }
              for (var k2 in o) {
                if (Object.prototype.hasOwnProperty.call(o, k2)) collectSku(o[k2]);
              }
            }
            collectSku(card);
            for (var si2 = 0; si2 < skus.length; si2++) {
              fbStocks.push({ sku: skus[si2], amount: parseInt(String(pubPsI), 10) });
            }
          }
        }
        if (stockOk && fbStocks.length) {
          var fbChunks = Math.ceil(fbStocks.length / maxLines);
          log("库存 fallback 写入，共 " + fbStocks.length + " 行，分 " + fbChunks + " 次");
          for (var sj = 0; sj < fbStocks.length; sj += maxLines) {
            var stChunk2 = fbStocks.slice(sj, sj + maxLines);
            var sjPart = Math.floor(sj / maxLines) + 1;
            log("库存 fallback 第 " + sjPart + "/" + fbChunks + " 次…");
            var sr2 = await putMarketplaceStocks(token, pubWhId, stChunk2);
            if (!sr2.success) {
              stockOk = false;
              stockMsg = sr2.error || "库存写入失败";
              log("库存 fallback 第 " + sjPart + " 次 失败：" + String(stockMsg).slice(0, 280));
              break;
            }
            log("库存 fallback 第 " + sjPart + " 次 成功");
          }
        }
      }
      for (var ps = 0; ps < pending.length; ps++) {
        var po = pending[ps].one;
        if (!po.row_ok) continue;
        po.stock_ok = stockOk;
        po.stock_log = (stockMsg || "").slice(0, 2000);
        mergeDetail(po);
      }
    } else {
      log("库存：未带仓库或计划库存，跳过 Marketplace");
      for (var ps2 = 0; ps2 < pending.length; ps2++) {
        var po2 = pending[ps2].one;
        if (!po2.row_ok) continue;
        po2.stock_ok = null;
        po2.stock_log = "未带仓库与计划库存（或数量为 0），跳过 Marketplace 库存";
        mergeDetail(po2);
      }
    }

    var mediaRows = [];
    for (var mq = 0; mq < pending.length; mq++) {
      var pm = pending[mq];
      var om = pm.one;
      if (!om.row_ok) continue;
      var snmM = parseInt(String(om.seller_nm_id || 0), 10);
      if (!(snmM > 0)) continue;
      var urls = collectRowImageUrls(pm.row, 30);
      mediaRows.push({
        nm_id: pm.nm_id,
        vendor_code: om.vendor_code || pm.vendor,
        seller_nm_id: snmM,
        image_urls: urls,
      });
    }

    var mediaSaveOk = 0;
    var mediaSaveFail = 0;
    var mediaSaveSkipped = 0;
    /* WB "per seller global limiter" 对 content-api 限得较紧：3 并发时常触发 429，
       即便重试 3 次 ×3s 退避也顶不住；降到 2 并发显著降低 429 比例。*/
    var pool = 2;
    var mediaTotalForLog = 0;
    var mediaEmptyRows = 0;
    for (var mt = 0; mt < mediaRows.length; mt++) {
      var mrow = mediaRows[mt];
      var snM2 = parseInt(String(mrow.seller_nm_id), 10);
      var uu2 = (mrow.image_urls || []).filter(function (u) {
        return typeof u === "string" && u.indexOf("http") === 0;
      });
      if (snM2 > 0 && uu2.length) mediaTotalForLog++;
      else mediaEmptyRows++;
    }
    if (mediaTotalForLog > 0) {
      log("挂图 media/save：待提交 " + mediaTotalForLog + " 个 nm（并发 " + pool + "）");
      if (mediaEmptyRows > 0) {
        log(
          "挂图：另有 " + mediaEmptyRows +
            " 个 nm 过滤后无有效图片 URL（images_json / raw_json.photos / main_image 为空或非图片链接），跳过"
        );
      }
    } else {
      log(
        "挂图：0 个 nm 有有效图片 URL。常见原因：raw_json.photos / images_json / main_image 缺失；" +
          "或里面的链接不是真图（之前会提交商品详情页 URL 导致 WB 报 text/html）。请检查采集源。"
      );
    }
    var mediaDoneForLog = 0;
    var q = mediaRows.slice();
    async function worker() {
      while (q.length) {
        var job = q.shift();
        if (!job) break;
        var sn = parseInt(String(job.seller_nm_id), 10);
        var uu = (job.image_urls || []).filter(function (u) {
          return typeof u === "string" && u.indexOf("http") === 0;
        });
        if (!(sn > 0) || !uu.length) {
          mediaSaveSkipped++;
          continue;
        }
        var okAtt = false;
        var lastErr = "";
        /* 3 次指数退避：3s / 6s / 12s；之前固定 3s 对 WB per-seller 限流恢复太快常没等过去 */
        var mediaBackoffs = [3000, 6000, 12000];
        for (var att = 0; att < mediaBackoffs.length + 1; att++) {
          var mr = await contentMediaSaveForNm(token, sn, uu);
          if (mr.success) {
            okAtt = true;
            break;
          }
          lastErr = mr.error || "fail";
          if (mr.http_status === 429 && att < mediaBackoffs.length) {
            var wSec = Math.round(mediaBackoffs[att] / 1000);
            log("挂图 429：卖家 nm " + sn + " 等待 " + wSec + "s 后重试（第 " + (att + 1) + " 次）");
            await sleepMs(mediaBackoffs[att]);
          } else break;
        }
        var dOne = detailByNm[job.nm_id];
        if (dOne && typeof dOne === "object") {
          dOne.media_save_ok = okAtt;
          dOne.media_save_log = (okAtt ? "ok" : lastErr).slice(0, 1200);
        }
        if (okAtt) mediaSaveOk++;
        else mediaSaveFail++;
        mediaDoneForLog++;
        log(
          "挂图 " +
            mediaDoneForLog +
            "/" +
            mediaTotalForLog +
            " " +
            (job.vendor_code || "") +
            " 卖家nm=" +
            sn +
            " " +
            (okAtt ? "OK" : "失败 " + String(lastErr).slice(0, 180))
        );
      }
    }
    var workers = [];
    for (var w = 0; w < pool; w++) workers.push(worker());
    await Promise.all(workers);

    log(
      "浏览器侧完成：挂图 ok=" +
        mediaSaveOk +
        " fail=" +
        mediaSaveFail +
        " skip=" +
        mediaSaveSkipped +
        "，等待 publish-finish"
    );

    var details = nmIds.map(function (nid) {
      return (
        detailByNm[nid] || {
          nm_id: nid,
          vendor_code: "",
          seller_nm_id: null,
          row_ok: false,
          row_error: "无明细",
        }
      );
    });

    return {
      finishBody: {
        task_id: taskId,
        seller_sid: sellerSid,
        smart_continue: smartContinue,
        nm_ids: nmIds,
        details: details,
        media_rows: mediaRows,
        media_save_ok: mediaSaveOk,
        media_save_fail: mediaSaveFail,
        media_save_skipped: mediaSaveSkipped,
      },
    };
  }

  window.WbExcelPublishClient = {
    runExcelClientPublish: runExcelClientPublish,
  };
})();
