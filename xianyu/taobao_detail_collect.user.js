// ==UserScript==
// @name         淘宝/天猫商品详情采集
// @namespace    http://tampermonkey.net/
// @version      2.4
// @description  拦截/页面注入 getdetail；或手动请求（按资料用毫秒 t+正确 sign）。稳定采集可申请开放平台 taobao.item.get
// @match        *://detail.tmall.com/*
// @match        *://item.taobao.com/*
// @match        *://*.taobao.com/*
// @match        *://*.tmall.com/*
// @grant        none
// @run-at       document-start
// ==/UserScript==

(function () {
  'use strict';

  window.__tdcIntercepted = null;

  function md5(s) {
    function f(a,b,c,d,x,S,t){var n=(a+(b&c|~b&d)+x+t)|0;return ((n<<S)|(n>>>32-S))+b;}
    function g(a,b,c,d,x,S,t){var n=(a+(b&d|c&~d)+x+t)|0;return ((n<<S)|(n>>>32-S))+b;}
    function h(a,b,c,d,x,S,t){var n=(a+(b^c^d)+x+t)|0;return ((n<<S)|(n>>>32-S))+b;}
    function ii(a,b,c,d,x,S,t){var n=(a+(c^(b|~d))+x+t)|0;return ((n<<S)|(n>>>32-S))+b;}
    function cy(x,k){var a=x[0],b=x[1],c=x[2],d=x[3];a=f(a,b,c,d,k[0],7,-680876936);d=f(d,a,b,c,k[1],12,-389564586);c=f(c,d,a,b,k[2],17,606105819);b=f(b,c,d,a,k[3],22,-1044525330);a=f(a,b,c,d,k[4],7,-176418897);d=f(d,a,b,c,k[5],12,1200080426);c=f(c,d,a,b,k[6],17,-1473231341);b=f(b,c,d,a,k[7],22,-45705983);a=f(a,b,c,d,k[8],7,1770035416);d=f(d,a,b,c,k[9],12,-1958414417);c=f(c,d,a,b,k[10],17,-42063);b=f(b,c,d,a,k[11],22,-1990404162);a=f(a,b,c,d,k[12],7,1804603682);d=f(d,a,b,c,k[13],12,-40341101);c=f(c,d,a,b,k[14],17,-1502002290);b=f(b,c,d,a,k[15],22,1236535329);a=g(a,b,c,d,k[1],5,-165796510);d=g(d,a,b,c,k[6],9,-1069501632);c=g(c,d,a,b,k[11],14,643717713);b=g(b,c,d,a,k[0],20,-373897302);a=g(a,b,c,d,k[5],5,-701558691);d=g(d,a,b,c,k[10],9,38016083);c=g(c,d,a,b,k[15],14,-660478335);b=g(b,c,d,a,k[4],20,-405537848);a=g(a,b,c,d,k[9],5,568446438);d=g(d,a,b,c,k[14],9,-1019803690);c=g(c,d,a,b,k[3],14,-187363961);b=g(b,c,d,a,k[8],20,1163531501);a=g(a,b,c,d,k[13],5,-1444681467);d=g(d,a,b,c,k[2],9,-51403784);c=g(c,d,a,b,k[7],14,1735328473);b=g(b,c,d,a,k[12],20,-1926607734);a=h(a,b,c,d,k[5],4,-378558);d=h(d,a,b,c,k[8],11,-2022574463);c=h(c,d,a,b,k[11],16,1839030562);b=h(b,c,d,a,k[14],23,-35309556);a=h(a,b,c,d,k[1],4,-1530992060);d=h(d,a,b,c,k[4],11,1272893353);c=h(c,d,a,b,k[7],16,-155497632);b=h(b,c,d,a,k[10],23,-1094730640);a=h(a,b,c,d,k[13],4,681279174);d=h(d,a,b,c,k[0],11,-358537222);c=h(c,d,a,b,k[3],16,-722521979);b=h(b,c,d,a,k[6],23,76029189);a=h(a,b,c,d,k[9],4,-640364487);d=h(d,a,b,c,k[12],11,-421815835);c=h(c,d,a,b,k[15],16,530742520);b=h(b,c,d,a,k[2],23,-995338651);a=ii(a,b,c,d,k[0],6,-198630844);d=ii(d,a,b,c,k[7],10,1126891415);c=ii(c,d,a,b,k[14],15,-1416354905);b=ii(b,c,d,a,k[5],21,-57434055);a=ii(a,b,c,d,k[12],6,1700485571);d=ii(d,a,b,c,k[3],10,-1894986606);c=ii(c,d,a,b,k[10],15,-1051523);b=ii(b,c,d,a,k[1],21,-2054922799);a=ii(a,b,c,d,k[8],6,1873313359);d=ii(d,a,b,c,k[15],10,-30611744);c=ii(c,d,a,b,k[6],15,-1560198380);b=ii(b,c,d,a,k[13],21,1309151649);x[0]=(a+x[0])|0;x[1]=(b+x[1])|0;x[2]=(c+x[2])|0;x[3]=(d+x[3])|0;}
    function utf8(s){var i,c,arr=[];for(i=0;i<s.length;i++){c=s.charCodeAt(i);if(c<128)arr.push(c);else if(c<2048){arr.push(192|c>>6);arr.push(128|c&63);}else{arr.push(224|c>>12);arr.push(128|c>>6&63);arr.push(128|c&63);}}return arr;}
    var msg=utf8(s),len=msg.length,blen=(((len+8)-((len+8)%64))/64+1)*16,buf=[],i;for(i=0;i<blen;i++)buf[i]=0;for(i=0;i<len;i++)buf[i>>2]|=msg[i]<<((i%4)*8);buf[i>>2]|=128<<((i%4)*8);buf[blen-2]=len*8;var state=[1732584193,-271733879,-1732584194,271733878];for(i=0;i<blen;i+=16){var bl=[];for(var j=0;j<16;j++)bl[j]=buf[i+j];cy(state,bl);}var hex='0123456789abcdef',out='';for(i=0;i<4;i++)for(j=0;j<4;j++)out+=hex.charAt((state[i]>>(j*8+4))&15)+hex.charAt((state[i]>>(j*8))&15);return out;
  }

  function getCookie(n) {
    var p = ('; ' + document.cookie).split('; ' + n + '=');
    return p.length === 2 ? p[1].split(';')[0] : '';
  }

  function buildGetDetailUrl(itemId, callbackName) {
    callbackName = callbackName || 'mtopjsonp1';
    var tk = getCookie('_m_h5_tk') || '';
    var token = tk.indexOf('_') !== -1 ? tk.split('_')[0] : '';
    var appKey = '12574478';
    var t = String(Math.floor(Date.now() / 1000));
    var dataObj = { itemNumId: itemId };
    var dataStr = JSON.stringify(dataObj);
    var signStr = token ? (token + '&' + t + '&' + appKey + '&' + dataStr) : '';
    var sign = signStr ? md5(signStr) : '';
    var dataEnc = encodeURIComponent(dataStr);
    return 'https://h5api.m.taobao.com/h5/mtop.taobao.detail.getdetail/6.0/?jsv=2.7.2&appKey=' + appKey + '&t=' + t + '&sign=' + sign + '&v=6.0&type=jsonp&dataType=jsonp&api=mtop.taobao.detail.getdetail&callback=' + callbackName + '&data=' + dataEnc;
  }

  function parseId(s) {
    s = (s || '').trim();
    if (!s) return null;
    var m = s.match(/[?&]id=(\d+)/);
    if (m) return m[1];
    if (/^\d{10,}$/.test(s)) return s;
    return null;
  }

  // 在页面上下文注入：挂钩子，把 getdetail 响应写入 window.__taobaoDetailGetDetailBody 并 postMessage
  var injectScript = function () {
    var code = function () {
      function isGetDetailUrl(url) {
        if (!url || typeof url !== 'string') return false;
        return url.indexOf('h5api.m.taobao.com') !== -1 && (url.indexOf('getdetail') !== -1 || url.indexOf('mtop.taobao.detail') !== -1);
      }
      function isGetDetailResponse(json) {
        return json && typeof json === 'object' && (json.api === 'mtop.taobao.detail.getdetail' || (String(json.api || '').indexOf('getdetail') !== -1 && (json.ret || json.data !== undefined)));
      }
      function isMtopUrl(url) {
        if (!url || typeof url !== 'string') return false;
        return url.indexOf('h5api.m.taobao.com') !== -1 || url.indexOf('h5api.m.tmall.com') !== -1;
      }
      function send(data) {
        window.__taobaoDetailGetDetailBody = data;
        try { window.postMessage({ type: 'tdc-detail', url: data.url, raw: data.raw, json: data.json }, '*'); } catch (e) {}
      }
      var origOpen = XMLHttpRequest.prototype.open;
      var origSend = XMLHttpRequest.prototype.send;
      XMLHttpRequest.prototype.open = function (m, u) { this._u = u; return origOpen.apply(this, arguments); };
      XMLHttpRequest.prototype.send = function () {
        var xhr = this, u = xhr._u;
        var byUrl = u && isGetDetailUrl(u), byMtop = u && isMtopUrl(u);
        if (byUrl || byMtop) {
          xhr.addEventListener('load', function () {
            if (xhr.readyState === 4 && xhr.responseText) {
              var json = null;
              try { json = JSON.parse(xhr.responseText); } catch (e) {}
              if (byUrl || (json && isGetDetailResponse(json))) send({ url: u, raw: xhr.responseText, json: json });
            }
          });
        }
        return origSend.apply(this, arguments);
      };
      var origF = window.fetch;
      window.fetch = function (url, opts) {
        var u = (typeof url === 'string' ? url : (url && url.url)) || '';
        var byUrl = isGetDetailUrl(u), byMtop = isMtopUrl(u);
        if (byUrl || byMtop) {
          return origF.apply(this, arguments).then(function (r) {
            var c = r.clone();
            c.text().then(function (text) {
              var json = null;
              try { json = JSON.parse(text); } catch (e) {}
              if (byUrl || (json && isGetDetailResponse(json))) send({ url: u, raw: text, json: json });
            }).catch(function () {});
            return r;
          });
        }
        return origF.apply(this, arguments);
      };
      ['mtopjsonp1','mtopjsonp2','mtopjsonp3','mtopjsonp4','mtopjsonp5'].forEach(function (name) {
        var r;
        try {
          Object.defineProperty(window, name, { configurable: true, enumerable: true,
            get: function () { return r; },
            set: function (fn) {
              r = function (data) {
                if (data && typeof data === 'object' && (String(data.api || '').indexOf('getdetail') !== -1 && (data.ret || data.data !== undefined)))
                  send({ url: '(JSONP)', raw: JSON.stringify(data), json: data });
                if (typeof fn === 'function') return fn.apply(this, arguments);
              };
            }
          });
        } catch (e) {}
      });
      var origCE = document.createElement.bind(document);
      document.createElement = function (tag) {
        var el = origCE(tag);
        if (String(tag).toLowerCase() === 'script') {
          var nativeSrc = Object.getOwnPropertyDescriptor(HTMLScriptElement.prototype, 'src');
          var v = '';
          Object.defineProperty(el, 'src', {
            get: function () { return v; },
            set: function (url) {
              v = url;
              if (url && isGetDetailUrl(url)) {
                var m = url.match(/[?&]callback=([^&]+)/);
                var cb = m ? decodeURIComponent(m[1].replace(/\+/g, ' ')).trim() : '';
                if (cb && !window['_tdc_' + cb]) {
                  window['_tdc_' + cb] = true;
                  var orig = window[cb];
                  window[cb] = function (data) {
                    if (data && typeof data === 'object' && (String(data.api || '').indexOf('getdetail') !== -1 && (data.ret || data.data !== undefined)))
                      send({ url: url, raw: JSON.stringify(data), json: data });
                    if (typeof orig === 'function') return orig.apply(this, arguments);
                  };
                }
              }
              if (nativeSrc && nativeSrc.set) nativeSrc.set.call(el, url);
            }, configurable: true, enumerable: true
          });
        }
        return el;
      };
    };
    var script = document.createElement('script');
    script.textContent = '(' + code.toString() + ')();';
    (document.documentElement || document.head).appendChild(script);
    script.remove();
  };
  injectScript();

  // 油猴侧：只监听 postMessage，收到后当作「读到的已加载内容」展示
  window.addEventListener('message', function (e) {
    if (!e.data || e.data.type !== 'tdc-detail') return;
    var payload = { url: e.data.url, raw: e.data.raw, json: e.data.json };
    window.__tdcIntercepted = payload;
    try { window.dispatchEvent(new CustomEvent('tdc-intercepted', { detail: payload })); } catch (err) {}
  });

  function showPanel() {
    if (document.getElementById('tdc-cp')) return;
    var w = document.createElement('div');
    w.id = 'tdc-cp';
    w.setAttribute('data-tdc', '1');
    w.style.cssText = 'position:fixed!important;left:20px!important;top:20px!important;z-index:2147483647!important;width:400px!important;background:#fff!important;border:3px solid #ff6700!important;border-radius:8px!important;box-shadow:0 8px 24px rgba(0,0,0,.3)!important;font-family:sans-serif!important;font-size:14px!important;';
    w.innerHTML = '<div style="padding:12px;background:#ff6700;color:#fff;font-weight:bold;font-size:16px;">淘宝详情采集</div>' +
      '<div style="padding:14px;">' +
      '<p style="color:#666;margin:0 0 8px;font-size:12px;">自动：拦截/注入 getdetail。手动：填 ID 点开始（同源 JSONP，资料用毫秒 t+sign）。</p>' +
      '<p style="color:#999;margin:0 0 8px;font-size:11px;">稳定采集可申请开放平台 taobao.item.get 或市面数据服务。</p>' +
      '<label style="display:block;margin-bottom:4px;font-size:13px;">商品 ID 或链接</label>' +
      '<input type="text" id="tdc-in" placeholder="留空=当前页URL的id" style="width:100%;box-sizing:border-box;padding:8px;border:1px solid #ccc;border-radius:4px;margin-bottom:8px;font-size:13px;">' +
      '<button type="button" id="tdc-btn-go" style="width:100%;padding:8px;background:#ff6700;color:#fff;border:none;border-radius:4px;cursor:pointer;font-size:13px;">开始（手动请求）</button>' +
      '<div id="tdc-out" style="margin-top:10px;padding-top:10px;border-top:1px solid #eee;"></div>' +
      '</div>';
    var root = document.body || document.documentElement;
    if (root) root.appendChild(w);
    var inp = document.getElementById('tdc-in'), btn = document.getElementById('tdc-btn-go');
    if (btn && inp) {
      btn.onclick = function () {
        var raw = (inp.value || '').trim();
        var id = raw ? parseId(raw) : (location.href.match(/[?&]id=(\d+)/) || [])[1];
        if (!id) { var o = document.getElementById('tdc-out'); if (o) o.innerHTML = '<p style="color:#c00;margin:0;">请输入商品 ID 或留空在详情页使用当前页 ID。</p>'; return; }
        var out = document.getElementById('tdc-out');
        if (out) out.innerHTML = '<p style="color:#666;margin:0;">请求中…</p>';
        var url = buildGetDetailUrl(id, 'mtopjsonp1');
        var oldCb = window.mtopjsonp1;
        var script = document.createElement('script');
        var tmo = setTimeout(function () {
          window.mtopjsonp1 = oldCb;
          if (script.parentNode) script.parentNode.removeChild(script);
          if (out) out.innerHTML = '<p style="color:#c00;margin:0;">请求超时</p>';
        }, 15000);
        window.mtopjsonp1 = function (data) {
          clearTimeout(tmo);
          window.mtopjsonp1 = oldCb;
          if (script.parentNode) script.parentNode.removeChild(script);
          var payload = { url: url, raw: JSON.stringify(data), json: data };
          window.__tdcIntercepted = payload;
          try { window.dispatchEvent(new CustomEvent('tdc-intercepted', { detail: payload })); } catch (e) {}
        };
        script.onerror = function () {
          clearTimeout(tmo);
          window.mtopjsonp1 = oldCb;
          if (script.parentNode) script.parentNode.removeChild(script);
          if (out) out.innerHTML = '<p style="color:#c00;margin:0;">script 加载失败（可能 sign/Token 无效）</p>';
        };
        script.src = url;
        (document.head || document.documentElement).appendChild(script);
      };
    }
    renderOut();
    window.addEventListener('tdc-intercepted', renderOut);
  }

  function renderOut() {
    var out = document.getElementById('tdc-out');
    if (!out) return;
    var data = window.__tdcIntercepted;
    if (!data) {
      out.innerHTML = '<p style="color:#999;margin:0;">等待读取…（请打开或刷新商品详情页）</p>';
      return;
    }
    var displayJson = data.json != null ? JSON.stringify(data.json, null, 2) : data.raw;
    var lines = ['========== 读到的 getdetail 响应 ==========', data.url, '', displayJson, ''];
    var text = lines.join('\n');
    out.innerHTML = '<pre style="margin:0;padding:8px;background:#f5f5f5;border-radius:4px;max-height:50vh;overflow:auto;font-size:12px;white-space:pre-wrap;word-break:break-all;"></pre><button type="button" style="margin-top:8px;width:100%;padding:8px;background:#ff6700;color:#fff;border:none;border-radius:4px;cursor:pointer;">复制全部</button>';
    out.querySelector('pre').textContent = text;
    out.querySelector('button').onclick = function () {
      if (navigator.clipboard) navigator.clipboard.writeText(text);
      this.textContent = '已复制';
      var t = this;
      setTimeout(function () { t.textContent = '复制全部'; }, 1500);
    };
  }

  function tryShow() {
    var root = document.body || document.documentElement;
    if (root && !document.getElementById('tdc-cp')) showPanel();
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', tryShow);
  else tryShow();
  var n = 0, t = setInterval(function () {
    if (document.getElementById('tdc-cp')) { clearInterval(t); return; }
    tryShow();
    n++; if (n >= 50) clearInterval(t);
  }, 200);
})();
