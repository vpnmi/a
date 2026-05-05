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
