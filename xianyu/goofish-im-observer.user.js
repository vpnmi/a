// 闲鱼 IM 消息观察：仅拦截推送/收/发消息，写入 window.__xianyu_log_queue，由 Python 定时读取并打印到终端。无 AI 功能。
(function () {
  'use strict';
  if (typeof location === 'undefined' || !location.hostname || location.hostname.indexOf('goofish.com') === -1) return;

  var _root = window;
  try { if (window.top && window.top !== window) _root = window.top; } catch (e) {}
  _root.__xianyu_log_queue = _root.__xianyu_log_queue || [];
  if (_root !== window) window.__xianyu_log_queue = _root.__xianyu_log_queue;
  else window.__xianyu_log_queue = _root.__xianyu_log_queue;
  var patchedWS = new WeakSet();
  var myUid = '';

  // /* 隐藏「搜索联系人/订单/物流/备注」搜索框（已按用户要求注释掉） */
  // (function hideContactSearchBox() {
  //   function hide() {
  //     var doc = typeof document !== 'undefined' ? document : null;
  //     if (!doc) return false;
  //     var inputs = doc.querySelectorAll('input[placeholder*="搜索联系人"], input[placeholder*="搜索联系人/订单"]');
  //     for (var i = 0; i < inputs.length; i++) {
  //       var el = inputs[i];
  //       var box = el.parentElement;
  //       if (box) { box.style.display = 'none'; return true; }
  //       el.style.display = 'none';
  //       return true;
  //     }
  //     return false;
  //   }
  //   if (hide()) return;
  //   var tries = 0;
  //   var t = setInterval(function () {
  //     if (hide() || (tries++) > 50) clearInterval(t);
  //   }, 300);
  // })();

  function getByKey(obj, ...keys) {
    if (!obj || typeof obj !== 'object') return undefined;
    for (var k of keys) {
      var v = obj[k];
      if (v !== undefined) return v;
      if (typeof k === 'number') { v = obj[String(k)]; if (v !== undefined) return v; }
      if (typeof k === 'string' && /^\d+$/.test(k)) { v = obj[parseInt(k, 10)]; if (v !== undefined) return v; }
    }
    return undefined;
  }

  function findReminderContent(obj, depth) {
    if (!obj || typeof obj !== 'object' || (depth = (depth || 0)) > 8) return '';
    if (typeof obj.reminderContent === 'string' && obj.reminderContent) return obj.reminderContent;
    if (typeof obj['reminderContent'] === 'string' && obj['reminderContent']) return obj['reminderContent'];
    for (var k of Object.keys(obj)) {
      var v = obj[k];
      if (v && typeof v === 'object') { var t = findReminderContent(v, depth + 1); if (t) return t; }
    }
    return '';
  }

  function extractTextFromObj(obj) {
    if (!obj || typeof obj !== 'object') return '';
    if (typeof obj.reminderContent === 'string' && obj.reminderContent) return obj.reminderContent;
    if (typeof obj.text === 'string' && obj.text) return obj.text;
    if (obj.text && typeof obj.text === 'object' && typeof obj.text.text === 'string') return obj.text.text;
    if (typeof obj.content === 'string') return obj.content;
    for (var k of Object.keys(obj)) {
      var v = obj[k];
      if (typeof v === 'string' && v.length > 0 && v.length < 5000) return v;
      if (v && typeof v === 'object') { var t = extractTextFromObj(v); if (t) return t; }
    }
    return '';
  }

  function getTextFromExt(ext) {
    if (!ext || typeof ext !== 'object') return '';
    var keys = ['reminderContent', 'reminderContent', 'text', 'content', 'detailNotice', 12, 13, 14, 15, '12', '13', '14', '15'];
    for (var i = 0; i < keys.length; i++) {
      var v = ext[keys[i]];
      if (typeof v === 'string' && v.length > 0 && v.length < 5000) return v;
    }
    for (var k in ext) {
      if (!Object.prototype.hasOwnProperty.call(ext, k)) continue;
      var v = ext[k];
      if (typeof v === 'string' && v.length > 0 && v.length < 5000) return v;
      if (v && typeof v === 'object' && typeof v.text === 'string') return v.text;
      if (v && typeof v === 'object' && typeof v.content === 'string') return v.content;
    }
    return '';
  }

  /** 从 full 的「|」分段里挑出最像对方/己方消息正文的一段（优先含中文或连续重复字） */
  function pickBestMessageFromFull(fullStr) {
    if (!fullStr || typeof fullStr !== 'string') return '';
    var parts = fullStr.split('|');
    for (var i = 0; i < parts.length; i++) {
      var s = (parts[i] || '').trim();
      if (s.length < 1 || s.length > 4000) continue;
      if (/^\d+@goofish$/i.test(s)) continue;
      if (/\.PNM\s*$/i.test(s)) continue;
      if (/^sessionType$/i.test(s)) continue;
      if (/^\d{12,}$/.test(s)) continue;
      if (/[\u4e00-\u9fff]/.test(s)) return s;
      if (/(.)\1{2,}/.test(s) && s.length >= 2) return s;
      if (s.length >= 2 && s.length <= 500 && !/^[\d\s@.]$/.test(s)) return s;
    }
    return (parts[0] || '').trim() || fullStr.trim().split('|')[0] || '';
  }

  /** 从对象中递归收集所有字符串和数字（用于「取全部内容」，含价格等），深度与总长限制避免爆掉 */
  function collectAllStrings(obj, depth, out, maxTotal) {
    if (!obj || typeof obj !== 'object' || (depth = depth || 0) > 12) return;
    if (!out) out = { arr: [], total: 0 };
    if (out.total >= (maxTotal || 16000)) return;
    var keys = Object.keys(obj);
    for (var i = 0; i < keys.length; i++) {
      var v = obj[keys[i]];
      if (typeof v === 'string' && v.length > 0 && v.length < 8000) {
        out.arr.push(v);
        out.total += v.length;
        if (out.total >= (maxTotal || 16000)) return;
      } else if (typeof v === 'number' && isFinite(v) && v !== 0) {
        out.arr.push(String(v));
        out.total += 24;
        if (out.total >= (maxTotal || 16000)) return;
      } else if (v && typeof v === 'object') {
        collectAllStrings(v, depth + 1, out, maxTotal);
      }
    }
  }

  /** 从 extension 中提取语音 URL。格式：{contentType:3, audio:{duration:1,url:"https://..."}}，常见于 extra["5"] 等键 */
  function extractAudioUrlFromObj(obj, depth) {
    if (!obj || typeof obj !== 'object' || (depth = depth || 0) > 6) return '';
    if ((obj.contentType === 3 || obj.contentType === '3') && obj.audio && typeof obj.audio === 'object') {
      var u = (obj.audio.url || obj.audio.audioUrl || '').toString().trim();
      if (u && (u.indexOf('http://') === 0 || u.indexOf('https://') === 0)) return u;
    }
    for (var k in obj) { if (Object.prototype.hasOwnProperty.call(obj, k)) { var v = obj[k]; if (v && typeof v === 'object' && !Array.isArray(v)) { var r = extractAudioUrlFromObj(v, depth + 1); if (r) return r; } } }
    return '';
  }

  /** 简单判断：消息中是否包含闲鱼视频 URL 特征。排除 xianyu_imaudio（音频也走 xianyu-video 域名） */
  function containsVideoUrlPattern(obj) {
    try {
      var s = typeof obj === 'string' ? obj : JSON.stringify(obj || {});
      if (/xianyu_imaudio/i.test(s)) return false;
      return /xianyu-video|xianyu_imvod_private|\.mp4/i.test(s);
    } catch (e) { return false; }
  }

  /** 从 extension 中提取图片 URL。格式：{contentType:2, image:{pics:[{url:"https://..."}]}}，常见于 extra["5"] 等键 */
  function extractImageUrlFromObj(obj, depth) {
    if (!obj || typeof obj !== 'object' || (depth = depth || 0) > 6) return '';
    if ((obj.contentType === 2 || obj.contentType === '2') && obj.image && typeof obj.image === 'object') {
      var pics = obj.image.pics || obj.image.pic || obj.image;
      if (Array.isArray(pics) && pics[0] && typeof pics[0] === 'object') {
        var u = (pics[0].url || pics[0].picUrl || '').toString().trim();
        if (u && (u.indexOf('http://') === 0 || u.indexOf('https://') === 0)) return u;
      }
    }
    for (var k in obj) { if (Object.prototype.hasOwnProperty.call(obj, k)) { var v = obj[k]; if (v && typeof v === 'object' && !Array.isArray(v)) { var r = extractImageUrlFromObj(v, depth + 1); if (r) return r; } } }
    return '';
  }

  /** 从整条消息里提取常见业务字段（商品、价格等），便于终端展示「全部推送内容」 */
  function extractExtraFields(obj, depth, out, maxKeys) {
    if (!obj || typeof obj !== 'object' || (depth = depth || 0) > 6) return;
    if (!out) out = {};
    if (Object.keys(out).length >= (maxKeys || 40)) return;
    var preferKeys = ['reminderContent', 'reminderTitle', 'price', 'itemPrice', 'amount', 'title', 'itemTitle', 'itemId', 'productId', 'cid', 'senderUserId', 'senderName', 'content', 'text', '商品', '价格', '标题', 'contentType', 'messageType', 'picUrl', 'imageUrl', 'voiceTranscript'];
    var keys = Object.keys(obj);
    for (var i = 0; i < keys.length; i++) {
      var k = keys[i];
      var v = obj[k];
      if (v === undefined || v === null) continue;
      if (typeof v === 'string' && v.length > 0 && v.length < 2000 && !out[k]) {
        out[k] = v;
        if (Object.keys(out).length >= (maxKeys || 40)) return;
      } else if (typeof v === 'number' && isFinite(v) && (out[k] === undefined || out[k] === '')) {
        out[k] = v;
        if (Object.keys(out).length >= (maxKeys || 40)) return;
      } else if (v && typeof v === 'object' && !Array.isArray(v) && depth < 4) {
        for (var j = 0; j < preferKeys.length; j++) {
          var pk = preferKeys[j];
          if (v[pk] !== undefined && v[pk] !== null && out[pk] === undefined) {
            if (typeof v[pk] === 'string' && v[pk].length > 0 && v[pk].length < 2000) out[pk] = v[pk];
            else if (typeof v[pk] === 'number' && isFinite(v[pk])) out[pk] = v[pk];
          }
        }
        extractExtraFields(v, depth + 1, out, maxKeys);
      }
    }
  }

  function msgpackDecodeBytes(base64Str) {
    var cleaned = (base64Str || '').replace(/[^A-Za-z0-9+/=]/g, '');
    while (cleaned.length % 4) cleaned += '=';
    var s = atob(cleaned);
    var bytes = new Uint8Array(s.length);
    for (var i = 0; i < s.length; i++) bytes[i] = s.charCodeAt(i);
    var pos = { cur: 0 };
    function read(n) {
      if (pos.cur + n > bytes.length) throw new Error('msgpack eof');
      var r = bytes.subarray(pos.cur, pos.cur + n);
      pos.cur += n;
      return r;
    }
    function readByte() { return read(1)[0]; }
    function readU16() { var b = read(2); return (b[0] << 8) | b[1]; }
    function readU32() { var b = read(4); return (b[0] << 24) | (b[1] << 16) | (b[2] << 8) | b[3]; }
    function readStr(len) { var b = read(len); try { return new TextDecoder('utf-8').decode(b); } catch (e) { return ''; } }
    function decodeOne() {
      if (pos.cur >= bytes.length) throw new Error('msgpack eof');
      var fb = readByte();
      if (fb <= 0x7f) return fb;
      if (fb >= 0xe0) return fb - 256;
      if (fb >= 0x80 && fb <= 0x8f) { var map = {}; for (var i = 0; i < (fb & 0x0f); i++) { var k = decodeOne(); map[k] = decodeOne(); } return map; }
      if (fb >= 0x90 && fb <= 0x9f) { var arr = []; for (var i = 0; i < (fb & 0x0f); i++) arr.push(decodeOne()); return arr; }
      if (fb >= 0xa0 && fb <= 0xbf) return readStr(fb & 0x1f);
      if (fb === 0xc0) return null;
      if (fb === 0xc2) return false;
      if (fb === 0xc3) return true;
      if (fb === 0xc4) { var n = readByte(); return readStr(n); }
      if (fb === 0xc5) { var n = readU16(); return readStr(n); }
      if (fb === 0xc6) { var n = readU32(); return readStr(n); }
      if (fb === 0xcc) return readByte();
      if (fb === 0xcd) return readU16();
      if (fb === 0xce) return readU32();
      if (fb === 0xd9) { var n = readByte(); return readStr(n); }
      if (fb === 0xda) { var n = readU16(); return readStr(n); }
      if (fb === 0xdb) { var n = readU32(); return readStr(n); }
      if (fb === 0xdc) { var n = readU16(); var a = []; for (var i = 0; i < n; i++) a.push(decodeOne()); return a; }
      if (fb === 0xdd) { var n = readU32(); var a = []; for (var i = 0; i < n; i++) a.push(decodeOne()); return a; }
      if (fb === 0xde) { var n = readU16(); var map = {}; for (var i = 0; i < n; i++) { var k = decodeOne(); map[k] = decodeOne(); } return map; }
      if (fb === 0xdf) { var n = readU32(); var map = {}; for (var i = 0; i < n; i++) { var k = decodeOne(); map[k] = decodeOne(); } return map; }
      if (fb === 0xc7) { readByte(); var n = readByte(); read(n); return null; }
      if (fb === 0xc8) { readByte(); var n = readU16(); read(n); return null; }
      if (fb === 0xc9) { readByte(); var n = readU32(); read(n); return null; }
      if (fb === 0xca || fb === 0xcb) { read(4); if (fb === 0xcb) read(4); return null; }
      if (fb === 0xcf) { read(8); return null; }
      if (fb === 0xd0) { read(1); return null; }
      if (fb === 0xd1) { read(2); return null; }
      if (fb === 0xd2) { read(4); return null; }
      if (fb === 0xd3) { read(8); return null; }
      return null;
    }
    return decodeOne();
  }

  function parseSyncPushItem(base64Data) {
    try {
      var cleaned = (base64Data || '').replace(/[^A-Za-z0-9+/=]/g, '');
      while (cleaned.length % 4) cleaned += '=';
      var decoded = atob(cleaned);
      var msg = null;
      try { msg = JSON.parse(decoded); } catch (e) {
        try { msg = msgpackDecodeBytes(cleaned); } catch (e2) {
          try {
            var bytes = new Uint8Array(decoded.length);
            for (var i = 0; i < decoded.length; i++) bytes[i] = decoded.charCodeAt(i) & 0xff;
            var asStr = new TextDecoder('utf-8').decode(bytes);
            var extracted = '';
            var m = asStr && asStr.match(/"text"\s*:\s*\{\s*"text"\s*:\s*"([^"]*)"/);
            if (m && m[1]) extracted = m[1];
            if (!extracted && asStr) { m = asStr.match(/reminderContent[^\w]*([\u4e00-\u9fff\w]{1,500})/); if (m && m[1]) extracted = m[1]; }
            if (extracted && extracted.length < 500) return { text: extracted.trim(), full: extracted.trim(), fromSelf: false, cid: '', senderId: '', senderName: '', extra: {} };
            if (asStr && /[\u4e00-\u9fff]/.test(asStr) && asStr.length < 5000)
              return { text: asStr.trim(), full: asStr.trim(), fromSelf: false, cid: '', senderId: '', senderName: '', extra: {} };
            if (asStr && asStr.length >= 2 && asStr.length < 5000 && !/^\d+@goofish$|\.PNM\s*$/i.test(asStr))
              return { text: asStr.trim(), full: asStr.trim(), fromSelf: false, cid: '', senderId: '', senderName: '', extra: {} };
          } catch (e3) {}
          return null;
        }
      }
      if (!msg || typeof msg !== 'object') return null;
      var inner = getByKey(msg, 1, '1');
      var cidRaw = (inner && (getByKey(inner, 2, '2') || '')).toString();
      var cid = cidRaw.split('@')[0] || '';
      var ext = inner && typeof inner === 'object' ? getByKey(inner, 10, '10') : null;
      var textStr = ext && typeof ext === 'object' ? (ext.reminderContent || ext['reminderContent'] || getTextFromExt(ext)) : '';
      if (typeof textStr !== 'string' || !textStr) textStr = findReminderContent(msg) || extractTextFromObj(msg);
      var sender = (ext && (ext.senderUserId || ext['senderUserId'] || '')) || '';
      var fromSelf = myUid ? (sender === myUid || sender === myUid.replace('@goofish', '')) : false;
      var senderName = (ext && (ext.reminderTitle || ext['reminderTitle'] || '')) || '';
      var collector = { arr: [], total: 0 };
      collectAllStrings(msg, 0, collector, 32000);
      var fullStr = collector.arr.length ? collector.arr.join(' | ') : (textStr || '').trim();
      if (!textStr) textStr = pickBestMessageFromFull(fullStr) || fullStr.split('|')[0] || fullStr;
      else if (/^\d+@goofish$|\.PNM\s*$|^sessionType$|^\d{12,}$/i.test(textStr) && fullStr) textStr = pickBestMessageFromFull(fullStr) || textStr;
      var extra = {};
      extractExtraFields(msg, 0, extra, 40);
      var picUrl = (extra.picUrl || extra.imageUrl || '').toString().trim();
      if (!picUrl) picUrl = extractImageUrlFromObj(msg, 0) || (ext && extractImageUrlFromObj(ext, 0));
      if (picUrl && !extra.picUrl) extra.picUrl = picUrl;
      var audioUrl = (extra.audioUrl || '').toString().trim();
      if (!audioUrl) audioUrl = extractAudioUrlFromObj(msg, 0) || (ext && extractAudioUrlFromObj(ext, 0));
      if (audioUrl && !extra.audioUrl) extra.audioUrl = audioUrl;
      var hasVideo = containsVideoUrlPattern(msg) || (ext && containsVideoUrlPattern(ext));
      if (extra.reminderUrl && !extra.itemId) {
        var m = (extra.reminderUrl || '').match(/itemId=(\d+)/);
        if (m && m[1]) extra.itemId = m[1];
      }
      if (!sender && extra.reminderUrl) {
        var pu = (extra.reminderUrl || '').match(/peerUserId=(\d+)/);
        if (pu && pu[1]) sender = pu[1];
      }
      if (!textStr && !fullStr && !picUrl && !audioUrl && !hasVideo) return null;
      var textOut = (textStr || '').trim() || (picUrl ? '[图片]' : '') || (audioUrl ? '[语音]' : '') || (hasVideo ? '[视频]' : '');
      var rawMessageId = '';
      if (audioUrl && fullStr) { var m = fullStr.match(/(\d+\.PNM)/i); if (m && m[1]) rawMessageId = m[1].trim(); }
      var finalCid = cid || '';
      if (!finalCid && extra.reminderUrl) { var sm = (extra.reminderUrl || '').match(/sid=(\d+)/); if (sm && sm[1]) finalCid = sm[1] + '@goofish'; }
      var out = { text: textOut, full: fullStr || textOut, fromSelf: fromSelf, cid: finalCid, senderId: (sender || '').toString().split('@')[0] || '', senderName: senderName, extra: extra, imageUrl: picUrl, audioUrl: audioUrl };
      if (rawMessageId) out.rawMessageId = rawMessageId;
      return out;
    } catch (e) {}
    return null;
  }

  function parsePushMessage(rawStr) {
    var results = [];
    try {
      var j = JSON.parse(rawStr);
      if (!j || typeof j !== 'object') return results;
      if (j.headers && j.headers['reg-uid']) myUid = (j.headers['reg-uid'] || '').toString().trim();
      var body = j.body;
      if (!body) return results;
      if (body.syncPushPackage && Array.isArray(body.syncPushPackage.data)) {
        for (var i = 0; i < body.syncPushPackage.data.length; i++) {
          var item = body.syncPushPackage.data[i];
          if (!item || !item.data) continue;
          var parsed = parseSyncPushItem(item.data);
          if (parsed && (parsed.text || parsed.full)) results.push(parsed);
        }
      }
      if (j.code === 200 && body.extension) {
        var ext = body.extension;
        var sender = (ext.senderUserId || ext['senderUserId'] || '').toString();
        var text = (ext.reminderContent || extractTextFromObj(ext) || '').toString().trim();
        var senderName = (ext.reminderTitle || ext['reminderTitle'] || '').toString().trim();
        var c = { arr: [], total: 0 };
        collectAllStrings(ext, 0, c, 32000);
        var full = c.arr.length ? c.arr.join(' | ') : text;
        var extra = {};
        extractExtraFields(ext, 0, extra, 40);
        if (extra.reminderUrl && !extra.itemId) { var im = (extra.reminderUrl || '').match(/itemId=(\d+)/); if (im && im[1]) extra.itemId = im[1]; }
        if (!sender && extra.reminderUrl) { var pm = (extra.reminderUrl || '').match(/peerUserId=(\d+)/); if (pm && pm[1]) sender = pm[1]; }
        var picUrl = (extra.picUrl || extra.imageUrl || '').toString().trim();
        if (!picUrl) picUrl = extractImageUrlFromObj(ext, 0);
        if (picUrl && !extra.picUrl) extra.picUrl = picUrl;
        var audioUrl = (extra.audioUrl || '').toString().trim();
        if (!audioUrl) audioUrl = extractAudioUrlFromObj(ext, 0);
        if (audioUrl && !extra.audioUrl) extra.audioUrl = audioUrl;
        var hasVideo = containsVideoUrlPattern(ext);
        var textOut = text || full || (picUrl ? '[图片]' : '') || (audioUrl ? '[语音]' : '') || (hasVideo ? '[视频]' : '');
        if (textOut) {
          var oCid = (ext.cid || '').toString().trim();
          if (!oCid && extra.reminderUrl) { var sm = (extra.reminderUrl || '').match(/sid=(\d+)/); if (sm && sm[1]) oCid = sm[1] + '@goofish'; }
          var o = { text: textOut, full: full || textOut, fromSelf: myUid ? (sender === myUid || sender === myUid.replace('@goofish', '')) : false, cid: oCid, senderId: (sender || '').toString().split('@')[0] || '', senderName: senderName, extra: extra, imageUrl: picUrl, audioUrl: audioUrl };
          if (audioUrl && full) { var m = full.match(/(\d+\.PNM)/i); if (m && m[1]) o.rawMessageId = m[1].trim(); }
          results.push(o);
        }
      }
      if (body.userMessageModels && Array.isArray(body.userMessageModels)) {
        var m0 = body.userMessageModels[body.userMessageModels.length - 1];
        if (m0 && m0.message && m0.message.extension) {
          var ext = m0.message.extension;
          var sender = (ext.senderUserId || ext['senderUserId'] || '').toString();
          var text = (ext.reminderContent || extractTextFromObj(ext) || '').toString().trim();
          var senderName = (ext.reminderTitle || ext['reminderTitle'] || '').toString().trim();
          var c = { arr: [], total: 0 };
          collectAllStrings(ext, 0, c, 32000);
          var full = c.arr.length ? c.arr.join(' | ') : text;
          var extra = {};
          extractExtraFields(ext, 0, extra, 40);
          if (extra.reminderUrl && !extra.itemId) { var im = (extra.reminderUrl || '').match(/itemId=(\d+)/); if (im && im[1]) extra.itemId = im[1]; }
          if (!sender && extra.reminderUrl) { var pm = (extra.reminderUrl || '').match(/peerUserId=(\d+)/); if (pm && pm[1]) sender = pm[1]; }
          var picUrl = (extra.picUrl || extra.imageUrl || '').toString().trim();
          if (!picUrl) picUrl = extractImageUrlFromObj(ext, 0);
          if (picUrl && !extra.picUrl) extra.picUrl = picUrl;
          var audioUrl = (extra.audioUrl || '').toString().trim();
          if (!audioUrl) audioUrl = extractAudioUrlFromObj(ext, 0);
          if (audioUrl && !extra.audioUrl) extra.audioUrl = audioUrl;
          var hasVideo = containsVideoUrlPattern(ext);
          var textOut = text || full || (picUrl ? '[图片]' : '') || (audioUrl ? '[语音]' : '') || (hasVideo ? '[视频]' : '');
          if (textOut) {
            var oCid = (ext.cid || '').toString().trim();
            if (!oCid && extra.reminderUrl) { var sm = (extra.reminderUrl || '').match(/sid=(\d+)/); if (sm && sm[1]) oCid = sm[1] + '@goofish'; }
            var o = { text: textOut, full: full || textOut, fromSelf: myUid ? (sender === myUid || sender === myUid.replace('@goofish', '')) : false, cid: oCid, senderId: (sender || '').split('@')[0] || '', senderName: senderName, extra: extra, imageUrl: picUrl, audioUrl: audioUrl };
            if (audioUrl && full) { var m = full.match(/(\d+\.PNM)/i); if (m && m[1]) o.rawMessageId = m[1].trim(); }
            results.push(o);
          }
        }
      }
      if (results.length === 0 && body && (body.extension || body.syncPushPackage || body.userMessageModels || body.userConvs)) {
        var cBody = { arr: [], total: 0 };
        collectAllStrings(body, 0, cBody, 32000);
        var fullBody = cBody.arr.length ? cBody.arr.join(' | ') : '';
        if (fullBody) {
          var textBody = pickBestMessageFromFull(fullBody);
          if (textBody) results.push({ text: textBody, full: fullBody, fromSelf: false, cid: '', senderId: '', senderName: '', extra: {} });
        }
      }
    } catch (e) {}
    return results;
  }

  function pushRecv(msg) {
    var text = (msg.text || '').trim();
    var full = (msg.full || '').trim();
    var imageUrl = (msg.imageUrl || (msg.extra && (msg.extra.picUrl || msg.extra.imageUrl)) || '').toString().trim();
    var audioUrl = (msg.audioUrl || (msg.extra && msg.extra.audioUrl) || '').toString().trim();
    if (!text && !full && !imageUrl && !audioUrl) return;
    var extra = (msg.extra && typeof msg.extra === 'object') ? msg.extra : {};
    var senderId = (msg.senderId || '').toString().trim().split('@')[0] || '';
    var cid = (msg.cid || '').toString().trim();
    if ((!senderId || !extra.itemId || !cid) && extra.reminderUrl) {
      var ru = (extra.reminderUrl || '').toString();
      if (!senderId) { var pm = ru.match(/peerUserId=(\d+)/); if (pm && pm[1]) senderId = pm[1]; }
      if (!extra.itemId) { var im = ru.match(/itemId=(\d+)/); if (im && im[1]) extra.itemId = im[1]; }
      if (!cid) { var sm = ru.match(/sid=(\d+)/); if (sm && sm[1]) cid = sm[1] + '@goofish'; }
    }
    var payload = {
      type: 'recv',
      fromSelf: !!msg.fromSelf,
      text: text || full || (imageUrl ? '[图片]' : '') || (audioUrl ? '[语音]' : ''),
      full: full || text || (imageUrl ? '[图片]' : '') || (audioUrl ? '[语音]' : ''),
      cid: cid,
      senderId: senderId,
      senderName: (msg.senderName || '').toString().trim(),
      selfUserId: (myUid || '').toString().split('@')[0] || '',
      imageUrl: imageUrl,
      audioUrl: audioUrl
    };
    if (msg.rawMessageId && audioUrl) payload.rawMessageId = String(msg.rawMessageId).trim();
    if (Object.keys(extra).length > 0) payload.extra = extra;
    else if (imageUrl || audioUrl) { payload.extra = {}; if (imageUrl) payload.extra.picUrl = imageUrl; if (audioUrl) payload.extra.audioUrl = audioUrl; }
    window.__xianyu_log_queue.push(payload);
  }

  function pushSend(text, cid, senderId) {
    window.__xianyu_log_queue.push({ type: 'send', text: (text || '').trim(), cid: cid || '', senderId: (senderId || '').toString().trim() });
  }

  /** 仅单条消息推送才入队：会话列表/用户列表/listUserMessages 等不入队，避免重复打印与重复处理 */
  function isSingleMessagePush(rawStr) {
    try {
      var j = typeof rawStr === 'string' ? JSON.parse(rawStr) : rawStr;
      if (!j || typeof j !== 'object') return false;
      var body = j.body;
      if (!body) return false;
      if (body.userConvs !== undefined && body.userConvs !== null) return false;
      if (body.nextCursor !== undefined) return false;
      if (typeof body === 'string' && body.length > 50) return true;
      if (body.extension && typeof body.extension === 'object') return true;
      if (body.syncPushPackage && Array.isArray(body.syncPushPackage.data) && body.syncPushPackage.data.length > 0) return true;
      if (body.userMessageModels && Array.isArray(body.userMessageModels) && !body.extension && typeof body !== 'string') return false;
      return true;
    } catch (e) { return false; }
  }

  function extractSendText(dataStr) {
    try {
      var payload = JSON.parse(dataStr);
      var body = payload && payload.body;
      if (!Array.isArray(body) || !body[0] || !body[0].content || !body[0].content.custom || !body[0].content.custom.data) return null;
      var b64 = (body[0].content.custom.data || '').replace(/[^A-Za-z0-9+/=]/g, '');
      while (b64.length % 4) b64 += '=';
      var binStr = atob(b64);
      var bytes = new Uint8Array(binStr.length);
      for (var i = 0; i < binStr.length; i++) bytes[i] = binStr.charCodeAt(i);
      var innerStr = new TextDecoder('utf-8').decode(bytes);
      var inner = JSON.parse(innerStr);
      var text = inner && inner.text && inner.text.text;
      var cid = (body[0].cid || '').toString().split('@')[0] || '';
      var senderId = '';
      if (body[1] && body[1].actualReceivers && Array.isArray(body[1].actualReceivers)) {
        var myUidNorm = (myUid || '').toString().split('@')[0];
        for (var r = 0; r < body[1].actualReceivers.length; r++) {
          var rec = (body[1].actualReceivers[r] || '').toString().split('@')[0];
          if (rec && rec !== myUidNorm) { senderId = rec; break; }
        }
      }
      return { text: text, cid: cid, senderId: senderId };
    } catch (e) {}
    return null;
  }

  function utf8ToBase64(str) {
    try {
      return btoa(unescape(encodeURIComponent(str)));
    } catch (e) {
      return btoa(str);
    }
  }

  /* ========== 转聊（客户咨询 -> 发往上家）流程说明 ==========
   * 场景：客户首次咨询，还没有「己方-上家」会话，需要先建会话拿到 cid 再发消息。
   * 流程：Python 设 __xianyu_pending_result = { relay:true, relayPeerUserId, relayItemId, relayText, relayMyUid }
   *   -> setInterval 发现后设 __xianyu_relay_pending，用 __xianyu_lwp_ws 发 SingleChatConversation/create
   *   -> 服务端在同一 lwp 连接上回 create 响应（code 200，body 里含 cid）
   *   -> 任一条 WS 的 message 里 isCreateLikeResponse 认出该响应，tryParseCreateResponseCid 取 cid
   *   -> 用当前 ws 调 __xianyu_send_message(cid, 上家uid, 正文)，清掉 relay_pending
   * 关键点：
   * 1. create 必须发在「发过 lwp 的那条 WS」上（__xianyu_lwp_ws），否则响应收不到或收错连接。
   * 2. 识别 create 响应：isCreateLikeResponse 看 lwp 含 SingleChatConversation 且 code=200，或 body 形似会话。
   * 3. 取 cid：tryParseCreateResponseCid 支持 body / body[0] / singleChatUserConversation.singleChatConversation 及 cid/lid/l。
   * 若后续「转聊已发往上家」不出现，可排查：
   * - 日志是否有「转聊 create 已发送」：无则 setInterval 未拿到 lwp_ws 或 pending_result 未设对。
   * - 是否有「relay 收到 200 但未识别为 create」：有则服务端响应格式变了，需放宽 isCreateLikeResponse 或看前 300 字改识别。
   * - 是否有「create 响应 未解析到 cid」：有则响应里 cid 路径变了，需按实际 body 结构改 tryParseCreateResponseCid。
   */

  /** 从 WS 消息中解析 create 响应里的 cid；若传 expectPeer/expectMy 则校验 pair 一致才返回（避免 getByCids 等响应的 cid 被误用）。 */
  function tryParseCreateResponseCid(str, expectPeerUid, expectMyUid) {
    try {
      var j = JSON.parse(str);
      var body = j && j.body;
      if (!body) return null;
      var conv = (body && body.singleChatConversation) || (Array.isArray(body) && body[0] && body[0].singleChatConversation);
      var cid = conv && (conv.cid || conv['cid']);
      if (!cid && Array.isArray(body) && body[0]) {
        var scuc = body[0].singleChatUserConversation;
        var inner = scuc && scuc.singleChatConversation;
        if (inner && (inner.cid || inner['cid'])) { cid = inner.cid || inner['cid']; conv = inner; }
        if (!cid && body[0].cid) { cid = body[0].cid; conv = body[0]; }
        if (!cid && body[0].lid != null && body[0].lid !== '') cid = String(body[0].lid);
        if (!cid && body[0].l != null && body[0].l !== '') cid = String(body[0].l);
      }
      if (!cid && body && (body.cid || body['cid'])) cid = body.cid || body['cid'];
      if (!cid && body && (body.lid != null && body.lid !== '')) cid = String(body.lid);
      if (!cid && body && (body.l != null && body.l !== '')) cid = String(body.l);
      if (cid == null || cid === '') return null;
      if (expectPeerUid != null && expectPeerUid !== '' && expectMyUid != null && expectMyUid !== '' && conv) {
        var p1 = (conv.pairFirst || '').toString().split('@')[0];
        var p2 = (conv.pairSecond || '').toString().split('@')[0];
        var peer = (expectPeerUid + '').trim();
        var my = (expectMyUid + '').trim();
        var ok = (p1 === peer && p2 === my) || (p1 === my && p2 === peer);
        if (!ok) return null;
      }
      return (cid + '').toString().split('@')[0] || (cid + '');
    } catch (e) { return null; }
  }

  /** 识别 create 响应：含 lwp 且为 create、或 body 形似会话（singleChatConversation/singleChatUserConversation/cid 等） */
  function isCreateLikeResponse(str) {
    try {
      var j = JSON.parse(str);
      if (j && (j.lwp === '/r/SingleChatConversation/create' || (j.lwp && j.lwp.indexOf('SingleChatConversation') !== -1)) && (j.code === 200 || j.code === '200')) return true;
      var body = j && j.body;
      if (!body || typeof body !== 'object') return false;
      if (body.nextCursor !== undefined && body.userMessageModels !== undefined) return false;
      if (body.singleChatConversation != null || body.visible !== undefined || body.modifyTime !== undefined || body.joinTime !== undefined || body.cid != null || body.lid != null || body.l != null) return true;
      if (Array.isArray(body) && body[0]) {
        var first = body[0];
        if (first.singleChatConversation != null || first.singleChatUserConversation != null || first.cid != null) return true;
      }
      return false;
    } catch (e) { return false; }
  }

  /** 转聊：发 SingleChatConversation/create。响应由 addCaptureListener 的 message 里识别并解析 cid，再调 __xianyu_send_message 发正文。ws 必须为 lwp 那条。 */
  function relaySendCreate(ws, peerUserId, itemId, text, myUidVal) {
    if (!ws || ws.readyState !== 1 || !peerUserId || !text) return false;
    var pairFirst = (peerUserId + '').trim();
    if (pairFirst.indexOf('@') === -1) pairFirst = pairFirst + '@goofish';
    var pairSecond = (myUidVal || myUid || '').toString().trim();
    if (pairSecond.indexOf('@') === -1 && pairSecond) pairSecond = pairSecond + '@goofish';
    if (!pairSecond) return false;
    var midTs = Date.now();
    var mid = '' + Math.floor(Math.random() * 1000) + midTs + ' 0';
    var createPayload = {
      lwp: '/r/SingleChatConversation/create',
      headers: { mid: mid },
      body: [{ pairFirst: pairFirst, pairSecond: pairSecond, bizType: '1', extension: { itemId: (itemId || '') }, ctx: { appVersion: '1.0', platform: 'web' } }]
    };
    try {
      ws.send(JSON.stringify(createPayload));
      return true;
    } catch (e) { return false; }
  }

  /* ========== 上家回复转买家（及任意「已有 cid」的发消息）==========
   * 场景：上家回复后 Python 注入 result = { send: true, cid, senderId: 买家uid, text, myUid, relayToBuyer: true }，
   *       setInterval 调本函数发 sendByReceiverScope。必须用 __xianyu_lwp_ws，否则发到错链路，无回执无错误。
   * 回执：同一 LWP 连接上会收到 code 200/错误，addCaptureListener 的 message 里按 mid 匹配 root.__xianyu_pending_send_receipt。
   */

  /** 供 Python 调用：向指定会话发一条文本消息。cid、senderId 可为纯数字，会自动补 @goofish。myUidOverride 可选；relayToBuyer 可选。必须走 LWP 通道否则无回执。 */
  window.__xianyu_send_message = function (cid, senderId, text, myUidOverride, relayToBuyer) {
    var ws = window.__xianyu_lwp_ws || window.__xianyu_ws;
    if (!ws || ws.readyState !== 1) {
      if (window.__xianyu_log_queue) window.__xianyu_log_queue.push({ type: 'relay_log', message: 'send_message 投递失败: ws 不存在或未 OPEN readyState=' + (ws ? ws.readyState : 'null') });
      return false;
    }
    if (!text || typeof text !== 'string' || !String(text).trim()) {
      if (window.__xianyu_log_queue) window.__xianyu_log_queue.push({ type: 'relay_log', message: 'send_message 投递失败: text 为空或非字符串' });
      return false;
    }
    var cidStr = (cid || '').toString().trim();
    if (cidStr.indexOf('@') === -1) cidStr = cidStr + '@goofish';
    var senderStr = (senderId || '').toString().trim();
    if (senderStr.indexOf('@') === -1) senderStr = senderStr + '@goofish';
    var myUidStr = (myUidOverride || (typeof myUid !== 'undefined' ? myUid : '') || '').toString().trim();
    if (myUidStr.indexOf('@') === -1 && myUidStr) myUidStr = myUidStr + '@goofish';
    if (!myUidStr) {
      if (window.__xianyu_log_queue) window.__xianyu_log_queue.push({ type: 'relay_log', message: 'send_message 投递失败: myUid 为空 myUidOverride=' + (myUidOverride || '') + ' pageMyUid=' + (typeof myUid !== 'undefined' ? myUid : 'undefined') });
      return false;
    }
    var contentPayload = { contentType: 1, text: { text: text } };
    var contentDataB64 = utf8ToBase64(JSON.stringify(contentPayload));
    var midTs = Date.now();
    var mid = '' + Math.floor(Math.random() * 1000) + midTs + ' 0';
    var uuid = '-' + midTs + '1';
    var msgObj = {
      uuid: uuid,
      cid: cidStr,
      conversationType: 1,
      content: { contentType: 101, custom: { type: 1, data: contentDataB64 } },
      redPointPolicy: 0,
      extension: { extJson: '{}' },
      ctx: { appVersion: '1.0', platform: 'web' },
      mtags: {},
      msgReadStatusSetting: 1
    };
    var receivers = [senderStr, myUidStr];
    var body = [msgObj, { actualReceivers: receivers }];
    var payload = { lwp: '/r/MessageSend/sendByReceiverScope', headers: { mid: mid }, body: body };
    var root = typeof window !== 'undefined' && window.top ? window.top : window;
    try {
      root.__xianyu_pending_send_receipt = { mid: mid, cidStr: cidStr, senderStr: senderStr, ts: Date.now(), relayToBuyer: !!relayToBuyer };
      if (window.__xianyu_log_queue && relayToBuyer) window.__xianyu_log_queue.push({ type: 'relay_log', message: '上家回复转聊 目标cid=' + cidStr + ' receivers=' + JSON.stringify(receivers) + ' extension=' + (msgObj.extension && msgObj.extension.extJson ? msgObj.extension.extJson : '{}') });
      ws.send(JSON.stringify(payload));
      if (window.__xianyu_log_queue) window.__xianyu_log_queue.push({ type: 'relay_log', message: 'send_message 已发出(待回执) mid=' + mid + ' cid=' + cidStr });
      setTimeout(function () {
        if (root.__xianyu_pending_send_receipt && root.__xianyu_pending_send_receipt.mid === mid) {
          if (window.__xianyu_log_queue) window.__xianyu_log_queue.push({ type: 'relay_log', message: 'send_message 5秒内未匹配到回执 mid=' + mid + '（已发送则服务端必有返回，若上方有「等回执时收到带code的响应」请据此改匹配逻辑）' });
          root.__xianyu_pending_send_receipt = null;
        }
      }, 5000);
      return true;
    } catch (e) {
      root.__xianyu_pending_send_receipt = null;
      if (window.__xianyu_log_queue) window.__xianyu_log_queue.push({ type: 'relay_log', message: 'send_message 投递失败: ws.send 异常 ' + (e && e.message ? e.message : String(e)) });
      return false;
    }
  };

  /**
   * 供 Python 轮询同一帧内调用：读「消息」旁未读角标 DOM，返回与原先队列 dom_badge 相同结构的单条对象；uid 非法返回 null。
   * 不写入 __xianyu_log_queue（由 Python 批处理日志）。
   */
  window.__xianyu_read_badge_dom = function (uidForBadge) {
    var uidNorm = (uidForBadge || '').toString().replace(/@goofish/gi, '').trim();
    if (!uidNorm) return null;
    var count = 0;
    var readOk = false;
    var readSource = '';
    function findBadgeInDoc(doc) {
      if (!doc || !doc.body) return null;
      var header = doc.querySelector('[class*="conv-header"]');
      if (!header) return null;
      var el = header.querySelector('sup[class*="ant-badge-count"]');
      if (el) return { el: el, parent: header };
      var badgeWrap = header.querySelector('span[class*="ant-badge"]');
      if (badgeWrap && !badgeWrap.querySelector('sup[class*="ant-badge-count"]')) return { zeroBadge: true, parent: header };
      return null;
    }
    try {
      var doc = typeof document !== 'undefined' ? document : null;
      var found = doc ? findBadgeInDoc(doc) : null;
      if (!found && doc) {
        var iframes = doc.querySelectorAll ? doc.querySelectorAll('iframe') : [];
        for (var i = 0; i < iframes.length; i++) {
          try {
            var idoc = iframes[i].contentDocument || iframes[i].contentWindow.document;
            if (idoc) { found = findBadgeInDoc(idoc); if (found) break; }
          } catch (e) {}
        }
      }
      if (found) {
        if (found.zeroBadge) {
          count = 0;
          readOk = true;
          readSource = 'conv-header内无角标（ant-badge为空），判定为0条未读';
        } else {
          var el = found.el, parentForSource = found.parent;
          var raw = (el.getAttribute && el.getAttribute('title')) || (el.textContent || '').trim();
          if (raw !== '') { var num = parseInt(raw, 10); if (!isNaN(num) && num >= 0) { count = num; readOk = true; } }
          readSource = '父节点=' + (parentForSource ? parentForSource.tagName + (parentForSource.className ? ' class=' + String(parentForSource.className).split(/\s+/)[0] : '') : '') + ' 元素=sup class=' + (el.className || '') + ' title=' + (el.getAttribute ? (el.getAttribute('title') || '') : '');
        }
      }
    } catch (eDom) {}
    if (readOk) {
      return { type: 'dom_badge', uid: uidNorm, count: count, source: readSource };
    }
    return { type: 'dom_badge', uid: uidNorm, noElement: true };
  };

  /** 为每条 WebSocket 挂上 send/message 钩子：记录 LWP 通道、打 send/recv 日志、匹配 send_message 回执、识别 create 响应并发上家正文。 */
  function addCaptureListener(ws) {
    if (patchedWS.has(ws)) return;
    try {
      patchedWS.add(ws);
      window.__xianyu_ws = ws;
      var nativeSend = ws.send.bind(ws);
      ws.send = function (data) {
        var s = typeof data === 'string' ? data : '';
        if (s) window.__xianyu_log_queue.push({ type: 'send_raw', raw: s });
        /* 标记 LWP 通道：发过 lwp 或 /r/ 的 WS，create 与 sendByReceiverScope 都必须走这条，否则无回执 */
        if (s && (s.indexOf('"lwp"') !== -1 || s.indexOf('/r/') !== -1)) window.__xianyu_lwp_ws = ws;
        if (s.indexOf('sendByReceiverScope') !== -1) {
          var out = extractSendText(s);
          if (out && out.text) pushSend(out.text, out.cid, out.senderId);
        }
        return nativeSend.call(ws, data);
      };
      ws.addEventListener('message', function (event) {
        try {
          var str = typeof event.data === 'string' ? event.data : '';
          if (!str) return;
          /* send_message 回执（上家回复转买家 / 任意发消息）：同一 LWP 连接上会收到 code 200 或错误。用 mid 匹配 root.__xianyu_pending_send_receipt；兼容数组/raw 格式。 */
          var root = typeof window !== 'undefined' && window.top ? window.top : window;
          var pending = root.__xianyu_pending_send_receipt;
          try {
            var j = JSON.parse(str);
            /* 回包可能是数组，取首元素再认 code/mid */
            if (Array.isArray(j) && j.length > 0) j = j[0];
            var rmid = '';
            if (j && j.headers && (j.headers.mid !== undefined && j.headers.mid !== null)) rmid = String(j.headers.mid);
            if (!rmid && j && j.body && (j.body.mid !== undefined && j.body.mid !== null)) rmid = String(j.body.mid);
            if (!rmid && j && (j.requestId !== undefined && j.requestId !== null)) rmid = String(j.requestId);
            if (!rmid && j && j.body && typeof j.body === 'object' && (j.body.requestId !== undefined && j.body.requestId !== null)) rmid = String(j.body.requestId);
            if (pending && !rmid && typeof str === 'string' && str.indexOf(pending.mid) !== -1 && (typeof j.code !== 'undefined')) rmid = pending.mid;
            function _midEq(a, b) { if (!a || !b) return a === b; var x = String(a).trim(), y = String(b).trim(); return x === y || x.indexOf(y) !== -1 || y.indexOf(x) !== -1; }
            if (rmid && pending && _midEq(pending.mid, rmid)) {
              var codeOk = (j.code === 200 || j.code === '200');
              if (window.__xianyu_log_queue) {
                window.__xianyu_log_queue.push({ type: 'relay_log', message: codeOk ? 'send_message 发送成功(有回执) mid=' + rmid : 'send_message 发送不成功(有返回) code=' + (j.code != null ? j.code : '') + ' mid=' + rmid });
                if (codeOk && pending.relayToBuyer) window.__xianyu_log_queue.push({ type: 'relay_log', message: '上家回复转聊成功(有回执)' });
              }
              root.__xianyu_pending_send_receipt = null;
            } else if (pending && typeof j.code !== 'undefined' && window.__xianyu_log_queue) {
              window.__xianyu_log_queue.push({ type: 'relay_log', message: 'send_message 等回执时收到带code的响应(未匹配mid) 前500字: ' + str.slice(0, 500) });
            }
          } catch (e) {
            /* 解析失败时：若有 pending 且 raw 中同时含 code:200 与本次 mid，仍视为回执（回包可能被包在数组或非标准 JSON） */
            if (pending && typeof str === 'string' && str.length > 0 && str.length < 2000) {
              var hasCode200 = str.indexOf('"code":200') !== -1 || str.indexOf('"code": 200') !== -1 || str.indexOf('"code":200 ') !== -1;
              var hasMid = str.indexOf(pending.mid) !== -1 || str.indexOf(pending.mid.replace(' 0', '')) !== -1;
              if (hasCode200 && hasMid && window.__xianyu_log_queue) {
                window.__xianyu_log_queue.push({ type: 'relay_log', message: 'send_message 发送成功(有回执,raw匹配) mid=' + pending.mid });
                if (pending.relayToBuyer) window.__xianyu_log_queue.push({ type: 'relay_log', message: '上家回复转聊成功(有回执)' });
                root.__xianyu_pending_send_receipt = null;
              }
            }
          }
          /* 转聊：有 relay_pending 时，任一条 WS 收到消息都尝试认 create 响应并解析 cid，用当前 ws 发正文 */
          if (window.__xianyu_relay_pending) {
            if (isCreateLikeResponse(str)) {
              var cid = tryParseCreateResponseCid(str, window.__xianyu_relay_pending.peerUserId, window.__xianyu_relay_pending.myUid);
              if (cid) {
                window.__xianyu_log_queue.push({ type: 'relay_log', message: '是否生成了 cid: 是 cid=' + cid + ' 准备发送' });
                var prevWs = window.__xianyu_ws;
                window.__xianyu_ws = ws;
                window.__xianyu_send_message(cid, window.__xianyu_relay_pending.peerUserId, window.__xianyu_relay_pending.text);
                if (prevWs && prevWs !== ws) window.__xianyu_ws = prevWs;
                window.__xianyu_log_queue.push({ type: 'relay_log', message: '转聊已发往上家 cid=' + cid });
                window.__xianyu_relay_pending = null;
                return;
              }
              window.__xianyu_log_queue.push({ type: 'relay_log', message: 'create 响应 未解析到 cid，是否生成了 cid: 否' });
            } else {
              /* 调试：收到 200+body 但未识别为 create 时打前 300 字，便于对照服务端格式改 isCreateLikeResponse/tryParseCreateResponseCid */
              try {
                var j = JSON.parse(str);
                if (j && (j.code === 200 || j.code === '200') && j.body != null) window.__xianyu_log_queue.push({ type: 'relay_log', message: 'relay 收到 200 但未识别为 create 前300字: ' + str.slice(0, 300) });
              } catch (e) {}
            }
          }
          window.__xianyu_log_queue.push({ type: 'recv_raw', raw: str });
          /* 未读角标 DOM 由 Python 轮询 drain 队列时调用 __xianyu_read_badge_dom，此处仅同步 reg-uid → myUid */
          try {
            var j0 = typeof str === 'string' ? JSON.parse(str) : str;
            if (Array.isArray(j0) && j0.length > 0) j0 = j0[0];
            if (j0 && j0.headers && (j0.headers['reg-uid'] != null)) {
              var _reg = (j0.headers['reg-uid'] || '').toString().trim();
              if (_reg) myUid = _reg;
            }
          } catch (e2) {}
          if (!isSingleMessagePush(str)) return;
          var list = parsePushMessage(str);
          for (var i = 0; i < list.length; i++) {
            if (list[i].text || list[i].full) pushRecv(list[i]);
          }
        } catch (e) {}
      });
    } catch (e) {}
  }

  /* ========== 轮询 Python 注入的 __xianyu_pending_result ==========
   * relay === true：客户消息转上家，先 create 再在 create 回包回调里发正文（见上方「转聊」说明）。
   * send === true && cid：上家回复转买家 / 自动回复，直接 __xianyu_send_message(cid, senderId, text)，必须用 lwp_ws（见 __xianyu_send_message 内）。
   */
  window.__xianyu_last_pending_id = window.__xianyu_last_pending_id || '';
  setInterval(function () {
    try {
      var result = window.__xianyu_pending_result;
      if (!result || typeof result !== 'object') return;
      var pid = result._pending_id;
      if (!pid || pid === window.__xianyu_last_pending_id) return;
      var ws = window.__xianyu_lwp_ws || window.__xianyu_ws;
      if (!ws || ws.readyState !== 1) {
        window.__xianyu_log_queue.push({ type: 'relay_log', message: 'pending 未投递: ws 不可用 ws=' + (ws ? '有' : '无') + ' readyState=' + (ws ? ws.readyState : '') });
        return;
      }
      window.__xianyu_last_pending_id = pid;
      if (result.relay === true) {
        /* 需建会话再转聊：设 relay_pending，用 lwp_ws 发 create，等 message 里收响应取 cid 再发正文 */
        var peer = (result.relayPeerUserId || '').toString().trim();
        var itemId = (result.relayItemId || '').toString().trim();
        var text = (result.relayText || '').toString().trim();
        var myUidVal = (result.relayMyUid || '').toString().trim();
        if (peer && text) {
          window.__xianyu_relay_pending = { peerUserId: peer, itemId: itemId, text: text, myUid: myUidVal };
          if (relaySendCreate(ws, peer, itemId, text, myUidVal)) {
            window.__xianyu_log_queue.push({ type: 'relay_log', message: '转聊 create 已发送 上家=' + peer + ' itemId=' + itemId });
          } else {
            window.__xianyu_relay_pending = null;
          }
        }
      } else if (result.send === true && result.text && result.cid) {
        /* 上家回复转买家 或 自动回复：已有 cid，直接 send_message（内部走 __xianyu_lwp_ws） */
        var textPreview = (result.text || '').toString().trim().slice(0, 80);
        var ok = window.__xianyu_send_message(result.cid, result.senderId, result.text, result.myUid, result.relayToBuyer);
        if (ok) {
          window.__xianyu_log_queue.push({ type: 'relay_log', message: '上家回复/自动回复已发出(待回执) 内容前80字=' + (textPreview || '(空)') });
        } else {
          window.__xianyu_log_queue.push({ type: 'relay_log', message: '自动回复投递失败(见上方 relay_log 原因)' });
        }
      }
      window.__xianyu_pending_result = null;
    } catch (e) {
      if (window.__xianyu_log_queue) window.__xianyu_log_queue.push({ type: 'relay_log', message: 'pending 轮询异常 ' + (e && e.message ? e.message : String(e)) });
    }
  }, 400);

  var origAdd = EventTarget.prototype.addEventListener;
  EventTarget.prototype.addEventListener = function (type, listener, options) {
    if (this instanceof WebSocket && type === 'message') addCaptureListener(this);
    return origAdd.apply(this, arguments);
  };
  try {
    var desc = Object.getOwnPropertyDescriptor(WebSocket.prototype, 'onmessage');
    if (desc && desc.set) {
      var origSet = desc.set;
      Object.defineProperty(WebSocket.prototype, 'onmessage', {
        set: function (fn) { addCaptureListener(this); return origSet.call(this, fn); },
        get: desc.get ? function () { return desc.get.call(this); } : undefined,
        configurable: true,
        enumerable: true
      });
    }
  } catch (e) {}

  /* 未读仅依赖推送：不拦截 fetch/XHR 的 idlemessage/session.sync 响应，避免与推送路径混在一起 */

  console.warn('[闲鱼消息观察] 已加载（仅 WS 推送），收/发消息写入 __xianyu_log_queue，由 Python 打印到终端');
})();
