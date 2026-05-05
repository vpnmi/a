# -*- coding: utf-8 -*-
"""
Cookie 相关流程：从浏览器读取、格式化、校验。
主窗口只保留 cookie_dict/cookie_str 状态与 _on_cookie_added，本模块负责 get/refresh/parse/need 等逻辑。
"""

import os
import sys
from PyQt6.QtCore import QTimer
from PyQt6.QtWidgets import QMessageBox

_data_dir = os.path.dirname(sys.executable) if getattr(sys, "frozen", False) else os.path.dirname(os.path.abspath(__file__))


def get_cookie(main_window):
    """获取当前收集的 Cookie 并格式化，更新主窗口 cookie_str、cookie_label，写 cookie.txt。"""
    main_window.cookie_str = "; ".join(f"{k}={v}" for k, v in main_window.cookie_dict.items())
    if main_window.cookie_str:
        keys = list(main_window.cookie_dict.keys())
        main_window._log(f"已获取 Cookie 共 {len(main_window.cookie_dict)} 个，键: {keys}")
        tk = main_window.cookie_dict.get("_m_h5_tk", "")
        token_part = tk.split("_")[0] if tk else ""
        main_window._log(f"Cookie 是否有效: _m_h5_tk={'有(前8位'+token_part[:8]+'...)' if token_part else '无'} unb={'有' if main_window.cookie_dict.get('unb') else '无'}")
        main_window.cookie_label.setText(f"Cookie: 已获取 ({len(main_window.cookie_dict)} 个)")
        main_window.cookie_label.setStyleSheet("color: #4CAF50;")
        try:
            cookie_path = os.path.join(_data_dir, "cookie.txt")
            with open(cookie_path, "w", encoding="utf-8") as f:
                f.write(main_window.cookie_str)
            main_window._log(f"已保存 Cookie 到 cookie.txt，可运行: python test_item_detail_dump.py <商品ID>")
        except Exception as e:
            main_window._log(f"保存 cookie.txt 失败: {e}")
        QMessageBox.information(main_window, "成功", "Cookie 已获取并保存到 cookie.txt，可用于获取详情、发货及测试脚本。")
    else:
        main_window.cookie_label.setText("Cookie: 未获取（请先扫码登录）")
        main_window.cookie_label.setStyleSheet("color: #f44336;")
        QMessageBox.warning(main_window, "提示", "请先在左侧浏览器中扫码登录闲鱼，等待页面加载完成后再点击「获取 Cookie」。")


def refresh_cookie(main_window):
    """用当前 cookie_dict 更新 cookie_str 与 cookie_label。"""
    main_window.cookie_str = "; ".join(f"{k}={v}" for k, v in main_window.cookie_dict.items())
    if main_window.cookie_str:
        main_window.cookie_label.setText(f"Cookie: 已获取 ({len(main_window.cookie_dict)} 个)")
        main_window.cookie_label.setStyleSheet("color: #4CAF50;")
    return bool(main_window.cookie_str)


def parse_document_cookie(main_window, doc_cookie: str):
    """解析 document.cookie 字符串，合并到 main_window.cookie_dict。"""
    if not doc_cookie or not isinstance(doc_cookie, str):
        return
    for part in doc_cookie.split(";"):
        part = part.strip()
        if "=" in part:
            k, v = part.split("=", 1)
            k, v = k.strip(), v.strip()
            if k:
                main_window.cookie_dict[k] = v


def check_im_logged_in_then(main_window, callback):
    """先判断 IM 是否已登录（document.cookie 含 unb），再执行 callback(logged_in: bool)。"""
    def on_result(js_result):
        try:
            doc = (js_result or "") if isinstance(js_result, str) else ""
            logged_in = "unb=" in doc or "unb" in main_window.cookie_dict
            callback(logged_in)
        except Exception:
            callback(False)
    try:
        v = main_window._current_webview() if hasattr(main_window, "_current_webview") and callable(main_window._current_webview) else None
        if v and v.page():
            v.page().runJavaScript("document.cookie", on_result)
        else:
            on_result("")
    except Exception:
        on_result("")


def _auth_passed_for_cookie(main_window) -> bool:
    """鉴权第一道门：当前用户已登录（uid 在内存）则允许加载 cookie。uid 对应本地浏览器，cookie 从浏览器取，不查库。"""
    try:
        import auth_local
        u = auth_local.get_current_user()
        return bool(u and u.get("user_id"))
    except Exception:
        return False


def get_cookie_store_then(main_window, callback, quiet=False):
    """从 CookieStore 拉全量（含 HttpOnly），延迟后执行 callback。鉴权不通过则不加载 cookie。"""
    if not _auth_passed_for_cookie(main_window):
        callback()
        return
    store = None
    try:
        profile = getattr(main_window, "_browser_profile", None)
        if profile:
            store = profile.cookieStore()
    except Exception:
        pass
    if not store:
        refresh_cookie(main_window)
        callback()
        return
    store.loadAllCookies()
    QTimer.singleShot(700, lambda: after_cookie_store_loaded(main_window, callback, quiet))


def after_cookie_store_loaded(main_window, callback, quiet):
    """CookieStore 拉取后，再合并 document.cookie，再执行 callback。"""
    def on_doc_cookie(js_result):
        try:
            parse_document_cookie(main_window, js_result if isinstance(js_result, str) else "")
        except Exception:
            pass
        refresh_cookie(main_window)
        if main_window.cookie_str and not quiet:
            keys = list(main_window.cookie_dict.keys())
            main_window._log(f"【Cookie 全量取得】共 {len(main_window.cookie_dict)} 个，字段: {keys}")
        callback()
    try:
        v = main_window._current_webview() if hasattr(main_window, "_current_webview") and callable(main_window._current_webview) else None
        if v and v.page():
            v.page().runJavaScript("document.cookie", on_doc_cookie)
        else:
            on_doc_cookie("")
    except Exception:
        on_doc_cookie("")


def _parse_doc_cookie_to_dict(doc_cookie: str) -> dict:
    """解析 document.cookie 字符串为 dict，不修改 main_window。"""
    d = {}
    if not doc_cookie or not isinstance(doc_cookie, str):
        return d
    for part in doc_cookie.split(";"):
        part = part.strip()
        if "=" in part:
            k, v = part.split("=", 1)
            k, v = k.strip(), v.strip()
            if k:
                d[k] = v
    return d


def get_web_cookie_then_for_tab(main_window, im_index: int, callback):
    """从指定 tab 的 webview 读取 document.cookie，只写回该 tab 的 _im_users[im_index].cookie_dict，
    避免异步回调时 _current_im_index 已变导致把 A 的 cookie 写到 B 的槽位。若当前选中的仍是该 tab 则同时更新 main_window.cookie_dict。"""
    if not _auth_passed_for_cookie(main_window):
        callback()
        return
    users = getattr(main_window, "_im_users", None) or []
    if im_index < 0 or im_index >= len(users):
        callback()
        return
    v = main_window._webview_at_index(im_index) if hasattr(main_window, "_webview_at_index") and callable(main_window._webview_at_index) else None

    def on_result(js_result):
        try:
            parsed = _parse_doc_cookie_to_dict(js_result if isinstance(js_result, str) else "")
        except Exception:
            parsed = {}
        # 只写回发起读取时对应的 tab，绝不使用回调时的 _current_im_index
        users2 = getattr(main_window, "_im_users", None) or []
        if 0 <= im_index < len(users2):
            users2[im_index]["cookie_dict"] = dict(parsed)
        # 仅当当前选中的仍是该 tab 时，才更新主窗口的 cookie_dict，避免覆盖成别家
        bar = getattr(main_window, "_im_tab_bar", None)
        cur = bar.currentIndex() if bar is not None and hasattr(bar, "currentIndex") else getattr(main_window, "_current_im_index", im_index)
        plus_index = bar.count() - 1 if bar is not None and hasattr(bar, "count") else -1
        if cur == im_index and cur != plus_index and 0 <= cur < len(users2):
            main_window.cookie_dict = dict(parsed)
            refresh_cookie(main_window)
        if parsed and hasattr(main_window, "_log") and callable(main_window._log):
            keys = list(parsed.keys())
            main_window._log(f"【Cookie 按 tab %s 取得】共 {len(parsed)} 个，字段: {keys}" % im_index)
        callback()

    try:
        if v and v.page():
            v.page().runJavaScript("document.cookie", on_result)
        else:
            on_result("")
    except Exception:
        on_result("")
    return


def get_web_cookie_then(main_window, callback):
    """从网页读取最新 document.cookie：先同步取当前 tab 下标，再只从该 tab 读、只写回该 tab，避免串店。"""
    if not _auth_passed_for_cookie(main_window):
        callback()
        return
    # 同步捕获「当前 tab」下标，后续异步回调只写回此下标，绝不使用回调时的 _current_im_index
    im_index = 0
    bar = getattr(main_window, "_im_tab_bar", None)
    users = getattr(main_window, "_im_users", None) or []
    if bar is not None and hasattr(bar, "currentIndex") and users:
        cur = bar.currentIndex()
        plus_index = bar.count() - 1 if hasattr(bar, "count") else -1
        if 0 <= cur < len(users) and cur != plus_index:
            im_index = cur
        else:
            im_index = getattr(main_window, "_current_im_index", 0)
    else:
        im_index = getattr(main_window, "_current_im_index", 0)
    if im_index < 0 or im_index >= len(users):
        im_index = 0
    get_web_cookie_then_for_tab(main_window, im_index, callback)


def need_cookie(main_window):
    """检查 Cookie 是否可用；无 Cookie 时弹窗并返回 False。"""
    refresh_cookie(main_window)
    if main_window.cookie_str:
        main_window._log(f"使用当前 Cookie 共 {len(main_window.cookie_dict)} 个")
    if not main_window.cookie_str:
        QMessageBox.warning(main_window, "提示", "请先在浏览器内扫码登录闲鱼，等待页面加载后再点「获取商品详情」「订单详情」「买到的/我卖出的」「店铺商品列表」或「发货」。")
        return False
    return True
