// ==UserScript==
// @name         闲鱼详情采集 - 拦截模式
// @namespace    http://tampermonkey.net/
// @version      1.1
// @description  详情API返回后拦截后续请求，仅采集已加载的详情内容，与登录状态采集结果一致
// @match        https://www.goofish.com/item*
// @match        https://goofish.com/item*
// @grant        none
// @run-at       document-start
// ==/UserScript==

(function () {
  'use strict';

  var DETAIL_API = 'mtop.taobao.idle.pc.detail';
  var gotDetail = false;
  var detailData = null;

  function isDetailApiUrl(url) {
    return typeof url === 'string' && url.indexOf(DETAIL_API) >= 0;
  }

  // 精简为与 fetch_item_detail._parse_detail 所需一致，去掉空对象、追踪、卖家其他商品等冗余
  function trimForCollect(raw) {
    if (!raw || typeof raw !== 'object') return raw;
    var d = raw.data;
    if (!d || typeof d !== 'object') return raw;
    var out = { api: raw.api, ret: raw.ret, v: raw.v, data: {} };
    if (d.itemDO) out.data.itemDO = trimItemDO(d.itemDO);
    if (d.sellerDO) out.data.sellerDO = trimSellerDO(d.sellerDO);
    if (d.itemCatDTO) out.data.itemCatDTO = d.itemCatDTO;
    if (d.itemAddrDTO) out.data.itemAddrDTO = d.itemAddrDTO;
    if (d.categoryDO) out.data.categoryDO = d.categoryDO;
    if (d.category) out.data.category = d.category;
    if (d.itemCategoryDO) out.data.itemCategoryDO = d.itemCategoryDO;
    if (d.skuList) out.data.skuList = d.skuList;
    return out;
  }

  function trimItemDO(item) {
    if (!item || typeof item !== 'object') return item;
    var o = {};
    for (var k in item) {
      if (k === 'sellerItems' || k === 'trackParams' || k === 'secuGuide' || k === 'charitableTag') continue;
      if (k === 'imageInfos' && Array.isArray(item[k])) {
        o[k] = item[k].map(function (img) {
          return { url: img.url, widthSize: img.widthSize, heightSize: img.heightSize, major: img.major };
        });
        continue;
      }
      if (item[k] != null) o[k] = item[k];
    }
    return o;
  }

  function trimSellerDO(seller) {
    if (!seller || typeof seller !== 'object') return seller;
    var o = {};
    for (var k in seller) {
      if (k === 'sellerItems') continue;
      if (seller[k] != null) o[k] = seller[k];
    }
    return o;
  }

  function captureAndBlock() {
    gotDetail = true;
    try {
      var style = document.createElement('style');
      style.textContent = 'body{display:none!important}';
      (document.head || document.documentElement).appendChild(style);
    } catch (e) {}
    showResult();
  }

  function showResult() {
    if (!detailData) return;
    var cleaned = trimForCollect(detailData);
    var panel = document.createElement('div');
    panel.id = 'goofish-detail-intercept-panel';
    panel.style.cssText = 'position:fixed;top:0;left:0;right:0;bottom:0;z-index:2147483647;background:#fff;overflow:auto;padding:20px;font-family:monospace;font-size:12px;';
    var ok = detailData.ret && detailData.ret[0] && String(detailData.ret[0]).indexOf('SUCCESS') >= 0;
    panel.innerHTML = '<div style="margin-bottom:12px;"><button id="goofish-close-panel" style="padding:8px 16px;background:#ff6a00;color:#fff;border:none;border-radius:6px;cursor:pointer;">关闭</button> ' +
      '<button id="goofish-copy-btn" style="margin-left:8px;padding:8px 16px;background:#4a90d9;color:#fff;border:none;border-radius:6px;cursor:pointer;">复制</button> ' +
      (ok ? '<span style="color:green">采集成功（与登录状态一致）</span>' : '<span style="color:red">API 异常: ' + (detailData.ret && detailData.ret[0] ? detailData.ret[0] : '') + '</span>') + '</div>' +
      '<pre id="goofish-detail-pre" style="white-space:pre-wrap;word-break:break-all;">' + JSON.stringify(cleaned, null, 2) + '</pre>';
    document.documentElement.appendChild(panel);
    document.getElementById('goofish-close-panel').onclick = function () { panel.remove(); };
    document.getElementById('goofish-copy-btn').onclick = function () {
      navigator.clipboard.writeText(JSON.stringify(cleaned)).then(function () {
        var btn = document.getElementById('goofish-copy-btn');
        if (btn) { btn.textContent = '已复制'; setTimeout(function () { btn.textContent = '复制'; }, 1500); }
      });
    };
  }

  // 拦截 fetch
  var _fetch = window.fetch;
  window.fetch = function (input, init) {
    var url = typeof input === 'string' ? input : (input && input.url) || '';
    if (gotDetail) {
      return Promise.reject(new Error('已拦截'));
    }
    return _fetch.apply(this, arguments).then(function (res) {
      if (!gotDetail && isDetailApiUrl(url)) {
        var clone = res.clone();
        clone.json().then(function (json) {
          detailData = json;
          captureAndBlock();
        }).catch(function () {});
      }
      return res;
    });
  };

  // 拦截 XMLHttpRequest
  var _open = XMLHttpRequest.prototype.open;
  var _send = XMLHttpRequest.prototype.send;
  XMLHttpRequest.prototype.open = function (method, url) {
    this._goofishUrl = url;
    return _open.apply(this, arguments);
  };
  XMLHttpRequest.prototype.send = function () {
    var xhr = this;
    var url = xhr._goofishUrl || '';
    if (gotDetail) {
      return; // 不发起请求
    }
    var _onReady = xhr.onreadystatechange;
    xhr.onreadystatechange = function () {
      if (xhr.readyState === 4 && !gotDetail && isDetailApiUrl(url)) {
        try {
          var text = xhr.responseText;
          if (text) {
            detailData = JSON.parse(text);
            captureAndBlock();
          }
        } catch (e) {}
      }
      if (_onReady) _onReady.apply(this, arguments);
    };
    return _send.apply(this, arguments);
  };

  // 页面加载完仍未捕获时显示提示（可能不是详情页或 API 失败）
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', function () {
      setTimeout(function () {
        if (!gotDetail && !detailData) {
          var tip = document.createElement('div');
          tip.id = 'goofish-intercept-tip';
          tip.style.cssText = 'position:fixed;bottom:20px;right:20px;z-index:99999;padding:12px 20px;background:#333;color:#fff;border-radius:8px;font-size:13px;';
          tip.textContent = '未捕获到详情 API，请确保在商品详情页且页面已加载';
          document.body.appendChild(tip);
          setTimeout(function () { tip.remove(); }, 5000);
        }
      }, 3000);
    });
  }
})();
