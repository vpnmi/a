/**
 * 选品市场：按采集网点筛选（wb_office_catalog；列表主文案 label 与表格「发货仓」地址优先一致）。
 * WbSmWarehouseFilter.mount({
 *   authFetch, esc?, redirectToLogin?,
 *   getChipText, applyWarehouseSelection, clearWarehouseSelection, onApplied
 * })
 */
(function (global) {
  "use strict";

  function mount(opts) {
    var authFetch = opts.authFetch;
    var esc =
      opts.esc || (global.WbWebUtils && global.WbWebUtils.esc) || function (s) {
        return String(s);
      };
    var redirectToLogin = opts.redirectToLogin || function () {};
    var getChipText =
      opts.getChipText ||
      function () {
        return "";
      };
    var applyWarehouseSelection =
      opts.applyWarehouseSelection ||
      function () {};
    var clearWarehouseSelection =
      opts.clearWarehouseSelection ||
      function () {};
    var onApplied = opts.onApplied || function () {};

    var wh = { panelOpen: false, backdropEl: null, allItems: null, loading: false };

    function togglePanel(open) {
      wh.panelOpen = open === undefined ? !wh.panelOpen : !!open;
      var p = document.getElementById("sm-wh-panel");
      var t = document.getElementById("sm-wh-toggle");
      if (p) p.classList.toggle("d-none", !wh.panelOpen);
      if (t) t.setAttribute("aria-expanded", wh.panelOpen ? "true" : "false");
      if (wh.panelOpen) {
        if (!wh.backdropEl) {
          wh.backdropEl = document.createElement("div");
          wh.backdropEl.className = "sm-cat-panel-backdrop";
          wh.backdropEl.addEventListener("click", function () {
            togglePanel(false);
          });
          document.body.appendChild(wh.backdropEl);
        }
        wh.backdropEl.style.display = "block";
        renderChip();
        fetchItemsIfNeeded();
      } else if (wh.backdropEl) {
        wh.backdropEl.style.display = "none";
      }
    }

    function renderChip() {
      var el = document.getElementById("sm-wh-chip");
      if (!el) return;
      var n = String(getChipText() || "").trim();
      el.textContent = n ? "当前：" + n : "";
      el.classList.toggle("d-none", !n);
    }

    function normalizeItems(d) {
      if (d && d.ok && Array.isArray(d.items) && d.items.length) {
        return d.items.map(function (x) {
          return {
            office_id: parseInt(String(x.office_id || 0), 10) || 0,
            name: String(x.name != null ? x.name : "").trim(),
            label: String(x.label != null ? x.label : x.name != null ? x.name : "").trim(),
            address: String(x.address != null ? x.address : "").trim(),
          };
        });
      }
      if (d && d.ok && Array.isArray(d.names) && d.names.length) {
        return d.names.map(function (n) {
          var s = String(n || "").trim();
          return { office_id: 0, name: s, label: s, address: "" };
        });
      }
      return [];
    }

    function fetchItemsIfNeeded() {
      if (wh.allItems !== null) {
        filterAndRenderList();
        return;
      }
      if (wh.loading) return;
      wh.loading = true;
      var list = document.getElementById("sm-wh-list");
      if (list) list.innerHTML = '<div class="sm-cat-empty">加载网点列表…</div>';
      authFetch("/api/collected-products/warehouse-catalog-names", {})
        .then(function (r) {
          if (r.status === 401) {
            redirectToLogin();
            return Promise.reject(new Error("401"));
          }
          return r.json();
        })
        .then(function (d) {
          wh.loading = false;
          wh.allItems = normalizeItems(d);
          filterAndRenderList();
        })
        .catch(function (e) {
          wh.loading = false;
          wh.allItems = [];
          if (e && e.message === "401") return;
          var list2 = document.getElementById("sm-wh-list");
          if (list2)
            list2.innerHTML =
              '<div class="sm-cat-empty">加载失败：' + esc(e.message || String(e)) + "</div>";
        });
    }

    function itemMatches(it, q) {
      if (!q) return true;
      var blob = [it.label, it.name, it.address, String(it.office_id || "")]
        .join(" ")
        .toLowerCase();
      return blob.indexOf(q) >= 0;
    }

    function filterAndRenderList() {
      var inp = document.getElementById("sm-wh-search-input");
      var qRaw = inp ? inp.value : "";
      renderList(qRaw);
    }

    function renderList(qRaw) {
      var list = document.getElementById("sm-wh-list");
      if (!list) return;
      var q = String(qRaw || "").trim().toLowerCase();
      if (wh.allItems === null) {
        list.innerHTML = '<div class="sm-cat-empty">加载中…</div>';
        return;
      }
      var rows = wh.allItems.filter(function (it) {
        return itemMatches(it, q);
      });
      if (!rows.length) {
        list.innerHTML = '<div class="sm-cat-empty">无匹配网点</div>';
        return;
      }
      var parts = [];
      for (var i = 0; i < rows.length; i++) {
        var it = rows[i];
        var oid = it.office_id > 0 ? String(it.office_id) : "0";
        var lab = it.label || it.address || "";
        var meta = "office_id=" + oid;
        parts.push(
          '<button type="button" class="sm-cat-search-item sm-wh-item" data-office-id="' +
            esc(oid) +
            '" data-name="' +
            esc(it.name) +
            '" data-label="' +
            esc(lab) +
            '"><span class="sm-cat-search-name">' +
            esc(lab) +
            '</span><span class="sm-cat-search-meta">' +
            esc(meta) +
            "</span></button>"
        );
      }
      list.innerHTML = parts.join("");
      list.querySelectorAll("button.sm-wh-item").forEach(function (btn) {
        btn.addEventListener("click", function () {
          var oid = parseInt(btn.getAttribute("data-office-id") || "0", 10);
          var nm = btn.getAttribute("data-name") || "";
          var lab = btn.getAttribute("data-label") || nm;
          if (!isNaN(oid) && oid > 0) {
            applyWarehouseSelection({
              officeId: oid,
              name: nm,
              chipLabel: lab,
            });
          } else {
            applyWarehouseSelection({
              officeId: 0,
              name: nm,
              chipLabel: lab || nm,
            });
          }
          togglePanel(false);
          renderChip();
          onApplied();
        });
      });
    }

    function bind() {
      var t = document.getElementById("sm-wh-toggle");
      var cl = document.getElementById("sm-wh-clear");
      var inp = document.getElementById("sm-wh-search-input");
      if (t) {
        t.addEventListener("click", function (ev) {
          ev.stopPropagation();
          togglePanel();
        });
      }
      if (cl) {
        cl.addEventListener("click", function () {
          clearWarehouseSelection();
          renderChip();
          onApplied();
        });
      }
      if (inp) {
        inp.addEventListener("input", function () {
          if (wh.allItems !== null) renderList(inp.value);
        });
        inp.addEventListener("keydown", function (ev) {
          if (ev.key === "Escape") {
            inp.value = "";
            if (wh.allItems !== null) renderList("");
          }
        });
      }
      renderChip();
    }

    return { bind: bind, refreshChip: renderChip };
  }

  global.WbSmWarehouseFilter = { mount: mount };
})(typeof window !== "undefined" ? window : this);
