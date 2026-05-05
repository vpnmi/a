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
