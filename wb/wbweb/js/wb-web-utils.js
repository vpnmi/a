/**
 * 前端通用工具（HTML 转义等），多页共用，避免各文件复制 esc。
 */
(function (global) {
  "use strict";

  function esc(s) {
    if (s == null) return "";
    return String(s)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  /**
   * 类目展示统一规则（与后端 subject_display / 选品市场一致）：
   * subject_display → subject_name_zh → subject_name → subject_id。
   * @param {object|null|undefined} row
   */
  /** WB 仓储图路径段：列表用小图省流量，悬停预览用中图 */
  var WB_BASKET_IMG_LIST = "/images/c246x328/";
  var WB_BASKET_IMG_HOVER = "/images/c516x688/";

  /**
   * 将 basket*.wbbasket.ru 等 URL 中的 /images/{big|cWxH}/ 规范为列表用小图段。
   * 非 WB 分段或非 http(s) 地址原样返回。
   */
  function wbBasketImageUrlForList(url) {
    var s = url != null ? String(url).trim() : "";
    if (!s || s.indexOf("/images/") < 0) return s;
    return s.replace(/\/images\/(?:big|c\d+x\d+)\//gi, WB_BASKET_IMG_LIST);
  }

  /**
   * 同上，规范为悬停/触屏大图层使用的中图段（相对列表更清晰，比 big 更省流量）。
   */
  function wbBasketImageUrlForHover(url) {
    var s = url != null ? String(url).trim() : "";
    if (!s || s.indexOf("/images/") < 0) return s;
    return s.replace(/\/images\/(?:big|c\d+x\d+)\//gi, WB_BASKET_IMG_HOVER);
  }

  /**
   * 列表商品缩略图（与商品管理一致：80px 宽、3:4、img 填充；供选品市场/采集发布/商品管理共用）。
   * @param {string} thumbUrl 图片 URL，空则输出占位块
   * @param {string=} altText 无障碍替代文本
   */
  function productThumbHtml(thumbUrl, altText) {
    var rawAlt = altText != null ? String(altText) : "";
    if (rawAlt.length > 120) rawAlt = rawAlt.slice(0, 120) + "…";
    var t = thumbUrl != null ? String(thumbUrl).trim() : "";
    t = wbBasketImageUrlForList(t);
    if (!t) {
      return '<div class="wb-product-thumb-wrap wb-product-thumb-wrap--empty flex-shrink-0" aria-hidden="true"></div>';
    }
    return (
      '<div class="wb-product-thumb-wrap flex-shrink-0">' +
      '<img class="wb-product-thumb-img" src="' +
      esc(t) +
      '" alt="' +
      esc(rawAlt || "商品主图") +
      '" loading="lazy" decoding="async" draggable="false" referrerpolicy="no-referrer" />' +
      "</div>"
    );
  }

  /** Wildberries 前台商品卡（nmID），无效时返回空串 */
  function wbCatalogDetailUrl(nmId) {
    var n = parseInt(String(nmId), 10);
    if (isNaN(n) || n < 1) return "";
    return "https://www.wildberries.ru/catalog/" + String(n) + "/detail.aspx";
  }

  /**
   * 列表标题：有有效 nm_id 时输出外链（新标签打开），否则纯文本。
   * 与商品管理 / 采集发布 / 选品市场共用样式类 wb-all-title-link（collected-products.css）。
   * @param {string=} browserTitle 原生 title：省略或传 false 不写属性；传字符串则自定义；默认「在 Wildberries 打开商品页」。
   */
  function productTitleLinkHtml(title, nmId, browserTitle) {
    var t = title != null ? String(title) : "";
    var href = wbCatalogDetailUrl(nmId);
    if (!href) return esc(t);
    var tip =
      browserTitle === false || browserTitle === ""
        ? ""
        : browserTitle != null && String(browserTitle).trim() !== ""
          ? String(browserTitle).trim()
          : "在 Wildberries 打开商品页";
    var titleAttr = tip ? ' title="' + esc(tip) + '"' : "";
    return (
      '<a href="' +
      esc(href) +
      '" target="_blank" rel="noopener noreferrer" class="wb-all-title-link text-decoration-none"' +
      titleAttr +
      ">" +
      esc(t) +
      "</a>"
    );
  }

  /** 协议相对或站内路径补全，供漏斗/回收站商品上的图片字段使用 */
  function wbAbsolutizeMediaUrl(u) {
    var s = u != null ? String(u).trim() : "";
    if (!s) return "";
    if (s.indexOf("//") === 0) return "https:" + s;
    return s;
  }

  /**
   * 从 WB 漏斗/卡片类 product 对象取首张图 URL（无则空串）。
   * main_image 与商品管理列表同源（wb_shop_products）；与 card_fetch image_urls_from_card 的键优先级接近。
   */
  function extractProductFirstPhotoUrl(prod) {
    if (!prod || typeof prod !== "object") return "";
    var one =
      prod.main_image ||
      prod.mainImage ||
      prod.photo ||
      prod.mainPhoto ||
      prod.image ||
      prod.thumbnailUrl ||
      prod.thumbnail ||
      prod.preview;
    if (typeof one === "string" && one.trim()) return one.trim();
    var photos = prod.photos || prod.Photos || prod.mediaFiles || [];
    if (!Array.isArray(photos) || !photos.length) return "";
    var ph = photos[0];
    if (typeof ph === "string" && ph.trim()) return ph.trim();
    if (ph && typeof ph === "object") {
      var keys = ["big", "hq", "c516x688", "c246x328", "square", "tm", "webp", "url"];
      for (var i = 0; i < keys.length; i++) {
        var v = ph[keys[i]];
        if (typeof v === "string" && v.trim()) return v.trim();
      }
    }
    return "";
  }

  /** cdn.wbbasket.ru/api/v3/upstreams 解析结果缓存（与 Python mediabasket_upstreams 一致） */
  var _wbMbRanges = null;
  var _wbMbFetchPromise = null;

  function _parseMediabasketRangesFromUpstreams(data) {
    var out = [];
    if (!data || typeof data !== "object") return out;
    var branches = ["recommend", "origin"];
    var bi, branch, block, mm, i, entry, hosts, hi, h, host, vf, vt;
    for (bi = 0; bi < branches.length; bi++) {
      branch = branches[bi];
      block = data[branch];
      if (!block || typeof block !== "object") continue;
      mm = block.mediabasket_route_map;
      if (!Array.isArray(mm)) continue;
      for (i = 0; i < mm.length; i++) {
        entry = mm[i];
        if (!entry || typeof entry !== "object") continue;
        if (String(entry.method || "").toLowerCase() !== "range") continue;
        hosts = entry.hosts || [];
        for (hi = 0; hi < hosts.length; hi++) {
          h = hosts[hi];
          if (!h || typeof h !== "object") continue;
          host = String(h.host || "").trim();
          vf = parseInt(h.vol_range_from, 10);
          vt = parseInt(h.vol_range_to, 10);
          if (!host || isNaN(vf) || isNaN(vt)) continue;
          out.push({ vf: vf, vt: vt, host: host });
        }
      }
      if (out.length) break;
    }
    out.sort(function (a, b) {
      return a.vf - b.vf;
    });
    return out;
  }

  function wbMediabasketHostForVolSync(vol) {
    var v = parseInt(vol, 10);
    if (isNaN(v)) return "";
    var arr = _wbMbRanges;
    if (!arr || !arr.length) return "";
    var i, e;
    for (i = 0; i < arr.length; i++) {
      e = arr[i];
      if (e.vf <= v && v <= e.vt) return e.host;
    }
    return "";
  }

  /**
   * 拉取并缓存 mediabasket_route_map（失败则保持空，nm 拼链走旧公式）。
   * @param {function()=} done 完成回调（含已缓存时同步调用）
   */
  function wbEnsureMediabasketRanges(done) {
    /* null = 尚未完成首次拉取；[] 表示已尝试但无路由或失败，不再重复请求 */
    if (_wbMbRanges !== null) {
      if (typeof done === "function") done();
      return;
    }
    if (_wbMbFetchPromise) {
      _wbMbFetchPromise.then(function () {
        if (typeof done === "function") done();
      });
      return;
    }
    var url = "https://cdn.wbbasket.ru/api/v3/upstreams?t=" + String(Date.now());
    _wbMbFetchPromise = fetch(url, {
      credentials: "omit",
      headers: { Accept: "application/json, text/plain, */*" },
    })
      .then(function (r) {
        return r.json();
      })
      .then(function (data) {
        _wbMbRanges = _parseMediabasketRangesFromUpstreams(data);
      })
      .catch(function () {
        /* 网络/JSON 错误 */
      })
      .then(function () {
        if (_wbMbRanges === null) _wbMbRanges = [];
        _wbMbFetchPromise = null;
      });
    _wbMbFetchPromise.then(function () {
      if (typeof done === "function") done();
    });
  }

  /**
   * 按 nm 拼 basket 主图（big/1.webp）：优先 upstreams 的 vol→host，与 Python card_json_candidate_urls 一致；
   * 未拉到路由表时用旧公式（易错，仅兜底）。
   */
  function wbBasketLegacyBigWebpFromNm(nmId) {
    var n = parseInt(String(nmId), 10);
    if (isNaN(n) || n < 1) return "";
    var vol = Math.floor(n / 100000);
    var part = Math.floor(n / 1000);
    var mbHost = wbMediabasketHostForVolSync(vol);
    var origin;
    if (mbHost) {
      origin = mbHost.toLowerCase().indexOf("http") === 0 ? mbHost : "https://" + mbHost;
      return origin + "/vol" + vol + "/part" + part + "/" + n + "/images/big/1.webp";
    }
    var basket = Math.min(18, Math.floor(vol / 144) + 1);
    var b = basket < 10 ? "0" + basket : String(basket);
    return (
      "https://basket-" +
      b +
      ".wbbasket.ru/vol" +
      vol +
      "/part" +
      part +
      "/" +
      n +
      "/images/big/1.webp"
    );
  }

  /**
   * fetch + 超时，避免服务端或网络挂起时页面无限 pending（侧栏 partial、店铺/仓库接口等）。
   * @param {string} url
   * @param {RequestInit=} init
   * @param {number=} timeoutMs 默认 25000
   * @returns {Promise<Response>}
   */
  function wbFetchWithTimeout(url, init, timeoutMs) {
    var ms = timeoutMs != null ? Number(timeoutMs) : 25000;
    if (!isFinite(ms) || ms < 3000) ms = 25000;
    init = init ? Object.assign({}, init) : {};
    try {
      if (typeof AbortSignal !== "undefined" && typeof AbortSignal.timeout === "function") {
        init.signal = AbortSignal.timeout(ms);
        return fetch(url, init);
      }
    } catch (e) {}
    var ac = typeof AbortController !== "undefined" ? new AbortController() : null;
    var tid = setTimeout(function () {
      if (ac) {
        try {
          ac.abort();
        } catch (e2) {}
      }
    }, ms);
    if (ac) init.signal = ac.signal;
    return fetch(url, init).finally(function () {
      clearTimeout(tid);
    });
  }

  function resolveSubjectDisplay(row) {
    if (!row || typeof row !== "object") return "—";
    var d = row.subject_display;
    if (d != null && String(d).trim() !== "") return String(d).trim();
    var zh = row.subject_name_zh;
    if (zh != null && String(zh).trim() !== "") return String(zh).trim();
    var n = row.subject_name;
    if (n != null && String(n).trim() !== "") return String(n).trim();
    var sid = row.subject_id;
    if (sid != null && String(sid).trim() !== "") return String(sid);
    return "—";
  }

  global.WbWebUtils = {
    wbFetchWithTimeout: wbFetchWithTimeout,
    esc: esc,
    /** 与 esc 相同，用于属性值等场景的语义别名 */
    escapeAttr: esc,
    resolveSubjectDisplay: resolveSubjectDisplay,
    productThumbHtml: productThumbHtml,
    wbCatalogDetailUrl: wbCatalogDetailUrl,
    productTitleLinkHtml: productTitleLinkHtml,
    wbBasketImageUrlForList: wbBasketImageUrlForList,
    wbBasketImageUrlForHover: wbBasketImageUrlForHover,
    wbAbsolutizeMediaUrl: wbAbsolutizeMediaUrl,
    extractProductFirstPhotoUrl: extractProductFirstPhotoUrl,
    wbBasketLegacyBigWebpFromNm: wbBasketLegacyBigWebpFromNm,
    wbEnsureMediabasketRanges: wbEnsureMediabasketRanges,
    wbMediabasketHostForVolSync: wbMediabasketHostForVolSync,
  };
})(typeof window !== "undefined" ? window : this);
