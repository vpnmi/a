/**
 * 超级管理员身份切换（impersonation）UI —— 侧栏下拉版。
 *
 * - 普通用户：什么都不做。
 * - 超管：在左侧栏"当前店铺"上方显示「切换身份」下拉，列出所有用户；
 *   选中即 localStorage 写 impersonate uid + 刷新父窗口（Vue SPA 整体重建侧栏/内容）。
 * - 选"我自己（管理员本人）"则清 impersonate。
 *
 * 工作位置：
 *   · Vue SPA（/app/*）→ WbShellLayout onMounted 动态 inject 本脚本 → 操作 Vue 侧栏
 *   · 独立 HTML 页面 → 本脚本已被页面直接 <script> 引入 → 操作自身侧栏
 *   · 被 iframe 嵌套的页面 → 若父文档已有 slot 就跳过（父窗口版负责），否则也自己建
 */
(function () {
  "use strict";

  var SLOT_ID = "wb-sidebar-impersonate-field";
  var BTN_ID = "wb-sidebar-impersonate-btn";
  var MENU_ID = "wb-sidebar-impersonate-menu";
  var HID_ID = "wb-sidebar-impersonate-uid";

  function esc(s) {
    var map = { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" };
    return String(s == null ? "" : s).replace(/[&<>"']/g, function (c) { return map[c]; });
  }

  /**
   * 定位要操作的 document：
   *   优先 self，回退 parent（iframed 页但父层有 slot 时）。
   *   若 parent 里有 slot 且**已经初始化过**（wbAiInited=1）→ 返回 null（让父层负责，本实例跳过）
   */
  function pickTargetDoc() {
    // self 文档有 slot → 自己负责
    if (document.getElementById(SLOT_ID)) return document;
    // parent 有 slot → 让父层负责
    try {
      if (window.parent && window.parent !== window) {
        var pdoc = window.parent.document;
        if (pdoc && pdoc.getElementById(SLOT_ID)) return null;
      }
    } catch (e) { /* 跨域：当作无 parent */ }
    return null;
  }

  function injectAdminTagStyle(targetDoc) {
    if (targetDoc.getElementById("wb-ai-admin-tag-style")) return;
    var s = targetDoc.createElement("style");
    s.id = "wb-ai-admin-tag-style";
    s.textContent =
      ".wb-ai-admin-tag{display:inline-block;background:#facc15;color:#3b2a6b;" +
      "font-weight:700;border-radius:6px;padding:0 6px;font-size:10px;margin-left:4px;" +
      "line-height:1.4;vertical-align:middle;}" +
      "#" + SLOT_ID + ".wb-ai-impersonating #" + BTN_ID + "{" +
      "background:#fef3c7;border-color:#fbbf24;color:#78350f;font-weight:600;}";
    targetDoc.head.appendChild(s);
  }

  function buildUserOptions(targetDoc, whoami, users) {
    var menu = targetDoc.getElementById(MENU_ID);
    if (!menu) return;
    var curImp = (whoami.impersonating && Number(whoami.impersonating.id)) || 0;
    var rows = [
      '<li><button type="button" class="wb-simple-option" data-value="0" data-label="我自己（管理员本人）">' +
      '我自己（管理员本人）</button></li>',
    ];
    users.forEach(function (u) {
      var uid = Number(u.id);
      if (!uid) return;
      var name = u.display_name || u.username || ("uid=" + uid);
      var label = name + (u.username && u.username !== name ? " (" + u.username + ")" : "");
      rows.push(
        '<li><button type="button" class="wb-simple-option" data-value="' + uid +
        '" data-label="' + esc(label) + '">' + esc(label) + "</button></li>"
      );
    });
    menu.innerHTML = rows.join("");
    // 标注当前选中
    var curMatch = menu.querySelector('button.wb-simple-option[data-value="' + curImp + '"]');
    if (curMatch) curMatch.classList.add("active");
  }

  function setSelectedDisplay(targetDoc, whoami) {
    var btn = targetDoc.getElementById(BTN_ID);
    var hid = targetDoc.getElementById(HID_ID);
    var slot = targetDoc.getElementById(SLOT_ID);
    if (!btn) return;
    var curImp = (whoami.impersonating && Number(whoami.impersonating.id)) || 0;
    var label;
    if (curImp) {
      label =
        (whoami.impersonating.display_name || whoami.impersonating.username || ("uid=" + curImp));
      if (slot) slot.classList.add("wb-ai-impersonating");
    } else {
      label = "我自己（管理员本人）";
      if (slot) slot.classList.remove("wb-ai-impersonating");
    }
    btn.textContent = label;
    if (hid) hid.value = String(curImp);
  }

  function reloadTopOrParent(targetDoc) {
    // 优先 targetDoc 所在窗口重建（它就是 Vue SPA / 顶层页）
    try {
      var w = targetDoc.defaultView;
      if (w && w !== window) {
        w.location.reload();
        return;
      }
    } catch (e) {}
    try {
      if (window.parent && window.parent !== window) {
        window.parent.location.reload();
        return;
      }
    } catch (e) {}
    location.reload();
  }

  function bindSlotBehavior(targetDoc, whoami) {
    var slot = targetDoc.getElementById(SLOT_ID);
    if (!slot) return;
    if (slot.dataset.wbAiInited === "1") return;
    slot.dataset.wbAiInited = "1";

    injectAdminTagStyle(targetDoc);
    slot.classList.remove("d-none");

    setSelectedDisplay(targetDoc, whoami);

    var btn = targetDoc.getElementById(BTN_ID);
    var menu = targetDoc.getElementById(MENU_ID);
    if (!btn || !menu) return;

    // 打开/关闭菜单
    btn.addEventListener("click", function (ev) {
      ev.stopPropagation();
      ev.preventDefault();
      var shown = !menu.classList.contains("d-none");
      menu.classList.toggle("d-none", shown);
      btn.setAttribute("aria-expanded", shown ? "false" : "true");
    });
    targetDoc.addEventListener("click", function () {
      menu.classList.add("d-none");
      btn.setAttribute("aria-expanded", "false");
    });

    // 拉用户列表（异步，先展示一个占位选项）
    var opts = { method: "GET", headers: {} };
    if (typeof window.WbSession !== "undefined") opts = window.WbSession.withAuth(opts);
    fetch("/api/admin/users", opts)
      .then(function (r) { return r.json(); })
      .then(function (data) {
        if (!data || !data.ok) return;
        buildUserOptions(targetDoc, whoami, data.users || []);
      })
      .catch(function () { /* 静默 */ });

    // 委托点击选项
    menu.addEventListener("click", function (ev) {
      var opt = ev.target && ev.target.closest ? ev.target.closest("button.wb-simple-option[data-value]") : null;
      if (!opt) return;
      ev.preventDefault();
      ev.stopPropagation();
      var uid = parseInt(opt.getAttribute("data-value") || "0", 10) || 0;
      try {
        if (uid <= 0) window.WbSession.clearImpersonate();
        else window.WbSession.setImpersonate(uid);
      } catch (e) {}
      menu.classList.add("d-none");
      reloadTopOrParent(targetDoc);
    });
  }

  function init() {
    if (typeof window.WbSession === "undefined" || !window.WbSession.get()) return;
    var targetDoc = pickTargetDoc();
    if (!targetDoc) return; // 没找到 slot，或父层已就绪：跳过本实例

    var opts = { method: "GET", headers: {} };
    if (typeof window.WbSession !== "undefined") opts = window.WbSession.withAuth(opts);
    fetch("/api/admin/whoami", opts)
      .then(function (r) { return r.json(); })
      .then(function (d) {
        if (!d || !d.ok || !d.admin) return; // 非超管 → 侧栏插槽保持 d-none
        bindSlotBehavior(targetDoc, d);
      })
      .catch(function () { /* 接口缺失/无登录 → 安静失败 */ });
  }

  // 页面刚加载时侧栏 HTML 可能还没注入（Vue 渲染 + app-sidebar.js mount），延后一点
  function deferredInit() {
    // 等 100ms 让侧栏 mount；若仍未 ready 再尝试一次 500ms
    setTimeout(function () {
      if (pickTargetDoc()) init();
      else setTimeout(init, 500);
    }, 100);
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", deferredInit);
  } else {
    deferredInit();
  }
})();
