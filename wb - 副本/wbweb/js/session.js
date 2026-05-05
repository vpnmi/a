/**
 * 登录会话：与 api_server 的 X-Session-Token 配合。
 * 使用 localStorage，同源下多标签页/新窗口共享，免重复登录。
 * get 时若仅有旧版 sessionStorage 中的 token，会迁移到 localStorage。
 */
(function (w) {
  "use strict";
  var KEY = "wb_session_token";
  var IMPERSONATE_KEY = "wb_impersonate_user_id";

  function removeLegacySession() {
    try {
      sessionStorage.removeItem(KEY);
    } catch (e) {}
  }

  w.WbSession = {
    get: function () {
      try {
        var t = localStorage.getItem(KEY) || "";
        if (t) {
          return t;
        }
        var legacy = sessionStorage.getItem(KEY) || "";
        if (legacy) {
          localStorage.setItem(KEY, legacy);
          removeLegacySession();
          return legacy;
        }
        return "";
      } catch (e) {
        return "";
      }
    },
    set: function (token) {
      try {
        if (token) {
          localStorage.setItem(KEY, token);
          removeLegacySession();
        } else {
          localStorage.removeItem(KEY);
          removeLegacySession();
        }
      } catch (e) {}
    },
    clear: function () {
      this.set("");
      try {
        localStorage.removeItem("wb_excel_publish_queue_v1");
      } catch (e) {}
      this.clearImpersonate();
    },
    /**
     * 超管身份切换：把某个用户 uid 存在 localStorage，之后所有 fetch 自动带
     * X-Impersonate-User-Id 请求头；后端 _get_auth_user 若确认当前会话是超管
     * 则返回目标用户 dict，让 handler 以目标用户身份读写数据。
     */
    setImpersonate: function (uid) {
      try {
        var n = parseInt(String(uid || ""), 10);
        if (isNaN(n) || n <= 0) {
          localStorage.removeItem(IMPERSONATE_KEY);
        } else {
          localStorage.setItem(IMPERSONATE_KEY, String(n));
        }
      } catch (e) {}
    },
    getImpersonate: function () {
      try {
        var raw = localStorage.getItem(IMPERSONATE_KEY) || "";
        var n = parseInt(raw, 10);
        return isNaN(n) || n <= 0 ? 0 : n;
      } catch (e) {
        return 0;
      }
    },
    clearImpersonate: function () {
      try {
        localStorage.removeItem(IMPERSONATE_KEY);
      } catch (e) {}
    },
    /** fetch 选项合并鉴权头 */
    withAuth: function (opts) {
      opts = opts || {};
      var h = Object.assign({}, opts.headers || {});
      var t = this.get();
      if (t) h["X-Session-Token"] = t;
      var imp = this.getImpersonate();
      if (imp > 0) h["X-Impersonate-User-Id"] = String(imp);
      opts.headers = h;
      return opts;
    },
  };

  /**
   * 带鉴权 + 自动 401/503 处理的 fetch 封装。
   * 用法：
   *   WbHttp.json("/api/foo", { method: "GET" }).then(res => {
   *     if (!res.ok) return;         // 401/503/4xx/5xx 已被内部处理，不用再写判断
   *     // res.data 是解析后的 JSON
   *   });
   * 可选参数：
   *   onAuthLost(status)  — 401 回调（默认：清 session，跳 login.html?next=当前页）
   *   onDbDown(status, d) — 503 回调（默认：alert 一次 "数据库暂时不可用"）
   *   silent             — true 时关闭默认的 onDbDown alert
   * 返回：{ ok, status, data, error } 统一对象；解析失败时 data={}。
   */
  function wbHttpAuthLostDefault() {
    try { w.WbSession.clear(); } catch (e) {}
    var next = "";
    try {
      var parts = (location.pathname || "").split("/");
      next = parts[parts.length - 1] || "";
    } catch (e) {}
    try {
      location.href = "login.html" + (next ? "?next=" + encodeURIComponent(next) : "");
    } catch (e) {}
  }

  var dbDownAlertThrottleTs = 0;
  function wbHttpDbDownDefault(status, data) {
    var now = Date.now();
    if (now - dbDownAlertThrottleTs < 3000) return;  // 3s 内不重复弹
    dbDownAlertThrottleTs = now;
    var msg = (data && data.error) || "数据库暂时不可用，请稍后重试";
    try { window.alert(msg); } catch (e) {}
  }

  w.WbHttp = {
    /**
     * 发起带鉴权的 fetch，统一解析 JSON 并处理 401/503。
     * @param {string} url
     * @param {RequestInit=} opts
     * @param {{onAuthLost?:Function,onDbDown?:Function,silent?:boolean}=} handlers
     * @returns {Promise<{ok:boolean,status:number,data:any,error?:string}>}
     */
    json: function (url, opts, handlers) {
      handlers = handlers || {};
      return fetch(url, w.WbSession.withAuth(opts || {})).then(function (r) {
        return r.text().then(function (text) {
          var data = {};
          try { data = text ? JSON.parse(text) : {}; } catch (e) { data = { raw_text: text }; }
          // 401：session 失效 / DB 抖动走 _ensure_login 时可能先被打成 401
          if (r.status === 401) {
            (handlers.onAuthLost || wbHttpAuthLostDefault)(r.status);
            return { ok: false, status: 401, data: data, error: "401" };
          }
          // 503：DB 抖动兜底（服务端已改造：DB 故障统一转 503 不清 session）
          if (r.status === 503) {
            if (!handlers.silent) (handlers.onDbDown || wbHttpDbDownDefault)(r.status, data);
            return { ok: false, status: 503, data: data, error: (data && data.error) || "db_down" };
          }
          return {
            ok: r.ok && (data == null || data.ok !== false),
            status: r.status,
            data: data,
            error: (data && data.error) ? String(data.error) : (r.ok ? "" : ("HTTP " + r.status)),
          };
        });
      });
    },
  };
})(typeof window !== "undefined" ? window : this);
