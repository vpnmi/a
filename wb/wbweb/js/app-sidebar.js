/**
 * 共享左侧主导航：内嵌 HTML 写入 #wb-sidebar-nav-mount（不 fetch partials，避免公网/代理下请求挂起导致侧栏空白）。
 * 底部 #wb-nav-auth-host 保留在各页面 HTML 中，便于 nav-auth.js 与异步加载无竞态。
 * 若改菜单结构，请同步更新 partials/app-sidebar-inner.html（供人工对照或文档）。
 */
(function () {
  "use strict";

  var SIDEBAR_INNER_HTML = [
    '<div class="wb-sidebar-brand px-3 py-4 border-bottom">',
    '  <span class="fw-semibold text-dark">WB 采集台</span>',
    "</div>",
    '<div class="wb-sidebar-global-shop px-3 py-2 border-bottom">',
    '  <div class="wb-global-shop-field wb-sidebar-impersonate-field d-none" id="wb-sidebar-impersonate-field">',
    '    <div class="small text-muted mb-1">切换身份 <span class="wb-ai-admin-tag">超管</span></div>',
    '    <input type="hidden" id="wb-sidebar-impersonate-uid" value="" />',
    '    <div class="wb-simple-select" style="min-width: 0">',
    '      <button type="button" id="wb-sidebar-impersonate-btn" class="btn btn-sm btn-outline-secondary w-100 text-start" aria-expanded="false">',
    "        我自己（管理员本人）",
    "      </button>",
    '      <ul id="wb-sidebar-impersonate-menu" class="wb-simple-select-menu d-none">',
    '        <li><button type="button" class="wb-simple-option" data-value="0" data-label="我自己（管理员本人）">我自己（管理员本人）</button></li>',
    "      </ul>",
    "    </div>",
    "  </div>",
    '  <div class="wb-global-shop-field">',
    '    <div class="small text-muted mb-1">当前店铺</div>',
    '    <input type="hidden" id="wb-global-shop-sid" value="" />',
    '    <div class="wb-simple-select" style="min-width: 0">',
    '      <button type="button" id="wb-global-shop-btn" class="btn btn-sm btn-outline-secondary w-100 text-start" aria-expanded="false">',
    "        请选择店铺",
    "      </button>",
    '      <ul id="wb-global-shop-menu" class="wb-simple-select-menu d-none">',
    '        <li>',
    '          <button type="button" class="wb-simple-option" data-value="" data-label="请选择店铺">请选择店铺</button>',
    "        </li>",
    "      </ul>",
    "    </div>",
    "  </div>",
    '  <div class="wb-global-shop-field">',
    '    <div class="small text-muted mb-1">当前仓库</div>',
    '    <input type="hidden" id="wb-global-warehouse-id" value="" />',
    '    <div class="wb-simple-select" style="min-width: 0">',
    '      <button type="button" id="wb-global-warehouse-btn" class="btn btn-sm btn-outline-secondary w-100 text-start" aria-expanded="false" disabled>',
    "        请先选择店铺",
    "      </button>",
    '      <ul id="wb-global-warehouse-menu" class="wb-simple-select-menu d-none">',
    "        <li>",
    '          <button type="button" class="wb-simple-option" data-value="" data-label="未指定（发布时手动选择）">未指定（发布时手动选择）</button>',
    "        </li>",
    "      </ul>",
    "    </div>",
    "  </div>",
    "</div>",
    '<nav class="wb-sidebar-page-nav nav flex-column py-3 px-2 flex-grow-1">',
    '  <a class="nav-link wb-nav-link" href="selection-market.html">',
    '    <i class="fa fa-shopping-bag me-2" aria-hidden="true"></i>选品市场',
    "  </a>",
    '  <a class="nav-link wb-nav-link" href="collected-products.html">',
    '    <i class="fa fa-cubes me-2" aria-hidden="true"></i>采集发布',
    "  </a>",
    '  <a class="nav-link wb-nav-link" href="dashboard.html">',
    '    <i class="fa fa-tachometer me-2" aria-hidden="true"></i>数据看板',
    "  </a>",
    '  <a class="nav-link wb-nav-link" href="all-products.html">',
    '    <i class="fa fa-th-list me-2" aria-hidden="true"></i>商品管理',
    "  </a>",
    '  <a class="nav-link wb-nav-link" href="fbs-orders.html">',
    '    <i class="fa fa-truck me-2" aria-hidden="true"></i>订单管理',
    "  </a>",
    '  <a class="nav-link wb-nav-link" href="settings.html">',
    '    <i class="fa fa-cog me-2" aria-hidden="true"></i>全局设置',
    "  </a>",
    "</nav>",
  ].join("");

  function currentPageFile() {
    var p = (location.pathname || "").replace(/\\/g, "/");
    var i = p.lastIndexOf("/");
    var name = i >= 0 ? p.slice(i + 1) : p;
    return (name || "").trim() || "collected-products.html";
  }

  function isEmbedShell() {
    try {
      if (document.documentElement.classList.contains("wb-embed-shell")) return true;
      if (sessionStorage.getItem("wb_embed_shell") === "1") return true;
    } catch (e) {}
    return false;
  }

  /** 在 app.html 的 #wb-content-frame 或 Vue SPA 的 .wb-spa-legacy-frame 内：父窗口侧栏已有选店，勿再 relocate */
  function isInsideAppShellFrame() {
    try {
      var fe = window.frameElement;
      if (!fe) return false;
      if (fe.id === "wb-content-frame") return true;
      return !!(fe.classList && fe.classList.contains("wb-spa-legacy-frame"));
    } catch (e) {
      return false;
    }
  }

  /** wb_embed 下侧栏改为页面顶部横条（CSS），店铺与导航均保留在 #wb-sidebar-nav-mount，不再迁入 main。 */
  function relocateGlobalShopToMainToolbar() {
    if (isInsideAppShellFrame()) return;
  }

  /** 内嵌 Qt 时首屏带 wb_embed=1，站内 a 默认无 query；统一补上以免下一页丢失横条布局标记 */
  function appendEmbedQueryToNavLinks(mount) {
    if (isInsideAppShellFrame()) return;
    var need = false;
    try {
      need =
        document.documentElement.classList.contains("wb-embed-shell") ||
        sessionStorage.getItem("wb_embed_shell") === "1" ||
        /[?&]wb_embed=1(?:&|$)/.test(location.search || "");
    } catch (e) {
      return;
    }
    if (!need) return;
    mount.querySelectorAll("a.wb-nav-link[href]").forEach(function (a) {
      var raw = (a.getAttribute("href") || "").trim();
      if (!raw || /^[a-z][a-z0-9+.-]*:/i.test(raw)) return;
      var pathOnly = raw.split("#")[0].split("?")[0];
      if (!pathOnly) return;
      a.setAttribute("href", pathOnly + "?wb_embed=1");
    });
  }

  function markActive(mount, optPageFile) {
    var file =
      optPageFile != null && String(optPageFile).length
        ? String(optPageFile)
        : currentPageFile();
    if (file === "app.html") file = "selection-market.html";
    /** 编辑页归入「采集发布」高亮 */
    var activeHref =
      file === "edit-product.html"
        ? "collected-products.html"
        : file;
    var links = mount.querySelectorAll("a.wb-nav-link[href]");
    links.forEach(function (a) {
      a.classList.remove("active");
      a.removeAttribute("aria-current");
    });
    links.forEach(function (a) {
      var href = (a.getAttribute("href") || "").split("?")[0].split("#")[0];
      if (href === activeHref) {
        a.classList.add("active");
        a.setAttribute("aria-current", "page");
      }
    });
  }

  function syncShellFrameNav() {
    if (currentPageFile() !== "app.html") return;
    var frame = document.getElementById("wb-content-frame");
    var mount = document.getElementById("wb-sidebar-nav-mount");
    if (!frame || !mount) return;
    var p = "";
    try {
      p = (frame.contentWindow.location.pathname || "").split("/").pop() || "";
    } catch (e) {
      return;
    }
    if (!p || !/\.html$/i.test(p)) p = "selection-market.html";
    markActive(mount, p);
  }

  function injectSidebar() {
    var mount = document.getElementById("wb-sidebar-nav-mount");
    if (!mount) return;
    mount.innerHTML = SIDEBAR_INNER_HTML;
    appendEmbedQueryToNavLinks(mount);
    markActive(mount);
    if (currentPageFile() === "app.html") {
      mount.querySelectorAll("a.wb-nav-link[href]").forEach(function (a) {
        a.setAttribute("target", "wb-content");
      });
      var frame = document.getElementById("wb-content-frame");
      if (frame) {
        frame.addEventListener("load", syncShellFrameNav);
        setTimeout(syncShellFrameNav, 0);
      }
    }
    relocateGlobalShopToMainToolbar();
    if (typeof WbGlobalShop !== "undefined" && typeof WbGlobalShop.mountFromSidebar === "function") {
      WbGlobalShop.mountFromSidebar();
    } else {
      document.dispatchEvent(
        new CustomEvent("wb-global-shop-ready", { detail: { seller_sid: "" } })
      );
    }
    if (typeof WbGlobalWarehouse !== "undefined" && typeof WbGlobalWarehouse.mountFromSidebar === "function") {
      WbGlobalWarehouse.mountFromSidebar();
    }
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", injectSidebar);
  } else {
    injectSidebar();
  }
})();
