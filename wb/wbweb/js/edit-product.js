/**
 * 编辑页：GET /api/collected-product?nm_id= ；保存 POST /api/collected-product/save
 * 结构对齐参考页 dimension-box / price-field-list / product-photo-list
 */
(function () {
  "use strict";

  /** 1 CNY 折合多少 RUB（与 GET collected-product 的 cny_rub_rate / 服务端 get_cny_rub_rate 一致） */
  var cnyRubRate = 11.5;

  var nmId = 0;
  /** 从「已发布」列表进入：先拉卖家卡覆盖表单，保存后仅走 content/v2/cards/update（无 upload 兜底） */
  var publishedWbMode = false;
  var publishedSellerSid = "";
  var publishedSellerNmId = 0;
  /** 卖家仓库下拉是否已从 /api/user/shops/warehouses 加载完（避免保存时用空值误清库） */
  var warehouseSelectReady = false;
  /** 最近一次 applyItem 的商品行，用于侧栏店铺/仓库变更时刷新下拉 */
  var lastEditProductItem = null;

  function globalEditSellerSid() {
    return typeof WbGlobalShop !== "undefined" ? String(WbGlobalShop.getSellerSid() || "").trim() : "";
  }

  function globalEditWarehouseId() {
    return typeof WbGlobalWarehouse !== "undefined"
      ? String(WbGlobalWarehouse.getWarehouseId() || "").trim()
      : "";
  }

  function globalEditWarehouseName() {
    return typeof WbGlobalWarehouse !== "undefined"
      ? String(WbGlobalWarehouse.getWarehouseName() || "").trim()
      : "";
  }
  var sizesOrig = [];
  /** 当前商品 card.json，用于判断是否有 WB 尺码表（无表则仅展示价格行） */
  var cardJsonForSizesUi = null;
  /** GET collected-product 返回：尺码 JSON 键名 → 中文标签（与 charcs 同库缓存） */
  var sizeAttrDisplayNames = {};
  var imagesList = [];
  /** 商品视频：card 解析出的候选链接 */
  var lastVideoCardUrls = [];
  /** 本地上传成功后服务端返回的文件名 + MIME */
  var wbVideoLocalMeta = { name: "", mime: "" };
  var wbVideoBlobUrl = null;
  /** 当前选中的 WB 类目（保存时写入库） */
  var currentSubjectId = null;
  var currentSubjectParentId = null;
  var currentEntity = "";

  /** 两栏类目：左父 → 右子；trail 为从根到当前「右栏列表」的父节点链 */
  var catState = {
    trail: [],
    viewParentId: null,
    leftSelectedId: null,
    parentItems: [],
  };
  /** panel：两栏；fallback：WB 接口多级下拉挂在 wb-cat-fallback-inner */
  var wbCatCascadeMode = "panel";
  /** 切换类目后重拉 subject-charcs 时用于标签展示 */
  var lastCharcDisplayNames = {};
  var lastCatalogOptionDisplayNames = {};

  function redirectLogin() {
    if (typeof WbSession !== "undefined") WbSession.clear();
    location.href =
      "login.html?next=" + encodeURIComponent("edit-product.html" + location.search);
  }

  function qs(name) {
    var m = new RegExp("[?&]" + name + "=([^&]*)").exec(location.search);
    return m ? decodeURIComponent(m[1].replace(/\+/g, " ")) : "";
  }

  function showAlert(kind, msg) {
    var el = document.getElementById("wb-edit-alert");
    if (!el) return;
    el.className = "alert alert-" + (kind === "error" ? "danger" : "success");
    el.textContent = msg;
    el.classList.remove("d-none");
  }

  function authFetch(url, opt) {
    return fetch(
      url,
      typeof WbSession !== "undefined" ? WbSession.withAuth(opt || {}) : opt || {}
    );
  }

  /** 与采集列表发布一致：超时后由服务端标为发布失败（原因：超时失败） */
  var EDIT_PUBLISH_TIMEOUT_MS = 15 * 60 * 1000;

  function numOrNull(el) {
    if (!el) return null;
    var s = String(el.value || "").trim();
    if (s === "") return null;
    var n = parseFloat(s);
    return isNaN(n) ? null : n;
  }

  /** 长宽高（cm）→ 体积 cm³；缺项或非正时 null（与 WB 侧由尺寸推导一致，不再单独填体积） */
  function volumeCm3FromDimInputs() {
    var L = numOrNull(document.getElementById("wb-field-dim-length"));
    var W = numOrNull(document.getElementById("wb-field-dim-width"));
    var H = numOrNull(document.getElementById("wb-field-dim-height"));
    if (L == null || W == null || H == null || L <= 0 || W <= 0 || H <= 0) return null;
    return Math.round(L * W * H);
  }

  function blankOrNonPositiveDim(el) {
    if (!el) return true;
    var s = String(el.value || "").trim();
    if (s === "") return true;
    var n = Number(s);
    return !isFinite(n) || n <= 0;
  }

  /** 长/宽/高/重量 任一项未填或≤0 时触发 DeepSeek（自动或手动），只补空缺项 */
  function isAnyPackageDimMissing() {
    return (
      blankOrNonPositiveDim(document.getElementById("wb-field-dim-length")) ||
      blankOrNonPositiveDim(document.getElementById("wb-field-dim-width")) ||
      blankOrNonPositiveDim(document.getElementById("wb-field-dim-height")) ||
      blankOrNonPositiveDim(document.getElementById("wb-field-weight"))
    );
  }

  /**
   * @param {object} data API 返回
   * @param {{ onlyFillEmpty?: boolean }} options 默认 true：已有有效值不覆盖
   */
  function applyPackageDimsFromEstimateData(data, options) {
    options = options || {};
    var onlyFillEmpty = options.onlyFillEmpty !== false;
    if (!data || !data.ok) return;
    var dl = document.getElementById("wb-field-dim-length");
    var dw = document.getElementById("wb-field-dim-width");
    var dh = document.getElementById("wb-field-dim-height");
    var wt = document.getElementById("wb-field-weight");
    function shouldFill(el) {
      if (!onlyFillEmpty) return true;
      return blankOrNonPositiveDim(el);
    }
    if (dl != null && data.dim_length != null && shouldFill(dl)) dl.value = String(data.dim_length);
    if (dw != null && data.dim_width != null && shouldFill(dw)) dw.value = String(data.dim_width);
    if (dh != null && data.dim_height != null && shouldFill(dh)) dh.value = String(data.dim_height);
    if (wt != null && data.weight != null && shouldFill(wt)) wt.value = String(data.weight);
  }

  /**
   * @param {string} title
   * @param {{ fromAuto?: boolean }} options fromAuto 时失败也会提示（含前缀）
   */
  function fetchAndApplyPackageDims(title, options) {
    options = options || {};
    var fromAuto = !!options.fromAuto;
    var btn = document.getElementById("wb-btn-estimate-package-dims");
    var prevText = btn ? btn.textContent : "";
    if (btn) {
      btn.disabled = true;
      btn.textContent = fromAuto ? "自动估算中…" : "估算中…";
    }
    return authFetch("/api/wb/estimate-package-dims", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ title: title }),
    })
      .then(function (r) {
        if (r.status === 401) {
          redirectLogin();
          return Promise.reject(new Error("401"));
        }
        return r.json();
      })
      .then(function (data) {
        if (!data || !data.ok) {
          var err = (data && data.error) || "估算失败";
          showAlert("error", fromAuto ? "自动估算包装：" + err : err);
          return;
        }
        applyPackageDimsFromEstimateData(data, { onlyFillEmpty: true });
        var msg = fromAuto
          ? "已根据标题自动补全空缺的包装尺寸/重量（请核对后再保存）"
          : "已补全空缺的包装尺寸/重量（请核对后再保存）";
        if (data.note) msg += "：" + data.note;
        showAlert("ok", msg);
      })
      .catch(function (e) {
        if (e && e.message === "401") return;
        showAlert("error", fromAuto ? "自动估算包装：" + (e.message || String(e)) : e.message || String(e));
      })
      .then(function () {
        if (btn) {
          btn.disabled = false;
          btn.textContent = prevText;
        }
      });
  }

  /** 按 charcs 模板生成动态表单，用 options/groupedOptions 填入 */
  function normalizeCharcsSchema(v) {
    var schema = v;
    if (typeof schema === "string" && schema.trim()) {
      try {
        schema = JSON.parse(schema);
      } catch (e) {
        return [];
      }
    }
    var unwrapKeys = ["data", "characteristics", "charcs", "items", "result", "object"];
    var depth = 0;
    while (schema && typeof schema === "object" && !Array.isArray(schema) && depth < 10) {
      depth++;
      var next = null;
      for (var u = 0; u < unwrapKeys.length; u++) {
        var k = unwrapKeys[u];
        var inner = schema[k];
        if (Array.isArray(inner)) {
          next = inner;
          break;
        }
        if (inner && typeof inner === "object" && !Array.isArray(inner)) {
          for (var u2 = 0; u2 < unwrapKeys.length; u2++) {
            var inner2 = inner[unwrapKeys[u2]];
            if (Array.isArray(inner2)) {
              next = inner2;
              break;
            }
          }
          if (next) break;
        }
      }
      if (!next) break;
      schema = next;
    }
    if (!Array.isArray(schema)) return [];
    return schema.filter(function (it) {
      return it && typeof it === "object";
    });
  }

  function schemaItemName(it) {
    return String(
      it.name ||
        it.charcName ||
        it.charc_name ||
        it.title ||
        it.subjectName ||
        ""
    ).trim();
  }

  /** 与发布端 _schema_charc_id 一致；模板项稳定键，用于与 catalog JSON 对齐（不依赖界面语言）。 */
  function schemaItemCharcId(it) {
    if (!it || typeof it !== "object") return null;
    var keys = ["charcID", "charcId", "charc_id", "id", "ID"];
    for (var i = 0; i < keys.length; i++) {
      var v = it[keys[i]];
      if (v == null || v === "") continue;
      var n = Number(v);
      if (!isNaN(n) && n > 0) return n;
    }
    return null;
  }

  function schemaItemRequired(it) {
    return !!(it.required || it.isRequired || it.isMandatory);
  }

  /** charcs 字典项：提交用 value，展示用 label（如俄文 id + 中文名） */
  function schemaItemOptionRows(it) {
    var opts = it.dictionary || it.values || it.variants || it.options;
    if (opts && typeof opts === "object" && !Array.isArray(opts)) {
      opts = Object.keys(opts).map(function (k) {
        var v = opts[k];
        if (v != null && typeof v === "object")
          return v;
        return { value: String(k), label: String(v != null ? v : k) };
      });
    }
    if (!Array.isArray(opts)) return [];
    var seen = {};
    var out = [];
    opts.forEach(function (x) {
      var row = null;
      if (typeof x === "string") {
        var s = String(x).trim();
        if (s) row = { value: s, label: s };
      } else if (x && typeof x === "object") {
        var val =
          x.value != null && String(x.value).trim() !== ""
            ? String(x.value).trim()
            : "";
        var lab =
          x.name != null && String(x.name).trim() !== ""
            ? String(x.name).trim()
            : x.title != null && String(x.title).trim() !== ""
              ? String(x.title).trim()
              : "";
        if (!val && lab) val = lab;
        if (!val) return;
        if (!lab) lab = val;
        row = { value: val, label: lab };
        var an = x.altNames;
        if (Array.isArray(an) && an.length) {
          row.altNames = an
            .map(function (a) {
              return String(a).trim();
            })
            .filter(Boolean);
        }
      } else {
        var t = String(x || "").trim();
        if (t) row = { value: t, label: t };
      }
      if (!row || seen[row.value]) return;
      seen[row.value] = true;
      out.push(row);
    });
    return out;
  }

  var WB_DIRECTORY_KINDS = {
    colors: 1,
    countries: 1,
    kinds: 1,
    seasons: 1,
    vat: 1,
    collections: 1,
    video: 1,
  };

  function normalizeDirectoryKind(s) {
    var k = String(s || "")
      .trim()
      .toLowerCase()
      .replace(/-/g, "");
    return WB_DIRECTORY_KINDS[k] ? k : "";
  }

  /** WB charcs 常不内嵌字典，用属性名/类型推断 directory 接口 kind（如 colors） */
  function inferDirectoryKindFromNameOnly(nm) {
    var s = String(nm || "").trim();
    var low = s.toLowerCase();
    if (s === "Цвет" || low === "цвет") return "colors";
    if (/страна.*производства/i.test(s)) return "countries";
    if (s === "Пол") return "kinds";
    if (s === "Сезон") return "seasons";
    if (s === "Ставка НДС" || /^ндс$/i.test(low)) return "vat";
    return "";
  }

  /** ruNameHint：locale=zh 时 name 多为中文，用俄文名推断 colors 等 directory（与 JSON 原文一致）。 */
  function inferDirectoryKindFromCharc(it, ruNameHint) {
    if (!it || typeof it !== "object") return "";
    var dk = normalizeDirectoryKind(
      it.dictionaryType || it.directoryType || it.directory || ""
    );
    if (dk) return dk;
    var nm =
      ruNameHint != null && String(ruNameHint).trim() !== ""
        ? String(ruNameHint).trim()
        : schemaItemName(it);
    return inferDirectoryKindFromNameOnly(nm);
  }

  /**
   * 可搜索下拉 + 标签（多选）或单选；提交值在 .wb-charc-combo-hidden（多选为 JSON 数组字符串）。
   * catalogMode：用于「商品属性」行，不带 wb-charc-field。
   * directoryKind：非空时从 GET /api/wb/content/directory?type= 懒加载（WB 颜色等与 charcs 分离）。
   */
  function mountCharcSearchCombo(
    parent,
    name,
    rowsIn,
    multi,
    initVal,
    catalogMode,
    directoryKind,
    charcIdOpt
  ) {
    catalogMode = !!catalogMode;
    var dirKind = normalizeDirectoryKind(directoryKind || "");
    var rows = rowsIn && rowsIn.length ? rowsIn.slice() : [];
    var directoryLoaded = !dirKind || rows.length > 0;
    var directoryLoading = false;
    var selected = [];

    function rowByValue(v) {
      var vs = String(v || "").trim();
      if (!vs) return null;
      for (var i = 0; i < rows.length; i++) {
        if (rows[i].value === vs) return rows[i];
      }
      return { value: vs, label: vs };
    }

    if (multi) {
      if (Array.isArray(initVal)) {
        initVal.forEach(function (v) {
          var r = rowByValue(v);
          if (r) selected.push(r);
        });
      } else if (initVal) {
        String(initVal)
          .split(/[,，;；]/)
          .forEach(function (p) {
            var r = rowByValue(p.trim());
            if (r) selected.push(r);
          });
      }
    } else {
      var one = Array.isArray(initVal) ? initVal[0] : initVal;
      var r0 = rowByValue(one);
      if (r0) selected = [r0];
    }

    var wrap = document.createElement("div");
    wrap.className = catalogMode
      ? "wb-charc-combo wb-catalog-kv-combo"
      : "wb-charc-combo wb-charc-field";
    wrap.setAttribute("data-charc-name", name);
    wrap.setAttribute("data-charc-multi", multi ? "1" : "0");
    if (charcIdOpt != null && charcIdOpt !== "" && !isNaN(Number(charcIdOpt))) {
      wrap.setAttribute("data-charc-id", String(Number(charcIdOpt)));
    }
    if (catalogMode) wrap.setAttribute("data-catalog-combo", "1");

    var hidden = document.createElement("input");
    hidden.type = "hidden";
    hidden.className = "wb-charc-combo-hidden";

    var inner = document.createElement("div");
    inner.className = "wb-charc-combo-inner";

    var tagsArea = document.createElement("div");
    tagsArea.className = "wb-charc-combo-tags";

    var search = document.createElement("input");
    search.type = "text";
    search.className = "wb-charc-combo-search";
    search.setAttribute("autocomplete", "off");
    search.placeholder = multi ? "输入筛选，点击添加…" : "点击或输入筛选…";

    var dropdown = document.createElement("div");
    dropdown.className = "wb-charc-combo-dropdown";
    dropdown.setAttribute("role", "listbox");

    var docClose = null;

    function closeDropdown() {
      dropdown.classList.remove("wb-open");
      if (docClose) {
        document.removeEventListener("mousedown", docClose, true);
        docClose = null;
      }
    }

    function attachDocClose() {
      if (docClose) return;
      docClose = function (ev) {
        if (!wrap.contains(ev.target)) closeDropdown();
      };
      document.addEventListener("mousedown", docClose, true);
    }

    function normCmp(a, b) {
      return (
        String(a || "")
          .trim()
          .toLowerCase() ===
        String(b || "")
          .trim()
          .toLowerCase()
      );
    }

    function rowMatchesSelection(row, s) {
      var v = String(s.value || "").trim();
      var lb = String(s.label || "").trim();
      if (normCmp(row.value, v) || normCmp(row.value, lb)) return true;
      if (normCmp(row.label, v) || normCmp(row.label, lb)) return true;
      var alts = row.altNames;
      if (Array.isArray(alts)) {
        for (var j = 0; j < alts.length; j++) {
          if (normCmp(alts[j], v) || normCmp(alts[j], lb)) return true;
        }
      }
      return false;
    }

    /** 用字典行把已选俄文等映射为当前 locale 的 label，并尽量规范为官方 value */
    function reconcileSelectedLabelsFromRows() {
      if (!rows.length) return;
      selected = selected.map(function (s) {
        for (var i = 0; i < rows.length; i++) {
          if (!rowMatchesSelection(rows[i], s)) continue;
          return { value: rows[i].value, label: rows[i].label };
        }
        return s;
      });
    }

    function applyDirectoryItems(items) {
      rows = (items || [])
        .map(function (x) {
          if (!x || typeof x !== "object") return null;
          var v = x.value != null ? String(x.value).trim() : "";
          var l = x.label != null ? String(x.label).trim() : v;
          if (!v) return null;
          var o = { value: v, label: l || v };
          var alts = x.altNames;
          if (Array.isArray(alts) && alts.length) {
            o.altNames = alts
              .map(function (a) {
                return String(a).trim();
              })
              .filter(Boolean);
          }
          return o;
        })
        .filter(Boolean);
    }

    function openDropdown() {
      if (directoryLoaded) {
        dropdown.classList.add("wb-open");
        attachDocClose();
        renderDropdown();
        return;
      }
      if (directoryLoading) {
        dropdown.classList.add("wb-open");
        attachDocClose();
        return;
      }
      directoryLoading = true;
      dropdown.classList.add("wb-open");
      attachDocClose();
      dropdown.innerHTML = "";
      var lo = document.createElement("div");
      lo.className = "wb-charc-combo-empty text-muted small px-2 py-2";
      lo.textContent = "正在加载选项…";
      dropdown.appendChild(lo);

      authFetch("/api/wb/content/directory?type=" + encodeURIComponent(dirKind))
        .then(function (r) {
          return r.json();
        })
        .then(function (d) {
          directoryLoading = false;
          directoryLoaded = true;
          if (d && d.ok && Array.isArray(d.items)) applyDirectoryItems(d.items);
          reconcileSelectedLabelsFromRows();
          renderTags();
          syncHidden();
          renderDropdown();
        })
        .catch(function () {
          directoryLoading = false;
          directoryLoaded = true;
          rows = [];
          renderDropdown();
        });
    }

    function syncHidden() {
      if (multi) {
        hidden.value = JSON.stringify(selected.map(function (s) {
          return s.value;
        }));
      } else {
        hidden.value = selected.length ? selected[0].value : "";
      }
    }

    function isSelectedValue(v) {
      for (var i = 0; i < selected.length; i++) {
        if (selected[i].value === v) return true;
      }
      return false;
    }

    function renderTags() {
      tagsArea.innerHTML = "";
      selected.forEach(function (s, idx) {
        var tag = document.createElement("span");
        tag.className = "wb-charc-combo-tag";
        tag.appendChild(document.createTextNode(s.label));
        var rm = document.createElement("button");
        rm.type = "button";
        rm.className = "wb-charc-combo-tag-remove";
        rm.setAttribute("aria-label", "移除");
        rm.innerHTML = "&times;";
        rm.addEventListener("click", function (e) {
          e.preventDefault();
          e.stopPropagation();
          selected = selected.filter(function (_, j) {
            return j !== idx;
          });
          renderTags();
          syncHidden();
          renderDropdown();
        });
        tag.appendChild(rm);
        tagsArea.appendChild(tag);
      });
    }

    function renderDropdown() {
      var q = String(search.value || "").trim().toLowerCase();
      dropdown.innerHTML = "";
      var n = 0;
      for (var i = 0; i < rows.length; i++) {
        var row = rows[i];
        var hit =
          !q ||
          row.label.toLowerCase().indexOf(q) >= 0 ||
          row.value.toLowerCase().indexOf(q) >= 0;
        if (!hit) continue;
        n++;
        var btn = document.createElement("button");
        btn.type = "button";
        btn.className = "wb-charc-combo-item";
        if (isSelectedValue(row.value)) btn.classList.add("wb-selected");
        btn.textContent = row.label;
        (function (r) {
          btn.addEventListener("click", function (e) {
            e.preventDefault();
            e.stopPropagation();
            if (multi) {
              if (isSelectedValue(r.value)) {
                selected = selected.filter(function (x) {
                  return x.value !== r.value;
                });
              } else {
                selected.push({ value: r.value, label: r.label });
              }
            } else {
              selected = [{ value: r.value, label: r.label }];
              search.value = "";
              closeDropdown();
            }
            renderTags();
            syncHidden();
            renderDropdown();
          });
        })(row);
        dropdown.appendChild(btn);
      }
      if (!n) {
        var empty = document.createElement("div");
        empty.className = "wb-charc-combo-empty text-muted small px-2 py-2";
        empty.textContent = directoryLoaded ? "无匹配项" : "正在加载选项…";
        dropdown.appendChild(empty);
      }
    }

    search.addEventListener("focus", function () {
      openDropdown();
    });
    search.addEventListener("input", function () {
      if (!dropdown.classList.contains("wb-open")) openDropdown();
      else renderDropdown();
    });
    search.addEventListener("keydown", function (e) {
      if (e.key === "Escape") {
        closeDropdown();
        search.blur();
      }
    });

    wrap.addEventListener("click", function (e) {
      var t = e.target;
      if (!wrap.contains(t)) return;
      if (t.classList && t.classList.contains("wb-charc-combo-tag-remove")) return;
      if (t === search) return;
      search.focus();
      openDropdown();
    });

    inner.appendChild(tagsArea);
    inner.appendChild(search);
    wrap.appendChild(inner);
    wrap.appendChild(dropdown);
    wrap.appendChild(hidden);

    reconcileSelectedLabelsFromRows();
    renderTags();
    syncHidden();
    parent.appendChild(wrap);
  }

  function schemaItemMulti(it) {
    return !!(
      it.multiselect ||
      it.multiSelect ||
      it.isMultiple ||
      (it.maxCount != null && it.maxCount !== 0 && it.maxCount !== 1)
    );
  }

  function schemaItemNumeric(it) {
    var t = String(it.type || it.valueType || it.charcType || "").toLowerCase();
    if (/number|int|float|decimal/.test(t)) return true;
    return !!(it.isNumber || it.numeric);
  }

  /** 俄文属性名 -> { rows, multi, directoryKind }，供「商品属性」表格渲染下拉 */
  function charcsDictionaryMap(schemaList) {
    var m = {};
    (schemaList || []).forEach(function (it) {
      var nm = schemaItemName(it);
      if (!nm) return;
      var rows = schemaItemOptionRows(it);
      var dk = inferDirectoryKindFromCharc(it);
      if (rows.length) {
        m[nm] = { rows: rows, multi: schemaItemMulti(it), directoryKind: "" };
      } else if (dk) {
        m[nm] = { rows: [], multi: schemaItemMulti(it), directoryKind: dk };
      }
    });
    return m;
  }

  /** 与 subject-charcs（zh）同 charcID 的俄文 name（locale=ru），作 catalog / data-charc-name 的键。 */
  function ruNameByCharcIdFromSchema(schRu) {
    var m = {};
    var list = normalizeCharcsSchema(schRu);
    list.forEach(function (it) {
      var cid = schemaItemCharcId(it);
      var nm = schemaItemName(it);
      if (cid != null && nm) m[cid] = nm;
    });
    return m;
  }

  /** 商品属性表格字典：键为俄文等原文（与 JSON name 一致），行定义仍用 zh 模板里的字典项展示。 */
  function charcsDictionaryMapFromZhWithRuKeys(schemaZh, ruNameByCharcId) {
    ruNameByCharcId = ruNameByCharcId || {};
    var m = {};
    (schemaZh || []).forEach(function (it) {
      if (!it || typeof it !== "object") return;
      var cid = schemaItemCharcId(it);
      var ru =
        cid != null && ruNameByCharcId[cid] != null
          ? String(ruNameByCharcId[cid]).trim()
          : "";
      var key = ru || schemaItemName(it);
      if (!key) return;
      var rows = schemaItemOptionRows(it);
      var dk = inferDirectoryKindFromCharc(it, ru);
      if (rows.length) {
        m[key] = { rows: rows, multi: schemaItemMulti(it), directoryKind: "" };
      } else if (dk) {
        m[key] = { rows: [], multi: schemaItemMulti(it), directoryKind: dk };
      }
    });
    return m;
  }

  function charcsSchemaHasDictionaryOptions(schemaList) {
    return Object.keys(charcsDictionaryMap(schemaList)).length > 0;
  }

  function catalogOptionCharcId(o) {
    if (!o || typeof o !== "object") return null;
    var keys = ["charcID", "charcId", "charc_id"];
    for (var i = 0; i < keys.length; i++) {
      var v = o[keys[i]];
      if (v == null || v === "") continue;
      var n = Number(v);
      if (!isNaN(n) && n > 0) return n;
    }
    return null;
  }

  function flattenCatalogAttrsToMaps(catalogAttrs) {
    var byName = {};
    var byCharcId = {};
    function ingest(x) {
      if (!x || typeof x !== "object" || x.name == null) return;
      var n = String(x.name).trim();
      var v = x.value;
      var cid = catalogOptionCharcId(x);
      if (Array.isArray(v)) {
        if (n) byName[n] = v;
        if (cid != null) byCharcId[cid] = v;
      } else if (v != null && v !== "") {
        var s = String(v).trim();
        if (n) byName[n] = s;
        if (cid != null) byCharcId[cid] = s;
      }
    }
    if (!catalogAttrs || typeof catalogAttrs !== "object")
      return { byName: byName, byCharcId: byCharcId };
    var opts = catalogAttrs.options;
    if (Array.isArray(opts)) opts.forEach(ingest);
    var grp = catalogAttrs.groupedOptions || catalogAttrs.grouped_options;
    if (Array.isArray(grp)) {
      grp.forEach(function (g) {
        if (g && Array.isArray(g.options)) g.options.forEach(ingest);
      });
    }
    return { byName: byName, byCharcId: byCharcId };
  }

  /** 将 catalog_attrs 的 options/groupedOptions 展平为 name->value */
  function flattenCatalogAttrsToMap(catalogAttrs) {
    return flattenCatalogAttrsToMaps(catalogAttrs).byName;
  }

  /**
   * 预填只认：① 选项 charcID → 值；② 原文属性名（俄文等）与 storageKey 完全一致。
   * 不用中文展示名参与匹配（界面简中仅展示用）。
   */
  function resolveInitValForCharc(storageKey, charcId, maps) {
    maps = maps || {};
    var byName = maps.byName || {};
    var byCharcId = maps.byCharcId || {};
    if (charcId != null && Object.prototype.hasOwnProperty.call(byCharcId, charcId)) {
      var vc = byCharcId[charcId];
      if (Array.isArray(vc) && vc.length) return vc;
      if (!Array.isArray(vc) && String(vc).trim() !== "") return vc;
    }
    var sk = String(storageKey || "").trim();
    if (sk && byName[sk] != null) {
      var vb = byName[sk];
      if (Array.isArray(vb) && vb.length) return vb;
      if (!Array.isArray(vb) && String(vb).trim() !== "") return vb;
    }
    return "";
  }

  var charcsDynamicRendered = false;
  var useRawCatalogAttrs = false;
  /** 进入编辑页时接口返回的 catalog_attrs_json 深拷贝，保存时与其合并（保留 compositions 等其它键） */
  var loadedCatalogAttrs = null;
  /** GET 返回的 catalog_option_display_names，供「添加属性行」等新行参考（新行名称仍手填原文） */
  var catalogOptionDisplayNames = {};
  /** 最近一次 renderCatalogKvRows 用的 charcs 名字典（供「添加属性行」等） */
  var lastCatalogCharcsMap = {};

  function catalogAttrsToKvRows(catalogAttrs) {
    var ca = catalogAttrs;
    if (typeof ca === "string" && ca.trim()) {
      try {
        ca = JSON.parse(ca);
      } catch (e) {
        return [];
      }
    }
    if (!ca || typeof ca !== "object") return [];
    var opts = ca.options;
    if (Array.isArray(opts) && opts.length) {
      return opts.map(function (x) {
        if (!x || typeof x !== "object") return { name: "", value: "" };
        var name = x.name != null ? String(x.name) : "";
        var v = x.value;
        if (Array.isArray(v)) v = v.join(", ");
        else if (v != null && typeof v === "object") v = JSON.stringify(v);
        else if (v != null) v = String(v);
        else v = "";
        var row = { name: name, value: v };
        var cid = catalogOptionCharcId(x);
        if (cid != null) row.charcID = cid;
        return row;
      });
    }
    var out = [];
    var grp = ca.groupedOptions || ca.grouped_options;
    if (Array.isArray(grp)) {
      grp.forEach(function (g) {
        if (g && Array.isArray(g.options)) {
          g.options.forEach(function (x) {
            if (x && typeof x === "object" && x.name != null) {
              var v = x.value;
              if (Array.isArray(v)) v = v.join(", ");
              else if (v != null && typeof v === "object") v = JSON.stringify(v);
              else if (v != null) v = String(v);
              else v = "";
              var grow = { name: String(x.name), value: v };
              var gcid = catalogOptionCharcId(x);
              if (gcid != null) grow.charcID = gcid;
              out.push(grow);
            }
          });
        }
      });
    }
    return out;
  }

  /**
   * 把 card.json 里 options / groupedOptions 中、catalog_attrs 尚未出现的项补进 options，
   * 与 GET 接口 merge_catalog_attrs_with_card_json 一致；保留除 name/value 外的键（如 charcID）。
   */
  function mergeCatalogAttrsWithCardJson(catalogAttrs, cardJson) {
    var base;
    try {
      base =
        catalogAttrs && typeof catalogAttrs === "object"
          ? JSON.parse(JSON.stringify(catalogAttrs))
          : {};
    } catch (e) {
      base = {};
    }
    if (!base || typeof base !== "object") base = {};
    if (!cardJson || typeof cardJson !== "object") return base;
    if (!Array.isArray(base.options)) base.options = [];
    var seen = {};
    base.options.forEach(function (o) {
      if (o && o.name != null) {
        var n = String(o.name).trim();
        if (n) seen[n] = true;
      }
    });
    function pushFromList(lst) {
      if (!Array.isArray(lst)) return;
      lst.forEach(function (x) {
        if (!x || x.name == null) return;
        var n = String(x.name).trim();
        if (!n || seen[n]) return;
        seen[n] = true;
        var row = { name: n, value: x.value };
        if (x && typeof x === "object") {
          Object.keys(x).forEach(function (k) {
            if (k === "name" || k === "value") return;
            if (!Object.prototype.hasOwnProperty.call(row, k)) row[k] = x[k];
          });
        }
        base.options.push(row);
      });
    }
    pushFromList(cardJson.options);
    var grp = cardJson.groupedOptions || cardJson.grouped_options;
    if (Array.isArray(grp)) {
      grp.forEach(function (g) {
        if (g && Array.isArray(g.options)) pushFromList(g.options);
      });
    }
    return base;
  }

  /** 同一原文属性名只保留首次出现，避免 options 重复行；空名称行保留（新建用） */
  function dedupeCatalogKvRows(rows) {
    var seen = {};
    var out = [];
    (rows || []).forEach(function (r) {
      var nm = r.name != null ? String(r.name).trim() : "";
      if (!nm) {
        out.push(r);
        return;
      }
      if (seen[nm]) return;
      seen[nm] = true;
      out.push(r);
    });
    return out;
  }

  /**
   * catalog 中与「包装长宽高 / 毛重」重复的行：界面改由 dim_* 与 weight 统一编辑。
   * 仅根据 options[].name 原文（俄/英等）判定；中文翻译不参与（翻译仅 UI）。
   */
  function catalogPackageRowKind(row) {
    var nm = row.name != null ? String(row.name).trim() : "";
    if (!nm) return null;
    var low = nm.toLowerCase();
    var isPkg =
      /упаковк/i.test(nm) ||
      /packaging/i.test(low) ||
      /\bpackage\b/i.test(low);
    if (!isPkg) return null;
    if (/длин/i.test(nm) || /\blength\b/i.test(low)) return "L";
    if (/ширин/i.test(nm) || /\bwidth\b/i.test(low)) return "W";
    if (/высот/i.test(nm) || /\bheight\b/i.test(low)) return "H";
    if (
      (/вес|масса/i.test(nm) && /упаковк|packag/i.test(nm)) ||
      (/weight/i.test(low) && /packag/i.test(low)) ||
      /\bweightbrutto\b/i.test(low)
    ) {
      return "WT";
    }
    return null;
  }

  function stripPackageDimCatalogRows(rows) {
    return (rows || []).filter(function (r) {
      return !catalogPackageRowKind(r);
    });
  }

  function formatPackageDimCm(valNum, oldValStr) {
    if (valNum == null) return "";
    var o = oldValStr != null ? String(oldValStr) : "";
    var s = String(valNum);
    if (/см/i.test(o)) return s + " см";
    return s + " cm";
  }

  function formatPackageWeightKg(valNum, oldValStr) {
    if (valNum == null) return "";
    var o = oldValStr != null ? String(oldValStr) : "";
    var s = String(valNum);
    if (/кг/i.test(o)) return s + " кг";
    return s + " kg";
  }

  function applyPackageDimInputsToCatalogRows(rows) {
    var dl = document.getElementById("wb-field-dim-length");
    var dw = document.getElementById("wb-field-dim-width");
    var dh = document.getElementById("wb-field-dim-height");
    var wt = document.getElementById("wb-field-weight");
    (rows || []).forEach(function (r) {
      var k = catalogPackageRowKind(r);
      if (!k) return;
      var oldV = r.value != null ? String(r.value) : "";
      if (k === "L") r.value = formatPackageDimCm(numOrNull(dl), oldV);
      else if (k === "W") r.value = formatPackageDimCm(numOrNull(dw), oldV);
      else if (k === "H") r.value = formatPackageDimCm(numOrNull(dh), oldV);
      else if (k === "WT") r.value = formatPackageWeightKg(numOrNull(wt), oldV);
    });
  }

  function injectPackageDimCatalogRowsForSave(options) {
    if (useRawCatalogAttrs) return;
    var ca = loadedCatalogAttrs;
    if (!ca || !Array.isArray(ca.options)) return;
    var optByName = {};
    (options || []).forEach(function (o) {
      var nm = o.name != null ? String(o.name).trim() : "";
      if (nm) optByName[nm] = o;
    });
    var dl = document.getElementById("wb-field-dim-length");
    var dw = document.getElementById("wb-field-dim-width");
    var dh = document.getElementById("wb-field-dim-height");
    var wt = document.getElementById("wb-field-weight");
    ca.options.forEach(function (src) {
      var k = catalogPackageRowKind(src);
      if (!k) return;
      var nm = src.name != null ? String(src.name).trim() : "";
      if (!nm) return;
      var oldV = src.value != null ? String(src.value) : "";
      var newVal;
      if (k === "L") newVal = formatPackageDimCm(numOrNull(dl), oldV);
      else if (k === "W") newVal = formatPackageDimCm(numOrNull(dw), oldV);
      else if (k === "H") newVal = formatPackageDimCm(numOrNull(dh), oldV);
      else newVal = formatPackageWeightKg(numOrNull(wt), oldV);
      if (optByName[nm]) {
        optByName[nm].value = newVal;
      } else {
        var row = { name: nm, value: newVal };
        var cid = catalogOptionCharcId(src);
        if (cid != null) row.charcID = cid;
        options.push(row);
        optByName[nm] = row;
      }
    });
  }

  function makeCatalogKvRow(name, value, displayNames, rowOpts, charcsMap) {
    rowOpts = rowOpts || {};
    charcsMap = charcsMap || {};
    var fixedName = !!rowOpts.fixedName;
    var dn =
      displayNames && typeof displayNames === "object" && !Array.isArray(displayNames)
        ? displayNames
        : {};
    var cell = document.createElement("div");
    cell.className = "col-xl-3 col-lg-4 col-md-6 wb-catalog-kv-row";
    var nm = name != null ? String(name).trim() : "";
    var spec = fixedName && nm ? charcsMap[nm] : null;
    if (!spec && fixedName && nm) {
      var dkOnly = inferDirectoryKindFromNameOnly(nm);
      if (dkOnly) spec = { rows: [], multi: false, directoryKind: dkOnly };
    }
    if (fixedName && nm) {
      cell.setAttribute("data-fixed-name", "1");
      cell.setAttribute("data-catalog-option-name", nm);
      var disp = dn[nm] != null ? String(dn[nm]).trim() : "";
      if (!disp) disp = nm;
      var lab = document.createElement("label");
      lab.className = "form-label";
      var main = document.createElement("span");
      main.textContent = disp;
      lab.appendChild(main);
      if (nm && disp !== nm) {
        var hint = document.createElement("span");
        hint.className = "text-muted small ms-1";
        hint.textContent = "(" + nm + ")";
        lab.appendChild(hint);
      }
      cell.appendChild(lab);
    } else {
      cell.setAttribute("data-fixed-name", "0");
      var labNew = document.createElement("label");
      labNew.className = "form-label small text-muted mb-1";
      labNew.textContent = "属性名（原文，保存后显示中文标签）";
      cell.appendChild(labNew);
      var inpN = document.createElement("input");
      inpN.type = "text";
      inpN.className = "form-control wb-catalog-kv-name mb-2";
      inpN.placeholder = "如俄文 key";
      inpN.value = nm;
      cell.appendChild(inpN);
    }
    var ig = document.createElement("div");
    ig.className = "input-group input-group-sm";
    var btn = document.createElement("button");
    btn.type = "button";
    btn.className = "btn btn-outline-secondary px-2 wb-catalog-kv-remove";
    btn.setAttribute("title", "移除此属性");
    btn.textContent = "×";
    if (spec && (spec.rows.length || spec.directoryKind)) {
      mountCharcSearchCombo(
        ig,
        nm,
        spec.rows || [],
        !!spec.multi,
        value,
        true,
        spec.directoryKind || ""
      );
    } else {
      var inpV = document.createElement("input");
      inpV.type = "text";
      inpV.className = "form-control form-control-sm wb-catalog-kv-value";
      inpV.placeholder = "属性内容";
      inpV.autocomplete = "off";
      inpV.value = value != null ? String(value) : "";
      ig.appendChild(inpV);
    }
    ig.appendChild(btn);
    cell.appendChild(ig);
    return cell;
  }

  function renderCatalogKvRows(rows, displayNames, charcsSchema, charcsMapOverride) {
    var wrap = document.getElementById("wb-catalog-kv-rows");
    if (!wrap) return;
    catalogOptionDisplayNames =
      displayNames && typeof displayNames === "object" && !Array.isArray(displayNames)
        ? displayNames
        : {};
    var schList = normalizeCharcsSchema(charcsSchema || null);
    lastCatalogCharcsMap =
      charcsMapOverride && typeof charcsMapOverride === "object" && !Array.isArray(charcsMapOverride)
        ? charcsMapOverride
        : charcsDictionaryMap(schList);
    wrap.innerHTML = "";
    wrap.className = "row g-2 mb-2";
    var list = rows && rows.length ? rows.slice() : [];
    if (!list.length) {
      appendCatalogKvEmptyHint(wrap);
      return;
    }
    list.forEach(function (r) {
      var nm = r.name != null ? String(r.name).trim() : "";
      var fixed = !!nm;
      wrap.appendChild(
        makeCatalogKvRow(r.name, r.value, catalogOptionDisplayNames, { fixedName: fixed }, lastCatalogCharcsMap)
      );
    });
  }

  /** 重绘商品属性前合并当前输入，避免异步刷新 charcs 时丢掉已改内容 */
  function mergeCatalogRowsWithDomValues(deduped) {
    var live = collectCatalogKvRows();
    var byName = {};
    live.forEach(function (r) {
      var nm = r.name != null ? String(r.name).trim() : "";
      if (nm) byName[nm] = r.value;
    });
    var dmap = {};
    (deduped || []).forEach(function (r) {
      var nm = r.name != null ? String(r.name).trim() : "";
      if (nm) dmap[nm] = true;
    });
    var out = (deduped || []).map(function (r) {
      var nm = r.name != null ? String(r.name).trim() : "";
      var merged = { name: r.name, value: r.value };
      if (r.charcID != null && !isNaN(Number(r.charcID)))
        merged.charcID = Number(r.charcID);
      if (nm && Object.prototype.hasOwnProperty.call(byName, nm)) merged.value = byName[nm];
      return merged;
    });
    live.forEach(function (r) {
      var nm = r.name != null ? String(r.name).trim() : "";
      if (nm && !dmap[nm]) out.push({ name: nm, value: r.value });
      if (!nm && String(r.value || "").trim()) out.push({ name: "", value: r.value });
    });
    return out;
  }

  function collectCatalogKvRows() {
    var wrap = document.getElementById("wb-catalog-kv-rows");
    if (!wrap) return [];
    var options = [];
    wrap.querySelectorAll(".wb-catalog-kv-row").forEach(function (row) {
      var combo = row.querySelector(".wb-catalog-kv-combo");
      var val = "";
      if (combo) {
        var multi = combo.getAttribute("data-charc-multi") === "1";
        var h = combo.querySelector(".wb-charc-combo-hidden");
        if (h) {
          if (multi) {
            try {
              var arr = JSON.parse(h.value || "[]");
              val = Array.isArray(arr) ? arr.join(", ") : "";
            } catch (e) {
              val = "";
            }
          } else {
            val = String(h.value || "").trim();
          }
        }
      } else {
        var vi = row.querySelector(".wb-catalog-kv-value");
        val = vi ? String(vi.value || "").trim() : "";
      }
      var fixed = row.getAttribute("data-fixed-name") === "1";
      var name;
      if (fixed) {
        name = String(row.getAttribute("data-catalog-option-name") || "").trim();
      } else {
        var ni = row.querySelector(".wb-catalog-kv-name");
        name = ni ? String(ni.value || "").trim() : "";
      }
      if (name === "" && val === "") return;
      options.push({ name: name, value: val });
    });
    return options;
  }

  function snapshotLoadedCatalogAttrs(catalogAttrs) {
    loadedCatalogAttrs = null;
    if (catalogAttrs == null || catalogAttrs === "") return;
    try {
      if (typeof catalogAttrs === "object" && catalogAttrs !== null) {
        loadedCatalogAttrs = JSON.parse(JSON.stringify(catalogAttrs));
      } else if (typeof catalogAttrs === "string" && catalogAttrs.trim()) {
        loadedCatalogAttrs = JSON.parse(catalogAttrs);
      }
    } catch (e) {
      loadedCatalogAttrs = null;
    }
  }

  function buildOptionsArrayForSave() {
    var rows = collectCatalogKvRows();
    var options = rows.map(function (r) {
      var o = { name: r.name, value: r.value };
      if (r.charcID != null && !isNaN(Number(r.charcID))) o.charcID = Number(r.charcID);
      return o;
    });
    if (!charcsDynamicRendered) {
      injectPackageDimCatalogRowsForSave(options);
      return options;
    }
    var charcsOpts = collectCharcsFormValues().options || [];
    var indexByName = {};
    options.forEach(function (o, i) {
      if (o.name) indexByName[o.name] = i;
    });
    charcsOpts.forEach(function (c) {
      if (!c.name) return;
      if (indexByName[c.name] !== undefined) return;
      var v = c.value;
      if (Array.isArray(v)) v = v.join(", ");
      else v = v != null ? String(v) : "";
      var row = { name: c.name, value: v };
      if (c.charcID != null && !isNaN(Number(c.charcID))) row.charcID = Number(c.charcID);
      options.push(row);
      indexByName[c.name] = options.length - 1;
    });
    injectPackageDimCatalogRowsForSave(options);
    return options;
  }

  function buildMergedCatalogAttrsJson() {
    var base =
      loadedCatalogAttrs && typeof loadedCatalogAttrs === "object"
        ? JSON.parse(JSON.stringify(loadedCatalogAttrs))
        : {};
    var opts = buildOptionsArrayForSave();
    base.options = opts;
    delete base.grouped_options;
    delete base.groupedOptions;
    return base;
  }

  /** 展示 WB subject-charcs 返回的全部可识别项。 */
  function filterCharcsSchemaForEditForm(schema) {
    return (schema || []).filter(function (it) {
      return !!schemaItemName(it);
    });
  }

  /** 下方「类目属性」已绘制的 storage 键名与 charcID，用于从上方「商品属性」去掉重复行（不渲染 = 从界面删除该行）。 */
  function charcTemplateCoverFromSchema(schFull, ruNameByCharcId) {
    ruNameByCharcId = ruNameByCharcId || {};
    var nameSet = {};
    var idSet = {};
    filterCharcsSchemaForEditForm(schFull || []).forEach(function (it) {
      var cid = schemaItemCharcId(it);
      var displayName = schemaItemName(it);
      if (!displayName) return;
      var storageName =
        cid != null && ruNameByCharcId[cid] != null && String(ruNameByCharcId[cid]).trim() !== ""
          ? String(ruNameByCharcId[cid]).trim()
          : displayName;
      if (storageName) nameSet[storageName] = true;
      if (cid != null) idSet[cid] = true;
    });
    return { nameSet: nameSet, idSet: idSet };
  }

  function catalogKvRowCoveredByCharcTemplate(row, cover) {
    if (!row || !cover) return false;
    var nm = row.name != null ? String(row.name).trim() : "";
    if (!nm) return false;
    if (cover.nameSet[nm]) return true;
    var coid = row.charcID;
    if (coid == null && row.charcId != null) coid = row.charcId;
    if (coid == null && row.charc_id != null) coid = row.charc_id;
    if (coid != null && !isNaN(Number(coid)) && cover.idSet[Number(coid)]) return true;
    return false;
  }

  function removeCatalogKvRowsCoveredByCharcsTemplate(rows, schFull, ruNameByCharcId) {
    var cover = charcTemplateCoverFromSchema(schFull, ruNameByCharcId);
    return (rows || []).filter(function (r) {
      return !catalogKvRowCoveredByCharcTemplate(r, cover);
    });
  }

  function appendCatalogKvEmptyHint(wrap) {
    var hint = document.createElement("p");
    hint.className = "text-muted small mb-0 wb-catalog-kv-empty-hint";
    hint.textContent =
      "当前无商品属性行（与采集数据一致）。需要时请点「添加属性」。";
    wrap.appendChild(hint);
  }

  function renderCharcsForm(schema, catalogMaps, ruNameByCharcId) {
    var wrap = document.getElementById("wb-charcs-dynamic");
    var rawWrap = document.getElementById("wb-charcs-raw-wrap");
    if (!wrap) return;
    ruNameByCharcId =
      ruNameByCharcId && typeof ruNameByCharcId === "object" && !Array.isArray(ruNameByCharcId)
        ? ruNameByCharcId
        : {};
    wrap.innerHTML = "";
    charcsDynamicRendered = false;
    useRawCatalogAttrs = false;
    if (!schema.length) {
      if (rawWrap) rawWrap.classList.remove("d-none");
      return;
    }
    if (rawWrap) rawWrap.classList.add("d-none");
    var rendered = 0;
    schema.forEach(function (it) {
      var displayName = schemaItemName(it);
      if (!displayName) return;
      rendered++;
      var cid = schemaItemCharcId(it);
      var storageName =
        cid != null && ruNameByCharcId[cid] != null && String(ruNameByCharcId[cid]).trim() !== ""
          ? String(ruNameByCharcId[cid]).trim()
          : displayName;
      var required = schemaItemRequired(it);
      var optionRows = schemaItemOptionRows(it);
      var multi = schemaItemMulti(it);
      var numeric = schemaItemNumeric(it);
      var initVal = resolveInitValForCharc(storageName, cid, catalogMaps);
      if (initVal == null) initVal = "";
      if (!Array.isArray(initVal) && initVal !== "") initVal = String(initVal).trim();

      var col = document.createElement("div");
      col.className = "col-xl-3 col-lg-4 col-md-6";
      col.setAttribute("data-charc-name", storageName);
      if (cid != null) col.setAttribute("data-charc-id", String(cid));

      var label = document.createElement("label");
      label.className = "form-label";
      label.textContent = displayName + (required ? " *" : "");
      if (required) label.style.color = "#c00";
      if (storageName !== displayName) {
        var ruHint = document.createElement("span");
        ruHint.className = "text-muted small ms-1";
        ruHint.textContent = "(" + storageName + ")";
        label.appendChild(ruHint);
      }
      col.appendChild(label);

      var ruForDir =
        cid != null && ruNameByCharcId[cid] != null ? String(ruNameByCharcId[cid]).trim() : "";
      var dirK = optionRows.length ? "" : inferDirectoryKindFromCharc(it, ruForDir);
      if (optionRows.length || dirK) {
        mountCharcSearchCombo(
          col,
          storageName,
          optionRows,
          multi,
          initVal,
          false,
          dirK,
          cid
        );
      } else {
        var inp = document.createElement("input");
        inp.type = numeric ? "number" : "text";
        inp.className = "form-control wb-charc-field";
        inp.setAttribute("data-charc-name", storageName);
        if (cid != null) inp.setAttribute("data-charc-id", String(cid));
        inp.value = Array.isArray(initVal) ? initVal.join(", ") : initVal;
        inp.placeholder = numeric ? "数字" : "";
        col.appendChild(inp);
      }
      wrap.appendChild(col);
    });
    if (rendered === 0) {
      if (rawWrap) rawWrap.classList.remove("d-none");
      charcsDynamicRendered = false;
    } else {
      charcsDynamicRendered = true;
    }
  }

  /**
   * schemaSrc 为 locale=zh 的 subject-charcs；ruNameByCharcId 由同 subject 的 locale=ru 模板按 charcID 对齐得到。
   * catalogMaps：{ byName, byCharcId }，预填只认原文名与 charcID，不认中文展示名。
   */
  function loadPublishCharcsTemplate(
    schemaSrc,
    ruNameByCharcId,
    catalogMaps,
    catalogOptionDisplayNames,
    kvRowsDeduped
  ) {
    var schFull = normalizeCharcsSchema(schemaSrc);
    var schemaForForm = filterCharcsSchemaForEditForm(schFull);
    var dictMap = charcsDictionaryMapFromZhWithRuKeys(schFull, ruNameByCharcId || {});
    lastCatalogCharcsMap = dictMap;
    renderCharcsForm(schemaForForm, catalogMaps, ruNameByCharcId || {});
    var cntEl = document.getElementById("wb-charcs-count-hint");
    if (cntEl) {
      if (!schFull.length) {
        cntEl.textContent =
          "subject-charcs 解析结果为空（请核对接口、Content Token 与 subject_id 是否叶子类目）。";
      } else {
        var unnamed = schFull.length - schemaForForm.length;
        cntEl.textContent =
          "WB 返回模板共 " +
          schFull.length +
          " 条特征，本页已绘制 " +
          schemaForForm.length +
          " 个输入控件" +
          (unnamed ? "（" + unnamed + " 条缺少 name 已跳过）" : "") +
          "。若仍少于卖家后台，多为当前 Token 类目范围或 subject_id 与商品实际类目不一致。";
      }
    }
    var mergedCat = mergeCatalogRowsWithDomValues(kvRowsDeduped);
    applyPackageDimInputsToCatalogRows(mergedCat);
    var rowsForCatalog =
      schFull.length && charcsDynamicRendered && schemaForForm.length
        ? removeCatalogKvRowsCoveredByCharcsTemplate(mergedCat, schFull, ruNameByCharcId || {})
        : mergedCat;
    var rowsUi = stripPackageDimCatalogRows(rowsForCatalog);
    renderCatalogKvRows(rowsUi, catalogOptionDisplayNames || {}, schFull, dictMap);
  }

  /** 用户改选叶子类目后，按新 subject_id 重拉发布属性模板并重绘 */
  function refetchCharcsAfterCategoryChange() {
    if (!nmId || nmId <= 0 || currentSubjectId == null || isNaN(currentSubjectId)) return;
    var cw = document.getElementById("wb-charcs-dynamic");
    if (cw) {
      cw.innerHTML =
        '<div class="text-muted small py-1">正在拉取发布属性标准（subject-charcs zh+ru）…</div>';
    }
    var fromLoaded = dedupeCatalogKvRows(catalogAttrsToKvRows(loadedCatalogAttrs || {}));
    var kvRowsDeduped = mergeCatalogRowsWithDomValues(fromLoaded);
    applyPackageDimInputsToCatalogRows(kvRowsDeduped);
    var catalogMap = {};
    kvRowsDeduped.forEach(function (r) {
      var nm = r.name != null ? String(r.name).trim() : "";
      if (!nm) return;
      catalogMap[nm] = r.value;
    });
    var catalogMaps = { byName: catalogMap, byCharcId: {} };
    var base =
      "/api/wb/subject-charcs?subject_id=" + encodeURIComponent(String(currentSubjectId));
    function parseCharcs(resp) {
      if (resp.status === 401) {
        redirectLogin();
        return Promise.reject(new Error("401"));
      }
      return resp.json();
    }
    Promise.all([authFetch(base + "&locale=zh").then(parseCharcs), authFetch(base + "&locale=ru").then(parseCharcs)])
      .then(function (pair) {
        var dz = pair[0];
        var dr = pair[1];
        var schZh = dz && dz.ok && dz.charcs != null ? dz.charcs : null;
        var schRu = dr && dr.ok && dr.charcs != null ? dr.charcs : null;
        var ruMap = ruNameByCharcIdFromSchema(schRu);
        if (dz && dz.ok && schZh != null) {
          loadPublishCharcsTemplate(
            schZh,
            ruMap,
            catalogMaps,
            lastCatalogOptionDisplayNames,
            kvRowsDeduped
          );
        } else {
          showAlert("error", (dz && dz.error) || "拉取发布属性标准失败，可刷新页面重试");
          loadPublishCharcsTemplate(
            null,
            ruMap,
            catalogMaps,
            lastCatalogOptionDisplayNames,
            kvRowsDeduped
          );
        }
      })
      .catch(function (e) {
        if (e && e.message === "401") return;
        showAlert("error", e.message || "拉取发布属性标准失败");
        loadPublishCharcsTemplate(
          null,
          {},
          catalogMaps,
          lastCatalogOptionDisplayNames,
          kvRowsDeduped
        );
      });
  }

  function collectCharcsFormValues() {
    var options = [];
    document.querySelectorAll(".wb-charc-combo.wb-charc-field").forEach(function (wrap) {
      var name = wrap.getAttribute("data-charc-name");
      if (!name) return;
      var multi = wrap.getAttribute("data-charc-multi") === "1";
      var h = wrap.querySelector(".wb-charc-combo-hidden");
      if (!h) return;
      var cidAttr = wrap.getAttribute("data-charc-id");
      var cid =
        cidAttr != null && cidAttr !== "" && !isNaN(Number(cidAttr)) ? Number(cidAttr) : null;
      if (multi) {
        try {
          var arr = JSON.parse(h.value || "[]");
          if (Array.isArray(arr) && arr.length) {
            var o = { name: name, value: arr };
            if (cid != null) o.charcID = cid;
            options.push(o);
          }
        } catch (e) {}
      } else {
        var vs = String(h.value || "").trim();
        if (vs) {
          var o1 = { name: name, value: vs };
          if (cid != null) o1.charcID = cid;
          options.push(o1);
        }
      }
    });
    var fields = document.querySelectorAll(".wb-charc-field");
    fields.forEach(function (f) {
      if (f.classList.contains("wb-charc-combo")) return;
      var name = f.getAttribute("data-charc-name");
      if (!name) return;
      var v = f.value ? String(f.value).trim() : "";
      if (v) {
        var o2 = { name: name, value: v };
        var cidA = f.getAttribute("data-charc-id");
        if (cidA != null && cidA !== "" && !isNaN(Number(cidA))) o2.charcID = Number(cidA);
        options.push(o2);
      }
    });
    return { options: options };
  }

  /** 类目接口仅 MySQL：/api/wb/subject-catalog/local-branches */
  function catalogDbOk(d) {
    return !!(d && d.ok === true && Array.isArray(d.items));
  }

  /** 本地类目：先父（文件夹）后子；无 parent_id 时为第一列父类目 */
  function localBranchesUrl(parentId) {
    var base = "/api/wb/subject-catalog/local-branches";
    if (parentId === undefined || parentId === null || parentId === "") return base;
    return base + "?parent_id=" + encodeURIComponent(String(parentId));
  }

  function findNameInItems(items, id) {
    for (var i = 0; i < items.length; i++) {
      if (Number(items[i].id) === Number(id)) {
        return items[i].name || String(id);
      }
    }
    return String(id);
  }

  function clearCategoryUi() {
    wbCatCascadeMode = "panel";
    var p = document.getElementById("wb-cat-parent-col");
    var c = document.getElementById("wb-cat-child-col");
    var fb = document.getElementById("wb-cat-fallback");
    var fbi = document.getElementById("wb-cat-fallback-inner");
    var row = document.getElementById("wb-cat-main-row");
    if (p) p.innerHTML = "";
    if (c) c.innerHTML = "";
    if (fbi) fbi.innerHTML = "";
    if (fb) fb.classList.add("d-none");
    if (row) row.classList.remove("d-none");
    catState.trail = [];
    catState.viewParentId = null;
    catState.leftSelectedId = null;
    catState.parentItems = [];
  }

  function hideCategoryFallback() {
    var fb = document.getElementById("wb-cat-fallback");
    var row = document.getElementById("wb-cat-main-row");
    if (fb) fb.classList.add("d-none");
    if (row) row.classList.remove("d-none");
    wbCatCascadeMode = "panel";
  }

  /** 两栏类目面板：默认折叠，点击「商品类目」框展开/收起 */
  function showCategoryPanel() {
    var el = document.getElementById("wb-category-cascade");
    if (el) el.classList.remove("d-none");
  }

  function hideCategoryPanel() {
    var el = document.getElementById("wb-category-cascade");
    if (el) el.classList.add("d-none");
  }

  function toggleCategoryPanel() {
    var el = document.getElementById("wb-category-cascade");
    if (!el) return;
    el.classList.toggle("d-none");
  }

  function showCategoryDbError(msg) {
    var m = msg || "请配置 MySQL 并导入表 wb_subject_nodes";
    showCategoryPanel();
    showAlert("error", m);
    wbCatCascadeMode = "fallback";
    var fb = document.getElementById("wb-cat-fallback");
    var fbi = document.getElementById("wb-cat-fallback-inner");
    var row = document.getElementById("wb-cat-main-row");
    var bc = document.getElementById("wb-cat-breadcrumb");
    if (bc) bc.textContent = "类目数据仅来自 MySQL";
    if (row) row.classList.add("d-none");
    if (fb) fb.classList.remove("d-none");
    if (fbi) {
      fbi.innerHTML = "";
      var pe = document.createElement("p");
      pe.className = "text-danger small mb-0";
      pe.textContent = m;
      fbi.appendChild(pe);
    }
  }

  function syncParentActive() {
    var lid = catState.trail.length ? catState.trail[0].id : null;
    document.querySelectorAll("#wb-cat-parent-col .list-group-item").forEach(function (row) {
      var rid = row.getAttribute("data-id");
      row.classList.toggle("active", lid != null && rid === String(lid));
    });
  }

  function updateBreadcrumb() {
    var el = document.getElementById("wb-cat-breadcrumb");
    if (!el) return;
    if (!catState.trail.length) {
      el.textContent = "请先在左侧选择父类目";
      return;
    }
    el.innerHTML = "";
    catState.trail.forEach(function (t, idx) {
      if (idx > 0) {
        el.appendChild(document.createTextNode(" › "));
      }
      var btn = document.createElement("button");
      btn.type = "button";
      btn.className = "wb-cat-crumb";
      btn.textContent = t.name;
      (function (i, node) {
        btn.addEventListener("click", function () {
          catState.trail = catState.trail.slice(0, i + 1);
          catState.viewParentId = node.id;
          syncParentActive();
          loadChildList(node.id, null);
          updateBreadcrumb();
        });
      })(idx, t);
      el.appendChild(btn);
    });
  }

  function renderChildItems(items, viewParentId, highlightLeafId) {
    var col = document.getElementById("wb-cat-child-col");
    if (!col) return;
    col.innerHTML = "";
    items.forEach(function (it) {
      var row = document.createElement("button");
      row.type = "button";
      row.className =
        "list-group-item list-group-item-action d-flex justify-content-between align-items-center";
      row.setAttribute("data-id", String(it.id));
      if (highlightLeafId != null && Number(it.id) === Number(highlightLeafId)) {
        row.classList.add("active");
      }
      var span = document.createElement("span");
      span.textContent = it.name || String(it.id);
      row.appendChild(span);
      if (it.name_ru) row.title = it.name_ru;
      if (it.has_children) {
        var chev = document.createElement("span");
        chev.className = "text-muted small";
        chev.textContent = "›";
        row.appendChild(chev);
      }
      row.addEventListener("click", function () {
        if (it.has_children) {
          catState.trail.push({ id: it.id, name: it.name || String(it.id) });
          catState.viewParentId = it.id;
          updateBreadcrumb();
          loadChildList(it.id, null);
        } else {
          col.querySelectorAll(".list-group-item").forEach(function (x) {
            x.classList.remove("active");
          });
          row.classList.add("active");
          applyLeafSelection(it.id, viewParentId, it.name || String(it.id));
        }
      });
      col.appendChild(row);
    });
  }

  function loadChildList(viewParentId, highlightLeafId) {
    catState.viewParentId = viewParentId;
    authFetch(localBranchesUrl(viewParentId), {})
      .then(function (r) {
        if (r.status === 401) {
          redirectLogin();
          return Promise.reject(new Error("401"));
        }
        return r.json();
      })
      .then(function (d) {
        if (!catalogDbOk(d)) {
          showAlert("error", (d && d.error) || "加载子类目失败");
          return;
        }
        renderChildItems(d.items, viewParentId, highlightLeafId);
      })
      .catch(function (e) {
        if (e && e.message === "401") return;
        showAlert("error", e.message || String(e));
      });
  }

  function renderParentItems(items, selectedId) {
    catState.parentItems = items;
    var col = document.getElementById("wb-cat-parent-col");
    if (!col) return;
    col.innerHTML = "";
    items.forEach(function (it) {
      var row = document.createElement("button");
      row.type = "button";
      row.className =
        "list-group-item list-group-item-action d-flex justify-content-between align-items-center";
      row.setAttribute("data-id", String(it.id));
      if (selectedId != null && Number(it.id) === Number(selectedId)) {
        row.classList.add("active");
      }
      var span = document.createElement("span");
      span.textContent = it.name || String(it.id);
      row.appendChild(span);
      if (it.name_ru) row.title = it.name_ru;
      if (it.has_children) {
        var chev = document.createElement("span");
        chev.className = "text-muted small";
        chev.textContent = "›";
        row.appendChild(chev);
      }
      row.addEventListener("click", function () {
        col.querySelectorAll(".list-group-item").forEach(function (x) {
          x.classList.remove("active");
        });
        row.classList.add("active");
        catState.leftSelectedId = it.id;
        catState.trail = [{ id: it.id, name: it.name || String(it.id) }];
        catState.viewParentId = it.id;
        updateBreadcrumb();
        loadChildList(it.id, null);
      });
      col.appendChild(row);
    });
    /* 未选父类目时，右侧明确提示「第二级」在右栏出现，避免误以为只有一个列表 */
    if (!selectedId) {
      var childCol = document.getElementById("wb-cat-child-col");
      if (childCol) {
        childCol.innerHTML =
          '<div class="wb-cat-empty-hint px-3 py-4 text-muted small text-center">' +
          "← 请先在左侧<strong>点击</strong>一个父类目；右侧会加载<strong>子类目（第二级）</strong>。" +
          "若有更深层级，继续在右侧点带 › 的项，可用上方面包屑返回。" +
          "</div>";
      }
    }
  }

  function loadParentList() {
    hideCategoryFallback();
    var row = document.getElementById("wb-cat-main-row");
    if (row) row.classList.remove("d-none");
    authFetch(localBranchesUrl(null), {})
      .then(function (r) {
        if (r.status === 401) {
          redirectLogin();
          return Promise.reject(new Error("401"));
        }
        return r.json();
      })
      .then(function (d) {
        if (!catalogDbOk(d)) {
          showCategoryDbError((d && d.error) || "类目数据不可用");
          return;
        }
        renderParentItems(d.items, null);
        updateBreadcrumb();
      })
      .catch(function (e) {
        if (e && e.message === "401") return;
        showCategoryDbError(e.message || "加载父类目失败");
      });
  }

  function updateCategoryDisplay() {
    var el = document.getElementById("wb-field-category");
    if (!el) return;
    var parts = catState.trail.map(function (t) {
      return t.name;
    });
    if (currentSubjectId != null && currentEntity) {
      parts.push(currentEntity);
    }
    if (parts.length) {
      el.value = parts.join(" / ");
    } else if (currentEntity) {
      el.value = currentEntity;
    }
  }

  function applyLeafSelection(cid, parentIdForList, txt) {
    currentSubjectId = cid;
    if (parentIdForList === undefined || parentIdForList === null || parentIdForList === "") {
      currentSubjectParentId = null;
    } else {
      currentSubjectParentId = parseInt(parentIdForList, 10);
      if (isNaN(currentSubjectParentId)) currentSubjectParentId = null;
    }
    currentEntity = (txt || "").slice(0, 200);
    updateCategoryDisplay();
    /* 选完叶子类目（发布用 subjectId）后收起面板，与截图「选择完以后隐藏」一致 */
    hideCategoryPanel();
    if (nmId && nmId > 0) {
      refetchCharcsAfterCategoryChange();
    }
  }

  function chainPrimePath(path, depth) {
    if (depth >= path.length) return Promise.resolve();
    var viewPid = path[depth - 1];
    return authFetch(localBranchesUrl(viewPid), {})
      .then(function (r) {
        if (r.status === 401) {
          redirectLogin();
          return Promise.reject(new Error("401"));
        }
        return r.json();
      })
      .then(function (d) {
        if (!d.ok || !d.items) {
          throw new Error("no child items");
        }
        var nextId = path[depth];
        var isLeafLevel = depth === path.length - 1;
        var found = false;
        for (var i = 0; i < d.items.length; i++) {
          if (Number(d.items[i].id) === Number(nextId)) {
            found = true;
            break;
          }
        }
        if (!found) {
          throw new Error("id not in branch");
        }
        renderChildItems(d.items, viewPid, isLeafLevel ? nextId : null);
        if (!isLeafLevel) {
          catState.trail.push({ id: nextId, name: findNameInItems(d.items, nextId) });
          catState.viewParentId = nextId;
          updateBreadcrumb();
          return chainPrimePath(path, depth + 1);
        }
        currentSubjectId = nextId;
        currentSubjectParentId = viewPid;
        currentEntity = (findNameInItems(d.items, nextId) || "").slice(0, 200);
        catState.viewParentId = viewPid;
        updateCategoryDisplay();
        return Promise.resolve();
      });
  }

  function primeTwoPanelFromPath(path) {
    path = path.map(Number);
    return authFetch(localBranchesUrl(null), {})
      .then(function (r) {
        if (r.status === 401) {
          redirectLogin();
          return Promise.reject(new Error("401"));
        }
        return r.json();
      })
      .then(function (d) {
        if (!catalogDbOk(d) || !d.items.length) {
          showCategoryDbError((d && d.error) || "类目数据不可用");
          return;
        }
        var p0 = path[0];
        var found0 = false;
        for (var j = 0; j < d.items.length; j++) {
          if (Number(d.items[j].id) === Number(p0)) {
            found0 = true;
            break;
          }
        }
        if (!found0 || path.length < 2) {
          showCategoryDbError("无法在数据库类目树中还原该商品路径");
          return;
        }
        hideCategoryFallback();
        var row = document.getElementById("wb-cat-main-row");
        if (row) row.classList.remove("d-none");
        renderParentItems(d.items, p0);
        catState.trail = [{ id: p0, name: findNameInItems(d.items, p0) }];
        catState.leftSelectedId = p0;
        catState.viewParentId = p0;
        updateBreadcrumb();
        return chainPrimePath(path, 1);
      })
      .catch(function (e) {
        if (e && e.message === "401") return;
        showCategoryDbError(e.message || "加载类目失败");
      });
  }

  /** 先向后端要根→叶 id 链，再以左父/右子两栏还原 */
  function primeCatalogCascade(subjectParentId, subjectId) {
    var cont = document.getElementById("wb-category-cascade");
    if (!cont) return;
    clearCategoryUi();
    updateBreadcrumb();
    if (subjectId == null || subjectId === "") {
      loadParentList();
      return;
    }
    authFetch("/api/wb/subject-path?subject_id=" + encodeURIComponent(String(subjectId)), {})
      .then(function (r) {
        if (r.status === 401) {
          redirectLogin();
          return Promise.reject(new Error("401"));
        }
        return r.json();
      })
      .then(function (data) {
        if (data.ok && data.path_ids && data.path_ids.length > 0) {
          var path = data.path_ids.map(function (x) {
            return Number(x);
          });
          primeTwoPanelFromPath(path);
        } else {
          showCategoryDbError((data && data.error) || "无法从数据库解析类目路径");
        }
      })
      .catch(function (e) {
        if (e && e.message === "401") return;
        showCategoryDbError(e.message || "请求类目路径失败");
      });
  }

  /** 与 wb/card_json_extract.py 一致：从 basket card.json 补全重量(kg)、体积(cm³)，供接口未合并时前端展示 */
  function parseCardJsonObject(cj) {
    if (cj != null && typeof cj === "object") return cj;
    if (typeof cj === "string" && cj.trim()) {
      try {
        return JSON.parse(cj);
      } catch (e) {
        return null;
      }
    }
    return null;
  }

  function parseWeightKgFromWbOptionValue(t) {
    var s = String(t || "")
      .trim()
      .replace(",", ".");
    var m = s.match(/([\d.]+)\s*(г|g)(?:\s|$|рам)/i);
    if (m) {
      var g = parseFloat(m[1]);
      if (g > 0) return Math.round((g / 1000) * 1e6) / 1e6;
    }
    m = s.match(/([\d.]+)\s*(кг|kg)/i);
    if (m) {
      var kg = parseFloat(m[1]);
      if (kg > 0) return kg;
    }
    if (/^[\d.]+\s*$/.test(s)) {
      var v = parseFloat(s);
      if (v > 0) return v >= 50 ? v / 1000 : v;
    }
    return null;
  }

  function parseVolumeCm3FromWbOptionValue(t) {
    var s = String(t || "")
      .trim()
      .replace(",", ".");
    var m = s.match(/([\d.]+)\s*(см³|см\^3|cm3|cm³)/i);
    if (m) {
      var x = parseFloat(m[1]);
      if (x > 0) return Math.round(x);
    }
    m = s.match(/([\d.]+)\s*(л|l)(?:\s|$|итр)/i);
    if (m) {
      var l = parseFloat(m[1]);
      if (l > 0) return Math.round(l * 1000);
    }
    m = s.match(/([\d.]+)\s*(м³|m3)/i);
    if (m) {
      var c = parseFloat(m[1]);
      if (c > 0) return Math.round(c * 1e6);
    }
    m = s.match(/([\d.]+)\s*(мл|ml)\b/i);
    if (m) {
      var ml = parseFloat(m[1]);
      if (ml > 0) return Math.round(ml);
    }
    return null;
  }

  function extractWeightVolumeFromCardJson(cj) {
    var out = { weightKg: null, volumeCm3: null };
    var card = parseCardJsonObject(cj);
    if (!card) return out;
    function nm(x) {
      return String(x || "").toLowerCase();
    }
    function walk(arr) {
      if (!Array.isArray(arr)) return;
      for (var i = 0; i < arr.length; i++) {
        var o = arr[i];
        if (!o || typeof o !== "object") continue;
        var name = nm(o.name);
        var val = o.value != null ? String(o.value).trim() : "";
        if (!val) continue;
        if (out.weightKg == null && (name.indexOf("вес") >= 0 || name === "weight" || name === "mass" || name.indexOf("重量") >= 0)) {
          var w = parseWeightKgFromWbOptionValue(val);
          if (w != null) out.weightKg = w;
        }
        if (
          out.volumeCm3 == null &&
          (name.indexOf("объем") >= 0 || name.indexOf("объём") >= 0 || name.indexOf("volume") >= 0 || name.indexOf("体积") >= 0)
        ) {
          var v = parseVolumeCm3FromWbOptionValue(val);
          if (v != null) out.volumeCm3 = v;
        }
      }
    }
    walk(card.options);
    var gr = card.grouped_options || card.groupedOptions;
    if (Array.isArray(gr)) {
      for (var g = 0; g < gr.length; g++) {
        if (gr[g] && Array.isArray(gr[g].options)) walk(gr[g].options);
      }
    }
    return out;
  }

  /** WB 采集价为整数戈比；编辑页采集区按卢布整数只读展示（与入库 price.basic/product 一致） */
  function kopecksToRubDisplay(k) {
    if (k == null || k === "") return "";
    var n = Number(k);
    if (isNaN(n)) return "";
    return n / 100;
  }

  /** basket card.json 典型 URL（主机可能为 basket-01～39 等，打不开可改数字） */
  function wbCardJsonUrlGuess(nm) {
    var n = parseInt(nm, 10);
    if (isNaN(n) || n <= 0) return "";
    var vol = Math.floor(n / 100000);
    var part = Math.floor(n / 1000);
    return (
      "https://basket-12.wbcontent.net/vol" +
      vol +
      "/part" +
      part +
      "/" +
      n +
      "/info/ru/card.json"
    );
  }

  /**
   * 平台卖家编码：纯数字 = 店铺表 id + YYYYMMDD（采集入库日）+ nm_id。
   * 在「批量设置库存和价格」或本页保存价/计划库存时由服务端写入。
   */
  function isPlatformVendorCodePattern(v, nm) {
    var t = String(v || "").trim();
    if (!t || !/^\d+$/.test(t)) return false;
    var n = parseInt(nm, 10);
    if (isNaN(n) || n <= 0) return false;
    var ns = String(n);
    if (t.slice(-ns.length) !== ns) return false;
    var rest = t.slice(0, -ns.length);
    if (rest.length < 9) return false;
    var datePart = rest.slice(-8);
    var shopPart = rest.slice(0, -8);
    if (!/^\d{8}$/.test(datePart)) return false;
    if (!shopPart || !/^\d+$/.test(shopPart)) return false;
    if (parseInt(shopPart, 10) <= 0) return false;
    var y = parseInt(datePart.slice(0, 4), 10);
    var mo = parseInt(datePart.slice(4, 6), 10);
    var day = parseInt(datePart.slice(6, 8), 10);
    if (isNaN(y) || isNaN(mo) || isNaN(day)) return false;
    if (mo < 1 || mo > 12 || day < 1 || day > 31) return false;
    return true;
  }

  /** 售价（卢布）：仅保留整数，小数截断（不舍入） */
  function truncYuan(n) {
    var x = Number(n);
    if (isNaN(x) || !isFinite(x) || x <= 0) return NaN;
    return Math.floor(x);
  }

  /** WB 戈比 → 卢布整数（截断）展示串 */
  function kopecksToRubString(k) {
    if (k == null || k === "") return "";
    var n = Math.trunc(Number(k));
    if (isNaN(n) || n <= 0) return "";
    return String(Math.trunc(n / 100));
  }

  /** 卢布整数 → 戈比（保存 price.product / price.basic） */
  function rubStringToKopecksInt(rubStr) {
    var y = truncYuan(parseFloat(String(rubStr).replace(",", ".")));
    if (isNaN(y) || y <= 0) return null;
    return Math.round(y * 100);
  }

  /** 划线价与最终价（均为卢布整数）→ 折扣率整数 %（批量/兼容用） */
  function discountPercentFromStrikeFinalRub(strikeRub, finalRub) {
    var b = Number(strikeRub);
    var p = Number(finalRub);
    if (isNaN(b) || b <= 0 || isNaN(p) || p < 0) return "0";
    var pct = Math.round((1 - p / b) * 100);
    if (pct < 0) pct = 0;
    if (pct > 99) pct = 99;
    return String(pct);
  }

  /**
   * 采集区「上家参考」专用：仅由卢布划线/最终算出，与发布区折扣、默认 10% 无关；保留两位小数避免与发布整数% 撞车（如 10.03 vs 10）。
   */
  function discountPercentFromStrikeFinalRubDisplay(strikeRub, finalRub) {
    var b = Number(strikeRub);
    var p = Number(finalRub);
    if (isNaN(b) || b <= 0 || isNaN(p) || p < 0) return "";
    if (p > b * 1.0000001) return "";
    var raw = (1 - p / b) * 100;
    if (raw < 0) raw = 0;
    if (raw > 99.99) raw = 99.99;
    return raw.toFixed(2);
  }

  /**
   * 保持折扣率（整数 %）不变，由最终价（卢布整数）反推划线价。
   * 与 discountPercentFromStrikeFinalRub 对应：final = strike × (1 - pct/100) → strike ≈ final / (1 - pct/100)。
   */
  function strikeRubFromFinalAndDiscountPct(finalRub, discountPctInt) {
    var fk = Number(finalRub);
    var d = parseInt(String(discountPctInt), 10);
    if (isNaN(fk) || fk < 0) return NaN;
    if (isNaN(d) || d < 0 || d > 99) return NaN;
    if (d === 0) return fk;
    var factor = 1 - d / 100;
    if (factor <= 0) return NaN;
    var sk = Math.round(fk / factor);
    if (sk < fk) sk = fk;
    return sk;
  }

  /** 发布用：人民币划线价与最终价 → 折扣%（整数） */
  function discountPercentFromStrikeFinalCny(strikeCny, finalCny) {
    var b = Number(strikeCny);
    var p = Number(finalCny);
    if (isNaN(b) || b <= 0 || isNaN(p) || p <= 0) return "0";
    if (p > b * 1.0000001) return "0";
    var pct = Math.round((1 - p / b) * 100);
    if (pct < 0) pct = 0;
    if (pct > 99) pct = 99;
    return String(pct);
  }

  /** 发布用：最终价¥ + 折扣% → 划线价¥（两位小数） */
  function strikeCnyFromFinalAndDiscountPct(finalCny, discountPctInt) {
    var fk = Number(finalCny);
    var d = parseInt(String(discountPctInt), 10);
    if (isNaN(fk) || fk <= 0) return "";
    if (isNaN(d) || d <= 0) return fk.toFixed(2);
    if (d >= 100) return fk.toFixed(2);
    var factor = 1 - d / 100;
    if (factor <= 0) return fk.toFixed(2);
    var sk = fk / factor;
    return sk.toFixed(2);
  }

  function formatCnyFromRubInt(rubInt, rate) {
    var r = Number(rate);
    var rub = parseInt(String(rubInt), 10);
    if (isNaN(r) || r <= 0 || isNaN(rub)) return "";
    var c = rub / r;
    if (!isFinite(c)) return "";
    return c.toFixed(2);
  }

  function parseCnyInput(s) {
    var t = String(s || "").trim().replace(",", ".");
    if (t === "") return NaN;
    var x = parseFloat(t);
    return isNaN(x) ? NaN : x;
  }

  /**
   * 由 sizes_json 一行推导价格 UI：
   * - 采集区：卢布划线/最终来自 price.* 戈比；上家折扣% 仅由该两档卢布算出（discStr 两位小数），与发布区无关。
   * - 发布区：最终价¥ 优先 publish_price_cny，否则采集最终卢布÷汇率；发布折扣未保存时默认 10%（仅影响发布区三联）。
   * - 卢布旁红色¥ 仅界面换算，不落库。
   */
  function derivePriceRowUi(s) {
    var price = (s && s.price) || {};
    var strikeStr = kopecksToRubString(price.basic);
    var finalStr = kopecksToRubString(price.product);
    var sk = strikeStr !== "" ? parseInt(strikeStr, 10) : NaN;
    var fk = finalStr !== "" ? parseInt(finalStr, 10) : NaN;
    var disc = "";
    if (!isNaN(sk) && sk > 0 && !isNaN(fk) && fk >= 0) {
      disc = discountPercentFromStrikeFinalRubDisplay(sk, fk);
    }
    if (disc === "") disc = "—";
    var finalCnyStr = "";
    var ppc = s && s.publish_price_cny;
    if (ppc != null && String(ppc).trim() !== "") {
      var cnyNum = parseFloat(String(ppc).replace(",", "."));
      if (!isNaN(cnyNum) && cnyNum > 0) {
        finalCnyStr = cnyNum.toFixed(2);
      }
    }
    if (finalCnyStr === "") {
      finalCnyStr =
        finalStr !== "" && !isNaN(fk) && fk > 0 ? formatCnyFromRubInt(fk, cnyRubRate) : "";
    }
    var finalCnyNum = parseCnyInput(finalCnyStr);

    var savedBasic =
      s && s.publish_basic_cny != null && String(s.publish_basic_cny).trim() !== ""
        ? parseFloat(String(s.publish_basic_cny).replace(",", "."))
        : NaN;
    var savedDisc = NaN;
    var pdr = s && s.publish_discount_pct;
    if (pdr != null && String(pdr).trim() !== "") {
      var sd = parseInt(String(pdr), 10);
      if (!isNaN(sd) && sd >= 0 && sd <= 99) savedDisc = sd;
    }

    var DEFAULT_PUBLISH_DISCOUNT = 10;
    var publishStrikeStr = "";
    var publishDiscStr = "";
    if (!isNaN(finalCnyNum) && finalCnyNum > 0) {
      if (!isNaN(savedDisc)) {
        if (savedDisc === 0) {
          publishStrikeStr = finalCnyNum.toFixed(2);
          publishDiscStr = "";
        } else {
          publishDiscStr = String(savedDisc);
          if (!isNaN(savedBasic) && savedBasic >= finalCnyNum) {
            publishStrikeStr = savedBasic.toFixed(2);
          } else {
            publishStrikeStr = strikeCnyFromFinalAndDiscountPct(finalCnyNum, savedDisc);
          }
        }
      } else {
        publishDiscStr = String(DEFAULT_PUBLISH_DISCOUNT);
        publishStrikeStr = strikeCnyFromFinalAndDiscountPct(
          finalCnyNum,
          DEFAULT_PUBLISH_DISCOUNT
        );
      }
    }

    return {
      strikeRubStr: strikeStr,
      finalRubStr: finalStr,
      discStr: disc,
      finalCnyStr: finalCnyStr,
      publishStrikeCnyStr: publishStrikeStr,
      publishDiscStr: publishDiscStr,
    };
  }

  /**
   * 尺码行仅来自 sizes_json；不根据 price_basic/price_product 合成行。
   */
  function mergeSizesFromApiItem(it) {
    return Array.isArray(it.sizes_json) ? it.sizes_json.slice() : [];
  }

  /**
   * v4 尺码行里与商品展示/运营无关的接口技术字段：编辑页不展示，通过隐藏域随保存原样写回。
   * （含采集来的 chrt_id：他人卡片变体 ID，发布时由 WB 分配新 ID，界面不必展示）
   */
  var SIZE_ROW_UI_HIDDEN_KEYS = new Set([
    "chrt_id",
    "chrtId",
    "dtype",
    "optionId",
    "payload",
    "rank",
    "saleConditions",
    "time1",
    "time2",
    "wh",
    "publish_price_cny",
    "publish_basic_cny",
    "publish_discount_pct",
    "publish_price_rubles",
    "discount_pct",
  ]);

  /** 从 details（常为 ["41 - 26.1 cm", "26.1"]）解析开头的欧码整数，用于与 tech_size 对照提示 */
  function parseEuLeadingFromDetails(details) {
    if (details == null) return null;
    var head = "";
    if (Array.isArray(details) && details.length) head = String(details[0] || "");
    else if (typeof details === "string") head = details;
    else return null;
    head = head.trim().replace(/,/g, ".");
    var m = head.match(/^(\d{1,2}(?:\.\d+)?)\s*[-–]/);
    if (!m) m = head.match(/^(\d{1,2}(?:\.\d+)?)\b/);
    if (!m) return null;
    var n = parseFloat(m[1]);
    return isNaN(n) ? null : n;
  }

  function techSizeNumericForRow(s) {
    if (!s || typeof s !== "object") return null;
    var v =
      s.tech_size != null
        ? s.tech_size
        : s.techSize != null
          ? s.techSize
          : s.wbSize != null
            ? s.wbSize
            : null;
    if (v == null || v === "") return null;
    var n = parseFloat(String(v).replace(",", "."));
    return isNaN(n) ? null : n;
  }

  function sizeRowTechnicalSnapshot(obj) {
    if (!obj || typeof obj !== "object") return {};
    var out = {};
    SIZE_ROW_UI_HIDDEN_KEYS.forEach(function (k) {
      if (Object.prototype.hasOwnProperty.call(obj, k)) out[k] = obj[k];
    });
    return out;
  }

  /** 尺码行除 price 外、且排除接口技术键后，供界面编辑的键 */
  function sizeRowAttrKeysForUi(obj) {
    if (!obj || typeof obj !== "object") return [];
    return Object.keys(obj).filter(function (k) {
      if (k === "price") return false;
      if (SIZE_ROW_UI_HIDDEN_KEYS.has(k)) return false;
      return true;
    });
  }

  function appendSizeAttrField(container, key, value, displayMap) {
    var col = document.createElement("div");
    col.className = "col-6 col-md-4 col-lg-3 wb-size-attr-col";
    displayMap =
      displayMap && typeof displayMap === "object" && !Array.isArray(displayMap)
        ? displayMap
        : {};
    var lab = document.createElement("label");
    lab.className = "form-label small mb-0 text-muted";
    var disp =
      displayMap[key] != null ? String(displayMap[key]).trim() : "";
    if (!disp) disp = key;
    lab.textContent = disp;
    if (disp !== key) {
      var keyHint = document.createElement("span");
      keyHint.className = "text-muted fw-normal ms-1";
      keyHint.style.fontSize = "0.78rem";
      keyHint.textContent = "(" + key + ")";
      lab.appendChild(keyHint);
    }
    var ig = document.createElement("div");
    ig.className = "input-group input-group-sm";
    var v = value;
    var isObj = v !== null && typeof v === "object";
    var inp = document.createElement("input");
    inp.type = "text";
    inp.autocomplete = "off";
    inp.className =
      "form-control form-control-sm js-size-attr" + (isObj ? " font-monospace" : "");
    if (isObj) {
      try {
        inp.value = JSON.stringify(v);
      } catch (e) {
        inp.value = String(v);
      }
    } else {
      inp.value = v == null ? "" : String(v);
    }
    inp.setAttribute("data-attr-key", key);
    inp.setAttribute("data-attr-was-json", isObj ? "1" : "0");
    var rm = document.createElement("button");
    rm.type = "button";
    rm.className = "btn btn-outline-secondary px-2";
    rm.setAttribute("title", "移除此字段");
    rm.textContent = "×";
    rm.addEventListener("click", function () {
      col.remove();
    });
    ig.appendChild(inp);
    ig.appendChild(rm);
    col.appendChild(lab);
    col.appendChild(ig);
    container.appendChild(col);
  }

  function parseSizeAttrFromInput(str, preferJson) {
    var t = String(str).trim();
    if (t === "") return undefined;
    if (preferJson || t.charAt(0) === "{" || t.charAt(0) === "[") {
      try {
        return JSON.parse(t);
      } catch (e) {
        return t;
      }
    }
    if (t === "true") return true;
    if (t === "false") return false;
    if (t === "null") return null;
    if (/^-?\d+(\.\d+)?$/.test(t)) {
      var nf = parseFloat(t);
      if (!isNaN(nf)) return nf;
    }
    return t;
  }

  function wireRowPriceBand(row) {
    var strikeRubEl = row.querySelector(".js-size-strike-rub");
    var finalRubEl = row.querySelector(".js-size-final-rub");
    var discEl = row.querySelector(".js-size-discount-pct");
    var collectStrikeCnyEl = row.querySelector(".js-size-collect-strike-cny");
    var collectFinalCnyEl = row.querySelector(".js-size-collect-final-cny");
    var pubStrikeEl = row.querySelector(".js-size-publish-strike-cny");
    var pubDiscEl = row.querySelector(".js-size-publish-discount-pct");
    var finalCnyEl = row.querySelector(".js-size-final-cny");

    function syncCollectRefsFromRub() {
      var sk = parseInt(String(strikeRubEl && strikeRubEl.value).trim(), 10);
      var fk = parseInt(String(finalRubEl && finalRubEl.value).trim(), 10);
      if (discEl) {
        if (!isNaN(sk) && sk > 0 && !isNaN(fk) && fk >= 0) {
          var dRef = discountPercentFromStrikeFinalRubDisplay(sk, fk);
          discEl.value = dRef !== "" ? dRef : "—";
        } else {
          discEl.value = "—";
        }
      }
      if (collectStrikeCnyEl) {
        collectStrikeCnyEl.textContent =
          !isNaN(sk) && sk > 0
            ? "¥" + formatCnyFromRubInt(sk, cnyRubRate)
            : "";
      }
      if (collectFinalCnyEl) {
        collectFinalCnyEl.textContent =
          !isNaN(fk) && fk > 0
            ? "¥" + formatCnyFromRubInt(fk, cnyRubRate)
            : "";
      }
    }

    function finalCnyNum() {
      if (!finalCnyEl) return NaN;
      var n = parseCnyInput(finalCnyEl.value);
      return isNaN(n) || n <= 0 ? NaN : n;
    }

    function syncPublishStrikeFromFinalAndDisc() {
      if (!pubStrikeEl || !finalCnyEl) return;
      var f = finalCnyNum();
      if (isNaN(f)) return;
      var dr = pubDiscEl ? String(pubDiscEl.value).trim() : "";
      if (dr === "" || dr === "0") {
        pubStrikeEl.value = f.toFixed(2);
        return;
      }
      var d = parseInt(dr, 10);
      if (isNaN(d) || d <= 0 || d >= 100) {
        pubStrikeEl.value = f.toFixed(2);
        return;
      }
      pubStrikeEl.value = strikeCnyFromFinalAndDiscountPct(f, d);
    }

    function syncPublishDiscFromStrikeAndFinal() {
      if (!pubDiscEl || !pubStrikeEl || !finalCnyEl) return;
      var f = finalCnyNum();
      var ps = parseCnyInput(pubStrikeEl.value);
      if (isNaN(f) || isNaN(ps) || ps < f) return;
      var p = discountPercentFromStrikeFinalCny(ps, f);
      pubDiscEl.value = p === "0" ? "" : p;
    }

    function normFinalCnyBlur() {
      var n = parseCnyInput(finalCnyEl && finalCnyEl.value);
      if (!isNaN(n) && n > 0 && finalCnyEl) {
        finalCnyEl.value = n.toFixed(2);
      }
      syncCollectRefsFromRub();
      syncPublishStrikeFromFinalAndDisc();
    }

    if (pubDiscEl) {
      pubDiscEl.addEventListener("input", syncPublishStrikeFromFinalAndDisc);
      pubDiscEl.addEventListener("blur", syncPublishStrikeFromFinalAndDisc);
    }
    if (pubStrikeEl) {
      pubStrikeEl.addEventListener("blur", function () {
        var raw = String(pubStrikeEl.value || "").trim();
        if (raw === "") {
          syncPublishStrikeFromFinalAndDisc();
          return;
        }
        var v = parseCnyInput(raw);
        if (!isNaN(v) && v > 0) pubStrikeEl.value = v.toFixed(2);
        syncPublishDiscFromStrikeAndFinal();
      });
    }
    if (finalCnyEl) {
      finalCnyEl.addEventListener("input", syncPublishStrikeFromFinalAndDisc);
      finalCnyEl.addEventListener("blur", normFinalCnyBlur);
    }

    syncCollectRefsFromRub();
    if (finalCnyEl) {
      var initCny = parseCnyInput(finalCnyEl.value);
      if (!isNaN(initCny) && initCny > 0) {
        syncPublishStrikeFromFinalAndDisc();
      }
    }
  }

  /** card 是否存在有效尺码表（与发布侧判断一致） */
  function cardHasMeaningfulSizesTable(card) {
    if (!card || typeof card !== "object") return false;
    var st = card.sizes_table;
    if (!st || typeof st !== "object") return false;
    var vals = st.values;
    if (!Array.isArray(vals) || vals.length === 0) return false;
    for (var i = 0; i < vals.length; i++) {
      var v = vals[i];
      if (!v || typeof v !== "object") continue;
      var ts = v.tech_size != null ? String(v.tech_size).trim() : "";
      if (ts && ts !== "0") return true;
      if (v.details != null) {
        if (Array.isArray(v.details) && v.details.length) return true;
        if (typeof v.details === "string" && String(v.details).trim()) return true;
      }
    }
    return false;
  }

  /** 人读尺码文案；不含 chrt；'0' 视为无效（单规格占位） */
  function sizeRowMerchandisingTech(s) {
    if (!s || typeof s !== "object") return "";
    var k1 = ["name", "origName"];
    for (var a = 0; a < k1.length; a++) {
      var v = s[k1[a]];
      if (v == null) continue;
      var t = String(v).trim();
      if (t && t !== "0") return t;
    }
    var k2 = ["tech_size", "techSize", "wbSize"];
    for (var b = 0; b < k2.length; b++) {
      var v2 = s[k2[b]];
      if (v2 == null) continue;
      var t2 = String(v2).trim();
      if (t2 && t2 !== "0") return t2;
    }
    return "";
  }

  /** 仅一行且无有效尺码表、无 merch tech → 只展示价格，不写回占位尺码键 */
  function isNoSizeGridProduct(card, sizes) {
    if (!Array.isArray(sizes) || sizes.length !== 1) return false;
    if (cardHasMeaningfulSizesTable(card)) return false;
    return !sizeRowMerchandisingTech(sizes[0]);
  }

  function renderSizes(sizes, cardJson) {
    var wrap = document.getElementById("price-field-list");
    if (!wrap) return;
    if (cardJson !== undefined) cardJsonForSizesUi = cardJson;
    var card = cardJsonForSizesUi;
    wrap.innerHTML = "";
    sizesOrig = Array.isArray(sizes) ? sizes.slice() : [];
    if (!sizesOrig.length) {
      var emptyHint = document.createElement("p");
      emptyHint.className = "text-muted small mb-0 mt-2";
      emptyHint.textContent =
        "当前无尺码行（与采集数据一致）。需要时请点下方「添加规格」。";
      wrap.appendChild(emptyHint);
      var stockOnly = document.createElement("div");
      stockOnly.className = "row g-2 mt-2 align-items-end";
      stockOnly.innerHTML =
        '<div class="col-12 small fw-semibold">发布库存</div>' +
        '<div class="col-lg-auto">' +
        '<label class="form-label small mb-0" for="wb-field-pending-stock">库存（件）</label>' +
        '<div class="input-group input-group-sm">' +
        '<input type="number" min="1" step="1" class="form-control" id="wb-field-pending-stock" autocomplete="off" placeholder="999" title="计划上架库存，保存/保存并发布时写入库">' +
        "</div></div>";
      wrap.appendChild(stockOnly);
      return;
    }
    var singleNoGrid = isNoSizeGridProduct(card, sizesOrig);
    sizesOrig.forEach(function (s, idx) {
      var row = document.createElement("div");
      row.className = "row g-2 mt-2 price-size-row align-items-end";
      row.setAttribute("data-size-index", String(idx));
      var ui = derivePriceRowUi(s);
      var noGridRow = singleNoGrid;

      if (noGridRow) {
        row.setAttribute("data-wb-no-size-grid", "1");
      } else {
        row.removeAttribute("data-wb-no-size-grid");
        var dynCol = document.createElement("div");
        dynCol.className = "col-12";
        dynCol.innerHTML =
          '<label class="form-label small text-muted mb-1">尺码/库存业务字段（标签中文来自库 / DeepSeek；chrt_id、dtype、wh、payload 等接口技术项已隐藏但仍会保存）</label>' +
          '<div class="row g-2 wb-size-attrs-row"></div>' +
          '<div class="mt-1"><a href="javascript:void(0);" class="small wb-size-add-attr">+ 添加字段</a></div>';
        var attrsRow = dynCol.querySelector(".wb-size-attrs-row");
        var techSnap = sizeRowTechnicalSnapshot(s);
        var techTa = document.createElement("textarea");
        techTa.className = "d-none js-size-tech-overlay";
        techTa.setAttribute("aria-hidden", "true");
        techTa.setAttribute("tabindex", "-1");
        try {
          techTa.value = JSON.stringify(techSnap);
        } catch (e) {
          techTa.value = "{}";
        }
        dynCol.appendChild(techTa);
        var keys = sizeRowAttrKeysForUi(s).slice().sort();
        keys.forEach(function (k) {
          appendSizeAttrField(attrsRow, k, s[k], sizeAttrDisplayNames);
        });

        var euHint = parseEuLeadingFromDetails(s.details);
        var techN = techSizeNumericForRow(s);
        if (
          euHint != null &&
          techN != null &&
          Math.abs(Math.round(euHint) - Math.round(techN)) >= 1
        ) {
          var wdiv = document.createElement("div");
          wdiv.className = "alert alert-warning py-1 px-2 small mb-0 mt-2";
          wdiv.setAttribute("role", "note");
          wdiv.textContent =
            "「details」里的欧码与「tech_size」不一致：多来自 WB card 原文，不是 subject-charcs。发布时服务端 techSize 优先取 name → origName → tech_size；请核对已展示的 name/origName（若为空则以 tech_size 为准）。";
          dynCol.appendChild(wdiv);
        }

        row.appendChild(dynCol);

        dynCol.querySelector(".wb-size-add-attr").addEventListener("click", function (e) {
          e.preventDefault();
          var k = window.prompt("字段名（与 WB 接口 JSON 键名一致，如 techSize、wbSize、name）");
          if (k == null) return;
          k = String(k).trim();
          if (!k) return;
          if (k === "price") {
            window.alert("price 由下方「发布价/折扣」按整数原样写入，请勿添加同名键。");
            return;
          }
          if (SIZE_ROW_UI_HIDDEN_KEYS.has(k)) {
            window.alert(
              "该键为接口技术字段（已随 JSON 自动保存），界面不展示，无需手动添加。"
            );
            return;
          }
          var dup = false;
          attrsRow.querySelectorAll(".js-size-attr").forEach(function (el) {
            if (el.getAttribute("data-attr-key") === k) dup = true;
          });
          if (dup) {
            window.alert("该字段已存在：" + k);
            return;
          }
          appendSizeAttrField(attrsRow, k, "", sizeAttrDisplayNames);
        });
      }

      var tail = document.createElement("div");
      tail.className = "col-12";
      tail.innerHTML =
        '<div class="small text-muted mb-1">采集参考（卢布 · 上家数据，只读展示，不参与发布折扣）</div>' +
        '<div class="row g-2 align-items-end">' +
        '<div class="col-lg">' +
        '<label class="form-label">划线价格（卢布）</label>' +
        '<div class="input-group">' +
        '<span class="input-group-text">₽</span>' +
        '<input type="text" class="form-control bg-light js-size-strike-rub" readonly tabindex="-1" value="' +
        WbWebUtils.escapeAttr(ui.strikeRubStr) +
        '" autocomplete="off" title="采集入库价，只读">' +
        '<span class="input-group-text text-danger small js-size-collect-strike-cny" title="卢布换算参考，不落库"></span>' +
        '<span class="input-group-text">整数</span></div></div>' +
        '<div class="col-lg">' +
        '<label class="form-label">最终价格（卢布）</label>' +
        '<div class="input-group">' +
        '<span class="input-group-text">₽</span>' +
        '<input type="text" class="form-control bg-light js-size-final-rub" readonly tabindex="-1" value="' +
        WbWebUtils.escapeAttr(ui.finalRubStr) +
        '" autocomplete="off" title="采集入库价，只读">' +
        '<span class="input-group-text text-danger small js-size-collect-final-cny" title="卢布换算参考，不落库"></span>' +
        '<span class="input-group-text">整数</span></div></div>' +
        '<div class="col-lg">' +
        '<label class="form-label">折扣（%）<span class="text-muted small fw-normal">上家参考</span></label>' +
        '<div class="input-group">' +
        '<input type="text" class="form-control bg-light js-size-discount-pct" readonly value="' +
        WbWebUtils.escapeAttr(ui.discStr) +
        '" title="仅由采集区卢布划线÷最终换算，两位小数；与下方发布折扣、默认10%无关">' +
        '<span class="input-group-text">%</span></div></div>' +
        '<div class="col-lg-auto">' +
        '<label class="form-label invisible">del</label>' +
        '<a href="javascript:void(0);" class="h4 del-size-item text-danger" title="删除此行">' +
        '<i class="fa fa-trash"></i></a></div></div>' +
        '<div class="row g-2 align-items-end mt-2">' +
        '<div class="col-12 small fw-semibold">发布价格（人民币）</div>' +
        '<div class="col-lg">' +
        '<label class="form-label small">划线（¥）</label>' +
        '<div class="input-group input-group-sm">' +
        '<span class="input-group-text">¥</span>' +
        '<input type="number" step="0.01" min="0.01" class="form-control js-size-publish-strike-cny" value="' +
        WbWebUtils.escapeAttr(ui.publishStrikeCnyStr) +
        '" autocomplete="off" title="发布折前价，保存为 publish_basic_cny">' +
        "</div></div>" +
        '<div class="col-lg">' +
        '<label class="form-label small">折扣率（%）</label>' +
        '<div class="input-group input-group-sm">' +
        '<input type="text" class="form-control js-size-publish-discount-pct" inputmode="numeric" value="' +
        WbWebUtils.escapeAttr(ui.publishDiscStr) +
        '" autocomplete="off" placeholder="空=无折扣" title="自拟；空则发布划线=最终价">' +
        '<span class="input-group-text">%</span></div></div>' +
        '<div class="col-lg">' +
        '<label class="form-label small required">最终价（¥）— 发布按此项</label>' +
        '<div class="input-group input-group-sm">' +
        '<span class="input-group-text">¥</span>' +
        '<input type="number" step="0.01" min="0" class="form-control js-size-final-cny" value="' +
        WbWebUtils.escapeAttr(ui.finalCnyStr) +
        '" title="保存为 publish_price_cny；采集区卢布不因本项改写">' +
        "</div></div>" +
        (idx === 0
          ? '<div class="col-lg-auto">' +
            '<label class="form-label small mb-0" for="wb-field-pending-stock">库存（件）</label>' +
            '<div class="input-group input-group-sm">' +
            '<input type="number" min="1" step="1" class="form-control" id="wb-field-pending-stock" autocomplete="off" placeholder="999" title="计划上架库存，保存/保存并发布时写入库">' +
            "</div></div>"
          : "") +
        "</div>";

      row.appendChild(tail);

      wireRowPriceBand(row);
      (function (delIdx) {
        row.querySelector(".del-size-item").addEventListener("click", function () {
          sizesOrig.splice(delIdx, 1);
          renderSizes(sizesOrig);
        });
      })(idx);
      wrap.appendChild(row);
    });
  }

  function collectSizes() {
    var rows = document.querySelectorAll("#price-field-list .price-size-row");
    var out = [];
    rows.forEach(function (row) {
      var newRow = {};
      var noGrid = row.getAttribute("data-wb-no-size-grid") === "1";
      if (!noGrid) {
        var techEl = row.querySelector(".js-size-tech-overlay");
        if (techEl && String(techEl.value || "").trim()) {
          try {
            var t = JSON.parse(techEl.value);
            if (t && typeof t === "object") {
              Object.keys(t).forEach(function (k) {
                newRow[k] = t[k];
              });
            }
          } catch (e) {
            /* ignore */
          }
        }
        row.querySelectorAll(".js-size-attr").forEach(function (inp) {
          var k = inp.getAttribute("data-attr-key");
          if (!k) return;
          var raw = inp.value.trim();
          if (raw === "") return;
          var wasJson = inp.getAttribute("data-attr-was-json") === "1";
          var parsed = parseSizeAttrFromInput(raw, wasJson);
          if (parsed !== undefined) newRow[k] = parsed;
        });
      }
      newRow.price = {};
      var strikeEl = row.querySelector(".js-size-strike-rub");
      var finalEl = row.querySelector(".js-size-final-rub");
      var finalCnyEl = row.querySelector(".js-size-final-cny");
      var publishStrikeEl = row.querySelector(".js-size-publish-strike-cny");
      var publishDiscEl = row.querySelector(".js-size-publish-discount-pct");
      var strikeRub = strikeEl
        ? truncYuan(parseFloat(String(strikeEl.value).trim().replace(",", ".")))
        : NaN;
      var finalRub = finalEl
        ? truncYuan(parseFloat(String(finalEl.value).trim().replace(",", ".")))
        : NaN;
      var finalCny = finalCnyEl ? parseCnyInput(finalCnyEl.value) : NaN;
      var publishStrikeCny = publishStrikeEl ? parseCnyInput(publishStrikeEl.value) : NaN;
      var publishDiscRaw = publishDiscEl ? String(publishDiscEl.value).trim() : "";

      /**
       * 发布口径：发布区「划线¥ / 折扣率 / 最终¥」；与采集区卢布、上家折扣% 脱钩。
       */
      if (!isNaN(finalCny) && finalCny > 0) {
        newRow.publish_price_cny = Math.round(finalCny * 100) / 100;
        var d = 0;
        if (publishDiscRaw !== "" && publishDiscRaw !== "0") {
          var dp = parseInt(publishDiscRaw, 10);
          if (!isNaN(dp) && dp > 0 && dp < 100) d = dp;
        }
        var basicCny = NaN;
        if (d > 0 && d < 100) {
          if (!isNaN(publishStrikeCny) && publishStrikeCny >= finalCny) {
            basicCny = publishStrikeCny;
          } else {
            var fac0 = 1 - d / 100;
            basicCny = fac0 > 0 ? finalCny / fac0 : finalCny;
          }
        } else {
          if (!isNaN(publishStrikeCny) && publishStrikeCny > finalCny + 1e-6) {
            basicCny = publishStrikeCny;
            d = parseInt(discountPercentFromStrikeFinalCny(publishStrikeCny, finalCny), 10);
            if (isNaN(d) || d <= 0) d = 0;
            if (d >= 100) d = 0;
          } else {
            basicCny = finalCny;
            d = 0;
          }
        }
        if (isNaN(basicCny) || basicCny < finalCny) basicCny = finalCny;
        newRow.publish_basic_cny = Math.round(basicCny * 10000) / 10000;
        newRow.publish_discount_pct = d > 0 && d < 100 ? d : 0;

        // 采集卢布只读：price.* 保持上家戈比，不因发布¥反推；无采集最终卢布时（如手工新行）才用发布¥换算写戈比。
        newRow.price = {};
        if (!isNaN(finalRub) && finalRub > 0) {
          var pkCol = rubStringToKopecksInt(String(finalRub));
          if (pkCol != null) newRow.price.product = pkCol;
          if (!isNaN(strikeRub) && strikeRub > 0) {
            var bkCol = rubStringToKopecksInt(String(strikeRub));
            if (bkCol != null) newRow.price.basic = bkCol;
          }
        } else {
          var finalRubInt = Math.max(1, Math.floor(finalCny * cnyRubRate));
          var pk = rubStringToKopecksInt(String(finalRubInt));
          if (pk != null) {
            newRow.price.product = pk;
          }
          var basicRubInt = Math.max(
            finalRubInt,
            Math.ceil(newRow.publish_basic_cny * cnyRubRate - 1e-9)
          );
          var bk = rubStringToKopecksInt(String(basicRubInt));
          if (bk != null && pk != null) {
            if (bk < pk) {
              bk = pk;
            }
            newRow.price.basic = bk;
          }
        }
      } else if (!isNaN(finalRub) && finalRub > 0) {
        var pk2 = rubStringToKopecksInt(String(finalRub));
        if (pk2 != null) newRow.price.product = pk2;
        if (!isNaN(strikeRub) && strikeRub > 0) {
          var bk2 = rubStringToKopecksInt(String(strikeRub));
          if (bk2 != null) newRow.price.basic = bk2;
        }
        // 仅保存卢布戈比；卢布旁¥仅为界面参考，不把换算结果写入 publish_* 字段。
        delete newRow.publish_price_cny;
        delete newRow.publish_basic_cny;
        delete newRow.publish_discount_pct;
      } else {
        delete newRow.publish_price_cny;
        delete newRow.publish_basic_cny;
        delete newRow.publish_discount_pct;
      }
      delete newRow.publish_price_rubles;
      delete newRow.discount_pct;
      out.push(newRow);
    });
    sizesOrig = out.slice();
    return out;
  }

  var MAX_PRODUCT_IMAGES = 30;
  var MAX_PRODUCT_IMAGE_BYTES = 8 * 1024 * 1024;

  function renderImages(urls) {
    imagesList = Array.isArray(urls) ? urls.filter(Boolean).slice() : [];
    var wrap = document.getElementById("product-photo-list");
    var numEl = document.getElementById("wb-pic-num");
    if (numEl) numEl.textContent = String(imagesList.length);
    if (!wrap) return;
    wrap.innerHTML = "";
    imagesList.forEach(function (url, idx) {
      var col = document.createElement("div");
      col.className =
        "col-auto position-relative product-photo-item product-photoCss";
      col.setAttribute("data-img-index", String(idx));
      col.innerHTML =
        '<a href="' +
        WbWebUtils.escapeAttr(url) +
        '" target="_blank" rel="noopener">' +
        '<div class="avatar avatar-md avatarCss border"></div></a>' +
        '<span class="position-absolute photo-actions" style="right:5px;bottom:5px;">' +
        '<a href="javascript:void(0);" class="js-img-del" title="删除"><i class="fa fa-trash"></i></a></span>' +
        '<span class="position-absolute photo-actions" style="left:5px;bottom:5px;">' +
        '<a href="javascript:void(0);" class="js-img-up" title="前移"><i class="fa fa-arrow-up"></i></a></span>';
      var inner = col.querySelector(".avatarCss");
      if (inner) {
        inner.style.backgroundImage =
          'url("' + String(url).replace(/"/g, "\\\"") + '")';
      }
      col.querySelector(".js-img-del").addEventListener("click", function (e) {
        e.preventDefault();
        imagesList.splice(idx, 1);
        renderImages(imagesList);
      });
      col.querySelector(".js-img-up").addEventListener("click", function (e) {
        e.preventDefault();
        if (idx <= 0) return;
        var t = imagesList[idx - 1];
        imagesList[idx - 1] = imagesList[idx];
        imagesList[idx] = t;
        renderImages(imagesList);
      });
      wrap.appendChild(col);
    });

    if (imagesList.length < MAX_PRODUCT_IMAGES) {
      var addCol = document.createElement("div");
      addCol.className =
        "col-auto position-relative product-photo-item product-photoCss product-photo-add-wrap";
      var label = document.createElement("label");
      label.className =
        "uploadClickCss mb-0 border border-2 border-white rounded cursor-pointer";
      label.setAttribute("title", "添加图片（JPG / PNG / WEBP，须登录）");
      var inp = document.createElement("input");
      inp.type = "file";
      inp.accept = "image/jpeg,image/png,image/webp,.jpg,.jpeg,.png,.webp";
      inp.multiple = true;
      inp.className = "d-none";
      var plus = document.createElement("i");
      plus.className = "fa fa-plus";
      plus.setAttribute("aria-hidden", "true");
      plus.style.fontSize = "2.5rem";
      plus.style.color = "#fff";
      label.appendChild(plus);
      label.appendChild(inp);
      addCol.appendChild(label);

      inp.addEventListener("change", function () {
        if (!nmId || nmId <= 0) {
          showAlert("error", "无效的 nm_id");
          inp.value = "";
          return;
        }
        var files = inp.files;
        if (!files || !files.length) return;
        var remain = MAX_PRODUCT_IMAGES - imagesList.length;
        if (remain <= 0) {
          inp.value = "";
          return;
        }
        var slice = Array.prototype.slice.call(files, 0, remain);
        var okMime = { "image/jpeg": 1, "image/png": 1, "image/webp": 1 };
        var valid = [];
        for (var fi = 0; fi < slice.length; fi++) {
          var f = slice[fi];
          var mt = String(f.type || "").toLowerCase();
          if (mt && !okMime[mt]) {
            showAlert("error", "仅支持 JPG、PNG、WEBP：" + (f.name || ""));
            inp.value = "";
            return;
          }
          if (f.size > MAX_PRODUCT_IMAGE_BYTES) {
            showAlert("error", "单张不可超过 8MB：" + (f.name || ""));
            inp.value = "";
            return;
          }
          valid.push(f);
        }

        var uploadNext = function (ix) {
          if (ix >= valid.length) {
            showAlert("ok", "图片已上传并加入列表，请按「保存」写入 images_json。");
            return;
          }
          if (imagesList.length >= MAX_PRODUCT_IMAGES) return;
          var fd = new FormData();
          fd.append("nm_id", String(nmId));
          fd.append("file", valid[ix]);
          authFetch("/api/product-image-upload", { method: "POST", body: fd })
            .then(function (r) {
              if (r.status === 401) {
                redirectLogin();
                return Promise.reject(new Error("401"));
              }
              return r.json();
            })
            .then(function (data) {
              if (!data || !data.ok) {
                showAlert("error", (data && data.error) || "上傳失敗");
                return;
              }
              var u = data.url;
              if (!u && data.filename) {
                u =
                  "/api/product-image-file?nm_id=" +
                  encodeURIComponent(String(nmId)) +
                  "&file=" +
                  encodeURIComponent(String(data.filename));
              }
              if (u) imagesList.push(u);
              renderImages(imagesList);
              uploadNext(ix + 1);
            })
            .catch(function (e) {
              if (e && e.message === "401") return;
              showAlert("error", e.message || String(e));
            });
        };
        uploadNext(0);
        inp.value = "";
      });

      wrap.appendChild(addCol);
    }
  }

  /** 编辑页「卖家仓库」：与采集箱选择店铺时写入的 claimed_warehouse_* 一致 */
  function formatClaimedWarehouseLine(it) {
    if (!it) return "—";
    var cs = it.claim_status != null ? parseInt(String(it.claim_status), 10) : 0;
    if (isNaN(cs)) cs = 0;
    if (cs !== 1 && cs !== 2) return "未关联店铺";
    var name = it.claimed_warehouse_name != null ? String(it.claimed_warehouse_name).trim() : "";
    var wid = it.claimed_warehouse_id;
    var widStr = wid != null && String(wid).trim() !== "" ? String(wid).trim() : "";
    if (name) return widStr ? name + "（ID " + widStr + "）" : name;
    if (widStr) return "仓库 ID " + widStr;
    return "未指定卖家仓库";
  }

  function refreshClaimedWarehouseSelect(it) {
    warehouseSelectReady = false;
    var sel = document.getElementById("wb-claimed-warehouse-select");
    if (!sel) return;
    sel.removeAttribute("data-skip-wh-save");
    var cs = it.claim_status != null ? parseInt(String(it.claim_status), 10) : 0;
    if (isNaN(cs)) cs = 0;
    var sidFromItem = it.claimed_seller_sid != null ? String(it.claimed_seller_sid).trim() : "";
    var sidGlobal = globalEditSellerSid();
    /** 左侧「当前店铺」优先；否则回退商品已认领店铺 */
    var sid = sidGlobal || ((cs === 1 || cs === 2) ? sidFromItem : "");
    if (!sid) {
      sel.innerHTML = "";
      var o0 = document.createElement("option");
      o0.value = "";
      o0.textContent = formatClaimedWarehouseLine(it);
      sel.appendChild(o0);
      sel.disabled = true;
      sel.setAttribute("data-skip-wh-save", "1");
      warehouseSelectReady = true;
      return;
    }
    sel.disabled = false;
    var curWid = it.claimed_warehouse_id;
    var curWidStr = curWid != null && String(curWid).trim() !== "" ? String(curWid).trim() : "";
    var gwStr = globalEditWarehouseId();
    sel.innerHTML = '<option value="">加载中…</option>';
    authFetch("/api/user/shops/warehouses?seller_sid=" + encodeURIComponent(sid), {})
      .then(function (r) {
        if (r.status === 401) {
          redirectLogin();
          return Promise.reject(new Error("401"));
        }
        return r.json();
      })
      .then(function (data) {
        if (!data || !data.ok) {
          sel.innerHTML = "";
          var o1 = document.createElement("option");
          o1.value = "";
          o1.textContent = formatClaimedWarehouseLine(it) + "（仓库缓存加载失败，请先到全局设置同步）";
          sel.appendChild(o1);
          sel.disabled = true;
          sel.setAttribute("data-skip-wh-save", "1");
          warehouseSelectReady = true;
          return;
        }
        var arr = Array.isArray(data.warehouses) ? data.warehouses : [];
        sel.innerHTML = '<option value="">未指定</option>';
        for (var i = 0; i < arr.length; i++) {
          var w = arr[i];
          if (!w) continue;
          var id = parseInt(String(w.id), 10);
          if (isNaN(id)) continue;
          var opt = document.createElement("option");
          opt.value = String(id);
          var nm = w.name != null ? String(w.name).trim() : "";
          opt.textContent = nm || "仓库 " + id;
          sel.appendChild(opt);
        }
        if (!arr.length) {
          var o2 = document.createElement("option");
          o2.value = "";
          o2.textContent = "无可用仓库缓存（请先到全局设置同步店铺仓库信息）";
          o2.disabled = true;
          sel.insertBefore(o2, sel.firstChild);
        }
        function pickOptionValue(targetWid) {
          var tw = String(targetWid || "").trim();
          if (!tw) return false;
          for (var j = 0; j < sel.options.length; j++) {
            if (sel.options[j].value === tw) {
              sel.selectedIndex = j;
              return true;
            }
          }
          return false;
        }
        /** 优先左侧「当前仓库」，其次库内已保存仓库 */
        if (gwStr && pickOptionValue(gwStr)) {
          warehouseSelectReady = true;
          return;
        }
        if (curWidStr) {
          var match = pickOptionValue(curWidStr);
          if (!match) {
            var on = it.claimed_warehouse_name != null ? String(it.claimed_warehouse_name).trim() : "";
            var ox = document.createElement("option");
            ox.value = curWidStr;
            ox.textContent = on ? on + "（ID " + curWidStr + "）" : "仓库 ID " + curWidStr;
            sel.appendChild(ox);
            sel.value = curWidStr;
          }
        } else {
          sel.value = "";
        }
        warehouseSelectReady = true;
      })
      .catch(function (e) {
        if (e && e.message === "401") return;
        sel.innerHTML = "";
        var o3 = document.createElement("option");
        o3.value = "";
        o3.textContent = (e && e.message) || "仓库列表加载失败";
        sel.appendChild(o3);
        sel.disabled = true;
        sel.setAttribute("data-skip-wh-save", "1");
        warehouseSelectReady = true;
      });
  }

  function applyItem(it) {
    lastEditProductItem = it;
    var rCr = Number(it.cny_rub_rate);
    cnyRubRate = !isNaN(rCr) && rCr > 0 ? rCr : 11.5;
    document.getElementById("wb-header-title").textContent = it.title || "—";
    document.getElementById("wb-header-sku").textContent = String(it.nm_id || "—");
    var av = document.getElementById("wb-header-avatar");
    if (av && it.main_image) {
      av.style.backgroundImage = 'url("' + String(it.main_image).replace(/"/g, "\\\"") + '")';
    }

    currentSubjectId = it.subject_id != null ? parseInt(it.subject_id, 10) : null;
    if (isNaN(currentSubjectId)) currentSubjectId = null;
    currentSubjectParentId =
      it.subject_parent_id != null ? parseInt(it.subject_parent_id, 10) : null;
    if (isNaN(currentSubjectParentId)) currentSubjectParentId = null;
    currentEntity =
      (it.entity && String(it.entity).trim()) ||
      (it.category_name_api && String(it.category_name_api).trim()) ||
      "";

    var cat = "";
    if (it.category_display && String(it.category_display).trim()) {
      cat = String(it.category_display).trim();
    } else {
      if (it.entity) cat += it.entity;
      if (it.subject_id != null)
        cat += (cat ? " / " : "") + "subjectId=" + it.subject_id;
    }
    document.getElementById("wb-field-category").value = cat;

    refreshClaimedWarehouseSelect(it);

    primeCatalogCascade(it.subject_parent_id, it.subject_id);
    document.getElementById("wb-field-title").value = it.title || "";
    document.getElementById("wb-field-description").value = it.description || "";
    document.getElementById("wb-field-brand").value = it.brand || "";
    var vcInp = document.getElementById("wb-field-vendor-code");
    if (vcInp) {
      var vcSaved = (it.vendor_code != null && String(it.vendor_code).trim()) || "";
      if (publishedWbMode && vcSaved) {
        vcInp.value = vcSaved;
      } else {
        vcInp.value = isPlatformVendorCodePattern(vcSaved, it.nm_id) ? vcSaved : "";
      }
    }
    var cardTa = document.getElementById("wb-field-card-json");
    var cardUrlA = document.getElementById("wb-card-json-url");
    if (cardUrlA) {
      var cu = wbCardJsonUrlGuess(it.nm_id);
      if (cu) {
        cardUrlA.href = cu;
        cardUrlA.textContent = cu;
      } else {
        cardUrlA.removeAttribute("href");
        cardUrlA.textContent = "—";
      }
    }
    if (cardTa) {
      var cj = it.card_json;
      if (cj != null && typeof cj === "object") {
        try {
          cardTa.value = JSON.stringify(cj, null, 2);
        } catch (e) {
          cardTa.value = String(cj);
        }
      } else if (cj != null && String(cj).trim()) {
        cardTa.value = String(cj);
      } else {
        cardTa.value = "";
      }
    }
    var wt = document.getElementById("wb-field-weight");
    var dl = document.getElementById("wb-field-dim-length");
    var dw = document.getElementById("wb-field-dim-width");
    var dh = document.getElementById("wb-field-dim-height");
    var evDims = extractWeightVolumeFromCardJson(it.card_json);
    if (wt) {
      var wtStr = it.weight != null && String(it.weight) !== "" ? String(it.weight) : "";
      if (!wtStr || wtStr === "0" || wtStr === "0.0") {
        if (evDims.weightKg != null) wtStr = String(evDims.weightKg);
      }
      wt.value = wtStr;
    }
    if (dl) dl.value = it.dim_length != null ? String(it.dim_length) : "";
    if (dw) dw.value = it.dim_width != null ? String(it.dim_width) : "";
    if (dh) dh.value = it.dim_height != null ? String(it.dim_height) : "";
    var mergedCatalogAttrs = mergeCatalogAttrsWithCardJson(
      it.catalog_attrs_json,
      it.card_json
    );
    snapshotLoadedCatalogAttrs(mergedCatalogAttrs);
    var kvRowsDeduped = dedupeCatalogKvRows(catalogAttrsToKvRows(mergedCatalogAttrs));
    var dbSchList = normalizeCharcsSchema(it.charcs_schema_json || null);
    var catalogMaps = flattenCatalogAttrsToMaps(mergedCatalogAttrs);
    var charcDisp = it.charc_display_names || {};
    lastCharcDisplayNames =
      charcDisp && typeof charcDisp === "object" && !Array.isArray(charcDisp) ? charcDisp : {};
    lastCatalogOptionDisplayNames =
      it.catalog_option_display_names &&
      typeof it.catalog_option_display_names === "object" &&
      !Array.isArray(it.catalog_option_display_names)
        ? it.catalog_option_display_names
        : {};
    renderCatalogKvRows(
      stripPackageDimCatalogRows(kvRowsDeduped),
      lastCatalogOptionDisplayNames,
      dbSchList
    );
    function finishCharcsForm(schemaZh, schemaRu) {
      var ruMap = ruNameByCharcIdFromSchema(schemaRu);
      var schZ = schemaZh != null ? schemaZh : it.charcs_schema_json || null;
      loadPublishCharcsTemplate(
        schZ,
        ruMap,
        catalogMaps,
        it.catalog_option_display_names || {},
        kvRowsDeduped
      );
    }
    if (currentSubjectId != null && !isNaN(currentSubjectId)) {
      var cw = document.getElementById("wb-charcs-dynamic");
      if (cw) {
        cw.innerHTML =
          '<div class="text-muted small py-1">正在拉取发布属性标准（subject-charcs zh+ru）…</div>';
      }
      var base =
        "/api/wb/subject-charcs?subject_id=" + encodeURIComponent(String(currentSubjectId));
      function parseCh(resp) {
        if (resp.status === 401) {
          redirectLogin();
          return Promise.reject(new Error("401"));
        }
        return resp.json();
      }
      Promise.all([authFetch(base + "&locale=zh").then(parseCh), authFetch(base + "&locale=ru").then(parseCh)])
        .then(function (pair) {
          var dz = pair[0];
          var dr = pair[1];
          var schZh = dz && dz.ok && dz.charcs != null ? dz.charcs : null;
          var schRu = dr && dr.ok && dr.charcs != null ? dr.charcs : null;
          finishCharcsForm(schZh, schRu);
        })
        .catch(function () {
          finishCharcsForm(null, null);
        });
    } else {
      finishCharcsForm(null, null);
    }
    var ca = document.getElementById("wb-field-catalog-attrs");
    if (ca) {
      try {
        ca.value =
          mergedCatalogAttrs && typeof mergedCatalogAttrs === "object"
            ? JSON.stringify(mergedCatalogAttrs, null, 2)
            : "";
      } catch (e) {
        ca.value = "";
      }
    }
    var szDisp = it.size_attr_display_names;
    sizeAttrDisplayNames =
      szDisp && typeof szDisp === "object" && !Array.isArray(szDisp) ? szDisp : {};
    renderSizes(mergeSizesFromApiItem(it), it.card_json || null);
    var pstk = document.getElementById("wb-field-pending-stock");
    if (pstk) {
      var pv = it.pending_stock_amount;
      var pin = pv != null ? parseInt(String(pv), 10) : NaN;
      pstk.value = !isNaN(pin) && pin >= 1 ? String(pin) : "999";
    }
    var imgs = it.images_json;
    if (!Array.isArray(imgs) && it.main_image) imgs = [it.main_image];
    renderImages(Array.isArray(imgs) ? imgs : []);
    applyVideoSection(it);
  }

  function teardownWbVideoBlob() {
    if (wbVideoBlobUrl) {
      try {
        URL.revokeObjectURL(wbVideoBlobUrl);
      } catch (e) {
        /* ignore */
      }
      wbVideoBlobUrl = null;
    }
  }

  function syncVideoPrimaryWrapVisibility() {
    var p = document.getElementById("wb-video-primary");
    var v = p ? p.value : "card";
    var wCard = document.getElementById("wb-video-card-idx-wrap");
    var wUrl = document.getElementById("wb-video-url-wrap");
    var wUp = document.getElementById("wb-video-upload-wrap");
    if (wCard) wCard.classList.toggle("d-none", v !== "card");
    if (wUrl) wUrl.classList.toggle("d-none", v !== "url");
    if (wUp) wUp.classList.toggle("d-none", v !== "upload");
  }

  function fillVideoCardIndexSelect(urls) {
    var sel = document.getElementById("wb-video-card-idx");
    if (!sel) return;
    sel.innerHTML = "";
    (urls || []).forEach(function (u, i) {
      var o = document.createElement("option");
      o.value = String(i);
      var s = String(u);
      o.textContent = "链接 " + (i + 1) + "（" + s.slice(0, 40) + (s.length > 40 ? "…" : "") + "）";
      sel.appendChild(o);
    });
  }

  function setVideoCountNum(n) {
    var el = document.getElementById("wb-video-count-num");
    if (el) el.textContent = n > 0 ? "1" : "0";
  }

  function refreshWbVideoPreview() {
    var urls = lastVideoCardUrls;
    var wrap = document.getElementById("wb-video-player-wrap");
    if (!wrap) return;
    teardownWbVideoBlob();
    wrap.innerHTML = "";
    var primary = (document.getElementById("wb-video-primary") || {}).value || "card";

    function showEmpty(msg) {
      wrap.innerHTML = "";
      var p = document.createElement("p");
      p.className = "text-muted small mb-0";
      p.textContent = msg || "暂无可播放源。";
      wrap.appendChild(p);
      setVideoCountNum(0);
    }

    var video = document.createElement("video");
    video.setAttribute("controls", "controls");
    video.setAttribute("playsinline", "playsinline");
    video.className = "w-100 rounded border";
    video.style.maxHeight = "360px";

    if (primary === "card") {
      var sel = document.getElementById("wb-video-card-idx");
      var ix = sel ? parseInt(sel.value, 10) || 0 : 0;
      var u = urls && urls[ix];
      if (u) {
        video.src = u;
        wrap.appendChild(video);
        setVideoCountNum(1);
      } else {
        showEmpty("未解析到可用的 card 视频链接。");
      }
      return;
    }
    if (primary === "url") {
      var cu = String((document.getElementById("wb-video-custom-url") || {}).value || "").trim();
      if (cu) {
        video.src = cu;
        wrap.appendChild(video);
        setVideoCountNum(1);
      } else {
        showEmpty("请填写自定义视频 URL（https）。");
      }
      return;
    }
    if (primary === "upload") {
      if (!wbVideoLocalMeta.name) {
        showEmpty("请先选择文件并点击「上传」。");
        return;
      }
      wrap.appendChild(video);
      var fetchUrl =
        "/api/product-video-file?nm_id=" +
        encodeURIComponent(String(nmId)) +
        "&file=" +
        encodeURIComponent(wbVideoLocalMeta.name);
      authFetch(fetchUrl, {})
        .then(function (r) {
          if (!r.ok) throw new Error(String(r.status));
          return r.blob();
        })
        .then(function (blob) {
          wbVideoBlobUrl = URL.createObjectURL(blob);
          video.src = wbVideoBlobUrl;
          try {
            video.load();
          } catch (e2) {
            /* ignore */
          }
          setVideoCountNum(1);
        })
        .catch(function () {
          wrap.innerHTML = "";
          var pe = document.createElement("p");
          pe.className = "text-danger small mb-0";
          pe.textContent = "无法读取本地上传文件（请重新上传并确认已登录）。";
          wrap.appendChild(pe);
          setVideoCountNum(0);
        });
      return;
    }
    showEmpty();
  }

  function applyVideoSection(it) {
    teardownWbVideoBlob();
    var urls = Array.isArray(it.video_card_urls) ? it.video_card_urls.slice() : [];
    lastVideoCardUrls = urls;
    var pv =
      it.product_video_json && typeof it.product_video_json === "object" && !Array.isArray(it.product_video_json)
        ? it.product_video_json
        : {};
    var primary =
      pv.primary === "url" || pv.primary === "upload" || pv.primary === "card" ? pv.primary : "card";
    wbVideoLocalMeta.name = pv.local_name != null ? String(pv.local_name) : "";
    wbVideoLocalMeta.mime = pv.mime != null ? String(pv.mime) : "";
    var pEl = document.getElementById("wb-video-primary");
    if (pEl) pEl.value = primary;
    fillVideoCardIndexSelect(urls);
    var idx = parseInt(pv.card_index, 10);
    if (isNaN(idx) || idx < 0) idx = 0;
    var sel = document.getElementById("wb-video-card-idx");
    if (sel && sel.options.length) {
      if (idx >= sel.options.length) idx = 0;
      sel.value = String(idx);
    }
    var uEl = document.getElementById("wb-video-custom-url");
    if (uEl) uEl.value = pv.custom_url != null ? String(pv.custom_url) : "";
    var fi = document.getElementById("wb-video-file");
    if (fi) fi.value = "";
    syncVideoPrimaryWrapVisibility();
    var hint = document.getElementById("wb-video-hint");
    var parts = [];
    if (it.video_has_video_flag && !urls.length) {
      parts.push("card 中标记了 has_video，但未解析到直链（部分商品视频仅在官方环境提供）。");
    }
    if (!it.video_has_video_flag && !urls.length) {
      parts.push("未从 card / card_media 解析到视频 URL。");
    }
    if (urls.length) {
      parts.push("已解析 " + urls.length + " 条候选链接。本地上传保存在服务器 wbweb/uploads/product_videos/。");
    } else {
      parts.push("可使用自定义 URL 或本地上传（需登录）。");
    }
    if (hint) hint.textContent = parts.join("");
    refreshWbVideoPreview();
  }

  function getProductVideoJsonForSave() {
    var primaryEl = document.getElementById("wb-video-primary");
    var primary = primaryEl ? primaryEl.value : "card";
    var cardIdx = 0;
    var sel = document.getElementById("wb-video-card-idx");
    if (sel && primary === "card") cardIdx = parseInt(sel.value, 10) || 0;
    var custom = String((document.getElementById("wb-video-custom-url") || {}).value || "").trim();
    var local_name = "";
    var mime = "";
    if (primary === "upload") {
      local_name = wbVideoLocalMeta.name || "";
      mime = wbVideoLocalMeta.mime || "";
    }
    return {
      primary: primary,
      card_index: cardIdx,
      custom_url: custom,
      local_name: local_name,
      mime: mime,
    };
  }

  var autoEstimatePackageDimsTriggered = false;

  function finishAfterProductLoad() {
    var titleAuto = String(
      (document.getElementById("wb-field-title") || {}).value || ""
    ).trim();
    if (
      !autoEstimatePackageDimsTriggered &&
      titleAuto &&
      isAnyPackageDimMissing()
    ) {
      autoEstimatePackageDimsTriggered = true;
      fetchAndApplyPackageDims(titleAuto, { fromAuto: true });
    }
    if (
      location.hash === "#wb-card-json-section" ||
      location.hash === "#card-json"
    ) {
      var sec = document.getElementById("wb-card-json-section");
      if (sec) {
        setTimeout(function () {
          sec.scrollIntoView({ behavior: "smooth", block: "start" });
        }, 100);
      }
      var cjWrap = document.getElementById("wb-card-json-wrap");
      var cjBtn = document.getElementById("wb-card-json-toggle");
      if (cjWrap && cjBtn && cjWrap.classList.contains("d-none")) {
        cjWrap.classList.remove("d-none");
        cjBtn.setAttribute("aria-expanded", "true");
        cjBtn.textContent = "收起 JSON";
      }
    }
  }

  function load() {
    if (!nmId || nmId <= 0) return;

    if (publishedWbMode && publishedSellerSid && publishedSellerNmId > 0) {
      authFetch(
        "/api/wb/seller-card-for-edit?seller_sid=" +
          encodeURIComponent(publishedSellerSid) +
          "&seller_nm_id=" +
          encodeURIComponent(String(publishedSellerNmId)) +
          "&nm_id=" +
          encodeURIComponent(String(nmId)),
        {}
      )
        .then(function (r) {
          if (r.status === 401) {
            redirectLogin();
            return Promise.reject(new Error("401"));
          }
          return r.json();
        })
        .then(function (data) {
          if (!data.ok || !data.item) {
            showAlert("error", data.error || "从 Wildberries 加载商品失败");
            return;
          }
          applyItem(data.item);
          finishAfterProductLoad();
        })
        .catch(function (e) {
          if (e && e.message === "401") return;
          showAlert("error", e.message || String(e));
        });
      return;
    }

    if (publishedWbMode) {
      showAlert(
        "error",
        "已发布编辑链接不完整（缺少 seller_sid 或 seller_nm_id），请从「已发布」列表点「编辑」进入"
      );
      return;
    }

    authFetch("/api/collected-product?nm_id=" + encodeURIComponent(String(nmId)), {})
      .then(function (r) {
        if (r.status === 401) {
          redirectLogin();
          return Promise.reject(new Error("401"));
        }
        return r.json();
      })
      .then(function (data) {
        if (!data.ok || !data.item) {
          showAlert("error", data.error || "加载失败");
          return;
        }
        applyItem(data.item);
        finishAfterProductLoad();
      })
      .catch(function (e) {
        if (e && e.message === "401") return;
        showAlert("error", e.message || String(e));
      });
  }

  function buildSavePayload() {
    collectSizes();
    var vcEl = document.getElementById("wb-field-vendor-code");
    var vendorCode = vcEl ? (vcEl.value || "").trim().slice(0, 256) : "";
    var payload = {
      nm_id: nmId,
      title: (document.getElementById("wb-field-title").value || "").trim().slice(0, 500),
      description: document.getElementById("wb-field-description").value || "",
      brand: (document.getElementById("wb-field-brand").value || "").trim().slice(0, 200),
      volume: volumeCm3FromDimInputs(),
      weight: numOrNull(document.getElementById("wb-field-weight")),
      dim_length: numOrNull(document.getElementById("wb-field-dim-length")),
      dim_width: numOrNull(document.getElementById("wb-field-dim-width")),
      dim_height: numOrNull(document.getElementById("wb-field-dim-height")),
      sizes_json: sizesOrig,
      images_json: imagesList.slice(),
      subject_id: currentSubjectId,
      subject_parent_id: currentSubjectParentId,
      entity: (currentEntity || "").trim().slice(0, 200),
    };
    if (publishedWbMode && publishedSellerSid) {
      payload.seller_sid = publishedSellerSid;
    } else if (!publishedWbMode) {
      var gsSave = globalEditSellerSid();
      if (gsSave) payload.seller_sid = gsSave;
    }
    if (vendorCode) {
      payload.vendor_code = vendorCode.slice(0, 256);
    }
    var first = sizesOrig[0];
    if (first && first.price) {
      if (first.price.product != null) payload.price_product = first.price.product;
      if (first.price.basic != null) payload.price_basic = first.price.basic;
    }
    /* 戈比与 DB price_basic / price_product 一致 */
    if (useRawCatalogAttrs) {
      var caRaw = (document.getElementById("wb-field-catalog-attrs") || {}).value || "";
      caRaw = String(caRaw).trim();
      if (caRaw !== "") {
        try {
          payload.catalog_attrs_json = JSON.parse(caRaw);
        } catch (e) {
          throw new Error("类目属性 JSON 无法解析：" + (e.message || String(e)));
        }
      }
    } else {
      payload.catalog_attrs_json = buildMergedCatalogAttrsJson();
    }
    payload.product_video_json = getProductVideoJsonForSave();
    var pstkEl = document.getElementById("wb-field-pending-stock");
    if (pstkEl) {
      var rawPs = String(pstkEl.value || "").trim();
      var psn = rawPs === "" ? 999 : parseInt(rawPs, 10);
      if (isNaN(psn) || psn < 1) {
        throw new Error("库存须为 ≥1 的整数（留空则按 999）");
      }
      payload.pending_stock_amount = psn;
    }
    var whSel = document.getElementById("wb-claimed-warehouse-select");
    if (
      warehouseSelectReady &&
      whSel &&
      !whSel.disabled &&
      !whSel.getAttribute("data-skip-wh-save")
    ) {
      var wv = (whSel.value || "").trim();
      if (wv) {
        var wInt = parseInt(wv, 10);
        if (!isNaN(wInt) && wInt > 0) {
          payload.claimed_warehouse_id = wInt;
          var opts = whSel.selectedOptions;
          var lab = opts && opts[0] ? String(opts[0].textContent || "").trim() : "";
          payload.claimed_warehouse_name = lab || null;
        }
      } else {
        payload.claimed_warehouse_id = null;
        payload.claimed_warehouse_name = null;
      }
    }
    return payload;
  }

  publishedWbMode = /^(1|true|yes)$/i.test(
    String(qs("published") || "").trim()
  );
  publishedSellerSid = String(qs("seller_sid") || "").trim();
  publishedSellerNmId = parseInt(qs("seller_nm_id"), 10);
  nmId = parseInt(qs("nm_id"), 10);
  if (!nmId || nmId <= 0) {
    document.getElementById("wb-edit-meta").textContent = "缺少 nm_id 参数";
  } else if (publishedWbMode) {
    document.getElementById("wb-edit-meta").textContent =
      "已发布编辑 · 采集 nm " +
      nmId +
      " · 卖家 nm " +
      (publishedSellerNmId > 0 ? publishedSellerNmId : "?");
  } else {
    document.getElementById("wb-edit-meta").textContent = "nm_id: " + nmId;
  }

  var wbEditPublishBtn = document.getElementById("wb-edit-publish");
  if (wbEditPublishBtn && publishedWbMode) {
    wbEditPublishBtn.classList.add("d-none");
  }

  /** 已发布编辑：主操作「发布」= 一次 POST seller-card-update（表单 JSON），WB 成功后再由服务端写库 */
  var wbEditSaveBtn = document.getElementById("wb-edit-save");
  var saveBtnRestLabel = "保存";
  if (wbEditSaveBtn && publishedWbMode) {
    saveBtnRestLabel = "发布";
    wbEditSaveBtn.textContent = "发布";
    wbEditSaveBtn.setAttribute(
      "title",
      "先写入本地采集库，再向 Wildberries 提交已上架商品卡更新（卖家 nm；官方文档「Карточки товаров」编辑流程，非新建商品卡）"
    );
  }

  var catField = document.getElementById("wb-field-category");
  if (catField) {
    catField.addEventListener("click", function () {
      toggleCategoryPanel();
    });
  }

  var btnCatReset = document.getElementById("wb-category-reset");
  if (btnCatReset) {
    btnCatReset.addEventListener("click", function () {
      showCategoryPanel();
      clearCategoryUi();
      currentSubjectId = null;
      currentSubjectParentId = null;
      currentEntity = "";
      var fe = document.getElementById("wb-field-category");
      if (fe) fe.value = "";
      updateBreadcrumb();
      loadParentList();
    });
  }

  document.getElementById("wb-add-size").addEventListener("click", function (e) {
    e.preventDefault();
    var prevPstk = document.getElementById("wb-field-pending-stock");
    var keepStock = prevPstk ? String(prevPstk.value || "").trim() : "";
    collectSizes();
    sizesOrig.push({ price: {} });
    renderSizes(sizesOrig);
    var pstkNew = document.getElementById("wb-field-pending-stock");
    if (pstkNew) {
      if (keepStock) pstkNew.value = keepStock;
      else if (!String(pstkNew.value || "").trim()) pstkNew.value = "999";
    }
  });

  var rawToggle = document.getElementById("wb-charcs-raw-toggle");
  if (rawToggle) {
    rawToggle.addEventListener("click", function () {
      var wrap = document.getElementById("wb-charcs-raw-wrap");
      if (!wrap) return;
      var expanded = wrap.classList.toggle("d-none") === false;
      rawToggle.setAttribute("aria-expanded", expanded ? "true" : "false");
      useRawCatalogAttrs = expanded;
      if (expanded) {
        var ca = document.getElementById("wb-field-catalog-attrs");
        if (ca) {
          try {
            ca.value = JSON.stringify(buildMergedCatalogAttrsJson(), null, 2);
          } catch (e) {
            /* ignore */
          }
        }
      }
    });
  }

  var kvRowsHost = document.getElementById("wb-catalog-kv-rows");
  var kvAddBtn = document.getElementById("wb-catalog-kv-add");
  if (kvRowsHost) {
    kvRowsHost.addEventListener("click", function (ev) {
      var t = ev.target;
      if (t && t.classList && t.classList.contains("wb-catalog-kv-remove")) {
        ev.preventDefault();
        var row = t.closest(".wb-catalog-kv-row");
        if (row && row.parentNode === kvRowsHost) {
          row.remove();
          if (!kvRowsHost.querySelector(".wb-catalog-kv-row")) {
            if (!kvRowsHost.querySelector(".wb-catalog-kv-empty-hint")) {
              appendCatalogKvEmptyHint(kvRowsHost);
            }
          }
        }
      }
    });
  }
  if (kvAddBtn && kvRowsHost) {
    kvAddBtn.addEventListener("click", function () {
      var eh = kvRowsHost.querySelector(".wb-catalog-kv-empty-hint");
      if (eh) eh.remove();
      kvRowsHost.appendChild(
        makeCatalogKvRow("", "", catalogOptionDisplayNames, { fixedName: false }, lastCatalogCharcsMap)
      );
    });
  }

  var cjToggle = document.getElementById("wb-card-json-toggle");
  var cjWrap = document.getElementById("wb-card-json-wrap");
  if (cjToggle && cjWrap) {
    cjToggle.addEventListener("click", function () {
      var willShow = cjWrap.classList.contains("d-none");
      cjWrap.classList.toggle("d-none");
      cjToggle.setAttribute("aria-expanded", willShow ? "true" : "false");
      cjToggle.textContent = willShow ? "收起 JSON" : "展开 JSON";
    });
  }
  var cjCopy = document.getElementById("wb-card-json-copy");
  if (cjCopy) {
    cjCopy.addEventListener("click", function () {
      var ta = document.getElementById("wb-field-card-json");
      if (!ta || !String(ta.value || "").trim()) {
        showAlert("error", "暂无 card.json 内容可复制");
        return;
      }
      var txt = ta.value;
      if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(txt).then(
          function () {
            showAlert("ok", "已复制到剪贴板");
          },
          function () {
            ta.select();
            try {
              document.execCommand("copy");
              showAlert("ok", "已复制");
            } catch (e) {
              showAlert("error", "复制失败，请手动全选复制");
            }
          }
        );
      } else {
        ta.select();
        try {
          document.execCommand("copy");
          showAlert("ok", "已复制");
        } catch (e2) {
          showAlert("error", "复制失败，请手动全选复制");
        }
      }
    });
  }

  var vPri = document.getElementById("wb-video-primary");
  if (vPri) {
    vPri.addEventListener("change", function () {
      syncVideoPrimaryWrapVisibility();
      refreshWbVideoPreview();
    });
  }
  var vIdx = document.getElementById("wb-video-card-idx");
  if (vIdx) {
    vIdx.addEventListener("change", function () {
      refreshWbVideoPreview();
    });
  }
  var vUrl = document.getElementById("wb-video-custom-url");
  if (vUrl) {
    vUrl.addEventListener("input", function () {
      if ((document.getElementById("wb-video-primary") || {}).value === "url") refreshWbVideoPreview();
    });
  }
  var vUpBtn = document.getElementById("wb-video-upload-btn");
  if (vUpBtn) {
    vUpBtn.addEventListener("click", function () {
      if (!nmId || nmId <= 0) return;
      var fi = document.getElementById("wb-video-file");
      if (!fi || !fi.files || !fi.files[0]) {
        showAlert("error", "请先选择视频文件");
        return;
      }
      var fd = new FormData();
      fd.append("nm_id", String(nmId));
      fd.append("file", fi.files[0]);
      authFetch("/api/product-video-upload", { method: "POST", body: fd })
        .then(function (r) {
          if (r.status === 401) {
            redirectLogin();
            return Promise.reject(new Error("401"));
          }
          return r.json();
        })
        .then(function (data) {
          if (!data.ok) {
            showAlert("error", data.error || "上传失败");
            return;
          }
          wbVideoLocalMeta.name = data.filename || "";
          wbVideoLocalMeta.mime = data.mime || "";
          var pe = document.getElementById("wb-video-primary");
          if (pe) pe.value = "upload";
          syncVideoPrimaryWrapVisibility();
          refreshWbVideoPreview();
          showAlert("ok", "视频已上传，请保存商品信息以写入数据库。");
        })
        .catch(function (e) {
          if (e && e.message === "401") return;
          showAlert("error", e.message || String(e));
        });
    });
  }

  if (wbEditSaveBtn) {
  wbEditSaveBtn.addEventListener("click", function () {
    if (typeof console !== "undefined" && console.log) {
      console.log("[edit-save] click", {
        nm_id: nmId,
        publishedWbMode: !!publishedWbMode,
      });
    }
    if (!nmId || nmId <= 0) {
      showAlert(
        "error",
        publishedWbMode ? "缺少有效的 nm_id，无法发布" : "缺少有效的 nm_id，无法保存"
      );
      return;
    }
    var payload;
    try {
      payload = buildSavePayload();
      try {
        var _sz = Array.isArray(payload.sizes_json) ? payload.sizes_json : [];
        var _sample = _sz.slice(0, 3).map(function (s, i) {
          return {
            idx: i,
            publish_price_cny: s ? s.publish_price_cny : null,
            price_product: s && s.price ? s.price.product : null,
            price_basic: s && s.price ? s.price.basic : null,
          };
        });
        console.log("[edit-save] payload snapshot", {
          nm_id: payload.nm_id,
          sizes_count: _sz.length,
          sample_prices: _sample,
          top_price_product: payload.price_product,
          top_price_basic: payload.price_basic,
        });
      } catch (eLog) {}
    } catch (err) {
      showAlert("error", err.message || String(err));
      return;
    }
    if (wbEditSaveBtn) {
      wbEditSaveBtn.disabled = true;
      wbEditSaveBtn.textContent = publishedWbMode ? "发布中…" : "保存中…";
    }

    function finishBtn() {
      if (wbEditSaveBtn) {
        wbEditSaveBtn.disabled = false;
        wbEditSaveBtn.textContent = saveBtnRestLabel;
      }
    }

    if (
      publishedWbMode &&
      publishedSellerSid &&
      publishedSellerNmId > 0
    ) {
      var pubBody = Object.assign({}, payload, {
        seller_sid: publishedSellerSid,
        seller_nm_id: publishedSellerNmId,
        nm_id: nmId,
      });
      authFetch("/api/wb/seller-card-update", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(pubBody),
      })
        .then(function (r) {
          if (r.status === 401) {
            redirectLogin();
            return Promise.reject(new Error("401"));
          }
          return r.json();
        })
        .then(function (wbd) {
          if (!wbd || !wbd.ok) {
            showAlert(
              "error",
              (wbd && wbd.error) || "Wildberries 发布失败"
            );
            return;
          }
          if (typeof console !== "undefined" && console.log && wbd.detail) {
            console.log("[seller-card-update] detail", wbd.detail);
          }
          showAlert("ok", wbd.message || "发布完成");
        })
        .catch(function (e) {
          if (e && e.message === "401") return;
          showAlert("error", e.message || String(e));
        })
        .finally(finishBtn);
      return;
    }

    authFetch("/api/collected-product/save", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    })
      .then(function (r) {
        if (typeof console !== "undefined" && console.log) {
          console.log("[edit-save] response status", r.status);
        }
        if (r.status === 401) {
          redirectLogin();
          return Promise.reject(new Error("401"));
        }
        return r.json();
      })
      .then(function (data) {
        if (typeof console !== "undefined" && console.log) {
          console.log("[edit-save] response body", data);
        }
        if (!data.ok) {
          showAlert("error", data.error || "保存失败");
          return Promise.reject(new Error("save-fail"));
        }
        showAlert("ok", data.message || "已保存");
      })
      .catch(function (e) {
        if (e && e.message === "401") return;
        if (e && e.message === "save-fail") return;
        showAlert("error", e.message || String(e));
      })
      .finally(finishBtn);
  });
  }

  function buildEditPagePublishBody() {
    var pubSid = globalEditSellerSid();
    if (!pubSid) {
      return { err: "请先在左侧栏选择当前店铺" };
    }
    var whSel = document.getElementById("wb-claimed-warehouse-select");
    var widStr = "";
    var wname = "";
    if (whSel && !whSel.disabled && warehouseSelectReady) {
      widStr = String(whSel.value || "").trim();
      var opts = whSel.selectedOptions;
      wname = opts && opts[0] ? String(opts[0].textContent || "").trim() : "";
    }
    if (!widStr) widStr = globalEditWarehouseId();
    if (!wname) wname = globalEditWarehouseName();
    if (!widStr) {
      return { err: "请选择卖家仓库（左侧「当前仓库」或下方下拉）" };
    }
    var wInt = parseInt(widStr, 10);
    if (isNaN(wInt) || wInt <= 0) {
      return { err: "仓库无效" };
    }
    var pstkEl = document.getElementById("wb-field-pending-stock");
    var rawPs = pstkEl ? String(pstkEl.value || "").trim() : "";
    var ps = rawPs === "" ? 999 : parseInt(rawPs, 10);
    if (isNaN(ps) || ps < 1) ps = 999;
    return {
      body: {
        nm_ids: [nmId],
        seller_sid: pubSid,
        warehouse_id: wInt,
        warehouse_name: wname || null,
        pending_stock_amount: ps,
      },
    };
  }

  /** 与采集列表「发布失败」会话表一致：写入 sessionStorage，便于返回列表后在「发布失败」页签看到 */
  function editPagePublishFailRowHint() {
    var titEl = document.getElementById("wb-header-title");
    var title = titEl ? String(titEl.textContent || "").trim() : "";
    var thumb = "";
    var av = document.getElementById("wb-header-avatar");
    if (av && av.style && av.style.backgroundImage) {
      var bi = String(av.style.backgroundImage || "");
      var m = /url\s*\(\s*["']?([^"')]+)/i.exec(bi);
      if (m) thumb = String(m[1] || "").trim();
    }
    var hint = {};
    if (title) hint.title = title;
    if (thumb) hint.thumb = thumb;
    return hint;
  }

  function recordEditPagePublishFailure(reason) {
    if (!nmId || nmId <= 0) return;
    if (typeof WbPublishFailedSession === "undefined") return;
    WbPublishFailedSession.recordFailure([nmId], reason, editPagePublishFailRowHint());
  }

  function clearEditPagePublishFailureSession() {
    if (!nmId || nmId <= 0) return;
    if (typeof WbPublishFailedSession === "undefined") return;
    WbPublishFailedSession.removeNmIds([nmId]);
  }

  var wbEditPublishRestLabel = "保存并发布";
  document.getElementById("wb-edit-publish").addEventListener("click", function () {
    if (!nmId || nmId <= 0) return;
    if (publishedWbMode) return;
    if (
      !confirm(
        "将先把当前页面内容保存到采集库，再向 Wildberries 提交创建商品（content/v2/cards/upload），成功后标记本地「已发布」。若已填计划上架库存与卖家仓库，将在发布成功后写入 Marketplace 库存。\n" +
          "需所选店铺已绑定含 Content 与 Marketplace 权限的 API Token。\n" +
          "若图片较多或需轮询商品列表，可能耗时数分钟，请勿重复点击；可看终端 [wb_publish] 日志。是否继续？"
      )
    )
      return;
    var pubPack = buildEditPagePublishBody();
    if (pubPack.err) {
      showAlert("error", pubPack.err);
      return;
    }
    var payload;
    try {
      payload = buildSavePayload();
    } catch (err) {
      showAlert("error", err.message || String(err));
      return;
    }
    var pubBtn = document.getElementById("wb-edit-publish");
    if (pubBtn) {
      pubBtn.disabled = true;
      pubBtn.textContent = "保存并发布中…";
    }
    authFetch("/api/collected-product/save", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    })
      .then(function (r) {
        if (r.status === 401) {
          redirectLogin();
          return Promise.reject(new Error("401"));
        }
        return r.json();
      })
      .then(function (data) {
        if (!data || !data.ok) {
          showAlert("error", (data && data.error) || "保存失败，尚未提交发布");
          return Promise.reject(new Error("save-fail"));
        }
        var acPub = new AbortController();
        var tidPub = setTimeout(function () {
          acPub.abort();
        }, EDIT_PUBLISH_TIMEOUT_MS);
        return authFetch("/api/collected-products/publish", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(pubPack.body),
          signal: acPub.signal,
        })
          .then(function (r) {
            clearTimeout(tidPub);
            if (!r || typeof r.json !== "function") return;
            if (r.status === 401) {
              redirectLogin();
              return Promise.reject(new Error("401"));
            }
            return r.json();
          })
          .catch(function (e) {
            clearTimeout(tidPub);
            if (e && e.name === "AbortError") {
              return authFetch("/api/collected-products/mark-publish-failed", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ nm_ids: [nmId], reason: "超时失败" }),
              })
                .then(function (mr) {
                  if (mr.status === 401) {
                    redirectLogin();
                    return Promise.reject(new Error("401"));
                  }
                  return mr.json();
                })
                .then(function (md) {
                  if (!md || !md.ok) {
                    return Promise.reject(
                      new Error((md && md.error) || "标记超时失败未成功")
                    );
                  }
                  recordEditPagePublishFailure("超时失败");
                  return Promise.reject(new Error("超时失败"));
                });
            }
            return Promise.reject(e);
          });
      })
      .then(function (data) {
        if (!data) return;
        if (!data.ok) {
          var errPub =
            data.error ||
            data.message ||
            "发布失败（页面内容已保存到采集库）";
          recordEditPagePublishFailure(errPub);
          showAlert("error", errPub);
          return;
        }
        clearEditPagePublishFailureSession();
        var okMsg = data.message || "已发布";
        var wd = data.wb_details;
        if (wd && wd.length && wd[0].seller_nm_id != null) {
          okMsg += " | 卖家 nmID：" + wd[0].seller_nm_id;
        }
        if (wd && wd.length && wd[0].pending_stock_ok === true) {
          okMsg += " | 库存已提交";
        }
        showAlert("ok", okMsg);
      })
      .catch(function (e) {
        if (e && e.message === "401") return;
        if (e && e.message === "save-fail") return;
        if (e && e.message === "超时失败") {
          showAlert("error", "超时失败");
          return;
        }
        recordEditPagePublishFailure((e && e.message) || String(e));
        showAlert("error", e.message || String(e));
      })
      .finally(function () {
        if (pubBtn) {
          pubBtn.disabled = false;
          pubBtn.textContent = wbEditPublishRestLabel;
        }
      });
  });

  var btnEstPkg = document.getElementById("wb-btn-estimate-package-dims");
  if (btnEstPkg) {
    btnEstPkg.addEventListener("click", function () {
      var titEl = document.getElementById("wb-field-title");
      var t = titEl ? String(titEl.value || "").trim() : "";
      if (!t) {
        showAlert("error", "请先填写商品标题");
        return;
      }
      fetchAndApplyPackageDims(t, { fromAuto: false });
    });
  }

  if (document.documentElement.dataset.wbEditGlobalWhBound !== "1") {
    document.documentElement.dataset.wbEditGlobalWhBound = "1";
    document.addEventListener("wb-global-shop-change", function () {
      if (lastEditProductItem) refreshClaimedWarehouseSelect(lastEditProductItem);
    });
    document.addEventListener("wb-global-warehouse-change", function () {
      if (lastEditProductItem) refreshClaimedWarehouseSelect(lastEditProductItem);
    });
  }

  load();
})();
