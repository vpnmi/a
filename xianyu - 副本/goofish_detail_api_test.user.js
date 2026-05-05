// ==UserScript==
// @name         闲鱼商品详情 API 测试（采集用）
// @namespace    http://tampermonkey.net/
// @version      1.2
// @description  在 goofish 页面内用 fetch 调用 mtop 商品详情接口，与程序内浏览器注入逻辑一致
// @match        https://www.goofish.com/*
// @match        https://goofish.com/*
// @grant        none
// @run-at       document-end
// ==/UserScript==

(function () {
  'use strict';

  // 最小 MD5（用于 sign 生成，与 xianyu_utils 一致）
  function hexMD5(s) {
    function md5cycle(x, k) {
      var a = x[0], b = x[1], c = x[2], d = x[3];
      a = ff(a, b, c, d, k[0], 7, -680876936);
      d = ff(d, a, b, c, k[1], 12, -389564586);
      c = ff(c, d, a, b, k[2], 17, 606105819);
      b = ff(b, c, d, a, k[3], 22, -1044525330);
      a = ff(a, b, c, d, k[4], 7, -176418897);
      d = ff(d, a, b, c, k[5], 12, 1200080426);
      c = ff(c, d, a, b, k[6], 17, -1473231341);
      b = ff(b, c, d, a, k[7], 22, -45705983);
      a = ff(a, b, c, d, k[8], 7, 1770035416);
      d = ff(d, a, b, c, k[9], 12, -1958414417);
      c = ff(c, d, a, b, k[10], 17, -42063);
      b = ff(b, c, d, a, k[11], 22, -1990404162);
      a = ff(a, b, c, d, k[12], 7, 1804603682);
      d = ff(d, a, b, c, k[13], 12, -40341101);
      c = ff(c, d, a, b, k[14], 17, -1502002290);
      b = ff(b, c, d, a, k[15], 22, 1236535329);
      a = gg(a, b, c, d, k[1], 5, -165796510);
      d = gg(d, a, b, c, k[6], 9, -1069501632);
      c = gg(c, d, a, b, k[11], 14, 643717713);
      b = gg(b, c, d, a, k[0], 20, -373897302);
      a = gg(a, b, c, d, k[5], 5, -701558691);
      d = gg(d, a, b, c, k[10], 9, 38016083);
      c = gg(c, d, a, b, k[15], 14, -660478335);
      b = gg(b, c, d, a, k[4], 20, -405537848);
      a = gg(a, b, c, d, k[9], 5, 568446438);
      d = gg(d, a, b, c, k[14], 9, -1019803690);
      c = gg(c, d, a, b, k[3], 14, -187363961);
      b = gg(b, c, d, a, k[8], 20, 1163531501);
      a = gg(a, b, c, d, k[13], 5, -1444681467);
      d = gg(d, a, b, c, k[2], 9, -51403784);
      c = gg(c, d, a, b, k[7], 14, 1735328473);
      b = gg(b, c, d, a, k[12], 20, -1926607734);
      a = hh(a, b, c, d, k[5], 4, -378558);
      d = hh(d, a, b, c, k[8], 11, -2022574463);
      c = hh(c, d, a, b, k[11], 16, 1839030562);
      b = hh(b, c, d, a, k[14], 23, -35309556);
      a = hh(a, b, c, d, k[1], 4, -1530992060);
      d = hh(d, a, b, c, k[4], 11, 1272893353);
      c = hh(c, d, a, b, k[7], 16, -155497632);
      b = hh(b, c, d, a, k[10], 23, -1094730640);
      a = hh(a, b, c, d, k[13], 4, 681279174);
      d = hh(d, a, b, c, k[0], 11, -358537222);
      c = hh(c, d, a, b, k[3], 16, -722521979);
      b = hh(b, c, d, a, k[6], 23, 76029189);
      a = hh(a, b, c, d, k[9], 4, -640364487);
      d = hh(d, a, b, c, k[12], 11, -421815835);
      c = hh(c, d, a, b, k[15], 16, 530742520);
      b = hh(b, c, d, a, k[2], 23, -995338651);
      a = ii(a, b, c, d, k[0], 6, -198630844);
      d = ii(d, a, b, c, k[7], 10, 1126891415);
      c = ii(c, d, a, b, k[14], 15, -1416354905);
      b = ii(b, c, d, a, k[5], 21, -57434055);
      a = ii(a, b, c, d, k[12], 6, 1700485571);
      d = ii(d, a, b, c, k[3], 10, -1894986606);
      c = ii(c, d, a, b, k[10], 15, -1051523);
      b = ii(b, c, d, a, k[1], 21, -2054922799);
      a = ii(a, b, c, d, k[8], 6, 1873313359);
      d = ii(d, a, b, c, k[15], 10, -30611744);
      c = ii(c, d, a, b, k[6], 15, -1560198380);
      b = ii(b, c, d, a, k[13], 21, 1309151649);
      a = ii(a, b, c, d, k[4], 6, -145523070);
      d = ii(d, a, b, c, k[11], 10, -1120210379);
      c = ii(c, d, a, b, k[2], 15, 718787259);
      b = ii(b, c, d, a, k[9], 21, -343485551);
      x[0] = add32(a, x[0]);
      x[1] = add32(b, x[1]);
      x[2] = add32(c, x[2]);
      x[3] = add32(d, x[3]);
    }
    function cmn(q, a, b, x, s, t) {
      a = add32(add32(a, q), add32(x, t));
      return add32((a << s) | (a >>> (32 - s)), b);
    }
    function ff(a, b, c, d, x, s, t) {
      return cmn((b & c) | (~b & d), a, b, x, s, t);
    }
    function gg(a, b, c, d, x, s, t) {
      return cmn((b & d) | (c & ~d), a, b, x, s, t);
    }
    function hh(a, b, c, d, x, s, t) {
      return cmn(b ^ c ^ d, a, b, x, s, t);
    }
    function ii(a, b, c, d, x, s, t) {
      return cmn(c ^ (b | ~d), a, b, x, s, t);
    }
    function add32(a, b) {
      return (a + b) >>> 0;
    }
    function binl2hex(b) {
      var h = '0123456789abcdef', o = '';
      for (var i = 0; i < b.length * 4; i++) {
        var byte = (b[i >> 2] >> ((i % 4) * 8)) & 255;
        o += h.charAt((byte >> 4) & 15) + h.charAt(byte & 15);
      }
      return o;
    }
    var str = unescape(encodeURIComponent(s));
    var len = str.length * 8;
    var m = [];
    for (var i = 0; i < str.length; i++) {
      m[i >> 2] |= str.charCodeAt(i) << ((i % 4) * 8);
    }
    m[len >> 5] |= 0x80 << (len % 32);
    m[(((len + 64) >>> 9) << 4) + 14] = len;
    var x = [1732584193, -271733879, -1732584194, 271733878];
    for (var i = 0; i < m.length; i += 16) {
      md5cycle(x, m.slice(i, i + 16));
    }
    return binl2hex(x);
  }

  // 只取第一個 _m_h5_tk（與 xianyu_browser_helpers 一致，避免雙 token 導致非法請求）
  function getToken() {
    var cookies = document.cookie;
    var token = '';
    cookies.split(';').forEach(function (c) {
      var eq = c.trim().indexOf('=');
      if (eq <= 0) return;
      var key = c.trim().slice(0, eq);
      var val = c.trim().slice(eq + 1);
      if (key === '_m_h5_tk' && val && !token) {
        token = val.split('_')[0];
      }
    });
    return token;
  }

  function fetchDetail(itemId) {
    var token = getToken();
    if (!token) {
      return Promise.reject(new Error('Cookie 缺少 _m_h5_tk，请刷新页面后重试'));
    }
    var t = '' + Date.now();
    var dataVal = '{"itemId":"' + itemId + '"}';
    var msg = token + '&' + t + '&34839810&' + dataVal;
    var sign = hexMD5(msg);
    var ref = 'https://www.goofish.com/item?id=' + itemId;
    var params = new URLSearchParams({
      jsv: '2.7.2',
      appKey: '34839810',
      t: t,
      sign: sign,
      v: '1.0',
      type: 'originaljson',
      accountSite: 'xianyu',
      dataType: 'json',
      timeout: '20000',
      api: 'mtop.taobao.idle.pc.detail',
      sessionOption: 'AutoLoginOnly',
      spm_cnt: 'a21ybx.item.0.0'
    });
    var spmParams = getSpmParams();
    if (spmParams.spm_pre) params.set('spm_pre', spmParams.spm_pre);
    if (spmParams.log_id) params.set('log_id', spmParams.log_id);
    var url = 'https://h5api.m.goofish.com/h5/mtop.taobao.idle.pc.detail/1.0/?' + params.toString();
    return fetch(url, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/x-www-form-urlencoded',
        'Accept': 'application/json',
        'Referer': ref
      },
      body: 'data=' + encodeURIComponent(dataVal),
      credentials: 'include'
    }).then(function (r) { return r.json(); });
  }

  function getItemIdFromUrl() {
    var m = location.href.match(/[?&]id=(\d+)/);
    return m ? m[1] : '';
  }

  // 从当前页 URL 解析 spm，得到 spm_pre 和 log_id（服务端校验用，缺少会返回 ILLEGAL_ACCESS）
  function getSpmParams() {
    var m = location.href.match(/[?&]spm=([^&]+)/);
    if (!m || !m[1]) return {};
    var spm = m[1];
    var dotIdx = spm.lastIndexOf('.');
    var logId = dotIdx >= 0 ? spm.slice(dotIdx + 1) : spm;
    return { spm_pre: spm, log_id: logId };
  }

  function showPanel() {
    if (document.getElementById('xianyu-detail-test-panel')) return;
    var panel = document.createElement('div');
    panel.id = 'xianyu-detail-test-panel';
    panel.style.cssText = 'position:fixed;top:80px;right:20px;z-index:99999;background:#fff;border:1px solid #ddd;border-radius:8px;padding:16px;box-shadow:0 4px 12px rgba(0,0,0,0.15);font-family:sans-serif;font-size:14px;min-width:280px;max-width:400px;';
    var defaultId = getItemIdFromUrl();
    panel.innerHTML = '<div style="font-weight:bold;margin-bottom:12px;">闲鱼详情 API 测试</div>' +
      '<div style="font-size:11px;color:#666;margin-bottom:8px;">请在<strong>商品详情页</strong>（URL 含 id=xxx 和 spm=）测试，且刚<strong>刷新</strong>过页面。</div>' +
      '<input type="text" id="xianyu-detail-item-id" placeholder="商品ID" value="' + (defaultId || '') + '" style="width:100%;padding:8px;margin-bottom:8px;box-sizing:border-box;">' +
      '<button id="xianyu-detail-fetch-btn" style="width:100%;padding:10px;background:#ff6a00;color:#fff;border:none;border-radius:6px;cursor:pointer;font-size:14px;">获取详情</button>' +
      '<div id="xianyu-detail-result" style="margin-top:12px;max-height:300px;overflow:auto;font-size:12px;white-space:pre-wrap;word-break:break-all;"></div>' +
      '<button id="xianyu-detail-close" style="position:absolute;top:8px;right:8px;background:#ccc;border:none;cursor:pointer;width:24px;height:24px;border-radius:4px;">×</button>';
    document.body.appendChild(panel);

    document.getElementById('xianyu-detail-close').onclick = function () { panel.remove(); };

    document.getElementById('xianyu-detail-fetch-btn').onclick = function () {
      var itemId = document.getElementById('xianyu-detail-item-id').value.trim();
      var resultEl = document.getElementById('xianyu-detail-result');
      if (!itemId) {
        resultEl.textContent = '请输入商品ID';
        return;
      }
      resultEl.textContent = '请求中...';
      fetchDetail(itemId).then(function (json) {
        var ret = json.ret || [];
        var ok = ret[0] && String(ret[0]).indexOf('SUCCESS') >= 0;
        var msg = ret[0] || JSON.stringify(json);
        if (ok) {
          resultEl.textContent = '成功!\n' + JSON.stringify(json, null, 2).substring(0, 3000) + (JSON.stringify(json).length > 3000 ? '\n...(已截断)' : '');
        } else {
          var hint = '失败: ' + msg;
          if (String(msg).indexOf('ILLEGAL_ACCESS') >= 0) {
            hint += '\n\n可能原因：\n1. 当前页非商品详情页（请打开 item?id=xxx 并刷新）\n2. _m_h5_tk 已过期（刷新页面后立刻点获取）\n3. 服务端防爬限制';
          }
          resultEl.textContent = hint;
        }
      }).catch(function (err) {
        resultEl.textContent = '错误: ' + err;
      });
    };
  }

  var btn = document.createElement('button');
  btn.textContent = '详情API';
  btn.style.cssText = 'position:fixed;top:40px;right:20px;z-index:99999;padding:8px 16px;background:#ff6a00;color:#fff;border:none;border-radius:6px;cursor:pointer;font-size:13px;';
  btn.onclick = showPanel;
  document.body.appendChild(btn);
})();
