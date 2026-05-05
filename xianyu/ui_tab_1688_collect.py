#!/usr/bin/env python3
"""
1688 采集标签页：内嵌 1688 搜索页 + 设置采集功能区（与图2一致）。
页面打开 https://s.1688.com/selloffer/offer_search.htm，下方为采集条件与采集设置面板。
Cookie 持久化到 .browser_data/1688_storage，重启程序后无需重复登录。
点击「加入队列」后「开始采集」仅从当前 1688 页面 DOM 链接解析商品 ID，不调用列表 API。
"""

import html
import json
import os
import random
import re
import sys
import queue
import tempfile
import threading
import time
from urllib.parse import quote, urlparse, parse_qs, urlencode, urlunparse
from urllib.request import urlopen, Request

from PyQt6.QtCore import QTimer, QObject, pyqtSignal, QThread
from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton, QTextEdit, QMessageBox,
    QTableWidget, QTableWidgetItem, QHeaderView, QAbstractItemView,
    QCheckBox, QFrame, QSplitter, QScrollArea, QSizePolicy, QFileDialog, QComboBox,
    QDialog, QListWidget, QListWidgetItem,
)
from PyQt6.QtCore import Qt, QUrl
from PyQt6.QtGui import QCloseEvent, QTextCursor


class _1688WorkerBridge(QObject):
    """用于从子线程向主线程发日志和任务结束，子线程里 emit 后槽会在主线程执行。"""
    log_msg = pyqtSignal(str)
    task_done = pyqtSignal(object, str, object)  # task, keyword, on_done

try:
    from PyQt6.QtWebEngineWidgets import QWebEngineView
    from PyQt6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile
except ImportError:
    QWebEngineView = None
    QWebEnginePage = None
    QWebEngineProfile = None

# 1688 搜索页（抓包为 .htm）
URL_1688_SEARCH = "https://s.1688.com/selloffer/offer_search.htm"
SPM_1688 = "a26352.13672862.searchbox.0"
# 排除关键字按登录用户存 system_settings，key = 1688_exclude_keywords_{username}
KEY_1688_EXCLUDE_KEYWORDS_PREFIX = "1688_exclude_keywords_"
# 各页面功能说明存 system_settings，key = page_help_{page_id}，如 page_help_1688_collect
PAGE_HELP_KEY_1688_COLLECT = "page_help_1688_collect"


def _parse_1688_pause_range(text: str) -> tuple:
    """解析「条暂停」输入：'30-40' -> (30, 40)，'20' -> (20, 20)。返回 (min_sec, max_sec)。"""
    raw = (text or "").strip()
    if not raw:
        return 20, 20
    if "-" in raw:
        parts = raw.split("-", 1)
        try:
            a = max(0, min(600, int(parts[0].strip())))
            b = max(0, min(600, int(parts[1].strip())))
            return (min(a, b), max(a, b))
        except (TypeError, ValueError):
            return 20, 20
    try:
        s = max(0, min(600, int(raw)))
        return s, s
    except (TypeError, ValueError):
        return 20, 20


def _get_1688_db(main_window):
    """获取 DB 实例（与 1688 详情保存等逻辑一致），用于 system_settings 读写。"""
    db = None
    if hasattr(main_window, "get_current_db"):
        try:
            db = main_window.get_current_db()
        except Exception:
            pass
    if db is None:
        db = getattr(main_window, "db_manager", None)
    if db is None:
        db = getattr(main_window, "db", None)
    return db


def _1688_url_with_begin_page(base_url: str, page: int) -> str:
    """在 1688 搜索 URL 上设置或替换 beginPage 参数，用于多页采集。
    仅用正则替换 beginPage，不解析整段 query，避免 keywords 等参数被 parse_qs 用 UTF-8 解码、
    再 urlencode 后变成错误编码（1688 搜索关键字为 GBK，解码再编会乱码）。"""
    if not base_url or not isinstance(base_url, str):
        return base_url or ""
    try:
        page_val = str(max(1, int(page)))
        u = base_url.strip()
        if re.search(r"[?&]beginPage=", u):
            return re.sub(r"([?&])beginPage=\d+", r"\1beginPage=" + page_val, u, count=1)
        sep = "&" if "?" in u else "?"
        return u + sep + "beginPage=" + page_val
    except Exception:
        return base_url


def _is_1688_search_url(url_str: str) -> bool:
    """判断是否为 1688 搜索页 URL（含条件参数如 featurePair、beginPage 等）。"""
    if not url_str or not isinstance(url_str, str):
        return False
    u = url_str.strip()
    return ("s.1688.com" in u and "selloffer" in u) or ("offer_search" in u)


def _get_1688_webview(main_window):
    """返回主窗口上的 1688 采集 webview，不存在则返回 None。"""
    return getattr(main_window, "collect_1688_webview", None)


def _get_1688_search_url(main_window):
    """若当前 1688 采集页是搜索页，返回完整 URL；否则返回空字符串。"""
    webview = _get_1688_webview(main_window)
    if not webview or not hasattr(webview, "url"):
        return ""
    try:
        qurl = webview.url()
        url_str = qurl.toString() if qurl else ""
        return url_str if _is_1688_search_url(url_str) else ""
    except Exception:
        return ""


def _keyword_to_gbk_query(keyword: str) -> str:
    """关键字转 GBK 编码后的 query 字符串（如 沙发 -> %C9%B3%B7%A2）。"""
    try:
        return quote(keyword.encode("gbk"), safe="")
    except Exception:
        return quote(keyword, safe="", encoding="utf-8")


def _get_1688_page_stable_delay_ms(main_window) -> int:
    """从界面「页面稳定(秒)」读取打开搜索页后等待的延时，返回毫秒数，默认 6 秒，限制 1–60 秒。"""
    try:
        inp = getattr(main_window, "collect_1688_page_stable_sec_input", None)
        if inp is None:
            return 6000
        s = (inp.text() or "6").strip()
        sec = max(1, min(60, int(s)))
        return sec * 1000
    except Exception:
        return 6000


def _1688_storage_dir():
    """1688 Cookie/缓存持久化目录，与 .browser_data 一致。"""
    if getattr(sys, "frozen", False):
        root = os.path.dirname(sys.executable)
    else:
        root = os.path.dirname(os.path.abspath(__file__))
    return os.path.join(root, ".browser_data", "1688_storage")


def _1688_collected_dir():
    """1688 采集结果保存目录，仅用于 JSON 导出等；采集详情直接存数据库。"""
    if getattr(sys, "frozen", False):
        root = os.path.dirname(sys.executable)
    else:
        root = os.path.dirname(os.path.abspath(__file__))
    return os.path.join(root, "1688_collected")


# 1688 用桌面 UA，避免被识别为移动端；若曾用过手机 UA，旧缓存/Cookie 可能导致仍显示手机版，可删 .browser_data/1688_storage 后重启
_UA_1688_DESKTOP = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/120.0.0.0 Safari/537.36"
)
# 用于 urllib Request 等 HTTP 请求的 UA（下载主图、临时文件等）
_UA_1688_HTTP = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/133.0.0.0 Safari/537.36"


def _create_1688_profile(main_window):
    """创建 1688 专用 Profile，Cookie 与缓存持久化；固定桌面 UA 保证打开为 PC 页。"""
    if QWebEngineProfile is None:
        return None
    profile = QWebEngineProfile("1688_collect", main_window)
    profile.setHttpUserAgent(_UA_1688_DESKTOP)
    storage_base = _1688_storage_dir()
    try:
        os.makedirs(storage_base, exist_ok=True)
    except Exception:
        storage_base = None
    if storage_base:
        profile.setPersistentStoragePath(os.path.join(storage_base, "storage"))
        profile.setCachePath(os.path.join(storage_base, "cache"))
    profile.setPersistentCookiesPolicy(QWebEngineProfile.PersistentCookiesPolicy.ForcePersistentCookies)
    profile.setHttpCacheType(QWebEngineProfile.HttpCacheType.DiskHttpCache)
    return profile


class _1688PopupWindow(QWidget):
    """点击「新窗口打开」时弹出的独立窗口，内嵌一个 WebView。"""
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("1688 - 新窗口")
        self.setMinimumSize(800, 600)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        # 独立窗口，不嵌在父窗口内；置顶便于用户看到
        self.setWindowFlags(
            Qt.WindowType.Window
            | Qt.WindowType.WindowStaysOnTopHint
        )
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self._webview = QWebEngineView(self) if QWebEngineView else None
        if self._webview:
            layout.addWidget(self._webview)

    def setPage(self, page):
        if self._webview and page:
            self._webview.setPage(page)

    def closeEvent(self, event: QCloseEvent):
        if getattr(self, "_popups_list", None) is not None and self in self._popups_list:
            try:
                self._popups_list.remove(self)
            except ValueError:
                pass
        super().closeEvent(event)


class _1688WebPage(QWebEnginePage if QWebEnginePage else object):
    """新窗口请求（如 target="_blank"）时在当前窗口打开，不弹新窗。"""
    def __init__(self, profile, webview_ref, popups_list=None):
        if QWebEnginePage is None:
            raise RuntimeError("QWebEnginePage not available")
        super().__init__(profile, webview_ref)
        self._webview_ref = webview_ref
        self._popups_list = popups_list if popups_list is not None else []

    def createWindow(self, window_type):
        # 返回当前 page，让新链接在当前窗口加载，不创建弹窗
        return self


def _log_1688(main_window, msg: str):
    """写入 1688 采集页日志。新内容插入到顶部，最新在上、旧的在下的倒序显示。"""
    if getattr(main_window, "collect_1688_result", None):
        te = main_window.collect_1688_result
        c = te.textCursor()
        c.movePosition(QTextCursor.MoveOperation.Start)
        te.setTextCursor(c)
        te.insertPlainText((msg or "").strip() + "\n")
        c.movePosition(QTextCursor.MoveOperation.Start)
        te.setTextCursor(c)
    if getattr(main_window, "_log", None):
        main_window._log(msg)


def _js_get_keyword_from_search_url():
    """在 1688 搜索页内执行：先从 URL 取 keywords 参数，若无则从页面搜索框取值，返回当前搜索关键字。"""
    return r"""(function(){
        var kw = '';
        var s = (location.search || '');
        var m = s.match(/[?&]keywords=([^&]*)/i);
        if (m && m[1]) {
            try { kw = decodeURIComponent(m[1].replace(/\+/g, ' ')).trim(); } catch(e) {}
        }
        if (!kw) {
            var sel = document.querySelector('input[name="keywords"]') ||
                document.querySelector('input[placeholder*="关键词"]') ||
                document.querySelector('input[placeholder*="搜索"]') ||
                document.querySelector('.search-keyword') ||
                document.querySelector('#search-keyword') ||
                document.querySelector('[class*="searchbox"] input[type="text"]') ||
                document.querySelector('input[type="text"]');
            if (sel && sel.value) kw = (sel.value || '').trim();
        }
        return kw || '';
    })();"""


def _db_update_1688_task_status(main_window, task: dict, status: str):
    """更新 1688 任务在持久化表中的状态（running/done/failed）。"""
    db = getattr(main_window, "db", None)
    if db and task.get("id") is not None:
        try:
            db.update_collect_1688_task_status(task["id"], status)
        except Exception:
            pass


def _apply_1688_tasks_to_table(main_window, tasks: list):
    """将 1688 任务列表填入表格"""
    table = getattr(main_window, "collect_1688_task_table", None)
    if not table:
        return
    status_text = {"pending": "正在排队", "running": "正在执行", "done": "采集完成", "failed": "失败"}
    table.setUpdatesEnabled(False)
    try:
        table.setRowCount(len(tasks))
        for row, t in enumerate(tasks):
            table.setItem(row, 0, QTableWidgetItem(str(t.get("id", ""))))
            table.setItem(row, 1, QTableWidgetItem(t.get("keyword", "")))
            table.setItem(row, 2, QTableWidgetItem((t.get("collector_username") or "").strip() or ""))
            table.setItem(row, 3, QTableWidgetItem(str(t.get("max_pages", 1))))
            every = t.get("pause_every", "15")
            pause = t.get("pause", "30-40")
            table.setItem(row, 4, QTableWidgetItem(f"每{every}条 {pause}秒"))
            status = t.get("status", "pending")
            table.setItem(row, 5, QTableWidgetItem(status_text.get(status, status)))
            table.setItem(row, 6, QTableWidgetItem(t.get("edge_publish", "") or "-"))
            created_at = (t.get("created_at") or "").strip()
            table.setItem(row, 7, QTableWidgetItem(created_at[:19] if created_at else "-"))
            table.setItem(row, 8, QTableWidgetItem(t.get("filter_condition", "") or ""))
    finally:
        table.setUpdatesEnabled(True)


def _on_1688_add_queue(main_window):
    """加入队列：将当前关键字或当前 1688 搜索页加入本地任务列表。若在 1688 搜索页则从页面取关键字或 URL。"""
    # 当前版本无关键字输入框，仅支持「当前 1688 搜索页」加入一条任务
    search_url = _get_1688_search_url(main_window)
    webview = _get_1688_webview(main_window)
    page = webview.page() if webview and hasattr(webview, "page") else None
    if search_url and page is not None:

        def on_js_result(result):
            kw = (result.toString() if hasattr(result, "toString") else str(result or "")).strip()
            if kw and kw not in ("null", "undefined", ""):
                keyword_from_js = kw
            else:
                keyword_from_js = "带条件搜索"
            _do_1688_add_queue_with_keyword(main_window, keyword_from_js, search_url)

        page.runJavaScript(_js_get_keyword_from_search_url(), on_js_result)
        return
    QMessageBox.warning(
        main_window,
        "提示",
        "请先在左侧 1688 采集区打开搜索页（输入关键字搜索后），再点「加入队列」；或使用「导入采集」批量添加关键字。",
    )


def _do_1688_add_queue_with_keyword(main_window, keyword: str, search_url: str = ""):
    """加入队列的实际逻辑，keyword 已确定；search_url 若为空则用关键字拼接。"""
    import time
    from auth_local import get_current_username
    username = get_current_username() or "admin"
    try:
        pages = max(1, min(100, int((main_window.collect_1688_pages_input.text() or "1").strip())))
    except (TypeError, ValueError):
        pages = 1
    every = (main_window.collect_1688_pause_every_input.text() or "15").strip()
    pause = (main_window.collect_1688_pause_input.text() or "30-40").strip()
    try:
        max_items = max(0, int((main_window.collect_1688_max_items_input.text() or "0").strip()))
    except (TypeError, ValueError):
        max_items = 0
    filter_cond = "-"
    if not search_url:
        kw_gbk = _keyword_to_gbk_query(keyword)
        search_url = f"{URL_1688_SEARCH}?keywords={kw_gbk}&spm={SPM_1688}"
    tasks = getattr(main_window, "_collect_1688_task_list", None) or []
    task_id = int(time.time() * 1000) + len(tasks)
    task = {
        "id": task_id,
        "keyword": keyword,
        "search_url": search_url,
        "collector_username": username,
        "max_pages": pages,
        "max_items": max_items,
        "pause_every": every,
        "pause": pause,
        "status": "pending",
        "edge_publish": "",
        "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "filter_condition": filter_cond,
    }
    tasks.append(task)
    db = getattr(main_window, "db", None)
    if db:
        try:
            task["id"] = db.insert_collect_1688_task(task)
        except Exception:
            pass
    main_window._collect_1688_task_list = tasks
    _apply_1688_tasks_to_table(main_window, tasks)
    _log_1688(main_window, f"[1688] 已加入队列: 关键字={keyword} 页数={pages} 暂停每{every}条 {pause}秒")


def _on_1688_import(main_window):
    """导入采集：弹窗输入多关键字加入队列（与商品采集一致）"""
    from PyQt6.QtWidgets import QDialog, QDialogButtonBox
    dlg = QDialog(main_window)
    dlg.setWindowTitle("导入关键字")
    layout = QVBoxLayout(dlg)
    layout.addWidget(QLabel("每行一个关键字，或空格分隔："))
    te = QTextEdit()
    te.setPlaceholderText("螺丝刀\n电焊机\n电锯")
    te.setMinimumHeight(120)
    layout.addWidget(te)
    bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
    bb.accepted.connect(dlg.accept)
    bb.rejected.connect(dlg.reject)
    layout.addWidget(bb)
    if dlg.exec() != QDialog.DialogCode.Accepted:
        return
    text = te.toPlainText().strip()
    if not text:
        return
    keywords = []
    for line in text.splitlines():
        for part in line.split():
            k = part.strip()
            if k:
                keywords.append(k)
    if not keywords:
        QMessageBox.warning(main_window, "提示", "未输入有效关键字")
        return
    tasks = getattr(main_window, "_collect_1688_task_list", None) or []
    import time
    from auth_local import get_current_username
    username = get_current_username() or "admin"
    try:
        pages = max(1, min(100, int((main_window.collect_1688_pages_input.text() or "1").strip())))
    except (TypeError, ValueError):
        pages = 1
    every = (main_window.collect_1688_pause_every_input.text() or "15").strip()
    pause = (main_window.collect_1688_pause_input.text() or "30-40").strip()
    try:
        max_items = max(0, int((main_window.collect_1688_max_items_input.text() or "0").strip()))
    except (TypeError, ValueError):
        max_items = 0
    filter_cond = "-"  # 1688 采集不使用闲鱼筛选条件
    db = getattr(main_window, "db", None)
    for kw in keywords:
        task_id = int(time.time() * 1000) + len(tasks)
        # 与「加入队列/读取浏览器」一致：用关键字拼接采集地址（与执行时拼法相同）
        kw_gbk = _keyword_to_gbk_query(kw)
        search_url = f"{URL_1688_SEARCH}?keywords={kw_gbk}&spm={SPM_1688}"
        task = {
            "id": task_id,
            "keyword": kw,
            "search_url": search_url,
            "collector_username": username,
            "max_pages": pages,
            "max_items": max_items,
            "pause_every": every,
            "pause": pause,
            "status": "pending",
            "edge_publish": "",
            "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "filter_condition": filter_cond,
        }
        tasks.append(task)
        if db:
            try:
                task["id"] = db.insert_collect_1688_task(task)
            except Exception:
                pass
    main_window._collect_1688_task_list = tasks
    _apply_1688_tasks_to_table(main_window, tasks)
    _log_1688(main_window, f"[1688] 导入 {len(keywords)} 个关键字已加入队列")


def _js_scroll_offer_list_to_bottom():
    """返回在 1688 页面内执行的 JS：将商品列表区域滚动到底，以触发懒加载，便于后续收集到全部商品链接。"""
    return """(function(){
        try {
            var list = document.querySelector('.feeds-wrapper[data-spm="offerlist"]') || document.querySelector('.space-common-offerlist') || document.querySelector('.col-feeds');
            if (list && list.scrollHeight > list.clientHeight) { list.scrollTop = list.scrollHeight; }
            var win = window;
            if (win.document.documentElement) {
                win.scrollTo(0, win.document.documentElement.scrollHeight);
            }
        } catch(e) {}
    })();"""


def _js_scroll_offer_list_to_fraction(fraction):
    """返回在 1688 页面内执行的 JS：将列表与窗口滚动到比例 position（0~1），用于分步滚动触发懒加载。"""
    return r"""(function(){
        var f = """ + str(min(1.0, max(0.0, fraction))) + r""";
        try {
            var list = document.querySelector('.feeds-wrapper[data-spm="offerlist"]') || document.querySelector('.space-common-offerlist') || document.querySelector('.col-feeds');
            if (list && list.scrollHeight > list.clientHeight) {
                list.scrollTop = (list.scrollHeight - list.clientHeight) * f;
            }
            var doc = document.documentElement;
            if (doc) {
                var maxScroll = (doc.scrollHeight - (window.innerHeight || doc.clientHeight));
                if (maxScroll > 0) window.scrollTo(0, maxScroll * f);
            }
        } catch(e) {}
    })();"""


# 分步滚动每步间隔（毫秒），给懒加载更多时间
_1688_LAZY_SCROLL_STEP_MS = 600


def _schedule_1688_lazy_load_then_collect(main_window, current_page, do_collect, stable_ms):
    """分步滚动以触发懒加载：多段比例滚动 + 二次回滚，间隔 600ms，让列表和图片尽量加载完后再采集。"""
    def run(scroll_fraction):
        current_page.runJavaScript(_js_scroll_offer_list_to_fraction(scroll_fraction), lambda _: None)

    def on_stable():
        _log_1688(main_window, f"[1688] 已滚动到底部，暂停 {stable_ms // 1000} 秒稳定后执行 JS 采集…")
        do_collect()

    step_ms = _1688_LAZY_SCROLL_STEP_MS
    # 先到底 → 30% → 60% → 90% → 底 → 再 50% → 底（模拟来回滚动，触发懒加载）
    _log_1688(main_window, "[1688] 分步滚动以触发懒加载（30% → 60% → 90% → 底 → 50% → 底）…")
    run(1.0)
    QTimer.singleShot(1 * step_ms, lambda: run(0.3))
    QTimer.singleShot(2 * step_ms, lambda: run(0.6))
    QTimer.singleShot(3 * step_ms, lambda: run(0.9))
    QTimer.singleShot(4 * step_ms, lambda: run(1.0))
    QTimer.singleShot(5 * step_ms, lambda: run(0.5))
    QTimer.singleShot(6 * step_ms, lambda: run(1.0))
    QTimer.singleShot(6 * step_ms + stable_ms, on_stable)


def _js_get_pageid_cookie_and_offer_ids():
    """返回在 1688 页面内执行的 JS：获取 pageId、cookie，以及从当前页链接解析出的真实商品 offerId 与标题（用于排除关键字过滤）。"""
    return """(function(){
        var d = window.data || {};
        var pageId = (d && (d.pageId || (d.pageMessage && d.pageMessage.pageId))) || '';
        var cookie = (typeof document.cookie === 'string') ? document.cookie : '';
        if (!pageId && document.documentElement) {
            try { pageId = (document.documentElement.outerHTML || '').match(/["']pageId["']\\s*:\\s*["']([^"']+)["']/); pageId = pageId ? pageId[1] : ''; } catch(e) {}
        }
        var offerIdsFromPage = [];
        var offerTitlesFromPage = [];
        try {
            var links = document.querySelectorAll('a[href*="offerId="], a[href*="/offer/"][href*=".html"]');
            var seen = {};
            for (var i = 0; i < links.length; i++) {
                var link = links[i];
                var href = (link.getAttribute('href') || '').trim();
                var id = null;
                var m = href.match(/[?&]offerId=([0-9]+)/);
                if (m) id = m[1];
                if (!id) { m = href.match(/\\/offer\\/(\\d+)\\.html/); if (m) id = m[1]; }
                if (id && id.length >= 10 && !seen[id]) {
                    seen[id] = true;
                    offerIdsFromPage.push(id);
                    var title = (link.getAttribute('title') || '').trim();
                    if (!title && link.closest) {
                        var card = link.closest('[class*="card"],[class*="item"],[class*="offer"],[class*="Card"],[class*="Offer"]');
                        if (card) {
                            var tEl = card.querySelector('.offer-title-row .title-text, .offer-title-row .title-text div');
                            if (tEl && tEl.textContent) title = tEl.textContent.trim();
                            if (!title) {
                                tEl = card.querySelector('[class*="title"],[class*="subject"],.text');
                                if (tEl && tEl.textContent) title = tEl.textContent.trim();
                            }
                        }
                    }
                    if (!title && link.textContent) title = link.textContent.trim().substring(0, 200);
                    offerTitlesFromPage.push(title || '');
                }
            }
        } catch(e) {}
        return JSON.stringify({ pageId: String(pageId || ''), cookie: cookie, offerIdsFromPage: offerIdsFromPage, offerTitlesFromPage: offerTitlesFromPage });
    })();"""


def _js_extract_1688_detail_page():
    """返回在 1688 PC 详情页(detail.1688.com/offer/xxx.html)内执行的 JS：从 window.context/__INIT_DATA__ 与 DOM 局部采集商品详情（含 skuSelectionHtml、skuProps、skuMap），返回单条铺货用 JSON 字符串。"""
    return r"""(function(){
        var m = (location.href || '').match(/\/offer\/(\d+)\.html/);
        var offerId = m ? m[1] : null;
        var subject = (document.title || '').replace(/\s*[-|]\s*阿里巴巴.*$/i,'').replace(/\s*[-|]\s*1688.*$/i,'').trim();
        var mainImage=[], offerImgList=[], detailUrl='', skuList=[], pieceWeightScale=null, categoryId=null, topCategoryId=null, price='', loc='', productAttributes=null;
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
                if (data.shippingServices && data.shippingServices.fields && data.shippingServices.fields.location) loc = String(data.shippingServices.fields.location);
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
                    productAttributes = data.detailDescription.offerDetail.featureAttributes.map(function(a){ return { name: a.name, value: a.value, values: a.values }; });
                }
                if ((!productAttributes || productAttributes.length === 0) && data.Root && data.Root.fields && data.Root.fields.dataJson) {
                    var dd = data.Root.fields.dataJson.detailDescription;
                    if (dd && dd.offerDetail && Array.isArray(dd.offerDetail.featureAttributes)) {
                        productAttributes = dd.offerDetail.featureAttributes.map(function(a){ return { name: a.name, value: a.value, values: a.values }; });
                    }
                }
                if (data.productPackInfo && data.productPackInfo.fields && data.productPackInfo.fields.pieceWeightScale && data.productPackInfo.fields.pieceWeightScale.pieceWeightScaleInfo) {
                    var arr = data.productPackInfo.fields.pieceWeightScale.pieceWeightScaleInfo;
                    if (Array.isArray(arr)) { pieceWeightScale = { pieceWeightScaleInfo: arr.slice() }; skuList = arr.slice(); }
                }
            }
            if (offerImgList.length === 0 && window.__INIT_DATA && window.__INIT_DATA.data) {
                for (var k in window.__INIT_DATA.data) {
                    if (window.__INIT_DATA.data[k] && window.__INIT_DATA.data[k].data && Array.isArray(window.__INIT_DATA.data[k].data.offerImgList)) {
                        offerImgList = window.__INIT_DATA.data[k].data.offerImgList.slice();
                        break;
                    }
                }
            }
        } catch(e) {}
        if (offerImgList.length === 0) try {
            var galleryImgs = document.querySelectorAll('.module-od-picture-gallery .od-gallery-list img.preview-img, .od-gallery-list img.ant-image-img[src], .od-gallery-list img[src]');
            for (var gi = 0; gi < galleryImgs.length; gi++) {
                var s = galleryImgs[gi].src || galleryImgs[gi].getAttribute('src');
                if (s && s.indexOf('http') === 0 && offerImgList.indexOf(s) === -1) offerImgList.push(s);
            }
            if (offerImgList.length === 0) {
                var covers = document.querySelectorAll('.od-scroller-item .v-image-cover[style*="background-image"]');
                for (var ci = 0; ci < covers.length; ci++) {
                    var style = covers[ci].getAttribute('style') || '';
                    var urlM = style.match(/url\s*\(\s*["']?([^"')]+)["']?\s*\)/);
                    if (urlM && urlM[1] && urlM[1].indexOf('http') === 0 && urlM[1] !== 'undefined' && offerImgList.indexOf(urlM[1]) === -1) offerImgList.push(urlM[1]);
                }
            }
            if (mainImage.length === 0 && offerImgList.length) mainImage = offerImgList.slice();
        } catch(e2) {}
        if (!loc) try {
            var locEl = document.querySelector('#shippingServices .location, [data-module="od_shipping_services"] .location');
            if (locEl && locEl.textContent) loc = (locEl.textContent || '').trim();
        } catch(e2) {}
        var skuSelectionHtml = '';
        try {
            var root = document.getElementById('skuSelection') || document.querySelector('[data-module="od_sku_selection"]') || document.querySelector('.module-od-sku-selection');
            if (root) skuSelectionHtml = root.outerHTML || '';
        } catch(e) {}
        var skuProps = [], skuMap = [];
        try {
            var biz = null;
                if (ctx && ctx.result && ctx.result.data) {
                    var data = ctx.result.data;
                    for (var k in data) {
                        if (data[k] && data[k].skuSelectorBizModel) { biz = data[k].skuSelectorBizModel; break; }
                        if (data[k] && data[k].fields && data[k].fields.skuSelectorBizModel) { biz = data[k].fields.skuSelectorBizModel; break; }
                    }
                }
                if (!biz && window.__INIT_DATA__ && window.__INIT_DATA__.data) {
                    for (var k in window.__INIT_DATA__.data) {
                        var v = window.__INIT_DATA__.data[k] && window.__INIT_DATA__.data[k].data;
                        if (v && v.skuSelectorBizModel) { biz = v.skuSelectorBizModel; break; }
                    }
                }
                if (biz) {
                    if (biz.skuProps && Array.isArray(biz.skuProps)) skuProps = biz.skuProps;
                    var sel = biz.skuSelectorModel;
                    if (sel && Array.isArray(sel.skuMap)) skuMap = sel.skuMap;
                    else if (biz.skuInfoMap && typeof biz.skuInfoMap === 'object') skuMap = Object.keys(biz.skuInfoMap).map(function(k){ var v = biz.skuInfoMap[k]; var c = {}; for (var p in v) c[p] = v[p]; c.specAttrs = c.specAttrs || k; return c; });
                }
            var data = ctx && ctx.result && ctx.result.data ? ctx.result.data : null;
            if (data && data.Root && data.Root.fields && data.Root.fields.dataJson) {
                var dataJson = data.Root.fields.dataJson;
                var fullSkuMap = [];
                if (dataJson.skuModel && dataJson.skuModel.skuInfoMap && typeof dataJson.skuModel.skuInfoMap === 'object') {
                    var infoMap = dataJson.skuModel.skuInfoMap;
                    for (var key in infoMap) { if (!infoMap.hasOwnProperty(key)) continue;
                        var v = infoMap[key];
                        var item = { specAttrs: key };
                        if (v.skuId != null) item.skuId = v.skuId;
                        if (v.price != null) item.price = v.price;
                        if (v.discountPrice != null) item.discountPrice = v.discountPrice;
                        if (v.canBookCount != null) { item.canBookCount = v.canBookCount; item.stockText = v.canBookCount + '\u4ef6'; }
                        else if (v.stock != null) { item.stock = v.stock; item.stockText = (v.stock + '\u4ef6'); }
                        for (var p in v) if (v.hasOwnProperty(p) && !item.hasOwnProperty(p)) item[p] = v[p];
                        fullSkuMap.push(item);
                    }
                }
                if (fullSkuMap.length === 0 && dataJson.detailDescription && dataJson.detailDescription.tradeModel && Array.isArray(dataJson.detailDescription.tradeModel.skuMap)) {
                    var arr = dataJson.detailDescription.tradeModel.skuMap;
                    for (var i = 0; i < arr.length; i++) {
                        var v = arr[i];
                        var item = {};
                        for (var p in v) item[p] = v[p];
                        if (item.specAttrs == null && v.specAttrsText != null) item.specAttrs = v.specAttrsText;
                        if (v.canBookCount != null && item.stockText == null) item.stockText = v.canBookCount + '\u4ef6';
                        fullSkuMap.push(item);
                    }
                }
                if (fullSkuMap.length > 0) skuMap = fullSkuMap;
            }
        } catch(e) {}
        if ((!productAttributes || productAttributes.length === 0)) try {
            var attrRoot = document.getElementById('productAttributes') || document.querySelector('[data-module="od_product_attributes"]');
            if (attrRoot) {
                var rows = attrRoot.querySelectorAll('.ant-descriptions-row');
                var list = [];
                for (var i = 0; i < rows.length; i++) {
                    var cells = rows[i].querySelectorAll('th.ant-descriptions-item-label, td.ant-descriptions-item-content');
                    for (var j = 0; j < cells.length - 1; j += 2) {
                        var name = (cells[j] && (cells[j].textContent || '').trim()) || '';
                        var val = (cells[j+1] && (cells[j+1].textContent || '').trim()) || '';
                        if (name) list.push({ name: name, value: val, values: val ? [val] : [] });
                    }
                }
                if (list.length) productAttributes = list;
            }
        } catch(e) {}
        var attrBlocklist = ['主要下游平台','主要销售地区','有可授权的自有品牌','是否跨境出口专供货源'];
        if (productAttributes && productAttributes.length) {
            productAttributes = productAttributes.filter(function(a){ return a && a.name && attrBlocklist.indexOf((a.name || '').trim()) === -1; });
        }
        var detailDesc = '';
        try {
            if (ctx && ctx.result && ctx.result.data && ctx.result.data.detailDescription && ctx.result.data.detailDescription.offerDetail) {
                var od = ctx.result.data.detailDescription.offerDetail;
                if (od.detailContent) detailDesc = typeof od.detailContent === 'string' ? od.detailContent : JSON.stringify(od.detailContent);
                else if (od.content) detailDesc = typeof od.content === 'string' ? od.content : JSON.stringify(od.content);
                else if (od.description) detailDesc = typeof od.description === 'string' ? od.description : JSON.stringify(od.description);
            }
            if (!detailDesc && ctx && ctx.result && ctx.result.data) {
                var rootData = ctx.result.data;
                if (rootData.Root && rootData.Root.fields && rootData.Root.fields.dataJson && rootData.Root.fields.dataJson.detailDescription && rootData.Root.fields.dataJson.detailDescription.offerDetail) {
                    var od2 = rootData.Root.fields.dataJson.detailDescription.offerDetail;
                    if (od2.detailContent) detailDesc = typeof od2.detailContent === 'string' ? od2.detailContent : JSON.stringify(od2.detailContent);
                    else if (od2.content) detailDesc = typeof od2.content === 'string' ? od2.content : JSON.stringify(od2.content);
                }
            }
            if (!detailDesc) {
                var descEl = document.querySelector('#desc-lazyload-container, [data-module="od_detail_desc"], .mod-detail-desc, .detail-desc, .desc-content, .od-collapse-module .collapse-body .html-description, .od-collapse-module .collapse-body v-detail-k, v-detail-k.html-description');
                if (descEl) {
                    detailDesc = (descEl.innerHTML || descEl.textContent || '').trim();
                    if (!detailDesc && descEl.shadowRoot) detailDesc = (descEl.shadowRoot.innerHTML || descEl.shadowRoot.textContent || '').trim();
                }
                if (!detailDesc) {
                    var bodyEl = document.querySelector('.od-collapse-module .collapse-body');
                    if (bodyEl) detailDesc = (bodyEl.innerHTML || bodyEl.textContent || '').trim();
                }
                if (!detailDesc) {
                    var iframe = document.querySelector('.od-collapse-module iframe, .collapse-body iframe, #desc-lazyload-container iframe');
                    if (iframe && iframe.contentDocument && iframe.contentDocument.body) {
                        try { detailDesc = (iframe.contentDocument.body.innerHTML || iframe.contentDocument.body.textContent || '').trim(); } catch(e) {}
                    }
                }
            }
        } catch(e) {}
        var videoUrls = [];
        try {
            var vidSel = document.querySelectorAll('video[src], source[src], .od-scroller-item a[href*=".mp4"], .od-scroller-item a[href*=".m3u8"], .od-scroller-item [data-video-url], .od-scroller-item [data-src*="video"], .module-od-picture-gallery a[href*=".mp4"], .module-od-picture-gallery a[href*=".m3u8"]');
            for (var vi = 0; vi < vidSel.length; vi++) {
                var v = vidSel[vi];
                var u = v.src || v.href || v.getAttribute('data-video-url') || v.getAttribute('data-src');
                if (u && typeof u === 'string' && u.indexOf('http') === 0 && videoUrls.indexOf(u) === -1) videoUrls.push(u);
            }
            var videoItems = document.querySelectorAll('.od-scroller-item .video-icon');
            for (var vj = 0; vj < videoItems.length; vj++) {
                var item = videoItems[vj].closest('.od-scroller-item');
                if (item) {
                    var link = item.querySelector('a[href]');
                    var dataUrl = item.getAttribute('data-video-url') || item.getAttribute('data-src') || (link && link.href);
                    if (dataUrl && videoUrls.indexOf(dataUrl) === -1) videoUrls.push(dataUrl);
                }
            }
            if (detailDesc) {
                var re = /(?:src|href)=["'](https?:\/\/[^"']*?(?:\.mp4|\.m3u8|\/video\/|video\.alicdn|\.video\.)[^"']*)["']/gi;
                var match;
                while ((match = re.exec(detailDesc)) !== null) {
                    var uu = match[1];
                    if (videoUrls.indexOf(uu) === -1) videoUrls.push(uu);
                }
            }
        } catch(e) {}
        var out = { offerId: offerId, subject: subject, mainImage: mainImage, offerImgList: offerImgList, detailUrl: detailUrl, skuSelectionHtml: skuSelectionHtml, productAttributes: productAttributes, price: price, location: loc, categoryId: categoryId, topCategoryId: topCategoryId };
        if (skuProps.length) out.skuProps = skuProps;
        if (skuMap.length) out.skuMap = skuMap;
        if (detailDesc) out.detailDesc = detailDesc;
        if (videoUrls.length) out.videoUrls = videoUrls;
        if (skuList.length) out.skuList = skuList;
        return JSON.stringify(out);
    })();"""


def _run_one_1688_search_task(main_window, task: dict, on_done):
    """执行一个 1688 搜索任务：若有 search_url 则用其打开并采集；否则用 keyword 拼 URL。仅从当前页 DOM 链接解析商品 ID。"""
    keyword = (task.get("keyword") or "").strip()
    max_pages = max(1, min(100, int(task.get("max_pages") or 1)))
    task_search_url = (task.get("search_url") or "").strip()
    if not keyword and not task_search_url:
        task["status"] = "failed"
        task["offer_ids"] = []
        _db_update_1688_task_status(main_window, task, "failed")
        _apply_1688_tasks_to_table(main_window, getattr(main_window, "_collect_1688_task_list", []))
        on_done()
        return
    if not keyword and task_search_url:
        keyword = "带条件搜索"  # 日志显示用
    profile = getattr(main_window, "collect_1688_profile", None)
    if not profile or not QWebEnginePage:
        _log_1688(main_window, "[1688] 无法执行：未找到 1688 Profile，请先打开 1688 采集页并登录 1688。")
        on_done()
        return
    keyword_gbk = _keyword_to_gbk_query(keyword) if keyword else ""
    # 执行时使用的搜索页 URL：优先任务里保存的带条件 URL，否则用关键字拼
    search_url = task_search_url if task_search_url else f"{URL_1688_SEARCH}?keywords={keyword_gbk}&spm={SPM_1688}"
    webview = _get_1688_webview(main_window)
    current_page = webview.page() if webview else None
    main_window._collect_1688_fetch_page = None

    def try_result(result):
        """将 JS 返回结果交给 _on_1688_js_result，仅根据页面解析的 offerIdsFromPage 处理。"""
        _on_1688_js_result(main_window, task, on_done, keyword, keyword_gbk, max_pages, result)

    _log_1688(main_window, f"[1688] 开始采集关键字「{keyword}」最多 {max_pages} 页…")
    task["status"] = "running"
    task["offer_ids"] = []
    task["_1688_current_page"] = 1
    task["_1688_search_base_url"] = search_url
    _db_update_1688_task_status(main_window, task, "running")
    _apply_1688_tasks_to_table(main_window, getattr(main_window, "_collect_1688_task_list", []))

    if not current_page:
        _log_1688(main_window, "[1688] 无法获取当前页面，请确保 1688 采集页已打开。")
        task["status"] = "failed"
        task["offer_ids"] = []
        _db_update_1688_task_status(main_window, task, "failed")
        _apply_1688_tasks_to_table(main_window, getattr(main_window, "_collect_1688_task_list", []))
        on_done()
        return

    current_url = ""
    try:
        qurl = current_page.url()
        current_url = qurl.toString() if qurl else ""
    except Exception:
        pass
    # 若任务带 search_url 且当前页不是该 URL，先打开带条件的搜索页再采集
    if task_search_url and current_url.strip() != task_search_url:
        _log_1688(main_window, "[1688] 正在打开队列中的带条件搜索页…")
        def on_loaded(ok):
            try:
                current_page.loadFinished.disconnect(on_loaded)
            except Exception:
                pass
            if not ok:
                _log_1688(main_window, "[1688] 带条件搜索页加载失败。")
                task["status"] = "failed"
                task["offer_ids"] = []
                _db_update_1688_task_status(main_window, task, "failed")
                _apply_1688_tasks_to_table(main_window, getattr(main_window, "_collect_1688_task_list", []))
                on_done()
                return
            stable_ms = _get_1688_page_stable_delay_ms(main_window)
            _log_1688(main_window, "[1688] 加载完成，暂停 2 秒后分步滚动触发懒加载…")
            def after_scroll():
                def do_collect():
                    current_page.runJavaScript(_js_get_pageid_cookie_and_offer_ids(), try_result)
                _schedule_1688_lazy_load_then_collect(main_window, current_page, do_collect, stable_ms)
            QTimer.singleShot(2000, after_scroll)
        current_page.loadFinished.connect(on_loaded)
        webview.setUrl(QUrl(_1688_url_with_begin_page(task_search_url, 1)))
        return

    task["_1688_search_base_url"] = task.get("_1688_search_base_url") or _1688_url_with_begin_page(current_url or search_url, 1)
    stable_ms = _get_1688_page_stable_delay_ms(main_window)
    _log_1688(main_window, "[1688] 当前页加载完成，暂停 2 秒后分步滚动触发懒加载…")
    def after_scroll_current():
        def do_collect_current():
            current_page.runJavaScript(_js_get_pageid_cookie_and_offer_ids(), try_result)
        _schedule_1688_lazy_load_then_collect(main_window, current_page, do_collect_current, stable_ms)
    QTimer.singleShot(2000, after_scroll_current)


def _on_1688_js_result(main_window, task, on_done, keyword, keyword_gbk, max_pages, result):
    """处理 runJavaScript 返回结果：使用 offerIdsFromPage；若配置了排除关键字则按标题过滤。"""
    offer_ids_from_page = []
    offer_titles_from_page = []
    try:
        if result is not None:
            raw = result if isinstance(result, str) else str(result)
            if raw and raw != "null" and raw != "undefined":
                obj = result if isinstance(result, dict) else None
                if obj is None and isinstance(raw, str) and raw.strip().startswith("{"):
                    obj = json.loads(raw)
                if isinstance(obj, dict):
                    raw_list = obj.get("offerIdsFromPage")
                    if isinstance(raw_list, list):
                        offer_ids_from_page = [str(x) for x in raw_list if x and len(str(x)) >= 10]
                    titles_list = obj.get("offerTitlesFromPage")
                    if isinstance(titles_list, list):
                        offer_titles_from_page = [str(t) for t in titles_list]
    except Exception as e:
        _log_1688(main_window, f"[1688] 解析页面数据异常: {e}")
    # 排除关键字过滤：按当前登录用户从数据库读取，标题包含任一关键字的商品不采集
    exclude_keywords = [k for k in _get_1688_exclude_keywords_for_current_user(main_window) if (k or "").strip()]
    if exclude_keywords and offer_ids_from_page:
        if len(offer_titles_from_page) != len(offer_ids_from_page):
            offer_titles_from_page = [""] * len(offer_ids_from_page)
        filtered = []
        dropped = 0
        for i, oid in enumerate(offer_ids_from_page):
            tit = offer_titles_from_page[i] if i < len(offer_titles_from_page) else ""
            if any((kw in tit) for kw in exclude_keywords):
                dropped += 1
                continue
            filtered.append(oid)
        if dropped > 0:
            _log_1688(main_window, f"[1688] 排除关键字过滤：丢弃 {dropped} 条（标题含 {exclude_keywords}），保留 {len(filtered)} 条。")
        offer_ids_from_page = filtered
    # 多页采集：按「每页采集」上限取当前页 ID，累积后未到 max_pages 则加载下一页（修改 URL beginPage）
    cur = task.get("_1688_current_page", 1)
    max_items = max(0, int(task.get("max_items") or 0))
    page_ids = offer_ids_from_page[:max_items] if max_items > 0 else offer_ids_from_page
    all_ids = list(task.get("offer_ids") or [])
    all_ids.extend(page_ids)
    task["offer_ids"] = all_ids
    if max_items > 0 and len(offer_ids_from_page) > max_items:
        _log_1688(main_window, f"[1688] 第 {cur} 页本页 {len(offer_ids_from_page)} 条，按每页上限取 {len(page_ids)} 条，累计 {len(all_ids)} 条。")
    else:
        _log_1688(main_window, f"[1688] 第 {cur} 页解析到 {len(page_ids)} 条，累计 {len(all_ids)} 条。")
    if cur >= max_pages:
        if getattr(main_window, "_collect_1688_fetch_page", None):
            main_window._collect_1688_fetch_page = None
        if not all_ids:
            task["status"] = "failed"
            task["offer_ids"] = []
            _db_update_1688_task_status(main_window, task, "failed")
            if getattr(main_window, "_collect_1688_fetch_page", None):
                main_window._collect_1688_fetch_page = None
            _apply_1688_tasks_to_table(main_window, getattr(main_window, "_collect_1688_task_list", []))
            _log_1688(main_window, "[1688] 无法从页面解析到商品链接，请确保在 1688 搜索页并已登录。")
            on_done()
            return
        _finish_1688_task(main_window, task, keyword, on_done)
        return
    next_page = cur + 1
    # 未到 max_pages 且（本页有 ID 或已在采第 2+ 页）则加载下一页；第一页 0 条时交给下方「无链接则打开搜索页」
    if cur < max_pages and (all_ids or cur > 1):
        task["_1688_current_page"] = next_page
        webview = _get_1688_webview(main_window)
        current_page = webview.page() if webview else None
        if not current_page:
            _log_1688(main_window, f"[1688] 第 {next_page} 页无法加载，已按当前累计 {len(all_ids)} 条结束。")
            _finish_1688_task(main_window, task, keyword, on_done)
            return

        def go_next_page():
            # 不再依赖 loadFinished，1688 分页为局部刷新：滚动到 85% 附近，点击分页按钮，然后按稳定时间再做懒加载滚动+采集
            js_click = """
                (function() {
                    try {
                        var doc = document.scrollingElement || document.documentElement || document.body;
                        if (doc && doc.scrollHeight > 0) {
                            doc.scrollTop = doc.scrollHeight * 0.85;
                        }
                        var container = document.querySelector('.pagination-container') || document;
                        // 1. 优先点击「下一页」箭头
                        var nextArrow = container.querySelector('.fui-arrow.fui-next');
                        if (nextArrow && !nextArrow.classList.contains('fui-arrow-disabled')) {
                            nextArrow.click();
                            return 'clicked-next-arrow';
                        }
                        // 2. 退而求其次：按数字页码查找
                        var target = null;
                        var items = container.querySelectorAll('.fui-page-item');
                        var expected = '%s';
                        for (var i = 0; i < items.length; i++) {
                            var el = items[i];
                            var text = (el.textContent || el.innerText || '').trim();
                            if (text === expected) {
                                target = el;
                                break;
                            }
                        }
                        // 3. 仍没找到时，从当前高亮页的下一个兄弟节点尝试
                        if (!target) {
                            var cur = container.querySelector('.fui-current.fui-page-item');
                            if (cur && cur.nextElementSibling && cur.nextElementSibling.classList.contains('fui-page-item')) {
                                target = cur.nextElementSibling;
                            }
                        }
                        if (target) {
                            target.click();
                            return 'clicked-page-item';
                        }
                        return 'no-target';
                    } catch (e) {
                        return 'error';
                    }
                })();
            """ % str(next_page)

            def _after_click(status):
                status_str = str(status or "")
                if status_str not in ("clicked-next-arrow", "clicked-page-item"):
                    _log_1688(
                        main_window,
                        f"[1688] 第 {next_page} 页未找到可点击的分页按钮（status={status_str}），已按当前累计 {len(all_ids)} 条结束。"
                    )
                    _finish_1688_task(main_window, task, keyword, on_done)
                    return
                stable_ms = _get_1688_page_stable_delay_ms(main_window)
                _log_1688(main_window, "[1688] 已点击进入第 {} 页，暂停 2 秒后分步滚动触发懒加载…".format(next_page))

                def after_scroll_next():
                    def do_js():
                        current_page.runJavaScript(
                            _js_get_pageid_cookie_and_offer_ids(),
                            lambda res: _on_1688_js_result(main_window, task, on_done, keyword, keyword_gbk, max_pages, res),
                        )
                    _schedule_1688_lazy_load_then_collect(main_window, current_page, do_js, stable_ms)

                QTimer.singleShot(2000, after_scroll_next)

            current_page.runJavaScript(js_click, _after_click)

        _log_1688(main_window, "[1688] 本页采集完成，暂停 1 秒后点击分页进入下一页…")
        QTimer.singleShot(1000, go_next_page)
        return

    def _fail_no_links():
        task["status"] = "failed"
        task["offer_ids"] = []
        _db_update_1688_task_status(main_window, task, "failed")
        if getattr(main_window, "_collect_1688_fetch_page", None):
            main_window._collect_1688_fetch_page = None
        _apply_1688_tasks_to_table(main_window, getattr(main_window, "_collect_1688_task_list", []))
        _log_1688(main_window, "[1688] 无法从页面解析到商品链接，请确保在 1688 搜索页并已登录。")
        on_done()

    # 当前页没有商品链接（可能不在搜索结果页）：先打开队列中的搜索页，再从页面链接解析
    if not task.get("_1688_tried_dom_search"):
        webview = _get_1688_webview(main_window)
        current_page = webview.page() if webview else None
        if current_page:
            task["_1688_tried_dom_search"] = True
            search_url = (task.get("search_url") or "").strip() or f"{URL_1688_SEARCH}?keywords={keyword_gbk}&spm={SPM_1688}"
            _log_1688(main_window, f"[1688] 当前页无商品链接，正在打开搜索页并从链接解析真实商品 ID…")

            def on_search_loaded(ok):
                try:
                    current_page.loadFinished.disconnect(on_search_loaded)
                except Exception:
                    pass
                if not ok:
                    _log_1688(main_window, "[1688] 搜索页加载失败，无法从页面解析商品 ID。")
                    _fail_no_links()
                    return
                stable_ms = _get_1688_page_stable_delay_ms(main_window)
                _log_1688(main_window, "[1688] 搜索页加载完成，暂停 2 秒后分步滚动触发懒加载…")
                def after_scroll_search():
                    def do_js():
                        current_page.runJavaScript(
                            _js_get_pageid_cookie_and_offer_ids(),
                            lambda res: _on_1688_js_result(main_window, task, on_done, keyword, keyword_gbk, max_pages, res),
                        )
                    _schedule_1688_lazy_load_then_collect(main_window, current_page, do_js, stable_ms)
                QTimer.singleShot(2000, after_scroll_search)

            current_page.loadFinished.connect(on_search_loaded)
            webview.setUrl(QUrl(_1688_url_with_begin_page(search_url, 1)))
            return
    # 已尝试过打开搜索页仍无链接，或无法获取 webview
    _fail_no_links()


def _run_next_1688_queue_task_after_detail_done(main_window):
    """详情采集并保存数据库完成后调用：执行下一队列任务（若有），否则打日志队列全部执行完毕。"""
    cb = getattr(main_window, "_collect_1688_queue_on_detail_done", None)
    setattr(main_window, "_collect_1688_queue_on_detail_done", None)
    if callable(cb):
        QTimer.singleShot(0, cb)


def _finish_1688_task(main_window, task, keyword, on_done):
    """主线程：本关键字 ID 采集结束。若有商品 ID 则 1.5 秒后自动开始详情采集，详情采完并保存数据库后再执行下一队列任务；无 ID 则直接执行下一任务。"""
    if getattr(main_window, "_collect_1688_fetch_page", None):
        main_window._collect_1688_fetch_page = None
    task["status"] = "done"
    _db_update_1688_task_status(main_window, task, "done")
    offer_ids = task.get("offer_ids") or []
    # 本批收集的 ID 先做一次去重（同批内可能多页/多关键词重复）
    before_dedup = len(offer_ids)
    offer_ids = list(dict.fromkeys(str(o).strip() for o in offer_ids if o and str(o).strip()))
    if before_dedup != len(offer_ids):
        _log_1688(main_window, f"[1688] 本批 ID 去重：{before_dedup} → {len(offer_ids)} 个。")
    max_items = max(0, int(task.get("max_items") or 0))
    _apply_1688_tasks_to_table(main_window, getattr(main_window, "_collect_1688_task_list", []))
    main_window._collect_1688_last_offer_ids = offer_ids
    main_window._collect_1688_max_items = 0
    _log_1688(main_window, f"[1688] 关键字「{keyword}」采集完成，共 {len(offer_ids)} 个商品 ID。")
    if offer_ids:
        _log_1688(main_window, f"[1688] 商品 ID（共 {len(offer_ids)} 个）: {', '.join(offer_ids)}")
    if not offer_ids:
        on_done()
        return
    # 有 ID：先做详情采集并保存库，完成后再执行下一队列任务；不在此处调用 on_done
    main_window._collect_1688_queue_on_detail_done = on_done
    _log_1688(main_window, "[1688] 1.5 秒后自动开始采集详情，本任务详情采完并保存后再执行下一队列任务。")
    QTimer.singleShot(1500, lambda: _on_1688_start_detail_collect(main_window))


def _on_1688_start(main_window):
    """开始采集：按队列执行 1688 搜索 API，拉取每个关键字的商品 ID 列表。"""
    tasks = getattr(main_window, "_collect_1688_task_list", None) or []
    pending = [t for t in tasks if t.get("status") == "pending"]
    if not pending:
        QMessageBox.information(main_window, "提示", "队列中无待执行任务，请先「导入采集」添加关键字")
        return

    def run_next():
        still = [t for t in tasks if t.get("status") == "pending"]
        if not still:
            _log_1688(main_window, "[1688] 队列全部执行完毕。")
            return
        _run_one_1688_search_task(main_window, still[0], run_next)

    run_next()


def _on_1688_pause(main_window):
    """暂停队列"""
    _log_1688(main_window, "[1688] 暂停队列（队列执行接入后可生效）")


def _on_1688_clear(main_window):
    """清空队列（同时清空持久化表）"""
    db = getattr(main_window, "db", None)
    if db:
        try:
            db.delete_all_collect_1688_tasks()
        except Exception:
            pass
    main_window._collect_1688_task_list = []
    _apply_1688_tasks_to_table(main_window, [])
    _log_1688(main_window, "[1688] 已清空队列")


def _on_1688_edge_publish(main_window):
    """边采边发"""
    _log_1688(main_window, "[1688] 边采边发（功能可后续接入）")


def _on_1688_open_keyword_list(main_window):
    """关键字列表：使用本机默认浏览器打开 category-nav.html"""
    import os
    import webbrowser
    # category-nav.html 与当前脚本同目录（项目根目录）
    base_dir = os.path.dirname(os.path.abspath(__file__))
    html_path = os.path.join(base_dir, "category-nav.html")
    if not os.path.isfile(html_path):
        _log_1688(main_window, f"[1688] 未找到关键字列表页面: {html_path}")
        QMessageBox.warning(main_window, "提示", "未找到 category-nav.html，请确保该文件在程序目录下。")
        return
    # 转为 file:// URL，用本地浏览器打开
    abs_path = os.path.abspath(html_path)
    file_url = "file:///" + abs_path.replace("\\", "/").lstrip("/")
    webbrowser.open(file_url)
    _log_1688(main_window, "[1688] 已用本机浏览器打开关键字列表页面")


def _get_1688_exclude_keywords_for_current_user(main_window):
    """按当前登录用户从数据库读取排除关键字列表；无库或未设置则返回空列表。"""
    from auth_local import get_current_username
    username = (get_current_username() or "").strip() or "admin"
    db = _get_1688_db(main_window)
    if not db:
        return list(getattr(main_window, "_1688_exclude_keywords", None) or [])
    key = KEY_1688_EXCLUDE_KEYWORDS_PREFIX + username
    try:
        raw = db.get_system_setting(key)
        if raw and isinstance(raw, str) and raw.strip():
            return json.loads(raw)
    except Exception:
        pass
    return []


def _save_1688_exclude_keywords_for_current_user(main_window, keywords: list):
    """按当前登录用户将排除关键字列表写入数据库。"""
    from auth_local import get_current_username
    username = (get_current_username() or "").strip() or "admin"
    db = _get_1688_db(main_window)
    if not db:
        main_window._1688_exclude_keywords = keywords
        return
    key = KEY_1688_EXCLUDE_KEYWORDS_PREFIX + username
    try:
        db.set_system_setting(key, json.dumps(keywords, ensure_ascii=False), "1688排除关键字(按登录用户)")
        main_window._1688_exclude_keywords = keywords
    except Exception:
        main_window._1688_exclude_keywords = keywords


def _on_1688_exclude_keywords_dialog(main_window):
    """排除关键字弹窗：按当前登录用户添加/删除过滤关键字，仅对当前用户生效并持久化到数据库。"""
    keywords = _get_1688_exclude_keywords_for_current_user(main_window)
    from auth_local import get_current_username
    username = (get_current_username() or "").strip() or "admin"
    d = QDialog(main_window)
    d.setWindowTitle("排除关键字")
    layout = QVBoxLayout(d)
    layout.addWidget(QLabel("标题包含以下任一关键字的商品将不采集（仅对当前登录账号生效）："))
    layout.addWidget(QLabel(f"当前账号：{username}"))
    list_w = QListWidget()
    for k in keywords:
        list_w.addItem(QListWidgetItem(k))
    layout.addWidget(list_w)
    row = QHBoxLayout()
    line = QLineEdit()
    line.setPlaceholderText("输入关键字后点「添加」")
    line.setMinimumWidth(200)
    row.addWidget(line)
    def add_kw():
        kw = (line.text() or "").strip()
        if not kw:
            return
        list_w.addItem(QListWidgetItem(kw))
        line.clear()
    btn_add = QPushButton("添加")
    btn_add.clicked.connect(add_kw)
    row.addWidget(btn_add)
    def del_sel():
        r = list_w.currentRow()
        if r >= 0:
            list_w.takeItem(r)
    btn_del = QPushButton("删除选中")
    btn_del.clicked.connect(del_sel)
    row.addWidget(btn_del)
    layout.addLayout(row)
    def save_and_close():
        kw_list = [list_w.item(i).text().strip() for i in range(list_w.count()) if list_w.item(i).text().strip()]
        _save_1688_exclude_keywords_for_current_user(main_window, kw_list)
        d.accept()
    btn_ok = QPushButton("确定")
    btn_ok.clicked.connect(save_and_close)
    layout.addWidget(btn_ok)
    d.exec()


def _on_1688_page_help(main_window):
    """打开本页（1688采集）功能说明弹窗，内容来自全局设置中「各页面的功能说明」。"""
    db = _get_1688_db(main_window)
    text = ""
    if db:
        try:
            raw = db.get_system_setting(PAGE_HELP_KEY_1688_COLLECT)
            if raw and isinstance(raw, str) and raw.strip():
                text = raw.strip()
        except Exception:
            pass
    if not text:
        text = "暂无功能说明，可在「全局设置」→「各页面的功能说明」中为本页面添加说明。"
    d = QDialog(main_window)
    d.setWindowTitle("1688采集 - 功能说明")
    layout = QVBoxLayout(d)
    te = QTextEdit()
    te.setReadOnly(True)
    te.setPlainText(text)
    te.setMinimumSize(400, 300)
    layout.addWidget(te)
    btn = QPushButton("关闭")
    btn.clicked.connect(d.accept)
    layout.addWidget(btn)
    d.exec()


def _on_1688_start_detail_collect(main_window):
    """根据已采集的商品 ID 列表，逐个打开详情页并从页面提取详情（与油猴脚本逻辑一致），结果存入 _collect_1688_detail_results。若因验证码拦截暂停，轮询通过后会自动继续，也可再次点击本按钮继续。"""
    if getattr(main_window, "_collect_1688_captcha_paused", False) and getattr(main_window, "_collect_1688_detail_resume_callback", None):
        _stop_1688_captcha_poll(main_window)
        main_window._collect_1688_captcha_paused = False
        _log_1688(main_window, "[1688] 继续详情采集…")
        main_window._collect_1688_detail_resume_callback()
        return
    offer_ids = list(getattr(main_window, "_collect_1688_last_offer_ids", None) or [])
    if not offer_ids:
        QMessageBox.information(
            main_window, "提示",
            "请先完成「开始采集」获取商品 ID 列表后，再点「开始采集详情」。"
        )
        return
    webview = _get_1688_webview(main_window)
    current_page = webview.page() if webview else None
    if not current_page:
        _log_1688(main_window, "[1688] 无法获取 1688 页面，请确保采集页已加载。")
        return
    max_items = max(0, int(getattr(main_window, "_collect_1688_max_items", None) or 0))
    if max_items > 0:
        offer_ids = offer_ids[:max_items]
        _log_1688(main_window, f"[1688] 本次最多采集 {max_items} 条详情，采完即停。")
    # 与数据库比对：已存在的 offer 不重复采详情，并认领到当前账号待发（若尚未认领）
    try:
        from auth_local import get_current_username
        collector = (get_current_username() or "").strip() or "admin"
        db = _get_1688_db(main_window)
        if db and getattr(db, "get_item1688_existing_by_offer_ids", None):
            existing_map = db.get_item1688_existing_by_offer_ids(offer_ids)
            if existing_map:
                claimed = 0
                for oid, item1688_id in existing_map.items():
                    if getattr(db, "add_item1688_pending_claim", None) and db.add_item1688_pending_claim(int(item1688_id), collector):
                        claimed += 1
                _log_1688(main_window, f"[1688] 与数据库比对：已存在 {len(existing_map)} 条，跳过不采集；其中认领到当前账号待发 {claimed} 条。")
                offer_ids = [o for o in offer_ids if o not in existing_map]
    except Exception as e:
        _log_1688(main_window, f"[1688] 与数据库比对去重时异常: {e}，将采集全部 ID。")
    main_window._collect_1688_detail_results = []
    main_window._collect_1688_detail_ids = offer_ids
    main_window._collect_1688_detail_index = 0
    main_window._collect_1688_detail_cancel = False
    main_window._collect_1688_captcha_paused = False
    main_window._collect_1688_detail_resume_callback = None
    _stop_1688_captcha_poll(main_window)
    # 每采集 N 条暂停 M-P 秒（从界面读取）
    try:
        every_txt = (main_window.collect_1688_pause_every_input.text() or "15").strip()
        main_window._collect_1688_pause_every = max(0, min(1000, int(every_txt)))
    except (TypeError, ValueError):
        main_window._collect_1688_pause_every = 0
    pause_txt = (main_window.collect_1688_pause_input.text() or "30-40").strip()
    main_window._collect_1688_pause_min_sec, main_window._collect_1688_pause_max_sec = _parse_1688_pause_range(pause_txt)
    if main_window._collect_1688_pause_every > 0 and main_window._collect_1688_pause_max_sec > 0:
        _log_1688(main_window, f"[1688] 详情采集：每 {main_window._collect_1688_pause_every} 条暂停 {main_window._collect_1688_pause_min_sec}-{main_window._collect_1688_pause_max_sec} 秒（随机）")

    def run_next():
        main_window._collect_1688_detail_resume_callback = run_next
        if getattr(main_window, "_collect_1688_detail_cancel", True):
            return
        idx = getattr(main_window, "_collect_1688_detail_index", 0)
        ids = getattr(main_window, "_collect_1688_detail_ids", [])
        if idx >= len(ids):
            results = getattr(main_window, "_collect_1688_detail_results", [])
            _log_1688(main_window, f"[1688] 详情采集完成，共 {len(results)} 条。")
            if results:
                tasks = getattr(main_window, "_collect_1688_task_list", [])
                current_task = tasks[0] if tasks else {}
                keyword = current_task.get("keyword", "")
                search_url = current_task.get("search_url", "")
                _log_1688(main_window, "[1688] 正在后台写入数据库，界面不卡顿…")
                worker = _Save1688Worker(main_window, results, keyword, search_url)

                def on_save_done(count, log_lines):
                    for msg in (log_lines or []):
                        _log_1688(main_window, msg)
                    if count > 0:
                        _log_1688(main_window, f"[1688] 已成功保存 {count} 条到数据库")
                    _log_1688(main_window, "[1688] 保存后结束，已停止。")
                    main_window._collect_1688_detail_cancel = True
                    current_task["status"] = "done"
                    _db_update_1688_task_status(main_window, current_task, "done")
                    _apply_1688_tasks_to_table(main_window, getattr(main_window, "_collect_1688_task_list", []))
                    _run_next_1688_queue_task_after_detail_done(main_window)

                worker.save_done.connect(on_save_done)
                worker.finished.connect(worker.deleteLater)
                main_window._collect_1688_save_worker = worker
                worker.start()
            else:
                _log_1688(main_window, "[1688] 保存后结束，已停止。")
                main_window._collect_1688_detail_cancel = True
                tasks = getattr(main_window, "_collect_1688_task_list", [])
                t0 = tasks[0] if tasks else {}
                if t0.get("status") == "running":
                    t0["status"] = "done"
                    _db_update_1688_task_status(main_window, t0, "done")
                    _apply_1688_tasks_to_table(main_window, tasks)
                _run_next_1688_queue_task_after_detail_done(main_window)
            return
        offer_id = ids[idx]
        main_window._collect_1688_detail_index = idx + 1
        url = f"https://detail.1688.com/offer/{offer_id}.html"
        _log_1688(main_window, f"[1688] 详情采集 ({idx + 1}/{len(ids)}) 正在打开 {offer_id}…")

        def on_loaded(ok):
            try:
                current_page.loadFinished.disconnect(on_loaded)
            except Exception:
                pass
            if not ok:
                _log_1688(main_window, f"[1688] 详情页加载失败 offerId={offer_id}，跳过。")
                QTimer.singleShot(1000, run_next)
                return
            def do_extract():
                current_page.runJavaScript(
                    _js_extract_1688_detail_page(),
                    lambda res: _on_1688_detail_extract_done(main_window, res, offer_id, len(ids), run_next),
                )
            def scroll_then_wait():
                current_page.runJavaScript(
                    "(function(){ var el = document.querySelector('.od-collapse-module, [data-module=\"od_detail_desc\"], #desc-lazyload-container'); if (el) el.scrollIntoView({ behavior: 'instant', block: 'start' }); })();",
                    lambda _: QTimer.singleShot(1000, do_extract),
                )
            QTimer.singleShot(1000, scroll_then_wait)

        current_page.loadFinished.connect(on_loaded)
        webview.setUrl(QUrl(url))

    run_next()


# 详情页为「拒绝访问」等异常页时出现的标题，检测到则终止详情采集
_1688_DETAIL_ACCESS_DENIED_TITLE = "淘宝网 - 淘！我喜欢"
# 详情页为验证码/滑块拦截时出现的标题关键词，检测到则暂停等待人工验证
_1688_DETAIL_CAPTCHA_KEYWORDS = ("验证码", "验证码拦截")
# 验证码暂停后轮询「是否已通过」的间隔（毫秒），通过后自动继续采集
_1688_CAPTCHA_POLL_INTERVAL_MS = 3000


def _stop_1688_captcha_poll(main_window):
    """停止验证码轮询计时器。"""
    t = getattr(main_window, "_collect_1688_captcha_poll_timer", None)
    if t is not None and isinstance(t, QTimer) and t.isActive():
        t.stop()
    setattr(main_window, "_collect_1688_captcha_poll_timer", None)


def _schedule_1688_captcha_poll(main_window):
    """安排 N 秒后执行一次验证码轮询（使用 QTimer 以便可取消）。"""
    _stop_1688_captcha_poll(main_window)
    timer = QTimer(main_window)
    timer.setSingleShot(True)
    timer.timeout.connect(lambda: _start_1688_captcha_poll(main_window))
    timer.start(_1688_CAPTCHA_POLL_INTERVAL_MS)
    main_window._collect_1688_captcha_poll_timer = timer


def _start_1688_captcha_poll(main_window):
    """验证码暂停后轮询：若当前页提取结果不再是验证码页则自动继续采集，否则 N 秒后再测。"""
    if not getattr(main_window, "_collect_1688_captcha_paused", False) or getattr(main_window, "_collect_1688_detail_cancel", False):
        _stop_1688_captcha_poll(main_window)
        return
    run_next = getattr(main_window, "_collect_1688_detail_resume_callback", None)
    if not run_next:
        _stop_1688_captcha_poll(main_window)
        return
    webview = _get_1688_webview(main_window)
    page = webview.page() if webview else None
    if not page:
        _schedule_1688_captcha_poll(main_window)
        return

    def on_poll_result(result):
        if getattr(main_window, "_collect_1688_detail_cancel", False):
            _stop_1688_captcha_poll(main_window)
            return
        if not getattr(main_window, "_collect_1688_captcha_paused", False):
            _stop_1688_captcha_poll(main_window)
            return
        try:
            raw = result.toString() if hasattr(result, "toString") else str(result) if result is not None else ""
            if not raw or raw in ("null", "undefined", ""):
                _schedule_1688_captcha_poll(main_window)
                return
            obj = json.loads(raw)
            subject = (obj.get("subject") or "").strip()
            if any((kw in subject) for kw in _1688_DETAIL_CAPTCHA_KEYWORDS):
                _log_1688(main_window, "[1688] 验证码仍存在，%d 秒后再检测…" % (_1688_CAPTCHA_POLL_INTERVAL_MS // 1000))
                _schedule_1688_captcha_poll(main_window)
                return
            if obj and (obj.get("offerId") or obj.get("subject") or obj.get("offerImgList")):
                if _1688_DETAIL_ACCESS_DENIED_TITLE in subject or subject == _1688_DETAIL_ACCESS_DENIED_TITLE:
                    _stop_1688_captcha_poll(main_window)
                    return
                main_window._collect_1688_captcha_paused = False
                _stop_1688_captcha_poll(main_window)
                _log_1688(main_window, "[1688] 已检测到验证通过，自动继续采集。")
                ids = getattr(main_window, "_collect_1688_detail_ids", [])
                idx = getattr(main_window, "_collect_1688_detail_index", 0)
                if idx < len(ids):
                    offer_id = ids[idx]
                    total = len(ids)
                    main_window._collect_1688_detail_index = idx + 1
                    class _FakeJsResult:
                        def __init__(self, o):
                            self._o = o
                        def toString(self):
                            return json.dumps(self._o)
                    _on_1688_detail_extract_done(main_window, _FakeJsResult(obj), offer_id, total, run_next)
                else:
                    run_next()
                return
        except Exception:
            pass
        _schedule_1688_captcha_poll(main_window)

    page.runJavaScript(_js_extract_1688_detail_page(), on_poll_result)


def _on_1688_detail_extract_done(main_window, result, offer_id, total, run_next):
    """单条详情页 JS 提取完成：解析 JSON 加入结果列表，再调度下一条。若标题含排除关键字则不加入。若标题为拒绝访问页则终止任务。若为验证码拦截则暂停等待人工滑块。"""
    results = getattr(main_window, "_collect_1688_detail_results", [])
    idx = getattr(main_window, "_collect_1688_detail_index", 0)
    try:
        raw = result.toString() if hasattr(result, "toString") else str(result) if result is not None else ""
        if raw and raw not in ("null", "undefined", ""):
            obj = json.loads(raw)
            if obj and (obj.get("offerId") or obj.get("subject") or obj.get("offerImgList")):
                subject = (obj.get("subject") or "").strip()
                if _1688_DETAIL_ACCESS_DENIED_TITLE in subject or subject == _1688_DETAIL_ACCESS_DENIED_TITLE:
                    _log_1688(main_window, f"[1688] 检测到拒绝访问页（标题: {subject[:32]}），终止详情采集。")
                    main_window._collect_1688_detail_cancel = True
                    QTimer.singleShot(100, run_next)
                    return
                if any((kw in subject) for kw in _1688_DETAIL_CAPTCHA_KEYWORDS):
                    _log_1688(main_window, f"[1688] 检测到验证码拦截（标题: {subject[:32]}），已暂停。请人工完成滑块验证，将通过轮询自动继续；也可点击「开始采集详情」继续。")
                    main_window._collect_1688_captcha_paused = True
                    main_window._collect_1688_detail_resume_callback = run_next
                    cur_idx = getattr(main_window, "_collect_1688_detail_index", 0)
                    main_window._collect_1688_detail_index = max(0, cur_idx - 1)
                    _schedule_1688_captcha_poll(main_window)
                    return
                exclude_keywords = [k for k in _get_1688_exclude_keywords_for_current_user(main_window) if (k or "").strip()]
                if exclude_keywords and any((kw in subject) for kw in exclude_keywords):
                    _log_1688(main_window, f"[1688] 排除关键字过滤：标题含排除字，跳过 offerId={offer_id}（{subject[:24]}…）")
                else:
                    results.append(obj)
                    main_window._collect_1688_detail_results = results
                    subj = (obj.get("subject") or "")[:24]
                    _log_1688(main_window, f"[1688] 详情采集 ({idx}/{total}) offerId={offer_id} {subj}…")
                    # 每采集 N 条暂停 M-P 秒：利用暂停时间保存当前已采数据到数据库，再继续采集
                    pause_every = max(0, int(getattr(main_window, "_collect_1688_pause_every", 0)))
                    pause_min = int(getattr(main_window, "_collect_1688_pause_min_sec", 20))
                    pause_max = int(getattr(main_window, "_collect_1688_pause_max_sec", 20))
                    if pause_every > 0 and pause_max > 0 and len(results) % pause_every == 0:
                        pause_sec = random.randint(pause_min, pause_max)
                        tasks = getattr(main_window, "_collect_1688_task_list", [])
                        current_task = tasks[0] if tasks else {}
                        keyword = current_task.get("keyword", "")
                        search_url = current_task.get("search_url", "")
                        _log_1688(main_window, f"[1688] 已采集 {len(results)} 条，保存到数据库并暂停 {pause_sec} 秒…")
                        worker = _Save1688Worker(main_window, list(results), keyword, search_url)
                        main_window._collect_1688_batch_save_worker = worker

                        def on_batch_save_done(count, log_lines):
                            for msg in (log_lines or []):
                                _log_1688(main_window, msg)
                            if count > 0:
                                _log_1688(main_window, f"[1688] 本批已保存 {count} 条到数据库")

                        def on_batch_save_finished():
                            main_window._collect_1688_batch_save_worker = None

                        worker.save_done.connect(on_batch_save_done)
                        worker.finished.connect(on_batch_save_finished)
                        worker.finished.connect(worker.deleteLater)
                        worker.start()
                        delay_ms = pause_sec * 1000
                        QTimer.singleShot(delay_ms, run_next)
                        return
            else:
                _log_1688(main_window, f"[1688] 详情采集 ({idx}/{total}) offerId={offer_id} 页面无有效数据，跳过。")
        else:
            _log_1688(main_window, f"[1688] 详情采集 ({idx}/{total}) offerId={offer_id} 提取为空，跳过。")
    except Exception as e:
        _log_1688(main_window, f"[1688] 详情采集 ({idx}/{total}) offerId={offer_id} 解析异常: {e}")
    delay_ms = 1000
    QTimer.singleShot(delay_ms, run_next)


def _format_product_attributes_readable(attrs) -> str:
    """将商品属性列表转为可读文本，每行「属性名: 属性值」，不输出原始 JSON。"""
    if not attrs:
        return ""
    if not isinstance(attrs, list):
        if isinstance(attrs, str) and attrs.strip().startswith("["):
            try:
                attrs = json.loads(attrs)
            except Exception:
                return attrs if isinstance(attrs, str) else ""
        else:
            return str(attrs)[:32000]
    lines = []
    for a in attrs:
        if not isinstance(a, dict):
            continue
        name = (a.get("name") or a.get("propertyName") or "").strip()
        value = a.get("value")
        if value is None and "values" in a:
            vals = a.get("values") or []
            value = vals[0] if vals else ""
        value = (value or "").strip() if value is not None else ""
        if name or value:
            lines.append("%s: %s" % (name or "属性", value))
    return "\n".join(lines)[:32000]


def _attrs_str_to_readable_for_desc(attrs_str: str) -> str:
    """发布时：若商品属性是 JSON 字符串则转为可读再拼进 desc，否则原样返回。"""
    if not attrs_str or not isinstance(attrs_str, str):
        return ""
    s = attrs_str.strip()
    if not s or not s.startswith("["):
        return s[:32000]
    try:
        arr = json.loads(s)
        return _format_product_attributes_readable(arr)
    except Exception:
        return s[:32000]


def _parse_sku_selection_html(html: str):
    """从整块 #skuSelection 的 HTML 解析出 skuProps、skuMap（含价格、库存）。支持：两维(颜色按钮+尺寸列表)、单维 expand、单维括号拆尺寸+颜色。"""
    if not html or not isinstance(html, str):
        return [], []
    sku_props = []
    sku_map = []
    try:
        prop_names = re.findall(r'<div class="feature-item-label[^>]*>.*?<h3>([^<]*)</h3>', html, re.DOTALL)
        prop_names = [p.strip() for p in prop_names if p.strip()]
        # 第一维按钮：取每个 .sku-filter-button 内的 .label-name 与 img src（颜色/尺寸图在按钮里）；label-name 可能带 data-spm-anchor-id 等属性
        button_blocks = re.split(r'<button class="sku-filter-button[^>]*>', html)
        button_data = []
        _label_re = re.compile(r'<span[^>]*class="label-name"[^>]*>([^<]*)</span>')
        for part in button_blocks:
            if not part.strip():
                continue
            m_label = _label_re.search(part)
            name = (m_label.group(1) or "").strip() if m_label else ""
            m_img = re.search(r'<img[^>]+src="(https?://[^"]+)"', part)
            image_url = (m_img.group(1) or "").strip() if m_img else None
            if image_url:
                image_url = _sku_image_url_to_full_size(image_url)
            if name:
                button_data.append({"name": name, "image_url": image_url})
        button_labels = [b["name"] for b in button_data]
        if not button_labels and not button_data:
            button_labels = re.findall(r'<span[^>]*class="label-name"[^>]*>([^<]*)</span>', html)
            button_labels = [b.strip() for b in button_labels if b.strip()]
            button_data = [{"name": lb, "image_url": None} for lb in button_labels]
        active_button = ""
        m_active = re.search(r'<button class="sku-filter-button[^"]*active[^>]*>.*?<span[^>]*class="label-name"[^>]*>([^<]*)</span>', html, re.DOTALL)
        if m_active:
            active_button = (m_active.group(1) or "").strip()
        if not active_button and button_labels:
            active_button = button_labels[0]
        # expand-view 行（第二维或单维列表）
        parts = re.split(r'<div class="expand-view-item[^>]*>', html)
        rows_data = []
        for i, part in enumerate(parts):
            if i == 0:
                continue
            name = ""
            m_title = re.search(r'<span class="item-label"[^>]*title="([^"]*)"', part)
            if m_title:
                name = (m_title.group(1) or "").strip()
            if not name:
                m_inner = re.search(r'<span class="item-label"[^>]*>([^<]*)</span>', part)
                if m_inner:
                    name = (m_inner.group(1) or "").strip()
            m_price = re.search(r'¥\s*([\d.]+)', part)
            price_str = (m_price.group(1) or "").strip() if m_price else ""
            m_stock = re.search(r'库存\s*(\d+)\s*[件个张套]', part)
            stock_str = ("库存" + m_stock.group(1) + "件") if m_stock else ""
            image_url = None
            m_img = re.search(r'<img[^>]+src="(https?://[^"]+)"', part)
            if m_img:
                image_url = (m_img.group(1) or "").strip()
                if image_url:
                    image_url = _sku_image_url_to_full_size(image_url)
            if name or price_str:
                rows_data.append({"name": name, "price": price_str or None, "stock": stock_str or None, "image_url": image_url})
        if not rows_data:
            return [], []
        # 两维：第一维按钮(颜色)、第二维 expand(尺寸)，维度名用 DOM 的 h3；输出完整笛卡尔积；颜色图在按钮内 img，尺寸图在 expand-view-item 内（若有）
        if len(prop_names) >= 2 and button_labels and rows_data:
            prop0 = (prop_names[0] or "").strip()
            prop1 = (prop_names[1] or "").strip()
            x0 = prop0 if prop0 in ("尺寸", "颜色") else None
            x1 = prop1 if prop1 in ("尺寸", "颜色") else None
            sku_props.append({"propIndex": 0, "prop": prop0, "value": [{"name": b["name"], "image": b.get("image_url")} for b in button_data], "xianyuProp": x0})
            sku_props.append({"propIndex": 1, "prop": prop1, "value": [{"name": r["name"], "image": r.get("image_url")} for r in rows_data], "xianyuProp": x1})
            for b in button_data:
                v0_raw = b["name"]
                color_img = b.get("image_url")
                for r in rows_data:
                    v0 = _sanitize_spec_value_for_xianyu(v0_raw)
                    v1 = _sanitize_spec_value_for_xianyu(r["name"] or "")
                    spec_list = [
                        {"prop": prop0, "valueName": v0, "valueImage": color_img},
                        {"prop": prop1, "valueName": v1, "valueImage": r.get("image_url")},
                    ]
                    sku_map.append({
                        "specAttrs": _sanitize_spec_value_for_xianyu((v0_raw + " " + (r["name"] or "")).strip()),
                        "specList": spec_list,
                        "price": r["price"],
                        "stockText": r["stock"] or None,
                    })
            return sku_props, sku_map
        # 单维但规格名是「xxx（yyy）」拆成尺寸+颜色（仅当页面未明确单维时：DOM 只有「规格」无「颜色/尺寸」才拆，否则采集几维就解析几维）
        if not prop_names:
            prop_names = ["规格"]
        single_named = len(prop_names) == 1 and (prop_names[0] or "").strip() in ("颜色", "尺寸")
        split_spec = []
        for r in rows_data:
            n = (r["name"] or "").strip()
            m = re.match(r'^(.+?)[（(]([^）)]+)[）)]$', n)
            if m:
                split_spec.append({"dimension": (m.group(1) or "").strip(), "color": (m.group(2) or "").strip(), "full": n})
            else:
                split_spec.append({"dimension": n, "color": "", "full": n})
        has_paren = any(s["color"] for s in split_spec)
        if has_paren and not single_named and len(prop_names) <= 1:
            dim_vals = sorted(set(s["dimension"] for s in split_spec if s["dimension"]), key=lambda x: (x,))
            color_vals = sorted(set(s["color"] for s in split_spec if s["color"]), key=lambda x: (x,))
            sku_props.append({"propIndex": 0, "prop": "颜色", "value": [{"name": v} for v in color_vals], "xianyuProp": "颜色"})
            sku_props.append({"propIndex": 1, "prop": "尺寸", "value": [{"name": v, "image": None} for v in dim_vals], "xianyuProp": "尺寸"})
            for r, s in zip(rows_data, split_spec):
                vc = _sanitize_spec_value_for_xianyu(s["color"] or s["full"])
                vd = _sanitize_spec_value_for_xianyu(s["dimension"] or s["full"])
                spec_list = [
                    {"prop": "颜色", "valueName": vc},
                    {"prop": "尺寸", "valueName": vd, "valueImage": r.get("image_url")},
                ]
                sku_map.append({"specAttrs": _sanitize_spec_value_for_xianyu((r["name"] or "").strip()), "specList": spec_list, "price": r["price"], "stockText": r["stock"]})
            return sku_props, sku_map
        # 单维 expand（含 SKU 图片：expand-view-item 内 img src 解析为 valueImage）
        prop = prop_names[0] if prop_names else "规格"
        xianyu_prop = prop if prop in ("尺寸", "颜色") else None
        sku_props.append({"propIndex": 0, "prop": prop, "value": [{"name": r["name"], "image": r.get("image_url")} for r in rows_data], "xianyuProp": xianyu_prop})
        for r in rows_data:
            v = _sanitize_spec_value_for_xianyu(r["name"] or "")
            sku_map.append({
                "specAttrs": v,
                "specList": [{"prop": prop, "valueName": v, "valueImage": r.get("image_url")}],
                "price": r["price"],
                "stockText": r["stock"],
            })
    except Exception:
        return [], []
    return sku_props, sku_map


def _normalize_1688_main_images(o):
    """从单条详情 o 解析主图：mainImage/offerImgList 去重得到 main_urls，返回 (main_img_str, main_url_list_str, main_urls)。"""
    main_img = (o.get("mainImage") or [])
    img_list = o.get("offerImgList") or []
    if not isinstance(img_list, list):
        img_list = main_img if isinstance(main_img, list) else ([main_img] if main_img else [])
    if isinstance(main_img, list) and not img_list:
        img_list = main_img
    main_urls = []
    for u in img_list:
        if isinstance(u, str) and u and u not in main_urls:
            main_urls.append(u)
        elif isinstance(u, dict) and u.get("url"):
            main_urls.append(u["url"])
    main_img_str = (
        main_urls[0][:500] if main_urls
        else (main_img[0] if isinstance(main_img, list) and main_img else (main_img[:500] if isinstance(main_img, str) else ""))
    )
    main_url_list_str = "\n".join(main_urls)[:32000]
    return main_img_str, main_url_list_str, main_urls


def _save_1688_detail_to_db(main_window, results: list, keyword: str = "", search_url: str = "", log_sink=None):
    """将 1688 详情列表直接写入数据库 item1688 表，返回写入条数。
    log_sink: 可选，若为可调用则用 log_sink(msg) 输出日志（用于子线程）；否则用 _log_1688(main_window, msg)。"""
    def _log(msg):
        if log_sink is not None:
            log_sink(msg)
        else:
            _log_1688(main_window, msg)

    if not results:
        return 0
    # 获取 db_manager：优先用 get_current_db()，其次直接属性
    db = None
    if hasattr(main_window, "get_current_db"):
        try:
            db = main_window.get_current_db()
        except Exception:
            db = None
    if not db:
        db = getattr(main_window, "db_manager", None)
    if not db:
        _log("[1688] 数据库管理器未初始化，无法保存")
        return 0

    user_info = getattr(main_window, "current_user", {}) or {}
    user_id = user_info.get("id")
    from auth_local import get_current_username
    collector = get_current_username() or "admin"

    exclude_keywords = [k for k in _get_1688_exclude_keywords_for_current_user(main_window) if (k or "").strip()]
    count = 0
    for o in results:
        offer_id = o.get("offerId")
        if not offer_id:
            continue
        title = (o.get("subject") or "").strip()
        if exclude_keywords and any((kw in title) for kw in exclude_keywords):
            _log(f"[1688] 排除关键字过滤：保存前跳过 offerId={offer_id}（标题含排除字）")
            continue

        sku_html = (o.get("skuSelectionHtml") or "").strip()
        if sku_html:
            _props, sku_map = _parse_sku_selection_html(sku_html)
            if not isinstance(sku_map, list):
                sku_map = []
        else:
            sku_map = o.get("skuMap") or []
            if not isinstance(sku_map, list):
                sku_map = []
        _, sku_map = _1688_reorder_sku_for_xianyu([], sku_map)

        main_img_str, main_url_list_str, main_urls = _normalize_1688_main_images(o)

        data = {
            "offer_id": str(offer_id),
            "vendor_id": "",
            "vendor_name": "",
            "keyword": keyword or "",
            "search_url": search_url or "",
            "collector_username": collector,
            "user_id": user_id,
            "title": (o.get("subject") or "")[:512],
            "price": str(o.get("price") or ""),
            "location": o.get("location") or "",
            "category_id": str(o.get("categoryId") or ""),
            "top_category_id": str(o.get("topCategoryId") or ""),
            "main_image_url": main_img_str[:500] if main_img_str else "",
            "image_urls_json": json.dumps(main_urls, ensure_ascii=False),
            "video_urls_json": json.dumps(o.get("videoUrls") or [], ensure_ascii=False),
            "sku_map_json": json.dumps(sku_map, ensure_ascii=False),
            "product_attributes_json": json.dumps(o.get("productAttributes") or [], ensure_ascii=False),
            "detail_desc": (o.get("detailDesc") or "")[:65535],
            "target_my_shop_id": "",
            "source_json": json.dumps(o, ensure_ascii=False),
            "sync_version": 1,
            "is_shared": 1,
            "publish_status": 0
        }

        try:
            existing = db.get_item1688_by_offer_id(str(offer_id))
            if existing:
                if getattr(db, "add_item1688_pending_claim", None):
                    added = db.add_item1688_pending_claim(int(existing["id"]), collector)
                    if added:
                        _log(f"[1688] 商品 {offer_id} 已存在，已加入当前账号待发")
                    else:
                        _log(f"[1688] 商品 {offer_id} 已存在且已在待发，跳过")
                else:
                    _log(f"[1688] 商品 {offer_id} 已存在，跳过")
                continue

            row_id = db.insert_item1688(data)
            count += 1
            _log(f"[1688] 商品 {offer_id} 入库成功，id={row_id}")
        except Exception as e:
            _log(f"[1688] 商品 {offer_id} 入库失败: {e}")

    _log(f"[1688] 共 {count}/{len(results)} 条商品入库成功")
    return count


class _Save1688Worker(QThread):
    """在子线程执行 1688 详情入库，避免主线程卡顿。完成后通过信号把日志和条数传回主线程。"""
    save_done = pyqtSignal(int, object)  # count, log_lines

    def __init__(self, main_window, results: list, keyword: str, search_url: str, parent=None):
        super().__init__(parent)
        self._main_window = main_window
        self._results = results
        self._keyword = keyword or ""
        self._search_url = search_url or ""

    def run(self):
        log_lines = []
        try:
            count = _save_1688_detail_to_db(
                self._main_window,
                self._results,
                keyword=self._keyword,
                search_url=self._search_url,
                log_sink=log_lines.append,
            )
        except Exception as e:
            log_lines.append(f"[1688] 保存异常: {e}")
            count = 0
        self.save_done.emit(count, log_lines)


def _sku_image_url_to_full_size(url):
    """1688 F12 抓的缩略图 URL 末尾带 _sum.jpg，去掉该后缀得到大图地址。仅删除末尾 8 个字符 _sum.jpg，不追加 .jpg。"""
    if not url or not isinstance(url, str):
        return url or ""
    u = (url or "").strip()
    if u.endswith("_sum.jpg"):
        return u[:-8]  # 去掉 _sum.jpg
    return u


# 主图/SKU 是否直接使用采集地址由界面「上传图片」勾选框控制，见 _1688_use_direct_images


def _collect_sku_image_urls_from_properties(item_properties):
    """从 item_properties 中收集所有 propertyValueImage 的 URL（仅 http/https），去重且保序。返回 list[str]。"""
    if not item_properties or not isinstance(item_properties, list):
        return []
    seen = set()
    out = []
    for p in item_properties:
        if not isinstance(p, dict):
            continue
        for x in (p.get("propertyValues") or []):
            if not isinstance(x, dict):
                continue
            url = (x.get("propertyValueImage") or "").strip()
            if url:
                url = _sku_image_url_to_full_size(url)
            if url and (url.startswith("http://") or url.startswith("https://")) and url not in seen:
                seen.add(url)
                out.append(url)
    return out


def _replace_sku_images_in_properties(item_properties, url_to_cdn):
    """将 item_properties 中 propertyValueImage 的 URL 替换为上传后的 CDN 地址。返回新列表（不修改原列表）。"""
    if not item_properties or not url_to_cdn:
        return item_properties
    import copy
    out = copy.deepcopy(item_properties)
    for p in out:
        if not isinstance(p, dict):
            continue
        for x in (p.get("propertyValues") or []):
            if not isinstance(x, dict):
                continue
            url = (x.get("propertyValueImage") or "").strip()
            if url:
                url_norm = _sku_image_url_to_full_size(url)
                if url_norm in url_to_cdn:
                    x["propertyValueImage"] = url_to_cdn[url_norm]
                elif url in url_to_cdn:
                    x["propertyValueImage"] = url_to_cdn[url]
    return out


def _download_url_to_temp(url, timeout=15):
    """将 URL 下载到临时文件，返回路径。失败返回 None。"""
    try:
        req = Request(url, headers={"User-Agent": _UA_1688_HTTP})
        with urlopen(req, timeout=timeout) as r:
            raw = r.read()
        ext = ".jpg" if "jpg" in (r.headers.get("Content-Type") or "").lower() or "jpeg" in url.lower() else ".png"
        fd, path = tempfile.mkstemp(suffix=ext)
        os.close(fd)
        with open(path, "wb") as f:
            f.write(raw)
        return path
    except Exception:
        return None


def _cap_1688_sku_for_publish(item_properties, item_sku_list, max_skus=20):
    """多规格 SKU 过多时闲鱼接口易报「闲鱼太累啦」，截断为前 max_skus 个并重算 propertyValues。保留原 propertyValueImage。返回 (item_properties, item_sku_list)。"""
    if not item_properties or not item_sku_list or len(item_sku_list) <= max_skus:
        return item_properties, item_sku_list
    sku_capped = item_sku_list[:max_skus]
    prop_names = [p.get("propertyName") for p in item_properties if p.get("propertyName")]
    prop_to_vals = {}
    for sku in sku_capped:
        for pl in (sku.get("propertyList") or []):
            pname = (pl.get("propertyText") or "").strip()
            vtext = (pl.get("valueText") or "").strip()
            if pname and vtext:
                prop_to_vals.setdefault(pname, set()).add(vtext)
    # 从原 item_properties 取每个 (propertyName, propertyValue) 的 propertyValueImage，截断后不丢 SKU 图
    prop_to_value_image = {}
    for p in item_properties:
        if not isinstance(p, dict):
            continue
        pname = (p.get("propertyName") or "").strip()
        for x in (p.get("propertyValues") or []):
            if isinstance(x, dict):
                v = (x.get("propertyValue") or "").strip()
                img = (x.get("propertyValueImage") or "").strip() or None
                if pname and v and img and img.startswith(("http://", "https://")):
                    prop_to_value_image.setdefault(pname, {})[v] = img
    new_props = []
    for p in item_properties:
        pname = p.get("propertyName") or ""
        if not pname:
            continue
        vals = sorted(prop_to_vals.get(pname, set()))
        if not vals:
            continue
        if len(vals) < 2:
            vals = list(vals) + [list(vals)[0]]
        elif len(vals) > 150:
            vals = vals[:150]
        pv_list = []
        img_map = (prop_to_value_image.get(pname) or {})
        for v in vals:
            entry = {"propertyValue": v}
            if img_map.get(v):
                entry["propertyValueImage"] = img_map[v]
            pv_list.append(entry)
        new_props.append({
            "propertyName": pname,
            "supportImage": p.get("supportImage", True) if isinstance(p, dict) else True,
            "propertyValues": pv_list + [{}],
        })
    return new_props, sku_capped


# 闲鱼详情 dump 的顶层键顺序，保存 闲鱼发布_xxx.json 时完全照抄
_XIANYU_DETAIL_TOP_KEYS = (
    "itemId", "title", "desc", "price", "maxPrice", "sellerNick", "sellerId", "sellerAvatar",
    "mainPic", "imageUrls", "browseCnt", "soldCnt", "wantCnt", "collectCnt", "quantity",
    "categoryId", "categoryName", "itemCatDTO", "skuList", "rawIdleItemSkuForPublish",
    "publishItemProperties", "publishItemSkuList", "itemAddrDTO", "url", "itemLabelExtList",
    "itemPostFeeDTO", "itemAddrResolvedKeyword",
)


def _count_sku_image_url_types(publish_item_properties):
    """统计 publishItemProperties 中 propertyValueImage 的 URL 类型：闲鱼 CDN vs 1688/其他。返回 (cdn_count, non_cdn_count)。"""
    cdn, non = 0, 0
    for p in (publish_item_properties or []):
        if not isinstance(p, dict):
            continue
        for x in (p.get("propertyValues") or []):
            if not isinstance(x, dict):
                continue
            u = (x.get("propertyValueImage") or "").strip()
            if not u:
                continue
            if "goofish.com" in u or "pic.picasso.taobao.com" in u or "picasso.taobao.com" in u:
                cdn += 1
            else:
                non += 1
    return cdn, non


def _build_save_json_like_detail_dump(data_obj, sku_list_detail):
    """按闲鱼详情 dump 的键顺序完全照抄，生成保存用 JSON 对象（OrderedDict 保证顺序）。"""
    it = data_obj.get("itemTextDTO") or {}
    price_dto = data_obj.get("itemPriceDTO") or {}
    cat = data_obj.get("itemCatDTO") or {}
    addr = data_obj.get("itemAddrDTO") or {}
    urls = [x.get("url") for x in (data_obj.get("imageInfoDOList") or []) if x.get("url")]
    main_pic = urls[0] if urls else ""
    total_qty = data_obj.get("quantity") or "0"
    try:
        total_qty_int = int(total_qty)
    except (TypeError, ValueError):
        total_qty_int = 0
    price_str = price_dto.get("priceInCent") or "0"
    try:
        pv = int(price_str) / 100.0 if price_str else 0
        price_yuan_str = str(int(pv)) if pv == int(pv) else str(pv)
    except (TypeError, ValueError):
        price_yuan_str = "0"
    out = {}
    for k in _XIANYU_DETAIL_TOP_KEYS:
        if k == "itemId":
            out[k] = None
        elif k == "title":
            out[k] = it.get("title") or ""
        elif k == "desc":
            out[k] = it.get("desc") or ""
        elif k == "price":
            out[k] = price_yuan_str
        elif k == "maxPrice":
            out[k] = price_yuan_str
        elif k == "sellerNick":
            out[k] = ""
        elif k == "sellerId":
            out[k] = None
        elif k == "sellerAvatar":
            out[k] = ""
        elif k == "mainPic":
            out[k] = main_pic
        elif k == "imageUrls":
            out[k] = list(urls)
        elif k == "browseCnt":
            out[k] = 0
        elif k == "soldCnt":
            out[k] = 0
        elif k == "wantCnt":
            out[k] = 0
        elif k == "collectCnt":
            out[k] = 0
        elif k == "quantity":
            out[k] = total_qty_int
        elif k == "categoryId":
            out[k] = int(cat.get("catId") or 0) if cat.get("catId") else None
        elif k == "categoryName":
            out[k] = cat.get("catName") or ""
        elif k == "itemCatDTO":
            out[k] = dict(cat) if cat else {}
        elif k == "skuList":
            out[k] = sku_list_detail
        elif k == "rawIdleItemSkuForPublish":
            out[k] = []
        elif k == "publishItemProperties":
            out[k] = data_obj.get("publishItemProperties") or data_obj.get("itemProperties") or []
        elif k == "publishItemSkuList":
            out[k] = data_obj.get("publishItemSkuList") or data_obj.get("itemSkuList") or []
        elif k == "itemAddrDTO":
            out[k] = dict(addr) if addr else {}
        elif k == "url":
            out[k] = ""
        elif k == "itemLabelExtList":
            out[k] = data_obj.get("itemLabelExtList") or []
        elif k == "itemPostFeeDTO":
            out[k] = data_obj.get("itemPostFeeDTO") or {}
        elif k == "itemAddrResolvedKeyword":
            out[k] = ""
        else:
            out[k] = data_obj.get(k)
    return out


def _sanitize_spec_value_for_xianyu(text):
    """闲鱼自定义销售属性值不能含部分特殊字符：先去掉 &gt;/&lt; 再反转义 HTML，再移除/替换 > | 丨 【 】 ^ # 等；保留 +（如 16+512 内存容量）。"""
    if not text or not isinstance(text, str):
        return text or ""
    s = str(text).strip()
    s = s.replace("&gt;", "").replace("&lt;", "")  # 解析时不要把 > < 的 HTML 实体带进来
    s = html.unescape(s).strip()
    s = s.replace(">", "").replace("|", "／").replace("\u4e28", "／")  # 丨 全角竖线
    s = s.replace("^", "").replace("#", "")  # 保留 +，如 16+512
    s = s.replace("【", "").replace("】", "")  # 全角方括号
    return s


def _publish_sku_to_detail_sku_list(item_sku_list):
    """将发布用 itemSkuList 转为与闲鱼详情 dump 完全一致的 skuList 格式（见 detail_dump/闲鱼详情_xxx.json）：spec、price(float)、priceInCent(int)、quantity(int)、features.idlePvPairs(0#prop^0#value$...)。"""
    if not item_sku_list or not isinstance(item_sku_list, list):
        return []
    out = []
    for i, s in enumerate(item_sku_list):
        if not isinstance(s, dict):
            continue
        pl = s.get("propertyList") or []
        spec_parts = []
        idle_pairs = []
        for x in pl:
            if isinstance(x, dict):
                pt = (x.get("propertyText") or "").strip()
                vt = (x.get("valueText") or "").strip()
                if pt or vt:
                    vt_clean = _sanitize_spec_value_for_xianyu(vt)
                    pt_clean = _sanitize_spec_value_for_xianyu(pt)
                    spec_parts.append(vt_clean)
                    idle_pairs.append("0#%s^0#%s" % (pt_clean, vt_clean))
        spec = " ".join(spec_parts) if spec_parts else ""
        try:
            price_cent = int(s.get("priceInCent") or 0)
        except (TypeError, ValueError):
            price_cent = 0
        price_yuan = price_cent / 100.0
        try:
            qty = int(s.get("quantity") or 1)
        except (TypeError, ValueError):
            qty = 1
        out.append({
            "spec": spec,
            "price": price_yuan,
            "priceInCent": price_cent,
            "quantity": qty,
            "features": {
                "sku_order_num": str(i),
                "item_dim": "0",
                "idlePvPairs": "$".join(idle_pairs) if idle_pairs else "",
                "idleOriginalQuantity": str(qty),
            },
        })
    return out


def _1688_excel_parse_price(val):
    """从价格字符串解析为 float（元）。支持 143.77、¥143.77、1,234.5、158.55-463.05（只取前面一口价）等。"""
    if val is None:
        return None
    s = str(val).strip().replace(" ", "").replace("¥", "").replace("￥", "").replace(",", "")
    if not s or s.lower() == "nan":
        return None
    if "-" in s:
        s = s.split("-")[0].strip()
        if not s:
            return None
    try:
        return float(s)
    except (TypeError, ValueError):
        return None


def _1688_dimension_to_xianyu_name(prop_name, values_sample):
    """按 1688 规格名和取值判断应对应闲鱼的「尺寸」还是「颜色」，避免搞反。返回 '尺寸'、'颜色' 或原 prop_name。"""
    if not values_sample:
        return prop_name
    sample = " ".join(str(v) for v in list(values_sample)[:5])
    # 像尺寸：直径、米、尺、寸、数字+米、单桌、转盘 等
    size_keywords = ("直径", "米", "尺", "寸", "单桌", "转盘", "1.0", "1.2", "1.3", "1.4", "1.5", "1.6", "1.8", "0.6", "0.8", "0.9", "1.0米", "1.2米")
    # 像颜色：灰、胡桃、白、黑、色、款、橙、棕 等
    color_keywords = ("灰", "胡桃", "白", "黑", "色", "款", "橙", "棕", "米白", "甜橙", "咖啡", "果绿", "深灰", "浅灰", "中灰")
    is_size = any(k in sample for k in size_keywords) or (prop_name and "尺寸" in prop_name)
    is_color = any(k in sample for k in color_keywords) or (prop_name and "颜色" in prop_name)
    if is_size and not is_color:
        return "尺寸"
    if is_color and not is_size:
        return "颜色"
    if prop_name in ("尺寸", "颜色"):
        return prop_name
    return prop_name


def _1688_reorder_sku_for_xianyu(sku_props, sku_map):
    """按闲鱼规则重排：规格1=颜色、规格2=剩下的；skuProps 与每条 skuMap 的 specList 顺序一致。返回 (sku_props, sku_map)。"""
    if not sku_props or not isinstance(sku_props, list):
        return sku_props or [], sku_map or []
    order_priority = {"颜色": 0, "尺寸": 1}
    indexed = []
    for i, p in enumerate(sku_props):
        if not isinstance(p, dict):
            continue
        name = (p.get("xianyuProp") or p.get("prop") or "").strip()
        indexed.append((i, p, order_priority.get(name, 99)))
    indexed.sort(key=lambda x: (x[2], x[0]))
    ordered_props = [x[1] for x in indexed]
    prop_order = [(x[1].get("prop") or "").strip() for x in indexed]
    if not sku_map or not isinstance(sku_map, list):
        return ordered_props, sku_map or []
    out_map = []
    for ent in sku_map:
        if not isinstance(ent, dict):
            out_map.append(ent)
            continue
        ent = dict(ent)
        spec_list = ent.get("specList") or []
        by_prop = {(item.get("prop") or "").strip(): item for item in spec_list if isinstance(item, dict)}
        new_spec_list = []
        for pname in prop_order:
            if pname and pname in by_prop:
                new_spec_list.append(by_prop[pname])
        for pname, item in by_prop.items():
            if (pname or "").strip() not in prop_order:
                new_spec_list.append(item)
        ent["specList"] = new_spec_list
        out_map.append(ent)
    return ordered_props, out_map


def _1688_normalize_sku_props_xianyu_prop(sku_props):
    """为 skuProps 每项补全 xianyuProp（尺寸/颜色），便于发布时直接使用。若已有则保留。"""
    if not sku_props or not isinstance(sku_props, list):
        return sku_props or []
    out = []
    for p in sku_props:
        if not isinstance(p, dict):
            out.append(p)
            continue
        p = dict(p)
        if (p.get("xianyuProp") or "").strip() in ("尺寸", "颜色"):
            out.append(p)
            continue
        vals = set()
        for v in p.get("value") or []:
            name = (v.get("name") if isinstance(v, dict) else str(v)).strip()
            if name:
                vals.add(name)
        p["xianyuProp"] = _1688_dimension_to_xianyu_name((p.get("prop") or "").strip(), vals)
        out.append(p)
    return out


def _1688_excel_sku_to_xianyu(sku_props_str, sku_map_str, main_price_yuan=None):
    """将 1688 的 SKU(skuMap) JSON 转为闲鱼 item_properties + item_sku_list。无规格列时从 skuMap 的 specList 推导规格。返回 (item_properties, item_sku_list)，无法解析时返回 (None, None)。"""
    item_properties = None
    item_sku_list = None
    try:
        sku_props = json.loads(sku_props_str) if isinstance(sku_props_str, str) and sku_props_str.strip() else []
        sku_map = json.loads(sku_map_str) if isinstance(sku_map_str, str) and sku_map_str.strip() else []
    except (json.JSONDecodeError, TypeError):
        return None, None
    if not isinstance(sku_map, list) or not sku_map:
        return None, None
    prop_names = []
    prop_to_values = {}
    for p in (sku_props or []):
        if not isinstance(p, dict):
            continue
        prop = (p.get("prop") or "").strip()
        if not prop:
            continue
        prop_names.append(prop)
        vals = p.get("value") or []
        if isinstance(vals, list):
            for v in vals:
                name = (v.get("name") if isinstance(v, dict) else str(v)).strip()
                if name:
                    prop_to_values.setdefault(prop, set()).add(name)
    # 仅 M 列时：从 skuMap 每条 specList 推导 prop_names 与 prop_to_values；若无 specList（dataJson 格式）则用 specAttrs 单维
    if not prop_names or not prop_to_values:
        prop_order = []
        for ent in sku_map:
            if not isinstance(ent, dict):
                continue
            for item in (ent.get("specList") or []):
                if not isinstance(item, dict):
                    continue
                pname = (item.get("prop") or "").strip()
                vname = (item.get("valueName") or item.get("value") or "").strip() or ""
                if pname and pname not in prop_order:
                    prop_order.append(pname)
                if pname and vname:
                    prop_to_values.setdefault(pname, set()).add(vname)
        if prop_order:
            prop_names = prop_order
        else:
            # 禁止兜底：无 specList 时只按单维处理，不拆成双维、不写死颜色/尺寸
            spec_attrs_vals = set()
            for ent in sku_map:
                if not isinstance(ent, dict):
                    continue
                s = (ent.get("specAttrs") or ent.get("specAttrsText") or "").strip()
                if s:
                    spec_attrs_vals.add(s)
            if spec_attrs_vals:
                prop_names = ["规格"]
                prop_to_values["规格"] = spec_attrs_vals
    if not prop_names or not prop_to_values:
        return None, None
    # 从 specList 的 valueImage 收集「维度名 -> 规格值 -> 图片 URL」，用于发布时 propertyValueImage
    prop_to_value_image = {}
    for ent in sku_map:
        if not isinstance(ent, dict):
            continue
        for item in (ent.get("specList") or []):
            if not isinstance(item, dict):
                continue
            pname = (item.get("prop") or "").strip()
            vname = _sanitize_spec_value_for_xianyu((item.get("valueName") or item.get("value") or "").strip())
            img = (item.get("valueImage") or "").strip() or None
            if img:
                img = _sku_image_url_to_full_size(img)
            if pname and vname and img:
                prop_to_value_image.setdefault(pname, {})[vname] = img
    # 从 sku_props 的 value[].image 补第一维（如颜色按钮图），保证整块 SKU 图不丢
    for p in (sku_props or []):
        if not isinstance(p, dict):
            continue
        pname = (p.get("prop") or "").strip()
        for v in (p.get("value") or []):
            if not isinstance(v, dict):
                continue
            name = (v.get("name") or "").strip()
            img = (v.get("image") or v.get("valueImage") or "").strip() or None
            if img:
                img = _sku_image_url_to_full_size(img)
            if pname and name and img and img.startswith(("http://", "https://")):
                vname = _sanitize_spec_value_for_xianyu(name)
                prop_to_value_image.setdefault(pname, {})[vname] = img
    # 双维时闲鱼要求每个属性项 2～150 个属性值；若任一方或两方都只有 1 个规格，改为单维发布
    if len(prop_names) >= 2:
        any_single = any(len(prop_to_values.get(p, set()) or set()) < 2 for p in prop_names)
        if any_single:
            spec_attrs_vals = set()
            for ent in sku_map:
                if not isinstance(ent, dict):
                    continue
                s = (ent.get("specAttrs") or ent.get("specAttrsText") or "").strip()
                if s:
                    spec_attrs_vals.add(_sanitize_spec_value_for_xianyu(s))
            if not spec_attrs_vals:
                # 无 specAttrs 时（如 1688 定制商品只有 specList）：把所有维度的取值合并成一个「规格」维度，满足 2～150 个属性值
                for p in prop_names:
                    for v in (prop_to_values.get(p) or set()) or []:
                        if v and str(v).strip():
                            spec_attrs_vals.add(_sanitize_spec_value_for_xianyu(str(v)))
            if spec_attrs_vals:
                prop_names = ["规格"]
                prop_to_values = {"规格": spec_attrs_vals}
    # 单维且该维只有 1 个取值时，闲鱼要求 2～150 个属性值，无法满足；改为按单规格发布（不传多规格）
    if len(prop_names) == 1:
        vals = prop_to_values.get(prop_names[0], set()) or set()
        if len(vals) < 2:
            return None, None
    # 优先用采集时写好的 xianyuProp（尺寸/颜色），没有再按取值推断
    xianyu_names = []
    for i, pname in enumerate(prop_names):
        p = sku_props[i] if i < len(sku_props) and isinstance(sku_props[i], dict) else {}
        pref = (p.get("xianyuProp") or "").strip()
        if pref in ("尺寸", "颜色"):
            xianyu_names.append(pref)
        else:
            xianyu_names.append(_1688_dimension_to_xianyu_name(pname, prop_to_values.get(pname) or set()))
    # 闲鱼规则：规格1=颜色、规格2=剩下的（尺寸等）
    order_priority = {"颜色": 0, "尺寸": 1}
    indexed = [(i, prop_names[i], xianyu_names[i]) for i in range(len(prop_names))]
    indexed.sort(key=lambda x: (order_priority.get(x[2], 99), x[0]))
    ordered_indices = [x[0] for x in indexed]
    ordered_xianyu_names = [x[2] for x in indexed]
    _MIN_PROP_VALUES = 2
    _MAX_PROP_VALUES = 150
    item_properties = []
    for pos, idx in enumerate(ordered_indices):
        pname = prop_names[idx]
        xianyu_name = ordered_xianyu_names[pos]
        vals = sorted(prop_to_values.get(pname, set()))
        vals = list(vals) if vals else []
        if not vals:
            continue
        if len(vals) < _MIN_PROP_VALUES:
            while len(vals) < _MIN_PROP_VALUES:
                vals.append(vals[0])
        elif len(vals) > _MAX_PROP_VALUES:
            vals = vals[:_MAX_PROP_VALUES]
        # 闲鱼多规格只允许一个属性上传图片，仅第一个维度（通常颜色）带图
        is_first_dim = pos == 0
        pv_list = []
        for v in vals:
            pv = {"propertyValue": _sanitize_spec_value_for_xianyu(str(v))}
            if is_first_dim:
                sanitized_v = _sanitize_spec_value_for_xianyu(str(v))
                img_url = (prop_to_value_image.get(pname) or {}).get(sanitized_v)
                if not img_url:
                    for _p, _vm in prop_to_value_image.items():
                        if _vm.get(sanitized_v):
                            img_url = _vm.get(sanitized_v)
                            break
                if img_url:
                    pv["propertyValueImage"] = img_url
            pv_list.append(pv)
        item_properties.append({
            "propertyName": xianyu_name,
            "supportImage": is_first_dim,
            "propertyValues": pv_list,
        })
    if not item_properties:
        return None, None
    item_sku_list = []
    for ent in sku_map:
        if not isinstance(ent, dict):
            continue
        spec_attrs = _sanitize_spec_value_for_xianyu((ent.get("specAttrs") or ent.get("specAttrsText") or "").strip())
        # 1688 接口/脚本可能用 price、priceDisplay、priceText 等，兼容多种字段名
        price_str = ent.get("price") or ent.get("discountPrice") or ent.get("priceDisplay") or ent.get("priceText") or ""
        if not price_str and isinstance(ent.get("priceInfo"), dict):
            pi = ent["priceInfo"]
            price_str = pi.get("price") or pi.get("priceDisplay") or pi.get("priceText") or ""
        if price_str is not None and isinstance(price_str, (int, float)):
            price_str = str(price_str)
        price_str = str(price_str or "").strip()
        try:
            price_yuan = float(str(price_str).replace(",", "").replace("¥", "").strip()) if price_str else 0.0
        except (TypeError, ValueError):
            price_yuan = 0.0
        if price_yuan <= 0 and main_price_yuan and main_price_yuan > 0:
            price_yuan = float(main_price_yuan)
        if price_yuan <= 0:
            raise ValueError(
                "存在 SKU 未填写价格，禁止用主价兜底以免错价亏本。请检查 SKU(skuMap) 是否包含每条规格的 price，或重新采集带价格的规格后再发布。"
            )
        price_cent = str(max(0, int(round(price_yuan * 100))))
        qty = 1
        stock_text = ent.get("stockText") or ""
        if stock_text and isinstance(stock_text, str):
            m = re.search(r"(\d+)", stock_text)
            if m:
                qty = max(1, min(9999, int(m.group(1))))  # 闲鱼要求规格库存 0-9999
        else:
            can_book = ent.get("canBookCount")
            if can_book is not None:
                try:
                    qty = max(1, min(9999, int(can_book)))
                except (TypeError, ValueError):
                    pass
        parts = [s.strip() for s in re.split(r"[;\s、]+", spec_attrs) if s.strip()] if spec_attrs else []
        first_val_by_pname = {prop_names[i]: (sorted(prop_to_values.get(prop_names[i], set()))[0] if prop_to_values.get(prop_names[i]) else "") for i in range(len(prop_names))}
        if len(parts) != len(prop_names):
            parts = list(parts)
            while len(parts) < len(prop_names):
                pname = prop_names[len(parts)]
                parts.append(first_val_by_pname.get(pname, "") or (spec_attrs.strip() if spec_attrs and len(parts) == 0 else ""))
        by_prop = {}
        for item in ent.get("specList") or []:
            if isinstance(item, dict) and (item.get("prop") or item.get("valueName") is not None):
                v = _sanitize_spec_value_for_xianyu((item.get("valueName") or "").strip())
                by_prop[(item.get("prop") or "").strip()] = v or first_val_by_pname.get((item.get("prop") or "").strip(), "")
        if not by_prop and prop_names and spec_attrs:
            by_prop[prop_names[0]] = spec_attrs
        # 双维收成单维后，每条 SKU 的「规格」取值为完整 specAttrs
        if len(prop_names) == 1 and prop_names[0] == "规格" and spec_attrs:
            by_prop["规格"] = _sanitize_spec_value_for_xianyu(spec_attrs)
        # 优先用采集时的 specList（明确分类+名称），缺时用该维度第一个真实取值，不用「默认」
        property_list = []
        for pos, idx in enumerate(ordered_indices):
            pname = prop_names[idx]
            val = by_prop.get(pname)
            if val is None or val == "":
                val = parts[idx] if idx < len(parts) and parts[idx] else first_val_by_pname.get(pname, "")
            if val:
                property_list.append({"propertyText": _sanitize_spec_value_for_xianyu(ordered_xianyu_names[pos]), "valueText": _sanitize_spec_value_for_xianyu(str(val))})
        if not property_list and ordered_xianyu_names and first_val_by_pname:
            for pos, idx in enumerate(ordered_indices):
                pname = prop_names[idx]
                v = first_val_by_pname.get(pname, "")
                if v:
                    property_list.append({"propertyText": _sanitize_spec_value_for_xianyu(ordered_xianyu_names[pos]), "valueText": _sanitize_spec_value_for_xianyu(str(v))})
        item_sku_list.append({
            "priceInCent": str(price_cent),
            "quantity": max(1, min(9999, int(qty))),  # 闲鱼：宝贝规格库存必须在 0 与 9999 之间
            "propertyList": property_list,
        })
    if not item_sku_list:
        return None, None
    return item_properties, item_sku_list


def _on_1688_goto_collect_page(main_window):
    """1688采集按钮：将 1688 页面跳转到搜索页 https://s.1688.com/selloffer/offer_search.htm"""
    webview = _get_1688_webview(main_window)
    if webview and hasattr(webview, "setUrl"):
        webview.setUrl(QUrl(URL_1688_SEARCH))
        _log_1688(main_window, f"[1688] 已跳转到采集页: {URL_1688_SEARCH}")


def _on_1688_clear_log(main_window):
    """清除下方 1688 采集结果与日志区域内容。"""
    te = getattr(main_window, "collect_1688_result", None)
    if te is not None:
        te.clear()


def _on_1688_publish_test(main_window):
    """发布测试：从数据库 item1688 表读取第一条待发布数据发到闲鱼（仅图片，不发布视频）。"""
    def after():
        # 勾选「上传图片」则先上传闲鱼 CDN；不勾选则直接使用采集的 1688 地址（主图+SKU 一个开关）
        cb = getattr(main_window, "_1688_publish_upload_images_cb", None)
        main_window._1688_use_direct_images = not (cb and cb.isChecked())
        cookie_dict = getattr(main_window, "cookie_dict", None) or {}
        if not cookie_dict or not (cookie_dict.get("_m_h5_tk") or "").strip():
            _log_1688(main_window, "[1688-发布测试] 请先在闲鱼 IM 页登录并获取 Cookie。")
            QMessageBox.warning(main_window, "提示", "请先在闲鱼 IM 页登录并点「获取 Cookie」后再试。")
            return
        
        # 从数据库读取待发布列表
        db = None
        if hasattr(main_window, "get_current_db"):
            try:
                db = main_window.get_current_db()
            except Exception:
                db = None
        if not db:
            db = getattr(main_window, "db_manager", None)
        if not db:
            _log_1688(main_window, "[1688-发布测试] 数据库管理器未初始化。")
            QMessageBox.warning(main_window, "提示", "数据库未连接，请先检查数据库配置。")
            return
        
        # 使用 get_current_username 获取当前用户名
        from auth_local import get_current_username
        collector = get_current_username() or "admin"
        pending_items = db.get_item1688_pending_list(limit=1, collector_username=collector)
        if not pending_items:
            _log_1688(main_window, "[1688-发布测试] 数据库中无待发布的 1688 采集记录，请先完成详情采集。")
            QMessageBox.warning(main_window, "提示", "无待发布的 1688 商品，请先完成「开始采集详情」。")
            return
        
        item = pending_items[0]  # 取第一条
        _log_1688(main_window, f"[1688-发布测试] 使用数据库记录 offer_id={item['offer_id']}，准备发布到闲鱼（不发布视频）…")
        captured_webview = main_window._current_webview() if callable(getattr(main_window, "_current_webview", None)) else None
        main_window._1688_publish_webview = captured_webview

        log_queue = queue.Queue()
        main_window._1688_publish_log_queue = log_queue

        _MAX_DRAIN_PER_TICK = 50  # 每轮最多处理条数，避免一次 _drain 在主线程执行过多日志导致点击确定后卡住

        def _drain():
            q = getattr(main_window, "_1688_publish_log_queue", None)
            if not q:
                return
            n = 0
            while n < _MAX_DRAIN_PER_TICK:
                try:
                    item = q.get_nowait()
                except queue.Empty:
                    break
                n += 1
                try:
                    if item[0] == "log":
                        _log_1688(main_window, item[1])
                    elif item[0] == "msgbox_warn":
                        QMessageBox.warning(main_window, item[1][0], item[1][1])
                    elif item[0] == "msgbox_info":
                        QMessageBox.information(main_window, item[1][0], item[1][1])
                    elif item[0] == "download_done":
                        def _phase2():
                            _log_1688(main_window, "[1688-发布测试] 已取最新 Cookie，开始上传闲鱼 CDN…")
                            _start_upload_thread(main_window, item[1])
                        main_window._get_web_cookie_then(_phase2)
                    elif item[0] == "fetch_publish":
                        from detail_publish_flow import fetch_publish_via_page_fetch
                        wv = getattr(main_window, "_1688_publish_webview", None)
                        fetch_publish_via_page_fetch(main_window, item[1][0], item[1][1], item[1][2], webview=wv)
                    elif item[0] == "done":
                        if getattr(main_window, "_1688_publish_timer", None):
                            main_window._1688_publish_timer.stop()
                        return
                except Exception as e:
                    _log_1688(main_window, f"[1688-发布测试] 主线程处理回调异常: {e}")

        main_window._1688_publish_timer = QTimer(main_window)
        main_window._1688_publish_timer.timeout.connect(_drain)
        main_window._1688_publish_timer.start(120)

        def _tlog(msg):
            log_queue.put(("log", msg))

        def _upload_via_page_then_publish(mw, temp_files, main_urls, title, desc, price, orig_price, item_properties, item_sku_list, cookie_dict, cat=None, addr=None, item_post_fee_dto=None):
            """在 IM 页内用 fetch(credentials:include) 上传图片，与编辑弹窗一致，避免 Python 直连返回 HTML 导致「闲鱼太累啦」。cat/addr/item_post_fee_dto 来自 detail_dump 时与边采边发布一致。"""
            from publish_1688item import build_publish_data, build_publish_request
            cdn_urls = []
            idx = [0]

            def do_next():
                if idx[0] >= len(temp_files):
                    for p in temp_files:
                        try:
                            if os.path.exists(p):
                                os.remove(p)
                        except Exception:
                            pass
                    if not cdn_urls:
                        urls = main_urls[:9]
                        if not temp_files and getattr(mw, "_1688_use_direct_images", True):
                            _tlog(f"[1688-发布测试] 步骤4 跳过上传，直接使用 1688 主图地址 共 {len(urls)} 张（不上传闲鱼 CDN）")
                        else:
                            _tlog("[1688-发布测试] 步骤4 页面上传全部失败，改用 1688 直链尝试发布…")
                            _tlog(f"[1688-发布测试] 使用 1688 直链 共 {len(urls)} 张，组包并构建发布请求…")
                    else:
                        urls = cdn_urls
                        _tlog(f"[1688-发布测试] 步骤4 完成 共 {len(urls)} 张（页面 fetch 上传）")
                    if not cdn_urls and main_urls and (temp_files or not getattr(mw, "_1688_use_direct_images", True)):
                        _tlog(f"[1688-发布测试] 使用 1688 直链 共 {len(urls)} 张，组包并构建发布请求…")

                    def _run_publish_phase(props_for_publish):
                        """使用给定的 item_properties（可能已替换为 CDN 地址）执行类目获取与发布。"""
                        cat = None

                        def _do_build_and_publish(cat):
                            if cat is None:
                                _tlog("[1688-发布测试] 未使用默认类目，类目为空，发布可能因类目失败")
                            try:
                                data_obj = build_publish_data(
                                    title=title,
                                    desc=desc[:5000] if len(desc) > 5000 else desc,
                                    price_yuan=price,
                                    image_urls=urls,
                                    orig_price_yuan=orig_price if orig_price is not None else price,
                                    cat=cat,
                                    addr=addr,
                                    item_properties=props_for_publish,
                                    item_sku_list=item_sku_list,
                                    item_post_fee_dto=item_post_fee_dto,
                                )
                                pub_props = data_obj.get("publishItemProperties") or data_obj.get("itemProperties") or []
                                pv_total = sum(len(p.get("propertyValues") or []) for p in pub_props if isinstance(p, dict))
                                pv_with_img = sum(1 for p in pub_props if isinstance(p, dict) for x in (p.get("propertyValues") or []) if isinstance(x, dict) and x.get("propertyValueImage"))
                                _tlog("[1688-发布测试] 发布数据组包完成: publishItemProperties 共 %d 个属性、%d 个属性值，其中带 SKU 规格图(propertyValueImage): %d 个" % (len(pub_props), pv_total, pv_with_img))
                                if pv_with_img:
                                    _tlog("[1688-发布测试] SKU 规格图: 已使用闲鱼 CDN 地址填入 propertyValueImage，发布后应可正常显示")
                                if props_for_publish and pv_with_img == 0:
                                    _tlog("[1688-发布测试] 警告: 解析时有规格图但组包后为 0，请检查 _normalize_item_properties_2_150 是否保留 propertyValueImage")
                                _tlog("[1688-发布测试] 发布数据已准备完成（不再生成本地 JSON，直接从数据库读取）")
                                url, body_str = build_publish_request(cookie_dict, data_obj)
                                if not url or body_str is None:
                                    _tlog("[1688-发布测试] 步骤5 失败: 构建请求失败，请检查 Cookie")
                                    log_queue.put(("msgbox_warn", ("提示", "构建请求失败，请检查 Cookie")))
                                    log_queue.put(("done", None))
                                    return
                                _tlog("[1688-发布测试] 步骤5 完成，已提交闲鱼 IM 页面 fetch，等待返回…")
                                def on_pub_done(pub_result):
                                    if pub_result.get("success"):
                                        item_id_new = pub_result.get("item_id", "")
                                        _log_1688(mw, f"[1688-发布测试] 步骤6 发布成功 闲鱼商品ID={item_id_new}")
                                    else:
                                        err = pub_result.get("error", "未知")
                                        _log_1688(mw, f"[1688-发布测试] 步骤6 发布失败: {err}")
                                    log_queue.put(("done", None))
                                log_queue.put(("fetch_publish", (url, body_str, on_pub_done)))
                            except Exception as ex:
                                _tlog(f"[1688-发布测试] 组包/发布异常: {ex}")
                                log_queue.put(("msgbox_warn", ("发布测试", str(ex))))
                                log_queue.put(("done", None))

                        if urls and cookie_dict:
                            from publish_1688item import build_recommend_category_request, parse_recommend_category_response
                            _tlog("[1688-发布测试] 正在根据第一张主图自动获取推荐类目（IM 页面内 fetch，同源，与「我卖出」一致）…")
                            v = mw._current_webview() if callable(getattr(mw, "_current_webview", None)) else None
                            if v and v.page():
                                rec_url, rec_body = build_recommend_category_request(cookie_dict, urls[0])
                                if rec_url and rec_body:
                                    url_esc = json.dumps(rec_url)
                                    body_esc = json.dumps(rec_body)
                                    script = (
                                        "window.__xianyuRecommendCategoryJson = null;"
                                        "fetch(" + url_esc + ", { method: 'POST', body: " + body_esc + ", credentials: 'include', headers: { 'Content-Type': 'application/x-www-form-urlencoded' } })"
                                        ".then(function(r){ return r.text(); })"
                                        ".then(function(t){ window.__xianyuRecommendCategoryJson = t; })"
                                        ".catch(function(){ window.__xianyuRecommendCategoryJson = '__ERROR__'; });"
                                    )
                                    v.page().runJavaScript(script, lambda _: None)
                                    poll_interval_ms = 350
                                    max_attempts = 45
                                    def poll(attempt=0):
                                        if attempt >= max_attempts:
                                            _tlog("[1688-发布测试] 自动获取类目失败: 页面 fetch 超时")
                                            _do_build_and_publish(None)
                                            return
                                        def on_val(val):
                                            if val is None or (isinstance(val, str) and val == ""):
                                                QTimer.singleShot(poll_interval_ms, lambda: poll(attempt + 1))
                                                return
                                            if val == "__ERROR__":
                                                _tlog("[1688-发布测试] 自动获取类目失败: 页面 fetch 网络错误")
                                                _do_build_and_publish(None)
                                                return
                                            try:
                                                _preview = (val or "")[:2000]
                                                if len(val or "") > 2000:
                                                    _preview += "…(共 %d 字)" % len(val)
                                                _tlog("[1688-发布测试] 推荐类目接口原始响应: %s" % _preview)
                                                _j = json.loads(val)
                                                _tlog("[1688-发布测试] 推荐类目响应顶层键: %s" % list(_j.keys()) if isinstance(_j, dict) else type(_j).__name__)
                                                _data = _j.get("data") if isinstance(_j, dict) else None
                                                if isinstance(_data, dict):
                                                    _tlog("[1688-发布测试] 推荐类目 data 键: %s" % list(_data.keys()))
                                            except Exception as _e:
                                                _tlog("[1688-发布测试] 打印推荐类目响应时出错: %s" % _e)
                                            rec_cat, reason = parse_recommend_category_response(val)
                                            if rec_cat:
                                                cid = rec_cat.get("catId") or rec_cat.get("channelCatId") or ""
                                                cname = rec_cat.get("catName") or ""
                                                _tlog("[1688-发布测试] 自动获取类目成功（IM 页面同源），已使用: catId=%s channelCatId=%s catName=%s" % (cid, rec_cat.get("channelCatId") or "", cname))
                                                _do_build_and_publish(rec_cat)
                                            else:
                                                _tlog("[1688-发布测试] 自动获取类目失败: %s" % (reason or ""))
                                                _do_build_and_publish(None)
                                        if v and v.page():
                                            v.page().runJavaScript("window.__xianyuRecommendCategoryJson", on_val)
                                    QTimer.singleShot(poll_interval_ms, lambda: poll(0))
                                    return
                            else:
                                _tlog("[1688-发布测试] 无可用 IM 页面或无法构建推荐类目请求，不兜底，类目为空")
                        _do_build_and_publish(cat)

                    sku_urls = _collect_sku_image_urls_from_properties(item_properties)
                    if not sku_urls:
                        _tlog("[1688-发布测试] 步骤4b 未发现 SKU 规格图，不尝试上传，发布 JSON 中无 SKU 规格图(propertyValueImage)")
                        _run_publish_phase(item_properties)
                        return
                    if getattr(mw, "_1688_use_direct_images", True):
                        _tlog("[1688-发布测试] 步骤4b 尝试直接使用 1688 图片地址（不上传闲鱼 CDN），共 %d 张，发布后看规格图是否显示" % len(sku_urls))
                        _run_publish_phase(item_properties)
                        return
                    _tlog("[1688-发布测试] 步骤4b 尝试上传 SKU 规格图到闲鱼 CDN，共 %d 张；上传成功后将写入发布数据" % len(sku_urls))
                    sku_temp_list = []
                    for i, u in enumerate(sku_urls):
                        path = _download_url_to_temp(u)
                        if path:
                            sku_temp_list.append((u, path))
                        else:
                            _tlog("[1688-发布测试] 步骤4b SKU 图 第 %d/%d 张 下载失败（跳过上传）" % (i + 1, len(sku_urls)))
                    if not sku_temp_list:
                        _tlog("[1688-发布测试] 步骤4b 无 SKU 图下载成功，使用原 item_properties 发布")
                        _run_publish_phase(item_properties)
                        return
                    sku_cdn_map = {}
                    sku_idx = [0]

                    def do_sku_next():
                        if sku_idx[0] >= len(sku_temp_list):
                            ok_count = len(sku_cdn_map)
                            fail_count = len(sku_temp_list) - ok_count
                            _tlog("[1688-发布测试] 步骤4b SKU 规格图上传结果: 成功=%d 张，失败=%d 张，是否成功=%s" % (ok_count, fail_count, "是" if ok_count > 0 else "否"))
                            if ok_count:
                                props_final = _replace_sku_images_in_properties(item_properties, sku_cdn_map)
                                _tlog("[1688-发布测试] 步骤4b 已将 %d 个规格图替换为闲鱼 CDN，将写入发布 JSON(propertyValueImage)" % ok_count)
                            else:
                                props_final = item_properties
                                _tlog("[1688-发布测试] 步骤4b 无 SKU 图上传成功，发布 JSON 将不包含 SKU 规格图（可能不显示）")
                            for _, path in sku_temp_list:
                                try:
                                    if os.path.exists(path):
                                        os.remove(path)
                                except Exception:
                                    pass
                            _run_publish_phase(props_final)
                            return
                        cur = sku_idx[0]
                        u, path = sku_temp_list[cur]
                        def on_sku_done(url, err):
                            if url:
                                sku_cdn_map[u] = url
                                _tlog("[1688-发布测试] 步骤4b SKU 图 第 %d/%d 张 上传成功" % (cur + 1, len(sku_temp_list)))
                            else:
                                _tlog("[1688-发布测试] 步骤4b SKU 图 第 %d/%d 张 上传失败: %s" % (cur + 1, len(sku_temp_list), err or ""))
                            sku_idx[0] += 1
                            do_sku_next()
                        mw._upload_image_for_edit(path, on_sku_done, is_sku=True)
                    do_sku_next()
                    return
                path = temp_files[idx[0]]
                _tlog(f"[1688-发布测试] 步骤4 上传第 {idx[0]+1}/{len(temp_files)} 张（页面 fetch）…")

                def on_one_done(url, err):
                    if url:
                        cdn_urls.append(url)
                    _tlog(f"[1688-发布测试] 步骤4 上传第 {idx[0]+1}/{len(temp_files)} 张" + ("完成" if url else " 失败: " + (err or "")))
                    idx[0] += 1
                    do_next()

                mw._upload_image_for_edit(path, on_one_done)

            do_next()

        def _start_upload_thread(mw, data):
            if len(data) >= 11:
                temp_files, title, desc, price, main_urls, item_properties, item_sku_list, orig_price, cat, addr, item_post_fee_dto = data[:11]
            elif len(data) >= 8:
                temp_files, title, desc, price, main_urls, item_properties, item_sku_list, orig_price = data[:8]
                cat, addr, item_post_fee_dto = None, None, None
            else:
                temp_files, title, desc, price, main_urls = data[:5]
                item_properties, item_sku_list, orig_price = None, None, price
                cat, addr, item_post_fee_dto = None, None, None
            # 获取不到推荐类目时不使用默认类目，宁可发布失败（默认类目已注释）
            # if cat is None:
            #     try:
            #         from publish_1688item import DEFAULT_CAT_1688
            #         cat = DEFAULT_CAT_1688
            #     except Exception:
            #         pass
            if item_properties and item_sku_list and len(item_sku_list) > 20:
                item_properties, item_sku_list = _cap_1688_sku_for_publish(item_properties, item_sku_list, max_skus=20)
                _tlog("[1688-发布测试] 多规格已截断为前 20 个 SKU")
            if item_properties:
                from publish_1688item import _normalize_item_properties_2_150
                item_properties, _ = _normalize_item_properties_2_150(item_properties)
            cookie_dict = dict(getattr(mw, "cookie_dict", None) or {})

            if getattr(mw, "_upload_image_for_edit", None):
                _tlog(f"[1688-发布测试] 步骤4 上传闲鱼 CDN 共 {len(temp_files)} 张（在 IM 页内 fetch 上传，与编辑弹窗一致）…")
                _upload_via_page_then_publish(mw, temp_files, main_urls, title, desc, price, orig_price, item_properties, item_sku_list, cookie_dict, cat=cat, addr=addr, item_post_fee_dto=item_post_fee_dto)
            else:
                def upload_work():
                    try:
                        _tlog(f"[1688-发布测试] 步骤4 上传闲鱼 CDN 共 {len(temp_files)} 张（使用 Cookie 直连）…")
                        cookie_str = "; ".join(f"{k}={v}" for k, v in cookie_dict.items() if v)
                        import asyncio
                        from publish_1688item import upload_image, build_publish_data, build_publish_request
                        async def upload_all():
                            uploaded = []
                            for idx, path in enumerate(temp_files):
                                try:
                                    u = await upload_image(cookie_str, path)
                                    uploaded.append(u)
                                    _tlog(f"[1688-发布测试] 步骤4 上传第 {idx+1}/{len(temp_files)} 张完成")
                                except Exception as e:
                                    _tlog(f"[1688-发布测试] 步骤4 上传第 {idx+1}/{len(temp_files)} 张失败: {e}")
                                try:
                                    os.remove(path)
                                except Exception:
                                    pass
                            return uploaded
                        loop = asyncio.new_event_loop()
                        asyncio.set_event_loop(loop)
                        try:
                            cdn_urls = loop.run_until_complete(upload_all())
                        finally:
                            loop.close()
                        for p in temp_files:
                            try:
                                if os.path.exists(p):
                                    os.remove(p)
                            except Exception:
                                pass
                        if not cdn_urls:
                            cdn_urls = main_urls[:9]
                            if not temp_files and getattr(main_window, "_1688_use_direct_images", True):
                                _tlog(f"[1688-发布测试] 步骤4 跳过上传，直接使用 1688 主图地址 共 {len(cdn_urls)} 张（不上传闲鱼 CDN）")
                            else:
                                _tlog("[1688-发布测试] 步骤4 上传闲鱼 CDN 全部失败，改用 1688 图片直链尝试发布…")
                                _tlog(f"[1688-发布测试] 使用 1688 直链 共 {len(cdn_urls)} 张，组包并构建发布请求…")
                        else:
                            _tlog(f"[1688-发布测试] 步骤4 完成 共 {len(cdn_urls)} 张，组包并构建发布请求…")
                        # 步骤4b：将 SKU 规格图上传闲鱼 CDN，替换 propertyValueImage 为 CDN 地址，便于发布后显示
                        item_properties_to_use = item_properties
                        sku_urls = _collect_sku_image_urls_from_properties(item_properties)
                        if not sku_urls:
                            _tlog("[1688-发布测试] 步骤4b 未发现 SKU 规格图，不尝试上传，发布 JSON 中无 SKU 规格图(propertyValueImage)")
                        elif getattr(main_window, "_1688_use_direct_images", True):
                            _tlog("[1688-发布测试] 步骤4b 尝试直接使用 1688 图片地址（不上传闲鱼 CDN），共 %d 张，发布后看规格图是否显示" % len(sku_urls))
                            # item_properties_to_use 已是 item_properties，内含 1688 大图 URL
                        elif sku_urls:
                            _tlog("[1688-发布测试] 步骤4b 尝试上传 SKU 规格图到闲鱼 CDN，共 %d 张；上传成功后将写入发布数据" % len(sku_urls))
                            url_to_cdn = {}
                            sku_temp_paths = []
                            for i, u in enumerate(sku_urls):
                                path = _download_url_to_temp(u)
                                if not path:
                                    _tlog("[1688-发布测试] 步骤4b SKU 图 第 %d/%d 张 下载失败（跳过上传）" % (i + 1, len(sku_urls)))
                                    continue
                                sku_temp_paths.append((u, path))
                            ok, fail = 0, 0
                            loop_sku = asyncio.new_event_loop()
                            asyncio.set_event_loop(loop_sku)
                            try:
                                for i, (u, path) in enumerate(sku_temp_paths):
                                    try:
                                        cdn_url = loop_sku.run_until_complete(upload_image(cookie_str, path, for_sku=True))
                                        url_to_cdn[u] = cdn_url
                                        ok += 1
                                        _tlog("[1688-发布测试] 步骤4b SKU 图 第 %d/%d 张 上传成功" % (i + 1, len(sku_urls)))
                                    except Exception as e:
                                        fail += 1
                                        _tlog("[1688-发布测试] 步骤4b SKU 图 第 %d/%d 张 上传失败: %s" % (i + 1, len(sku_urls), e))
                                    try:
                                        os.remove(path)
                                    except Exception:
                                        pass
                            finally:
                                loop_sku.close()
                            _tlog("[1688-发布测试] 步骤4b SKU 规格图上传结果: 成功=%d 张，失败=%d 张，是否成功=%s" % (ok, fail, "是" if ok > 0 else "否"))
                            if url_to_cdn:
                                item_properties_to_use = _replace_sku_images_in_properties(item_properties, url_to_cdn)
                                _tlog("[1688-发布测试] 步骤4b 已将 %d 个规格图替换为闲鱼 CDN，将写入发布 JSON(propertyValueImage)" % len(url_to_cdn))
                            else:
                                _tlog("[1688-发布测试] 步骤4b 无 SKU 图上传成功，发布 JSON 将不包含 SKU 规格图（可能不显示）")
                        # 推荐类目仅支持 IM 页面内 fetch（本分支为 Cookie 直连上传，无页面，不做任何兜底）
                        cat = None
                        _tlog("[1688-发布测试] 当前为 Cookie 直连上传，推荐类目仅支持 IM 页面 fetch，类目为空，发布可能因类目失败")
                        data_obj = build_publish_data(
                            title=title,
                            desc=desc[:5000] if len(desc) > 5000 else desc,
                            price_yuan=price,
                            image_urls=cdn_urls,
                            orig_price_yuan=orig_price if orig_price is not None else price,
                            cat=cat,
                            addr=addr,
                            item_properties=item_properties_to_use,
                            item_sku_list=item_sku_list,
                            item_post_fee_dto=item_post_fee_dto,
                        )
                        pub_props = data_obj.get("publishItemProperties") or data_obj.get("itemProperties") or []
                        pv_with_img = sum(1 for p in pub_props if isinstance(p, dict) for x in (p.get("propertyValues") or []) if isinstance(x, dict) and x.get("propertyValueImage"))
                        _tlog("[1688-发布测试] 发布数据组包完成: publishItemProperties 共 %d 个属性，带 SKU 规格图(propertyValueImage): %d 个" % (len(pub_props), pv_with_img))
                        if pv_with_img:
                            _tlog("[1688-发布测试] SKU 规格图: 已使用闲鱼 CDN 地址填入 propertyValueImage，发布后应可正常显示")
                        # 完全照抄闲鱼详情 dump：键顺序、结构一致
                        _tlog("[1688-发布测试] 发布数据已准备完成（不再生成本地 JSON，直接从数据库读取）")
                        url, body_str = build_publish_request(cookie_dict, data_obj)
                        if not url or body_str is None:
                            _tlog("[1688-发布测试] 步骤5 失败: 构建请求失败，请检查 Cookie")
                            log_queue.put(("msgbox_warn", ("提示", "构建请求失败，请检查 Cookie")))
                            log_queue.put(("done", None))
                            return
                        _tlog("[1688-发布测试] 步骤5 完成，已提交闲鱼 IM 页面 fetch，等待返回…")
                        def on_done(pub_result):
                            if pub_result.get("success"):
                                item_id_new = pub_result.get("item_id", "")
                                _log_1688(mw, f"[1688-发布测试] 步骤6 发布成功 闲鱼商品ID={item_id_new}")
                            else:
                                err = pub_result.get("error", "未知")
                                _log_1688(mw, f"[1688-发布测试] 步骤6 发布失败: {err}")
                            log_queue.put(("done", None))
                        log_queue.put(("fetch_publish", (url, body_str, on_done)))
                    except Exception as e:
                        _tlog(f"[1688-发布测试] 上传/发布异常: {e}")
                        log_queue.put(("msgbox_warn", ("发布测试", f"异常: {e}")))
                        log_queue.put(("done", None))
                threading.Thread(target=upload_work, daemon=True).start()

        def work():
            try:
                _tlog("[1688-发布测试] 步骤1 从数据库读取待发布记录…")
                db = None
                if hasattr(main_window, "get_current_db"):
                    try:
                        db = main_window.get_current_db()
                    except Exception:
                        db = None
                if not db:
                    db = getattr(main_window, "db_manager", None)
                if not db:
                    _tlog("[1688-发布测试] 数据库未连接")
                    log_queue.put(("msgbox_warn", ("提示", "数据库未连接")))
                    log_queue.put(("done", None))
                    return
                
                # 使用 get_current_username 获取当前用户名
                from auth_local import get_current_username
                collector = get_current_username() or "admin"
                pending_items = db.get_item1688_pending_list(limit=1, collector_username=collector)
                if not pending_items:
                    _tlog("[1688-发布测试] 无待发布记录")
                    log_queue.put(("msgbox_warn", ("提示", "数据库中无待发布的 1688 商品")))
                    log_queue.put(("done", None))
                    return
                
                item = pending_items[0]
                _tlog("[1688-发布测试] 步骤1 完成，读取到记录 id=%s offer_id=%s" % (item.get("id"), item.get("offer_id")))
                
                # 解析字段
                title = (item.get("title") or "采集商品")[:30]
                # 商品属性从 source_json 中取
                source_json = item.get("source_json") or "{}"
                try:
                    source_data = json.loads(source_json) if isinstance(source_json, str) else {}
                except:
                    source_data = {}
                attrs = source_data.get("productAttributes", [])
                attrs_str = _format_product_attributes_readable(attrs)
                desc_parts = [item.get("title"), attrs_str, source_data.get("detailDesc", "")]
                desc = "\n".join(p for p in desc_parts if p) or title or "采集商品"
                
                price = _1688_excel_parse_price(item.get("price"))
                orig_price = price
                
                # SKU
                sku_map_str = item.get("sku_map_json") or ""
                if sku_map_str and sku_map_str.startswith("["):
                    _tlog("[1688-发布测试] 从数据库读取 SKU，共 %d 字符" % len(sku_map_str))
                else:
                    _tlog("[1688-发布测试] 无 SKU 数据，将按单规格发布")
                
                item_properties, item_sku_list = None, None
                if sku_map_str:
                    try:
                        item_properties, item_sku_list = _1688_excel_sku_to_xianyu("", sku_map_str, main_price_yuan=price)
                        if item_properties and item_sku_list:
                            pv_img_count = sum(1 for p in (item_properties or []) if isinstance(p, dict) for x in (p.get("propertyValues") or []) if isinstance(x, dict) and x.get("propertyValueImage"))
                            _tlog("[1688-发布测试] 解析成功: %d 条 SKU；带图规格值: %d 个" % (len(item_sku_list), pv_img_count))
                        else:
                            _tlog("[1688-发布测试] SKU 解析返回空")
                    except Exception as e:
                        _tlog("[1688-发布测试] SKU 解析异常: %s" % e)
                
                if item_properties is None or item_sku_list is None:
                    if price is None or price <= 0:
                        price = 1.0
                    orig_price = orig_price or price
                    item_properties = None
                    item_sku_list = None
                    _tlog("[1688-发布测试] 无 SKU，按单规格发布")
                else:
                    if (price is None or price <= 0) and item_sku_list:
                        try:
                            price = int(item_sku_list[0].get("priceInCent", 0)) / 100.0
                        except (TypeError, ValueError):
                            price = 1.0
                    orig_price = orig_price or price
                    _tlog(f"[1688-发布测试] 解析出 {len(item_sku_list)} 条 SKU")
                
                # 发货地处理
                cat, item_post_fee_dto = None, None
                location_str = (item.get("location") or "").strip()
                addr = None
                if location_str:
                    addr = {"city": location_str, "area": location_str}
                    try:
                        from fetch_item_detail import fill_item_addr_if_incomplete
                        cookie_str = getattr(main_window, "cookie_str", "") or ""
                        addr = fill_item_addr_if_incomplete(addr, cookie_str)
                    except Exception as e:
                        _tlog("[1688-发布测试] 发货地 POI 补全异常: %s" % e)
                        addr = None
                    if addr and addr.get("poiId") and addr.get("divisionId") and addr.get("gps"):
                        _tlog("[1688-发布测试] 使用发货地「%s」补全 POI 后发布" % location_str[:30])
                    else:
                        _tlog("[1688-发布测试] 发货地「%s」补全失败，将使用默认地址" % location_str[:30])
                        addr = None
                
                _tlog("[1688-发布测试] 发布类目将使用主图推荐类目（自动获取）")
                
                # 主图 URL 列表
                try:
                    main_urls = json.loads(item.get("image_urls_json") or "[]")
                    if not isinstance(main_urls, list):
                        main_urls = []
                except:
                    main_urls = []
                main_urls = [u.strip() for u in main_urls if u.strip()][:9]
                _tlog(f"[1688-发布测试] 步骤2 第一行 标题={title[:20]}… 价格={price} 主图数={len(main_urls)}")
                if not main_urls:
                    _tlog("[1688-发布测试] 步骤2 失败: 第一条无主图URL")
                    log_queue.put(("msgbox_warn", ("提示", "第一条无主图URL列表")))
                    log_queue.put(("done", None))
                    return
                if getattr(main_window, "_1688_use_direct_images", True):
                    _tlog(f"[1688-发布测试] 步骤3 跳过下载，直接使用 1688 主图地址 共 {len(main_urls)} 张（不上传闲鱼 CDN）")
                    temp_files = []
                else:
                    _tlog(f"[1688-发布测试] 步骤3 开始下载主图 共 {len(main_urls)} 张…")
                    temp_files = []
                    for i, url in enumerate(main_urls):
                        path = _download_url_to_temp(url, 15)
                        if path:
                            temp_files.append(path)
                            _tlog(f"[1688-发布测试] 步骤3 下载第 {i+1}/{len(main_urls)} 张完成")
                        else:
                            _tlog(f"[1688-发布测试] 步骤3 下载第 {i+1}/{len(main_urls)} 张失败")
                    if not temp_files:
                        _tlog("[1688-发布测试] 步骤3 失败: 主图下载全部失败")
                        log_queue.put(("msgbox_warn", ("提示", "主图下载失败")))
                        log_queue.put(("done", None))
                        return
                    _tlog("[1688-发布测试] 步骤3 完成，等待主线程取最新 Cookie 后上传（与商品管理发布一致）…")
                log_queue.put(("download_done", (temp_files, title, desc, price, main_urls, item_properties, item_sku_list, orig_price, cat, addr, item_post_fee_dto)))
            except Exception as e:
                _tlog(f"[1688-发布测试] 异常: {e}")
                log_queue.put(("msgbox_warn", ("发布测试", f"异常: {e}")))
                log_queue.put(("done", None))
        t = threading.Thread(target=work, daemon=True)
        t.start()
    if hasattr(main_window, "_get_web_cookie_then"):
        main_window._get_web_cookie_then(after)
    else:
        after()


def _on_1688_export_detail_json(main_window):
    """将本次详情采集结果 _collect_1688_detail_results 导出为 JSON 文件。"""
    results = getattr(main_window, "_collect_1688_detail_results", None) or []
    if not results:
        QMessageBox.information(main_window, "提示", "暂无详情采集结果，请先点「开始采集详情」完成采集。")
        return
    path, _ = QFileDialog.getSaveFileName(main_window, "导出 1688 详情 JSON", "", "JSON (*.json)")
    if not path:
        return
    try:
        with open(path, "w", encoding="utf-8") as f:
            json.dump(results, f, ensure_ascii=False, indent=2)
        _log_1688(main_window, f"[1688] 已导出 {len(results)} 条详情到: {path}")
        QMessageBox.information(main_window, "成功", f"已导出 {len(results)} 条到\n{path}")
    except Exception as e:
        _log_1688(main_window, f"[1688] 导出失败: {e}")
        QMessageBox.warning(main_window, "导出失败", str(e))


def _on_1688_single_or_shop(main_window):
    """根据下拉框选择执行单商品采集或整店采集（共用同一输入框）"""
    raw = (main_window.collect_1688_single_or_shop_input.text() or "").strip()
    is_single = (main_window.collect_1688_mode_combo.currentIndex() == 0)  # 0=单商品采集
    if is_single:
        if not raw:
            QMessageBox.warning(main_window, "提示", "请输入 1688 商品 ID 或详情页 URL")
            return
        import re
        offer_id = None
        if re.match(r"^\d{8,}$", raw):
            offer_id = raw
        else:
            m = re.search(r"(?:detail\.1688\.com/offer/|offerId=)(\d+)", raw, re.I)
            if m:
                offer_id = m.group(1)
        if offer_id and _get_1688_webview(main_window):
            url = f"https://detail.1688.com/offer/{offer_id}.html"
            main_window.collect_1688_webview.setUrl(QUrl(url))
            _log_1688(main_window, f"[1688] 已在页面打开: {url}")
        else:
            _log_1688(main_window, "[1688] 单商品采集：请在上方 1688 页面中打开该商品，使用油猴脚本采集详情并导入。")
    else:
        if not raw:
            QMessageBox.warning(main_window, "提示", "请输入 1688 店铺链接或 memberId")
            return
        _log_1688(main_window, "[1688] 整店采集可后续接入；当前请在上方 1688 页面进入店铺后配合脚本采集。")


def build_1688_collect_tab(main_window):
    """构建 1688 采集标签页：上方 1688 搜索页，下方设置采集功能区（与图2一致）。"""
    main_window._collect_1688_task_list = []
    main_window._collect_1688_popups = []  # 弹窗列表，防止被回收
    bridge = _1688WorkerBridge(main_window)
    main_window._collect_1688_bridge = bridge
    bridge.log_msg.connect(lambda msg: _log_1688(main_window, msg))
    bridge.task_done.connect(lambda t, kw, done: _finish_1688_task(main_window, t, kw, done))

    container = QWidget()
    layout = QVBoxLayout(container)
    layout.setContentsMargins(0, 0, 0, 0)

    if QWebEngineView is not None:
        main_window.collect_1688_webview = QWebEngineView()
        if QWebEnginePage is not None:
            # 使用持久化 Profile，Cookie 写入 .browser_data/1688_storage，重启后无需重新登录
            profile = _create_1688_profile(main_window)
            if profile is None:
                profile = QWebEngineProfile.defaultProfile() if QWebEngineProfile else None
            if profile is not None:
                main_window.collect_1688_profile = profile  # 保持引用，避免被回收
                page = _1688WebPage(profile, main_window.collect_1688_webview, main_window._collect_1688_popups)
                main_window.collect_1688_webview.setPage(page)
        main_window.collect_1688_webview.setUrl(QUrl(URL_1688_SEARCH))
        main_window.collect_1688_webview.setMinimumHeight(280)
    else:
        main_window.collect_1688_webview = QLabel("未安装 PyQt6 WebEngine，无法加载 1688 页面。请安装 PyQt6-WebEngine。")
        main_window.collect_1688_webview.setMinimumHeight(120)

    splitter = QSplitter(Qt.Orientation.Vertical)
    splitter.addWidget(main_window.collect_1688_webview)

    # ---------- 设置采集的功能区 ----------
    panel = QWidget()
    panel_layout = QVBoxLayout(panel)
    panel_layout.setContentsMargins(8, 8, 8, 16)

    # 采集参数行（关键字通过「导入采集」弹窗添加，不再使用关键字输入框）
    kw_row = QHBoxLayout()
    kw_row.addWidget(QLabel("采集多少页"))
    main_window.collect_1688_pages_input = QLineEdit()
    main_window.collect_1688_pages_input.setPlaceholderText("5")
    main_window.collect_1688_pages_input.setText("5")
    main_window.collect_1688_pages_input.setMaximumWidth(50)
    kw_row.addWidget(main_window.collect_1688_pages_input)
    kw_row.addWidget(QLabel("  页面稳定(秒)"))
    main_window.collect_1688_page_stable_sec_input = QLineEdit()
    main_window.collect_1688_page_stable_sec_input.setPlaceholderText("6")
    main_window.collect_1688_page_stable_sec_input.setText("6")
    main_window.collect_1688_page_stable_sec_input.setMaximumWidth(42)
    main_window.collect_1688_page_stable_sec_input.setToolTip("打开搜索页或翻页加载后，等待多少秒再执行 JS 采集")
    kw_row.addWidget(main_window.collect_1688_page_stable_sec_input)
    kw_row.addWidget(QLabel("  每页采集"))
    main_window.collect_1688_max_items_input = QLineEdit()
    main_window.collect_1688_max_items_input.setPlaceholderText("0=本页全部")
    main_window.collect_1688_max_items_input.setText("60")
    main_window.collect_1688_max_items_input.setMaximumWidth(52)
    main_window.collect_1688_max_items_input.setToolTip("每页最多取几条，0 或不填表示本页全部取")
    kw_row.addWidget(main_window.collect_1688_max_items_input)
    kw_row.addWidget(QLabel("条"))
    kw_row.addWidget(QLabel("  每采集"))
    main_window.collect_1688_pause_every_input = QLineEdit()
    main_window.collect_1688_pause_every_input.setPlaceholderText("15")
    main_window.collect_1688_pause_every_input.setText("15")
    main_window.collect_1688_pause_every_input.setMaximumWidth(42)
    kw_row.addWidget(main_window.collect_1688_pause_every_input)
    kw_row.addWidget(QLabel("条暂停"))
    main_window.collect_1688_pause_input = QLineEdit()
    main_window.collect_1688_pause_input.setPlaceholderText("15-20")
    main_window.collect_1688_pause_input.setText("15-20")
    main_window.collect_1688_pause_input.setMaximumWidth(80)
    kw_row.addWidget(main_window.collect_1688_pause_input)
    kw_row.addWidget(QLabel("秒"))
    btn_import = QPushButton("导入采集")
    btn_import.clicked.connect(lambda: _on_1688_import(main_window))
    btn_import.setStyleSheet("QPushButton { background: #2196F3; color: white; padding: 6px 12px; }")
    kw_row.addWidget(btn_import)
    btn_add_queue = QPushButton("加入队列")
    btn_add_queue.setToolTip("将当前 1688 搜索页加入队列一条；请先在左侧打开 1688 搜索页再点")
    btn_add_queue.clicked.connect(lambda: _on_1688_add_queue(main_window))
    btn_add_queue.setStyleSheet("QPushButton { background: #4CAF50; color: white; padding: 6px 12px; }")
    kw_row.addWidget(btn_add_queue)
    btn_start = QPushButton("开始采集")
    btn_start.clicked.connect(lambda: _on_1688_start(main_window))
    btn_start.setStyleSheet("QPushButton { background: #4CAF50; color: white; padding: 6px 12px; }")
    kw_row.addWidget(btn_start)
    btn_pause = QPushButton("暂停列队")
    btn_pause.clicked.connect(lambda: _on_1688_pause(main_window))
    btn_pause.setStyleSheet("QPushButton { background: #f44336; color: white; padding: 6px 12px; }")
    kw_row.addWidget(btn_pause)
    btn_clear = QPushButton("清空列队")
    btn_clear.clicked.connect(lambda: _on_1688_clear(main_window))
    btn_clear.setStyleSheet("QPushButton { background: #f44336; color: white; padding: 6px 12px; }")
    kw_row.addWidget(btn_clear)
    btn_edge = QPushButton("边采边发")
    btn_edge.setStyleSheet("QPushButton { background: #673AB7; color: white; padding: 6px 12px; }")
    btn_edge.clicked.connect(lambda: _on_1688_edge_publish(main_window))
    kw_row.addWidget(btn_edge)
    btn_keywords = QPushButton("关键字列表")
    btn_keywords.setToolTip("用本机默认浏览器打开关键字列表（category-nav.html）")
    btn_keywords.setStyleSheet("QPushButton { background: #009688; color: white; padding: 6px 12px; }")
    btn_keywords.clicked.connect(lambda: _on_1688_open_keyword_list(main_window))
    kw_row.addWidget(btn_keywords)
    btn_exclude_keywords = QPushButton("排除关键字")
    btn_exclude_keywords.setToolTip("添加过滤关键字：搜索获取商品列表时，标题包含任一关键字的商品将不采集")
    btn_exclude_keywords.setStyleSheet("QPushButton { background: #FF9800; color: white; padding: 6px 12px; }")
    btn_exclude_keywords.clicked.connect(lambda: _on_1688_exclude_keywords_dialog(main_window))
    kw_row.addWidget(btn_exclude_keywords)
    btn_page_help = QPushButton("功能说明")
    btn_page_help.setToolTip("查看本页功能说明，可在「全局设置」-「各页面的功能说明」中编辑")
    btn_page_help.setStyleSheet("QPushButton { background: #607D8B; color: white; padding: 6px 12px; }")
    btn_page_help.clicked.connect(lambda: _on_1688_page_help(main_window))
    kw_row.addWidget(btn_page_help)
    kw_row.addStretch()
    panel_layout.addLayout(kw_row)

    # 任务表
    main_window.collect_1688_task_table = QTableWidget()
    main_window.collect_1688_task_table.setColumnCount(9)
    main_window.collect_1688_task_table.setHorizontalHeaderLabels(["ID", "关键字", "采集人", "页数", "暂停(秒)", "状态", "发布状态", "创建时间", "筛选条件"])
    for col in (0, 2, 3, 4, 5, 6):
        main_window.collect_1688_task_table.horizontalHeader().setSectionResizeMode(col, QHeaderView.ResizeMode.Interactive)
    main_window.collect_1688_task_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
    main_window.collect_1688_task_table.horizontalHeader().setSectionResizeMode(8, QHeaderView.ResizeMode.Stretch)
    main_window.collect_1688_task_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    main_window.collect_1688_task_table.setMaximumHeight(160)
    panel_layout.addWidget(main_window.collect_1688_task_table)

    # 从持久化表恢复 1688 任务队列（含采集人），重启后列表恢复
    db = getattr(main_window, "db", None)
    if db:
        try:
            tasks = db.get_collect_1688_tasks()
            if tasks:
                main_window._collect_1688_task_list = tasks
                _apply_1688_tasks_to_table(main_window, tasks)
        except Exception:
            pass

    # 根据列表采集详情（使用上面「开始采集」得到的商品 ID）
    detail_row = QHBoxLayout()
    detail_row.addWidget(QLabel("根据列表采集详情:"))
    btn_detail_collect = QPushButton("开始采集详情")
    btn_detail_collect.setToolTip("使用刚采集到的商品 ID 列表，逐个打开详情页并提取标题、图片、SKU 等（与油猴脚本一致）")
    btn_detail_collect.clicked.connect(lambda: _on_1688_start_detail_collect(main_window))
    btn_detail_collect.setStyleSheet("QPushButton { background: #2196F3; color: white; padding: 6px 12px; }")
    detail_row.addWidget(btn_detail_collect)
    btn_export_detail = QPushButton("导出本次详情 JSON")
    btn_export_detail.setToolTip("将本次采集到的详情列表保存为 JSON 文件")
    btn_export_detail.clicked.connect(lambda: _on_1688_export_detail_json(main_window))
    detail_row.addWidget(btn_export_detail)
    btn_publish_test = QPushButton("发布测试")
    btn_publish_test.setToolTip("用数据库第一条待发布 1688 商品发到闲鱼（仅图片，不发布视频）")
    btn_publish_test.setStyleSheet("QPushButton { background: #f44336; color: white; padding: 6px 12px; }")
    btn_publish_test.clicked.connect(lambda: _on_1688_publish_test(main_window))
    detail_row.addWidget(btn_publish_test)
    main_window._1688_publish_upload_images_cb = QCheckBox("上传图片")
    main_window._1688_publish_upload_images_cb.setToolTip("勾选则主图与 SKU 图先上传闲鱼 CDN 再发布；不勾选则直接使用采集的 1688 图片地址（更快）")
    main_window._1688_publish_upload_images_cb.setChecked(False)
    detail_row.addWidget(main_window._1688_publish_upload_images_cb)
    btn_1688_collect = QPushButton("1688采集")
    btn_1688_collect.setToolTip("跳转到 1688 搜索页，便于采集")
    btn_1688_collect.clicked.connect(lambda: _on_1688_goto_collect_page(main_window))
    detail_row.addWidget(btn_1688_collect)
    btn_clear_log = QPushButton("清除日志")
    btn_clear_log.setToolTip("清空下方采集结果与日志")
    btn_clear_log.clicked.connect(lambda: _on_1688_clear_log(main_window))
    detail_row.addWidget(btn_clear_log)
    detail_row.addStretch()
    panel_layout.addLayout(detail_row)

    # 单商品采集 / 整店采集：下拉框选择，共用输入框与执行按钮
    def _update_1688_input_placeholder():
        if main_window.collect_1688_mode_combo.currentIndex() == 0:
            main_window.collect_1688_single_or_shop_input.setPlaceholderText("例如: 847577715204 或 https://detail.1688.com/offer/xxx.html")
            btn_go.setText("采集到数据库")
        else:
            main_window.collect_1688_single_or_shop_input.setPlaceholderText("例如: https://shop.1688.com/xxx 或 memberId")
            btn_go.setText("整店采集")
    one_row = QHBoxLayout()
    main_window.collect_1688_mode_combo = QComboBox()
    main_window.collect_1688_mode_combo.addItems(["单商品采集", "整店采集"])
    main_window.collect_1688_mode_combo.setMinimumWidth(100)
    main_window.collect_1688_mode_combo.currentIndexChanged.connect(lambda: _update_1688_input_placeholder())
    one_row.addWidget(main_window.collect_1688_mode_combo)
    main_window.collect_1688_single_or_shop_input = QLineEdit()
    main_window.collect_1688_single_or_shop_input.setPlaceholderText("例如: 847577715204 或 https://detail.1688.com/offer/xxx.html")
    one_row.addWidget(main_window.collect_1688_single_or_shop_input)
    btn_go = QPushButton("采集到数据库")
    btn_go.clicked.connect(lambda: _on_1688_single_or_shop(main_window))
    btn_go.setStyleSheet("QPushButton { background: #4CAF50; color: white; padding: 6px 12px; }")
    one_row.addWidget(btn_go)
    _update_1688_input_placeholder()  # 同步按钮文字
    panel_layout.addLayout(one_row)

    main_window.collect_1688_result = QTextEdit()
    main_window.collect_1688_result.setReadOnly(True)
    main_window.collect_1688_result.setMaximumHeight(200)
    main_window.collect_1688_result.setPlaceholderText("采集结果与日志将显示在此处")
    panel_layout.addWidget(main_window.collect_1688_result)

    scroll = QScrollArea()
    scroll.setWidget(panel)
    scroll.setWidgetResizable(True)
    scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
    scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
    scroll.setFrameShape(QFrame.Shape.NoFrame)
    scroll.setMinimumHeight(320)
    splitter.addWidget(scroll)
    splitter.setStretchFactor(0, 1)
    splitter.setStretchFactor(1, 1)

    layout.addWidget(splitter)
    return container
