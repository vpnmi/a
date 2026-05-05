/**
 * 列表商品缩略图：悬停放大（精细指针）、触屏点击全屏层关闭（与商品管理/选品市场/采集发布共用）。
 * 依赖：WbWebUtils（可选，本文件不直接引用）；样式见 collected-products.css
 */
(function () {
  "use strict";

  var thumbHoverHideTid = null;
  /** Qt WebEngine：原生 select 的系统下拉层下，事件仍可能落到下层缩略图，需临时抑制悬停放大 */
  var wbNativeSelectPointerDown = false;

  function canHoverThumbZoom() {
    try {
      if (window.__WB_QT_DESKTOP_EMBED__ === true) return true;
    } catch (e1) {
      /* ignore */
    }
    try {
      return window.matchMedia && window.matchMedia("(hover: hover) and (pointer: fine)").matches;
    } catch (e0) {
      return false;
    }
  }

  /**
   * 数据分析标题悬停：Qt WebEngine 常把 (pointer: fine) 判为 false，且 __WB_QT_DESKTOP_EMBED__
   * 可能在首屏脚本之后才注入；此处放宽，避免永远不触发预览。
   */
  function canShowDaTitleHoverPreview() {
    try {
      if (window.__WB_QT_DESKTOP_EMBED__ === true) return true;
    } catch (e0) {
      /* ignore */
    }
    if (canHoverThumbZoom()) return true;
    try {
      if (window.matchMedia && window.matchMedia("(any-hover: hover)").matches) return true;
    } catch (e1) {
      /* ignore */
    }
    try {
      if (typeof navigator !== "undefined" && Number(navigator.maxTouchPoints || 0) === 0) return true;
    } catch (e2) {
      /* ignore */
    }
    return true;
  }

  function isThumbHoverSuppressedByOpenUI() {
    if (wbNativeSelectPointerDown) return true;
    try {
      var ae = document.activeElement;
      if (ae && String(ae.tagName || "").toUpperCase() === "SELECT") return true;
    } catch (e0) {
      /* ignore */
    }
    if (document.querySelector(".wb-simple-select-menu:not(.d-none)")) return true;
    if (document.querySelector(".dropdown-menu.show")) return true;
    if (document.querySelector(".modal.show")) return true;
    var cat = document.getElementById("sm-cat-panel");
    if (cat && !cat.classList.contains("d-none")) return true;
    var tagLy = document.getElementById("wb-all-tag-layers");
    if (tagLy && tagLy.firstElementChild) return true;
    return false;
  }

  function cancelHideThumbHoverPreview() {
    if (thumbHoverHideTid) {
      window.clearTimeout(thumbHoverHideTid);
      thumbHoverHideTid = null;
    }
  }

  function hideThumbHoverPreview() {
    cancelHideThumbHoverPreview();
    var pop = document.getElementById("wb-product-thumb-hover-preview");
    if (pop) {
      pop.classList.remove("is-visible");
      pop.setAttribute("aria-hidden", "true");
      var fb = pop.querySelector(".wb-thumb-hover-url-fallback");
      if (fb) {
        fb.setAttribute("hidden", "");
        fb.textContent = "";
      }
      var im = pop.querySelector("img");
      if (im) im.style.display = "";
    }
  }

  function scheduleHideThumbHoverPreview() {
    cancelHideThumbHoverPreview();
    thumbHoverHideTid = window.setTimeout(hideThumbHoverPreview, 80);
  }

  function ensureThumbHoverPop() {
    var pop = document.getElementById("wb-product-thumb-hover-preview");
    if (pop) return pop;
    pop = document.createElement("div");
    pop.id = "wb-product-thumb-hover-preview";
    pop.setAttribute("aria-hidden", "true");
    var im = document.createElement("img");
    im.alt = "";
    pop.appendChild(im);
    document.body.appendChild(pop);
    pop.addEventListener("pointerenter", cancelHideThumbHoverPreview);
    pop.addEventListener("pointerleave", scheduleHideThumbHoverPreview);
    return pop;
  }

  /** 图片加载失败时在浮层内展示 URL（旧版浮层无此节点，首次用时创建） */
  function ensureUrlFallbackEl(pop) {
    var el = pop.querySelector(".wb-thumb-hover-url-fallback");
    if (!el) {
      el = document.createElement("div");
      el.className = "wb-thumb-hover-url-fallback";
      el.setAttribute("hidden", "");
      pop.appendChild(el);
    }
    return el;
  }

  function positionThumbHoverPreview(pop, anchorRect) {
    var pad = 8;
    var vw = window.innerWidth;
    var vh = window.innerHeight;
    var pr = pop.getBoundingClientRect();
    var w = pr.width;
    var h = pr.height;
    if (w < 12 || h < 12) {
      w = 280;
      h = 360;
    }
    var x = anchorRect.right + pad;
    var y = anchorRect.top;
    if (x + w > vw - pad) {
      x = anchorRect.left - w - pad;
    }
    if (x < pad) x = pad;
    if (y + h > vh - pad) {
      y = vh - h - pad;
    }
    if (y < pad) y = pad;
    pop.style.left = x + "px";
    pop.style.top = y + "px";
  }

  function previewSrcFromListThumb(imgEl) {
    var raw = (imgEl && imgEl.getAttribute && imgEl.getAttribute("src")) || "";
    try {
      if (window.WbWebUtils && typeof window.WbWebUtils.wbBasketImageUrlForHover === "function") {
        return window.WbWebUtils.wbBasketImageUrlForHover(raw);
      }
    } catch (e0) {
      /* ignore */
    }
    return raw;
  }

  function showThumbHoverPreview(imgEl, anchorRect) {
    cancelHideThumbHoverPreview();
    var pop = ensureThumbHoverPop();
    var inner = pop.querySelector("img");
    inner.onload = null;
    inner.alt = imgEl.getAttribute("alt") || "";
    inner.src = previewSrcFromListThumb(imgEl);
    pop.setAttribute("aria-hidden", "false");
    pop.classList.add("is-visible");
    function place() {
      positionThumbHoverPreview(pop, anchorRect);
      window.requestAnimationFrame(function () {
        positionThumbHoverPreview(pop, anchorRect);
      });
    }
    if (inner.complete && inner.naturalWidth > 0) {
      window.requestAnimationFrame(place);
    } else {
      inner.onload = function () {
        inner.onload = null;
        window.requestAnimationFrame(place);
      };
    }
  }

  /** 列表用小图 URL（或任意 http URL）→ 悬停层用 wbBasketImageUrlForHover（与缩略图列一致） */
  function previewSrcFromListUrlString(listUrl) {
    var raw = (listUrl != null ? String(listUrl) : "").trim();
    if (!raw) return "";
    try {
      if (window.WbWebUtils && typeof window.WbWebUtils.wbBasketImageUrlForHover === "function") {
        return window.WbWebUtils.wbBasketImageUrlForHover(raw);
      }
    } catch (e0) {
      /* ignore */
    }
    return raw;
  }

  function showThumbHoverPreviewFromListUrl(listUrl, anchorRect, altText) {
    cancelHideThumbHoverPreview();
    var listRaw = (listUrl != null ? String(listUrl) : "").trim();
    var hoverFull = previewSrcFromListUrlString(listUrl);
    try {
      console.log("[wb-da-thumb-hover] data-wb-hover-img(list)=" + listRaw + " -> hoverSrc=" + hoverFull);
    } catch (eLog) {
      /* ignore */
    }

    var pop = ensureThumbHoverPop();
    var inner = pop.querySelector("img");
    var fb = ensureUrlFallbackEl(pop);
    inner.onload = null;
    inner.onerror = null;
    inner.alt = altText != null ? String(altText) : "";
    fb.setAttribute("hidden", "");
    fb.textContent = "";
    inner.style.display = "";
    pop.setAttribute("aria-hidden", "false");
    pop.classList.add("is-visible");

    function place() {
      positionThumbHoverPreview(pop, anchorRect);
      window.requestAnimationFrame(function () {
        positionThumbHoverPreview(pop, anchorRect);
      });
    }

    var done = false;
    function finishOnce() {
      if (done) return;
      done = true;
      inner.onload = null;
      inner.onerror = null;
      window.requestAnimationFrame(place);
    }

    function showUrlOnly(reason) {
      if (done) return;
      try {
        console.warn("[wb-da-thumb-hover] " + reason + " list=" + listRaw + " hover=" + hoverFull);
      } catch (eW) {
        /* ignore */
      }
      fb.textContent = hoverFull || listRaw || "(无 URL)";
      fb.removeAttribute("hidden");
      inner.style.display = "none";
      finishOnce();
    }

    if (!hoverFull) {
      showUrlOnly("empty_hover_src");
      return;
    }

    inner.onload = function () {
      if (done) return;
      if (inner.naturalWidth < 1 || inner.naturalHeight < 1) {
        showUrlOnly("natural_size_zero");
      } else {
        fb.setAttribute("hidden", "");
        inner.style.display = "";
        finishOnce();
      }
    };
    inner.onerror = function () {
      showUrlOnly("img_onerror");
    };

    inner.src = hoverFull;

    if (inner.complete) {
      window.requestAnimationFrame(function () {
        if (done) return;
        if (inner.naturalWidth < 1 || inner.naturalHeight < 1) {
          showUrlOnly("complete_no_decoded_pixels");
        } else {
          finishOnce();
        }
      });
    }
  }

  function hideTouchImageOverlay() {
    var ov = document.getElementById("wb-product-touch-img-overlay");
    if (ov) {
      ov.classList.remove("is-visible");
      ov.setAttribute("aria-hidden", "true");
    }
  }

  function ensureTouchOverlay() {
    var ov = document.getElementById("wb-product-touch-img-overlay");
    if (ov) return ov;
    ov = document.createElement("div");
    ov.id = "wb-product-touch-img-overlay";
    ov.className = "wb-product-touch-img-overlay";
    ov.setAttribute("aria-hidden", "true");
    ov.innerHTML =
      '<div class="wb-product-touch-img-backdrop" aria-hidden="true"></div>' +
      '<div class="wb-product-touch-img-panel" role="dialog" aria-modal="true" aria-label="商品主图">' +
      '<button type="button" class="wb-product-touch-img-close" aria-label="关闭">&times;</button>' +
      "<img alt=\"\" />" +
      "</div>";
    document.body.appendChild(ov);
    var bd = ov.querySelector(".wb-product-touch-img-backdrop");
    var btn = ov.querySelector(".wb-product-touch-img-close");
    if (bd) bd.addEventListener("click", hideTouchImageOverlay);
    if (btn) btn.addEventListener("click", hideTouchImageOverlay);
    return ov;
  }

  function showTouchImagePreview(src, altText) {
    var ov = ensureTouchOverlay();
    var img = ov.querySelector(".wb-product-touch-img-panel img");
    if (!img) return;
    img.alt = altText || "商品主图";
    img.src = src || "";
    ov.setAttribute("aria-hidden", "false");
    ov.classList.add("is-visible");
  }

  function onDocMouseOver(e) {
    var daWrapFirst = e.target && e.target.closest && e.target.closest(".wb-da-title-thumb-hover");
    if (daWrapFirst) {
      if (!canShowDaTitleHoverPreview()) return;
      if (isThumbHoverSuppressedByOpenUI()) {
        hideThumbHoverPreview();
        return;
      }
      var dsrc = daWrapFirst.getAttribute("data-wb-hover-img");
      if (!dsrc || !String(dsrc).trim()) return;
      if (e.relatedTarget && daWrapFirst.contains(e.relatedTarget)) return;
      cancelHideThumbHoverPreview();
      try {
        console.log("[wb-da-thumb-hover] mouseenter dsrc=" + dsrc);
      } catch (eDa) {
        /* ignore */
      }
      showThumbHoverPreviewFromListUrl(dsrc, daWrapFirst.getBoundingClientRect(), "");
      return;
    }
    if (!canHoverThumbZoom()) return;
    if (isThumbHoverSuppressedByOpenUI()) {
      hideThumbHoverPreview();
      return;
    }
    var wrap = e.target && e.target.closest && e.target.closest(".wb-product-thumb-wrap");
    if (wrap && !wrap.classList.contains("wb-product-thumb-wrap--empty")) {
      var img = wrap.querySelector("img.wb-product-thumb-img");
      if (!img || String(img.tagName || "").toLowerCase() !== "img") return;
      var src = img.getAttribute("src");
      if (!src || !String(src).trim()) return;
      if (e.relatedTarget && wrap.contains(e.relatedTarget)) return;
      cancelHideThumbHoverPreview();
      showThumbHoverPreview(img, wrap.getBoundingClientRect());
      return;
    }
  }

  function onDocMouseOut(e) {
    var daW = e.target && e.target.closest && e.target.closest(".wb-da-title-thumb-hover");
    if (daW) {
      if (!canShowDaTitleHoverPreview()) return;
      if (isThumbHoverSuppressedByOpenUI()) return;
      var rel2 = e.relatedTarget;
      if (rel2 && daW.contains(rel2)) return;
      if (rel2 && rel2.nodeType === 1 && rel2.closest && rel2.closest("#wb-product-thumb-hover-preview")) return;
      scheduleHideThumbHoverPreview();
      return;
    }
    if (!canHoverThumbZoom()) return;
    if (isThumbHoverSuppressedByOpenUI()) return;
    var wrap = e.target && e.target.closest && e.target.closest(".wb-product-thumb-wrap");
    if (wrap && !wrap.classList.contains("wb-product-thumb-wrap--empty")) {
      var rel = e.relatedTarget;
      if (rel && wrap.contains(rel)) return;
      if (rel && rel.nodeType === 1 && rel.closest && rel.closest("#wb-product-thumb-hover-preview")) return;
      scheduleHideThumbHoverPreview();
      return;
    }
  }

  function onDocClickThumb(ev) {
    if (canHoverThumbZoom()) return;
    var t = ev.target;
    if (!t || typeof t.closest !== "function") return;
    var img = t.closest(".wb-product-thumb-img");
    if (!img || String(img.tagName || "").toLowerCase() !== "img") {
      var wrap = t.closest(".wb-product-thumb-wrap");
      if (!wrap || wrap.classList.contains("wb-product-thumb-wrap--empty")) return;
      img = wrap.querySelector("img.wb-product-thumb-img");
    }
    if (!img || String(img.tagName || "").toLowerCase() !== "img") return;
    var src = img.getAttribute("src");
    if (!src || !String(src).trim()) return;
    try {
      if (window.WbWebUtils && typeof window.WbWebUtils.wbBasketImageUrlForHover === "function") {
        src = window.WbWebUtils.wbBasketImageUrlForHover(src);
      }
    } catch (e0) {
      /* ignore */
    }
    ev.preventDefault();
    ev.stopPropagation();
    showTouchImagePreview(src, img.getAttribute("alt") || "");
  }

  function onDocPointerDownForSelect(ev) {
    try {
      var t = ev.target;
      if (t && String(t.tagName || "").toUpperCase() === "SELECT") wbNativeSelectPointerDown = true;
    } catch (e0) {
      /* ignore */
    }
  }

  function onDocSelectFocusOut(ev) {
    try {
      if (ev.target && String(ev.target.tagName || "").toUpperCase() === "SELECT")
        wbNativeSelectPointerDown = false;
    } catch (e0) {
      /* ignore */
    }
  }

  function onDocClickSyncSuppressState() {
    if (!canHoverThumbZoom()) return;
    window.setTimeout(function () {
      if (isThumbHoverSuppressedByOpenUI()) hideThumbHoverPreview();
    }, 0);
  }

  function onDocFocusInHideIfOverlay() {
    if (!canHoverThumbZoom()) return;
    if (isThumbHoverSuppressedByOpenUI()) hideThumbHoverPreview();
  }

  function bindScrollResizeEsc() {
    if (document.documentElement.dataset.wbProductThumbHoverZoomBound === "1") return;
    document.documentElement.dataset.wbProductThumbHoverZoomBound = "1";
    window.addEventListener(
      "scroll",
      function () {
        hideThumbHoverPreview();
      },
      true
    );
    window.addEventListener("resize", function () {
      hideThumbHoverPreview();
      hideTouchImageOverlay();
    });
    document.addEventListener("keydown", function (e) {
      if (e.key !== "Escape") return;
      var pop = document.getElementById("wb-product-thumb-hover-preview");
      if (pop && pop.classList.contains("is-visible")) {
        e.preventDefault();
        hideThumbHoverPreview();
        return;
      }
      var ov = document.getElementById("wb-product-touch-img-overlay");
      if (ov && ov.classList.contains("is-visible")) {
        e.preventDefault();
        hideTouchImageOverlay();
      }
    });
  }

  function init() {
    if (document.documentElement.dataset.wbProductThumbHoverInit === "1") return;
    document.documentElement.dataset.wbProductThumbHoverInit = "1";
    bindScrollResizeEsc();
    document.addEventListener("mousedown", onDocPointerDownForSelect, true);
    document.addEventListener("pointerdown", onDocPointerDownForSelect, true);
    document.addEventListener("focusout", onDocSelectFocusOut, true);
    document.addEventListener("focusin", onDocFocusInHideIfOverlay, true);
    document.addEventListener("click", onDocClickSyncSuppressState, true);
    document.addEventListener("mouseover", onDocMouseOver, true);
    document.addEventListener("mouseout", onDocMouseOut, true);
    document.addEventListener("click", onDocClickThumb, true);
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
