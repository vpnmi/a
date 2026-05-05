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
