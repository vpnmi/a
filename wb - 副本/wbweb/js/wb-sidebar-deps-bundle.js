/**
 * 由 scripts/build_wb_sidebar_deps_bundle.py 生成，请勿手改。
 * 合并: wb-web-utils.js, shop-select-shared.js, wb-simple-select.js, wb-shop-select-ui.js, wb-global-shop.js, wb-global-warehouse.js
 */

/* --- begin wb-web-utils.js --- */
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
/* --- end wb-web-utils.js --- */

/* --- begin shop-select-shared.js --- */
/**
 * 全站「选择店铺」同步：任意带店铺下拉的页面共用 localStorage，换页/刷新后默认一致。
 * 存储键与历史版本兼容（原「采集目标店铺」同键）。
 */
(function (global) {
  "use strict";

  var LS_LAST_SELLER_SID = "wb_unclaimed_claim_target_seller_sid";
  /** 与 sid 配套的按钮文案/注册主体，用于刷新页瞬间还原侧栏，避免先闪「请选择」再等接口 */
  var LS_LAST_SHOP_UI = "wb_global_shop_last_ui_v1";

  function readStoredLastSellerSid() {
    try {
      return (localStorage.getItem(LS_LAST_SELLER_SID) || "").trim();
    } catch (e) {
      return "";
    }
  }

  function writeStoredLastSellerSid(sid) {
    try {
      var s = (sid || "").trim();
      if (s) localStorage.setItem(LS_LAST_SELLER_SID, s);
      else {
        localStorage.removeItem(LS_LAST_SELLER_SID);
        localStorage.removeItem(LS_LAST_SHOP_UI);
      }
    } catch (e) {}
  }

  function readStoredLastShopUi() {
    var sidKey = readStoredLastSellerSid();
    try {
      var raw = localStorage.getItem(LS_LAST_SHOP_UI) || "";
      if (!raw) {
        return { sid: sidKey, name: "", company: "" };
      }
      var o = JSON.parse(raw);
      if (!o || typeof o !== "object") {
        return { sid: sidKey, name: "", company: "" };
      }
      var jsonSid = String(o.sid || "").trim();
      if (jsonSid && jsonSid === sidKey) {
        return {
          sid: jsonSid,
          name: o.name != null ? String(o.name).trim() : "",
          company: o.company != null ? String(o.company).trim() : "",
        };
      }
    } catch (e) {}
    return { sid: sidKey, name: "", company: "" };
  }

  function writeStoredLastShopUi(sid, name, company) {
    try {
      var s = (sid || "").trim();
      if (!s) {
        writeStoredLastSellerSid("");
        return;
      }
      localStorage.setItem(LS_LAST_SELLER_SID, s);
      localStorage.setItem(
        LS_LAST_SHOP_UI,
        JSON.stringify({
          sid: s,
          name: name != null ? String(name).trim() : "",
          company: company != null ? String(company).trim() : "",
        })
      );
    } catch (e) {}
  }

  function selectShopOptionIfValid(sel, sid) {
    var k = (sid || "").trim();
    if (!k || !sel) return false;
    if (
      Array.prototype.some.call(sel.options, function (o) {
        return o.value === k;
      })
    ) {
      sel.value = k;
      return true;
    }
    return false;
  }

  /**
   * 自定义店铺下拉（hidden + 按钮 + .wb-simple-option 菜单）上应用 preferred sid。
   * @returns {boolean} 是否成功匹配并写入 hid
   */
  function setSimpleShopFromPreferred(hid, btn, menu, preferred, emptyLabel) {
    var el = emptyLabel != null ? String(emptyLabel) : "请选择";
    if (!hid || !btn || !menu) return false;
    var k = (preferred || "").trim();
    if (!k) {
      hid.value = "";
      btn.textContent = el;
      btn.title = "";
      return false;
    }
    var opts = menu.querySelectorAll("button.wb-simple-option[data-value]");
    var found = null;
    for (var i = 0; i < opts.length; i++) {
      var v = String(opts[i].getAttribute("data-value") || "").trim();
      if (v === k) {
        found = opts[i];
        break;
      }
    }
    if (!found) {
      hid.value = "";
      btn.textContent = el;
      btn.title = "";
      return false;
    }
    hid.value = k;
    var lb = String(found.getAttribute("data-label") || found.textContent || "").trim() || k;
    btn.textContent = lb;
    var reg = String(found.getAttribute("data-reg-company") || "").trim();
    btn.title = reg || "";
    return true;
  }

  /**
   * @param {Array<{seller_sid?: string, shop_name?: string}>} shops
   * @returns {string} 优先唯一店铺；否则为与本地存储且存在于列表中的 sid；否则 ""。
   */
  function resolvePreferredSellerSid(shops) {
    var list = Array.isArray(shops) ? shops : [];
    if (list.length === 1) {
      var sh0 = list[0];
      return sh0 && sh0.seller_sid != null ? String(sh0.seller_sid).trim() : "";
    }
    var stored = readStoredLastSellerSid();
    if (!stored) return "";
    for (var i = 0; i < list.length; i++) {
      var sh = list[i];
      var sid = sh && sh.seller_sid != null ? String(sh.seller_sid).trim() : "";
      if (sid === stored) return stored;
    }
    return "";
  }

  global.WbShopSelect = {
    LS_KEY: LS_LAST_SELLER_SID,
    LS_UI_KEY: LS_LAST_SHOP_UI,
    readStoredLastSellerSid: readStoredLastSellerSid,
    writeStoredLastSellerSid: writeStoredLastSellerSid,
    readStoredLastShopUi: readStoredLastShopUi,
    writeStoredLastShopUi: writeStoredLastShopUi,
    selectShopOptionIfValid: selectShopOptionIfValid,
    setSimpleShopFromPreferred: setSimpleShopFromPreferred,
    resolvePreferredSellerSid: resolvePreferredSellerSid,
  };
})(typeof window !== "undefined" ? window : this);
/* --- end shop-select-shared.js --- */

/* --- begin wb-simple-select.js --- */
/**
 * Qt WebEngine 下原生 <select> 可能异常撑高；统一用按钮 + 菜单替代。
 * 与 css/collected-products.css 中 .wb-simple-select 配套。
 */
(function (global) {
  "use strict";

  function bindSimpleSelect(buttonEl, menuEl) {
    if (!buttonEl || !menuEl || buttonEl.dataset.simpleBound === "1") return;
    buttonEl.dataset.simpleBound = "1";
    buttonEl.addEventListener("click", function (e) {
      e.preventDefault();
      if (buttonEl.disabled) return;
      var isOpen = !menuEl.classList.contains("d-none");
      document.querySelectorAll(".wb-simple-select-menu").forEach(function (m) {
        m.classList.add("d-none");
      });
      buttonEl.setAttribute("aria-expanded", isOpen ? "false" : "true");
      if (!isOpen) menuEl.classList.remove("d-none");
    });
    document.addEventListener("click", function (ev) {
      if (!menuEl.contains(ev.target) && ev.target !== buttonEl) {
        menuEl.classList.add("d-none");
        buttonEl.setAttribute("aria-expanded", "false");
      }
    });
  }

  /**
   * hidden + 按钮 + 菜单：点击选项写入 hidden，可选触发 change。
   * @param {object} opts hiddenId, btnId, menuId；可选 dispatchChange(默认 true)、btnDisabled()、onAfterPick(v, lb)
   */
  function bindHiddenInputMenu(opts) {
    if (!opts || !opts.hiddenId || !opts.btnId || !opts.menuId) return;
    var hid = document.getElementById(opts.hiddenId);
    var btn = document.getElementById(opts.btnId);
    var menu = document.getElementById(opts.menuId);
    if (!hid || !btn || !menu || menu.dataset.wbHiddenPickBound === "1") return;
    menu.dataset.wbHiddenPickBound = "1";
    bindSimpleSelect(btn, menu);
    menu.addEventListener("click", function (e) {
      var it = e.target && e.target.closest ? e.target.closest("button.wb-simple-option[data-value]") : null;
      if (!it) return;
      e.preventDefault();
      if (typeof opts.btnDisabled === "function" && opts.btnDisabled()) return;
      var v = String(it.getAttribute("data-value") || "").trim();
      var lb = String(it.getAttribute("data-label") || "").trim() || v;
      hid.value = v;
      btn.textContent = lb;
      menu.classList.add("d-none");
      if (opts.dispatchChange !== false) {
        hid.dispatchEvent(new Event("change", { bubbles: true }));
      }
      if (typeof opts.onAfterPick === "function") opts.onAfterPick(v, lb);
    });
  }

  global.WbSimpleSelect = {
    bindSimpleSelect: bindSimpleSelect,
    bindHiddenInputMenu: bindHiddenInputMenu,
  };
})(typeof window !== "undefined" ? window : this);
/* --- end wb-simple-select.js --- */

/* --- begin wb-shop-select-ui.js --- */
/**
 * 全站「选择店铺」自定义下拉：拉取 /api/user/shops + WbShopSelect 偏好 + 菜单渲染。
 * 仅 1 个店铺时隐藏下拉，显示只读店名（hidden 仍会写入 seller_sid）。
 * 依赖：wb-web-utils.js（esc）、wb-simple-select.js、shop-select-shared.js（WbShopSelect）
 */
(function (global) {
  "use strict";

  function esc(s) {
    return global.WbWebUtils.esc(s);
  }

  /** seller-info 注册主体，用于悬停提示（无则空） */
  function companyTitle(sh) {
    if (!sh || typeof sh !== "object") return "";
    var r = sh.seller_registered_name != null ? String(sh.seller_registered_name).trim() : "";
    if (!r || r === "—") return "";
    return r;
  }

  /** 恢复「多店」时的自定义下拉区域（与仅 1 店时的静态标签互斥） */
  function showMultiShopHiddenPicker(hiddenIdStr, btnId, menuId) {
    var sl = document.getElementById("wb-shop-single-" + hiddenIdStr);
    if (sl) sl.classList.add("d-none");
    var btn = document.getElementById(btnId);
    var wrap = btn && btn.closest ? btn.closest(".wb-simple-select") : null;
    if (wrap) wrap.classList.remove("d-none");
  }

  /**
   * 仅 1 个店铺时：隐藏自定义下拉，显示只读店铺名（仍写入 hidden）。
   * @param {object} opts hiddenId、btnId、menuId、shop、syncChange(可选)
   */
  function applySingleShopHiddenPicker(opts) {
    var hid = document.getElementById(opts.hiddenId);
    var btn = document.getElementById(opts.btnId);
    var menu = document.getElementById(opts.menuId);
    var sh = opts.shop;
    if (!hid || !btn || !menu || !sh) return false;
    var wrap = btn.closest(".wb-simple-select");
    var host = wrap && wrap.parentElement;
    var sid = sh.seller_sid != null ? String(sh.seller_sid).trim() : "";
    var nm = sh.shop_name != null ? String(sh.shop_name) : sid;
    if (!sid || !wrap || !host) return false;
    hid.value = sid;
    btn.textContent = nm;
    var co1 = companyTitle(sh);
    btn.title = co1 || "";
    menu.innerHTML = "";
    menu.classList.add("d-none");
    var id = "wb-shop-single-" + opts.hiddenId;
    var lbl = document.getElementById(id);
    if (!lbl) {
      lbl = document.createElement("div");
      lbl.id = id;
      lbl.className = "form-control form-control-sm bg-light text-truncate wb-shop-single-static";
      host.insertBefore(lbl, wrap);
    }
    lbl.textContent = nm;
    var co = companyTitle(sh);
    lbl.title = co || nm;
    lbl.classList.remove("d-none");
    wrap.classList.add("d-none");
    if (opts.syncChange && sid) hid.dispatchEvent(new Event("change", { bubbles: true }));
    return true;
  }

  /**
   * 原生 &lt;select&gt; 店铺：仅 1 店时隐藏下拉、显示店名。
   */
  function applyNativeSelectSingleShop(selectId, shops) {
    var sel = document.getElementById(selectId);
    if (!sel) return;
    var wrap = sel.parentElement;
    if (!wrap) return;
    var id = "wb-shop-single-native-" + selectId;
    var lbl = document.getElementById(id);
    if (!lbl) {
      lbl = document.createElement("div");
      lbl.id = id;
      lbl.className = "form-control form-control-sm bg-light text-truncate wb-shop-single-static d-none";
      wrap.insertBefore(lbl, sel);
    }
    if (shops.length === 1) {
      var sh = shops[0];
      var sid = sh.seller_sid != null ? String(sh.seller_sid).trim() : "";
      var nm = sh.shop_name != null ? String(sh.shop_name) : sid;
      if (!sid) {
        lbl.classList.add("d-none");
        sel.classList.remove("d-none");
        return;
      }
      if (Array.prototype.some.call(sel.options, function (o) { return o.value === sid; })) {
        sel.value = sid;
      }
      lbl.textContent = nm;
      var coN = companyTitle(sh);
      lbl.title = coN || nm;
      lbl.classList.remove("d-none");
      sel.classList.add("d-none");
    } else {
      lbl.classList.add("d-none");
      sel.classList.remove("d-none");
    }
  }

  /**
   * 填充店铺菜单（首行 data-value=""，文案 firstRowLabel）。
   */
  function renderShopMenuList(menuEl, shops, firstRowLabel) {
    if (!menuEl) return;
    var el = firstRowLabel != null ? String(firstRowLabel) : "请选择";
    var e0 = esc(el);
    menuEl.innerHTML =
      '<li><button type="button" class="wb-simple-option" data-value="" data-label="' +
      e0 +
      '">' +
      e0 +
      "</button></li>";
    (shops || []).forEach(function (sh) {
      var sid = sh.seller_sid != null ? String(sh.seller_sid).trim() : "";
      if (!sid) return;
      var nm = sh.shop_name != null ? String(sh.shop_name) : sid;
      var co = companyTitle(sh);
      var tAttr = co ? ' title="' + esc(co) + '"' : "";
      var dCo = co ? ' data-reg-company="' + esc(co) + '"' : "";
      menuEl.innerHTML +=
        '<li><button type="button" class="wb-simple-option" data-value="' +
        esc(sid) +
        '" data-label="' +
        esc(nm) +
        '"' +
        dCo +
        tAttr +
        ">" +
        esc(nm) +
        "</button></li>";
    });
  }

  /**
   * 挂载一处店铺下拉并完成首次可 reload。
   */
  function mount(opts) {
    var hid = document.getElementById(opts.hiddenId);
    var btn = document.getElementById(opts.btnId);
    var menu = document.getElementById(opts.menuId);
    var emptyLabel = opts.emptyLabel != null ? String(opts.emptyLabel) : "请选择";
    var syncAfter = opts.syncAfterReload !== false;

    if (!hid || !btn || !menu) {
      return {
        reload: function () {
          return Promise.resolve();
        },
        getSid: function () {
          return "";
        },
      };
    }

    if (typeof global.WbSimpleSelect !== "undefined") {
      global.WbSimpleSelect.bindSimpleSelect(btn, menu);
    }
    if (opts.persist === true && global.WbShopSelect && typeof global.WbShopSelect.readStoredLastShopUi === "function") {
      var uiPre = global.WbShopSelect.readStoredLastShopUi();
      if (uiPre.sid) {
        hid.value = uiPre.sid;
        btn.textContent = uiPre.name || uiPre.sid;
        btn.title = uiPre.company || "";
      }
    }
    if (menu.dataset.wbShopUiBound !== "1") {
      menu.dataset.wbShopUiBound = "1";
      menu.addEventListener("click", function (e) {
        var it = e.target && e.target.closest ? e.target.closest("button.wb-simple-option[data-value]") : null;
        if (!it) return;
        e.preventDefault();
        var v = String(it.getAttribute("data-value") || "").trim();
        var lb = String(it.getAttribute("data-label") || "").trim() || emptyLabel;
        hid.value = v;
        btn.textContent = lb;
        var reg = String(it.getAttribute("data-reg-company") || "").trim();
        btn.title = reg || "";
        menu.classList.add("d-none");
        if (opts.persist === true && global.WbShopSelect) {
          if (v && typeof global.WbShopSelect.writeStoredLastShopUi === "function") {
            global.WbShopSelect.writeStoredLastShopUi(v, lb, reg);
          } else if (!v && typeof global.WbShopSelect.writeStoredLastSellerSid === "function") {
            global.WbShopSelect.writeStoredLastSellerSid("");
          }
        }
        hid.dispatchEvent(new Event("change", { bubbles: true }));
      });
    }

    function getSid() {
      return (hid.value || "").trim();
    }

    function shopsListContainsSid(list, sid) {
      var k = String(sid || "").trim();
      if (!k) return false;
      return (list || []).some(function (sh) {
        return sh && sh.seller_sid != null && String(sh.seller_sid).trim() === k;
      });
    }

    /** 多店：优先保留当前 hidden 中仍有效的 sid，再退到 localStorage 偏好，避免并行请求/短暂失败把店清空 */
    function pickSellerSidForReload(list) {
      var domSid = getSid();
      if (shopsListContainsSid(list, domSid)) return domSid;
      if (typeof opts.resolvePreferred === "function") {
        var rp = opts.resolvePreferred(list);
        return rp != null ? String(rp).trim() : "";
      }
      if (global.WbShopSelect && typeof global.WbShopSelect.resolvePreferredSellerSid === "function") {
        return global.WbShopSelect.resolvePreferredSellerSid(list) || "";
      }
      return "";
    }

    function reload() {
      var shopsUrl = "/api/user/shops";
      var shopsInit = typeof WbSession !== "undefined" ? WbSession.withAuth({}) : {};
      var shopsP =
        typeof WbWebUtils !== "undefined" && typeof WbWebUtils.wbFetchWithTimeout === "function"
          ? WbWebUtils.wbFetchWithTimeout(shopsUrl, shopsInit, 30000)
          : opts.authFetch(shopsUrl, {});
      return shopsP
        .then(function (r) {
          if (r.status === 401) {
            if (typeof opts.redirectLogin === "function") opts.redirectLogin();
            return Promise.reject(new Error("401"));
          }
          return r.json();
        })
        .then(function (data) {
          if (!data || !data.ok) {
            if (typeof opts.onLoaded === "function") opts.onLoaded([]);
            return;
          }
          var shops = Array.isArray(data.shops) ? data.shops : [];
          var wrap = btn.closest(".wb-simple-select");
          var host = wrap && wrap.parentElement;
          var first = shops.length === 1 ? shops[0] : null;
          var sid1 = first && first.seller_sid != null ? String(first.seller_sid).trim() : "";

          if (shops.length === 1 && sid1 && wrap && host) {
            applySingleShopHiddenPicker({
              hiddenId: opts.hiddenId,
              btnId: opts.btnId,
              menuId: opts.menuId,
              shop: first,
              syncChange: syncAfter,
            });
            if (opts.persist === true && global.WbShopSelect && typeof global.WbShopSelect.writeStoredLastShopUi === "function") {
              var dispNm = first.shop_name != null ? String(first.shop_name) : sid1;
              global.WbShopSelect.writeStoredLastShopUi(sid1, dispNm, companyTitle(first));
            }
            if (typeof opts.onLoaded === "function") opts.onLoaded(shops);
            return;
          }

          showMultiShopHiddenPicker(opts.hiddenId, opts.btnId, opts.menuId);
          renderShopMenuList(menu, shops, emptyLabel);
          var pick = pickSellerSidForReload(shops);
          var ok =
            global.WbShopSelect &&
            typeof global.WbShopSelect.setSimpleShopFromPreferred === "function" &&
            global.WbShopSelect.setSimpleShopFromPreferred(hid, btn, menu, pick, emptyLabel);
          if (!ok && pick && shops.length > 0 && global.WbShopSelect && typeof global.WbShopSelect.writeStoredLastSellerSid === "function") {
            global.WbShopSelect.writeStoredLastSellerSid("");
          }
          if (ok && opts.persist === true && global.WbShopSelect && typeof global.WbShopSelect.writeStoredLastShopUi === "function") {
            var ap = getSid();
            if (ap) {
              global.WbShopSelect.writeStoredLastShopUi(
                ap,
                String(btn.textContent || "").trim(),
                String(btn.title || "").trim()
              );
            }
          }
          if (syncAfter && getSid()) {
            hid.dispatchEvent(new Event("change", { bubbles: true }));
          }
          if (typeof opts.onLoaded === "function") opts.onLoaded(shops);
        })
        .catch(function () {});
    }

    return { reload: reload, getSid: getSid };
  }

  global.WbShopSelectUI = {
    esc: esc,
    companyTitle: companyTitle,
    renderShopMenuList: renderShopMenuList,
    mount: mount,
    applySingleShopHiddenPicker: applySingleShopHiddenPicker,
    showMultiShopHiddenPicker: showMultiShopHiddenPicker,
    applyNativeSelectSingleShop: applyNativeSelectSingleShop,
  };
})(typeof window !== "undefined" ? window : this);
/* --- end wb-shop-select-ui.js --- */

/* --- begin wb-global-shop.js --- */
/**
 * 全站唯一「当前店铺」：侧栏 #wb-global-shop-sid，各业务页只读此处。
 * 由 app-sidebar.js 在导航 partial 注入后调用 mountFromSidebar()。
 */
(function (global) {
  "use strict";

  var HID = "wb-global-shop-sid";
  var BTN = "wb-global-shop-btn";
  var MENU = "wb-global-shop-menu";
  var ctl = null;
  var ready = false;
  var pending = [];

  function isShellContentFrame(el) {
    if (!el) return false;
    if (el.id === "wb-content-frame") return true;
    try {
      return !!(el.classList && el.classList.contains("wb-spa-legacy-frame"));
    } catch (e) {
      return false;
    }
  }

  function isInsideAppShellFrame() {
    try {
      return isShellContentFrame(window.frameElement);
    } catch (e) {
      return false;
    }
  }

  function getSellerSid() {
    try {
      var fe = window.frameElement;
      if (isShellContentFrame(fe) && window.parent && window.parent.document) {
        var pel = window.parent.document.getElementById(HID);
        if (pel) return String(pel.value || "").trim();
      }
    } catch (e) {}
    var el = document.getElementById(HID);
    return el ? String(el.value || "").trim() : "";
  }

  /**
   * app 壳子页内：把父窗口侧栏的 #wb-global-shop-sid 抄到子文档并触发原生 change，
   * 以便各业务页里监听 hidden change 的逻辑（如商品管理 loadDbPage）能跑起来。
   * 使用 setTimeout(0) 调用，确保晚于子页 DOMContentLoaded 里 bind 注册监听器。
   */
  function syncIframeHiddenFromParentAndFireChange() {
    try {
      var ph = window.parent.document.getElementById(HID);
      var ch = document.getElementById(HID);
      if (!ph || !ch) return;
      ch.value = String(ph.value || "").trim();
      ch.dispatchEvent(new Event("change", { bubbles: true }));
    } catch (e) {}
  }

  function relayParentDocEvent(name) {
    var pdoc = null;
    try {
      pdoc = window.parent.document;
    } catch (e) {
      return;
    }
    pdoc.addEventListener(name, function (ev) {
      if (name === "wb-global-shop-change") {
        syncIframeHiddenFromParentAndFireChange();
      }
      try {
        document.dispatchEvent(
          new CustomEvent(name, {
            detail: ev && ev.detail != null ? ev.detail : {},
          })
        );
      } catch (e2) {}
    });
  }

  function mountFromAppShellChild() {
    var hid = document.getElementById(HID);
    if (!hid || hid.dataset.wbGlobalShopShellRelay === "1") {
      notifyReady();
      return;
    }
    hid.dataset.wbGlobalShopShellRelay = "1";
    relayParentDocEvent("wb-global-shop-change");
    try {
      if (window.parent.__wbGlobalShopReady) {
        notifyReady();
        setTimeout(syncIframeHiddenFromParentAndFireChange, 0);
      } else {
        window.parent.addEventListener(
          "wb-global-shop-ready",
          function () {
            notifyReady();
            setTimeout(syncIframeHiddenFromParentAndFireChange, 0);
          },
          { once: true }
        );
      }
    } catch (e) {
      notifyReady();
      setTimeout(syncIframeHiddenFromParentAndFireChange, 0);
    }
  }

  function runPending() {
    var sid = getSellerSid();
    var cbs = pending;
    pending = [];
    cbs.forEach(function (cb) {
      try {
        cb(sid);
      } catch (e) {}
    });
  }

  function notifyReady() {
    if (ready) return;
    ready = true;
    global.__wbGlobalShopReady = true;
    document.dispatchEvent(
      new CustomEvent("wb-global-shop-ready", { detail: { seller_sid: getSellerSid() } })
    );
    runPending();
  }

  function bindChangeBridge() {
    var hid = document.getElementById(HID);
    if (!hid || hid.dataset.wbGlobalChangeBridge === "1") return;
    hid.dataset.wbGlobalChangeBridge = "1";
    hid.addEventListener("change", function () {
      var s = getSellerSid();
      document.dispatchEvent(new CustomEvent("wb-global-shop-change", { detail: { seller_sid: s } }));
    });
  }

  function redirectLogin() {
    if (typeof WbSession !== "undefined") WbSession.clear();
    var p = (location.pathname || "").replace(/\\/g, "/");
    var i = p.lastIndexOf("/");
    var name = i >= 0 ? p.slice(i + 1) : p;
    name = (name || "").trim() || "collected-products.html";
    location.replace("/login.html?next=" + encodeURIComponent(location.pathname + location.search));
  }

  function authFetch(url, options) {
    return fetch(url, typeof WbSession !== "undefined" ? WbSession.withAuth(options || {}) : options || {});
  }

  /**
   * 在 #wb-sidebar-nav-mount 写入含侧栏店铺 DOM 之后调用。
   */
  function mountFromSidebar() {
    if (isInsideAppShellFrame()) {
      mountFromAppShellChild();
      return;
    }
    var hid = document.getElementById(HID);
    if (!hid || typeof WbShopSelectUI === "undefined") {
      notifyReady();
      return;
    }
    if (hid.dataset.wbGlobalShopMounted === "1") {
      notifyReady();
      return;
    }
    hid.dataset.wbGlobalShopMounted = "1";
    ctl = WbShopSelectUI.mount({
      hiddenId: HID,
      btnId: BTN,
      menuId: MENU,
      authFetch: authFetch,
      redirectLogin: redirectLogin,
      emptyLabel: "请选择店铺",
      syncAfterReload: true,
      persist: true,
      onLoaded: function () {
        bindChangeBridge();
      },
    });
    bindChangeBridge();
    if (ctl && typeof ctl.reload === "function") {
      ctl.reload().finally(function () {
        notifyReady();
      });
    } else {
      notifyReady();
    }
  }

  function whenReady(cb) {
    if (typeof cb !== "function") return;
    if (ready) {
      setTimeout(function () {
        cb(getSellerSid());
      }, 0);
      return;
    }
    pending.push(cb);
  }

  global.WbGlobalShop = {
    HID: HID,
    getSellerSid: getSellerSid,
    mountFromSidebar: mountFromSidebar,
    whenReady: whenReady,
  };
})(typeof window !== "undefined" ? window : this);
/* --- end wb-global-shop.js --- */

/* --- begin wb-global-warehouse.js --- */
/**
 * 全站唯一「当前仓库」：侧栏 #wb-global-warehouse-id。
 * 与当前店铺联动，仓库列表来自 /api/user/shops/warehouses?seller_sid=...。
 */
(function (global) {
  "use strict";

  var HID = "wb-global-warehouse-id";
  var BTN = "wb-global-warehouse-btn";
  var MENU = "wb-global-warehouse-menu";
  var STORE_KEY = "wb_global_warehouse_by_sid_v1";
  var mounted = false;
  var shellChildRelayWired = false;
  var currentWarehouseName = "";

  function isShellContentFrame(el) {
    if (!el) return false;
    if (el.id === "wb-content-frame") return true;
    try {
      return !!(el.classList && el.classList.contains("wb-spa-legacy-frame"));
    } catch (e) {
      return false;
    }
  }

  function isInsideAppShellFrame() {
    try {
      return isShellContentFrame(window.frameElement);
    } catch (e) {
      return false;
    }
  }

  function getSellerSid() {
    return typeof WbGlobalShop !== "undefined" ? WbGlobalShop.getSellerSid() : "";
  }

  function getWarehouseId() {
    try {
      var fe = window.frameElement;
      if (isShellContentFrame(fe) && window.parent && window.parent.document) {
        var pel = window.parent.document.getElementById(HID);
        if (pel) return String(pel.value || "").trim();
      }
    } catch (e) {}
    var el = document.getElementById(HID);
    return el ? String(el.value || "").trim() : "";
  }

  function getWarehouseName() {
    try {
      var fe = window.frameElement;
      if (isShellContentFrame(fe) && window.parent && window.parent.document) {
        var pbtn = window.parent.document.getElementById(BTN);
        if (pbtn) return String(pbtn.textContent || "").trim();
      }
    } catch (e) {}
    return String(currentWarehouseName || "").trim();
  }

  function authFetch(url, options) {
    return fetch(url, typeof WbSession !== "undefined" ? WbSession.withAuth(options || {}) : options || {});
  }

  function loadStore() {
    try {
      var raw = localStorage.getItem(STORE_KEY) || "";
      var obj = raw ? JSON.parse(raw) : {};
      return obj && typeof obj === "object" ? obj : {};
    } catch (e) {
      return {};
    }
  }

  function saveStoreBySid(sid, wid, wname) {
    var s = String(sid || "").trim();
    if (!s) return;
    var obj = loadStore();
    if (!wid) {
      delete obj[s];
    } else {
      obj[s] = { warehouse_id: String(wid), warehouse_name: String(wname || "") };
    }
    try {
      localStorage.setItem(STORE_KEY, JSON.stringify(obj));
    } catch (e) {}
  }

  function readStoreBySid(sid) {
    var s = String(sid || "").trim();
    if (!s) return { warehouse_id: "", warehouse_name: "" };
    var obj = loadStore();
    var it = obj && obj[s] ? obj[s] : {};
    var wid = it && it.warehouse_id != null ? String(it.warehouse_id).trim() : "";
    var wname = it && it.warehouse_name != null ? String(it.warehouse_name).trim() : "";
    return { warehouse_id: wid, warehouse_name: wname };
  }

  function dispatchChanged(sid) {
    document.dispatchEvent(
      new CustomEvent("wb-global-warehouse-change", {
        detail: {
          seller_sid: String(sid || "").trim(),
          warehouse_id: getWarehouseId(),
          warehouse_name: getWarehouseName(),
        },
      })
    );
  }

  function applySelection(sid, wid, wname) {
    var hid = document.getElementById(HID);
    var btn = document.getElementById(BTN);
    if (!hid || !btn) return;
    hid.value = String(wid || "").trim();
    currentWarehouseName = String(wname || "").trim();
    if (wid) {
      btn.textContent = currentWarehouseName || ("仓库 " + String(wid));
    } else {
      btn.textContent = "未指定（发布时手动选择）";
    }
    dispatchChanged(sid);
  }

  function setDisabled(disabled, label) {
    var hid = document.getElementById(HID);
    var btn = document.getElementById(BTN);
    var menu = document.getElementById(MENU);
    if (!hid || !btn || !menu) return;
    hid.value = "";
    currentWarehouseName = "";
    btn.disabled = !!disabled;
    btn.textContent = label || "请选择仓库";
    menu.innerHTML = '<li><span class="small text-muted px-2">' + (label || "请选择仓库") + "</span></li>";
  }

  function mountMenuClickHandler() {
    var menu = document.getElementById(MENU);
    if (!menu || menu.dataset.bound === "1") return;
    menu.dataset.bound = "1";
    menu.addEventListener("click", function (e) {
      var it = e.target && e.target.closest ? e.target.closest("button.wb-simple-option[data-value]") : null;
      if (!it) return;
      e.preventDefault();
      var sid = getSellerSid();
      var wid = String(it.getAttribute("data-value") || "").trim();
      var wname = String(it.getAttribute("data-label") || "").trim();
      applySelection(sid, wid, wname);
      saveStoreBySid(sid, wid, wname);
      var menuEl = document.getElementById(MENU);
      if (menuEl) menuEl.classList.add("d-none");
    });
  }

  function loadWarehousesByCurrentShop() {
    var sid = getSellerSid();
    if (!sid) {
      setDisabled(true, "请先选择店铺");
      dispatchChanged("");
      return;
    }
    var hid = document.getElementById(HID);
    var btn = document.getElementById(BTN);
    var menu = document.getElementById(MENU);
    if (!hid || !btn || !menu) return;
    var prevWid = String(hid.value || "").trim();
    var prevWname = String(currentWarehouseName || "").trim();
    btn.disabled = true;
    btn.textContent = prevWid && prevWname ? prevWname + "（刷新中…）" : "加载中…";
    menu.innerHTML = '<li><span class="small text-muted px-2">加载中…</span></li>';
    var whUrl = "/api/user/shops/warehouses?seller_sid=" + encodeURIComponent(sid);
    var whInit = typeof WbSession !== "undefined" ? WbSession.withAuth({}) : {};
    var whFetch =
      typeof WbWebUtils !== "undefined" && typeof WbWebUtils.wbFetchWithTimeout === "function"
        ? WbWebUtils.wbFetchWithTimeout(whUrl, whInit, 30000)
        : authFetch(whUrl, {});
    whFetch
      .then(function (r) {
        if (r.status === 401) {
          return Promise.reject(new Error("401"));
        }
        return r.json();
      })
      .then(function (data) {
        menu.innerHTML = "";
        var first = document.createElement("li");
        var firstBtn = document.createElement("button");
        firstBtn.type = "button";
        firstBtn.className = "wb-simple-option";
        firstBtn.setAttribute("data-value", "");
        firstBtn.setAttribute("data-label", "未指定（发布时手动选择）");
        firstBtn.textContent = "未指定（发布时手动选择）";
        first.appendChild(firstBtn);
        menu.appendChild(first);
        if (!data || !data.ok) {
          setDisabled(true, (data && data.error) || "仓库加载失败");
          dispatchChanged(sid);
          return;
        }
        var arr = Array.isArray(data.warehouses) ? data.warehouses : [];
        arr.forEach(function (w) {
          if (!w || w.id == null) return;
          var id = String(w.id).trim();
          if (!id) return;
          var nm = w.name != null ? String(w.name).trim() : "";
          var lb = nm || ("仓库 " + id);
          var li = document.createElement("li");
          var b = document.createElement("button");
          b.type = "button";
          b.className = "wb-simple-option";
          b.setAttribute("data-value", id);
          b.setAttribute("data-label", lb);
          b.textContent = lb;
          li.appendChild(b);
          menu.appendChild(li);
        });
        btn.disabled = false;
        var saved = readStoreBySid(sid);
        var matched = false;
        if (saved.warehouse_id) {
          var opts = menu.querySelectorAll("button.wb-simple-option[data-value]");
          opts.forEach(function (x) {
            if (matched) return;
            if (String(x.getAttribute("data-value") || "").trim() === saved.warehouse_id) {
              matched = true;
              applySelection(sid, saved.warehouse_id, String(x.getAttribute("data-label") || "").trim());
            }
          });
        }
        if (!matched) {
          applySelection(sid, "", "");
        }
      })
      .catch(function () {
        if (prevWid) {
          applySelection(sid, prevWid, prevWname);
          btn.disabled = false;
        } else {
          setDisabled(true, "仓库加载失败或超时");
        }
        dispatchChanged(sid);
      });
  }

  function mountFromSidebar() {
    if (isInsideAppShellFrame()) {
      if (!shellChildRelayWired) {
        shellChildRelayWired = true;
        try {
          window.parent.document.addEventListener("wb-global-warehouse-change", function (ev) {
            document.dispatchEvent(
              new CustomEvent("wb-global-warehouse-change", {
                detail: ev && ev.detail != null ? ev.detail : {},
              })
            );
          });
        } catch (e) {}
      }
      return;
    }
    var hid = document.getElementById(HID);
    var btn = document.getElementById(BTN);
    var menu = document.getElementById(MENU);
    if (!hid || !btn || !menu) return;
    if (mounted) {
      loadWarehousesByCurrentShop();
      return;
    }
    mounted = true;
    mountMenuClickHandler();
    if (typeof WbSimpleSelect !== "undefined" && typeof WbSimpleSelect.bindSimpleSelect === "function") {
      WbSimpleSelect.bindSimpleSelect(btn, menu);
    }
    document.addEventListener("wb-global-shop-change", function () {
      loadWarehousesByCurrentShop();
    });
    loadWarehousesByCurrentShop();
  }

  global.WbGlobalWarehouse = {
    HID: HID,
    getWarehouseId: getWarehouseId,
    getWarehouseName: getWarehouseName,
    mountFromSidebar: mountFromSidebar,
  };
})(typeof window !== "undefined" ? window : this);
/* --- end wb-global-warehouse.js --- */
