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
