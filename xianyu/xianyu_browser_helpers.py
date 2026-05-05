#!/usr/bin/env python3
"""
闲鱼助手 - 浏览器相关工具与异步接口（与 UI 解耦）
供 xianyu_browser_ui / xianyu_browser_logic 调用。
"""

import json
import os
import time
import asyncio
import re
from typing import Optional


def js_escape(s):
    """转义字符串用于放入 JS 单引号内"""
    return s.replace("\\", "\\\\").replace("'", "\\'").replace("\n", "\\n").replace("\r", "\\r")


def make_address_search_script(keyword: str) -> str:
    """
    生成在发布页执行的 JS：拦截高德 Place API 响应 → 点击地址 → 输入关键词 → 取第3条建筑物
    返回 JSON 字符串: {"ok":true,"addr":{...}} 或 {"ok":false,"msg":"..."}
    """
    kw_esc = js_escape(keyword)
    return f"""
(function() {{
  var keyword = '{kw_esc}';
  var maxWait = 12000;
  var pollMs = 200;
  var elapsed = 0;

  if (!window.location.href.includes('/publish')) {{
    return JSON.stringify({{ ok: false, msg: '未在发布页' }});
  }}

  window.__xianyuAmapPois = null;

  var origOpen = XMLHttpRequest.prototype.open;
  XMLHttpRequest.prototype.open = function(method, url) {{
    this._url = url;
    return origOpen.apply(this, arguments);
  }};
  var origSend = XMLHttpRequest.prototype.send;
  XMLHttpRequest.prototype.send = function() {{
    var xhr = this;
    if (xhr._url && xhr._url.indexOf('restapi.amap.com') !== -1 && xhr._url.indexOf('place') !== -1) {{
      xhr.addEventListener('load', function() {{
        try {{
          var j = JSON.parse(xhr.responseText || '{{}}');
          if (j.status === '1' && j.pois && j.pois.length) {{
            window.__xianyuAmapPois = j.pois;
          }}
        }} catch (e) {{}}
      }});
    }}
    return origSend.apply(this, arguments);
  }};

  var clickAddr = document.querySelector('[data-spm-anchor-id="a21ybx.publish.0.i1.4f3a7310dCyTvs"]') ||
    document.querySelector('.addressWrap--qO_6KVXf') ||
    document.querySelector('[class*="addressWrap"]') ||
    document.querySelector('.address--WJCNfSkh');
  if (!clickAddr) {{
    return JSON.stringify({{ ok: false, msg: '未找到地址区域，请确保在发布页' }});
  }}
  clickAddr.click();

  function pollSearchInput() {{
    var inp = document.getElementById('search-input') || document.querySelector('input[placeholder*="搜索地点"]');
    if (inp) {{
      inp.focus();
      inp.value = keyword;
      inp.dispatchEvent(new Event('input', {{ bubbles: true }}));
      inp.dispatchEvent(new Event('change', {{ bubbles: true }}));
      inp.dispatchEvent(new KeyboardEvent('keyup', {{ key: 'Enter', bubbles: true }}));
      return true;
    }}
    return false;
  }}

  function tryPoll() {{
    if (pollSearchInput()) return;
    elapsed += pollMs;
    if (elapsed < 2000) setTimeout(tryPoll, pollMs);
  }}
  setTimeout(tryPoll, 300);

  function waitForPois() {{
    if (window.__xianyuAmapPois && window.__xianyuAmapPois.length) {{
      var pois = window.__xianyuAmapPois;
      var concrete = [];
      for (var i = 0; i < pois.length; i++) {{
        var p = pois[i];
        var name = (p.name || '').trim();
        if (!name || !p.location || p.location.indexOf(',') === -1) continue;
        if (name.endsWith('省') || name.endsWith('市') || name === keyword) continue;
        concrete.push(p);
      }}
      var idx = concrete.length > 2 ? 2 : (concrete.length > 1 ? 1 : 0);
      var sel = concrete[idx] || pois[0];
      if (!sel || !sel.location) return JSON.stringify({{ ok: false, msg: '无有效POI' }});
      var parts = sel.location.split(',');
      var lat = parts[1] ? parts[1].trim() : '';
      var lng = parts[0] ? parts[0].trim() : '';
      var gps = lat && lng ? lat + ',' + lng : sel.location;
      var div = parseInt(sel.adcode, 10) || 0;
      var addr = {{
        area: sel.adname || '',
        city: sel.cityname || sel.pname || keyword,
        divisionId: isNaN(div) ? 0 : div,
        gps: gps,
        poiId: sel.id || '',
        poiName: sel.name || ''
      }};
      return JSON.stringify({{ ok: true, addr: addr }});
    }}
    elapsed += pollMs;
    if (elapsed >= maxWait) {{
      return JSON.stringify({{ ok: false, msg: '等待高德响应超时' }});
    }}
    return null;
  }}

  return new Promise(function(resolve) {{
    var done = false;
    function finish(r) {{
      if (done) return;
      done = true;
      resolve(r);
    }}
    var interval = setInterval(function() {{
      var r = waitForPois();
      if (r !== null) {{
        clearInterval(interval);
        finish(r);
      }}
    }}, pollMs);
    setTimeout(function() {{
      clearInterval(interval);
      if (!done) finish(JSON.stringify({{ ok: false, msg: '超时未获取到POI' }}));
    }}, maxWait);
  }});
}})();
"""


def make_fetch_js(url, body):
    """生成在浏览器内执行 fetch 的 JS，返回 Promise 解析为 JSON 字符串；失败时带回 status 和 body 便于日志"""
    url_esc = js_escape(url)
    body_esc = js_escape(body)
    return f"""
(function() {{
  var url = '{url_esc}';
  var body = '{body_esc}';
  return fetch(url, {{
    method: 'POST',
    body: body,
    headers: {{ 'Content-Type': 'application/x-www-form-urlencoded' }},
    credentials: 'include'
  }}).then(function(r) {{
    return r.text().then(function(t) {{
      try {{
        var d = t ? JSON.parse(t) : {{}};
        d._httpStatus = r.status;
        d._httpStatusText = r.statusText;
        return JSON.stringify(d);
      }} catch (e) {{
        return JSON.stringify({{ error: 'parse', _httpStatus: r.status, _body: t ? t.slice(0, 600) : '' }});
      }}
    }});
  }}).catch(function(e) {{
    return JSON.stringify({{ error: String(e), _stack: (e && e.stack) ? String(e.stack).slice(0, 300) : '' }});
  }});
}})();
"""


def parse_card_list_to_items(card_list: list) -> list:
    """从 cardList 解析商品列表"""
    items = []
    for card in card_list or []:
        if not isinstance(card, dict):
            continue
        cd = card.get("cardData", {}) or card
        item_id = cd.get("id") or card.get("id") or ""
        title = cd.get("title", "")
        price_info = cd.get("priceInfo", {})
        price = ""
        if isinstance(price_info, dict):
            price = price_info.get("price", "")
        if not price:
            detail = cd.get("detailParams", {})
            if isinstance(detail, dict):
                price = detail.get("soldPrice", "")
        if item_id:
            items.append({"itemId": str(item_id), "title": title or "", "price": price or ""})
    return items


def extract_group_from_response(data: dict, debug_log=None) -> tuple:
    """从 item.list 回应中提取 groupId、groupName（用于分页）。优先「在售」只含在售商品，不含已售出。"""
    group_list = data.get("itemGroupList") or data.get("groupList")
    if group_list is None:
        gi = data.get("groupInfo", {})
        group_list = gi.get("groupList") or gi.get("list") if isinstance(gi, dict) else None
    if group_list is None and isinstance(data.get("result"), dict):
        group_list = data["result"].get("itemGroupList") or data["result"].get("groupList")
    if not isinstance(group_list, list) or not group_list:
        if debug_log is not None:
            debug_log(f"[店铺列表] 未找到分组列表，data 顶层键: {list(data.keys())}")
        return None, None
    if debug_log is not None:
        names = [(g.get("groupName") or g.get("name"), g.get("groupId") or g.get("id")) for g in group_list if isinstance(g, dict)]
        debug_log(f"[店铺列表] 分组列表: {names}")
    # 优先「在售」（精确或包含），避免拿到包含已售出的「综合/全部」
    for g in group_list:
        if not isinstance(g, dict):
            continue
        gname = (g.get("groupName") or g.get("name") or "").strip()
        if "在售" in gname:
            gid = g.get("groupId") or g.get("id")
            if gid is not None:
                if debug_log is not None:
                    debug_log(f"[店铺列表] 使用分组: groupName={gname!r} groupId={gid}")
                return gid, gname
    for name in ("在售", "综合", "全部"):
        for g in group_list:
            if not isinstance(g, dict):
                continue
            gname = (g.get("groupName") or g.get("name") or "").strip()
            if gname != name:
                continue
            gid = g.get("groupId") or g.get("id")
            if gid is not None:
                if debug_log is not None:
                    debug_log(f"[店铺列表] 使用分组: groupName={gname!r} groupId={gid}")
                return gid, gname
    # 再试 defaultGroup
    for g in group_list:
        if not isinstance(g, dict):
            continue
        if g.get("defaultGroup"):
            gid = g.get("groupId") or g.get("id")
            gname = g.get("groupName") or g.get("name") or "综合"
            if gid is not None:
                if debug_log is not None:
                    debug_log(f"[店铺列表] 使用默认分组: groupName={gname!r} groupId={gid}")
                return gid, gname
    g = group_list[0]
    gid = g.get("groupId") or g.get("id")
    gname = g.get("groupName") or g.get("name") or "综合"
    if debug_log is not None:
        debug_log(f"[店铺列表] 使用首项分组: groupName={gname!r} groupId={gid}")
    return gid, gname


# ---------- 异步接口（mtop / alimebot） ----------


def _format_chat_time(ts_ms):
    """将消息时间戳(毫秒)格式化为 刚刚/x分钟前/昨天/MM-DD"""
    if not ts_ms:
        return ""
    try:
        t = int(ts_ms)
    except (TypeError, ValueError):
        return ""
    now_ms = int(time.time() * 1000)
    diff_ms = now_ms - t
    if diff_ms < 60000:
        return "刚刚"
    if diff_ms < 3600000:
        return f"{diff_ms // 60000}分钟前"
    if diff_ms < 86400000:
        return f"{diff_ms // 3600000}小时前"
    from datetime import datetime
    dt = datetime.fromtimestamp(t / 1000.0)
    if diff_ms < 172800000:  # 2天内
        return "昨天"
    return dt.strftime("%m-%d")


def _trans_cookies_first(cookie_str: str) -> dict:
    """解析 Cookie 字符串，重复键只保留第一次出现的（用于与验签一致，避免双 _m_h5_tk 非法请求）"""
    out = {}
    for part in cookie_str.split("; "):
        if "=" in part:
            k, v = part.split("=", 1)
            k, v = k.strip(), v.strip()
            if k and k not in out:
                out[k] = v
    return out


# 网页端会话列表「全类型」一次拉取时的 sessionTypes（与 redpoint 一致，便于拿全量）
CHAT_SESSION_FULL_TYPES = "[1,19,15,32,3,44,51,52,24]"


def _get_voice_md5_body_js() -> str:
    """返回用于 new Function('s', body) 的 MD5 函数体字符串（已转义），避免内联 MD5 触发 asm.js 校验。"""
    body = r"""
  try {
    var utf8 = unescape(encodeURIComponent(s));
    var nBytes = utf8.length;
    var state = [1732584193, -271733879, -1732584194, 271733878];
    function cmn(q, a, b, x, s, t) { a = (a + q + x + t) | 0; return ((a << s) | (a >>> (32 - s))) + b | 0; }
    function ff(a, b, c, d, x, s, t) { return cmn((b & c) | ((~b) & d), a, b, x, s, t); }
    function gg(a, b, c, d, x, s, t) { return cmn((b & d) | (c & (~d)), a, b, x, s, t); }
    function hh(a, b, c, d, x, s, t) { return cmn(b ^ c ^ d, a, b, x, s, t); }
    function ii(a, b, c, d, x, s, t) { return cmn(c ^ (b | (~d)), a, b, x, s, t); }
    function md5blk(ss) {
      var blks = [];
      for (var ii = 0; ii < 64; ii += 4)
        blks[ii >> 2] = ss.charCodeAt(ii) + (ss.charCodeAt(ii+1)<<8) + (ss.charCodeAt(ii+2)<<16) + (ss.charCodeAt(ii+3)<<24);
      return blks;
    }
    function md5cycle(x, k) {
      var a = x[0];
      var b = x[1];
      var c = x[2];
      var d = x[3];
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
      x[0] = (a + x[0]) | 0; x[1] = (b + x[1]) | 0; x[2] = (c + x[2]) | 0; x[3] = (d + x[3]) | 0;
    }
    var i = 64;
    while (i <= utf8.length) { md5cycle(state, md5blk(utf8.substring(i - 64, i))); i += 64; }
    utf8 = utf8.substring(i - 64);
    var tail = [0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0];
    for (i = 0; i < utf8.length; i++) tail[i >> 2] |= utf8.charCodeAt(i) << ((i % 4) << 3);
    tail[i >> 2] |= 0x80 << ((i % 4) << 3);
    if (i > 55) { md5cycle(state, tail); for (i = 0; i < 16; i++) tail[i] = 0; }
    tail[14] = nBytes * 8;
    md5cycle(state, tail);
    return state.map(function(x){ var h = (x >>> 0).toString(16); return ("00000000" + h).slice(-8); }).join("");
  } catch (e) {
    return "";
  }
"""
    return body.replace("\\", "\\\\").replace('"', '\\"').replace("\r", "").replace("\n", "\\n").strip()


def build_voice_to_text_fetch_script(raw_message_id: str, session_id: str) -> str:
    """构建在浏览器内执行的语音转文字 JS 脚本（与手动点击行为一致：直接用 cookie 中 token 调 voice.change，无预热）。
    补全 headers 与手动抓包一致。MD5 通过 new Function 注入。结果存入 window.__xianyu_voice_result__。
    若闲鱼官方 voice.change 持续返回非法请求，可后续改用第三方语音转文字 API（如阿里云、百度等）。"""
    data_val = json.dumps(
        {"messageId": raw_message_id, "sessionId": session_id, "sessionType": "1"},
        separators=(",", ":"),
    )
    data_val_js = data_val.replace("\\", "\\\\").replace("'", "\\'").replace('"', '\\"')
    md5_body_js = _get_voice_md5_body_js()
    return """
(function(){
  try { console.warn("[语音转文字-JS] 步骤1: 脚本开始执行"); } catch(e) {}
  window.__xianyu_voice_done__ = false;
  window.__xianyu_voice_result__ = null;
  var dataStr = "%s";
  function getToken() {
    var c = typeof document !== "undefined" ? document.cookie : "";
    var parts = c.split(";");
    for (var i = 0; i < parts.length; i++) {
      var p = parts[i].trim();
      if (p.indexOf("_m_h5_tk=") === 0) return p.slice("_m_h5_tk=".length).split("_")[0];
    }
    return "";
  }
  var token = getToken();
  try { console.warn("[语音转文字-JS] 步骤2: cookie token=" + (token ? "有" : "无")); } catch(e) {}
  if (!token) {
    window.__xianyu_voice_result__ = { error: "Cookie missing _m_h5_tk" };
    window.__xianyu_voice_done__ = true;
    return;
  }
  var md5Body = "%s";
  var md5 = new Function("s", md5Body);
  var appKey = "34839810";
  var t = String(Date.now());
  var sign = md5(token + "&" + t + "&" + appKey + "&" + dataStr);
  var params = new URLSearchParams({
    jsv:"2.7.2", appKey:appKey, t:t, sign:sign, v:"1.0", type:"originaljson",
    accountSite:"xianyu", dataType:"json", timeout:"20000",
    api:"mtop.taobao.heracles.inno.interactive.voice.change",
    sessionOption:"AutoLoginOnly", spm_cnt:"a21ybx.im.0.0"
  });
  var logId = Math.random().toString(36).slice(2, 10) + Date.now().toString(36).slice(-6);
  params.append("spm_pre", "a21ybx.item.sidebar.2." + logId);
  params.append("log_id", logId);
  var url = "https://h5api.m.goofish.com/h5/mtop.taobao.heracles.inno.interactive.voice.change/1.0/?" + params.toString();
  var hdr = {
    "Accept": "application/json",
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8,zh-TW;q=0.7,zh-HK;q=0.6",
    "Content-Type": "application/x-www-form-urlencoded",
    "Origin": "https://www.goofish.com",
    "Priority": "u=1, i",
    "Referer": "https://www.goofish.com/",
    "sec-ch-ua": "\\"Not(A:Brand\\";v=\\"8\\", \\"Chromium\\";v=\\"144\\", \\"Google Chrome\\";v=\\"144\\"",
    "sec-ch-ua-mobile": "?0",
    "sec-ch-ua-platform": "\\"Windows\\"",
    "sec-fetch-dest": "empty",
    "sec-fetch-mode": "cors",
    "sec-fetch-site": "same-site",
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/144.0.0.0 Safari/537.36"
  };
  try { console.warn("[语音转文字-JS] 步骤3: 直接发起 voice.change（无预热）"); } catch(e) {}
  fetch(url, { method: "POST", headers: hdr, body: "data=" + encodeURIComponent(dataStr), credentials: "include" })
  .then(function(r){ return r.json(); })
  .then(function(json){
    window.__xianyu_voice_result__ = json;
    window.__xianyu_voice_done__ = true;
    try { console.warn("[语音转文字-JS] 步骤4: fetch 完成 ret=" + (json && json.ret ? json.ret[0] : "")); } catch(e) {}
  })
  .catch(function(err){
    if (!window.__xianyu_voice_result__) window.__xianyu_voice_result__ = { error: String(err) };
    window.__xianyu_voice_done__ = true;
    try { console.warn("[语音转文字-JS] 步骤4失败: " + String(err)); } catch(e) {}
  });
})();
""" % (data_val_js, md5_body_js)


def get_js_fetch_user_page_head(user_id: str) -> str:
    """返回在 IM 页面内执行的 JS：同源调 mtop.idle.web.user.page.head 拉对方头像/昵称，结果写入 window.__xianyu_avatar_result__。"""
    data_val = json.dumps({"self": False, "userId": (user_id or "").strip()}, separators=(",", ":"))
    data_val_js = data_val.replace("\\", "\\\\").replace("'", "\\'").replace('"', '\\"')
    md5_body_js = _get_voice_md5_body_js()
    return r"""
(function(){
  window.__xianyu_avatar_result__ = null;
  var dataStr = "%s";
  function getToken() {
    var c = typeof document !== "undefined" ? document.cookie : "";
    var parts = c.split(";");
    for (var i = 0; i < parts.length; i++) {
      var p = parts[i].trim();
      if (p.indexOf("_m_h5_tk=") === 0) return p.slice("_m_h5_tk=".length).split("_")[0];
    }
    return "";
  }
  var token = getToken();
  if (!token) {
    window.__xianyu_avatar_result__ = { success: false, error: "Cookie missing _m_h5_tk", avatar_url: "", nickname: "", full_data: null };
    return;
  }
  var md5Body = "%s";
  var md5 = new Function("s", md5Body);
  var appKey = "34839810";
  var t = String(Date.now());
  var sign = md5(token + "&" + t + "&" + appKey + "&" + dataStr);
  var logId = (Date.now().toString(36) + Math.random().toString(36).replace(/\\./g, "").slice(2, 12)).slice(0, 16);
  var params = "jsv=2.7.2&appKey=" + appKey + "&t=" + t + "&sign=" + sign + "&v=1.0&type=originaljson&accountSite=xianyu&dataType=json&timeout=20000&api=mtop.idle.web.user.page.head&sessionOption=AutoLoginOnly&spm_cnt=a21ybx.personal.0.0&spm_pre=a21ybx.item.itemHeader.1." + logId + "&log_id=" + logId;
  var url = "https://h5api.m.goofish.com/h5/mtop.idle.web.user.page.head/1.0/?" + params;
  var ref = "https://www.goofish.com/personal?userId=" + encodeURIComponent("%s");
  var hdr = {
    "Accept": "application/json",
    "Content-Type": "application/x-www-form-urlencoded",
    "Origin": "https://www.goofish.com",
    "Referer": ref
  };
  fetch(url, { method: "POST", headers: hdr, body: "data=" + encodeURIComponent(dataStr), credentials: "include" })
  .then(function(r){ return r.json(); })
  .then(function(json){
    var ret = json && json.ret ? json.ret[0] : "";
    if (ret && String(ret).indexOf("SUCCESS") !== -1) {
      var data = json.data || {};
      var module = data.module || {};
      var base = module.base || {};
      var avatarObj = base.avatar || {};
      var avatarUrl = (avatarObj.avatar || "").trim();
      if (avatarUrl && avatarUrl.indexOf("http") !== 0) avatarUrl = (avatarUrl.indexOf("//") === 0 ? "https:" : "https://") + avatarUrl;
      var nickname = (base.displayName || "").trim();
      window.__xianyu_avatar_result__ = { success: true, avatar_url: avatarUrl, nickname: nickname, error: "", full_data: json };
    } else {
      window.__xianyu_avatar_result__ = { success: false, error: ret || "unknown", avatar_url: "", nickname: "", full_data: null };
    }
  })
  .catch(function(err){
    window.__xianyu_avatar_result__ = { success: false, error: String(err), avatar_url: "", nickname: "", full_data: null };
  });
})();
""" % (data_val_js, md5_body_js, (user_id or "").strip())


def get_js_intercept_user_page_head() -> str:
    """返回在个人页内尽早注入的 JS：拦截 fetch/XHR 对 mtop.idle.web.user.page.head 的响应，写入 window.__xianyu_avatar_result__（与主动请求格式一致）。"""
    return r"""
(function(){
  if (window.__xianyu_avatar_interceptor_installed__) return;
  window.__xianyu_avatar_interceptor_installed__ = true;
  var API = "mtop.idle.web.user.page.head";
  function setResultFromJson(json) {
    if (!json || !json.ret || !json.ret[0] || String(json.ret[0]).indexOf("SUCCESS") === -1) return;
    var data = json.data || {};
    var module = data.module || {};
    var base = module.base || {};
    var avatarObj = base.avatar || {};
    var avatarUrl = (avatarObj.avatar || "").trim();
    if (avatarUrl && avatarUrl.indexOf("http") !== 0) avatarUrl = (avatarUrl.indexOf("//") === 0 ? "https:" : "https://") + avatarUrl;
    var nickname = (base.displayName || "").trim();
    window.__xianyu_avatar_result__ = { success: true, avatar_url: avatarUrl, nickname: nickname, error: "", full_data: json };
  }
  var origFetch = window.fetch;
  window.fetch = function() {
    var url = (arguments[0] && typeof arguments[0] === "string") ? arguments[0] : (arguments[0] && arguments[0].url) ? arguments[0].url : "";
    return origFetch.apply(this, arguments).then(function(r) {
      if (r && r.url && r.url.indexOf(API) !== -1) {
        r.clone().json().then(setResultFromJson).catch(function(){});
      }
      return r;
    });
  };
  var OrigXHR = window.XMLHttpRequest;
  if (OrigXHR) {
    window.XMLHttpRequest = function() {
      var xhr = new OrigXHR();
      var origOpen = xhr.open;
      xhr.open = function(method, url) {
        xhr._xianyu_url = url;
        return origOpen.apply(this, arguments);
      };
      var origSend = xhr.send;
      xhr.send = function() {
        var onLoad = function() {
          if (xhr.readyState !== 4 || !xhr._xianyu_url || xhr._xianyu_url.indexOf(API) === -1) return;
          try { setResultFromJson(JSON.parse(xhr.responseText || "{}")); } catch(e) {}
        };
        if (xhr.addEventListener) xhr.addEventListener("load", onLoad); else xhr.onreadystatechange = function() { if (xhr.readyState === 4) onLoad(); };
        return origSend.apply(this, arguments);
      };
      return xhr;
    };
  }
})();
"""


async def do_voice_to_text_xianyu(message_id: str, session_id: str, cookie_str: str) -> Optional[str]:
    """
    调用闲鱼官方 mtop.taobao.heracles.inno.interactive.voice.change 接口，将语音消息转成文字。
    入参：messageId（优先 .PNM 格式）、sessionId（cid 去掉 @goofish）、sessionType 固定 "1"。
    返回转写文本；失败或异常返回 None。
    """
    from utils.xianyu_utils import generate_sign
    from loguru import logger
    import aiohttp

    message_id = (message_id or "").strip()
    session_id = (session_id or "").replace("@goofish", "").strip()
    if not message_id or not session_id:
        logger.debug("[闲鱼-语音转文字] 入参无效 message_id=%s session_id=%s", message_id or "(空)", session_id or "(空)")
        return None
    cookies = _trans_cookies_first(cookie_str)
    token = (cookies.get("_m_h5_tk") or "").split("_")[0]
    if not token:
        logger.debug("[闲鱼-语音转文字] Cookie 缺少 _m_h5_tk")
        return None
    cookie_to_send = "; ".join(f"{k}={v}" for k, v in cookies.items())
    payload = {"messageId": message_id, "sessionId": session_id, "sessionType": "1"}
    data_val = json.dumps(payload, separators=(",", ":"))
    t = str(int(time.time() * 1000))
    params = {
        "jsv": "2.7.2", "appKey": "34839810", "t": t,
        "sign": "", "v": "1.0", "type": "originaljson", "accountSite": "xianyu",
        "dataType": "json", "timeout": "20000", "api": "mtop.taobao.heracles.inno.interactive.voice.change",
        "sessionOption": "AutoLoginOnly", "spm_cnt": "a21ybx.im.0.0",
    }
    params["sign"] = generate_sign(t, token, data_val)
    headers = {
        "accept": "application/json", "content-type": "application/x-www-form-urlencoded",
        "origin": "https://www.goofish.com", "referer": "https://www.goofish.com/",
        "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/133.0.0.0 Safari/537.36",
        "cookie": cookie_to_send,
    }
    url = "https://h5api.m.goofish.com/h5/mtop.taobao.heracles.inno.interactive.voice.change/1.0/"
    logger.info("[闲鱼-语音转文字] 调用 API messageId=%s sessionId=%s" % (message_id, session_id))
    try:
        async with aiohttp.ClientSession() as session:
            async with session.post(url, params=params, data={"data": data_val}, headers=headers, timeout=aiohttp.ClientTimeout(total=15)) as r:
                status = r.status
                raw = await r.text()
        try:
            j = json.loads(raw) if raw else {}
        except Exception:
            j = {}
        ret = j.get("ret", [])
        ret_str = str(ret[0]) if ret else ""
        if not ret or "SUCCESS::调用成功" not in ret_str:
            raw_preview = (raw or "")[:400] if raw else "(空)"
            logger.warning("[闲鱼-语音转文字] API 返回失败 status=%s ret=%s raw=%s" % (status, ret_str, raw_preview))
            return None
        data = j.get("data", {}) or {}
        transcript = (
            data.get("voiceTranscript") or data.get("transcript") or data.get("text")
            or (data.get("result") if isinstance(data.get("result"), str) else None)
        )
        if isinstance(transcript, str) and transcript.strip():
            logger.info("[闲鱼-语音转文字] 成功 transcript=%s", transcript[:50] + ("..." if len(transcript) > 50 else ""))
            return transcript.strip()
        logger.warning("[闲鱼-语音转文字] API 成功但未解析到文本 data keys=%s data=%s", list(data.keys()), str(data)[:300])
        return None
    except Exception as e:
        logger.warning("[闲鱼-语音转文字] 请求异常: %s", e)
        return None


async def do_fetch_chat_sessions(
    cookie_str: str,
    session_types: str = None,
    fetch_num: int = 50,
    cursor: str = None,
    max_pages: int = 1,
) -> dict:
    """通过 mtop.taobao.idlemessage.pc.session.sync 获取聊天会话列表。
    支持分页：当 hasMore 且返回 nextCursor 时会自动请求下一页（最多 max_pages 页）。
    """
    from utils.xianyu_utils import generate_sign
    import aiohttp

    if session_types is None:
        session_types = CHAT_SESSION_FULL_TYPES
    cookies = _trans_cookies_first(cookie_str)
    token = (cookies.get("_m_h5_tk") or "").split("_")[0]
    if not token:
        return {"success": False, "error": "Cookie 缺少 _m_h5_tk，请先在网页区登录并获取 Cookie", "sessions": []}
    cookie_to_send = "; ".join(f"{k}={v}" for k, v in cookies.items())

    all_sessions = []
    next_cursor = cursor
    page = 0
    while page < max_pages:
        payload = {"sessionTypes": session_types, "fetchNum": fetch_num}
        if next_cursor:
            payload["cursor"] = next_cursor
        data_val = json.dumps(payload, separators=(",", ":"))
        t = str(int(time.time() * 1000))
        params = {
            "jsv": "2.7.2", "appKey": "34839810", "t": t,
            "sign": "", "v": "3.0", "type": "originaljson", "accountSite": "xianyu",
            "dataType": "json", "timeout": "20000", "api": "mtop.taobao.idlemessage.pc.session.sync",
            "sessionOption": "AutoLoginOnly", "spm_cnt": "a21ybx.im.0.0",
        }
        params["sign"] = generate_sign(t, token, data_val)
        headers = {
            "accept": "application/json", "content-type": "application/x-www-form-urlencoded",
            "origin": "https://www.goofish.com", "referer": "https://alimebot.goofish.com/",
            "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/133.0.0.0 Safari/537.36",
            "cookie": cookie_to_send,
        }
        url = "https://h5api.m.goofish.com/h5/mtop.taobao.idlemessage.pc.session.sync/3.0/"
        async with aiohttp.ClientSession() as session:
            async with session.post(url, params=params, data={"data": data_val}, headers=headers) as r:
                j = await r.json()
        ret = j.get("ret", [])
        if not ret or "SUCCESS::调用成功" not in str(ret[0]):
            return {"success": False, "error": ret[0] if ret else str(j), "sessions": all_sessions}

        data = j.get("data", {}) or {}
        raw_sessions = data.get("sessions") or []
        for item in raw_sessions:
            sess = item.get("session") or {}
            msg_block = item.get("message") or {}
            summary = (msg_block.get("summary") or {}) if isinstance(msg_block, dict) else {}
            user_info = sess.get("userInfo") or {}
            display_name = user_info.get("fishNick") or user_info.get("nick") or sess.get("ownerInfo", {}).get("fishNick") or "未知"
            summary_text = summary.get("summary") or ""
            ts = summary.get("ts") or 0
            unread = summary.get("unread") or 0
            sort_index = summary.get("sortIndex") or 0
            all_sessions.append({
                "sessionId": str(sess.get("sessionId", "")),
                "sessionType": sess.get("sessionType"),
                "displayName": display_name,
                "summary": summary_text,
                "timeStr": _format_chat_time(ts),
                "ts": ts,
                "sortIndex": sort_index,
                "unread": unread,
                "userInfo": user_info,
                "ownerInfo": sess.get("ownerInfo") or {},
            })
        has_more = data.get("hasMore", False)
        next_cursor = data.get("nextCursor") or data.get("cursor") or ""
        page += 1
        if not has_more or not next_cursor:
            break
    return {"success": True, "sessions": all_sessions, "hasMore": has_more, "nextCursor": next_cursor or None}


async def do_fetch_im_user_info(session_id: str, cookie_str: str, session_type: int = 1, is_owner: bool = False) -> dict:
    """通过 mtop.taobao.idlemessage.pc.user.query 获取会话对方用户信息（头像 logo、昵称 fishNick/nick）。
    session_id: 会话 id，即 cid（去掉 @goofish 后缀）。返回 {success, avatar_url, nickname, error}。"""
    from utils.xianyu_utils import generate_sign
    import aiohttp

    session_id = (session_id or "").replace("@goofish", "").strip()
    if not session_id:
        return {"success": False, "error": "session_id 为空", "avatar_url": "", "nickname": ""}
    cookies = _trans_cookies_first(cookie_str)
    token = (cookies.get("_m_h5_tk") or "").split("_")[0]
    if not token:
        return {"success": False, "error": "Cookie 缺少 _m_h5_tk", "avatar_url": "", "nickname": ""}
    cookie_to_send = "; ".join(f"{k}={v}" for k, v in cookies.items())
    payload = {"type": 0, "sessionType": session_type, "sessionId": session_id, "isOwner": is_owner}
    data_val = json.dumps(payload, separators=(",", ":"))
    t = str(int(time.time() * 1000))
    params = {
        "jsv": "2.7.2", "appKey": "34839810", "t": t,
        "sign": "", "v": "4.0", "type": "originaljson", "accountSite": "xianyu",
        "dataType": "json", "timeout": "20000", "api": "mtop.taobao.idlemessage.pc.user.query",
        "sessionOption": "AutoLoginOnly", "spm_cnt": "a21ybx.im.0.0",
    }
    params["sign"] = generate_sign(t, token, data_val)
    headers = {
        "accept": "application/json", "content-type": "application/x-www-form-urlencoded",
        "origin": "https://www.goofish.com", "referer": "https://www.goofish.com/",
        "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/133.0.0.0 Safari/537.36",
        "cookie": cookie_to_send,
    }
    url = "https://h5api.m.goofish.com/h5/mtop.taobao.idlemessage.pc.user.query/4.0/"
    try:
        async with aiohttp.ClientSession() as session:
            async with session.post(url, params=params, data={"data": data_val}, headers=headers) as r:
                j = await r.json()
        ret = j.get("ret", [])
        if not ret or "SUCCESS::调用成功" not in str(ret[0]):
            return {"success": False, "error": ret[0] if ret else str(j), "avatar_url": "", "nickname": ""}
        data = j.get("data", {}) or {}
        user_info = data.get("userInfo") or {}
        logo = (user_info.get("logo") or "").strip()
        if logo and not logo.startswith(("http://", "https://")):
            logo = "https:" + logo if logo.startswith("//") else ("https://" + logo)
        nickname = (user_info.get("fishNick") or user_info.get("nick") or "").strip()
        return {"success": True, "avatar_url": logo, "nickname": nickname, "error": ""}
    except Exception as e:
        return {"success": False, "error": str(e), "avatar_url": "", "nickname": ""}


async def do_fetch_item_detail(item_id: str, cookie_str: str) -> dict:
    """获取商品详情"""
    from utils.xianyu_utils import trans_cookies, generate_sign
    import aiohttp

    cookies = trans_cookies(cookie_str)
    token = cookies.get("_m_h5_tk", "").split("_")[0] if cookies.get("_m_h5_tk") else ""
    if not token:
        return {"success": False, "error": "Cookie 缺少 _m_h5_tk，请刷新页面后重新获取 Cookie", "item_id": item_id}

    params = {
        "jsv": "2.7.2", "appKey": "34839810", "t": str(int(time.time() * 1000)),
        "sign": "", "v": "1.0", "type": "originaljson", "accountSite": "xianyu",
        "dataType": "json", "timeout": "20000", "api": "mtop.taobao.idle.pc.detail",
        "sessionOption": "AutoLoginOnly", "spm_cnt": "a21ybx.item.0.0",
    }
    data_val = '{"itemId":"' + item_id + '"}'
    params["sign"] = generate_sign(params["t"], token, data_val)
    headers = {
        "accept": "application/json", "content-type": "application/x-www-form-urlencoded",
        "origin": "https://www.goofish.com", "referer": f"https://www.goofish.com/item?id={item_id}",
        "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/133.0.0.0 Safari/537.36",
        "cookie": cookie_str,
    }
    url = "https://h5api.m.goofish.com/h5/mtop.taobao.idle.pc.detail/1.0/"
    async with aiohttp.ClientSession() as session:
        async with session.post(url, params=params, data={"data": data_val}, headers=headers) as r:
            j = await r.json()
            ret = j.get("ret", [])
            if ret and "SUCCESS::调用成功" in str(ret[0]):
                data = j.get("data", {})
                item_do = data.get("itemDO", {})
                share = item_do.get("shareData", {}) or {}
                info = {}
                try:
                    if isinstance(share.get("shareInfoJsonString"), str):
                        info = json.loads(share["shareInfoJsonString"]) or {}
                except Exception:
                    pass
                main_params = (info.get("contentParams") or {}).get("mainParams") or {}
                header_params = (info.get("contentParams") or {}).get("headerParams") or {}
                return {
                    "success": True, "item_id": item_id,
                    "data": {
                        "itemId": item_do.get("itemId"),
                        "title": main_params.get("content") or item_do.get("title") or "",
                        "price": item_do.get("minPrice") or item_do.get("soldPrice") or "",
                        "maxPrice": item_do.get("maxPrice"),
                        "sellerNick": header_params.get("title") or "",
                        "browseCnt": item_do.get("browseCnt"), "soldCnt": item_do.get("soldCnt"),
                        "url": f"https://www.goofish.com/item?id={item_do.get('itemId')}",
                    }
                }
            return {"success": False, "error": ret[0] if ret else str(j), "item_id": item_id}


async def do_fetch_search_results(
    keyword: str,
    page: int,
    cookie_str: str,
    sort_field: str = "",
    sort_value: str = "",
    search_filter: str = "",
    extra_filter_value: str = "{}",
) -> dict:
    """通过 mtop.taobao.idlemtopsearch.pc.search 获取搜索商品列表（支持分页与条件筛选）。
    search_filter 为 propValueStr.searchFilter 字符串，如 publishDays:14;priceRange:10,30;quickFilter:filterFreePostage;"""
    from utils.xianyu_utils import trans_cookies, generate_sign
    import aiohttp

    cookies = trans_cookies(cookie_str)
    token = cookies.get("_m_h5_tk", "").split("_")[0] if cookies.get("_m_h5_tk") else ""
    if not token:
        return {"success": False, "error": "Cookie 缺少 _m_h5_tk", "items": [], "hasNextPage": False}

    use_filter = bool(sort_field or sort_value or (search_filter and search_filter.strip()) or (extra_filter_value and extra_filter_value.strip() not in ("", "{}")))
    prop_value_str = {"searchFilter": (search_filter or "").strip()} if (search_filter and search_filter.strip()) else {}
    payload = {
        "pageNumber": page,
        "keyword": keyword,
        "fromFilter": use_filter,
        "rowsPerPage": 30,
        "sortValue": (sort_value or "").strip(),
        "sortField": (sort_field or "").strip(),
        "customDistance": "",
        "gps": "",
        "propValueStr": prop_value_str,
        "customGps": "",
        "searchReqFromPage": "pcSearch",
        "extraFilterValue": (extra_filter_value or "{}").strip(),
        "userPositionJson": "{}",
    }
    data_val = json.dumps(payload, separators=(",", ":"), ensure_ascii=False)
    params = {
        "jsv": "2.7.2", "appKey": "34839810", "t": str(int(time.time() * 1000)),
        "sign": "", "v": "1.0", "type": "originaljson", "accountSite": "xianyu",
        "dataType": "json", "timeout": "20000", "api": "mtop.taobao.idlemtopsearch.pc.search",
        "sessionOption": "AutoLoginOnly", "spm_cnt": "a21ybx.search.0.0",
    }
    params["sign"] = generate_sign(params["t"], token, data_val)
    headers = {
        "accept": "application/json", "content-type": "application/x-www-form-urlencoded",
        "origin": "https://www.goofish.com", "referer": "https://www.goofish.com/search",
        "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/133.0.0.0 Safari/537.36",
        "cookie": cookie_str,
    }
    url = "https://h5api.m.goofish.com/h5/mtop.taobao.idlemtopsearch.pc.search/1.0/"
    async with aiohttp.ClientSession() as session:
        async with session.post(url, params=params, data={"data": data_val}, headers=headers) as r:
            j = await r.json()
            ret = j.get("ret", [])
            if not ret or "SUCCESS::调用成功" not in str(ret[0]):
                return {"success": False, "error": ret[0] if ret else str(j), "items": [], "hasNextPage": False}
            data = j.get("data", {})
            result_list = data.get("resultList", [])
            result_info = data.get("resultInfo", {}) or {}
            srf = result_info.get("searchResControlFields", {}) or {}
            has_next = result_info.get("hasNextPage", False) or srf.get("nextPage", False)
            num_found = srf.get("numFound", 0)
            items = []
            for entry in result_list:
                if not isinstance(entry, dict):
                    continue
                d = entry.get("data", {})
                if not isinstance(d, dict):
                    continue
                item_obj = d.get("item") or {}
                main_obj = item_obj.get("main") or {}
                ex_content = main_obj.get("exContent") or d.get("exContent") or {}
                detail_params = ex_content.get("detailParams") or {}
                click_args = (main_obj.get("clickParam") or {}).get("args") or {}
                item_id = (main_obj.get("id") or click_args.get("id") or ex_content.get("itemId") or
                           detail_params.get("itemId") or click_args.get("item_id") or "")
                title = detail_params.get("title") or ""
                price = str(main_obj.get("price", "") or click_args.get("price", "") or
                            detail_params.get("soldPrice", "") or "")
                if item_id:
                    items.append({"itemId": str(item_id), "title": title or "", "price": price})
            return {"success": True, "items": items, "hasNextPage": has_next, "numFound": num_found}


async def do_fetch_division_all(division_id: int, cookie_str: str) -> dict:
    """通过 mtop.taobao.idle.division.all.get 获取区域列表。division_id=1 为顶层(全国+省份+珠三角等)。返回 data.divisionArea、data.extraArea。"""
    from utils.xianyu_utils import trans_cookies, generate_sign
    import aiohttp

    cookies = trans_cookies(cookie_str)
    token = cookies.get("_m_h5_tk", "").split("_")[0] if cookies.get("_m_h5_tk") else ""
    if not token:
        return {"success": False, "error": "Cookie 缺少 _m_h5_tk", "divisionArea": [], "extraArea": []}

    payload = {"divisionId": division_id}
    data_val = json.dumps(payload, separators=(",", ":"))
    params = {
        "jsv": "2.7.2", "appKey": "34839810", "t": str(int(time.time() * 1000)),
        "sign": "", "v": "3.0", "type": "originaljson", "accountSite": "xianyu",
        "dataType": "json", "timeout": "20000", "api": "mtop.taobao.idle.division.all.get",
        "sessionOption": "AutoLoginOnly", "spm_cnt": "a21ybx.search.0.0",
    }
    params["sign"] = generate_sign(params["t"], token, data_val)
    headers = {
        "accept": "application/json", "content-type": "application/x-www-form-urlencoded",
        "origin": "https://www.goofish.com", "referer": "https://www.goofish.com/",
        "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/133.0.0.0 Safari/537.36",
        "cookie": cookie_str,
    }
    url = "https://h5api.m.goofish.com/h5/mtop.taobao.idle.division.all.get/3.0/"
    async with aiohttp.ClientSession() as session:
        async with session.post(url, params=params, data={"data": data_val}, headers=headers) as r:
            j = await r.json()
            ret = j.get("ret", [])
            if not ret or "SUCCESS::调用成功" not in str(ret[0]):
                return {"success": False, "error": ret[0] if ret else str(j), "divisionArea": [], "extraArea": []}
            data = j.get("data", {}) or {}
            return {
                "success": True,
                "divisionArea": data.get("divisionArea") or [],
                "extraArea": data.get("extraArea") or [],
            }


async def do_fetch_user_page_head(user_id: str, cookie_str: str) -> dict:
    """通过 mtop.idle.web.user.page.head 获取店铺头信息（含总商品数、头像、昵称）。
    返回 success, total_count, avatar_url, nickname, error。"""
    from utils.xianyu_utils import trans_cookies, generate_sign
    import aiohttp

    cookies = trans_cookies(cookie_str)
    token = cookies.get("_m_h5_tk", "").split("_")[0] if cookies.get("_m_h5_tk") else ""
    if not token:
        return {"success": False, "error": "Cookie 缺少 _m_h5_tk", "total_count": 0, "avatar_url": "", "nickname": ""}

    data_val = json.dumps({"self": False, "userId": user_id}, separators=(",", ":"))
    params = {
        "jsv": "2.7.2", "appKey": "34839810", "t": str(int(time.time() * 1000)),
        "sign": "", "v": "1.0", "type": "originaljson", "accountSite": "xianyu",
        "dataType": "json", "timeout": "20000", "api": "mtop.idle.web.user.page.head",
        "sessionOption": "AutoLoginOnly", "spm_cnt": "a21ybx.personal.0.0",
    }
    params["sign"] = generate_sign(params["t"], token, data_val)
    headers = {
        "accept": "application/json", "content-type": "application/x-www-form-urlencoded",
        "origin": "https://www.goofish.com", "referer": f"https://www.goofish.com/personal?userId={user_id}",
        "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/133.0.0.0 Safari/537.36",
        "cookie": cookie_str,
    }
    url = "https://h5api.m.goofish.com/h5/mtop.idle.web.user.page.head/1.0/"
    async with aiohttp.ClientSession() as session:
        async with session.post(url, params=params, data={"data": data_val}, headers=headers) as r:
            j = await r.json()
            ret = j.get("ret", [])
            if ret and "SUCCESS::调用成功" in str(ret[0]):
                data = j.get("data", {})
                module = data.get("module", {}) or {}
                base = module.get("base", {}) or {}
                tabs = module.get("tabs", {}) or {}
                item_tab = tabs.get("item", {}) if isinstance(tabs, dict) else {}
                total = item_tab.get("number", 0) if isinstance(item_tab, dict) else 0
                if isinstance(total, str):
                    total = int(total) if total.isdigit() else 0
                avatar_obj = base.get("avatar") or {}
                avatar_url = (avatar_obj.get("avatar") if isinstance(avatar_obj, dict) else "") or ""
                if avatar_url and not avatar_url.startswith(("http://", "https://")):
                    avatar_url = "https:" + avatar_url if avatar_url.startswith("//") else ("https://" + avatar_url)
                nickname = (base.get("displayName") or "").strip()
                return {"success": True, "total_count": total, "avatar_url": (avatar_url or "").strip(), "nickname": nickname}
            return {"success": False, "error": ret[0] if ret else str(j), "total_count": 0, "avatar_url": "", "nickname": ""}


async def do_fetch_shop_item_list(user_id: str, cookie_str: str, page: int = 1, page_size: int = 20, log_callback=None, max_count: int = 0) -> dict:
    """通过 mtop.idle.web.xyh.item.list 获取店铺商品列表；优先「在售」分组，不含已售出商品。
    log_callback(msg) 可选；max_count>0 时达到该数量即停止并返回，供后续发布。"""
    from utils.xianyu_utils import trans_cookies, generate_sign
    import aiohttp
    from aiohttp import ClientTimeout

    def _log(msg):
        (log_callback or print)(msg)

    cookies = trans_cookies(cookie_str)
    token = cookies.get("_m_h5_tk", "").split("_")[0] if cookies.get("_m_h5_tk") else ""
    if not token:
        return {"success": False, "error": "Cookie 缺少 _m_h5_tk", "user_id": user_id}

    _log("[店铺列表] 开始请求 API（首轮 needGroupInfo=True）…")

    base_params = {
        "jsv": "2.7.2", "appKey": "34839810", "t": str(int(time.time() * 1000)),
        "sign": "", "v": "1.0", "type": "originaljson", "accountSite": "xianyu",
        "dataType": "json", "timeout": "20000", "api": "mtop.idle.web.xyh.item.list",
        "sessionOption": "AutoLoginOnly", "spm_cnt": "a21ybx.personal.0.0",
    }
    headers = {
        "accept": "application/json", "content-type": "application/x-www-form-urlencoded",
        "origin": "https://www.goofish.com", "referer": f"https://www.goofish.com/personal?userId={user_id}",
        "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/133.0.0.0 Safari/537.36",
        "cookie": cookie_str,
    }
    url = "https://h5api.m.goofish.com/h5/mtop.idle.web.xyh.item.list/1.0/"
    timeout = ClientTimeout(total=60, connect=15)  # 总超时 60 秒，连接 15 秒，避免挂起无反应

    all_items = []
    seen_ids = set()
    page_num = 1
    need_group_info = True
    group_id = None
    group_name = "综合"
    debug_dumped = False  # 临时：只写一次调试文件
    last_total_count = None  # 最后一页 API 返回的 totalCount，用于判断是否被分页截断

    async with aiohttp.ClientSession(timeout=timeout) as session:
        while True:
            if need_group_info:
                payload = {
                    "needGroupInfo": True,
                    "pageNumber": page_num,
                    "userId": user_id,
                    "pageSize": page_size,
                }
            else:
                # 与浏览器一致：仅传 needGroupInfo/pageNumber/userId/pageSize/groupName/groupId/defaultGroup，不传 nextPageModel/nextPageNum，按 pageNumber 顺序 1,2,3... 翻页
                _log(f"[店铺列表] 分页请求 第 {page_num} 页 pageNumber={page_num} groupId={group_id}")
                payload = {
                    "needGroupInfo": False,
                    "pageNumber": page_num,
                    "userId": user_id,
                    "pageSize": page_size,
                    "groupName": group_name,
                    "groupId": group_id,
                    "defaultGroup": True,
                }
            data_val = json.dumps(payload, separators=(",", ":"))
            base_params["t"] = str(int(time.time() * 1000))
            base_params["sign"] = generate_sign(base_params["t"], token, data_val)

            async with session.post(url, params=base_params.copy(), data={"data": data_val}, headers=headers) as r:
                j = await r.json()
                ret = j.get("ret", [])
                if not ret or "SUCCESS::调用成功" not in str(ret[0]):
                    if page_num == 1:
                        return {"success": False, "error": ret[0] if ret else str(j), "user_id": user_id}
                    break

                data = j.get("data", {})
                if need_group_info:
                    _log("[店铺列表] 首轮响应 data 键: " + str(list(data.keys())))
                    # 首轮仅拿「在售」分组 id，不收集本页商品（本页多为默认/全部，含已售出）
                    gid, gname = extract_group_from_response(data, debug_log=_log)
                    if gid is not None:
                        group_id = gid
                        group_name = gname
                        need_group_info = False
                        page_num = 1  # 下一轮从第 1 页用「在售」再拉，之后按 2,3,4... 顺序翻页
                        _log(f"[店铺列表] 将用「在售」分组拉取: groupName={group_name!r} groupId={group_id}")
                        await asyncio.sleep(0.2)
                        continue
                    # 未找到在售分组，退化为使用首页数据（避免 0 条）
                    _log("[店铺列表] 未解析到分组，退化为首页数据（可能含已售出）")
                    need_group_info = False
                    group_name = "全部"
                    card_list = data.get("cardList", [])
                    for it in parse_card_list_to_items(card_list):
                        iid = it.get("itemId", "")
                        if iid and iid not in seen_ids:
                            seen_ids.add(iid)
                            all_items.append(it)
                    break
                # 仅收集「在售」分组下的页
                card_list = data.get("cardList", [])
                if not debug_dumped and card_list:
                    try:
                        debug_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "shop_list_api_debug.json")
                        with open(debug_path, "w", encoding="utf-8") as f:
                            json.dump({
                                "data_top_level_keys": list(data.keys()),
                                "first_card_full": card_list[0],
                                "card_list_length": len(card_list),
                            }, f, ensure_ascii=False, indent=2)
                        _log(f"[店铺列表] 已写入调试文件: {debug_path}，可查看接口返回的完整字段")
                    except Exception as e:
                        _log(f"[店铺列表] 写入调试文件失败: {e}")
                    debug_dumped = True
                items = parse_card_list_to_items(card_list)
                for it in items:
                    iid = it.get("itemId", "")
                    if iid and iid not in seen_ids:
                        seen_ids.add(iid)
                        all_items.append(it)
                    if max_count > 0 and len(all_items) >= max_count:
                        break
                if max_count > 0 and len(all_items) >= max_count:
                    all_items = all_items[:max_count]
                    _log(f"[店铺列表] 已达设置数量 {max_count}，停止拉取，等待发布")
                    break

                next_page = data.get("nextPage", False)
                total_from_api = data.get("totalCount")
                if total_from_api is not None:
                    try:
                        last_total_count = int(total_from_api)
                    except (TypeError, ValueError):
                        last_total_count = None
                if total_from_api is not None:
                    _log(f"[店铺列表] 第 {page_num} 页 本页 {len(items)} 条 累计 {len(all_items)} 条（API totalCount={total_from_api}） nextPage={next_page}")
                else:
                    _log(f"[店铺列表] 第 {page_num} 页 本页 {len(items)} 条 累计 {len(all_items)} 条 nextPage={next_page}")

                if not next_page:
                    if last_total_count is not None and last_total_count > len(all_items):
                        _log(f"[店铺列表] 共拉取 {len(all_items)} 条；API 显示 totalCount={last_total_count}，可能为接口分页上限，超出部分仍在闲鱼、仅未拉取到本地。")
                    break
                if group_id is None:
                    break
                # 每累计 500 个商品暂停 30 秒再继续，降低限流风险
                n = len(all_items)
                if n >= 500 and n % 500 == 0:
                    _log(f"[店铺列表] 已获取 {n} 个，暂停 30 秒后继续…")
                    await asyncio.sleep(30)
                # 与浏览器一致：按顺序请求下一页 pageNumber=2,3,4,...
                page_num += 1
                await asyncio.sleep(0.2)

    return {
        "success": True,
        "items": all_items,
        "user_id": user_id,
        "group_used": group_name,
        "total_count_from_api": last_total_count,  # 最后一页 API 的 totalCount，若大于 len(items) 表示被截断
    }


async def do_fetch_order_detail(order_id: str, cookie_str: str) -> dict:
    """通过 mtop.idle.web.trade.order.detail 获取订单详情"""
    from utils.xianyu_utils import trans_cookies, generate_sign
    import aiohttp

    cookies = trans_cookies(cookie_str)
    token = cookies.get("_m_h5_tk", "").split("_")[0] if cookies.get("_m_h5_tk") else ""
    if not token:
        return {"success": False, "error": "Cookie 缺少 _m_h5_tk，请刷新页面后重新获取 Cookie", "order_id": order_id}

    data_val = '{"tid":"' + order_id + '"}'
    params = {
        "jsv": "2.7.2", "appKey": "34839810", "t": str(int(time.time() * 1000)),
        "sign": "", "v": "1.0", "type": "originaljson", "accountSite": "xianyu",
        "dataType": "json", "timeout": "20000", "api": "mtop.idle.web.trade.order.detail",
        "sessionOption": "AutoLoginOnly", "spm_cnt": "a21ybx.order-detail.0.0",
    }
    params["sign"] = generate_sign(params["t"], token, data_val)
    headers = {
        "accept": "application/json", "content-type": "application/x-www-form-urlencoded",
        "origin": "https://www.goofish.com", "referer": "https://www.goofish.com/order-detail?orderId=" + order_id + "&role=seller",
        "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/133.0.0.0 Safari/537.36",
        "cookie": cookie_str,
    }
    url = "https://h5api.m.goofish.com/h5/mtop.idle.web.trade.order.detail/1.0/"
    async with aiohttp.ClientSession() as session:
        async with session.post(url, params=params, data={"data": data_val}, headers=headers) as r:
            j = await r.json()
            ret = j.get("ret", [])
            if ret and "SUCCESS::调用成功" in str(ret[0]):
                out = _parse_order_detail_data(j.get("data", {}), order_id)
                return {"success": True, "data": out, "order_id": order_id}
            return {"success": False, "error": ret[0] if ret else str(j), "order_id": order_id}


async def do_confirm_ship(order_id: str, cookie_str: str) -> dict:
    """确认发货"""
    from utils.xianyu_utils import trans_cookies, generate_sign
    import aiohttp

    cookies = trans_cookies(cookie_str)
    if "unb" not in cookies:
        return {"success": False, "error": "Cookie 缺少 unb 字段", "order_id": order_id}
    token = cookies.get("_m_h5_tk", "").split("_")[0] if cookies.get("_m_h5_tk") else ""
    if not token:
        return {"success": False, "error": "Cookie 缺少 _m_h5_tk", "order_id": order_id}

    params = {
        "jsv": "2.7.2", "appKey": "34839810", "t": str(int(time.time() * 1000)),
        "sign": "", "v": "1.0", "type": "originaljson", "accountSite": "xianyu",
        "dataType": "json", "timeout": "20000", "api": "mtop.taobao.idle.logistic.consign.dummy",
        "sessionOption": "AutoLoginOnly",
    }
    data_val = '{"orderId":"' + order_id + '", "tradeText":"","picList":[],"newUnconsign":true}'
    params["sign"] = generate_sign(params["t"], token, data_val)
    headers = {
        "accept": "application/json", "content-type": "application/x-www-form-urlencoded",
        "origin": "https://www.goofish.com", "referer": "https://www.goofish.com/",
        "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/133.0.0.0 Safari/537.36",
        "cookie": cookie_str,
    }
    url = "https://h5api.m.goofish.com/h5/mtop.taobao.idle.logistic.consign.dummy/1.0/"
    async with aiohttp.ClientSession() as session:
        async with session.post(url, params=params, data={"data": data_val}, headers=headers) as r:
            j = await r.json()
            ret = j.get("ret", [])
            if ret and "SUCCESS::调用成功" in str(ret[0]):
                return {"success": True, "order_id": order_id}
            return {"success": False, "error": ret[0] if ret else str(j), "order_id": order_id}


def build_buy_order_mtop_request(cookie_dict: dict, page_no: int = 1):
    """
    构建「我买到」mtop API 的 URL 与 POST body（mtop.idle.web.trade.bought.list），
    供页面内 fetch(credentials:'include') 使用，无需 alimebot。
    返回 (url, body_str)，body_str 为 application/x-www-form-urlencoded。
    """
    from urllib.parse import urlencode, quote
    from utils.xianyu_utils import generate_sign

    if not cookie_dict:
        return None, None
    token = (cookie_dict.get("_m_h5_tk") or "").split("_")[0]
    if not token:
        return None, None
    data_obj = {"pageNumber": page_no, "orderStatus": "ALL"}
    data_str = json.dumps(data_obj, separators=(",", ":"))
    t = str(int(time.time() * 1000))
    sign = generate_sign(t, token, data_str)
    params = {
        "jsv": "2.7.2",
        "appKey": "34839810",
        "t": t,
        "sign": sign,
        "v": "1.0",
        "type": "json",
        "accountSite": "xianyu",
        "dataType": "json",
        "timeout": "20000",
        "api": "mtop.idle.web.trade.bought.list",
        "valueType": "string",
        "sessionOption": "AutoLoginOnly",
        "spm_cnt": "a21ybx.bought.0.0",
    }
    url = "https://h5api.m.goofish.com/h5/mtop.idle.web.trade.bought.list/1.0/?" + urlencode(params)
    body_str = "data=" + quote(data_str, safe="")
    return url, body_str


def _parse_full_address_to_region(full_address: str) -> dict:
    """将完整地址字符串解析为 province/city/area/town/addressDetail，便于 v2 修改地址 API。"""
    s = (full_address or "").strip()
    province = city = area = town = address_detail = ""
    if not s:
        return {"province": province, "city": city, "area": area, "town": town, "addressDetail": ""}
    import re
    # 匹配 省/市/区|县/街道|乡|镇，剩余为详细地址（区县均解析到 area）
    m = re.match(r"^(.+?省)?(.+?市)?(.+?[区县])?(.+?(?:街道|乡|镇))?(.*)$", s)
    if m:
        province = (m.group(1) or "").strip()
        city = (m.group(2) or "").strip()
        area = (m.group(3) or "").strip()
        town = (m.group(4) or "").strip()
        address_detail = (m.group(5) or "").strip()
    else:
        address_detail = s
    return {"province": province, "city": city, "area": area, "town": town, "addressDetail": address_detail or s}


def build_address_list_request(cookie_dict: dict) -> str:
    """构建收货地址列表 API（mtop.alibaba.mbis.address.list.withconfig）GET jsonp URL，供弹窗内 fetch 取 deliverId。"""
    from urllib.parse import urlencode, quote
    from utils.xianyu_utils import generate_sign
    if not cookie_dict:
        return ""
    token = (cookie_dict.get("_m_h5_tk") or "").split("_")[0]
    if not token:
        return ""
    track_id = str(int(time.time() * 1000)) + str(int(time.time() * 1000) % 1000)
    data_obj = {
        "addressListReq": '{"bizCode":"","bizEntrance":"idle_fish","platform":"APP"}',
        "monitor": {"bizId": "", "pathname": "/app/vip/receiver-address/pages/site-list", "bizIdentity": "", "bizScene": "", "platform": "Android", "app": "", "pageVersion": "1.5.11"},
        "platform": "APP",
        "bizCode": "",
        "bizEntrance": "idle_fish",
        "trackId": track_id,
    }
    data_str = json.dumps(data_obj, separators=(",", ":"), ensure_ascii=False)
    t = str(int(time.time() * 1000))
    sign = generate_sign(t, token, data_str, app_key=_H5_APP_KEY)
    params = {
        "jsv": "2.6.1", "appKey": _H5_APP_KEY, "t": t, "sign": sign,
        "api": "mtop.alibaba.mbis.address.list.withconfig", "v": "1.0",
        "ecode": "1", "needLogin": "true", "timeout": "8000",
        "preventFallback": "true", "type": "jsonp", "dataType": "jsonp", "callback": "mtopjsonp1",
        "data": data_str,
    }
    return "https://h5api.m.goofish.com/h5/mtop.alibaba.mbis.address.list.withconfig/1.0/?" + urlencode(params, quote_via=quote)


def parse_address_list_response(text: str) -> dict:
    """解析地址列表 JSONP 响应，返回第一个地址的 {deliverId, divisionCode, townDivisionCode, province, city, area}。"""
    try:
        import re
        raw = (text or "").strip()
        if "mtopjsonp" in raw:
            raw = re.sub(r"mtopjsonp\d*\s*\(\s*", "", raw).rstrip(")")
        j = json.loads(raw)
        rv = j.get("data", {}).get("returnValue")
        if isinstance(rv, str):
            rv = json.loads(rv)
        addr_list = (rv or {}).get("addressList") or []
        if not addr_list:
            return {}
        first = addr_list[0] if isinstance(addr_list[0], dict) else {}
        return {
            "deliverId": str(first.get("deliverId") or ""),
            "divisionCode": str(first.get("divisionCode") or first.get("townDivisionCode") or "330702002"),
            "townDivisionCode": str(first.get("townDivisionCode") or first.get("divisionCode") or "330702002"),
            "province": (first.get("province") or "").strip(),
            "city": (first.get("city") or "").strip(),
            "area": (first.get("area") or "").strip(),
        }
    except Exception:
        return {}


# ---------- 下单页价格汇总（先拉再组单）：mtop.gaia.nodejs.gaia.idle.data.gw.v2.index.get ----------
# 创建订单前应先用此接口拉取「下单页」数据，得到商品价、运费、合计及 meanTime 等，再组单。
_CREATE_ORDER_PIURL_BASE = "https://h5.m.goofish.com/wow/moyu/moyu-project/xy-site/pages/create-order"


def build_gaia_order_price_request(cookie_dict: dict, item_id: str, deliver_id: str) -> tuple:
    """
    构建「下单页价格」gaia 接口请求，piUrl 为下单页（带 itemId + deliverId），返回该页数据含价格汇总。
    返回 (url, body_str)，供页面内 fetch POST。
    """
    from urllib.parse import urlencode, quote
    from utils.xianyu_utils import generate_sign
    if not cookie_dict or not item_id or not deliver_id:
        return (None, None)
    token = (cookie_dict.get("_m_h5_tk") or "").split("_")[0]
    if not token:
        return (None, None)
    pi_url = _CREATE_ORDER_PIURL_BASE + "?itemId=" + str(item_id).strip() + "&deliverId=" + str(deliver_id).strip()
    data_val = json.dumps({"piUrl": pi_url}, separators=(",", ":"), ensure_ascii=False)
    t = str(int(time.time() * 1000))
    sign = generate_sign(t, token, data_val, app_key="34839810")
    params = {
        "jsv": "2.7.2", "appKey": "34839810", "t": t, "sign": sign,
        "v": "1.0", "type": "originaljson", "accountSite": "xianyu",
        "dataType": "json", "timeout": "20000",
        "api": "mtop.gaia.nodejs.gaia.idle.data.gw.v2.index.get",
        "sessionOption": "AutoLoginOnly",
        "spm_cnt": "a21ybx.create-order.0.0", "spm_pre": "a21ybx.item.buy.1",
        "log_id": "createOrder",
    }
    url = "https://h5api.m.goofish.com/h5/mtop.gaia.nodejs.gaia.idle.data.gw.v2.index.get/1.0/?" + urlencode(params, quote_via=quote)
    body_str = "data=" + quote(data_val, safe="")
    return (url, body_str)


def _extract_prices_from_obj(obj, out: dict):
    """从任意嵌套 dict/list 中递归提取 unitPrice/totalPrice/price/postFee/meanTimeItemId/meanTimeSkuId 到 out。"""
    if not obj:
        return
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k in ("unitPrice", "totalPrice", "price", "postFee", "freight", "transportFee"):
                if v is not None and str(v).strip() and out.get(k) is None:
                    out[k] = str(v).strip()
            if k in ("meanTimeItemId", "meanTimeSkuId") and v is not None and str(v).strip():
                out[k] = str(v).strip()
            _extract_prices_from_obj(v, out)
    elif isinstance(obj, list):
        for x in obj:
            _extract_prices_from_obj(x, out)


def parse_gaia_order_price_response(text: str) -> dict:
    """
    解析 mtop.gaia.nodejs.gaia.idle.data.gw.v2.index.get 响应，提取下单页价格汇总。
    返回 {success, unitPrice, totalPrice, postFee, meanTimeItemId, meanTimeSkuId, error}。
    """
    try:
        j = json.loads((text or "").strip())
        ret = j.get("ret", [])
        if not ret or "SUCCESS" not in str(ret[0]):
            return {"success": False, "unitPrice": "", "totalPrice": "", "postFee": "0", "meanTimeItemId": "", "meanTimeSkuId": "", "error": ret[0] if ret else str(j)}
        out = {}
        _extract_prices_from_obj(j, out)
        unit = (out.get("unitPrice") or out.get("price") or "").strip() or "0"
        total = (out.get("totalPrice") or "").strip()
        if not total and unit:
            total = unit
        post_fee = (out.get("postFee") or out.get("freight") or out.get("transportFee") or "0").strip() or "0"
        mean_item = (out.get("meanTimeItemId") or "").strip()
        mean_sku = (out.get("meanTimeSkuId") or "").strip()
        return {
            "success": True,
            "unitPrice": unit,
            "totalPrice": total or unit,
            "postFee": post_fee,
            "meanTimeItemId": mean_item,
            "meanTimeSkuId": mean_sku,
            "error": "",
        }
    except Exception as e:
        return {"success": False, "unitPrice": "", "totalPrice": "", "postFee": "0", "meanTimeItemId": "", "meanTimeSkuId": "", "error": str(e)}


# ---------- 上家商品详情（取当前价格）：mtop.taobao.idle.pc.detail ----------
def build_item_detail_request(cookie_dict: dict, item_id: str) -> tuple:
    """
    构建商品详情 API 的 URL 与 POST body，供页面内 fetch 取当前价格。
    返回 (url, body_str)，body_str 为 application/x-www-form-urlencoded 的 data=xxx。
    """
    from urllib.parse import urlencode, quote
    from utils.xianyu_utils import generate_sign
    if not cookie_dict or not item_id:
        return (None, None)
    token = (cookie_dict.get("_m_h5_tk") or "").split("_")[0]
    if not token:
        return (None, None)
    data_val = '{"itemId":"' + str(item_id).strip() + '"}'
    t = str(int(time.time() * 1000))
    sign = generate_sign(t, token, data_val, app_key="34839810")
    params = {
        "jsv": "2.7.2", "appKey": "34839810", "t": t, "sign": sign,
        "v": "1.0", "type": "originaljson", "accountSite": "xianyu",
        "dataType": "json", "timeout": "20000", "api": "mtop.taobao.idle.pc.detail",
        "sessionOption": "AutoLoginOnly", "spm_cnt": "a21ybx.item.0.0",
    }
    url = "https://h5api.m.goofish.com/h5/mtop.taobao.idle.pc.detail/1.0/?" + urlencode(params, quote_via=quote)
    body_str = "data=" + quote(data_val, safe="")
    return (url, body_str)


def parse_item_detail_response(text: str) -> dict:
    """解析 mtop.taobao.idle.pc.detail 响应，提取价格、运费及 meanTimeItemId/meanTimeSkuId（下单必填）。"""
    try:
        j = json.loads((text or "").strip())
        ret = j.get("ret", [])
        if not ret or "SUCCESS::调用成功" not in str(ret[0]):
            return {"success": False, "price": "", "postFee": "0", "meanTimeItemId": "", "meanTimeSkuId": "", "error": ret[0] if ret else str(j)}
        data = j.get("data", {})
        item_do = data.get("itemDO") or {}
        price = str(item_do.get("minPrice") or item_do.get("soldPrice") or "").strip()
        post_fee = str(item_do.get("postFee") or item_do.get("transportFee") or item_do.get("deliverFee") or "0").strip()
        if not price:
            share = item_do.get("shareData") or {}
            try:
                info = json.loads(share.get("shareInfoJsonString") or "{}") or {}
                main = (info.get("contentParams") or {}).get("mainParams") or {}
                price = str(main.get("price") or main.get("soldPrice") or "").strip()
                if not post_fee or post_fee == "0":
                    post_fee = str(main.get("postFee") or main.get("transportFee") or "0").strip()
            except Exception:
                pass
        out_mean = {}
        _extract_prices_from_obj(j, out_mean)
        mean_item = (out_mean.get("meanTimeItemId") or "").strip()
        mean_sku = (out_mean.get("meanTimeSkuId") or "").strip()
        return {"success": True, "price": price or "0", "postFee": post_fee or "0", "meanTimeItemId": mean_item, "meanTimeSkuId": mean_sku, "error": ""}
    except Exception as e:
        return {"success": False, "price": "", "postFee": "0", "meanTimeItemId": "", "meanTimeSkuId": "", "error": str(e)}


# ---------- 下单页渲染（先调再 create）：mtop.taobao.idle.trade.order.render ----------
def build_order_render_request(cookie_dict: dict, item_id: str) -> tuple:
    """
    构建「下单页渲染」mtop.taobao.idle.trade.order.render 请求，入参仅 itemId，返回价格+meanTimeItemId+deliverId 等。
    返回 (url, body_str)，供页面内 fetch POST。
    """
    from urllib.parse import urlencode, quote
    from utils.xianyu_utils import generate_sign
    if not cookie_dict or not item_id:
        return (None, None)
    token = (cookie_dict.get("_m_h5_tk") or "").split("_")[0]
    if not token:
        return (None, None)
    data_val = json.dumps({"itemId": str(item_id).strip()}, separators=(",", ":"), ensure_ascii=False)
    t = str(int(time.time() * 1000))
    sign = generate_sign(t, token, data_val, app_key="34839810")
    params = {
        "jsv": "2.7.2", "appKey": "34839810", "t": t, "sign": sign,
        "v": "7.0", "type": "json", "accountSite": "xianyu", "dataType": "json",
        "timeout": "20000", "api": "mtop.taobao.idle.trade.order.render",
        "valueType": "string", "sessionOption": "AutoLoginOnly",
        "spm_cnt": "a21ybx.create-order.0.0", "spm_pre": "a21ybx.item.buy.1",
        "log_id": "createOrder",
    }
    url = "https://h5api.m.goofish.com/h5/mtop.taobao.idle.trade.order.render/7.0/?" + urlencode(params, quote_via=quote)
    body_str = "data=" + quote(data_val, safe="")
    return (url, body_str)


def parse_order_render_response(text: str) -> dict:
    """
    解析 mtop.taobao.idle.trade.order.render 响应。
    返回 {success, itemBuyInfo, error}，itemBuyInfo 为 data.commonData.itemBuyInfo（列表），可直接用于 order.create 的 params。
    """
    try:
        j = json.loads((text or "").strip())
        ret = j.get("ret", [])
        if not ret or "SUCCESS" not in str(ret[0]):
            return {"success": False, "itemBuyInfo": [], "error": ret[0] if ret else str(j)}
        data = j.get("data", {})
        common = data.get("commonData", {})
        item_buy_info = common.get("itemBuyInfo") or []
        if not item_buy_info or not isinstance(item_buy_info, list):
            return {"success": False, "itemBuyInfo": [], "error": "无 itemBuyInfo"}
        return {"success": True, "itemBuyInfo": item_buy_info, "error": ""}
    except Exception as e:
        return {"success": False, "itemBuyInfo": [], "error": str(e)}


def build_create_order_request_from_render(
    cookie_dict: dict,
    render_item: dict,
    deliver_id_override: str = None,
) -> tuple:
    """
    用 order.render 返回的 itemBuyInfo 单项直接组 order.create 请求（保证与前端一致）。
    若传 deliver_id_override 则替换 render_item 中的 deliverId。
    """
    from urllib.parse import urlencode, quote
    from utils.xianyu_utils import generate_sign
    if not cookie_dict or not render_item:
        return (None, None)
    token = (cookie_dict.get("_m_h5_tk") or "").split("_")[0]
    if not token:
        return (None, None)
    item = dict(render_item)
    if deliver_id_override:
        item["deliverId"] = str(deliver_id_override)
    params_arr_str = json.dumps([item], separators=(",", ":"), ensure_ascii=False)
    data_obj = {"params": params_arr_str}
    data_val = json.dumps(data_obj, separators=(",", ":"), ensure_ascii=False)
    t = str(int(time.time() * 1000))
    sign = generate_sign(t, token, data_val, app_key="34839810")
    params = {
        "jsv": "2.7.2", "appKey": "34839810", "t": t, "sign": sign,
        "v": "5.0", "type": "json", "accountSite": "xianyu", "dataType": "json",
        "timeout": "20000", "api": "mtop.taobao.idle.trade.order.create",
        "valueType": "string", "sessionOption": "AutoLoginOnly",
        "spm_cnt": "a21ybx.create-order.0.0", "spm_pre": "a21ybx.item.buy.1",
        "log_id": "createOrder",
    }
    url = "https://h5api.m.goofish.com/h5/mtop.taobao.idle.trade.order.create/5.0/?" + urlencode(params, quote_via=quote)
    body_str = "data=" + quote(data_val, safe="")
    return (url, body_str)


# ---------- 根据上家 id 直接购买下单：mtop.taobao.idle.trade.order.create ----------
def build_create_order_request(
    cookie_dict: dict,
    item_id: str,
    price: str,
    deliver_id: str,
    quantity: int = 1,
    post_fee: str = "0",
    mean_time_item_id: str = None,
    mean_time_sku_id: str = None,
) -> tuple:
    """
    构建「直接下单」mtop.taobao.idle.trade.order.create 的 URL 与 POST body。
    item_id: 上家商品 id；price: 商品单价；deliver_id: 收货地址 id；post_fee: 运费，默认 "0"。
    合计 totalPrice = 商品总价 + 运费（接口校验用）。
    """
    from urllib.parse import urlencode, quote
    from utils.xianyu_utils import generate_sign
    if not cookie_dict or not item_id or not deliver_id:
        return (None, None)
    token = (cookie_dict.get("_m_h5_tk") or "").split("_")[0]
    if not token:
        return (None, None)
    mean_item = (mean_time_item_id or item_id).strip()
    mean_sku = (mean_time_sku_id or item_id).strip()
    try:
        item_total = float(price or 0) * quantity
        fee = float(post_fee or 0)
        total_price = str(round(item_total + fee, 2))
    except Exception:
        total_price = str(float(price or 0) * quantity)
    url_params_inner = json.dumps({
        "unitPrice": price,
        "totalPrice": total_price,
        "alipayStreamRule": "{}",
        "wechatPayRule": "{}",
    }, separators=(",", ":"), ensure_ascii=False)
    # 顶层 price 为合计（商品+运费），与 urlParams.totalPrice 一致；urlParams.unitPrice 为商品单价
    param_item = {
        "adjust": "true",
        "buyQuantity": str(quantity),
        "changeMeanTimeItem": "false",
        "deliverId": str(deliver_id),
        "deliverType": "1",
        "disable": "false",
        "freeze": "none",
        "inventory": str(quantity),
        "itemId": str(item_id),
        "mainItem": "true",
        "meanTimeItemId": mean_item,
        "meanTimeSkuId": mean_sku,
        "price": total_price,
        "renderVersion": "DIALOG",
        "urlParams": url_params_inner,
    }
    params_arr_str = json.dumps([param_item], separators=(",", ":"), ensure_ascii=False)
    data_obj = {"params": params_arr_str}
    data_val = json.dumps(data_obj, separators=(",", ":"), ensure_ascii=False)
    t = str(int(time.time() * 1000))
    sign = generate_sign(t, token, data_val, app_key="34839810")
    params = {
        "jsv": "2.7.2", "appKey": "34839810", "t": t, "sign": sign,
        "v": "5.0", "type": "json", "accountSite": "xianyu", "dataType": "json",
        "timeout": "20000", "api": "mtop.taobao.idle.trade.order.create",
        "valueType": "string", "sessionOption": "AutoLoginOnly",
        "spm_cnt": "a21ybx.create-order.0.0", "spm_pre": "a21ybx.item.buy.1",
        "log_id": "createOrder",
    }
    url = "https://h5api.m.goofish.com/h5/mtop.taobao.idle.trade.order.create/5.0/?" + urlencode(params, quote_via=quote)
    body_str = "data=" + quote(data_val, safe="")
    return (url, body_str)


def parse_create_order_response(text: str) -> dict:
    """解析 mtop.taobao.idle.trade.order.create 响应。返回 {success: bool, error: str, orderId?: str}。"""
    try:
        raw = (text or "").strip()
        j = json.loads(raw)
        ret = j.get("ret", [])
        if not ret:
            return {"success": False, "error": str(j)}
        ret0 = str(ret[0])
        if "SUCCESS" in ret0:
            data = j.get("data", {})
            order_id = (data.get("orderId") or data.get("bizOrderId") or "").strip()
            return {"success": True, "error": "", "orderId": order_id}
        return {"success": False, "error": ret0}
    except Exception as e:
        return {"success": False, "error": str(e)}


def build_update_deliver_address_request(cookie_dict: dict, receiver_name: str, receiver_phone: str, full_address: str):
    """
    构建「修改收货地址」mtop API 的 URL 与 POST body（mtop.taobao.mbis.updateDeliverAddress），
    供页面内 fetch(credentials:'include') 使用。先改地址后再下单。
    返回 (url, body_str)，body_str 为 application/x-www-form-urlencoded。
    若缺少 _m_h5_tk 则返回 (None, None)。
    """
    from urllib.parse import urlencode, quote
    from utils.xianyu_utils import generate_sign

    if not cookie_dict:
        return None, None
    token = (cookie_dict.get("_m_h5_tk") or "").split("_")[0]
    if not token:
        return None, None
    data_obj = {
        "receiverName": (receiver_name or "").strip(),
        "receiverMobile": (receiver_phone or "").strip(),
        "fullAddress": (full_address or "").strip(),
    }
    data_str = json.dumps(data_obj, separators=(",", ":"), ensure_ascii=False)
    t = str(int(time.time() * 1000))
    sign = generate_sign(t, token, data_str)
    # 与「在售」拉取一致：jsv/ecode/encoding/valueType/preventFallback，便于与同 token 的在售接口行为一致
    params = {
        "jsv": "2.6.1",
        "appKey": "34839810",
        "t": t,
        "sign": sign,
        "api": "mtop.taobao.mbis.updateDeliverAddress",
        "v": "1.0",
        "ecode": "1",
        "encoding": "true",
        "valueType": "original",
        "dataType": "json",
        "preventFallback": "true",
        "type": "originaljson",
        "accountSite": "xianyu",
        "timeout": "20000",
        "sessionOption": "AutoLoginOnly",
    }
    url = "https://h5api.m.goofish.com/h5/mtop.taobao.mbis.updateDeliverAddress/1.0/?" + urlencode(params)
    body_str = "data=" + quote(data_str, safe="")
    return url, body_str


def build_update_deliver_address_request_v2(
    cookie_dict: dict,
    receiver_name: str,
    receiver_phone: str,
    full_address: str,
    deliver_id: str,
    division_code: str = "330702002",
    town_division_code: str = "330702002",
    track_id: str = None,
    improved_region: dict = None,
    force_direct_save: bool = False,
) -> str:
    """
    按抓包 44.saz/55.saz：appKey=12574478、v=2.0、GET+jsonp，payload 含 deliverId/divisionCode/province/city/area/town/addressDetail。
    - improved_region: 592 响应中的推荐区划，格式 {province, city, area, town, divisionCode, townDivisionCode}，用于「修改并保存」第二次请求。
    - force_direct_save: True 时 extra.forceDirectSave="1"，与 improved_region 配合使用。
    返回 GET URL，在弹窗内 fetch(url, {credentials:'include'}) 即可。
    """
    from urllib.parse import urlencode, quote
    from utils.xianyu_utils import generate_sign
    if not cookie_dict or not deliver_id:
        return ""
    token = (cookie_dict.get("_m_h5_tk") or "").split("_")[0]
    if not token:
        return ""
    region = _parse_full_address_to_region(full_address)
    if improved_region and isinstance(improved_region, dict):
        division_code = (improved_region.get("divisionCode") or division_code or "330702002")
        town_division_code = (improved_region.get("townDivisionCode") or improved_region.get("divisionCode") or town_division_code or "330702002")
        region = {
            "province": improved_region.get("province") or region.get("province", ""),
            "city": improved_region.get("city") or region.get("city", ""),
            "area": improved_region.get("area") or region.get("area", ""),
            "town": improved_region.get("town") or region.get("town", ""),
            "addressDetail": region.get("addressDetail", ""),
        }
    track_id = track_id or (str(int(time.time() * 1000)) + str(int(time.time() * 1000) % 1000))
    force_save = "1" if force_direct_save else ""
    extra_json = '{"forceAddVirtualMobile":"0","supportCnBackendValidate":"1","forceDirectSave":"%s","storeId":"","needCheckStoreForXsd":"false","needUpdateRecommendDataForXsd":"false","deleteOverLimitAddress":"0"}' % force_save
    data_obj = {
        "divisionCode": division_code or "330702002",
        "townDivisionCode": town_division_code or "330702002",
        "addressDetail": region.get("addressDetail") or (full_address or "").strip(),
        "longitude": "",
        "latitude": "",
        "postCode": "000000",
        "overseaAddress": False,
        "fullName": (receiver_name or "").strip(),
        "mobileCode": "86",
        "mobile": (receiver_phone or "").strip(),
        "defaultDeliverAddress": True,
        "isPoiAddress": False,
        "from": "",
        "acceptAddressName": False,
        "deliveryPreference": "{}",
        "addressTag": "",
        "province": region.get("province", ""),
        "city": region.get("city", ""),
        "area": region.get("area", ""),
        "town": region.get("town", ""),
        "frontendTag": "0",
        "priority": "",
        "extra": extra_json,
        "deliverId": str(deliver_id),
        "trackId": track_id,
        "rarelyUsedAddress": False,
        "monitor": {"bizId": "", "pathname": "/app/vip/receiver-address/pages/site-address", "bizIdentity": "", "bizScene": "", "platform": "Android", "app": "", "pageVersion": "1.5.11"},
        "platform": "APP",
        "bizCode": "",
        "bizEntrance": "idle_fish",
    }
    data_str = json.dumps(data_obj, separators=(",", ":"), ensure_ascii=False)
    t = str(int(time.time() * 1000))
    sign = generate_sign(t, token, data_str, app_key=_H5_APP_KEY)
    params = {
        "jsv": "2.6.1", "appKey": _H5_APP_KEY, "t": t, "sign": sign,
        "api": "mtop.taobao.mbis.updateDeliverAddress", "v": "2.0",
        "ecode": "1", "needLogin": "true", "timeout": "20000",
        "preventFallback": "true", "type": "jsonp", "dataType": "jsonp", "callback": "mtopjsonp3",
        "data": data_str,
    }
    return "https://h5api.m.goofish.com/h5/mtop.taobao.mbis.updatedeliveraddress/2.0/?" + urlencode(params, quote_via=quote)


def parse_update_deliver_address_response(text: str) -> dict:
    """
    解析 mtop.taobao.mbis.updateDeliverAddress 响应（支持 JSON 或 JSONP 如 mtopjsonp3/8/9(...)），
    返回 {success, error, code, improved_region}。
    - 成功: success=True。
    - 592 行政区需要升级: success=False, code="592", improved_region={province, city, area, town, divisionCode, townDivisionCode} 来自服务端推荐，用于第二次请求带 forceDirectSave=1。
    """
    try:
        raw = (text or "").strip()
        import re
        m = re.search(r"mtopjsonp\d*\s*\(\s*(\{.*\})\s*\)\s*$", raw)
        if m:
            raw = m.group(1)
        elif "mtopjsonp" in raw:
            raw = re.sub(r"mtopjsonp\d*\s*\(\s*", "", raw).rstrip(")")
        j = json.loads(raw)
    except Exception as e:
        return {"success": False, "error": str(e), "code": "", "improved_region": None}
    data = j.get("data") or {}
    code = str(data.get("code") or "")
    ret = j.get("ret", [])
    if "SUCCESS" in str(ret[0] if ret else ""):
        return {"success": True, "error": "", "code": code, "improved_region": None}
    error = data.get("message") or (ret[0] if ret else str(j))
    improved_region = None
    if code == "592":
        msg_info = data.get("msgInfo") or ""
        if isinstance(msg_info, str) and msg_info.strip().startswith("{"):
            try:
                mi = json.loads(msg_info)
                town_code = (mi.get("improvedTownDivisionCode") or mi.get("improvedAreaDivisionCode") or "").strip()
                area_code = (mi.get("improvedAreaDivisionCode") or town_code or "").strip()
                if town_code or area_code:
                    improved_region = {
                        "province": (mi.get("improvedProvince") or "").strip(),
                        "city": (mi.get("improvedCity") or "").strip(),
                        "area": (mi.get("improvedArea") or "").strip(),
                        "town": (mi.get("improvedTown") or "").strip(),
                        "divisionCode": area_code or town_code,
                        "townDivisionCode": town_code or area_code,
                    }
            except Exception:
                pass
    return {"success": False, "error": error, "code": code, "improved_region": improved_region}


def _cookie_dict_to_header(cookie_dict: dict) -> str:
    """把 cookie 字典转成 Cookie 头字符串。"""
    if not cookie_dict:
        return ""
    return "; ".join("%s=%s" % (k, v) for k, v in cookie_dict.items() if k and v is not None)


def _log_addr(msg):
    try:
        print("[修改地址-后台] %s" % msg, flush=True)
    except Exception:
        pass


async def _do_update_deliver_address_background_async(
    cookie_dict: dict,
    receiver_name: str,
    receiver_phone: str,
    full_address: str,
) -> dict:
    """
    后台执行修改收货地址（Python 发请求，不依赖弹窗）。
    先拉地址列表取 deliverId，再发 v2 修改请求；若返回 592 则用推荐区划 + forceDirectSave 重发一次。
    返回 {success: bool, error: str}。
    """
    import aiohttp
    if not cookie_dict or not (cookie_dict.get("_m_h5_tk") or "").strip():
        return {"success": False, "error": "Cookie 缺少 _m_h5_tk"}
    headers = {
        "Accept": "*/*",
        "Referer": "https://h5.m.goofish.com/",
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/145.0.0.0 Safari/537.36",
    }
    cookie_str = _cookie_dict_to_header(cookie_dict)
    if cookie_str:
        headers["Cookie"] = cookie_str
    timeout = aiohttp.ClientTimeout(total=18, connect=6)
    list_url = build_address_list_request(cookie_dict)
    if not list_url:
        return {"success": False, "error": "构建地址列表 URL 失败"}
    _log_addr("正在请求地址列表…")
    async with aiohttp.ClientSession(timeout=timeout) as session:
        async with session.get(list_url, headers=headers) as r:
            list_text = await r.text()
    _log_addr("地址列表已返回，解析 deliverId…")
    info = parse_address_list_response(list_text)
    deliver_id = (info.get("deliverId") or "").strip()
    if not deliver_id:
        try:
            preview = (list_text or "")[:600].replace("\r", "").replace("\n", " ")
            _log_addr("地址列表响应预览(前600字): %s" % preview)
        except Exception:
            pass
        return {"success": False, "error": "未获取到收货地址列表或列表为空"}
    _log_addr("正在请求修改地址…")
    update_url = build_update_deliver_address_request_v2(
        cookie_dict,
        (receiver_name or "").strip(),
        (receiver_phone or "").strip(),
        (full_address or "").strip(),
        deliver_id=deliver_id,
        division_code=info.get("divisionCode") or "330702002",
        town_division_code=info.get("townDivisionCode") or "330702002",
    )
    if not update_url:
        return {"success": False, "error": "构建修改地址 URL 失败"}
    async with aiohttp.ClientSession(timeout=timeout) as session:
        async with session.get(update_url, headers=headers) as r:
            update_text = await r.text()
    _log_addr("修改地址已返回，解析结果…")
    result = parse_update_deliver_address_response(update_text)
    if result.get("success"):
        return {"success": True, "error": ""}
    if result.get("code") == "592" and result.get("improved_region"):
        _log_addr("收到 592，用推荐区划重发…")
        url2 = build_update_deliver_address_request_v2(
            cookie_dict,
            (receiver_name or "").strip(),
            (receiver_phone or "").strip(),
            (full_address or "").strip(),
            deliver_id=deliver_id,
            improved_region=result["improved_region"],
            force_direct_save=True,
        )
        if url2:
            async with aiohttp.ClientSession(timeout=timeout) as session:
                async with session.get(url2, headers=headers) as r:
                    text2 = await r.text()
            res2 = parse_update_deliver_address_response(text2)
            return {"success": res2.get("success"), "error": res2.get("error") or ""}
    return {"success": False, "error": result.get("error") or "修改失败"}


def do_update_deliver_address_background_sync(
    cookie_dict: dict,
    receiver_name: str,
    receiver_phone: str,
    full_address: str,
) -> dict:
    """
    后台同步执行修改收货地址（与拉取订单一样纯 Python 请求，不弹窗）。
    返回 {success: bool, error: str}。
    """
    try:
        _log_addr("子线程开始执行…")
        out = asyncio.run(_do_update_deliver_address_background_async(
            cookie_dict, receiver_name, receiver_phone, full_address
        ))
        _log_addr("子线程完成: success=%s error=%s" % (out.get("success"), out.get("error") or ""))
        return out
    except Exception as e:
        try:
            print("[修改地址-后台] 异常: %s" % e, flush=True)
        except Exception:
            pass
        return {"success": False, "error": str(e)}


# ---------- 菜鸟行政区划：mtop.cainiao.geography.frontend.DivisionsInfo.get，用于跨区修改地址时查目标省/市/区的 divisionCode ----------
def build_divisions_info_request(cookie_dict: dict, division_token: str, page_index: int = 1, page_size: int = 100) -> str:
    """构建 DivisionsInfo.get 的 GET jsonp URL。divisionToken 格式: CN^^^ 查省，CN^^^四川省^^^ 查市，CN^^^四川省^^^宜宾市^^^ 查区县。"""
    from urllib.parse import urlencode, quote
    from utils.xianyu_utils import generate_sign
    if not cookie_dict:
        return ""
    token = (cookie_dict.get("_m_h5_tk") or "").split("_")[0]
    if not token:
        return ""
    data_obj = {
        "divisionToken": division_token or "CN^^^",
        "pageIndex": page_index,
        "pageSize": page_size,
        "isFaultTolerant": True,
        "sn": "x",
    }
    data_str = json.dumps(data_obj, separators=(",", ":"), ensure_ascii=False)
    t = str(int(time.time() * 1000))
    sign = generate_sign(t, token, data_str, app_key=_H5_APP_KEY)
    params = {
        "jsv": "2.6.1", "appKey": _H5_APP_KEY, "t": t, "sign": sign,
        "api": "mtop.cainiao.geography.frontend.DivisionsInfo.get", "v": "1.0",
        "ecode": "1", "needLogin": "true", "preventFallback": "true",
        "type": "jsonp", "dataType": "jsonp", "callback": "mtopjsonp4",
        "data": data_str,
    }
    return "https://h5api.m.goofish.com/h5/mtop.cainiao.geography.frontend.divisionsinfo.get/1.0/?" + urlencode(params, quote_via=quote)


def parse_divisions_info_response(text: str) -> list:
    """解析 DivisionsInfo.get 的 JSONP 响应，返回 [{divisionId, name, level}, ...]。"""
    try:
        raw = (text or "").strip()
        for prefix in ("mtopjsonp4(", "mtopjsonp1(", "mtopjsonp2(", "mtopjsonp3("):
            if prefix in raw:
                raw = raw.replace(prefix, "").rstrip(")")
                break
        j = json.loads(raw)
        data = j.get("data") or {}
        if isinstance(data, str):
            data = json.loads(data) if data.strip().startswith("{") else {}
        # 兼容 returnValue 字符串
        rv = data.get("returnValue")
        if isinstance(rv, str) and rv.strip().startswith("{"):
            try:
                data = json.loads(rv)
            except Exception:
                pass
        divs = data.get("divisions") or data.get("divisionList") or data.get("list") or []
        out = []
        for item in (divs if isinstance(divs, list) else []):
            if not isinstance(item, dict):
                continue
            names = item.get("names") or {}
            if isinstance(names, dict):
                name = (names.get("CN") or names.get("name") or "").strip()
            else:
                name = str(names or "").strip()
            if not name and "name" in item:
                name = (item.get("name") or "").strip()
            did = item.get("divisionId") or item.get("id") or item.get("code")
            if did is not None:
                out.append({"divisionId": str(did), "name": name, "level": item.get("level", 0)})
        return out
    except Exception:
        return []


def fetch_division_code_for_region_sync(cookie_dict: dict, province: str, city: str, area: str) -> dict:
    """
    按省/市/区名称查询行政区划码（调用 mtop.cainiao.geography.frontend.DivisionsInfo.get 三级）。
    返回 {divisionCode, townDivisionCode} 或 {}。用于跨区修改地址时传入 build_update_deliver_address_request_v2。
    """
    try:
        return asyncio.run(_fetch_division_code_for_region_async(cookie_dict, province, city, area))
    except Exception as e:
        try:
            print("[行政区划] 查询异常: %s" % e, flush=True)
        except Exception:
            pass
        return {}


def _division_name_match(a: str, b: str) -> bool:
    """省/市/区/县名称匹配：完全一致，或去掉尾字（省/市/区/县）后一致。"""
    a = (a or "").strip()
    b = (b or "").strip()
    if a == b:
        return True
    if not a or not b:
        return False
    return a.rstrip("省市区县") == b.rstrip("省市区县")


async def _fetch_division_code_for_region_async(cookie_dict: dict, province: str, city: str, area: str) -> dict:
    import aiohttp
    province = (province or "").strip()
    city = (city or "").strip()
    area = (area or "").strip()
    if not province:
        return {}
    timeout = aiohttp.ClientTimeout(total=18, connect=8)
    headers = {
        "Accept": "*/*",
        "Referer": "https://h5.m.goofish.com/",
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/145.0.0.0 Safari/537.36",
    }
    cookie_str = _cookie_dict_to_header(cookie_dict)
    if cookie_str:
        headers["Cookie"] = cookie_str
    # 1) 查省
    url1 = build_divisions_info_request(cookie_dict, "CN^^^", 1, 100)
    if not url1:
        return {}
    try:
        print("[行政区划] 正在查询省级…", flush=True)
    except Exception:
        pass
    async with aiohttp.ClientSession(timeout=timeout) as session:
        async with session.get(url1, headers=headers) as r:
            text1 = await r.text()
    list1 = parse_divisions_info_response(text1)
    prov_item = None
    for item in list1:
        if _division_name_match((item.get("name") or "").strip(), province):
            prov_item = item
            break
    if not prov_item:
        return {}
    token_prov = "CN^^^" + (prov_item.get("name") or "") + "^^^"
    # 2) 查市
    url2 = build_divisions_info_request(cookie_dict, token_prov, 1, 100)
    if not url2:
        return {}
    try:
        print("[行政区划] 正在查询市级…", flush=True)
    except Exception:
        pass
    async with aiohttp.ClientSession(timeout=timeout) as session:
        async with session.get(url2, headers=headers) as r:
            text2 = await r.text()
    list2 = parse_divisions_info_response(text2)
    city_item = None
    for item in list2:
        if _division_name_match((item.get("name") or "").strip(), city):
            city_item = item
            break
    if not city_item and city:
        return {}
    if city_item:
        token_city = token_prov + (city_item.get("name") or "") + "^^^"
    else:
        token_city = token_prov
    # 3) 查区县
    url3 = build_divisions_info_request(cookie_dict, token_city, 1, 100)
    if not url3:
        return {}
    try:
        print("[行政区划] 正在查询区县…", flush=True)
    except Exception:
        pass
    async with aiohttp.ClientSession(timeout=timeout) as session:
        async with session.get(url3, headers=headers) as r:
            text3 = await r.text()
    list3 = parse_divisions_info_response(text3)
    area_item = None
    for item in list3:
        if _division_name_match((item.get("name") or "").strip(), area):
            area_item = item
            break
    if not area_item and area:
        return {}
    code_item = area_item or city_item or prov_item
    code = str(code_item.get("divisionId") or "")
    if not code:
        return {}
    return {"divisionCode": code, "townDivisionCode": code}


def build_update_deliver_address_in_page_script(warmup_url: str, receiver_name: str, receiver_phone: str, full_address: str) -> str:
    """在页面内执行：先 fetch warmup_url 刷新 token，再用当前 document.cookie 算 sign 发修改地址请求，结果写入 window.__xianyuUpdateAddrResult。"""
    import base64
    name_js = json.dumps((receiver_name or "").strip())
    phone_js = json.dumps((receiver_phone or "").strip())
    addr_js = json.dumps((full_address or "").strip())
    warmup_esc = json.dumps(warmup_url)
    # 用 Base64 传 MD5 函数体，避免嵌入引号/反斜杠等导致 "Invalid or unexpected token"
    md5_body_b64 = base64.b64encode(_get_voice_md5_body_js().encode("utf-8")).decode("ascii")
    return (
        "window.__xianyuUpdateAddrResult = null;"
        "var _warmupUrl = " + warmup_esc + ";"
        "var _name = " + name_js + ";"
        "var _phone = " + phone_js + ";"
        "var _addr = " + addr_js + ";"
        "fetch(_warmupUrl, { credentials: 'include' }).then(function(r){ return r.text(); }).then(function(){"
        "  var c = typeof document !== 'undefined' ? document.cookie : '';"
        "  var token = '';"
        "  c.split(';').forEach(function(p){"
        "    p = p.trim();"
        "    if (p.indexOf('_m_h5_tk=') === 0) token = p.slice('_m_h5_tk='.length).split('_')[0];"
        "  });"
        "  if (!token) { window.__xianyuUpdateAddrResult = JSON.stringify({ret:['FAIL_SYS_TOKEN_EMPTY']}); return; }"
        "  try {"
        "  var data = {receiverName:_name,receiverMobile:_phone,fullAddress:_addr};"
        "  var dataStr = JSON.stringify(data);"
        "  var md5Body = atob(\"" + md5_body_b64 + "\");"
        "  var md5 = new Function('s', md5Body);"
        "  var appKey = '34839810';"
        "  var t = String(Date.now());"
        "  var sign = md5(token + '&' + t + '&' + appKey + '&' + dataStr);"
        "  var params = 'jsv=2.7.2&appKey=' + appKey + '&t=' + t + '&sign=' + sign + '&v=1.0&type=json&accountSite=xianyu&dataType=json&timeout=20000&api=mtop.taobao.mbis.updateDeliverAddress&valueType=string&sessionOption=AutoLoginOnly';"
        "  var url = 'https://h5api.m.goofish.com/h5/mtop.taobao.mbis.updateDeliverAddress/1.0/?' + params;"
        "  var body = 'data=' + encodeURIComponent(dataStr);"
        "  fetch(url, { method: 'POST', body: body, headers: { 'Content-Type': 'application/x-www-form-urlencoded' }, credentials: 'include' })"
        "    .then(function(r){ return r.text(); })"
        "    .then(function(t){ window.__xianyuUpdateAddrResult = t || ''; })"
        "    .catch(function(e){ window.__xianyuUpdateAddrResult = JSON.stringify({_fetchErr:'update:'+String(e&&e.message?e.message:e)}); });"
        "  } catch(e) { window.__xianyuUpdateAddrResult = JSON.stringify({_fetchErr:'sign:'+String(e&&e.message?e.message:e)}); }"
        "}).catch(function(e){ window.__xianyuUpdateAddrResult = JSON.stringify({_fetchErr:'warmup:'+String(e&&e.message?e.message:e)}); });"
    )


def _parse_buy_order_mtop_response(text: str) -> dict:
    """解析 mtop.idle.web.trade.bought.list 响应，返回与订单列表相同结构。"""
    try:
        j = json.loads(text)
    except Exception as e:
        return {"success": False, "error": str(e), "orders": [], "isLastPage": True, "tableCode": "buy_order"}
    ret = j.get("ret", [])
    if not ret or "SUCCESS::调用成功" not in str(ret[0]):
        return {"success": False, "error": ret[0] if ret else str(j), "orders": [], "isLastPage": True, "tableCode": "buy_order"}
    data = j.get("data", {})
    items = data.get("items") or []
    has_more = data.get("hasMore", False)
    orders = []
    for it in items:
        if not isinstance(it, dict):
            continue
        common = it.get("commonData") or {}
        content = it.get("content") or {}
        head = it.get("head") or {}
        c_data = content.get("data") or {}
        h_data = head.get("data") or {}
        detail = c_data.get("detailInfo") or {}
        price_info = c_data.get("priceInfo") or {}
        user_info = h_data.get("userInfo") or {}
        order_id = str(common.get("orderIdStr") or common.get("orderId") or "")
        title = (detail.get("auctionTitle") or "")[:80]
        shop_name = user_info.get("userNick") or ""
        price = price_info.get("price") or ""
        amount = price
        pay_status = h_data.get("statusViewMsg") or ""
        create_time = h_data.get("createTime") or ""
        orders.append({
            "orderId": order_id,
            "title": title,
            "shopName": shop_name,
            "price": price,
            "amount": amount,
            "payStatusStr": pay_status,
            "tradeTimeStr": create_time,
        })
    return {"success": True, "orders": orders, "isLastPage": not has_more, "tableCode": "buy_order"}


def build_delete_item_request(cookie_dict: dict, item_id: str):
    """
    构建「根据商品 id 删除」接口的 URL 与 POST body（com.taobao.idle.item.delete），
    供页面内 fetch(credentials:'include') 使用。
    返回 (url, body_str)，body_str 为 application/x-www-form-urlencoded。
    """
    from urllib.parse import urlencode, quote
    from utils.xianyu_utils import generate_sign

    if not cookie_dict or not (item_id or "").strip():
        return None, None
    item_id = str(item_id).strip()
    token = (cookie_dict.get("_m_h5_tk") or "").split("_")[0]
    if not token:
        return None, None
    data_obj = {"itemId": item_id}
    data_str = json.dumps(data_obj, separators=(",", ":"))
    t = str(int(time.time() * 1000))
    sign = generate_sign(t, token, data_str)
    params = {
        "jsv": "2.7.2",
        "appKey": "34839810",
        "t": t,
        "sign": sign,
        "v": "1.1",
        "type": "originaljson",
        "accountSite": "xianyu",
        "dataType": "json",
        "timeout": "20000",
        "api": "com.taobao.idle.item.delete",
        "sessionOption": "AutoLoginOnly",
        "spm_cnt": "a21ybx.item.0.0",
    }
    url = "https://h5api.m.goofish.com/h5/com.taobao.idle.item.delete/1.1/?" + urlencode(params)
    body_str = "data=" + quote(data_str, safe="")
    return url, body_str


def parse_delete_item_response(text: str) -> dict:
    """解析 com.taobao.idle.item.delete 响应。返回 {success, error, item_id}。"""
    try:
        j = json.loads(text)
    except Exception as e:
        return {"success": False, "error": str(e), "item_id": ""}
    ret = j.get("ret", [])
    if not ret:
        return {"success": False, "error": str(j), "item_id": ""}
    first = str(ret[0])
    if "SUCCESS" in first and "调用成功" in first:
        return {"success": True, "error": "", "item_id": ""}
    return {"success": False, "error": first, "item_id": ""}


def delete_item_via_requests(url: str, body_str: str, cookie_dict: dict, timeout: float = 15.0) -> str:
    """
    在后台用 requests 调用删除接口，不经过 webview，避免 IM 页面产生任何变化。
    返回响应正文字符串，失败或异常时返回 \"__ERROR__\" 或带错误信息的字符串。
    """
    if not url or not body_str or not cookie_dict:
        return "__ERROR__"
    try:
        import requests
        cookie_str = "; ".join(f"{k}={v}" for k, v in cookie_dict.items())
        headers = {
            "accept": "application/json",
            "content-type": "application/x-www-form-urlencoded",
            "origin": "https://www.goofish.com",
            "referer": "https://www.goofish.com/",
            "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/133.0.0.0 Safari/537.36",
            "cookie": cookie_str,
        }
        r = requests.post(url, data=body_str, headers=headers, timeout=timeout)
        return r.text if r.text else "__ERROR__"
    except Exception:
        return "__ERROR__"


# 闲鱼图片上传（与 publish_1688item 的 stream-upload 一致，同步版供编辑弹窗用）
_UPLOAD_API_URL = "https://stream-upload.goofish.com/api/upload.api"
_UPLOAD_QUERY = {"floderId": "0", "appkey": "fleamarket", "_input_charset": "utf-8"}


def upload_image_sync(cookie_dict: dict, image_path: str, for_sku: bool = False) -> str:
    """
    将本地图片上传到闲鱼 CDN，返回可用的图片 URL（同步，供编辑弹窗在子线程中调用）。
    cookie_dict 来自 webview Cookie。for_sku=True 时使用规格图用表单字段(slot 6)，与抓包一致。
    """
    import os
    import time
    from urllib.parse import urlencode
    if not cookie_dict or not os.path.isfile(image_path):
        raise FileNotFoundError("图片文件不存在: %s" % image_path)
    try:
        import requests
    except ImportError:
        raise RuntimeError("需要 requests 库")
    url = _UPLOAD_API_URL + "?" + urlencode(_UPLOAD_QUERY)
    cookie_str = "; ".join(f"{k}={v}" for k, v in (cookie_dict or {}).items() if v is not None)
    headers = {
        "accept": "application/json",
        "origin": "https://www.goofish.com",
        "referer": "https://www.goofish.com/",
        "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/133.0.0.0 Safari/537.36",
        "cookie": cookie_str,
        "X-Requested-With": "XMLHttpRequest",
    }
    _, ext = os.path.splitext(image_path)
    short_name = ("upload" + (ext or ".png"))[:32]
    with open(image_path, "rb") as f:
        body = f.read()
    slot = 6 if for_sku else 2
    ts = str(int(time.time() * 1000))
    files = [
        ("file", (short_name, body)),
        ("publish_rc-upload-%s-%s" % (ts, slot), (short_name, body)),
    ]
    r = requests.post(url, headers=headers, files=files, timeout=30)
    text = r.text
    try:
        j = r.json()
    except Exception:
        raise RuntimeError("上传响应非 JSON: %s" % (text[:200],))
    if not j.get("success"):
        raise RuntimeError("上传失败: %s" % (j.get("message") or j))
    obj = j.get("object") or {}
    cdn_url = obj.get("url")
    if not cdn_url:
        raise RuntimeError("上传响应中无 object.url: %s" % obj)
    return cdn_url


def build_downshelf_item_request(cookie_dict: dict, item_id: str):
    """
    构建「根据商品 id 下架」接口的 URL 与 POST body（mtop.taobao.idle.item.downshelf），
    供页面内 fetch(credentials:'include') 使用。
    返回 (url, body_str)，body_str 为 application/x-www-form-urlencoded。
    """
    from urllib.parse import urlencode, quote
    from utils.xianyu_utils import generate_sign

    if not cookie_dict or not (item_id or "").strip():
        return None, None
    item_id = str(item_id).strip()
    token = (cookie_dict.get("_m_h5_tk") or "").split("_")[0]
    if not token:
        return None, None
    data_obj = {"itemId": item_id}
    data_str = json.dumps(data_obj, separators=(",", ":"))
    t = str(int(time.time() * 1000))
    sign = generate_sign(t, token, data_str)
    params = {
        "jsv": "2.7.2",
        "appKey": "34839810",
        "t": t,
        "sign": sign,
        "v": "2.0",
        "type": "originaljson",
        "accountSite": "xianyu",
        "dataType": "json",
        "timeout": "20000",
        "api": "mtop.taobao.idle.item.downshelf",
        "sessionOption": "AutoLoginOnly",
        "spm_cnt": "a21ybx.item.0.0",
    }
    url = "https://h5api.m.goofish.com/h5/mtop.taobao.idle.item.downshelf/2.0/?" + urlencode(params)
    body_str = "data=" + quote(data_str, safe="")
    return url, body_str


def parse_downshelf_item_response(text: str) -> dict:
    """解析 mtop.taobao.idle.item.downshelf 响应。返回 {success, error, item_id}。"""
    try:
        j = json.loads(text)
    except Exception as e:
        return {"success": False, "error": str(e), "item_id": ""}
    ret = j.get("ret", [])
    if not ret:
        return {"success": False, "error": str(j), "item_id": ""}
    first = str(ret[0])
    if "SUCCESS" in first and "调用成功" in first:
        return {"success": True, "error": "", "item_id": ""}
    return {"success": False, "error": first, "item_id": ""}


# 上架：手机端「上架和编辑公用一个入口，编辑发布=上架」。优先同 URL+body，再试编辑/发布类接口名
UPSHELF_VIA_DOWNSHELF_BODY_GUESSES = [
    # 编辑发布 = 上架（公用入口）
    {"action": "publish"},
    {"publish": "true"},
    {"publish": True},
    {"editAndPublish": "true"},
    {"status": "publish"},
    {"operateType": "publish"},
    # 原上下架参数
    {"operateType": "1"},
    {"shelfStatus": "1"},
    {"action": "up"},
    {"action": "onshelf"},
    {"type": "1"},
    {"type": "onshelf"},
    {"status": "1"},
    {"operationType": "1"},
]
# 上架接口名猜测：套用 publish_1688item 发布/编辑同系（编辑发布=上架），再试 item 级 edit/upshelf
UPSHELF_API_GUESSES = [
    "mtop.idle.pc.idleitem.edit",   # 与发布同系，PC 编辑（publish_1688item 有 mtop.idle.pc.idleitem.publish）
    "mtop.idle.pc.idleitem.publish", # 与发布同系，仅传 itemId 试「重新发布/上架」
    "mtop.taobao.idle.item.edit",
    "mtop.taobao.idle.item.publish",
    "mtop.taobao.idle.item.update",
    "mtop.taobao.idle.item.upshelf",
    "mtop.taobao.idle.item.onshelf",
    "mtop.taobao.idle.item.reshelf",
    "mtop.taobao.idle.item.onsale",
    "mtop.taobao.idle.item.putOnShelf",
    "mtop.taobao.idle.item.shelf",
]


def build_upshelf_via_downshelf_request(cookie_dict: dict, item_id: str, extra_body: dict = None):
    """
    用「与下架相同的 URL」mtop.taobao.idle.item.downshelf 请求上架，仅 body 增加参数。
    这样同源/CORS 与下架一致，可避免被拦截。
    extra_body 与官方 mtop 一致用字符串，如 {"operateType":"1"}、{"shelfStatus":"1"}。
    返回 (url, body_str)。
    """
    from urllib.parse import urlencode, quote
    from utils.xianyu_utils import generate_sign

    if not cookie_dict or not (item_id or "").strip():
        return None, None
    item_id = str(item_id).strip()
    token = (cookie_dict.get("_m_h5_tk") or "").split("_")[0]
    if not token:
        return None, None
    data_obj = {"itemId": item_id}
    if extra_body:
        data_obj.update(extra_body)
    data_str = json.dumps(data_obj, separators=(",", ":"))
    t = str(int(time.time() * 1000))
    sign = generate_sign(t, token, data_str)
    params = {
        "jsv": "2.7.2",
        "appKey": "34839810",
        "t": t,
        "sign": sign,
        "v": "2.0",
        "type": "originaljson",
        "accountSite": "xianyu",
        "dataType": "json",
        "timeout": "20000",
        "api": "mtop.taobao.idle.item.downshelf",
        "sessionOption": "AutoLoginOnly",
        "spm_cnt": "a21ybx.item.0.0",
    }
    url = "https://h5api.m.goofish.com/h5/mtop.taobao.idle.item.downshelf/2.0/?" + urlencode(params)
    body_str = "data=" + quote(data_str, safe="")
    return url, body_str


def build_upshelf_item_request(cookie_dict: dict, item_id: str, api_name: str = None):
    """
    构建「根据商品 id 上架」接口的 URL 与 POST body。
    套用 publish_1688item 发布/编辑：mtop.idle.pc.idleitem.* 用 v=1.0、spm_cnt=a21ybx.publish.0.0。
    返回 (url, body_str)。
    """
    from urllib.parse import urlencode, quote
    from utils.xianyu_utils import generate_sign

    if not cookie_dict or not (item_id or "").strip():
        return None, None
    item_id = str(item_id).strip()
    token = (cookie_dict.get("_m_h5_tk") or "").split("_")[0]
    if not token:
        return None, None
    name = api_name or (UPSHELF_API_GUESSES[0] if UPSHELF_API_GUESSES else "mtop.idle.pc.idleitem.edit")
    data_obj = {"itemId": item_id}
    data_str = json.dumps(data_obj, separators=(",", ":"), ensure_ascii=False)
    t = str(int(time.time() * 1000))
    sign = generate_sign(t, token, data_str)
    # 与 publish_1688item build_publish_request 一致：PC 发布/编辑用 v=1.0、spm_cnt=a21ybx.publish.0.0
    is_pc_idleitem = name.startswith("mtop.idle.pc.idleitem.")
    v = "1.0" if is_pc_idleitem else "2.0"
    spm_cnt = "a21ybx.publish.0.0" if is_pc_idleitem else "a21ybx.item.0.0"
    params = {
        "jsv": "2.7.2",
        "appKey": "34839810",
        "t": t,
        "sign": sign,
        "v": v,
        "type": "originaljson",
        "accountSite": "xianyu",
        "dataType": "json",
        "timeout": "20000",
        "api": name,
        "sessionOption": "AutoLoginOnly",
        "spm_cnt": spm_cnt,
    }
    if is_pc_idleitem:
        params["spm_pre"] = "a21ybx.item.sidebar.1.1ec56758ebnrfE"
    url = "https://h5api.m.goofish.com/h5/" + name + "/" + v + "/?" + urlencode(params)
    body_str = "data=" + quote(data_str, safe="")
    return url, body_str


def parse_upshelf_item_response(text: str) -> dict:
    """解析上架接口响应（格式与下架一致）。返回 {success, error, item_id}。"""
    try:
        j = json.loads(text)
    except Exception as e:
        return {"success": False, "error": str(e), "item_id": ""}
    ret = j.get("ret", [])
    if not ret:
        return {"success": False, "error": str(j), "item_id": ""}
    first = str(ret[0])
    if "SUCCESS" in first and "调用成功" in first:
        return {"success": True, "error": "", "item_id": ""}
    return {"success": False, "error": first, "item_id": ""}


def build_sell_order_mtop_url(cookie_dict: dict, page_no: int = 1) -> str:
    """构建「我卖出」mtop API 的完整 URL（不含 Cookie，供页面内 fetch(credentials:'include') 使用）。"""
    from urllib.parse import urlencode
    from utils.xianyu_utils import generate_sign

    if not cookie_dict:
        return ""
    token = (cookie_dict.get("_m_h5_tk") or "").split("_")[0]
    if not token:
        return ""

    data_obj = {"pageNumber": page_no, "orderStatus": "ALL", "offsetRow": 0}
    data_str = json.dumps(data_obj, separators=(",", ":"))
    t = str(int(time.time() * 1000))
    sign = generate_sign(t, token, data_str)
    params = {
        "jsv": "2.7.5",
        "appKey": "34839810",
        "t": t,
        "sign": sign,
        "api": "mtop.taobao.idle.trade.sold.get",
        "v": "5.0",
        "dataType": "json",
        "type": "originaljson",
        "accountSite": "xianyu",
        "data": data_str,
    }
    return "https://h5api.m.goofish.com/h5/mtop.taobao.idle.trade.sold.get/5.0/?" + urlencode(params)


def build_bought_list_request(cookie_dict: dict, page_no: int = 1):
    """构建「已买商品」mtop.idle.web.trade.bought.list 的 POST 请求：(url, body_str)。body 为 application/x-www-form-urlencoded 的 data=..."""
    from urllib.parse import urlencode, quote
    from utils.xianyu_utils import generate_sign

    if not cookie_dict:
        return ("", "")
    token = (cookie_dict.get("_m_h5_tk") or "").split("_")[0]
    if not token:
        return ("", "")

    data_obj = {"pageNumber": page_no, "orderStatus": "ALL"}
    data_str = json.dumps(data_obj, separators=(",", ":"))
    t = str(int(time.time() * 1000))
    sign = generate_sign(t, token, data_str)
    params = {
        "jsv": "2.7.2",
        "appKey": "34839810",
        "t": t,
        "sign": sign,
        "v": "1.0",
        "type": "json",
        "dataType": "json",
        "timeout": "20000",
        "api": "mtop.idle.web.trade.bought.list",
        "valueType": "string",
        "accountSite": "xianyu",
        "sessionOption": "AutoLoginOnly",
    }
    url = "https://h5api.m.goofish.com/h5/mtop.idle.web.trade.bought.list/1.0/?" + urlencode(params)
    body_str = "data=" + quote(data_str)
    return (url, body_str)


def build_comment_publish_request(
    cookie_dict: dict,
    content: str,
    item_id: int,
    seller_id: int,
    seller_nick: str,
    title: str = "",
) -> tuple:
    """构建留言接口的 POST 请求 (url, body_str)。
    优先用网页端域名 h5api.m.goofish.com + appKey 34839810，与已买/我卖出一致，避免「API访问入口未授权」；
    原 acs.m.goofish.com 的 weixin 接口从网页调用会返回 FAIL_SYS_UNAUTHORIZED_ENTRANCE。"""
    from urllib.parse import urlencode, quote
    from utils.xianyu_utils import generate_sign

    if not cookie_dict:
        return ("", "")
    token = (cookie_dict.get("_m_h5_tk") or "").split("_")[0]
    if not token:
        return ("", "")

    # 网页端入口：与已买/我卖出同域同 appKey，避免 UNAUTHORIZED_ENTRANCE
    app_key = "34839810"
    api_path = "mtop.taobao.idle.weixin.comment.publish"
    data_obj = {
        "utdid": "5fAHIk8rvxQCAXJcbrhwuDA3",
        "platform": "windows",
        "miniAppVersion": "9.9.9",
        "bizType": "0",
        "content": content,
        "itemId": item_id,
        "sellerId": seller_id,
        "sellerNick": seller_nick,
        "title": title or "",
    }
    data_str = json.dumps(data_obj, separators=(",", ":"), ensure_ascii=False)
    t = str(int(time.time() * 1000))
    sign = generate_sign(t, token, data_str, app_key=app_key)
    params = {
        "jsv": "2.7.2",
        "appKey": app_key,
        "t": t,
        "sign": sign,
        "v": "1.0",
        "type": "originaljson",
        "accountSite": "xianyu",
        "dataType": "json",
        "timeout": "20000",
        "api": api_path,
        "sessionOption": "AutoLoginOnly",
    }
    # 使用网页端域名，与 build_bought_list_request 一致
    url = "https://h5api.m.goofish.com/h5/%s/1.0/?" % api_path + urlencode(params)
    body_str = "data=" + quote(data_str)
    return (url, body_str)


def parse_comment_publish_response(response_text: str) -> dict:
    """解析留言接口 mtop.taobao.idle.weixin.comment.publish 的响应文本，返回 {success, error, raw}。"""
    try:
        j = json.loads(response_text)
    except Exception as e:
        return {"success": False, "error": str(e), "raw": response_text[:500]}
    ret = j.get("ret", [])
    if ret and "SUCCESS" in str(ret[0]):
        return {"success": True, "data": j.get("data"), "raw": j}
    return {"success": False, "error": ret[0] if ret else str(j), "raw": j}


# ---------- 微信小程序抓包：编辑商品（99.saz），改为网页端入口 h5api + 34839810 供 IM 页同源调用 ----------

def build_idle_wx_editdetail_request(cookie_dict: dict, item_id: str) -> tuple:
    """构建「获取编辑页数据」mtop.idle.wx.idleitem.editdetail 的 POST 请求 (url, body_str)。
    入参 itemId；供 IM 页面内 fetch(credentials:'include') 使用，与留言/已买一致。"""
    from urllib.parse import urlencode, quote
    from utils.xianyu_utils import generate_sign

    if not cookie_dict:
        return ("", "")
    token = (cookie_dict.get("_m_h5_tk") or "").split("_")[0]
    if not token:
        return ("", "")

    app_key = "34839810"
    api_path = "mtop.idle.wx.idleitem.editdetail"
    data_obj = {
        "utdid": "5fAHIk8rvxQCAXJcbrhwuDA3",
        "platform": "windows",
        "miniAppVersion": "9.9.9",
        "itemId": str(item_id),
    }
    data_str = json.dumps(data_obj, separators=(",", ":"), ensure_ascii=False)
    t = str(int(time.time() * 1000))
    sign = generate_sign(t, token, data_str, app_key=app_key)
    params = {
        "jsv": "2.7.2",
        "appKey": app_key,
        "t": t,
        "sign": sign,
        "v": "1.0",
        "type": "originaljson",
        "accountSite": "xianyu",
        "dataType": "json",
        "timeout": "20000",
        "api": api_path,
        "sessionOption": "AutoLoginOnly",
    }
    url = "https://h5api.m.goofish.com/h5/%s/1.0/?" % api_path + urlencode(params)
    body_str = "data=" + quote(data_str)
    return (url, body_str)


def build_idle_wx_edit_request(cookie_dict: dict, data_obj: dict) -> tuple:
    """构建「提交编辑」mtop.idle.wx.idleitem.edit 的 POST 请求 (url, body_str)。
    data_obj 为完整编辑表单（来自 editdetail 响应或自建），供 IM 页面内 fetch 使用。"""
    from urllib.parse import urlencode, quote
    from utils.xianyu_utils import generate_sign

    if not cookie_dict:
        return ("", "")
    token = (cookie_dict.get("_m_h5_tk") or "").split("_")[0]
    if not token:
        return ("", "")

    app_key = "34839810"
    api_path = "mtop.idle.wx.idleitem.edit"
    data_str = json.dumps(data_obj, separators=(",", ":"), ensure_ascii=False)
    t = str(int(time.time() * 1000))
    sign = generate_sign(t, token, data_str, app_key=app_key)
    params = {
        "jsv": "2.7.2",
        "appKey": app_key,
        "t": t,
        "sign": sign,
        "v": "1.0",
        "type": "originaljson",
        "accountSite": "xianyu",
        "dataType": "json",
        "timeout": "20000",
        "api": api_path,
        "sessionOption": "AutoLoginOnly",
    }
    url = "https://h5api.m.goofish.com/h5/%s/1.0/?" % api_path + urlencode(params)
    body_str = "data=" + quote(data_str)
    return (url, body_str)


def _parse_order_detail_data(data: dict, order_id: str = None) -> dict:
    """从 mtop.idle.web.trade.order.detail 响应的 data 字段解析出 out 字典。供 do_fetch_order_detail 与 parse_order_detail_response 共用。"""
    components = data.get("components", [])
    item_info = {}
    order_status = ""
    order_info_list = []
    price_info = {}
    address_info = {}
    for c in components:
        if not isinstance(c, dict):
            continue
        cd = c.get("data", {})
        render = c.get("render", "")
        if render == "orderStatusVO":
            osi = cd.get("orderStatusInfo", {})
            order_status = osi.get("title", "")
        elif render == "orderInfoVO":
            item_info = cd.get("itemInfo", {}) or {}
            order_info_list = cd.get("orderInfoList", []) or []
            price_info = cd.get("priceInfo", {}) or {}
        elif render == "addressInfoVO":
            address_info = {"address": cd.get("address", ""), "name": cd.get("name", ""), "phoneNumber": cd.get("phoneNumber", "")}
    out = {
        "orderId": order_id or data.get("orderId", ""),
        "orderStatus": order_status,
        "itemTitle": (item_info or {}).get("title", ""),
        "skuInfo": (item_info or {}).get("skuInfo", ""),
        "price": (item_info or {}).get("price", ""),
        "buyAmount": (item_info or {}).get("buyAmount", ""),
        "address": "",
        "receiverName": "",
        "receiverPhone": "",
        "createTime": "",
        "payTime": "",
        "consignTime": "",
        "buyerNick": "",
    }
    amount = (price_info or {}).get("amount", {})
    if isinstance(amount, dict) and amount.get("value") is not None:
        out["price"] = amount.get("value", out["price"])
    for oi in order_info_list or []:
        if not isinstance(oi, dict):
            continue
        ti, va = oi.get("title", ""), oi.get("value", "")
        if ti == "买家昵称":
            out["buyerNick"] = va
        elif ti == "收货地址":
            out["address"] = va
        elif ti == "下单时间":
            out["createTime"] = va
        elif ti == "付款时间":
            out["payTime"] = va
        elif ti == "发货时间":
            out["consignTime"] = va
    if address_info.get("address") or address_info.get("name") or address_info.get("phoneNumber"):
        out["address"] = address_info.get("address", "") or out.get("address", "")
        out["receiverName"] = address_info.get("name", "")
        out["receiverPhone"] = address_info.get("phoneNumber", "")
    for k in ("buyerNick", "address", "createTime", "payTime", "consignTime", "receiverName", "receiverPhone"):
        out.setdefault(k, "")
    return out


def build_order_detail_request(cookie_dict: dict, order_id: str):
    """构建「订单详情」mtop.idle.web.trade.order.detail 的 POST 请求：(url, body_str)。供 IM 页面内同源 fetch 使用。"""
    from urllib.parse import urlencode, quote
    from utils.xianyu_utils import generate_sign

    if not cookie_dict or not (order_id or "").strip():
        return ("", "")
    token = (cookie_dict.get("_m_h5_tk") or "").split("_")[0]
    if not token:
        return ("", "")
    data_val = '{"tid":"' + str(order_id).strip() + '"}'
    t = str(int(time.time() * 1000))
    sign = generate_sign(t, token, data_val)
    params = {
        "jsv": "2.7.2", "appKey": "34839810", "t": t, "sign": sign,
        "v": "1.0", "type": "originaljson", "accountSite": "xianyu",
        "dataType": "json", "timeout": "20000", "api": "mtop.idle.web.trade.order.detail",
        "sessionOption": "AutoLoginOnly", "spm_cnt": "a21ybx.order-detail.0.0",
    }
    url = "https://h5api.m.goofish.com/h5/mtop.idle.web.trade.order.detail/1.0/?" + urlencode(params)
    body_str = "data=" + quote(data_val)
    return (url, body_str)


def parse_order_detail_response(text: str) -> dict:
    """解析 mtop.idle.web.trade.order.detail 响应文本，返回 {success, data} 或 {success: False, error}。"""
    try:
        j = json.loads(text)
    except Exception as e:
        return {"success": False, "error": str(e)}
    ret = j.get("ret", [])
    if not ret or "SUCCESS::调用成功" not in str(ret[0]):
        return {"success": False, "error": ret[0] if ret else str(j)}
    out = _parse_order_detail_data(j.get("data", {}))
    return {"success": True, "data": out}


def _parse_bought_list_response(text: str) -> dict:
    """解析 mtop.idle.web.trade.bought.list 响应，返回与卖出订单同结构：orders, isLastPage, tableCode=buy_order。
    支持两种返回格式：(1) 嵌套结构 items[].commonData/content/head；(2) 扁平结构 items[].bizOrderId/auctionTitle 等。"""
    try:
        j = json.loads(text)
    except Exception as e:
        return {"success": False, "error": str(e), "orders": [], "isLastPage": True, "tableCode": "buy_order"}
    ret = j.get("ret", [])
    ret0 = str(ret[0] if ret else "")
    if not ret or ("SUCCESS" not in ret0 and "调用成功" not in ret0):
        return {"success": False, "error": ret[0] if ret else str(j), "orders": [], "isLastPage": True, "tableCode": "buy_order"}
    data = j.get("data", {})
    items = data.get("items") or data.get("list") or data.get("orders") or data.get("data") or []
    next_page = data.get("nextPage", False) or data.get("hasMore", False) or data.get("hasNext", False)
    # 本页无数据或条数少于每页数量（通常为 5）时视为末页，避免接口一直返回 hasMore 导致无限拉取
    if not items or len(items) < 5:
        next_page = False
    # 若接口返回总页数/总条数，用于调用方判断结束（部分接口 nextPage 不可靠）
    total_page = data.get("totalPage") or data.get("totalPages")
    total_count = data.get("totalCount") or data.get("total")
    orders = []
    for item in items:
        if not isinstance(item, dict):
            continue
        # 嵌套结构：commonData / content.data / head.data（PC 已买列表常见格式）
        if item.get("commonData") is not None or item.get("content") is not None or item.get("head") is not None:
            common = item.get("commonData") or {}
            content = item.get("content") or {}
            head = item.get("head") or {}
            c_data = content.get("data") or {}
            h_data = head.get("data") or {}
            detail = c_data.get("detailInfo") or {}
            price_info = c_data.get("priceInfo") or {}
            user_info = h_data.get("userInfo") or {}
            logistics = c_data.get("logistics") or h_data.get("logistics") or c_data.get("logisticsInfo") or {}
            if not isinstance(logistics, dict):
                logistics = {}
            # 收货信息可能也在 content.data / head.data 下直接字段
            addr = (logistics.get("address") or c_data.get("receiverAddress") or c_data.get("address") or h_data.get("receiverAddress") or "").strip()[:512]
            phone = (logistics.get("mobilePhone") or logistics.get("phone") or c_data.get("receiverPhone") or c_data.get("mobilePhone") or c_data.get("phone") or h_data.get("receiverPhone") or "").strip()[:64]
            name = (logistics.get("fullName") or logistics.get("receiverName") or c_data.get("receiverName") or c_data.get("fullName") or h_data.get("receiverName") or "").strip()[:128]
            order_id = str(common.get("orderIdStr") or common.get("orderId") or item.get("bizOrderId") or item.get("orderId") or "")
            title = (detail.get("auctionTitle") or detail.get("title") or "")[:512]
            shop_name = user_info.get("userNick") or user_info.get("nick") or ""
            price = price_info.get("price") or price_info.get("totalFee") or ""
            amount = str(price) if price else ""
            pay_status = h_data.get("statusViewMsg") or h_data.get("status") or ""
            create_time = h_data.get("createTime") or common.get("createTime") or ""
            item_id = str(detail.get("auctionId") or detail.get("itemId") or common.get("itemId") or "")
            orders.append({
                "orderId": order_id,
                "title": title,
                "shopName": shop_name,
                "amount": amount,
                "payStatusStr": pay_status,
                "tradeTimeStr": create_time,
                "itemId": item_id,
                "receiverAddress": addr,
                "receiverPhone": phone,
                "receiverName": name,
                "sourceItemId": "-",
            })
            continue
        # 扁平结构：收货信息可能在 logisticsDO/logistics 或顶层
        logistics = item.get("logisticsDO") or item.get("logistics") or item.get("logisticsInfo") or {}
        if not isinstance(logistics, dict):
            logistics = {}
        addr = (logistics.get("address") or item.get("receiverAddress") or item.get("address") or "").strip()
        phone = (logistics.get("mobilePhone") or logistics.get("phone") or item.get("receiverPhone") or item.get("mobilePhone") or item.get("phone") or "").strip()
        name = (logistics.get("fullName") or logistics.get("receiverName") or item.get("receiverName") or item.get("fullName") or "").strip()
        orders.append({
            "orderId": str(item.get("bizOrderId") or item.get("orderId") or item.get("id") or ""),
            "title": item.get("auctionTitle") or item.get("title") or item.get("itemTitle") or "",
            "shopName": item.get("sellerNick") or item.get("shopName") or item.get("buyerNick") or "",
            "amount": item.get("amount") or item.get("auctionPrice") or item.get("totalFee") or item.get("price"),
            "payStatusStr": item.get("orderStatusMsg") or item.get("statusMsg") or item.get("status") or "",
            "tradeTimeStr": item.get("createTime") or item.get("tradeTime") or item.get("tradeTimeStr") or "",
            "itemId": str(item.get("auctionId") or item.get("itemId") or ""),
            "receiverAddress": addr,
            "receiverPhone": phone,
            "receiverName": name,
            "sourceItemId": "-",
        })
    return {
        "success": True,
        "orders": orders,
        "isLastPage": not next_page,
        "tableCode": "buy_order",
        "totalPage": int(total_page) if total_page is not None else None,
        "totalCount": int(total_count) if total_count is not None else None,
    }


def _parse_sell_order_mtop_response(text: str) -> dict:
    """解析 mtop 我卖出接口的响应 JSON，返回与 do_fetch_sell_order_mtop 相同结构。"""
    try:
        j = json.loads(text)
    except Exception as e:
        return {"success": False, "error": str(e), "orders": [], "isLastPage": True, "tableCode": "sell_order"}
    ret = j.get("ret", [])
    if not ret or "SUCCESS::调用成功" not in str(ret[0]):
        return {"success": False, "error": ret[0] if ret else str(j), "orders": [], "isLastPage": True, "tableCode": "sell_order"}
    data = j.get("data", {})
    items = data.get("items") or data.get("list") or data.get("orders") or data.get("data") or []
    # 接口可能返回 nextPage / hasMore / hasNext 表示是否有下一页
    next_page = data.get("nextPage", False) or data.get("hasMore", False) or data.get("hasNext", False)
    orders = []
    for item in items:
        if not isinstance(item, dict):
            continue
        logistics = item.get("logisticsDO")
        if not isinstance(logistics, dict):
            logistics = {}
        orders.append({
            "orderId": str(item.get("bizOrderId") or item.get("orderId") or item.get("id") or ""),
            "title": item.get("auctionTitle") or item.get("title") or item.get("itemTitle") or "",
            "shopName": item.get("buyerNick") or "",
            "buyerUserId": str(item.get("buyerId") or "").strip(),
            "amount": item.get("amount") or item.get("auctionPrice") or item.get("totalFee") or item.get("price"),
            "payStatusStr": item.get("orderStatusMsg") or item.get("statusMsg") or item.get("status") or "",
            "tradeTimeStr": item.get("createTime") or item.get("tradeTime") or item.get("tradeTimeStr") or "",
            "itemId": str(item.get("auctionId") or item.get("itemId") or ""),
            "receiverAddress": (logistics.get("address") or "").strip(),
            "receiverPhone": (logistics.get("mobilePhone") or logistics.get("phone") or "").strip(),
            "receiverName": (logistics.get("fullName") or "").strip(),
        })
    return {"success": True, "orders": orders, "isLastPage": not next_page, "tableCode": "sell_order"}


async def do_fetch_sell_order_mtop(cookie_str: str, page_no: int = 1) -> dict:
    """通过 mtop.taobao.idle.trade.sold.get 获取「我卖出的」订单列表（Python 请求，需完整 Cookie）。"""
    import aiohttp
    from urllib.parse import urlencode
    from utils.xianyu_utils import trans_cookies, generate_sign

    c = trans_cookies(cookie_str)
    token = (c.get("_m_h5_tk") or "").split("_")[0]
    if not token:
        return {"success": False, "error": "Cookie 中缺少 _m_h5_tk", "orders": [], "isLastPage": True, "tableCode": "sell_order"}

    data_obj = {"pageNumber": page_no, "orderStatus": "ALL", "offsetRow": 0}
    data_str = json.dumps(data_obj, separators=(",", ":"))
    t = str(int(time.time() * 1000))
    sign = generate_sign(t, token, data_str)

    params = {
        "jsv": "2.7.5",
        "appKey": "34839810",
        "t": t,
        "sign": sign,
        "api": "mtop.taobao.idle.trade.sold.get",
        "v": "5.0",
        "dataType": "json",
        "type": "originaljson",
        "accountSite": "xianyu",
        "data": data_str,
    }
    url = "https://h5api.m.goofish.com/h5/mtop.taobao.idle.trade.sold.get/5.0/?" + urlencode(params)
    headers = {
        "accept": "application/json",
        "origin": "https://www.goofish.com",
        "referer": "https://www.goofish.com/",
        "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/133.0.0.0 Safari/537.36",
        "cookie": cookie_str,
    }

    timeout = aiohttp.ClientTimeout(total=30)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        async with session.get(url, headers=headers) as r:
            text = await r.text()
            try:
                j = json.loads(text)
            except Exception as e:
                return {"success": False, "error": str(e), "orders": [], "isLastPage": True, "tableCode": "sell_order"}
            ret = j.get("ret", [])
            if not ret or "SUCCESS::调用成功" not in str(ret[0]):
                return {"success": False, "error": ret[0] if ret else str(j), "orders": [], "isLastPage": True, "tableCode": "sell_order"}
            data = j.get("data", {})
            items = data.get("items") or data.get("list") or data.get("orders") or data.get("data") or []
            next_page = data.get("nextPage", False)
            orders = []
            for item in items:
                if not isinstance(item, dict):
                    continue
                logistics = item.get("logisticsDO")
                if not isinstance(logistics, dict):
                    logistics = {}
                orders.append({
                    "orderId": str(item.get("bizOrderId") or item.get("orderId") or item.get("id") or ""),
                    "title": item.get("auctionTitle") or item.get("title") or item.get("itemTitle") or "",
                    "shopName": item.get("buyerNick") or "",
                    "buyerUserId": str(item.get("buyerId") or "").strip(),
                    "amount": item.get("amount") or item.get("auctionPrice") or item.get("totalFee") or item.get("price"),
                    "payStatusStr": item.get("orderStatusMsg") or item.get("statusMsg") or item.get("status") or "",
                    "tradeTimeStr": item.get("createTime") or item.get("tradeTime") or item.get("tradeTimeStr") or "",
                    "itemId": str(item.get("auctionId") or item.get("itemId") or ""),
                    "receiverAddress": (logistics.get("address") or "").strip(),
                    "receiverPhone": (logistics.get("mobilePhone") or logistics.get("phone") or "").strip(),
                    "receiverName": (logistics.get("fullName") or "").strip(),
                })
            return {"success": True, "orders": orders, "isLastPage": not next_page, "tableCode": "sell_order"}


async def do_fetch_order_list(cookie_str: str, cookie_dict: dict, table_code: str, page_no: int = 1, page_size: int = 10) -> dict:
    """通过 alimebot.goofish.com/order/customTable 获取「买到的」订单列表。我卖出请用 do_fetch_sell_order_mtop。"""
    import aiohttp
    from urllib.parse import urlencode

    steps = []
    c = cookie_dict or {}
    xsrf = c.get("XSRF-TOKEN") or c.get("xsrf-token") or ""
    imsid = c.get("imSid") or c.get("imsid") or ""
    steps.append("步骤1 从 Cookie 取 imSid=" + ("有" if imsid else "无") + " XSRF-TOKEN=" + ("有" if xsrf else "无"))
    params = {
        "tableCode": table_code,
        "demandId": "",
        "from": "wkbRssQuvW",
        "imAppKey": "w8feRtyW",
        "imsid": imsid,
        "invokeSource": "",
        "pageNo": str(page_no),
        "pageSize": str(page_size),
        "query": "",
        "spm": "a21ybx.im.sidebar.3.1d9f4f10f84AHp",
        "title": "",
    }
    url = "https://alimebot.goofish.com/order/customTable?" + urlencode(params)
    steps.append("步骤2 已构建 URL（约 " + str(len(url)) + " 字）")
    headers = {
        "accept": "application/json",
        "origin": "https://alimebot.goofish.com",
        "referer": "https://alimebot.goofish.com/intl/index.htm?spm=a21ybx.im.sidebar.3.1d9f4f10f84AHp&from=wkbRssQuvW",
        "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/133.0.0.0 Safari/537.36",
        "cookie": cookie_str,
        "X-Alime-From": "wkbRssQuvW",
        "X-Alime-SourceType": "alime",
    }
    if xsrf:
        headers["X-XSRF-TOKEN"] = xsrf

    async with aiohttp.ClientSession() as session:
        async with session.get(url, headers=headers) as r:
            steps.append("步骤3 收到 HTTP " + str(r.status) + " Content-Type=" + (r.headers.get("Content-Type") or "无")[:50])
            text = await r.text()
            steps.append("步骤4 响应体长度 " + str(len(text)) + " 字")
            try:
                j = json.loads(text)
            except Exception as e:
                preview = (text or "")[:300].replace("\r", " ").replace("\n", " ")
                steps.append("步骤5 解析 JSON 失败: " + str(e))
                return {"success": False, "error": " | ".join(steps) + " | 响应前300字: " + preview, "orders": [], "isLastPage": True}
            if not j.get("success"):
                msg = j.get("msgInfo") or j.get("msgCode") or text[:200]
                steps.append("步骤5 接口返回 success=false")
                return {"success": False, "error": " | ".join(steps) + " | " + str(msg), "orders": [], "isLastPage": True}
            data = j.get("data") or {}
            raw_list = data.get("data") or []
            is_last = data.get("isLastPage", True)
            orders = []
            for row in raw_list:
                children = row.get("childOrders") or []
                if not children:
                    shop_name = row.get("shopName") or ""
                    title = row.get("title") or ""
                    price = row.get("price")
                    amount = row.get("amount")
                    pay_status = row.get("payStatusStr") or ""
                    trade_time = row.get("tradeTimeStr") or ""
                    order_id = row.get("id") or row.get("idStr") or ""
                    orders.append({
                        "orderId": str(order_id),
                        "title": title,
                        "shopName": shop_name,
                        "price": price,
                        "amount": amount,
                        "payStatusStr": pay_status,
                        "tradeTimeStr": trade_time,
                    })
                    continue
                for c in children:
                    order_id = c.get("id") or c.get("idStr") or ""
                    title = c.get("title") or ""
                    shop_name = c.get("shopName") or row.get("shopName") or ""
                    price = c.get("price")
                    amount = c.get("amount")
                    pay_status = c.get("payStatusStr") or ""
                    trade_time = c.get("tradeTimeStr") or ""
                    orders.append({
                        "orderId": str(order_id),
                        "title": title,
                        "shopName": shop_name,
                        "price": price,
                        "amount": amount,
                        "payStatusStr": pay_status,
                        "tradeTimeStr": trade_time,
                    })
            return {"success": True, "orders": orders, "isLastPage": is_last, "tableCode": table_code}


# ---------- 数据分析页：在售/已下架列表 API（与订单同步一致：页面内 fetch credentials:include）----------
_H5_APP_KEY = "12574478"


def build_polish_request(cookie_dict: dict, do_task: bool = True):
    """构建「一键擦亮」mtop.taobao.idle.item.polish 的 POST 请求：(url, body_str)。do_task=True 表示执行擦亮，False 为查询。供 IM 页面内同源 fetch 使用。"""
    from urllib.parse import urlencode, quote
    from utils.xianyu_utils import generate_sign
    if not cookie_dict:
        return ("", "")
    token = (cookie_dict.get("_m_h5_tk") or "").split("_")[0]
    if not token:
        return ("", "")
    data_val = json.dumps({"doTask": do_task}, separators=(",", ":"))
    t = str(int(time.time() * 1000))
    sign = generate_sign(t, token, data_val, app_key=_H5_APP_KEY)
    params = {
        "jsv": "2.6.1", "appKey": _H5_APP_KEY, "t": t, "sign": sign,
        "api": "mtop.taobao.idle.item.polish", "v": "2.0",
        "dataType": "json", "valueType": "string", "preventFallback": "true", "type": "json",
    }
    url = "https://h5api.m.goofish.com/h5/mtop.taobao.idle.item.polish/2.0/?" + urlencode(params)
    body_str = "data=" + quote(data_val)
    return (url, body_str)


def build_analytics_onsale_request(cookie_str: str, page_num: int = 1):
    """构建在售接口单页请求的 (url, body_str)，供页面内 fetch(POST, credentials:include) 使用。与订单同步同源。"""
    from utils.xianyu_utils import trans_cookies, generate_sign
    import urllib.parse
    if not cookie_str:
        return ("", "")
    cookies = trans_cookies(cookie_str)
    token = (cookies.get("_m_h5_tk") or "").split("_")[0]
    if not token:
        return ("", "")
    url_base = "https://h5api.m.goofish.com/h5/mtop.taobao.idle.user.publish.items/9.3/"
    page_size = 20
    payload = {
        "pageNumber": page_num,
        "rowsPerPage": page_size,
        "auctionTypes": ["b", "d", "a"],
        "onlineSubTab": 1,
    }
    data_val = json.dumps(payload, separators=(",", ":"))
    t = str(int(time.time() * 1000))
    sign = generate_sign(t, token, data_val, app_key=_H5_APP_KEY)
    params = {
        "jsv": "2.6.1", "appKey": _H5_APP_KEY, "t": t, "sign": sign,
        "api": "mtop.taobao.idle.user.publish.items", "v": "9.3",
        "ecode": "1", "encoding": "true", "valueType": "original", "dataType": "json",
        "preventFallback": "true", "type": "originaljson",
    }
    query = urllib.parse.urlencode(params)
    body_str = urllib.parse.urlencode({"data": data_val})
    return (url_base + "?" + query, body_str)


def build_analytics_pulloff_request(cookie_str: str, page_num: int = 1):
    """构建已下架接口单页请求的 (url, body_str)，供页面内 fetch(POST, credentials:include) 使用。"""
    from utils.xianyu_utils import trans_cookies, generate_sign
    import urllib.parse
    if not cookie_str:
        return ("", "")
    cookies = trans_cookies(cookie_str)
    token = (cookies.get("_m_h5_tk") or "").split("_")[0]
    if not token:
        return ("", "")
    url_base = "https://h5api.m.goofish.com/h5/mtop.taobao.idle.user.pulloff.items/4.0/"
    page_size = 20
    payload = {
        "rowsPerPage": page_size,
        "pageNumber": page_num,
        "auctionTypes": ["a", "b", "d"],
    }
    data_val = json.dumps(payload, separators=(",", ":"))
    t = str(int(time.time() * 1000))
    sign = generate_sign(t, token, data_val, app_key=_H5_APP_KEY)
    params = {
        "jsv": "2.6.1", "appKey": _H5_APP_KEY, "t": t, "sign": sign,
        "api": "mtop.taobao.idle.user.pulloff.items", "v": "4.0",
        "valueType": "original", "dataType": "json", "preventFallback": "true", "type": "originaljson",
    }
    query = urllib.parse.urlencode(params)
    body_str = urllib.parse.urlencode({"data": data_val})
    return (url_base + "?" + query, body_str)


def _parse_onsale_item_to_row(item):
    """在售接口返回的是 data.itemCards[]，每项为平铺对象（无 cardData 嵌套）。"""
    if not isinstance(item, dict):
        return None
    item_id = str(item.get("id") or item.get("longItemId") or "")
    if not item_id:
        return None
    create_time = item.get("createTime") or item.get("gmtCreate") or item.get("publishTime") or ""
    if create_time and isinstance(create_time, (int, float)):
        from datetime import datetime
        try:
            create_time = datetime.utcfromtimestamp(create_time / 1000.0 if create_time > 1e12 else create_time).strftime("%Y-%m-%d %H:%M:%S")
        except Exception:
            create_time = str(create_time)
    return {
        "itemId": item_id,
        "title": (item.get("title") or "").strip(),
        "price": item.get("price") or item.get("originalPrice") or "",
        "city": (item.get("city") or "").strip(),
        "category": str(item.get("categoryId") or ""),
        "browseCount": item.get("browseCount"),
        "collectNum": item.get("collectNum"),
        "favorNum": item.get("favorNum"),
        "commentNum": item.get("commentNum"),
        "createTime": create_time if isinstance(create_time, str) else str(create_time or ""),
    }


def parse_analytics_list_response(text: str):
    """解析在售/已下架接口响应 JSON，返回 { success, items, next_page, error }。在售用 data.itemCards，已下架用 data.cardList。"""
    try:
        j = json.loads(text)
    except Exception as e:
        return {"success": False, "items": [], "next_page": False, "error": str(e)}
    ret = j.get("ret", [])
    if not ret or "SUCCESS" not in str(ret[0]):
        return {"success": False, "items": [], "next_page": False, "error": str(ret[0]) if ret else str(j)[:200]}
    data = j.get("data", {}) or {}
    items = []
    # 在售接口返回 data.itemCards（平铺对象）
    item_cards = data.get("itemCards") or []
    if item_cards:
        for item in item_cards:
            row = _parse_onsale_item_to_row(item)
            if row:
                items.append(row)
        return {
            "success": True,
            "items": items,
            "next_page": bool(data.get("nextPage", False)) and len(item_cards) > 0,
            "error": None,
        }
    # 已下架接口返回 data.cardList（含 cardData 或平铺）
    card_list = data.get("cardList") or []
    for card in card_list:
        row = _parse_card_data_to_analytics_row(card)
        if row:
            items.append(row)
    return {
        "success": True,
        "items": items,
        "next_page": bool(data.get("nextPage", False)) and len(card_list) > 0,
        "error": None,
    }


def _parse_card_data_to_analytics_row(card):
    """从 cardList[].cardData 解析为统一字段：itemId, title, price, city, category, browseCount, collectNum, favorNum, commentNum, createTime/publishTime（发布时间，保留原始时间戳供表格格式化）。"""
    if not isinstance(card, dict):
        return None
    cd = card.get("cardData") if card.get("cardData") else card
    if not isinstance(cd, dict):
        return None
    item_id = str(cd.get("id") or cd.get("longItemId") or "")
    if not item_id:
        return None
    # 发布时间：闲鱼可能用 createTime / publishTime / gmtCreate / listTime / gmtModified，保留原始值（数字或字符串）供表格 _format_ts_to_beijing 统一格式化
    pub_ts = cd.get("createTime") or cd.get("publishTime") or cd.get("gmtCreate") or cd.get("listTime") or cd.get("gmtModified") or ""
    return {
        "itemId": item_id,
        "title": (cd.get("title") or "").strip(),
        "price": cd.get("price") or cd.get("originalPrice") or "",
        "city": (cd.get("city") or "").strip(),
        "category": str(cd.get("categoryId") or ""),
        "browseCount": cd.get("browseCount"),
        "collectNum": cd.get("collectNum"),
        "favorNum": cd.get("favorNum"),
        "commentNum": cd.get("commentNum"),
        "createTime": pub_ts,
        "publishTime": pub_ts,
    }


def _analytics_log(msg: str, log_callback):
    """同时写入回调（操作日志）和 loguru（终端），确保请求/返回/拒绝都能看到。"""
    if log_callback:
        log_callback(msg)
    try:
        from loguru import logger
        logger.info(msg)
    except Exception:
        pass


def fetch_analytics_onsale(cookie_str: str, log_callback=None, max_pages: int = 50) -> dict:
    """拉取在售商品列表 mtop.taobao.idle.user.publish.items，分页合并后返回。用于数据分析页「在售」+ 拉取详情。"""
    from utils.xianyu_utils import trans_cookies, generate_sign
    try:
        import urllib.request
        import urllib.parse
    except ImportError:
        return {"success": False, "error": "缺少 urllib", "items": []}
    _log = lambda msg: _analytics_log(msg, log_callback)
    _analytics_log("【在售】开始准备参数（Cookie/token）…", log_callback)
    cookies = trans_cookies(cookie_str)
    token = (cookies.get("_m_h5_tk") or "").split("_")[0]
    if not token:
        _log("【在售】请求未发送：Cookie 缺少 _m_h5_tk，拒绝原因：无法生成签名")
        return {"success": False, "error": "Cookie 缺少 _m_h5_tk", "items": []}
    url_base = "https://h5api.m.goofish.com/h5/mtop.taobao.idle.user.publish.items/9.3/"
    headers = {
        "accept": "application/json",
        "content-type": "application/x-www-form-urlencoded",
        "origin": "https://h5.m.goofish.com",
        "referer": "https://h5.m.goofish.com/",
        "user-agent": "Mozilla/5.0 (Linux; Android 6.0; Nexus 5 Build/MRA58N) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/145.0.0.0 Mobile Safari/537.36",
        "cookie": cookie_str,
    }
    all_items = []
    page_num = 1
    page_size = 20
    while page_num <= max_pages:
        payload = {
            "pageNumber": page_num,
            "rowsPerPage": page_size,
            "auctionTypes": ["b", "d", "a"],
            "onlineSubTab": 1,
        }
        data_val = json.dumps(payload, separators=(",", ":"))
        t = str(int(time.time() * 1000))
        sign = generate_sign(t, token, data_val, app_key=_H5_APP_KEY)
        params = {
            "jsv": "2.6.1", "appKey": _H5_APP_KEY, "t": t, "sign": sign,
            "api": "mtop.taobao.idle.user.publish.items", "v": "9.3",
            "ecode": "1", "encoding": "true", "valueType": "original", "dataType": "json",
            "preventFallback": "true", "type": "originaljson",
        }
        query = urllib.parse.urlencode(params)
        data_body = urllib.parse.urlencode({"data": data_val}).encode("utf-8")
        req = urllib.request.Request(url_base + "?" + query, data=data_body, headers=headers, method="POST")
        _log(f"【在售】发起请求 第 {page_num} 页 POST mtop.taobao.idle.user.publish.items/9.3 timeout=30s")
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                raw = r.read().decode("utf-8")
                code = getattr(r, "status", None) or getattr(r, "code", None)
                _log(f"【在售】请求发送成功，HTTP 状态={code}  body 长度={len(raw)}")
                j = json.loads(raw)
        except Exception as e:
            _log(f"【在售】请求发送失败（异常）: {type(e).__name__}: {e}")
            if page_num == 1:
                return {"success": False, "error": str(e), "items": []}
            break
        ret = j.get("ret", [])
        ret_str = str(ret[0]) if ret else ""
        data = j.get("data", {}) or {}
        data_keys = list(data.keys()) if isinstance(data, dict) else []
        _log(f"【在售】API 返回 ret={ret_str}  data 键={data_keys}")
        if not ret or "SUCCESS" not in str(ret[0]):
            _log(f"【在售】接口拒绝，拒绝原因: ret={ret_str}")
            if page_num == 1:
                return {"success": False, "error": ret_str or str(j)[:200], "items": []}
            break
        card_list = data.get("cardList") or []
        _log(f"【在售】API 返回数据：有，本页 cardList 共 {len(card_list)} 条")
        for card in card_list:
            row = _parse_card_data_to_analytics_row(card)
            if row:
                all_items.append(row)
        _log(f"【在售】第 {page_num} 页 解析到 cardList 共 {len(card_list)} 条，累计 {len(all_items)} 条")
        next_page = data.get("nextPage", False)
        if not next_page or not card_list:
            break
        page_num += 1
        time.sleep(0.2)
    _log(f"【在售】全部完成 success=True 共 {len(all_items)} 条")
    return {"success": True, "items": all_items}


def fetch_analytics_pulloff(cookie_str: str, log_callback=None, max_pages: int = 50) -> dict:
    """拉取已下架商品列表 mtop.taobao.idle.user.pulloff.items，分页合并后返回。用于数据分析页「已下架」+ 拉取详情。"""
    from utils.xianyu_utils import trans_cookies, generate_sign
    try:
        import urllib.request
        import urllib.parse
    except ImportError:
        return {"success": False, "error": "缺少 urllib", "items": []}
    _log = lambda msg: _analytics_log(msg, log_callback)
    _analytics_log("【已下架】开始准备参数（Cookie/token）…", log_callback)
    cookies = trans_cookies(cookie_str)
    token = (cookies.get("_m_h5_tk") or "").split("_")[0]
    if not token:
        _log("【已下架】请求未发送：Cookie 缺少 _m_h5_tk，拒绝原因：无法生成签名")
        return {"success": False, "error": "Cookie 缺少 _m_h5_tk", "items": []}
    url_base = "https://h5api.m.goofish.com/h5/mtop.taobao.idle.user.pulloff.items/4.0/"
    headers = {
        "accept": "application/json",
        "content-type": "application/x-www-form-urlencoded",
        "origin": "https://h5.m.goofish.com",
        "referer": "https://h5.m.goofish.com/",
        "user-agent": "Mozilla/5.0 (Linux; Android 6.0; Nexus 5 Build/MRA58N) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/145.0.0.0 Mobile Safari/537.36",
        "cookie": cookie_str,
    }
    all_items = []
    page_num = 1
    page_size = 20
    while page_num <= max_pages:
        payload = {
            "rowsPerPage": page_size,
            "pageNumber": page_num,
            "auctionTypes": ["a", "b", "d"],
        }
        data_val = json.dumps(payload, separators=(",", ":"))
        t = str(int(time.time() * 1000))
        sign = generate_sign(t, token, data_val, app_key=_H5_APP_KEY)
        params = {
            "jsv": "2.6.1", "appKey": _H5_APP_KEY, "t": t, "sign": sign,
            "api": "mtop.taobao.idle.user.pulloff.items", "v": "4.0",
            "valueType": "original", "dataType": "json", "preventFallback": "true", "type": "originaljson",
        }
        query = urllib.parse.urlencode(params)
        data_body = urllib.parse.urlencode({"data": data_val}).encode("utf-8")
        req = urllib.request.Request(url_base + "?" + query, data=data_body, headers=headers, method="POST")
        _log(f"【已下架】发起请求 第 {page_num} 页 POST mtop.taobao.idle.user.pulloff.items/4.0 timeout=30s")
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                raw = r.read().decode("utf-8")
                code = getattr(r, "status", None) or getattr(r, "code", None)
                _log(f"【已下架】请求发送成功，HTTP 状态={code}  body 长度={len(raw)}")
                j = json.loads(raw)
        except Exception as e:
            _log(f"【已下架】请求发送失败（异常）: {type(e).__name__}: {e}")
            if page_num == 1:
                return {"success": False, "error": str(e), "items": []}
            break
        ret = j.get("ret", [])
        ret_str = str(ret[0]) if ret else ""
        data = j.get("data", {}) or {}
        data_keys = list(data.keys()) if isinstance(data, dict) else []
        _log(f"【已下架】API 返回 ret={ret_str}  data 键={data_keys}")
        if not ret or "SUCCESS" not in str(ret[0]):
            _log(f"【已下架】接口拒绝，拒绝原因: ret={ret_str}")
            if page_num == 1:
                return {"success": False, "error": ret_str or str(j)[:200], "items": []}
            break
        card_list = data.get("cardList") or []
        _log(f"【已下架】API 返回数据：有，本页 cardList 共 {len(card_list)} 条")
        for card in card_list:
            row = _parse_card_data_to_analytics_row(card)
            if row:
                all_items.append(row)
        _log(f"【已下架】第 {page_num} 页 解析到 cardList 共 {len(card_list)} 条，累计 {len(all_items)} 条")
        next_page = data.get("nextPage", False)
        if not next_page or not card_list:
            break
        page_num += 1
        time.sleep(0.2)
    _log(f"【已下架】全部完成 success=True 共 {len(all_items)} 条")
    return {"success": True, "items": all_items}
