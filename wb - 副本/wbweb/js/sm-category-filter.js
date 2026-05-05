/**
 * 选品市场同款：多选级联类目（wb_subject_nodes / local-branches + subject_id 过滤）。
 * 各商品列表页：WbSmCategoryFilter.mount({ authFetch, esc?, redirectToLogin?, onApply, prefix? })
 * prefix 默认 "sm"，对应 DOM id 为 sm-cat-*；另挂载一页实例时用 prefix: "sf" → sf-cat-*。
 * esc 省略时使用 WbWebUtils.esc（页面上 wb-web-utils.js 须在 sm-category-filter 之前）。
 * 返回的 clear(silent?)：silent===true 时不触发 onApply（页面「重置」时清空 chips 用）。
 */
(function (global) {
  "use strict";

  /**
   * @param {{ authFetch: function, esc?: function, redirectToLogin?: function, onApply?: function, prefix?: string }} opts
   */
  function mount(opts) {
    var authFetch = opts.authFetch;
    var esc =
      opts.esc || (global.WbWebUtils && global.WbWebUtils.esc);
    var redirectToLogin = opts.redirectToLogin || function () {};
    var onApply = opts.onApply || function () {};
    var prefixToken =
      opts.prefix != null ? String(opts.prefix).replace(/[^a-zA-Z0-9_-]/g, "") : "";
    var prefix = prefixToken || "sm";
    function smCatId(suffix) {
      return prefix + "-cat-" + suffix;
    }
    function smCatById(suffix) {
      return document.getElementById(smCatId(suffix));
    }

    var smCat = {
      panelOpen: false,
      selected: new Map(),
      leftItems: [],
      trail: [],
      leavesCache: {},
      backdropEl: null,
      parentStateTimer: null,
      searchTimer: null,
    };

    function smCatLocalBranchesUrl(parentId) {
      var base = "/api/wb/subject-catalog/local-branches";
      if (parentId === undefined || parentId === null || parentId === "") return base;
      return base + "?parent_id=" + encodeURIComponent(String(parentId));
    }

    function smCatSelectedLeafIds() {
      return Array.from(smCat.selected.keys()).filter(function (id) {
        return id > 0;
      });
    }

    function smCatFetchLeavesUnder(parentId) {
      var k = String(parentId);
      if (smCat.leavesCache[k]) return Promise.resolve(smCat.leavesCache[k]);
      return authFetch(
        "/api/wb/subject-catalog/leaves-under?parent_id=" + encodeURIComponent(String(parentId)),
        {}
      )
        .then(function (r) {
          if (r.status === 401) {
            redirectToLogin();
            return Promise.reject(new Error("401"));
          }
          return r.json();
        })
        .then(function (d) {
          if (!d || !d.ok || !Array.isArray(d.leaf_ids)) return [];
          smCat.leavesCache[k] = d.leaf_ids;
          return d.leaf_ids;
        })
        .catch(function () {
          return [];
        });
    }

    function fireApply() {
      onApply();
    }

    function smCatRemoveChipKey(chipKey) {
      var toDel = [];
      smCat.selected.forEach(function (meta, lid) {
        if (meta && meta.chipKey === chipKey) toDel.push(lid);
      });
      toDel.forEach(function (lid) {
        smCat.selected.delete(lid);
      });
      smCatRenderChips();
      smCatScheduleRefreshParentCb();
      fireApply();
    }

    function smCatRenderChips() {
      var host = smCatById("chips");
      if (!host) return;
      var groups = {};
      smCat.selected.forEach(function (meta, lid) {
        var ck = (meta && meta.chipKey) || "l:" + lid;
        if (!groups[ck]) groups[ck] = { label: (meta && meta.label) || "类目 " + lid, lids: [] };
        groups[ck].lids.push(lid);
      });
      var keys = Object.keys(groups);
      if (!keys.length) {
        host.innerHTML = "";
        return;
      }
      var maxShow = 3;
      var parts = [];
      for (var i = 0; i < keys.length && i < maxShow; i++) {
        var g = groups[keys[i]];
        var ck = keys[i];
        parts.push(
          '<span class="sm-cat-chip" data-chip-key="' +
            esc(ck) +
            '"><span title="' +
            esc(g.label) +
            '">' +
            esc(g.label) +
            '</span><button type="button" aria-label="移除">&times;</button></span>'
        );
      }
      var rest = keys.length - maxShow;
      if (rest > 0) {
        parts.push('<span class="sm-cat-chip sm-cat-chip-more">+ ' + rest + "</span>");
      }
      host.innerHTML = parts.join("");
      host.querySelectorAll(".sm-cat-chip button").forEach(function (btn) {
        btn.addEventListener("click", function (ev) {
          ev.stopPropagation();
          var chip = btn.closest(".sm-cat-chip");
          var ck = chip && chip.getAttribute("data-chip-key");
          if (ck) smCatRemoveChipKey(ck);
        });
      });
    }

    function smCatTrailLabel() {
      return smCat.trail
        .map(function (t) {
          return t.name;
        })
        .join(" / ");
    }

    function smCatSetPanel(open) {
      smCat.panelOpen = !!open;
      var p = smCatById("panel");
      var t = smCatById("toggle");
      if (p) p.classList.toggle("d-none", !smCat.panelOpen);
      if (t) t.setAttribute("aria-expanded", smCat.panelOpen ? "true" : "false");
      if (smCat.panelOpen) {
        smCatEnsureSearchUi();
        if (!smCat.backdropEl) {
          smCat.backdropEl = document.createElement("div");
          smCat.backdropEl.className = "sm-cat-panel-backdrop";
          smCat.backdropEl.addEventListener("click", function () {
            smCatSetPanel(false);
          });
          document.body.appendChild(smCat.backdropEl);
        }
        smCat.backdropEl.style.display = "block";
        smCatUpdateBreadcrumb();
        if (!smCat.leftItems.length) smCatLoadParents();
      } else {
        if (smCat.backdropEl) smCat.backdropEl.style.display = "none";
      }
    }

    function smCatSearchUrl(q, limit) {
      return (
        "/api/wb/subject-catalog/search?q=" +
        encodeURIComponent(String(q || "")) +
        "&limit=" +
        encodeURIComponent(String(limit || 100))
      );
    }

    function smCatEnsureSearchUi() {
      var panel = smCatById("panel");
      if (!panel) return;
      if (panel.dataset.searchUi === "1") return;
      panel.dataset.searchUi = "1";

      var bc = smCatById("bc");
      var inner = panel.querySelector(".sm-cat-panel-inner");
      var host = document.createElement("div");
      host.className = "sm-cat-search";
      host.innerHTML =
        '<div class="sm-cat-search-row">' +
        '<input type="text" class="sm-cat-search-input" id="' +
        smCatId("search-input") +
        '" placeholder="搜索类目关键字（中文）" autocomplete="off" />' +
        '<button type="button" class="sm-cat-search-clear d-none" id="' +
        smCatId("search-clear") +
        '" aria-label="清空">×</button>' +
        "</div>" +
        '<div class="sm-cat-search-results d-none" id="' +
        smCatId("search-results") +
        '"></div>';
      if (bc && bc.parentNode) {
        bc.parentNode.insertBefore(host, bc.nextSibling);
      } else if (inner && inner.parentNode) {
        inner.parentNode.insertBefore(host, inner);
      } else {
        panel.appendChild(host);
      }

      var inp = smCatById("search-input");
      var clr = smCatById("search-clear");
      if (clr) {
        clr.addEventListener("click", function () {
          if (inp) inp.value = "";
          smCatRenderSearchState("");
        });
      }
      if (inp) {
        inp.addEventListener("input", function () {
          smCatRenderSearchState(inp.value);
        });
        inp.addEventListener("keydown", function (ev) {
          if (ev.key === "Escape") {
            ev.preventDefault();
            inp.value = "";
            smCatRenderSearchState("");
          }
        });
      }
    }

    function smCatRenderSearchState(qRaw) {
      var q = String(qRaw || "").trim();
      var results = smCatById("search-results");
      var panelEl = smCatById("panel");
      var inner = panelEl ? panelEl.querySelector(".sm-cat-panel-inner") : null;
      var clr = smCatById("search-clear");
      if (clr) clr.classList.toggle("d-none", !q);
      if (!results) return;
      if (!q) {
        results.classList.add("d-none");
        results.innerHTML = "";
        if (inner) inner.classList.remove("d-none");
        if (smCat.searchTimer) {
          clearTimeout(smCat.searchTimer);
          smCat.searchTimer = null;
        }
        return;
      }
      if (inner) inner.classList.add("d-none");
      results.classList.remove("d-none");
      results.innerHTML = '<div class="sm-cat-empty">搜索中…</div>';

      if (smCat.searchTimer) clearTimeout(smCat.searchTimer);
      smCat.searchTimer = setTimeout(function () {
        smCat.searchTimer = null;
        smCatFetchSearch(q);
      }, 220);
    }

    function smCatFetchSearch(q) {
      var results = smCatById("search-results");
      if (!results) return;
      authFetch(smCatSearchUrl(q, 120), {})
        .then(function (r) {
          if (r.status === 401) {
            redirectToLogin();
            return Promise.reject(new Error("401"));
          }
          return r.json();
        })
        .then(function (d) {
          if (!d || !d.ok || !Array.isArray(d.items)) {
            results.innerHTML =
              '<div class="sm-cat-empty">搜索失败：' + esc((d && d.error) || "") + "</div>";
            return;
          }
          smCatRenderSearchResults(d.items || []);
        })
        .catch(function (e) {
          if (e && e.message === "401") return;
          results.innerHTML = '<div class="sm-cat-empty">搜索失败：' + esc(e.message || String(e)) + "</div>";
        });
    }

    function smCatRenderSearchResults(items) {
      var results = smCatById("search-results");
      if (!results) return;
      if (!items.length) {
        results.innerHTML = '<div class="sm-cat-empty">无匹配类目</div>';
        return;
      }
      var parts = [];
      for (var i = 0; i < items.length; i++) {
        var it = items[i] || {};
        var id = parseInt(String(it.id), 10);
        if (isNaN(id) || id <= 0) continue;
        var name = String(it.name || it.name_zh || id).trim();
        var hasChildren = !!it.has_children;
        parts.push(
          '<button type="button" class="sm-cat-search-item" data-id="' +
            esc(String(id)) +
            '" data-has-children="' +
            (hasChildren ? "1" : "0") +
            '">' +
            '<span class="sm-cat-search-name">' +
            esc(name) +
            "</span>" +
            '<span class="sm-cat-search-meta">' +
            (hasChildren ? "（文件夹）" : "") +
            " id=" +
            esc(String(id)) +
            "</span>" +
            "</button>"
        );
      }
      results.innerHTML = parts.join("");
      results.querySelectorAll("button.sm-cat-search-item").forEach(function (btn) {
        btn.addEventListener("click", function () {
          var id = parseInt(btn.getAttribute("data-id"), 10);
          if (isNaN(id) || id <= 0) return;
          var hasChildren = btn.getAttribute("data-has-children") === "1";
          var name = (btn.querySelector(".sm-cat-search-name") || {}).textContent || String(id);
          if (hasChildren) {
            smCatToggleParentAll({ id: id, name: name }, true);
          } else {
            smCat.selected.set(id, { chipKey: "l:" + id, label: name });
            smCatRenderChips();
            smCatScheduleRefreshParentCb();
            fireApply();
          }
        });
      });
    }

    function smCatUpdateBreadcrumb() {
      var el = smCatById("bc");
      if (!el) return;
      if (!smCat.trail.length) {
        el.innerHTML = "";
        el.classList.add("d-none");
        return;
      }
      el.classList.remove("d-none");
      var html = [];
      for (var i = 0; i < smCat.trail.length; i++) {
        if (i) html.push(' <span class="text-muted">›</span> ');
        (function (idx) {
          var btn =
            '<button type="button" data-bc-idx="' +
            idx +
            '">' +
            esc(smCat.trail[idx].name) +
            "</button>";
          html.push(btn);
        })(i);
      }
      el.innerHTML = html.join("");
      el.querySelectorAll("button[data-bc-idx]").forEach(function (b) {
        b.addEventListener("click", function () {
          var idx = parseInt(b.getAttribute("data-bc-idx"), 10);
          if (isNaN(idx)) return;
          smCat.trail = smCat.trail.slice(0, idx + 1);
          var last = smCat.trail[smCat.trail.length - 1];
          smCatLoadChildren(last.id);
          smCatUpdateBreadcrumb();
        });
      });
    }

    function smCatLoadParents() {
      authFetch(smCatLocalBranchesUrl(null), {})
        .then(function (r) {
          if (r.status === 401) {
            redirectToLogin();
            return Promise.reject(new Error("401"));
          }
          return r.json();
        })
        .then(function (d) {
          if (!d || !d.ok || !Array.isArray(d.items)) {
            smCat.leftItems = [];
            smCatRenderLeft("类目加载失败：" + ((d && d.error) || ""));
            smCatUpdateBreadcrumb();
            return;
          }
          smCat.leftItems = d.items;
          smCatRenderLeft("");
          smCatScheduleRefreshParentCb();
          smCatUpdateBreadcrumb();
        })
        .catch(function (e) {
          if (e && e.message === "401") return;
          smCat.leftItems = [];
          smCatRenderLeft(e.message || String(e));
          smCatUpdateBreadcrumb();
        });
    }

    function smCatRenderLeft(errMsg) {
      var col = smCatById("left");
      if (!col) return;
      if (errMsg) {
        col.innerHTML = '<div class="sm-cat-empty">' + esc(errMsg) + "</div>";
        return;
      }
      col.innerHTML = "";
      smCat.leftItems.forEach(function (it) {
        var row = document.createElement("div");
        row.className = "sm-cat-row";
        row.setAttribute("data-left-id", String(it.id));
        var hit = document.createElement("div");
        hit.className = "sm-cat-left-hit";
        hit.setAttribute("role", "button");
        hit.tabIndex = 0;
        hit.setAttribute(
          "aria-label",
          "展开并全选或取消「" + (it.name || String(it.id)) + "」下全部子类目"
        );
        var cb = document.createElement("input");
        cb.type = "checkbox";
        cb.className = "form-check-input sm-cat-cb sm-cat-left-cb";
        cb.setAttribute("data-parent-id", String(it.id));
        cb.tabIndex = -1;
        var lab = document.createElement("span");
        lab.className = "sm-cat-row-label";
        lab.textContent = it.name || String(it.id);
        hit.appendChild(cb);
        hit.appendChild(lab);
        if (it.has_children) {
          var chev = document.createElement("span");
          chev.className = "sm-cat-chev sm-cat-chev-inline";
          chev.textContent = "›";
          chev.setAttribute("aria-hidden", "true");
          hit.appendChild(chev);
        }
        row.appendChild(hit);
        function smCatActivateLeftRow() {
          col.querySelectorAll(".sm-cat-row").forEach(function (r2) {
            r2.classList.remove("active");
          });
          row.classList.add("active");
          smCat.trail = [{ id: it.id, name: it.name || String(it.id) }];
          smCatUpdateBreadcrumb();
          smCatLoadChildren(it.id);
        }
        function onLeftRowHit(ev) {
          ev.preventDefault();
          ev.stopPropagation();
          smCatActivateLeftRow();
          smCatToggleLeftRow(it);
        }
        hit.addEventListener("click", onLeftRowHit);
        hit.addEventListener("keydown", function (ev) {
          if (ev.key === " " || ev.key === "Enter") {
            ev.preventDefault();
            smCatActivateLeftRow();
            smCatToggleLeftRow(it);
          }
        });
        col.appendChild(row);
      });
    }

    function smCatToggleLeftRow(it) {
      var pid = it.id;
      var chipKey = "p:" + pid;
      smCatFetchLeavesUnder(pid).then(function (leaves) {
        var allOn =
          leaves.length > 0 &&
          leaves.every(function (lid) {
            var m = smCat.selected.get(lid);
            return m && m.chipKey === chipKey;
          });
        smCatToggleParentAll(it, !allOn);
      });
    }

    function smCatToggleParentAll(it, checked) {
      var pid = it.id;
      smCatFetchLeavesUnder(pid).then(function (leaves) {
        var chipKey = "p:" + pid;
        var label = (it.name || String(pid)) + "（含 " + leaves.length + " 个叶子类目）";
        if (checked) {
          leaves.forEach(function (lid) {
            smCat.selected.set(lid, { chipKey: chipKey, label: label });
          });
        } else {
          leaves.forEach(function (lid) {
            var m = smCat.selected.get(lid);
            if (m && m.chipKey === chipKey) smCat.selected.delete(lid);
          });
        }
        smCatRenderChips();
        smCatScheduleRefreshParentCb();
        fireApply();
      });
    }

    function smCatScheduleRefreshParentCb() {
      if (smCat.parentStateTimer) clearTimeout(smCat.parentStateTimer);
      smCat.parentStateTimer = setTimeout(function () {
        smCat.parentStateTimer = null;
        smCatRefreshParentCheckboxes();
      }, 120);
    }

    function smCatRefreshParentCheckboxes() {
      if (!smCat.leftItems.length) return;
      var promises = smCat.leftItems.map(function (it) {
        return smCatFetchLeavesUnder(it.id).then(function (leaves) {
          return { id: it.id, leaves: leaves };
        });
      });
      Promise.all(promises).then(function (rows) {
        var leftCol = smCatById("left");
        rows.forEach(function (r) {
          var cb = leftCol
            ? leftCol.querySelector('.sm-cat-left-cb[data-parent-id="' + r.id + '"]')
            : null;
          if (!cb || !r.leaves.length) {
            if (cb) {
              cb.checked = false;
              cb.indeterminate = false;
            }
            return;
          }
          var n = 0;
          r.leaves.forEach(function (lid) {
            if (smCat.selected.has(lid)) n++;
          });
          cb.checked = n === r.leaves.length;
          cb.indeterminate = n > 0 && n < r.leaves.length;
        });
      });
    }

    function smCatLoadChildren(viewParentId) {
      var right = smCatById("right");
      if (!right) return;
      right.innerHTML = '<div class="sm-cat-empty">加载中…</div>';
      authFetch(smCatLocalBranchesUrl(viewParentId), {})
        .then(function (r) {
          if (r.status === 401) {
            redirectToLogin();
            return Promise.reject(new Error("401"));
          }
          return r.json();
        })
        .then(function (d) {
          if (!d || !d.ok || !Array.isArray(d.items)) {
            right.innerHTML =
              '<div class="sm-cat-empty">' + esc((d && d.error) || "加载失败") + "</div>";
            return;
          }
          smCatRenderRight(d.items, viewParentId);
        })
        .catch(function (e) {
          if (e && e.message === "401") return;
          right.innerHTML = '<div class="sm-cat-empty">' + esc(e.message) + "</div>";
        });
    }

    function smCatUpdateFolderRowCb(cb, leaves, chipKey) {
      if (!cb || !leaves || !leaves.length) {
        if (cb) {
          cb.checked = false;
          cb.indeterminate = false;
        }
        return;
      }
      var n = 0;
      leaves.forEach(function (lid) {
        var m = smCat.selected.get(lid);
        if (m && m.chipKey === chipKey) n++;
      });
      cb.checked = n === leaves.length;
      cb.indeterminate = n > 0 && n < leaves.length;
    }

    function smCatRenderRight(items, viewParentId) {
      var right = smCatById("right");
      if (!right) return;
      right.innerHTML = "";
      if (!items.length) {
        right.innerHTML = '<div class="sm-cat-empty">无下级类目</div>';
        return;
      }
      var trailBase = smCatTrailLabel();
      items.forEach(function (it) {
        var row = document.createElement("div");
        row.className = "sm-cat-row";
        var cb = document.createElement("input");
        cb.type = "checkbox";
        cb.className = "form-check-input sm-cat-cb sm-cat-right-cb";
        cb.setAttribute("data-node-id", String(it.id));
        cb.setAttribute("data-has-children", it.has_children ? "1" : "0");
        var lab = document.createElement("span");
        lab.className = "sm-cat-row-label";
        lab.textContent = it.name || String(it.id);
        row.appendChild(cb);
        row.appendChild(lab);
        if (it.has_children) {
          var chev = document.createElement("span");
          chev.className = "sm-cat-chev";
          chev.textContent = "›";
          row.appendChild(chev);
        }

        function syncRightCb() {
          if (it.has_children) return;
          cb.checked = smCat.selected.has(it.id);
        }
        syncRightCb();

        cb.addEventListener("click", function (ev) {
          ev.stopPropagation();
        });
        cb.addEventListener("change", function () {
          if (it.has_children) {
            smCatFetchLeavesUnder(it.id).then(function (leaves) {
              var chipKey = "p:" + it.id;
              var label =
                (trailBase ? trailBase + " / " : "") +
                (it.name || String(it.id)) +
                "（含 " +
                leaves.length +
                " 个叶子）";
              if (cb.checked) {
                leaves.forEach(function (lid) {
                  smCat.selected.set(lid, { chipKey: chipKey, label: label });
                });
              } else {
                leaves.forEach(function (lid) {
                  var m = smCat.selected.get(lid);
                  if (m && m.chipKey === chipKey) smCat.selected.delete(lid);
                });
              }
              smCatUpdateFolderRowCb(cb, leaves, chipKey);
              smCatRenderChips();
              smCatScheduleRefreshParentCb();
              fireApply();
            });
            return;
          }
          var chipKey = "l:" + it.id;
          var pathLabel =
            (trailBase ? trailBase + " / " : "") + (it.name || String(it.id));
          if (cb.checked) {
            smCat.selected.set(it.id, { chipKey: chipKey, label: pathLabel });
          } else {
            smCat.selected.delete(it.id);
          }
          smCatRenderChips();
          smCatScheduleRefreshParentCb();
          fireApply();
        });

        row.addEventListener("click", function (ev) {
          if (ev.target === cb) return;
          if (!it.has_children) return;
          smCat.trail.push({ id: it.id, name: it.name || String(it.id) });
          smCatUpdateBreadcrumb();
          smCatLoadChildren(it.id);
        });
        right.appendChild(row);
        if (it.has_children) {
          smCatFetchLeavesUnder(it.id).then(function (leaves) {
            smCatUpdateFolderRowCb(cb, leaves, "p:" + it.id);
          });
        }
      });
    }

    /** @param {boolean} [silent] 为 true 时不触发 onApply（如页面「重置」时仅清空 UI） */
    function smCatClearAll(silent) {
      smCat.selected.clear();
      smCat.leavesCache = {};
      smCatRenderChips();
      var panelEl = smCatById("panel");
      if (panelEl) {
        panelEl.querySelectorAll(".sm-cat-left-cb").forEach(function (cb) {
          cb.checked = false;
          cb.indeterminate = false;
        });
        panelEl.querySelectorAll(".sm-cat-right-cb").forEach(function (cb) {
          cb.checked = false;
        });
      }
      if (!silent) fireApply();
    }

    function smCatBind() {
      var toggle = smCatById("toggle");
      var clear = smCatById("clear");
      if (toggle && !toggle._smCat) {
        toggle._smCat = true;
        toggle.addEventListener("click", function (ev) {
          ev.stopPropagation();
          smCatSetPanel(!smCat.panelOpen);
        });
      }
      if (clear && !clear._smCat) {
        clear._smCat = true;
        clear.addEventListener("click", function () {
          smCatClearAll();
        });
      }
      var wrap = smCatById("filter-wrap");
      if (wrap && !wrap._smCatStop) {
        wrap._smCatStop = true;
        wrap.addEventListener("click", function (ev) {
          ev.stopPropagation();
        });
      }
    }

    function appendSubjectIdsToUrl(url) {
      var ids = smCatSelectedLeafIds();
      if (!ids.length) return url;
      var chunk = 100;
      for (var ci = 0; ci < ids.length; ci += chunk) {
        url += "&subject_ids=" + ids.slice(ci, ci + chunk).map(String).join(",");
      }
      return url;
    }

    return {
      appendSubjectIdsToUrl: appendSubjectIdsToUrl,
      getSelectedLeafIds: smCatSelectedLeafIds,
      bind: function () {
        smCatBind();
        smCatRenderChips();
      },
      clear: smCatClearAll,
    };
  }

  global.WbSmCategoryFilter = { mount: mount };
})(typeof window !== "undefined" ? window : this);
