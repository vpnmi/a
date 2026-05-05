#!/usr/bin/env python3
"""
浏览器注入方式采集商品详情：在 WebView 内用 fetch 调用 mtop 接口，请求来自浏览器，避免挤爆。
当 Python API 返回 RGV587/挤爆 时，可回退到此方式。
注入前会先导航到商品详情页，确保页面上下文与 CORS 正确。
"""

import json
import time


def _build_fetch_detail_script(item_id: str, t: str, sign: str) -> str:
    """构建在浏览器内执行的 fetch 详情接口的 JS 脚本。结果存入 window.__xianyuDetailResult__。"""
    return f"""
(function(){{
  window.__xianyuDetailDone__ = false;
  window.__xianyuDetailResult__ = null;
  var dataVal = '{{"itemId":"{item_id}"}}';
  var params = new URLSearchParams({{
    jsv:'2.7.2', appKey:'34839810', t:'{t}', sign:'{sign}', v:'1.0', type:'originaljson',
    accountSite:'xianyu', dataType:'json', timeout:'20000',
    api:'mtop.taobao.idle.pc.detail', sessionOption:'AutoLoginOnly', spm_cnt:'a21ybx.item.0.0'
  }});
  var url = 'https://h5api.m.goofish.com/h5/mtop.taobao.idle.pc.detail/1.0/?' + params.toString();
  fetch(url, {{
    method: 'POST',
    headers: {{ 'Content-Type': 'application/x-www-form-urlencoded', 'Accept': 'application/json' }},
    body: 'data=' + encodeURIComponent(dataVal),
    credentials: 'include'
  }}).then(function(r){{ return r.json(); }}).then(function(json){{
    window.__xianyuDetailResult__ = json;
    window.__xianyuDetailDone__ = true;
  }}).catch(function(err){{
    window.__xianyuDetailResult__ = {{ error: String(err) }};
    window.__xianyuDetailDone__ = true;
  }});
}})();
"""


_SCRIPT_POLL_RESULT = "window.__xianyuDetailDone__ ? JSON.stringify(window.__xianyuDetailResult__) : null"


def fetch_detail_raw_via_browser(page, item_id: str, cookie_str: str, timeout_ms: int = 20000, log_fn=None):
    """
    在 WebView 页面内注入脚本，用 fetch 请求 mtop 商品详情接口。
    请求来自浏览器，与页面同指纹，可避免挤爆。
    sign 由 Python 生成（与 xianyu_utils 一致），fetch 时浏览器自动携带 document.cookie。
    使用轮询取结果（避免 Qt runJavaScript 对 Promise 回调处理不一致）。

    :param page: QWebEnginePage 实例，当前页面需为 goofish.com 域
    :param item_id: 商品 ID
    :param cookie_str: Cookie 字符串，用于生成 sign（页面 cookie 由 fetch credentials 自动携带）
    :param timeout_ms: 超时毫秒
    :param log_fn: 可选，调试日志回调
    :return: 成功时返回 API 原始 JSON dict，失败返回 None
    """
    def _log(msg):
        if log_fn:
            log_fn(msg)
    from PyQt6.QtCore import QEventLoop, QTimer
    from PyQt6.QtCore import QUrl
    from utils.xianyu_utils import trans_cookies, generate_sign

    cookies = trans_cookies(cookie_str)
    token = (cookies.get("_m_h5_tk") or "").split("_")[0]
    if not token:
        _log("浏览器注入: Cookie 缺少 _m_h5_tk")
        return None
    t = str(int(time.time() * 1000))
    data_val = '{"itemId":"' + item_id + '"}'
    sign = generate_sign(t, token, data_val)

    # 先导航到商品详情页，确保页面上下文正确（IM 页可能 CORS 不同）
    item_url = f"https://www.goofish.com/item?id={item_id}"
    current = (page.url().toString() or "").lower()
    if item_id not in current or "/item" not in current:
        _log("浏览器注入: 先导航到商品详情页...")
        nav_loop = QEventLoop()
        nav_done = [False]
        def on_load(ok):
            nav_done[0] = True
            nav_loop.quit()
        page.loadFinished.connect(on_load)
        page.load(QUrl(item_url))
        QTimer.singleShot(12000, nav_loop.quit)  # 加载超时 12 秒
        nav_loop.exec()
        try:
            page.loadFinished.disconnect(on_load)
        except Exception:
            pass
        if not nav_done[0]:
            _log("浏览器注入: 商品页加载超时")
        else:
            _log("浏览器注入: 商品页已加载")
        wait_loop = QEventLoop()
        QTimer.singleShot(1500, wait_loop.quit)
        wait_loop.exec()

    # 从页面重新读取 cookie 获取最新 _m_h5_tk（商品页可能已更新 token）
    t_sign_holder = [t, sign]
    def on_cookie(doc_cookie):
        if doc_cookie and isinstance(doc_cookie, str):
            for part in doc_cookie.split(";"):
                part = part.strip()
                if "=" in part:
                    k, v = part.split("=", 1)
                    k, v = k.strip(), v.strip()
                    if k == "_m_h5_tk" and v:
                        token_new = v.split("_")[0] if "_" in v else v
                        t_new = str(int(time.time() * 1000))
                        data_val = '{"itemId":"' + item_id + '"}'
                        sign_new = generate_sign(t_new, token_new, data_val)
                        t_sign_holder[0], t_sign_holder[1] = t_new, sign_new
                        _log("浏览器注入: 已从商品页读取最新 _m_h5_tk")
                        break
        cookie_loop.quit()

    cookie_loop = QEventLoop()
    page.runJavaScript("document.cookie", on_cookie)
    QTimer.singleShot(3000, cookie_loop.quit)
    cookie_loop.exec()
    t, sign = t_sign_holder[0], t_sign_holder[1]

    result_holder = [None]
    loop = QEventLoop()
    deadline = [None]  # 用 list 以便闭包修改
    poll_interval = 300

    def on_poll(val):
        if result_holder[0] is not None:
            return
        try:
            if val is not None and isinstance(val, str) and val:
                obj = json.loads(val)
                if isinstance(obj, dict):
                    if "error" in obj:
                        _log(f"浏览器注入: fetch 异常 {obj.get('error', '')}")
                        result_holder[0] = None  # fetch 异常
                        loop.quit()
                        return
                    ret = obj.get("ret", [])
                    if ret and "SUCCESS" not in str(ret[0]):
                        _log(f"浏览器注入: API 返回 {ret[0]}")
                    result_holder[0] = obj
                    loop.quit()
                    return
        except Exception:
            pass
        if deadline[0] and time.time() * 1000 >= deadline[0]:
            loop.quit()
            return
        QTimer.singleShot(poll_interval, do_poll)

    def do_poll():
        if result_holder[0] is not None:
            loop.quit()
            return
        if deadline[0] and time.time() * 1000 >= deadline[0]:
            loop.quit()
            return
        page.runJavaScript(_SCRIPT_POLL_RESULT, on_poll)

    def timeout():
        if result_holder[0] is None:
            _log("浏览器注入: 超时未获取到结果（可能 fetch 被 CORS 拦截或页面上下文异常）")
            loop.quit()

    deadline[0] = time.time() * 1000 + timeout_ms
    _log("浏览器注入: 开始执行 fetch，轮询结果...")
    page.runJavaScript(_build_fetch_detail_script(item_id, t, sign), lambda _: None)
    QTimer.singleShot(poll_interval, do_poll)
    QTimer.singleShot(timeout_ms, timeout)
    loop.exec()
    return result_holder[0]
