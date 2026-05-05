/**
 * 侧栏底部：登录状态 / 退出
 */
(function () {
  "use strict";

  function isWbEmbedShell() {
    try {
      if (window.self !== window.top) return false;
      if (document.documentElement.classList.contains("wb-embed-shell")) return true;
      if (sessionStorage.getItem("wb_embed_shell") === "1") return true;
    } catch (e) {}
    return false;
  }

  function pageNext() {
    var p = (location.pathname || "").replace(/\\/g, "/");
    if (p === "/app" || p.indexOf("/app/") === 0) {
      return p.replace(/^\//, "") + (location.search || "");
    }
    var parts = p.split("/");
    var name = parts[parts.length - 1] || "app.html";
    return name || "app.html";
  }

  function renderGuest(host) {
    host.innerHTML =
      '<a class="nav-link wb-nav-link py-2" href="/login.html?next=' +
      encodeURIComponent(pageNext()) +
      '"><i class="fa fa-user me-2"></i>登录 / 注册</a>';
  }

  function bindLogout(btn) {
    btn.addEventListener("click", function () {
      fetch(
        "/api/auth/logout",
        typeof WbSession !== "undefined"
          ? WbSession.withAuth({
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: "{}",
            })
          : { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" }
      ).finally(function () {
        if (typeof WbSession !== "undefined") WbSession.clear();
        /* /app/... 下 reload 会再次请求深链，若未部署 spa-dist 或回退异常易 404；相对 login.html 会变成 /app/login.html 也错 */
        location.replace("/login.html?next=" + encodeURIComponent(pageNext()));
      });
    });
  }

  function init() {
    var host = document.getElementById("wb-nav-auth-host");
    if (!host) return;

    if (typeof WbSession === "undefined" || !WbSession.get()) {
      renderGuest(host);
      return;
    }

    fetch("/api/auth/me", WbSession.withAuth({}))
      .then(function (r) {
        return r.json();
      })
      .then(function (data) {
        if (data.ok && data.user) {
          var n = data.user.display_name || data.user.username || "用户";
          if (isWbEmbedShell()) {
            host.innerHTML =
              '<button type="button" class="btn btn-link btn-sm p-0 px-2 text-decoration-none" style="color: var(--wb-purple, #7b61ff)" id="wb-btn-logout">退出登录</button>';
          } else {
            host.innerHTML =
              '<div class="text-muted text-truncate px-2 mb-1" title="' +
              WbWebUtils.esc(n) +
              '">' +
              WbWebUtils.esc(n) +
              '</div><button type="button" class="btn btn-link btn-sm p-0 px-2 text-decoration-none" style="color: var(--wb-purple, #7b61ff)" id="wb-btn-logout">退出登录</button>';
          }
          var btn = document.getElementById("wb-btn-logout");
          if (btn) bindLogout(btn);
        } else {
          if (typeof WbSession !== "undefined") WbSession.clear();
          renderGuest(host);
        }
      })
      .catch(function () {
        renderGuest(host);
      });
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
