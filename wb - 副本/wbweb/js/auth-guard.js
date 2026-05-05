/**
 * 未登录禁止访问业务页：须在 session.js 之后引入。
 * 白名单：login.html、register.html
 */
(function () {
  "use strict";
  try {
    if (/[?&]wb_embed=1(?:&|$)/.test(location.search || "")) {
      sessionStorage.setItem("wb_embed_shell", "1");
    }
    if (/[?&]wb_desktop_shop_chrome=1(?:&|$)/.test(location.search || "")) {
      sessionStorage.setItem("wb_desktop_shop_chrome", "1");
    }
    /* 顶栏布局仅作用于 SPA/顶层文档；同源 iframe 与父页共享 sessionStorage，勿给子页加 wb-embed-shell，否则会再画一条顶栏 */
    if (sessionStorage.getItem("wb_embed_shell") === "1") {
      try {
        if (window.self === window.top) {
          document.documentElement.classList.add("wb-embed-shell");
        }
      } catch (e) {
        document.documentElement.classList.add("wb-embed-shell");
      }
    }
    if (sessionStorage.getItem("wb_desktop_shop_chrome") === "1") {
      try {
        if (window.self === window.top) {
          document.documentElement.classList.add("wb-embed-desktop-chrome-shop");
        }
      } catch (e) {
        document.documentElement.classList.add("wb-embed-desktop-chrome-shop");
      }
    }
  } catch (e) {}
  var p = (location.pathname || "").replace(/\\/g, "/");
  var segs = p.split("/").filter(function (s) {
    return !!s;
  });
  var last = segs.length ? segs[segs.length - 1] : "";
  if (!segs.length || (segs.length === 1 && last === "index.html")) return;
  var publicPages = ["login.html", "register.html"];
  if (publicPages.indexOf(last) !== -1) return;
  var nextTarget =
    p === "/app" || p.indexOf("/app/") === 0
      ? p.replace(/^\//, "") + (location.search || "")
      : last + (location.search || "");
  try {
    if (typeof WbSession === "undefined" || !WbSession.get()) {
      try {
        if (window.self !== window.top) {
          top.location.replace("login.html?next=" + encodeURIComponent("/app/"));
          return;
        }
      } catch (e2) {}
      location.replace("login.html?next=" + encodeURIComponent(nextTarget));
    }
  } catch (e) {
    location.replace("login.html?next=" + encodeURIComponent(nextTarget));
  }
})();
