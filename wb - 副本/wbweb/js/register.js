(function () {
  "use strict";

  function showErr(msg) {
    var el = document.getElementById("reg-error");
    if (!el) return;
    el.textContent = msg || "";
    el.classList.toggle("d-none", !msg);
  }

  document.getElementById("form-register") &&
    document.getElementById("form-register").addEventListener("submit", function (e) {
      e.preventDefault();
      showErr("");
      var u = (document.getElementById("reg-username").value || "").trim();
      var p = document.getElementById("reg-password").value || "";
      var p2 = document.getElementById("reg-password2").value || "";
      var email = (document.getElementById("reg-email").value || "").trim();
      var dn = (document.getElementById("reg-display").value || "").trim();
      if (p !== p2) {
        showErr("两次密码不一致");
        return;
      }
      var btn = document.getElementById("btn-register");
      btn.disabled = true;
      fetch("/api/auth/register", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          username: u,
          password: p,
          email: email || undefined,
          display_name: dn || undefined,
        }),
      })
        .then(function (r) {
          return r.json();
        })
        .then(function (data) {
          if (data.ok) {
            location.href = "login.html?registered=1";
          } else {
            showErr(data.error || "注册失败");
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
