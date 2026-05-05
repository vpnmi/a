(function () {
  "use strict";

  function showErr(msg) {
    var el = document.getElementById("login-error");
    if (!el) return;
    el.textContent = msg || "";
    el.classList.toggle("d-none", !msg);
  }

  document.getElementById("form-login") &&
    document.getElementById("form-login").addEventListener("submit", function (e) {
      e.preventDefault();
      showErr("");
      var u = (document.getElementById("login-username").value || "").trim();
      var p = document.getElementById("login-password").value || "";
      if (!u || !p) {
        showErr("请填写用户名和密码");
        return;
      }
      var btn = document.getElementById("btn-login");
      btn.disabled = true;
      fetch("/api/auth/login", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ username: u, password: p }),
      })
        .then(function (r) {
          return r.json();
        })
        .then(function (data) {
          if (data.ok && data.token) {
            if (typeof WbSession !== "undefined") WbSession.set(data.token);
            var next = new URLSearchParams(location.search).get("next") || "/app/";
            if (next.charAt(0) === "/" && next.indexOf("//") !== 0) {
              location.href = next;
              return;
            }
            if (next === "app" || next.indexOf("app/") === 0) {
              location.href = "/" + (next === "app" ? "app/" : next);
              return;
            }
            var qi = next.indexOf("?");
            var nextPath = qi >= 0 ? next.slice(0, qi) : next;
            var nextQs = qi >= 0 ? next.slice(qi) : "";
            if (!/^[a-zA-Z0-9._-]+\.html$/.test(nextPath)) {
              location.href = "/app/";
              return;
            }
            location.href = nextPath + nextQs;
          } else {
            showErr(data.error || "登录失败");
          }
        })
        .catch(function (err) {
          showErr("网络错误：" + (err.message || String(err)));
        })
        .finally(function () {
          btn.disabled = false;
        });
    });
})();
