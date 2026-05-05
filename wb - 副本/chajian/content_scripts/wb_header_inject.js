/* global chrome */
(function () {
  const BTN_WRAP_ID = "wb-chajian-header-entry";
  const OVERLAY_ID = "wb-chajian-panel-overlay";

  function findHeaderWrap() {
    return document.querySelector("div.header__wrap.hide-mobile");
  }

  function removeOverlay() {
    const el = document.getElementById(OVERLAY_ID);
    if (el) el.remove();
  }

  function isOverlayOpen() {
    return Boolean(document.getElementById(OVERLAY_ID));
  }

  function openPanel() {
    if (isOverlayOpen()) {
      removeOverlay();
      return;
    }

    const overlay = document.createElement("div");
    overlay.id = OVERLAY_ID;
    overlay.setAttribute("data-wb-chajian-overlay", "1");
    overlay.style.cssText = [
      "position:fixed",
      "inset:0",
      "z-index:2147483646",
      "background:rgba(0,0,0,.4)",
      "display:flex",
      "justify-content:flex-end",
      "align-items:flex-start",
      "padding:56px 12px 12px",
      "box-sizing:border-box",
    ].join(";");

    const box = document.createElement("div");
    box.style.cssText = [
      "position:relative",
      "width:min(380px,calc(100vw - 24px))",
      "max-height:calc(100vh - 72px)",
      "background:#fff",
      "border-radius:12px",
      "box-shadow:0 8px 32px rgba(0,0,0,.25)",
      "overflow:hidden",
      "display:flex",
      "flex-direction:column",
    ].join(";");

    const bar = document.createElement("div");
    bar.style.cssText = [
      "display:flex",
      "align-items:center",
      "justify-content:space-between",
      "padding:10px 12px",
      "border-bottom:1px solid #eee",
      "font:600 14px system-ui,sans-serif",
      "color:#333",
    ].join(";");
    bar.textContent = "WB 采集 / 发布";

    const closeBtn = document.createElement("button");
    closeBtn.type = "button";
    closeBtn.textContent = "关闭";
    closeBtn.style.cssText =
      "border:0;background:#f0f0f0;padding:6px 12px;border-radius:8px;cursor:pointer;font-size:13px;";
    closeBtn.addEventListener("click", (e) => {
      e.stopPropagation();
      removeOverlay();
    });

    bar.appendChild(closeBtn);

    const iframe = document.createElement("iframe");
    iframe.title = "WB 采集发布";
    iframe.src = chrome.runtime.getURL("popup.html");
    iframe.style.cssText = "width:100%;height:min(560px,calc(100vh - 120px));border:0;display:block;";

    box.appendChild(bar);
    box.appendChild(iframe);
    overlay.appendChild(box);

    overlay.addEventListener("click", (e) => {
      if (e.target === overlay) removeOverlay();
    });

    document.documentElement.appendChild(overlay);
  }

  function createEntry() {
    const wrap = document.createElement("div");
    wrap.id = BTN_WRAP_ID;
    wrap.className = "simple-menu__item j-wb-chajian-assistant";
    wrap.setAttribute("data-testid", "wb-chajian-assistant");

    const link = document.createElement("span");
    link.className = "simple-menu__link j-wb-chajian-assistant-link";
    link.setAttribute("role", "button");
    link.tabIndex = 0;
    link.textContent = "WB助手";
    link.style.cssText = [
      "cursor:pointer",
      "user-select:none",
      "white-space:nowrap",
      "padding:0 10px",
      "font:14px system-ui,sans-serif",
    ].join(";");

    function activate(e) {
      e.preventDefault();
      e.stopPropagation();
      openPanel();
    }

    link.addEventListener("click", activate);
    link.addEventListener("keydown", (e) => {
      if (e.key === "Enter" || e.key === " ") {
        e.preventDefault();
        activate(e);
      }
    });

    wrap.appendChild(link);
    return wrap;
  }

  function inject() {
    if (document.getElementById(BTN_WRAP_ID)) return;

    const headerWrap = findHeaderWrap();
    if (!headerWrap) return;

    const entry = createEntry();

    const currency = headerWrap.querySelector(
      '[data-testid="currency-change-popup"], .header__currency.j-b-header-country, .simple-menu__item.header__currency'
    );

    if (currency && currency.parentNode === headerWrap) {
      headerWrap.insertBefore(entry, currency);
    } else {
      headerWrap.appendChild(entry);
    }
  }

  let scheduled = false;
  function scheduleInject() {
    if (scheduled) return;
    scheduled = true;
    requestAnimationFrame(() => {
      scheduled = false;
      inject();
    });
  }

  const mo = new MutationObserver(scheduleInject);
  mo.observe(document.documentElement, { childList: true, subtree: true });

  scheduleInject();
})();
