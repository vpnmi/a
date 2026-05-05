// ==UserScript==
// @name         闲鱼收货地址页 - 抓包
// @namespace    http://tampermonkey.net/
// @version      1.3
// @description  在添加/编辑收货地址页拦截 fetch/XHR，抓提交地址等 mtop 请求，便于查看 API 与参数
// @match        https://h5.m.goofish.com/app/vip/receiver-address/*
// @grant        none
// @run-at       document-start
// ==/UserScript==

(function () {
  'use strict';

  var logs = [];
  var MAX_LOGS = 50;

  function addLog(method, url, reqBody, resText, isFetch) {
    var item = {
      time: new Date().toLocaleTimeString(),
      method: method,
      url: url,
      requestBody: reqBody || '',
      responseText: resText || '',
      isFetch: isFetch
    };
    logs.push(item);
    if (logs.length > MAX_LOGS) logs.shift();
    console.log('[闲鱼地址抓包]', method, url, item);
    updatePanel();
  }

  function formatItemText(l) {
    return l.time + ' ' + l.method + ' ' + l.url + '\n' +
      (l.requestBody ? 'Request: ' + l.requestBody + '\n' : '') +
      (l.responseText ? 'Response: ' + l.responseText + '\n' : '') + '---';
  }

  function updatePanel() {
    var wrap = document.getElementById('goofish-address-capture-wrap');
    if (!wrap) return;
    var listEl = document.getElementById('goofish-address-capture-list');
    if (!listEl) return;
    listEl.innerHTML = '';
    if (logs.length === 0) {
      listEl.innerHTML = '<div style="padding:12px;color:#888;">点击「保存」后，此处会显示抓到的请求…</div>';
      return;
    }
    logs.forEach(function (l, idx) {
      var shortUrl = l.url.length > 60 ? l.url.slice(0, 60) + '…' : l.url;
      var apiMatch = l.url.match(/api=([^&]+)/);
      var label = apiMatch ? apiMatch[1] : shortUrl;
      var itemWrap = document.createElement('div');
      itemWrap.className = 'goofish-cap-item';
      itemWrap.style.cssText = 'border-bottom:1px solid #333;';
      var header = document.createElement('div');
      header.style.cssText = 'padding:6px 10px;background:#2d2d2d;cursor:pointer;display:flex;align-items:center;gap:8px;flex-wrap:wrap;';
      var arrow = document.createElement('span');
      arrow.className = 'goofish-cap-arrow';
      arrow.textContent = '▼';
      arrow.style.cssText = 'color:#888;font-size:10px;width:14px;';
      var title = document.createElement('span');
      title.style.cssText = 'flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;';
      title.textContent = l.time + ' ' + l.method + ' ' + label;
      title.title = l.url;
      var copyBtn = document.createElement('button');
      copyBtn.textContent = '复制';
      copyBtn.style.cssText = 'padding:2px 8px;background:#555;color:#fff;border:none;border-radius:4px;cursor:pointer;font-size:11px;flex-shrink:0;';
      copyBtn.onclick = function (ev) {
        ev.stopPropagation();
        var text = formatItemText(l);
        navigator.clipboard.writeText(text).then(function () {
          copyBtn.textContent = '已复制';
          setTimeout(function () { copyBtn.textContent = '复制'; }, 1200);
        });
      };
      header.appendChild(arrow);
      header.appendChild(title);
      header.appendChild(copyBtn);
      var body = document.createElement('div');
      body.className = 'goofish-cap-body';
      body.style.cssText = 'padding:8px 10px;background:#252525;font-size:10px;white-space:pre-wrap;word-break:break-all;max-height:180px;overflow:auto;border-left:3px solid #444;';
      var reqPart = l.requestBody ? 'Request:\n' + (l.requestBody.length > 800 ? l.requestBody.slice(0, 800) + '\n...[截断]' : l.requestBody) + '\n\n' : '';
      var resPart = l.responseText ? 'Response:\n' + (l.responseText.length > 800 ? l.responseText.slice(0, 800) + '\n...[截断]' : l.responseText) : '';
      body.textContent = reqPart + resPart || '(无内容)';
      itemWrap.appendChild(header);
      itemWrap.appendChild(body);
      itemWrap._expanded = true;
      header.onclick = function (ev) {
        if (ev.target === copyBtn) return;
        itemWrap._expanded = !itemWrap._expanded;
        body.style.display = itemWrap._expanded ? 'block' : 'none';
        arrow.textContent = itemWrap._expanded ? '▼' : '▶';
      };
      listEl.appendChild(itemWrap);
    });
  }

  function showPanel() {
    if (document.getElementById('goofish-address-capture-wrap')) return;
    var wrap = document.createElement('div');
    wrap.id = 'goofish-address-capture-wrap';
    var w = 420, h = 320;
    wrap.style.cssText = 'position:fixed;left:' + (window.innerWidth - w) + 'px;top:' + (window.innerHeight - h) + 'px;width:' + w + 'px;height:' + h + 'px;z-index:2147483647;background:#1e1e1e;color:#d4d4d4;font-family:monospace;font-size:11px;border:1px solid #444;border-radius:8px;overflow:hidden;display:flex;flex-direction:column;box-shadow:0 2px 12px rgba(0,0,0,0.3);';
    var head = document.createElement('div');
    head.style.cssText = 'padding:8px 12px;background:#333;display:flex;align-items:center;gap:8px;cursor:move;user-select:none;-webkit-user-select:none;';
    head.title = '拖动可移动面板';
    head.innerHTML = '<span style="color:#ffcc00;">闲鱼地址抓包</span>' +
      '<button id="goofish-address-capture-copyall" style="padding:4px 10px;background:#555;color:#fff;border:none;border-radius:4px;cursor:pointer;">全部复制</button>' +
      '<button id="goofish-address-capture-clear" style="padding:4px 10px;background:#555;color:#fff;border:none;border-radius:4px;cursor:pointer;">清空</button>' +
      '<button id="goofish-address-capture-close" style="padding:4px 10px;background:#555;color:#fff;border:none;border-radius:4px;cursor:pointer;">关闭</button>';
    var listEl = document.createElement('div');
    listEl.id = 'goofish-address-capture-list';
    listEl.style.cssText = 'flex:1;overflow:auto;min-height:0;';
    wrap.appendChild(head);
    wrap.appendChild(listEl);
    document.body.appendChild(wrap);
    document.getElementById('goofish-address-capture-copyall').onclick = function () {
      if (logs.length === 0) return;
      var text = logs.map(formatItemText).join('\n');
      navigator.clipboard.writeText(text).then(function () {
        var btn = document.getElementById('goofish-address-capture-copyall');
        if (btn) { btn.textContent = '已复制全部'; setTimeout(function () { btn.textContent = '全部复制'; }, 1200); }
      });
    };
    document.getElementById('goofish-address-capture-clear').onclick = function () {
      logs.length = 0;
      updatePanel();
    };
    document.getElementById('goofish-address-capture-close').onclick = function () { wrap.remove(); };
    // 拖动：标题栏 mousedown 开始，document mousemove/mouseup 结束
    head.addEventListener('mousedown', function (e) {
      if (e.target && (e.target.id === 'goofish-address-capture-clear' || e.target.id === 'goofish-address-capture-close')) return;
      var startX = e.clientX, startY = e.clientY;
      var startLeft = parseInt(wrap.style.left, 10) || 0, startTop = parseInt(wrap.style.top, 10) || 0;
      function onMove(ev) {
        var dx = ev.clientX - startX, dy = ev.clientY - startY;
        wrap.style.left = Math.max(0, startLeft + dx) + 'px';
        wrap.style.top = Math.max(0, startTop + dy) + 'px';
      }
      function onUp() {
        document.removeEventListener('mousemove', onMove);
        document.removeEventListener('mouseup', onUp);
      }
      document.addEventListener('mousemove', onMove);
      document.addEventListener('mouseup', onUp);
    });
    updatePanel();
  }

  // 关心：mtop、address、保存地址 API 名、ARMS 上报（r.png 用 Image 打点，需单独拦）
  function isRelevant(url) {
    if (!url || typeof url !== 'string') return false;
    return url.indexOf('mtop') !== -1 || url.indexOf('address') !== -1 ||
      url.indexOf('h5api.m.goofish.com') !== -1 || url.indexOf('updateDeliverAddress') !== -1 ||
      url.indexOf('arms-retcode.aliyuncs.com') !== -1;
  }

  // 拦截 fetch
  var _fetch = window.fetch;
  window.fetch = function (input, init) {
    var url = typeof input === 'string' ? input : (input && input.url) || '';
    if (!isRelevant(url)) return _fetch.apply(this, arguments);
    var method = (init && init.method) || 'GET';
    var body = (init && init.body) || '';
    return _fetch.apply(this, arguments).then(function (res) {
      var clone = res.clone();
      clone.text().then(function (text) {
        addLog(method, url, typeof body === 'string' ? body : (body ? '[Body]' : ''), text, true);
      }).catch(function () {});
      return res;
    });
  };

  // 拦截 XHR
  var _open = XMLHttpRequest.prototype.open;
  var _send = XMLHttpRequest.prototype.send;
  XMLHttpRequest.prototype.open = function (method, url) {
    this._goofishAddrUrl = url;
    this._goofishAddrMethod = method;
    return _open.apply(this, arguments);
  };
  XMLHttpRequest.prototype.send = function (body) {
    var xhr = this;
    var url = xhr._goofishAddrUrl || '';
    var method = (xhr._goofishAddrMethod || 'GET').toUpperCase();
    if (!isRelevant(url)) return _send.apply(this, arguments);
    var _onReady = xhr.onreadystatechange;
    xhr.onreadystatechange = function () {
      if (xhr.readyState === 4) {
        addLog(method, url, typeof body === 'string' ? body : (body ? '[Body]' : ''), xhr.responseText, false);
      }
      if (_onReady) _onReady.apply(this, arguments);
    };
    return _send.apply(this, arguments);
  };

  // 拦截「图片 beacon」：ARMS 用 new Image(); img.src = url 上报，不走 fetch/XHR
  try {
    var _imgSrcDesc = Object.getOwnPropertyDescriptor(HTMLImageElement.prototype, 'src');
    if (_imgSrcDesc && _imgSrcDesc.set) {
      Object.defineProperty(HTMLImageElement.prototype, 'src', {
        set: function (url) {
          if (url && isRelevant(url)) {
            addLog('GET', url, '', '(Image beacon)', true);
          }
          _imgSrcDesc.set.call(this, url);
        },
        get: _imgSrcDesc.get,
        configurable: true,
        enumerable: _imgSrcDesc.enumerable
      });
    }
  } catch (e) {
    console.warn('[闲鱼地址抓包] Image src hook 失败', e);
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', function () {
      setTimeout(showPanel, 800);
    });
  } else {
    setTimeout(showPanel, 800);
  }
})();
