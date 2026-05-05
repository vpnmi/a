/**
 * Qt WebEngine 下原生 <select> 可能异常撑高；统一用按钮 + 菜单替代。
 * 与 css/collected-products.css 中 .wb-simple-select 配套。
 */
(function (global) {
  "use strict";

  function bindSimpleSelect(buttonEl, menuEl) {
    if (!buttonEl || !menuEl || buttonEl.dataset.simpleBound === "1") return;
    buttonEl.dataset.simpleBound = "1";
    buttonEl.addEventListener("click", function (e) {
      e.preventDefault();
      if (buttonEl.disabled) return;
      var isOpen = !menuEl.classList.contains("d-none");
      document.querySelectorAll(".wb-simple-select-menu").forEach(function (m) {
        m.classList.add("d-none");
      });
      buttonEl.setAttribute("aria-expanded", isOpen ? "false" : "true");
      if (!isOpen) menuEl.classList.remove("d-none");
    });
    document.addEventListener("click", function (ev) {
      if (!menuEl.contains(ev.target) && ev.target !== buttonEl) {
        menuEl.classList.add("d-none");
        buttonEl.setAttribute("aria-expanded", "false");
      }
    });
  }

  /**
   * hidden + 按钮 + 菜单：点击选项写入 hidden，可选触发 change。
   * @param {object} opts hiddenId, btnId, menuId；可选 dispatchChange(默认 true)、btnDisabled()、onAfterPick(v, lb)
   */
  function bindHiddenInputMenu(opts) {
    if (!opts || !opts.hiddenId || !opts.btnId || !opts.menuId) return;
    var hid = document.getElementById(opts.hiddenId);
    var btn = document.getElementById(opts.btnId);
    var menu = document.getElementById(opts.menuId);
    if (!hid || !btn || !menu || menu.dataset.wbHiddenPickBound === "1") return;
    menu.dataset.wbHiddenPickBound = "1";
    bindSimpleSelect(btn, menu);
    menu.addEventListener("click", function (e) {
      var it = e.target && e.target.closest ? e.target.closest("button.wb-simple-option[data-value]") : null;
      if (!it) return;
      e.preventDefault();
      if (typeof opts.btnDisabled === "function" && opts.btnDisabled()) return;
      var v = String(it.getAttribute("data-value") || "").trim();
      var lb = String(it.getAttribute("data-label") || "").trim() || v;
      hid.value = v;
      btn.textContent = lb;
      menu.classList.add("d-none");
      if (opts.dispatchChange !== false) {
        hid.dispatchEvent(new Event("change", { bubbles: true }));
      }
      if (typeof opts.onAfterPick === "function") opts.onAfterPick(v, lb);
    });
  }

  global.WbSimpleSelect = {
    bindSimpleSelect: bindSimpleSelect,
    bindHiddenInputMenu: bindHiddenInputMenu,
  };
})(typeof window !== "undefined" ? window : this);
