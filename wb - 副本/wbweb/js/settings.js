/**
 * 全局设置：查询 seller-info → 登录用户自动写入数据库（一个 Token 一间店）；列表展示已保存店铺
 */
(function () {
  "use strict";

  function authPageNext() {
    var parts = (location.pathname || "").split("/");
    return parts[parts.length - 1] || "settings.html";
  }

  function redirectToLogin() {
    if (typeof WbSession !== "undefined") WbSession.clear();
    location.href = "login.html?next=" + encodeURIComponent(authPageNext());
  }

  var lastToken = "";
  var lastSeller = null;

  function formatValue(v) {
    if (v === null || v === undefined) return "—";
    if (typeof v === "object") return "<pre class=\"mb-0 small\">" + WbWebUtils.esc(JSON.stringify(v, null, 2)) + "</pre>";
    return WbWebUtils.esc(String(v));
  }

  function fieldLabelZh(k) {
    if (k === "sid" || k === "SID") return "店铺ID（sid）";
    if (k === "name") return "注册公司主体（seller-info）";
    if (k === "tradeMark") return "商标/店铺展示名";
    return k;
  }

  function renderSellerCard(container, data) {
    if (!data || typeof data !== "object" || Object.keys(data).length === 0) {
      container.innerHTML = '<p class="text-muted mb-0">接口未返回字段，仍将保存密钥与空快照。</p>';
      return;
    }
    var sidVal = data.sid != null ? data.sid : data.SID;
    var sidBanner = "";
    if (sidVal != null && String(sidVal).trim() !== "") {
      sidBanner =
        '<div class="alert alert-light border py-2 px-3 mb-3">' +
        '<div class="small text-muted mb-1">店铺唯一标识（与列表「店铺ID」列一致）</div>' +
        '<div class="font-monospace small user-select-all text-break">' +
        WbWebUtils.esc(String(sidVal)) +
        "</div></div>";
    }
    var keys = Object.keys(data).slice();
    keys.sort(function (a, b) {
      var ak = a.toLowerCase();
      var bk = b.toLowerCase();
      if (ak === "sid") return -1;
      if (bk === "sid") return 1;
      return a.localeCompare(b);
    });
    var rows = keys
      .map(function (k) {
        return (
          "<dt class=\"col-sm-3 text-muted small\">" +
          WbWebUtils.esc(fieldLabelZh(k)) +
          "</dt><dd class=\"col-sm-9\">" +
          formatValue(data[k]) +
          "</dd>"
        );
      })
      .join("");
    container.innerHTML = sidBanner + '<dl class="row mb-0">' + rows + "</dl>";
  }

  function setLoading(btn, loading) {
    btn.disabled = loading;
    var sp = btn.querySelector(".wb-btn-spinner");
    if (sp) sp.classList.toggle("d-none", !loading);
  }

  function updateSaveShopUi() {
    var btn = document.getElementById("wb-btn-save-shop");
    var link = document.getElementById("wb-link-login-save");
    var hasSession = typeof WbSession !== "undefined" && !!WbSession.get();
    var canSave = hasSession && lastSeller !== null && lastToken;
    if (btn) {
      btn.classList.toggle("d-none", lastSeller === null || !lastToken);
      btn.disabled = !canSave;
    }
    if (link) {
      link.classList.toggle("d-none", hasSession);
    }
  }

  function showSaveOk(text) {
    var el = document.getElementById("wb-save-shop-msg");
    if (!el) return;
    if (!text) {
      el.classList.add("d-none");
      el.textContent = "";
      return;
    }
    el.textContent = text;
    el.classList.remove("d-none");
  }

  function showSyncWarehousesMsg(text, isError) {
    var el = document.getElementById("wb-sync-warehouses-msg");
    if (!el) return;
    if (!text) {
      el.classList.add("d-none");
      el.textContent = "";
      el.classList.remove("alert-danger", "alert-info", "alert-success");
      return;
    }
    el.textContent = text;
    el.classList.remove("d-none");
    el.classList.remove("alert-danger", "alert-info", "alert-success");
    el.classList.add(isError ? "alert-danger" : "alert-success");
  }

  /** 纯前端直连 Wildberries（与扩展 wb_direct_test 同一组 URL，用于观察 CORS） */
  function wbFeAuthHeaders(token) {
    var t = (token || "").replace(/^\s+|\s+$/g, "");
    var auth = t.indexOf("eyJ") === 0 ? "Bearer " + t : "ApiKey " + t;
    return { "Content-Type": "application/json", Authorization: auth };
  }

  function clipFeStr(s, n) {
    var x = String(s || "");
    return x.length <= n ? x : x.slice(0, n) + "…";
  }

  function appendFeWbLine(lines, step, httpStatus, reachable, okHint, detail) {
    lines.push(step);
    lines.push(
      "  连通:" +
        (reachable ? "是" : "否") +
        " HTTP:" +
        (httpStatus != null ? String(httpStatus) : "—") +
        " " +
        (okHint || "")
    );
    if (detail) lines.push("  " + clipFeStr(detail, 1200));
    lines.push("");
  }

  function runFeWbApiThreeTests(token, outPre, btn) {
    var h = wbFeAuthHeaders(token);
    var lines = [];
    outPre.textContent = "测试中…";

    function step1() {
      return fetch("https://common-api.wildberries.ru/api/v1/seller-info", {
        method: "GET",
        headers: h,
      })
        .then(function (r) {
          return r.text().then(function (text) {
            var okHint = r.ok ? "HTTP 成功" : "HTTP " + r.status;
            if (r.ok) {
              try {
                var j = JSON.parse(text);
                okHint = "成功 · sid=" + String(j.sid != null ? j.sid : "?");
              } catch (e1) {
                okHint = "HTTP " + r.status + " · 响应非 JSON";
              }
            }
            appendFeWbLine(
              lines,
              "① common-api · GET /api/v1/seller-info（拉取卖家信息）",
              r.status,
              true,
              okHint,
              text
            );
          });
        })
        .catch(function (e) {
          appendFeWbLine(
            lines,
            "① common-api · GET /api/v1/seller-info",
            null,
            false,
            "失败（多为 CORS 或网络）：" + (e.message || String(e)),
            ""
          );
        });
    }

    function step2() {
      var body = JSON.stringify({
        settings: { cursor: { limit: 1 }, filter: {}, sort: { ascending: false } },
      });
      return fetch("https://content-api.wildberries.ru/content/v2/get/cards/list", {
        method: "POST",
        headers: h,
        body: body,
      })
        .then(function (r) {
          return r.text().then(function (text) {
            var okHint;
            if (r.ok) okHint = "成功 · 可拉取商品卡列表（Content 权限足够）";
            else if (r.status === 401) okHint = "401 · Token 无效或过期";
            else if (r.status === 403)
              okHint = "403 · 已连上 content-api；可能 Token 权限类别不足";
            else okHint = "HTTP " + r.status + " · 已连上 content-api";
            appendFeWbLine(
              lines,
              "② content-api · POST /content/v2/get/cards/list（最小页）",
              r.status,
              true,
              okHint,
              text
            );
          });
        })
        .catch(function (e) {
          appendFeWbLine(
            lines,
            "② content-api · POST /content/v2/get/cards/list",
            null,
            false,
            "失败（多为 CORS 或网络）：" + (e.message || String(e)),
            ""
          );
        });
    }

    function step3() {
      return fetch("https://discounts-prices-api.wildberries.ru/api/v2/upload/task", {
        method: "POST",
        headers: h,
        body: JSON.stringify({ data: [] }),
      })
        .then(function (r) {
          return r.text().then(function (text) {
            var okHint;
            if (r.status === 400)
              okHint =
                "400 · 已连上价折网关；空 data 被拒绝属预期（未执行真实改价）";
            else if (r.ok) okHint = "HTTP " + r.status;
            else if (r.status === 401) okHint = "401 · Token 无效";
            else if (r.status === 403) okHint = "403 · 可能缺 Prices/Discounts 权限";
            else okHint = "HTTP " + r.status;
            appendFeWbLine(
              lines,
              "③ discounts-prices-api · POST /api/v2/upload/task（空 data 探测）",
              r.status,
              true,
              okHint,
              text
            );
          });
        })
        .catch(function (e) {
          appendFeWbLine(
            lines,
            "③ discounts-prices-api · POST /api/v2/upload/task",
            null,
            false,
            "失败（多为 CORS 或网络）：" + (e.message || String(e)),
            ""
          );
        });
    }

    step1()
      .then(function () {
        return step2();
      })
      .then(function () {
        return step3();
      })
      .finally(function () {
        outPre.textContent = lines.join("\n").trim() || "无输出";
        if (btn) setLoading(btn, false);
      });
  }

  /** POST /api/user/shops：写入当前 Token + seller 快照（一个 key 对应一条记录，重复则更新） */
  function persistShop(token, seller) {
    if (typeof WbSession === "undefined" || !WbSession.get()) {
      return Promise.resolve({ ok: false, error: "未登录" });
    }
    return fetch(
      "/api/user/shops",
      WbSession.withAuth({
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          token: token,
          seller: seller && typeof seller === "object" ? seller : {},
        }),
      })
    ).then(function (r) {
      if (r.status === 401) {
        redirectToLogin();
        return { ok: false, error: "401" };
      }
      return r.json();
    });
  }

  function syncWarehousesForSellerSid(sellerSid) {
    var sid = String(sellerSid || "").trim();
    if (!sid) return Promise.resolve({ ok: false, error: "缺少 seller_sid" });
    if (typeof WbSession === "undefined" || !WbSession.get()) {
      return Promise.resolve({ ok: false, error: "未登录" });
    }
    return fetch(
      "/api/user/shops/warehouses-sync",
      WbSession.withAuth({
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ seller_sid: sid }),
      })
    ).then(function (r) {
      if (r.status === 401) {
        redirectToLogin();
        return { ok: false, error: "401" };
      }
      return r.json();
    });
  }

  function dashIfEmpty(s) {
    if (s == null) return "—";
    var t = String(s).trim();
    return t ? t : "—";
  }

  function bindLogoutThen(goHref) {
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
      if (goHref) location.href = goHref;
      else location.reload();
    });
  }

  function loadUserInfoPanel() {
    var lead = document.getElementById("wb-settings-user-lead");
    var elId = document.getElementById("wb-settings-user-id");
    var elUser = document.getElementById("wb-settings-username");
    var elDn = document.getElementById("wb-settings-display-name");
    var elEm = document.getElementById("wb-settings-email");
    if (!lead || !elId || !elUser || !elDn || !elEm) return;

    if (typeof WbSession === "undefined" || !WbSession.get()) {
      lead.textContent = "未检测到本地会话；请先登录。";
      elId.textContent = "—";
      elUser.textContent = "—";
      elDn.textContent = "—";
      elEm.textContent = "—";
      return;
    }

    lead.textContent = "加载中…";
    fetch("/api/auth/me", WbSession.withAuth({}))
      .then(function (r) {
        return r.json().then(function (data) {
          return { ok: r.ok, data: data };
        });
      })
      .then(function (res) {
        var data = res.data || {};
        if (!res.ok || !data.ok || !data.user) {
          lead.textContent = "会话无效或已过期，请重新登录。";
          elId.textContent = "—";
          elUser.textContent = "—";
          elDn.textContent = "—";
          elEm.textContent = "—";
          if (typeof WbSession !== "undefined") WbSession.clear();
          return;
        }
        var u = data.user;
        lead.textContent = "当前已登录（与 Web 端共用会话体系）。";
        elId.textContent = u.id != null ? String(u.id) : "—";
        elUser.textContent = dashIfEmpty(u.username);
        elDn.textContent = dashIfEmpty(u.display_name);
        elEm.textContent = dashIfEmpty(u.email);
      })
      .catch(function () {
        lead.textContent = "无法拉取用户信息，请检查网络后刷新。";
      });
  }

  function fillWhTestShopSelect(shops) {
    var sel = document.getElementById("wb-wh-test-sid");
    var btn = document.getElementById("wb-btn-wh-fetch-test");
    var btnOff = document.getElementById("wb-btn-offices-fetch-test");
    if (!sel || !btn) return;
    var prev = sel.value;
    sel.innerHTML = "";
    var list = Array.isArray(shops) ? shops : [];
    if (typeof WbSession === "undefined" || !WbSession.get()) {
      var o0 = document.createElement("option");
      o0.value = "";
      o0.textContent = "请先登录";
      sel.appendChild(o0);
      sel.disabled = true;
      btn.disabled = true;
      if (btnOff) btnOff.disabled = true;
      return;
    }
    if (list.length === 0) {
      var o1 = document.createElement("option");
      o1.value = "";
      o1.textContent = "暂无绑定店铺";
      sel.appendChild(o1);
      sel.disabled = true;
      btn.disabled = true;
      if (btnOff) btnOff.disabled = true;
      return;
    }
    var optAll = document.createElement("option");
    optAll.value = "";
    optAll.textContent = "全部已绑定店铺（逐个拉取）";
    sel.appendChild(optAll);
    list.forEach(function (s) {
      var sid = s && s.seller_sid ? String(s.seller_sid).trim() : "";
      if (!sid) return;
      var o = document.createElement("option");
      o.value = sid;
      var nm = (s.shop_name || sid).trim();
      o.textContent = nm.length > 100 ? nm.slice(0, 100) + "…" : nm;
      sel.appendChild(o);
    });
    sel.disabled = false;
    btn.disabled = false;
    if (btnOff) btnOff.disabled = false;
    if (prev) {
      var ok = false;
      for (var i = 0; i < sel.options.length; i++) {
        if (sel.options[i].value === prev) {
          ok = true;
          break;
        }
      }
      if (ok) sel.value = prev;
    }
  }

  function loadMyShops() {
    var empty = document.getElementById("wb-my-shops-empty");
    var wrap = document.getElementById("wb-my-shops-wrap");
    var tbody = document.getElementById("wb-my-shops-tbody");
    if (!empty || !wrap || !tbody) return;

    if (typeof WbSession === "undefined" || !WbSession.get()) {
      empty.textContent = "未登录时不展示关联店铺；登录后自动加载。";
      empty.classList.remove("d-none");
      wrap.classList.add("d-none");
      fillWhTestShopSelect([]);
      return;
    }

    empty.textContent = "加载中…";
    empty.classList.remove("d-none");
    wrap.classList.add("d-none");

    fetch("/api/user/shops", WbSession.withAuth({}))
      .then(function (r) {
        if (r.status === 401) {
          redirectToLogin();
          return Promise.reject(new Error("401"));
        }
        return r.json();
      })
      .then(function (data) {
        if (!data) return;
        if (!data.ok) {
          empty.textContent = data.error || "无法加载店铺列表";
          empty.classList.remove("d-none");
          wrap.classList.add("d-none");
          fillWhTestShopSelect([]);
          return;
        }
        var shops = data.shops || [];
        if (shops.length === 0) {
          empty.textContent = "暂无店铺；在下方粘贴密钥并点击「提交 wb密钥」，系统会自动保存店铺并同步仓库信息。";
          empty.classList.remove("d-none");
          wrap.classList.add("d-none");
          fillWhTestShopSelect([]);
          return;
        }
        empty.classList.add("d-none");
        wrap.classList.remove("d-none");
        fillWhTestShopSelect(shops);
        tbody.innerHTML = shops
          .map(function (s) {
            var sidCell = s.seller_sid
              ? '<span class="font-monospace small user-select-all text-break">' + WbWebUtils.esc(s.seller_sid) + "</span>"
              : "—";
            return (
              "<tr><td>" +
              WbWebUtils.esc(s.shop_name || "—") +
              "</td><td class=\"small\">" +
              WbWebUtils.esc(s.seller_registered_name || "—") +
              "</td><td>" +
              sidCell +
              '</td><td class="font-monospace small">' +
              WbWebUtils.esc(s.token_hint || "—") +
              '</td><td class="small">' +
              WbWebUtils.esc(s.created_at || "") +
              "</td></tr>"
            );
          })
          .join("");
      })
      .catch(function (e) {
        if (e && e.message === "401") return;
        empty.textContent = "网络错误，无法加载店铺列表";
        empty.classList.remove("d-none");
        wrap.classList.add("d-none");
        fillWhTestShopSelect([]);
      });
  }

  function init() {
    var btn = document.getElementById("wb-btn-fetch-seller");
    var btnSyncWh = document.getElementById("wb-btn-sync-shop-warehouses");
    var btnSave = document.getElementById("wb-btn-save-shop");
    var input = document.getElementById("wb-token-input");
    var errEl = document.getElementById("wb-seller-error");
    var card = document.getElementById("wb-seller-result-card");
    var body = document.getElementById("wb-seller-result-body");

    function showErr(msg) {
      if (!errEl) return;
      errEl.textContent = msg || "";
      errEl.classList.toggle("d-none", !msg);
    }

    if (input) {
      input.addEventListener("input", function () {
        showErr("");
      });
      input.addEventListener("focus", function () {
        showErr("");
      });
    }

    loadMyShops();
    loadUserInfoPanel();
    updateSaveShopUi();
    showSyncWarehousesMsg("", false);

    var btnSwitch = document.getElementById("wb-settings-btn-switch-account");
    var btnLogout = document.getElementById("wb-settings-btn-logout");
    if (btnSwitch) {
      btnSwitch.addEventListener("click", function () {
        bindLogoutThen("login.html?next=" + encodeURIComponent(authPageNext()));
      });
    }
    if (btnLogout) {
      btnLogout.addEventListener("click", function () {
        bindLogoutThen(null);
      });
    }

    if (btn && input && body && card) {
      btn.addEventListener("click", function () {
        showErr("");
        showSaveOk("");
        // 始终以输入框当前内容为准（避免 lastToken 与界面不一致）
        var token = (input.value || "").replace(/^\s+|\s+$/g, "");
        lastToken = token;
        lastSeller = null;
        updateSaveShopUi();
        card.classList.add("d-none");
        body.innerHTML = "";

        if (!token) {
          showErr("请先粘贴 WB API Token。");
          return;
        }

        setLoading(btn, true);
        var req = {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ token: token }),
        };
        fetch(
          "/api/wb/seller-info",
          typeof WbSession !== "undefined" ? WbSession.withAuth(req) : req
        )
          .then(function (r) {
            if (r.status === 401) {
              redirectToLogin();
              return Promise.reject(new Error("401"));
            }
            return r.json();
          })
          .then(function (j) {
            if (!j) return;
            if (j.ok) {
              lastSeller = j.seller && typeof j.seller === "object" ? j.seller : {};
              renderSellerCard(body, lastSeller);
              card.classList.remove("d-none");
              // 已登录：提交后写入数据库（密钥 + 店铺信息）并同步该店铺仓库缓存。
              if (typeof WbSession !== "undefined" && WbSession.get()) {
                return persistShop(lastToken, lastSeller).then(function (res) {
                  if (res.ok) {
                    var sid = (lastSeller && (lastSeller.sid || lastSeller.SID)) || "";
                    return syncWarehousesForSellerSid(sid).then(function (whRes) {
                      if (whRes && whRes.ok) {
                        showSaveOk(
                          (res.message || "店铺信息已保存。") +
                            " 已同步该店铺仓库到数据库。"
                        );
                      } else {
                        showSaveOk(
                          (res.message || "店铺信息已保存。") +
                            " 仓库同步失败，请点击上方「同步店铺仓库信息」。"
                        );
                      }
                      loadMyShops();
                    });
                  } else if (res.error && res.error !== "401") {
                    showErr("提交成功，但保存失败：" + res.error + "（可点「重新保存到数据库」重试）");
                  }
                });
              }
            } else {
              showErr(j.error || "提交失败");
            }
          })
          .catch(function (e) {
            if (e && e.message === "401") return;
            showErr("网络错误：" + (e.message || String(e)));
          })
          .finally(function () {
            setLoading(btn, false);
            updateSaveShopUi();
          });
      });
    }

    var btnWhTest = document.getElementById("wb-btn-wh-fetch-test");
    var selWhTest = document.getElementById("wb-wh-test-sid");
    var outWhTest = document.getElementById("wb-wh-fetch-test-out");
    if (btnWhTest && selWhTest) {
      btnWhTest.addEventListener("click", function () {
        if (outWhTest) {
          outWhTest.classList.add("d-none");
          outWhTest.textContent = "";
        }
        if (typeof WbSession === "undefined" || !WbSession.get()) {
          if (outWhTest) {
            outWhTest.textContent = "请先登录";
            outWhTest.classList.remove("d-none");
          }
          return;
        }
        var sid = String(selWhTest.value || "").trim();
        setLoading(btnWhTest, true);
        fetch(
          "/api/user/shops/warehouses-fetch-test",
          WbSession.withAuth({
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(sid ? { seller_sid: sid } : {}),
          })
        )
          .then(function (r) {
            if (r.status === 401) {
              redirectToLogin();
              return Promise.reject(new Error("401"));
            }
            return r.json();
          })
          .then(function (j) {
            if (!outWhTest) return;
            outWhTest.textContent = JSON.stringify(j, null, 2);
            outWhTest.classList.remove("d-none");
          })
          .catch(function (e) {
            if (e && e.message === "401") return;
            if (outWhTest) {
              outWhTest.textContent = "请求失败：" + (e.message || String(e));
              outWhTest.classList.remove("d-none");
            }
          })
          .finally(function () {
            setLoading(btnWhTest, false);
          });
      });
    }

    var btnOfficesTest = document.getElementById("wb-btn-offices-fetch-test");
    var inpOffCargo = document.getElementById("wb-offices-cargo-type");
    var inpOffDel = document.getElementById("wb-offices-delivery-type");
    if (btnOfficesTest && selWhTest) {
      btnOfficesTest.addEventListener("click", function () {
        if (outWhTest) {
          outWhTest.classList.add("d-none");
          outWhTest.textContent = "";
        }
        if (typeof WbSession === "undefined" || !WbSession.get()) {
          if (outWhTest) {
            outWhTest.textContent = "请先登录";
            outWhTest.classList.remove("d-none");
          }
          return;
        }
        var body = {};
        var sidPick = String(selWhTest.value || "").trim();
        if (sidPick) body.seller_sid = sidPick;
        if (inpOffCargo && String(inpOffCargo.value).trim() !== "") {
          var c = parseInt(inpOffCargo.value, 10);
          if (!isNaN(c)) body.cargo_type = c;
        }
        if (inpOffDel && String(inpOffDel.value).trim() !== "") {
          var d = parseInt(inpOffDel.value, 10);
          if (!isNaN(d)) body.delivery_type = d;
        }
        setLoading(btnOfficesTest, true);
        fetch(
          "/api/user/shops/offices-fetch-test",
          WbSession.withAuth({
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(body),
          })
        )
          .then(function (r) {
            if (r.status === 401) {
              redirectToLogin();
              return Promise.reject(new Error("401"));
            }
            return r.json();
          })
          .then(function (j) {
            if (!outWhTest) return;
            outWhTest.textContent = JSON.stringify(j, null, 2);
            outWhTest.classList.remove("d-none");
          })
          .catch(function (e) {
            if (e && e.message === "401") return;
            if (outWhTest) {
              outWhTest.textContent = "请求失败：" + (e.message || String(e));
              outWhTest.classList.remove("d-none");
            }
          })
          .finally(function () {
            setLoading(btnOfficesTest, false);
          });
      });
    }

    if (btnSyncWh) {
      btnSyncWh.addEventListener("click", function () {
        showErr("");
        showSaveOk("");
        showSyncWarehousesMsg("", false);
        if (typeof WbSession === "undefined" || !WbSession.get()) {
          showSyncWarehousesMsg("请先登录", true);
          return;
        }
        setLoading(btnSyncWh, true);
        fetch(
          "/api/user/shops/warehouses-sync",
          WbSession.withAuth({
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: "{}",
          })
        )
          .then(function (r) {
            if (r.status === 401) {
              redirectToLogin();
              return Promise.reject(new Error("401"));
            }
            return r.json();
          })
          .then(function (j) {
            if (!j) return;
            var siBad = Array.isArray(j.results)
              ? j.results.filter(function (x) {
                  return !x.seller_info_refreshed && (x.seller_info_error || "").trim();
                })
              : [];
            var siSuffix = "";
            if (siBad.length) {
              siSuffix =
                "；卖家信息未更新：" +
                siBad
                  .slice(0, 3)
                  .map(function (x) {
                    return (x.shop_name || x.seller_sid || "未知") + "（" + (x.seller_info_error || "") + "）";
                  })
                  .join("；");
            }
            if (j.ok) {
              showSyncWarehousesMsg((j.message || "店铺仓库信息同步成功。") + siSuffix, false);
            } else {
              var msg = j.error || j.message || "店铺仓库同步失败";
              if (Array.isArray(j.results) && j.results.length) {
                var bad = j.results.filter(function (x) { return !x.ok; }).slice(0, 3);
                if (bad.length) {
                  msg +=
                    "；失败店铺：" +
                    bad
                      .map(function (x) {
                        return (x.shop_name || x.seller_sid || "未知") + "（" + (x.error || "失败") + "）";
                      })
                      .join("；");
                }
              }
              showSyncWarehousesMsg(msg + siSuffix, true);
            }
            loadMyShops();
          })
          .catch(function (e) {
            if (e && e.message === "401") return;
            showSyncWarehousesMsg("同步失败：" + (e.message || String(e)), true);
            loadMyShops();
          })
          .finally(function () {
            setLoading(btnSyncWh, false);
          });
      });
    }

    if (btnSave) {
      btnSave.addEventListener("click", function () {
        showSaveOk("");
        showErr("");
        var token = (input && (input.value || "").replace(/^\s+|\s+$/g, "")) || lastToken;
        if (!token) {
          showErr("请先粘贴 WB API Token");
          return;
        }
        if (lastSeller === null) {
          showErr("请先点击「提交 wb密钥」");
          return;
        }
        if (typeof WbSession === "undefined" || !WbSession.get()) {
          showErr("请先登录");
          return;
        }
        lastToken = token;
        btnSave.disabled = true;
        persistShop(lastToken, lastSeller)
          .then(function (j) {
            if (j.ok) {
              showSaveOk(j.message || "已保存");
              loadMyShops();
            } else {
              showErr(j.error || "保存失败");
            }
          })
          .catch(function (e) {
            showErr("网络错误：" + (e.message || String(e)));
          })
          .finally(function () {
            updateSaveShopUi();
          });
      });
    }

    var btnFeWb = document.getElementById("wb-btn-fe-wbapi-test");
    var btnFeWbDb = document.getElementById("wb-btn-fe-wbapi-test-from-db");
    var outFeWb = document.getElementById("wb-fe-wbapi-test-out");
    if (btnFeWbDb && outFeWb) {
      btnFeWbDb.addEventListener("click", function () {
        var selWh = document.getElementById("wb-wh-test-sid");
        var sid = selWh && selWh.value ? String(selWh.value).replace(/^\s+|\s+$/g, "") : "";
        if (!sid) {
          outFeWb.textContent =
            "请先在「仓库 API 测试」里选择一间具体店铺（不要选「全部已绑定店铺」）。";
          return;
        }
        if (typeof WbSession === "undefined" || !WbSession.get()) {
          outFeWb.textContent = "请先登录采集台。";
          return;
        }
        setLoading(btnFeWbDb, true);
        outFeWb.textContent = "正在从服务器读取该店铺 Token…";
        fetch(
          "/api/chajian/wb-token?seller_sid=" + encodeURIComponent(sid),
          WbSession.withAuth({ method: "GET" })
        )
          .then(function (r) {
            return r.text().then(function (text) {
              var j = {};
              try {
                j = text ? JSON.parse(text) : {};
              } catch (e2) {
                j = {};
              }
              return { r: r, j: j, raw: text };
            });
          })
          .then(function (o) {
            if (o.r.status === 404) {
              outFeWb.textContent =
                "接口不存在：请升级采集台到含 GET /api/chajian/wb-token 的版本，或改用下方「文本框 Token」按钮。";
              setLoading(btnFeWbDb, false);
              return;
            }
            if (o.r.status === 401) {
              setLoading(btnFeWbDb, false);
              redirectToLogin();
              return;
            }
            if (!o.j || !o.j.ok || !o.j.wb_api_token) {
              outFeWb.textContent = (o.j && o.j.error) || "拉取 Token 失败（HTTP " + o.r.status + "）";
              setLoading(btnFeWbDb, false);
              return;
            }
            runFeWbApiThreeTests(o.j.wb_api_token, outFeWb, btnFeWbDb);
          })
          .catch(function (e) {
            outFeWb.textContent = "拉取 Token 失败：" + (e.message || String(e));
            setLoading(btnFeWbDb, false);
          });
      });
    }
    if (btnFeWb && outFeWb) {
      btnFeWb.addEventListener("click", function () {
        var inputTok = document.getElementById("wb-token-input");
        var tok = (inputTok && (inputTok.value || "").replace(/^\s+|\s+$/g, "")) || "";
        if (!tok) {
          outFeWb.textContent =
            "请先在上方「WB API Token」文本框粘贴密钥，或使用「从库拉 Token」按钮。";
          return;
        }
        setLoading(btnFeWb, true);
        runFeWbApiThreeTests(tok, outFeWb, btnFeWb);
      });
    }

    document.addEventListener("visibilitychange", function () {
      if (!document.hidden) {
        loadMyShops();
        loadUserInfoPanel();
        updateSaveShopUi();
      }
    });
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
