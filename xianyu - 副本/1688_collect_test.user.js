// ==UserScript==
// @name         1688 采集测试（搜索页采第1个商品）
// @namespace    http://tampermonkey.net/
// @version      1.3
// @description  在 1688 搜索页打开后，点击按钮采集当前页第 1 个商品详情，带面板
// @match        https://s.1688.com/*
// @match        https://www.1688.com/*
// @match        https://detail.1688.com/*
// @match        https://*.1688.com/*
// @grant        none
// @run-at       document-start
// ==/UserScript==

/**
 * 【为何会「令牌为空」、自动拉取为何不成功】
 *
 * 1. _m_h5_tk 不是首屏 HTML 就有的
 *    1688 的 _m_h5_tk 多数是「页面加载后，由前端 JS 再发请求（如 h5api.m.1688.com 的 mtop）」
 *    在响应里 Set-Cookie 或由前端写入的。我们只 fetch 了 www.1688.com 的 HTML，
 *    没有执行页面里的 JS，所以不会触发那类请求，自然拿不到 token。
 *
 * 2. 跨子域 fetch 的局限
 *    从 detail.1688.com 请求 www.1688.com 属于跨子域；若服务端没给 CORS 头，
 *    浏览器会按跨域规则处理响应，Set-Cookie 不一定能写进当前页可读的 Cookie，
 *    所以单靠 fetch 首页往往拿不到 _m_h5_tk。
 *
 * 3. 为何「先打开首页再回来」就有效
 *    在浏览器里真实打开 www.1688.com，会执行整页 JS，发起会返回/设置 _m_h5_tk 的请求，
 *    Cookie 会按 1688 的 domain 写入，之后再在 detail 页点采集就能带上该 Cookie。
 *
 * 结论：要稳定采集，需先在同一浏览器里打开一次 1688 首页或搜索页，再在详情页点采集。
 *
 * 【FAIL_SYS_ILLEGAL_ACCESS 非法请求】常见原因：sign 与 Cookie 里 _m_h5_tk 不一致（如 token 已刷新但用旧 token 算 sign）、
 * 或 Origin/Referer 与当前页不一致。脚本已改为：发请求前再读一次 Cookie 用最新 token 算 sign，且 Origin/Referer 用当前页。
 */
(function () {
  'use strict';

  var PANEL_ID = '_1688_collect_panel';
  var BTN_ID = '_1688_collect_float_btn';
  var Z = 2147483646;

  /** 详情页：收集所有 1688 接口响应，加载完或最多 2 秒后一次性展示供自行分析 */
  var _allCaptured = [];
  var _hasShownPanel = false;
  var _firstCaptureTime = 0;
  /** 详情页从页面直出数据（window.context/__INIT_DATA）提取的主数据，见 1688_collect_失败方案记录.md 抓包结论 */
  var _pageEmbedded = null;
  /** 在 _pageEmbedded 就绪前拦截到的 SKU 接口响应，load 后合并进首条（用于导出时多一列 API 采集的 SKU） */
  var _skuPendingQueue = [];

  function getOfferIdFromLocation() {
    var m = location.href && location.href.match(/detail\.1688\.com\/offer\/(\d+)\.html/);
    return m ? m[1] : null;
  }

  /** 拦截 JSONP 回调，采集 SKU 接口返回的 skuSelectorBizModel，合并进首条（仅用于导出时多一列 API 采集的 SKU，整块仍以 skuSelectionHtml 为准） */
  (function () {
    var names = ['mtopjsonp1', 'mtopjsonp2', 'mtopjsonp3', 'mtopjsonp4'];
    function wrap(name) {
      var orig = window[name];
      window[name] = function (d) {
        if (d && d.data && d.data.skuSelectorBizModel && getOfferIdFromLocation()) {
          if (_pageEmbedded && _pageEmbedded.data && _pageEmbedded.data.offerResult) mergeSkuIntoPageEmbedded(d.data.skuSelectorBizModel);
          else _skuPendingQueue.push(d);
          _allCaptured.push({ url: 'jsonp:' + name, api: d.api || '', data: d });
          if (_firstCaptureTime === 0) _firstCaptureTime = Date.now();
        }
        if (typeof orig === 'function') return orig.apply(this, arguments);
      };
    }
    for (var n = 0; n < names.length; n++) wrap(names[n]);
  })();

  /** 把 skuSelectorBizModel 合并进首条 offerResult，得到 skuProps/skuMap 供「API采集的SKU」列使用；整块仍只认 skuSelectionHtml。并暴露到 window 供 Python 采集脚本读取。 */
  function mergeSkuIntoPageEmbedded(biz) {
    if (!biz || !_pageEmbedded || !_pageEmbedded.data || !_pageEmbedded.data.offerResult) return;
    var offerResult = _pageEmbedded.data.offerResult;
    if (biz.originalSkuInfoMap && typeof biz.originalSkuInfoMap === 'object') offerResult.originalSkuInfoMap = biz.originalSkuInfoMap;
    if (biz.skuProps && Array.isArray(biz.skuProps)) {
      offerResult.skuProps = biz.skuProps;
      for (var i = 0; i < biz.skuProps.length; i++) {
        var pn = (biz.skuProps[i].prop || '').trim();
        if (pn === '尺寸' || pn === '颜色') biz.skuProps[i].xianyuProp = pn;
      }
    }
    var sel = biz.skuSelectorModel;
    if (sel && Array.isArray(sel.skuMap)) offerResult.skuMap = sel.skuMap;
    else if (biz.skuInfoMap && typeof biz.skuInfoMap === 'object') offerResult.skuMap = Object.keys(biz.skuInfoMap).map(function (k) { var v = biz.skuInfoMap[k]; var c = {}; for (var p in v) c[p] = v[p]; c.specAttrs = c.specAttrs || k; return c; });
    try {
      window.__1688_api_sku__ = { skuProps: offerResult.skuProps || [], skuMap: offerResult.skuMap || [] };
      window.__1688_api_sku_log__ = { apiAttempted: false, source: 'intercepted', success: true, message: '拦截接口得到SKU' };
    } catch (e) {}
  }

  /** 从 DOM #productAttributes 解析商品属性表格，合并进首条（当 context 无 featureAttributes 时备用） */
  function readProductAttributesFromDom() {
    if (!_pageEmbedded || !_pageEmbedded.data || !_pageEmbedded.data.offerResult) return;
    if (_pageEmbedded.data.offerResult.productAttributes && _pageEmbedded.data.offerResult.productAttributes.length) return;
    var root = document.getElementById('productAttributes') || document.querySelector('[data-module="od_product_attributes"]');
    if (!root) return;
    var rows = root.querySelectorAll('.ant-descriptions-row');
    if (!rows.length) return;
    var list = [];
    try {
      for (var i = 0; i < rows.length; i++) {
        var cells = rows[i].querySelectorAll('th.ant-descriptions-item-label, td.ant-descriptions-item-content');
        for (var j = 0; j < cells.length - 1; j += 2) {
          var nameEl = cells[j];
          var valueEl = cells[j + 1];
          var name = (nameEl && (nameEl.textContent || '').trim()) || '';
          var value = (valueEl && (valueEl.textContent || '').trim()) || '';
          if (name) list.push({ name: name, value: value, values: value ? [value] : [] });
        }
      }
      if (list.length) _pageEmbedded.data.offerResult.productAttributes = list;
    } catch (e) {}
  }

  /** 规格清洗：从 #skuSelection 的 HTML 用统一规则解析出 skuProps + skuMap（分类名、规格值、价格、库存）。入参可为 HTML 字符串或 DOM 节点。 */
  function parseSkuSelectionHtml(htmlOrNode) {
    var root;
    if (typeof htmlOrNode === 'string') {
      var div = document.createElement('div');
      div.innerHTML = htmlOrNode;
      root = div;
    } else if (htmlOrNode && htmlOrNode.querySelectorAll) {
      root = htmlOrNode;
    } else {
      return { skuProps: [], skuMap: [] };
    }
    var skuProps = [];
    var skuMap = [];
    var dimensions = [];
    var featureItems = root.querySelectorAll('.feature-item');
    for (var i = 0; i < featureItems.length; i++) {
      var feat = featureItems[i];
      var labelEl = feat.querySelector('.feature-item-label h3');
      var prop = labelEl ? (labelEl.textContent || '').trim() : '';
      if (!prop) continue;
      var buttons = feat.querySelectorAll('.transverse-filter .sku-filter-button');
      var expandRows = feat.querySelectorAll('.expand-view-list .expand-view-item');
      if (expandRows.length > 0) {
        var rows = [];
        for (var k = 0; k < expandRows.length; k++) {
          var row = expandRows[k];
          var itemLabel = row.querySelector('.item-label');
          var name = (itemLabel && (itemLabel.textContent || itemLabel.getAttribute('title'))) ? (itemLabel.textContent || itemLabel.getAttribute('title') || '').trim() : '';
          var rowText = (row.textContent || '').trim();
          var priceStr = '';
          var stockStr = '';
          var priceMatch = rowText.match(/¥\s*([\d.]+)/);
          if (priceMatch) priceStr = priceMatch[1];
          var stockMatch = rowText.match(/库存\s*(\d+)\s*件?/);
          if (stockMatch) stockStr = '库存' + stockMatch[1] + '件';
          rows.push({ name: name, price: priceStr || undefined, stock: stockStr || undefined });
        }
        dimensions.push({ prop: prop, type: 'rows', rows: rows });
      } else if (buttons.length > 0) {
        var values = [];
        for (var j = 0; j < buttons.length; j++) {
          var btn = buttons[j];
          var nameEl = btn.querySelector('.label-name');
          var vname = (nameEl ? nameEl.textContent : '').trim() || (btn.getAttribute('title') || '');
          values.push({ name: vname });
        }
        dimensions.push({ prop: prop, type: 'buttons', values: values });
      }
    }
    var firstButtonDim = null;
    var activeButtonName = '';
    for (var d = 0; d < dimensions.length; d++) {
      if (dimensions[d].type === 'buttons') {
        firstButtonDim = dimensions[d];
        var activeBtn = root.querySelector('.sku-filter-button.active .label-name');
        activeButtonName = (activeBtn && activeBtn.textContent) ? activeBtn.textContent.trim() : (firstButtonDim.values[0] ? firstButtonDim.values[0].name : '');
        break;
      }
    }
    var dimWithRows = null;
    for (var e = 0; e < dimensions.length; e++) {
      if (dimensions[e].type === 'rows') { dimWithRows = dimensions[e]; break; }
    }
    for (var idx = 0; idx < dimensions.length; idx++) {
      var dim = dimensions[idx];
      var valueList = dim.type === 'rows' ? dim.rows.map(function (r) { return { name: r.name }; }) : dim.values;
      var xianyuProp = (dim.prop === '尺寸' || dim.prop === '颜色') ? dim.prop : undefined;
      skuProps.push({ propIndex: idx, prop: dim.prop, value: valueList, xianyuProp: xianyuProp });
    }
    if (dimWithRows && dimWithRows.rows) {
      for (var r = 0; r < dimWithRows.rows.length; r++) {
        var row = dimWithRows.rows[r];
        var specList = [];
        if (firstButtonDim && activeButtonName) specList.push({ prop: firstButtonDim.prop, valueName: activeButtonName });
        specList.push({ prop: dimWithRows.prop, valueName: row.name });
        var specAttrsStr = specList.map(function (s) { return s.valueName || ''; }).filter(Boolean).join(' ');
        skuMap.push({
          specAttrs: specAttrsStr || row.name,
          specList: specList,
          price: row.price,
          stockText: row.stock
        });
      }
    }
    return { skuProps: skuProps, skuMap: skuMap };
  }

  /** 采集时：只做整块采集——把 #skuSelection 整块（outerHTML）原样存下来，不解析、不写 skuProps/skuMap。格式清洗只在生成 JSON 时做。 */
  function readSkuFromDom() {
    if (!_pageEmbedded || !_pageEmbedded.data || !_pageEmbedded.data.offerResult) return;
    var root = document.getElementById('skuSelection') || document.querySelector('[data-module="od_sku_selection"]');
    if (!root) return;
    try {
      _pageEmbedded.data.offerResult.skuSelectionHtml = root.outerHTML;
    } catch (e) {}
  }

  /** 从详情页内嵌数据提取主数据（抓包结论：主数据在 window.context / __INIT_DATA，非 mtop 接口）；含 SKU（pieceWeightScale 等）直接输出到面板，无需点订购 */
  function extractDetailFromPage() {
    var offerId = getOfferIdFromLocation() || (location.href && location.href.match(/\/offer\/(\d+)\.html/));
    offerId = offerId ? (typeof offerId === 'string' ? offerId : offerId[1]) : null;
    var subject = (document.title || '').replace(/\s*[-|]\s*阿里巴巴.*$/i, '').replace(/\s*[-|]\s*1688.*$/i, '').trim();
    var offerImgList = [];
    var mainImage = [];
    var detailUrl = '';
    var skuList = [];
    var pieceWeightScale = null;
    var categoryId = null;
    var topCategoryId = null;
    var price = '';
    var location = '';
    var productAttributes = null;
    try {
      var ctx = window.context;
      if (ctx && ctx.result && ctx.result.data) {
        var data = ctx.result.data;
        if (data.gallery && data.gallery.fields) {
          var g = data.gallery.fields;
          if (Array.isArray(g.mainImage)) mainImage = g.mainImage.slice();
          if (Array.isArray(g.offerImgList)) offerImgList = g.offerImgList.slice();
          if (offerImgList.length === 0 && mainImage.length) offerImgList = mainImage.slice();
        }
        if (data.description && data.description.fields) {
          if (data.description.fields.detailUrl) detailUrl = data.description.fields.detailUrl;
          if (data.description.fields.leafCategoryId != null) categoryId = data.description.fields.leafCategoryId;
        }
        if (data.Root && data.Root.fields && data.Root.fields.dataJson && data.Root.fields.dataJson.tempModel) {
          var tm = data.Root.fields.dataJson.tempModel;
          if (categoryId == null && tm.postCategoryId != null) categoryId = tm.postCategoryId;
          if (tm.topCategoryId != null) topCategoryId = tm.topCategoryId;
        }
        if (data.shippingServices && data.shippingServices.fields && data.shippingServices.fields.location) location = String(data.shippingServices.fields.location);
        if (data.mainPrice && data.mainPrice.fields) {
          var pm = data.mainPrice.fields.priceModel;
          if (pm && pm.originalPriceDisplay) price = String(pm.originalPriceDisplay);
          else if (pm && Array.isArray(pm.currentPrices) && pm.currentPrices[0] && pm.currentPrices[0].price != null) price = String(pm.currentPrices[0].price);
        }
        if (!price && data.Root && data.Root.fields && data.Root.fields.dataJson && data.Root.fields.dataJson.detailModel) {
          var dm = data.Root.fields.dataJson.detailModel;
          var trade = dm.tradeModel || (dm.detailDescription && dm.detailDescription.tradeModel);
          if (trade && trade.priceDisplay) price = String(trade.priceDisplay);
        }
        if (data.detailDescription && data.detailDescription.offerDetail && Array.isArray(data.detailDescription.offerDetail.featureAttributes)) {
          productAttributes = data.detailDescription.offerDetail.featureAttributes.map(function (a) {
            return { name: a.name, value: a.value, values: a.values };
          });
        }
        if ((!productAttributes || productAttributes.length === 0) && data.Root && data.Root.fields && data.Root.fields.dataJson) {
          var dd = data.Root.fields.dataJson.detailDescription;
          if (dd && dd.offerDetail && Array.isArray(dd.offerDetail.featureAttributes)) {
            productAttributes = dd.offerDetail.featureAttributes.map(function (a) {
              return { name: a.name, value: a.value, values: a.values };
            });
          }
        }
        if (data.productPackInfo && data.productPackInfo.fields && data.productPackInfo.fields.pieceWeightScale && data.productPackInfo.fields.pieceWeightScale.pieceWeightScaleInfo) {
          var arr = data.productPackInfo.fields.pieceWeightScale.pieceWeightScaleInfo;
          if (Array.isArray(arr)) {
            pieceWeightScale = { pieceWeightScaleInfo: arr.slice() };
            skuList = arr.slice();
          }
        }
      }
      if (offerImgList.length === 0 && window.__INIT_DATA && window.__INIT_DATA.data) {
        var initData = window.__INIT_DATA.data;
        for (var k in initData) {
          if (initData[k] && initData[k].data && Array.isArray(initData[k].data.offerImgList)) {
            offerImgList = initData[k].data.offerImgList.slice();
            break;
          }
        }
      }
    } catch (e) {}
    if (!location) {
      try {
        var locEl = document.querySelector('#shippingServices .location, [data-module="od_shipping_services"] .location');
        if (locEl && locEl.textContent) location = (locEl.textContent || '').trim();
      } catch (e2) {}
    }
    /** 一口价：优先从 DOM #mainPrice 取单个价格，避免用接口返回的区间（如 98.00-638.00）导致 Excel 格式不规范 */
    try {
      var mainPriceEl = document.querySelector('#mainPrice [data-module="od_main_price"] .price-info, #mainPrice .price-info, #mainPrice .od-price-container .price-info');
      if (mainPriceEl) {
        var domSinglePrice = '';
        var currencySpans = mainPriceEl.querySelectorAll('.currency');
        if (currencySpans.length) {
          var parts = [];
          for (var i = 0; i < currencySpans.length; i++) parts.push((currencySpans[i].textContent || '').trim());
          var singlePriceStr = parts.join('').replace(/\s/g, '');
          if (/^\d*\.?\d+$/.test(singlePriceStr) && parseFloat(singlePriceStr) > 0) domSinglePrice = singlePriceStr;
        }
        if (!domSinglePrice) {
          var raw = (mainPriceEl.textContent || '').replace(/\s/g, '').replace(/[¥￥]/g, '');
          var match = raw.match(/(\d+\.?\d*)/);
          if (match && parseFloat(match[1]) > 0) domSinglePrice = match[1];
        }
        if (domSinglePrice) {
          price = domSinglePrice;
        }
      }
    } catch (e3) {}
    if (!offerId && !subject && offerImgList.length === 0) return null;
    var offerResult = {
      offerId: offerId,
      subject: subject,
      mainImage: mainImage,
      offerImgList: offerImgList,
      detailUrl: detailUrl
    };
    if (skuList.length) offerResult.skuList = skuList;
    if (pieceWeightScale) offerResult.pieceWeightScale = pieceWeightScale;
    if (categoryId != null) offerResult.categoryId = categoryId;
    if (topCategoryId != null) offerResult.topCategoryId = topCategoryId;
    if (price) offerResult.price = price;
    if (location) offerResult.location = location;
    if (productAttributes && productAttributes.length) offerResult.productAttributes = productAttributes;
    return {
      source: 'pageEmbedded',
      api: 'pageEmbedded',
      data: { offerResult: offerResult }
    };
  }

  function is1688ApiUrl(urlStr) {
    if (typeof urlStr !== 'string') return false;
    return urlStr.indexOf('h5api.m.1688.com') >= 0 || (urlStr.indexOf('1688.com') >= 0 && urlStr.indexOf('mtop') >= 0);
  }

  /** 解析 1688 接口响应：若为 JSONP（mtopjsonp1(...)）则剥掉 callback 再解析，否则直接 JSON.parse */
  function parse1688ApiResponse(text) {
    if (!text || typeof text !== 'string') return null;
    var t = text.trim();
    var m = t.match(/^mtopjsonp\d+\s*\(([\s\S]*)\)\s*;?\s*$/);
    if (m) {
      try { return JSON.parse(m[1]); } catch (e) { return null; }
    }
    try { return JSON.parse(t); } catch (e) { return null; }
  }

  /** 采集时按分类记录：根据规格名+取值推断闲鱼维度（尺寸/颜色），导出后发布不再猜 */
  function inferXianyuProp(propName, valueNames) {
    if (!propName && (!valueNames || !valueNames.length)) return propName || '';
    var sample = (valueNames && valueNames.length) ? valueNames.slice(0, 5).join(' ') : '';
    var name = (propName || '').trim();
    var sizeKeywords = ['直径', '米', '尺', '寸', '单桌', '转盘', '1.0', '1.2', '1.3', '1.4', '1.5', '1.6', '1.8', '0.6', '0.8', '0.9', '1.0米', '1.2米'];
    var colorKeywords = ['灰', '胡桃', '白', '黑', '色', '款', '橙', '棕', '米白', '甜橙', '咖啡', '果绿', '深灰', '浅灰', '中灰'];
    var isSize = sizeKeywords.some(function (k) { return sample.indexOf(k) >= 0; }) || (name && name.indexOf('尺寸') >= 0);
    var isColor = colorKeywords.some(function (k) { return sample.indexOf(k) >= 0; }) || (name && name.indexOf('颜色') >= 0);
    if (isSize && !isColor) return '尺寸';
    if (isColor && !isSize) return '颜色';
    if (name === '尺寸' || name === '颜色') return name;
    return name;
  }

  /** 为 skuProps 每项写入 xianyuProp（尺寸/颜色），采集时记录清楚供发布用 */
  function normalizeSkuPropsWithXianyuProp(skuProps) {
    if (!skuProps || !Array.isArray(skuProps)) return skuProps || [];
    return skuProps.map(function (p) {
      var valNames = (p.value && Array.isArray(p.value)) ? p.value.map(function (v) { return (v && (v.name || v.value || '')).trim(); }).filter(Boolean) : [];
      var xianyuProp = p.xianyuProp || inferXianyuProp(p.prop, valNames);
      var out = {};
      for (var k in p) if (p.hasOwnProperty(k)) out[k] = p[k];
      out.xianyuProp = xianyuProp;
      return out;
    });
  }

  /** 从当前采集结果生成单条商品 JSON。必须有整块（skuSelectionHtml）才导出；若有 API 采到的 skuProps/skuMap 则一并导出供「API采集的SKU」列使用。 */
  function buildOfferExportJson() {
    if (!_pageEmbedded || !_pageEmbedded.data || !_pageEmbedded.data.offerResult) return null;
    var o = _pageEmbedded.data.offerResult;
    if (!o.skuSelectionHtml || o.skuSelectionHtml.length === 0) return null;
    var out = {
      offerId: o.offerId,
      subject: o.subject,
      categoryId: o.categoryId,
      topCategoryId: o.topCategoryId,
      price: o.price,
      location: o.location,
      mainImage: o.mainImage,
      offerImgList: o.offerImgList,
      detailUrl: o.detailUrl,
      skuSelectionHtml: o.skuSelectionHtml,
      productAttributes: o.productAttributes
    };
    if (o.skuProps && o.skuProps.length) out.skuProps = o.skuProps;
    if (o.skuMap && o.skuMap.length) out.skuMap = o.skuMap;
    if (o.skuList && o.skuList.length) out.skuList = o.skuList;
    return out;
  }

  function pushCapture(url, json) {
    if (!json) return;
    var shortUrl = url ? url.split('?')[0] : '';
    var isSkuApi = (url || '').toLowerCase().indexOf('queryofferskuselectormodel') >= 0;
    if (isSkuApi && json.data && json.data.skuSelectorBizModel) {
      if (_pageEmbedded && _pageEmbedded.data && _pageEmbedded.data.offerResult) mergeSkuIntoPageEmbedded(json.data.skuSelectorBizModel);
      else _skuPendingQueue.push(json);
    }
    _allCaptured.push({ url: shortUrl, api: json.api || '', data: json });
    if (_firstCaptureTime === 0) _firstCaptureTime = Date.now();
  }

  function showAllCapturedPanel() {
    if (_hasShownPanel) return;
    _hasShownPanel = true;
    var exportJson = buildOfferExportJson();
    try {
      var style = document.createElement('style');
      style.textContent = 'body{display:none!important}';
      (document.head || document.documentElement).appendChild(style);
    } catch (e) {}
    var hint = exportJson
      ? '商品数据（铺货用 JSON，含 SKU 映射）。可复制下方 JSON 导入浏览器采集。'
      : '暂无页面直出数据，请刷新详情页重试。';
    var panel = document.createElement('div');
    panel.id = '1688-detail-intercept-panel';
    panel.style.cssText = 'position:fixed;top:0;left:0;right:0;bottom:0;z-index:2147483647;background:#fff;overflow:auto;padding:20px;font-family:monospace;font-size:12px;';
    panel.innerHTML = '<div style="margin-bottom:12px;"><button id="1688-close-panel" style="padding:8px 16px;background:#ff6700;color:#fff;border:none;border-radius:6px;cursor:pointer;">关闭</button> ' +
      '<button id="1688-copy-btn" style="margin-left:8px;padding:8px 16px;background:#4a90d9;color:#fff;border:none;border-radius:6px;cursor:pointer;">复制</button> ' +
      '<span>' + hint + '</span></div>' +
      '<pre id="1688-detail-pre" style="white-space:pre-wrap;word-break:break-all;">' + (exportJson ? JSON.stringify(exportJson, null, 2) : '') + '</pre>';
    document.documentElement.appendChild(panel);
    document.getElementById('1688-close-panel').onclick = function () { panel.remove(); };
    document.getElementById('1688-copy-btn').onclick = function () {
      var toCopy = buildOfferExportJson();
      if (!toCopy) return;
      navigator.clipboard.writeText(JSON.stringify(toCopy, null, 2)).then(function () {
        var btn = document.getElementById('1688-copy-btn');
        if (btn) { btn.textContent = '已复制'; setTimeout(function () { btn.textContent = '复制'; }, 1500); }
      });
    };
  }

  function tryShowWhenReady() {
    if (!getOfferIdFromLocation() || _hasShownPanel) return;
    if (!_pageEmbedded) return;
    var elapsed = _firstCaptureTime ? (Date.now() - _firstCaptureTime) : 0;
    if (elapsed >= 5000) showAllCapturedPanel();
  }

  function installOfferDetailInterceptor() {
    var origFetch = window.fetch;
    if (origFetch) {
      window.fetch = function (input, init) {
        var url = typeof input === 'string' ? input : (input && input.url) || '';
        return origFetch.apply(this, arguments).then(function (res) {
          if (getOfferIdFromLocation() && is1688ApiUrl(url)) {
            var clone = res.clone();
            clone.text().then(function (text) {
              var json = parse1688ApiResponse(text);
              if (json) { pushCapture(url, json); tryShowWhenReady(); }
            }).catch(function () {});
          }
          return res;
        });
      };
    }

    var origOpen = XMLHttpRequest.prototype.open;
    var origSend = XMLHttpRequest.prototype.send;
    XMLHttpRequest.prototype.open = function (method, url) {
      this._1688_url = url;
      return origOpen.apply(this, arguments);
    };
    XMLHttpRequest.prototype.send = function () {
      var xhr = this;
      var url = xhr._1688_url || '';
      var _onReady = xhr.onreadystatechange;
      xhr.onreadystatechange = function () {
        if (xhr.readyState === 4 && getOfferIdFromLocation() && is1688ApiUrl(url)) {
          try {
            var text = xhr.responseText;
            if (text) {
              var json = parse1688ApiResponse(text);
              if (json) { pushCapture(url, json); tryShowWhenReady(); }
            }
          } catch (e) {}
        }
        if (_onReady) _onReady.apply(this, arguments);
      };
      return origSend.apply(this, arguments);
    };
  }
  installOfferDetailInterceptor();

  /** 加载完成时：整块采集 #skuSelection；合并拦截到的 SKU 接口数据（供 API 列）；5 秒后展示单条商品 JSON。 */
  if (getOfferIdFromLocation()) {
    window.addEventListener('load', function () {
      _pageEmbedded = extractDetailFromPage();
      var i;
      for (i = 0; i < _skuPendingQueue.length; i++) {
        if (_skuPendingQueue[i].data && _skuPendingQueue[i].data.skuSelectorBizModel) mergeSkuIntoPageEmbedded(_skuPendingQueue[i].data.skuSelectorBizModel);
      }
      _skuPendingQueue.length = 0;
      readSkuFromDom();
      try {
        var o = _pageEmbedded.data.offerResult;
        if (o && (o.skuProps || o.skuMap)) {
          window.__1688_api_sku__ = { skuProps: o.skuProps || [], skuMap: o.skuMap || [] };
          window.__1688_api_sku_log__ = { apiAttempted: false, source: 'page', success: true, message: '页面嵌入数据得到SKU' };
        }
      } catch (e) {}
      readProductAttributesFromDom();
      setTimeout(function () {
        readSkuFromDom();
        readProductAttributesFromDom();
      }, 2000);
      setTimeout(function () {
        readSkuFromDom();
        readProductAttributesFromDom();
        if (!_hasShownPanel && _pageEmbedded) showAllCapturedPanel();
      }, 5000);
    });
    setInterval(function () { tryShowWhenReady(); }, 300);
  }

  function md5(s) {
    function f(a,b,c,d,x,S,t){var n=(a+(b&c|~b&d)+x+t)|0;return ((n<<S)|(n>>>32-S))+b;}
    function g(a,b,c,d,x,S,t){var n=(a+(b&d|c&~d)+x+t)|0;return ((n<<S)|(n>>>32-S))+b;}
    function h(a,b,c,d,x,S,t){var n=(a+(b^c^d)+x+t)|0;return ((n<<S)|(n>>>32-S))+b;}
    function ii(a,b,c,d,x,S,t){var n=(a+(c^(b|~d))+x+t)|0;return ((n<<S)|(n>>>32-S))+b;}
    function cy(x,k){var a=x[0],b=x[1],c=x[2],d=x[3];a=f(a,b,c,d,k[0],7,-680876936);d=f(d,a,b,c,k[1],12,-389564586);c=f(c,d,a,b,k[2],17,606105819);b=f(b,c,d,a,k[3],22,-1044525330);a=f(a,b,c,d,k[4],7,-176418897);d=f(d,a,b,c,k[5],12,1200080426);c=f(c,d,a,b,k[6],17,-1473231341);b=f(b,c,d,a,k[7],22,-45705983);a=f(a,b,c,d,k[8],7,1770035416);d=f(d,a,b,c,k[9],12,-1958414417);c=f(c,d,a,b,k[10],17,-42063);b=f(b,c,d,a,k[11],22,-1990404162);a=f(a,b,c,d,k[12],7,1804603682);d=f(d,a,b,c,k[13],12,-40341101);c=f(c,d,a,b,k[14],17,-1502002290);b=f(b,c,d,a,k[15],22,1236535329);a=g(a,b,c,d,k[1],5,-165796510);d=g(d,a,b,c,k[6],9,-1069501632);c=g(c,d,a,b,k[11],14,643717713);b=g(b,c,d,a,k[0],20,-373897302);a=g(a,b,c,d,k[5],5,-701558691);d=g(d,a,b,c,k[10],9,38016083);c=g(c,d,a,b,k[15],14,-660478335);b=g(b,c,d,a,k[4],20,-405537848);a=g(a,b,c,d,k[9],5,568446438);d=g(d,a,b,c,k[14],9,-1019803690);c=g(c,d,a,b,k[3],14,-187363961);b=g(b,c,d,a,k[8],20,1163531501);a=g(a,b,c,d,k[13],5,-1444681467);d=g(d,a,b,c,k[2],9,-51403784);c=g(c,d,a,b,k[7],14,1735328473);b=g(b,c,d,a,k[12],20,-1926607734);a=h(a,b,c,d,k[5],4,-378558);d=h(d,a,b,c,k[8],11,-2022574463);c=h(c,d,a,b,k[11],16,1839030562);b=h(b,c,d,a,k[14],23,-35309556);a=h(a,b,c,d,k[1],4,-1530992060);d=h(d,a,b,c,k[4],11,1272893353);c=h(c,d,a,b,k[7],16,-155497632);b=h(b,c,d,a,k[10],23,-1094730640);a=h(a,b,c,d,k[13],4,681279174);d=h(d,a,b,c,k[0],11,-358537222);c=h(c,d,a,b,k[3],16,-722521979);b=h(b,c,d,a,k[6],23,76029189);a=h(a,b,c,d,k[9],4,-640364487);d=h(d,a,b,c,k[12],11,-421815835);c=h(c,d,a,b,k[15],16,530742520);b=h(b,c,d,a,k[2],23,-995338651);a=ii(a,b,c,d,k[0],6,-198630844);d=ii(d,a,b,c,k[7],10,1126891415);c=ii(c,d,a,b,k[14],15,-1416354905);b=ii(b,c,d,a,k[5],21,-57434055);a=ii(a,b,c,d,k[12],6,1700485571);d=ii(d,a,b,c,k[3],10,-1894986606);c=ii(c,d,a,b,k[10],15,-1051523);b=ii(b,c,d,a,k[1],21,-2054922799);a=ii(a,b,c,d,k[8],6,1873313359);d=ii(d,a,b,c,k[15],10,-30611744);c=ii(c,d,a,b,k[6],15,-1560198380);b=ii(b,c,d,a,k[13],21,1309151649);x[0]=(a+x[0])|0;x[1]=(b+x[1])|0;x[2]=(c+x[2])|0;x[3]=(d+x[3])|0;}
    function utf8(s){var i,c,arr=[];for(i=0;i<s.length;i++){c=s.charCodeAt(i);if(c<128)arr.push(c);else if(c<2048){arr.push(192|c>>6);arr.push(128|c&63);}else{arr.push(224|c>>12);arr.push(128|c>>6&63);arr.push(128|c&63);}}return arr;}
    var msg=utf8(s),len=msg.length,blen=(((len+8)-((len+8)%64))/64+1)*16,buf=[],i,j;for(i=0;i<blen;i++)buf[i]=0;for(i=0;i<len;i++)buf[i>>2]|=msg[i]<<((i%4)*8);buf[i>>2]|=128<<((i%4)*8);buf[blen-2]=len*8;var state=[1732584193,-271733879,-1732584194,271733878];for(i=0;i<blen;i+=16){var bl=[];for(j=0;j<16;j++)bl[j]=buf[i+j];cy(state,bl);}var hex='0123456789abcdef',out='';for(i=0;i<4;i++)for(j=0;j<4;j++)out+=hex.charAt((state[i]>>(j*8+4))&15)+hex.charAt((state[i]>>(j*8))&15);return out;
  }

  function getCookie(n) {
    var p = ('; ' + document.cookie).split('; ' + n + '=');
    return p.length === 2 ? p[1].split(';')[0].trim() : '';
  }

  /** 取 token；若为空则轮询几次（详情页可能异步写入 _m_h5_tk），cb(token 或 null) */
  function getTokenOrWait(cb) {
    var tk = getCookie('_m_h5_tk');
    var token = (tk && tk.indexOf('_') !== -1) ? tk.split('_')[0] : '';
    if (token) { cb(token); return; }
    var tries = 0;
    var maxTries = 6;
    var t = setInterval(function() {
      tries++;
      tk = getCookie('_m_h5_tk');
      token = (tk && tk.indexOf('_') !== -1) ? tk.split('_')[0] : '';
      if (token) { clearInterval(t); cb(token); return; }
      if (tries >= maxTries) { clearInterval(t); cb(null); }
    }, 500);
  }

  /** 无 token 时：用 fetch 请求 1688 首页（同站、credentials），服务端可能 Set-Cookie 写入 _m_h5_tk；不弹窗 */
  function fetchTokenByRequest(resultPre, cb) {
    if (resultPre) resultPre.textContent = '正在请求首页以获取 token（不弹窗），约 3～5 秒…';
    fetch('https://www.1688.com/', { method: 'GET', credentials: 'include' })
      .then(function() { pollToken(); })
      .catch(function() { pollToken(); });
    function pollToken() {
      var tries = 0;
      var iv = setInterval(function() {
        tries++;
        var tk = getCookie('_m_h5_tk');
        var token = (tk && tk.indexOf('_') !== -1) ? tk.split('_')[0] : '';
        if (token) {
          clearInterval(iv);
          cb(token);
          return;
        }
        if (resultPre && tries <= 12) resultPre.textContent = '等待 token…（' + tries + '）';
        if (tries >= 12) {
          clearInterval(iv);
          cb(null);
        }
      }, 500);
    }
  }

  /** 从链接或纯数字里解析出 offerId */
  function parseOfferIdFromInput(str) {
    if (!str || typeof str !== 'string') return null;
    str = str.trim();
    var m = str.match(/offer\/(\d+)\.html/);
    if (m) return m[1];
    if (/^\d+$/.test(str)) return str;
    return null;
  }

  /** 从当前搜索页 DOM 取第一个商品的 offerId */
  function getFirstOfferId() {
    var links = document.querySelectorAll('a[href*="/offer/"][href*=".html"]');
    for (var i = 0; i < links.length; i++) {
      var href = (links[i].getAttribute('href') || '').trim();
      if (!href) continue;
      var m = href.match(/\/offer\/(\d+)\.html/);
      if (m) return m[1];
    }
    return null;
  }

  /** 用已有 token 发详情请求；sign 与 body 的 data 必须完全一致（服务器用收到的 data 验签） */
  function doOfferDetailRequest(offerId, serviceName, token, cb) {
    try {
      window.__1688_api_sku_log__ = { apiAttempted: true, success: false, message: 'API请求中', offerId: String(offerId || '') };
    } catch (e) {}
    var done = function(err, json) {
      try {
        if (err) {
          window.__1688_api_sku_log__ = { apiAttempted: true, success: false, message: (err && err.message) || String(err) || '请求失败', offerId: String(offerId || '') };
        } else {
          var ok = isGoodDetailResponse(json);
          window.__1688_api_sku_log__ = { apiAttempted: true, success: ok, message: ok ? '成功' : (json && json.ret && json.ret[0]) || '接口返回无详情数据', offerId: String(offerId || '') };
        }
      } catch (e) {}
      cb(err, json);
    };
    var tk = getCookie('_m_h5_tk');
    var useToken = (tk && tk.indexOf('_') !== -1) ? tk.split('_')[0] : token;
    if (!useToken) useToken = token;
    var appKey = '12574478';
    var t = String(Date.now());
    var dataObj = { mmgaRequest: { serviceName: serviceName || 'offerPCConsignInfoService', offerId: parseInt(offerId, 10) } };
    var dataStr = JSON.stringify(dataObj);
    var signStr = useToken + '&' + t + '&' + appKey + '&' + dataStr;
    var sign = md5(signStr);
    var baseQuery = 'jsv=2.7.2&appKey=' + appKey + '&t=' + t + '&sign=' + sign + '&api=mtop.1688.mmga.offerdetail.service&v=1.0&type=originaljson&dataType=jsonp&timeout=20000';
    var referer = location.href || ('https://detail.1688.com/offer/' + offerId + '.html');
    var headers = { 'Accept': 'application/json', 'Referer': referer };

    function doPost() {
      var url = 'https://h5api.m.1688.com/h5/mtop.1688.mmga.offerdetail.service/1.0/?' + baseQuery;
      var postHeaders = Object.assign({ 'Content-Type': 'application/x-www-form-urlencoded' }, headers);
      return fetch(url, { method: 'POST', credentials: 'include', headers: postHeaders, body: 'data=' + encodeURIComponent(dataStr) })
        .then(function(r) { return r.json(); });
    }
    function doGet() {
      var url = 'https://h5api.m.1688.com/h5/mtop.1688.mmga.offerdetail.service/1.0/?' + baseQuery + '&data=' + encodeURIComponent(dataStr);
      return fetch(url, { method: 'GET', credentials: 'include', headers: headers })
        .then(function(r) { return r.json(); });
    }

    doPost().then(function(json) {
      var ret = json && json.ret && json.ret[0];
      if (ret && ret.indexOf('FAIL_SYS_ILLEGAL_ACCESS') !== -1) {
        doGet().then(function(j) { done(null, j); }).catch(function(e) { done(e, null); });
      } else {
        done(null, json);
      }
    }).catch(function(e) { done(e, null); });
  }

  /** 请求 1688 商品详情 API；无 token 时先 fetch 首页拉取（不弹窗），再发详情请求 */
  function fetchOfferDetail(offerId, serviceName, cb, resultPre) {
    serviceName = serviceName || 'offerPCConsignInfoService';
    getTokenOrWait(function(token) {
      if (token) {
        doOfferDetailRequest(offerId, serviceName, token, cb);
        return;
      }
      if (resultPre) {
        fetchTokenByRequest(resultPre, function(t) {
          if (t) doOfferDetailRequest(offerId, serviceName, t, cb);
          else cb(new Error('TOKEN_EMPTY'), null);
        });
      } else {
        cb(new Error('TOKEN_EMPTY'), null);
      }
    });
  }

  /** 是否为“成功且有商品详情”的响应（有 offerResult/consignInfo 或 ret 为 SUCCESS） */
  function isGoodDetailResponse(json) {
    if (!json) return false;
    var d = json.data;
    if (typeof d === 'string') try { d = JSON.parse(d); } catch (e) { return false; }
    if (d && d.result) {
      if (d.result.offerResult || d.result.consignInfo) return true;
    }
    if (d && d.success === true && (d.result || d.offerResult)) return true;
    var ret = json.ret && json.ret[0];
    if (ret && ret.indexOf('SUCCESS') === 0 && d) return true;
    return false;
  }

  /** 从详情接口结果里摘一段可读文本 */
  function summaryFromDetail(json) {
    if (!json || !json.data) return JSON.stringify(json).slice(0, 800);
    var d = json.data;
    if (typeof d === 'string') try { d = JSON.parse(d); } catch (e) { return d.slice(0, 800); }
    var parts = [];
    if (d.result && d.result.offerResult) {
      var o = d.result.offerResult;
      if (o.subject) parts.push('标题: ' + o.subject);
      if (o.priceRange) parts.push('价格: ' + o.priceRange);
      if (o.offerId) parts.push('offerId: ' + o.offerId);
    }
    if (d.result && d.result.consignInfo) {
      var c = d.result.consignInfo;
      if (c.subject) parts.push('标题: ' + c.subject);
      if (c.priceInfo) parts.push('价格信息: ' + JSON.stringify(c.priceInfo).slice(0, 200));
    }
    if (parts.length) return parts.join('\n');
    return JSON.stringify(d).slice(0, 600);
  }

  function showPanel() {
    if (document.getElementById(PANEL_ID)) return;
    var panel = document.createElement('div');
    panel.id = PANEL_ID;
    panel.setAttribute('data-1688-script', '1');
    panel.style.cssText = 'position:fixed!important;top:60px!important;right:20px!important;width:380px!important;max-height:85vh!important;background:#fff!important;border:2px solid #ff6700!important;border-radius:10px!important;box-shadow:0 8px 24px rgba(0,0,0,.25)!important;z-index:' + Z + '!important;font:14px/1.5 sans-serif!important;display:flex!important;flex-direction:column!important;font-family:Microsoft YaHei,sans-serif!important;';
    var head = document.createElement('div');
    head.style.cssText = 'padding:12px 14px;background:#ff6700;color:#fff;border-radius:8px 8px 0 0;cursor:move;user-select:none;font-weight:bold;';
    head.textContent = '1688 采集测试 - 功能菜单';
    var body = document.createElement('div');
    body.style.cssText = 'padding:14px;overflow:auto;flex:1;min-height:140px;';
    body.innerHTML =
      '<div style="margin-bottom:12px;padding:8px;background:#f8f8f8;border-radius:6px;border-left:4px solid #ff6700;"><strong>功能菜单</strong></div>' +
      '<label style="display:block;margin-bottom:4px;font-size:13px;color:#333;">链接或 offerId：</label>' +
      '<input id="_1688_input_link" type="text" placeholder="粘贴详情链接或输入 offerId" style="width:100%;box-sizing:border-box;padding:8px 10px;margin-bottom:8px;border:1px solid #ccc;border-radius:6px;font-size:13px;" />' +
      '<button id="_1688_btn_collect_one" style="display:block;width:100%;margin-bottom:8px;padding:10px 16px;background:#ff6700;color:#fff;border:none;border-radius:6px;cursor:pointer;font-size:14px;">③ 采集该商品</button>' +
      '<button id="_1688_btn_collect" style="display:block;width:100%;margin-bottom:8px;padding:10px 16px;background:#e55a00;color:#fff;border:none;border-radius:6px;cursor:pointer;font-size:14px;">① 采集第 1 个商品（搜索页）</button>' +
      '<button id="_1688_btn_hide" style="display:block;width:100%;margin-bottom:8px;padding:8px;background:#eee;color:#333;border:none;border-radius:6px;cursor:pointer;">② 隐藏面板</button>' +
      '<p style="color:#888;font-size:12px;margin:8px 0 0;">点③或①会打开详情页新窗口，弹窗内拦截到带详情的 API 后会全屏显示 JSON，点「复制」后可粘贴到浏览器采集页导入。</p>' +
      '<pre id="_1688_result" style="margin-top:12px;white-space:pre-wrap;word-break:break-all;font-size:11px;max-height:70vh;overflow:auto;background:#f5f5f5;padding:10px;border-radius:4px;border:1px solid #eee;"></pre>';
    panel.appendChild(head);
    panel.appendChild(body);
    document.body.appendChild(panel);

    var dragging = false, dx = 0, dy = 0;
    head.addEventListener('mousedown', function(e) { dragging = true; dx = e.clientX - panel.getBoundingClientRect().left; dy = e.clientY - panel.getBoundingClientRect().top; });
    document.addEventListener('mousemove', function(e) {
      if (!dragging) return;
      panel.style.left = (e.clientX - dx) + 'px';
      panel.style.top = (e.clientY - dy) + 'px';
      panel.style.right = 'auto';
    });
    document.addEventListener('mouseup', function() { dragging = false; });

    var inputLink = panel.querySelector('#_1688_input_link');
    var collectOneBtn = panel.querySelector('#_1688_btn_collect_one');
    var hideBtn = panel.querySelector('#_1688_btn_hide');
    var collectBtn = panel.querySelector('#_1688_btn_collect');
    var resultPre = panel.querySelector('#_1688_result');

    if (inputLink && /detail\.1688\.com\/offer\/(\d+)\.html/.test(location.href)) {
      var currentId = location.href.match(/\/offer\/(\d+)\.html/)[1];
      inputLink.placeholder = '当前页 offerId: ' + currentId;
      inputLink.value = currentId;
    }
    if (hideBtn) hideBtn.addEventListener('click', function() { panel.style.display = 'none'; });
    function setResultTokenError() {
      if (resultPre) resultPre.textContent = '【令牌为空】原因：_m_h5_tk 由 1688 页面 JS 在首页/搜索页加载时请求并写入，仅 fetch 首页拿不到。请先新开标签打开 https://www.1688.com 等加载完，再回本页点「③ 采集该商品」。';
    }
    if (collectOneBtn && resultPre) collectOneBtn.addEventListener('click', function() {
      var raw = inputLink ? inputLink.value.trim() : '';
      var offerId = parseOfferIdFromInput(raw);
      if (!offerId) {
        resultPre.textContent = '请输入详情链接（如 https://detail.1688.com/offer/946752542821.html）或纯数字 offerId。';
        return;
      }
      var detailUrl = 'https://detail.1688.com/offer/' + offerId + '.html';
      var w = window.open(detailUrl, '1688_detail_' + offerId, 'width=900,height=700');
      if (!w || w.closed) {
        resultPre.textContent = '弹窗被浏览器拦截。请允许 1688 站点弹窗（地址栏右侧或浏览器设置）后重试。';
      } else {
        resultPre.textContent = '已打开详情页，请在弹窗中查看并复制 JSON，可粘贴到浏览器采集页导入。';
      }
    });
    if (collectBtn) collectBtn.addEventListener('click', function() {
      var offerId = getFirstOfferId();
      if (!offerId) {
        if (resultPre) resultPre.textContent = '未找到商品链接（请确保在搜索列表页且页面已加载完）。';
        return;
      }
      var detailUrl = 'https://detail.1688.com/offer/' + offerId + '.html';
      var w = window.open(detailUrl, '1688_detail_' + offerId, 'width=900,height=700');
      if (!w || w.closed) {
        if (resultPre) resultPre.textContent = '弹窗被浏览器拦截。请允许 1688 站点弹窗后重试。';
      } else if (resultPre) {
        resultPre.textContent = '已打开详情页，请在弹窗中查看并复制 JSON，可粘贴到浏览器采集页导入。';
      }
    });

    panel.style.display = '';
    return true;
  }

  /** 显示/隐藏面板（供小按钮调用） */
  function togglePanel() {
    var panel = document.getElementById(PANEL_ID);
    if (panel) {
      panel.style.display = panel.style.display === 'none' ? '' : 'none';
      return;
    }
    showPanel();
  }

  /** 右下角悬浮按钮，点击打开/关闭面板 */
  function addFloatingButton() {
    if (document.getElementById(BTN_ID)) return;
    var btn = document.createElement('button');
    btn.id = BTN_ID;
    btn.setAttribute('data-1688-script', '1');
    btn.textContent = '采集';
    btn.title = '点击打开 1688 采集面板';
    btn.style.cssText = 'position:fixed!important;bottom:28px!important;right:28px!important;width:56px!important;height:56px!important;border-radius:50%!important;background:#ff6700!important;color:#fff!important;border:3px solid #fff!important;cursor:pointer!important;font-size:14px!important;font-weight:bold!important;z-index:' + (Z - 1) + '!important;box-shadow:0 4px 12px rgba(0,0,0,.3)!important;';
    btn.onclick = togglePanel;
    document.body.appendChild(btn);
  }

  function injectUI() {
    try {
      if (!document.body) return false;
      addFloatingButton();
      if (!document.getElementById(PANEL_ID)) showPanel();
      return true;
    } catch (e) { return false; }
  }

  var done = false;
  var tries = 0;
  var maxTries = 80;
  var t = setInterval(function() {
    if (done || tries >= maxTries) { clearInterval(t); return; }
    tries++;
    if (injectUI()) done = true;
  }, 250);

  if (document.body) injectUI();
  document.addEventListener('DOMContentLoaded', function() { injectUI(); });
  window.addEventListener('load', function() { injectUI(); });
})();
