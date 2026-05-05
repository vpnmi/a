#!/usr/bin/env python3
"""
1688 采集标签页：内嵌 1688 搜索页 + 设置采集功能区（与图2一致）。
页面打开 https://s.1688.com/selloffer/offer_search.htm，下方为采集条件与采集设置面板。
Cookie 持久化到 .browser_data/1688_storage，重启程序后无需重复登录。
点击「加入队列」后「开始采集」会调用 1688 搜索 API 拉取商品 ID 列表（见 docs/1688_search_api.md）。
"""

import hashlib
import html
import json
import os
import re
import sys
import queue
import tempfile
import threading
import time
from urllib.parse import quote
from urllib.request import urlopen, Request

from PyQt6.QtCore import QTimer, QObject, pyqtSignal
from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton, QTextEdit, QMessageBox,
    QTableWidget, QTableWidgetItem, QHeaderView, QAbstractItemView,
    QCheckBox, QFrame, QSplitter, QScrollArea, QSizePolicy, QFileDialog,
)
from PyQt6.QtCore import Qt, QUrl
from PyQt6.QtGui import QCloseEvent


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
# 搜索列表 API（getOfferList，见 docs/1688_search_api.md）
URL_1688_GET_OFFER_LIST = "https://h5api.m.1688.com/h5/mtop.relationrecommend.wirelessrecommend.recommend/2.0/"
APP_KEY_1688 = "12574478"
SPM_1688 = "a26352.13672862.searchbox.0"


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


def _parse_page_id_from_html(html: str) -> str:
    """从搜索页 HTML 中解析 pageId。"""
    if not html:
        return ""
    # window.data.pageId = "xxx" 或 window.data.pageMessage = {"pageId":"xxx",...}
    m = re.search(r'window\.data\.pageId\s*=\s*["\']([^"\']+)["\']', html)
    if m:
        return (m.group(1) or "").strip()
    m = re.search(r'window\.data\.pageMessage\s*=\s*\{[^}]*["\']pageId["\']\s*:\s*["\']([^"\']+)["\']', html)
    if m:
        return (m.group(1) or "").strip()
    m = re.search(r'["\']pageId["\']\s*:\s*["\']([^"\']+)["\']', html)
    if m:
        return (m.group(1) or "").strip()
    return ""


def _sign_1688_mtop(token: str, t: str, data: str) -> str:
    """阿里 mtop sign：md5(token + '&' + t + '&' + appKey + '&' + data)。"""
    s = f"{token}&{t}&{APP_KEY_1688}&{data}"
    return hashlib.md5(s.encode("utf-8")).hexdigest()


def _fetch_offer_list_page(cookie_str: str, page_id: str, keyword_gbk: str, page: int, page_size: int = 60, log_fn=None) -> list:
    """请求一页 getOfferList，返回该页 offerId 列表。log_fn(page, count, err) 可选，用于日志。"""
    try:
        import requests
    except ImportError:
        if log_fn:
            log_fn(page, 0, "未安装 requests")
        return []
    # 从 cookie 取 _m_h5_tk（token_时间戳）
    token = ""
    for part in (cookie_str or "").split(";"):
        part = part.strip()
        if part.startswith("_m_h5_tk="):
            val = part.split("=", 1)[1].strip()
            if "_" in val:
                token = val.split("_", 1)[0]
            break
    if not token:
        if log_fn:
            log_fn(page, 0, "Cookie 中无 _m_h5_tk")
        return []
    t = str(int(time.time() * 1000))
    params_json = json.dumps({
        "beginPage": page,
        "pageSize": page_size,
        "method": "getOfferList",
        "pageId": page_id,
        "verticalProductFlag": "pcmarket",
        "searchScene": "pcOfferSearch",
        "charset": "GBK",
        "spm": SPM_1688,
        "keywords": keyword_gbk,
    }, ensure_ascii=False, separators=(",", ":"))
    data_obj = {"appId": 32517, "params": params_json}
    data_str = json.dumps(data_obj, ensure_ascii=False, separators=(",", ":"))
    sign = _sign_1688_mtop(token, t, data_str)
    # 与抓包 052 一致：jsonpIncPrefix、excludeKeys、callback 名，否则可能只返回 OFFER.trackInfo 不返回 items
    callback_name = "mtopjsonpreqTppId_32517_getOfferList2"
    qs = (
        f"jsv=2.7.4&appKey={APP_KEY_1688}&t={t}&sign={sign}"
        f"&api=mtop.relationrecommend.WirelessRecommend.recommend&v=2.0"
        f"&jsonpIncPrefix=reqTppId_32517_getOfferList&excludeKeys="
        f"&type=jsonp&dataType=jsonp&callback={callback_name}&data={quote(data_str)}"
    )
    url = URL_1688_GET_OFFER_LIST + "?" + qs
    # 与抓包 052 请求头一致，避免服务端因 UA/Referer/Sec-* 差异只返回 OFFER 不返回 items
    headers = {
        "Host": "h5api.m.1688.com",
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/146.0.0.0 Safari/537.36",
        "Accept": "*/*",
        "Referer": "https://s.1688.com/",
        "sec-ch-ua": '"Chromium";v="146", "Not-A.Brand";v="24", "Google Chrome";v="146"',
        "sec-ch-ua-mobile": "?0",
        "sec-ch-ua-platform": '"Windows"',
        "Sec-Fetch-Site": "same-site",
        "Sec-Fetch-Mode": "no-cors",
        "Sec-Fetch-Dest": "script",
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
        "Cookie": cookie_str,
    }
    try:
        r = requests.get(url, headers=headers, timeout=15)
        status_code = getattr(r, "status_code", None)
        text = (r.text or "").strip()
    except Exception as e:
        if log_fn:
            log_fn(page, 0, f"请求异常: {e}")
        return []
    # JSONP: mtopjsonp2({...})
    if callback_name in text:
        raw = text.replace(callback_name, "").strip(" ()")
        try:
            obj = json.loads(raw)
        except json.JSONDecodeError as e:
            if log_fn:
                snippet = (raw or "")[:400].replace("\n", " ")
                log_fn(page, 0, f"JSONP 解析失败: {e} | 原始前400字: {snippet}")
            return []
    else:
        try:
            obj = json.loads(text)
        except json.JSONDecodeError as e:
            if log_fn:
                snippet = (text or "")[:400].replace("\n", " ")
                log_fn(page, 0, f"响应非 JSON: {e} | 原始前400字: {snippet}")
            return []

    # 取 offerList：可能在 data.data.offerList、data.offerList、ret[0].data.offerList（mtop 格式）
    offer_list = None
    if isinstance(obj, dict):
        data = obj.get("data")
        if isinstance(data, dict):
            offer_list = data.get("offerList") or (data.get("data") or {}).get("offerList")
        if offer_list is None:
            offer_list = obj.get("offerList")
    # mtop 有时返回 {"ret":[{"data":{...}}]}
    if not isinstance(offer_list, list) and isinstance(obj, dict):
        ret = obj.get("ret")
        if isinstance(ret, list) and ret and isinstance(ret[0], dict):
            data = ret[0].get("data") or {}
            offer_list = data.get("offerList") or data.get("data", {}).get("offerList")
    # 抓包 052 实际结构：商品列表在 data.data.items，每项真实 offerId 在 jumpArgs.offerId（约 12 位）
    if not isinstance(offer_list, list) and isinstance(obj, dict):
        inner = (obj.get("data") or {}).get("data") or {}
        items = inner.get("items")
        if log_fn:
            inner_keys = list(inner.keys()) if isinstance(inner, dict) else []
            items_len = len(items) if isinstance(items, list) else 0
            log_fn(page, 0, f"[排查] data.data.keys={inner_keys} items条数={items_len}")
        if isinstance(items, list):
            ids_from_items = []
            for it in items:
                if not isinstance(it, dict):
                    continue
                jump = it.get("jumpArgs") or {}
                oid = jump.get("offerId") or it.get("offerId") or it.get("id")
                if oid is not None:
                    s = str(oid)
                    if len(s) >= 10:
                        ids_from_items.append(s)
            if ids_from_items:
                if log_fn:
                    log_fn(page, len(ids_from_items), None)
                return ids_from_items
    if not isinstance(offer_list, list):
        # 详细失败日志：HTTP 状态、ret、顶层 key、截断的响应体
        err_parts = [f"HTTP {status_code}"]
        if isinstance(obj, dict):
            ret = obj.get("ret")
            if isinstance(ret, list) and ret and isinstance(ret[0], dict):
                r0 = ret[0]
                err_parts.append(f"ret[0]: code={r0.get('code')} msg={r0.get('msg', '')}")
                if isinstance(r0.get("data"), dict):
                    err_parts.append(f"ret[0].data.keys={list(r0['data'].keys())[:15]}")
            err_parts.append(f"响应顶层 keys={list(obj.keys())}")
            try:
                body_preview = json.dumps(obj, ensure_ascii=False)[:600]
                err_parts.append(f"响应摘要: {body_preview}...")
            except Exception:
                err_parts.append("响应摘要: (无法序列化)")
        else:
            err_parts.append(f"响应类型={type(obj).__name__}")
        err_detail = " | ".join(err_parts)
        if log_fn:
            log_fn(page, 0, "响应中无 offerList | " + err_detail)
        return []
    ids = []
    for item in offer_list:
        if not isinstance(item, dict):
            continue
        oid = item.get("offerId") or item.get("id")
        if oid is not None:
            s = str(oid)
            # 1688 商品 offerId 为约 13 位数字（如 1026459664905），短数字为追踪 ID 非商品 ID
            if len(s) >= 10:
                ids.append(s)
    if log_fn:
        log_fn(page, len(ids), None)
    return ids


def _1688_storage_dir():
    """1688 Cookie/缓存持久化目录，与 .browser_data 一致。"""
    if getattr(sys, "frozen", False):
        root = os.path.dirname(sys.executable)
    else:
        root = os.path.dirname(os.path.abspath(__file__))
    return os.path.join(root, ".browser_data", "1688_storage")


def _1688_collected_dir():
    """1688 采集结果保存目录，Excel 与 JSON 均存于此。"""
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
    """新窗口请求（如 target="_blank"）时弹出独立窗口显示。"""
    def __init__(self, profile, webview_ref, popups_list=None):
        if QWebEnginePage is None:
            raise RuntimeError("QWebEnginePage not available")
        super().__init__(profile, webview_ref)
        self._webview_ref = webview_ref
        self._popups_list = popups_list if popups_list is not None else []

    def createWindow(self, window_type):
        profile = self.profile()
        # 不设 parent，弹窗为独立顶层窗口，避免被主窗口盖住或嵌在内部
        popup = _1688PopupWindow(None)
        popup._popups_list = self._popups_list
        self._popups_list.append(popup)
        # 弹窗内也用 _1688WebPage，这样弹窗里点「新窗口打开」会再弹一个窗
        new_page = _1688WebPage(profile, popup._webview, self._popups_list)
        popup.setPage(new_page)
        popup.show()
        popup.raise_()
        popup.activateWindow()
        return new_page


def _log_1688(main_window, msg: str):
    """写入 1688 采集页日志"""
    if getattr(main_window, "collect_1688_result", None):
        main_window.collect_1688_result.append(msg)
        main_window.collect_1688_result.ensureCursorVisible()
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


def _on_1688_add_queue(main_window):
    """加入队列：将当前关键字与条件加入本地任务列表。若当前 1688 页为搜索页，则把带条件参数的完整 URL 一并加入。"""
    keyword = (main_window.collect_1688_keyword_input.text() or "").strip()
    # 若未输入关键字且当前为 1688 搜索页，用页面内 JS 取 keywords（在浏览器中解码，避免 Qt 传 URL 时编码乱码）
    if not keyword and _get_1688_search_url(main_window):
        webview = _get_1688_webview(main_window)
        page = webview.page() if webview and hasattr(webview, "page") else None
        if page is not None:

            def on_js_result(result):
                kw = (result.toString() if hasattr(result, "toString") else str(result or "")).strip()
                if kw and kw not in ("null", "undefined", ""):
                    keyword_from_js = kw
                else:
                    keyword_from_js = "带条件搜索"
                _do_1688_add_queue_with_keyword(main_window, keyword_from_js)
                return

            page.runJavaScript(_js_get_keyword_from_search_url(), on_js_result)
            return
        keyword = "带条件搜索"
    if not keyword:
        QMessageBox.warning(main_window, "提示", "请输入关键字，或先在 1688 搜索页选好条件再点加入队列（将自动使用当前页 URL）")
        return
    _do_1688_add_queue_with_keyword(main_window, keyword)


def _do_1688_add_queue_with_keyword(main_window, keyword: str):
    """加入队列的实际逻辑，keyword 已确定（来自输入框或 JS 从 URL 解析）。"""
    try:
        pages = max(1, min(100, int((main_window.collect_1688_pages_input.text() or "1").strip())))
    except (TypeError, ValueError):
        pages = 1
    every = (main_window.collect_1688_pause_every_input.text() or "30").strip()
    pause = (main_window.collect_1688_pause_input.text() or "30-40").strip()
    # 若当前 1688 采集页是搜索页，读取完整 URL（含 featurePair、beginPage 等条件）插入队列
    search_url = _get_1688_search_url(main_window)
    # 筛选条件摘要
    parts = []
    if getattr(main_window, "collect_1688_filter_personal", None) and main_window.collect_1688_filter_personal.isChecked():
        parts.append("个人闲置")
    if getattr(main_window, "collect_1688_filter_baoyou", None) and main_window.collect_1688_filter_baoyou.isChecked():
        parts.append("包邮")
    if getattr(main_window, "collect_1688_filter_new", None) and main_window.collect_1688_filter_new.isChecked():
        parts.append("全新")
    if getattr(main_window, "collect_1688_filter_appraise", None) and main_window.collect_1688_filter_appraise.isChecked():
        parts.append("验货宝")
    if getattr(main_window, "collect_1688_filter_insurance", None) and main_window.collect_1688_filter_insurance.isChecked():
        parts.append("验号担保")
    if getattr(main_window, "collect_1688_filter_yxp", None) and main_window.collect_1688_filter_yxp.isChecked():
        parts.append("超赞鱼小铺")
    if getattr(main_window, "collect_1688_filter_resell", None) and main_window.collect_1688_filter_resell.isChecked():
        parts.append("转卖")
    filter_cond = " ".join(parts) if parts else "综合|不限||全国"
    from auth_local import get_current_username
    username = get_current_username() or "admin"
    tasks = getattr(main_window, "_collect_1688_task_list", None) or []
    import time
    task_id = int(time.time() * 1000)
    task = {
        "id": task_id,
        "keyword": keyword,
        "collector_username": username,
        "max_pages": pages,
        "pause_every": every,
        "pause": pause,
        "status": "pending",
        "edge_publish": "",
        "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "filter_condition": filter_cond,
    }
    if search_url:
        task["search_url"] = search_url
    tasks.append(task)
    main_window._collect_1688_task_list = tasks
    _apply_1688_tasks_to_table(main_window, tasks)
    if search_url:
        _log_1688(main_window, f"[1688] 已加入队列: 关键字={keyword} 页数={pages}（使用当前页带条件 URL） 暂停每{every}条 {pause}秒")
    else:
        _log_1688(main_window, f"[1688] 已加入队列: 关键字={keyword} 页数={pages} 暂停每{every}条 {pause}秒")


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
            every = t.get("pause_every", "30")
            pause = t.get("pause", "30-40")
            table.setItem(row, 4, QTableWidgetItem(f"每{every}条 {pause}秒"))
            status = t.get("status", "pending")
            table.setItem(row, 5, QTableWidgetItem(status_text.get(status, status)))
            table.setItem(row, 6, QTableWidgetItem(t.get("edge_publish", "") or "-"))
            table.setItem(row, 7, QTableWidgetItem(str(t.get("created_at", ""))[:19]))
            table.setItem(row, 8, QTableWidgetItem(t.get("filter_condition", "") or ""))
    finally:
        table.setUpdatesEnabled(True)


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
    every = (main_window.collect_1688_pause_every_input.text() or "30").strip()
    pause = (main_window.collect_1688_pause_input.text() or "30-40").strip()
    parts = []
    for cb_name in ("collect_1688_filter_personal", "collect_1688_filter_baoyou", "collect_1688_filter_new",
                    "collect_1688_filter_appraise", "collect_1688_filter_insurance", "collect_1688_filter_yxp", "collect_1688_filter_resell"):
        cb = getattr(main_window, cb_name, None)
        if cb and cb.isChecked():
            parts.append(cb.text())
    filter_cond = " ".join(parts) if parts else "综合|不限||全国"
    for kw in keywords:
        task_id = int(time.time() * 1000) + len(tasks)
        tasks.append({
            "id": task_id,
            "keyword": kw,
            "collector_username": username,
            "max_pages": pages,
            "pause_every": every,
            "pause": pause,
            "status": "pending",
            "edge_publish": "",
            "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "filter_condition": filter_cond,
        })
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


def _js_get_pageid_cookie_and_offer_ids():
    """返回在 1688 页面内执行的 JS：获取 pageId、cookie，以及从当前页链接解析出的真实商品 offerId（约 13 位）。从整页收集含 offerId= 的链接，不限制在单个容器内。"""
    return """(function(){
        var d = window.data || {};
        var pageId = (d && (d.pageId || (d.pageMessage && d.pageMessage.pageId))) || '';
        var cookie = (typeof document.cookie === 'string') ? document.cookie : '';
        if (!pageId && document.documentElement) {
            try { pageId = (document.documentElement.outerHTML || '').match(/["']pageId["']\\s*:\\s*["']([^"']+)["']/); pageId = pageId ? pageId[1] : ''; } catch(e) {}
        }
        var offerIdsFromPage = [];
        try {
            var links = document.querySelectorAll('a[href*="offerId="], a[href*="/offer/"][href*=".html"]');
            var seen = {};
            for (var i = 0; i < links.length; i++) {
                var href = (links[i].getAttribute('href') || '').trim();
                var id = null;
                var m = href.match(/[?&]offerId=([0-9]+)/);
                if (m) id = m[1];
                if (!id) { m = href.match(/\\/offer\\/(\\d+)\\.html/); if (m) id = m[1]; }
                if (id && id.length >= 10 && !seen[id]) { seen[id] = true; offerIdsFromPage.push(id); }
            }
        } catch(e) {}
        return JSON.stringify({ pageId: String(pageId || ''), cookie: cookie, offerIdsFromPage: offerIdsFromPage });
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
    """执行一个 1688 搜索任务：若有 search_url 则用其打开并采集；否则用 keyword 拼 URL。优先从当前页取 Cookie 与 pageId。"""
    keyword = (task.get("keyword") or "").strip()
    max_pages = max(1, min(100, int(task.get("max_pages") or 1)))
    task_search_url = (task.get("search_url") or "").strip()
    if not keyword and not task_search_url:
        task["status"] = "failed"
        task["offer_ids"] = []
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
        """根据 JS 返回的 pageId/cookie 决定是直接继续还是先跳转搜索页。"""
        page_id = ""
        cookie_str = ""
        try:
            if result is not None:
                raw = result if isinstance(result, str) else str(result)
                if raw and raw != "null" and raw != "undefined":
                    obj = result if isinstance(result, dict) else None
                    if obj is None and isinstance(raw, str) and raw.strip().startswith("{"):
                        obj = json.loads(raw)
                    if isinstance(obj, dict):
                        page_id = (obj.get("pageId") or "").strip()
                        cookie_str = (obj.get("cookie") or "").strip()
        except Exception:
            pass
        if page_id and cookie_str:
            _on_1688_js_result(main_window, task, on_done, keyword, keyword_gbk, max_pages, result)
            return
        if cookie_str and not page_id and current_page:
            _log_1688(main_window, f"[1688] 当前页无 pageId，正在打开搜索页…")
            def on_search_loaded(ok):
                try:
                    current_page.loadFinished.disconnect(on_search_loaded)
                except Exception:
                    pass
                if not ok:
                    _log_1688(main_window, f"[1688] 关键字「{keyword}」搜索页加载失败，请检查网络")
                    task["status"] = "failed"
                    task["offer_ids"] = []
                    _apply_1688_tasks_to_table(main_window, getattr(main_window, "_collect_1688_task_list", []))
                    on_done()
                    return
                _log_1688(main_window, f"[1688] 搜索页已加载，先滚动列表以加载全部商品…")
                def do_scroll():
                    current_page.runJavaScript(_js_scroll_offer_list_to_bottom(), lambda _: None)
                def do_collect():
                    current_page.runJavaScript(
                        _js_get_pageid_cookie_and_offer_ids(),
                        lambda res: _on_1688_js_result(main_window, task, on_done, keyword, keyword_gbk, max_pages, res),
                    )
                do_scroll()
                QTimer.singleShot(5500, do_collect)
            current_page.loadFinished.connect(on_search_loaded)
            webview.setUrl(QUrl(search_url))
            return
        has_id = "有" if page_id else "无"
        has_cookie = "有" if cookie_str else "无"
        _log_1688(main_window, f"[1688] 关键字「{keyword}」pageId={has_id} Cookie={has_cookie}。请先在 1688 采集页内登录并保持在该页，再点开始采集。")
        task["status"] = "failed"
        task["offer_ids"] = []
        _apply_1688_tasks_to_table(main_window, getattr(main_window, "_collect_1688_task_list", []))
        on_done()

    _log_1688(main_window, f"[1688] 开始采集关键字「{keyword}」最多 {max_pages} 页…")
    task["status"] = "running"
    _apply_1688_tasks_to_table(main_window, getattr(main_window, "_collect_1688_task_list", []))

    if not current_page:
        _log_1688(main_window, "[1688] 无法获取当前页面，请确保 1688 采集页已打开。")
        task["status"] = "failed"
        task["offer_ids"] = []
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
                _apply_1688_tasks_to_table(main_window, getattr(main_window, "_collect_1688_task_list", []))
                on_done()
                return
            _log_1688(main_window, "[1688] 正在从当前 1688 页面读取 Cookie 与 pageId…")
            current_page.runJavaScript(_js_scroll_offer_list_to_bottom(), lambda _: None)
            def do_collect():
                current_page.runJavaScript(_js_get_pageid_cookie_and_offer_ids(), try_result)
            QTimer.singleShot(2500, do_collect)
        current_page.loadFinished.connect(on_loaded)
        webview.setUrl(QUrl(task_search_url))
        return

    _log_1688(main_window, "[1688] 正在从当前 1688 页面读取 Cookie 与 pageId…")
    current_page.runJavaScript(_js_scroll_offer_list_to_bottom(), lambda _: None)
    def do_collect_current():
        current_page.runJavaScript(_js_get_pageid_cookie_and_offer_ids(), try_result)
    QTimer.singleShot(2500, do_collect_current)


def _on_1688_js_result(main_window, task, on_done, keyword, keyword_gbk, max_pages, result):
    """runJavaScript 返回的 pageId、cookie，以及可选的首屏 offerIdsFromPage（从页面链接解析的真实商品 ID）。"""
    page_id = ""
    cookie_str = ""
    offer_ids_from_page = []
    try:
        if result is not None:
            raw = result if isinstance(result, str) else str(result)
            if raw and raw != "null" and raw != "undefined":
                obj = result if isinstance(result, dict) else None
                if obj is None and isinstance(raw, str) and raw.strip().startswith("{"):
                    obj = json.loads(raw)
                if isinstance(obj, dict):
                    page_id = (obj.get("pageId") or "").strip()
                    cookie_str = (obj.get("cookie") or "").strip()
                    raw_list = obj.get("offerIdsFromPage")
                    if isinstance(raw_list, list):
                        offer_ids_from_page = [str(x) for x in raw_list if x and len(str(x)) >= 10]
    except Exception as e:
        _log_1688(main_window, f"[1688] 解析页面数据异常: {e}")
    if not page_id or not cookie_str:
        has_id = "有" if page_id else "无"
        has_cookie = "有" if cookie_str else "无"
        _log_1688(main_window, f"[1688] 关键字「{keyword}」pageId={has_id} Cookie={has_cookie}。请先在 1688 采集页内登录 1688，再点开始采集。")
        task["status"] = "failed"
        task["offer_ids"] = []
        if getattr(main_window, "_collect_1688_fetch_page", None):
            main_window._collect_1688_fetch_page = None
        _apply_1688_tasks_to_table(main_window, getattr(main_window, "_collect_1688_task_list", []))
        on_done()
        return
    # 优先使用当前页 DOM 链接解析出的真实商品 ID（约 13 位），避免用 API 返回的 7 位追踪 ID
    if offer_ids_from_page:
        _log_1688(main_window, f"[1688] 已从当前页链接解析到 {len(offer_ids_from_page)} 个商品 ID（真实 offerId），直接使用。")
        task["offer_ids"] = offer_ids_from_page
        task["status"] = "done"
        if getattr(main_window, "_collect_1688_fetch_page", None):
            main_window._collect_1688_fetch_page = None
        _finish_1688_task(main_window, task, keyword, on_done)
        return

    def _fallback_to_api():
        """API 拉取（仅接受 10 位以上真实 offerId；当前接口多无 offerList 会得 0 个）"""
        _log_1688(main_window, "[1688] 通过 API 拉取商品列表（仅接受 10 位以上真实 offerId）…")
        bridge = getattr(main_window, "_collect_1688_bridge", None)
        if not bridge:
            _log_1688(main_window, "[1688] 内部错误：缺少 worker 桥接，无法继续。")
            task["status"] = "failed"
            task["offer_ids"] = []
            on_done()
            return
        def log_page(p, count, err):
            if err:
                bridge.log_msg.emit(f"[1688] 第{p}页: {err}")
            else:
                bridge.log_msg.emit(f"[1688] 第{p}页获取 {count} 个商品 ID")
        def worker():
            all_ids = []
            try:
                bridge.log_msg.emit("[1688] 子线程已启动，开始请求列表…")
                for p in range(1, max_pages + 1):
                    bridge.log_msg.emit(f"[1688] 正在请求第 {p} 页…")
                    ids = _fetch_offer_list_page(cookie_str, page_id, keyword_gbk, p, 60, log_fn=log_page)
                    all_ids.extend(ids)
                    if len(ids) < 60:
                        break
                    time.sleep(0.5)
            except Exception as e:
                bridge.log_msg.emit(f"[1688] 拉取异常: {e}")
            task["offer_ids"] = all_ids
            task["status"] = "done"
            bridge.task_done.emit(task, keyword, on_done)
        threading.Thread(target=worker, daemon=True).start()

    # 当前页没有商品链接（可能不在搜索结果页）：先打开队列中的搜索页（带条件 URL 或关键字 URL），再从页面链接解析真实 ID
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
                    _fallback_to_api()
                    return
                _log_1688(main_window, "[1688] 搜索页已加载，等待商品链接渲染…")
                def do_js():
                    current_page.runJavaScript(
                        _js_get_pageid_cookie_and_offer_ids(),
                        lambda res: _on_1688_js_result(main_window, task, on_done, keyword, keyword_gbk, max_pages, res),
                    )
                QTimer.singleShot(6000, do_js)

            current_page.loadFinished.connect(on_search_loaded)
            webview.setUrl(QUrl(search_url))
            return
    # 已尝试过打开搜索页仍无链接，或无法获取 webview：走 API
    _fallback_to_api()


def _finish_1688_task(main_window, task, keyword, on_done):
    """主线程：任务结束，更新表格与日志，并执行下一个任务。若有商品 ID 则 1.5 秒后自动开始「根据商品 ID 采集详情」。"""
    if getattr(main_window, "_collect_1688_fetch_page", None):
        main_window._collect_1688_fetch_page = None
    offer_ids = task.get("offer_ids") or []
    _apply_1688_tasks_to_table(main_window, getattr(main_window, "_collect_1688_task_list", []))
    main_window._collect_1688_last_offer_ids = offer_ids  # 供后续详情采集使用
    _log_1688(main_window, f"[1688] 关键字「{keyword}」采集完成，共 {len(offer_ids)} 个商品 ID。")
    if offer_ids:
        _log_1688(main_window, f"[1688] 商品 ID（共 {len(offer_ids)} 个）: {', '.join(offer_ids)}")
    on_done()
    # 列表采集完成后自动开始「根据商品 ID 打开详情页并采集详情」
    if offer_ids:
        _log_1688(main_window, "[1688] 1.5 秒后自动开始采集详情…")
        QTimer.singleShot(1500, lambda: _on_1688_start_detail_collect(main_window))


def _on_1688_start(main_window):
    """开始采集：按队列执行 1688 搜索 API，拉取每个关键字的商品 ID 列表。"""
    tasks = getattr(main_window, "_collect_1688_task_list", None) or []
    pending = [t for t in tasks if t.get("status") == "pending"]
    if not pending:
        QMessageBox.information(main_window, "提示", "队列中无待执行任务，请先「加入队列」或「导入采集」")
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
    """清空队列"""
    main_window._collect_1688_task_list = []
    _apply_1688_tasks_to_table(main_window, [])
    _log_1688(main_window, "[1688] 已清空队列")


def _on_1688_edge_publish(main_window):
    """边采边发"""
    _log_1688(main_window, "[1688] 边采边发（功能可后续接入）")


def _on_1688_start_detail_collect(main_window):
    """根据已采集的商品 ID 列表，逐个打开详情页并从页面提取详情（与油猴脚本逻辑一致），结果存入 _collect_1688_detail_results。"""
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
    # 测试：只采前 2 条详情
    DETAIL_COLLECT_LIMIT = 2
    offer_ids = offer_ids[:DETAIL_COLLECT_LIMIT]
    main_window._collect_1688_detail_results = []
    main_window._collect_1688_detail_ids = offer_ids
    main_window._collect_1688_detail_index = 0
    main_window._collect_1688_detail_cancel = False

    def run_next():
        if getattr(main_window, "_collect_1688_detail_cancel", True):
            return
        idx = getattr(main_window, "_collect_1688_detail_index", 0)
        ids = getattr(main_window, "_collect_1688_detail_ids", [])
        if idx >= len(ids):
            results = getattr(main_window, "_collect_1688_detail_results", [])
            _log_1688(main_window, f"[1688] 详情采集完成，共 {len(results)} 条。")
            if results:
                path = _save_1688_detail_to_excel(main_window, results)
                if path:
                    _log_1688(main_window, f"[1688] 已保存到: {path}")
            _log_1688(main_window, "[1688] 保存后结束，已停止。")
            main_window._collect_1688_detail_cancel = True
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
                QTimer.singleShot(2000, run_next)
                return
            def do_extract():
                current_page.runJavaScript(
                    _js_extract_1688_detail_page(),
                    lambda res: _on_1688_detail_extract_done(main_window, res, offer_id, len(ids), run_next),
                )
            def scroll_then_wait():
                current_page.runJavaScript(
                    "(function(){ var el = document.querySelector('.od-collapse-module, [data-module=\"od_detail_desc\"], #desc-lazyload-container'); if (el) el.scrollIntoView({ behavior: 'instant', block: 'start' }); })();",
                    lambda _: QTimer.singleShot(5000, do_extract),
                )
            QTimer.singleShot(4000, scroll_then_wait)

        current_page.loadFinished.connect(on_loaded)
        webview.setUrl(QUrl(url))

    run_next()


def _on_1688_detail_extract_done(main_window, result, offer_id, total, run_next):
    """单条详情页 JS 提取完成：解析 JSON 加入结果列表，再调度下一条。"""
    results = getattr(main_window, "_collect_1688_detail_results", [])
    idx = getattr(main_window, "_collect_1688_detail_index", 0)
    try:
        raw = result.toString() if hasattr(result, "toString") else str(result) if result is not None else ""
        if raw and raw not in ("null", "undefined", ""):
            obj = json.loads(raw)
            if obj and (obj.get("offerId") or obj.get("subject") or obj.get("offerImgList")):
                results.append(obj)
                main_window._collect_1688_detail_results = results
                subj = (obj.get("subject") or "")[:24]
                _log_1688(main_window, f"[1688] 详情采集 ({idx}/{total}) offerId={offer_id} {subj}…")
            else:
                _log_1688(main_window, f"[1688] 详情采集 ({idx}/{total}) offerId={offer_id} 页面无有效数据，跳过。")
        else:
            _log_1688(main_window, f"[1688] 详情采集 ({idx}/{total}) offerId={offer_id} 提取为空，跳过。")
    except Exception as e:
        _log_1688(main_window, f"[1688] 详情采集 ({idx}/{total}) offerId={offer_id} 解析异常: {e}")
    delay_ms = 2500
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
    """发布时：若 Excel 里商品属性是 JSON 字符串则转为可读再拼进 desc，否则原样返回。"""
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
        # 第一维按钮：取每个 .sku-filter-button 内的 .label-name 与 img src（颜色图在按钮里，如 ant-image-img / label-image-wrap img）
        button_blocks = re.split(r'<button class="sku-filter-button[^>]*>', html)
        button_data = []
        for part in button_blocks:
            if not part.strip():
                continue
            m_label = re.search(r'<span class="label-name">([^<]*)</span>', part)
            name = (m_label.group(1) or "").strip() if m_label else ""
            m_img = re.search(r'<img[^>]+src="(https?://[^"]+)"', part)
            image_url = (m_img.group(1) or "").strip() if m_img else None
            if image_url:
                image_url = _sku_image_url_to_full_size(image_url)
            if name:
                button_data.append({"name": name, "image_url": image_url})
        button_labels = [b["name"] for b in button_data]
        if not button_labels and not button_data:
            button_labels = re.findall(r'<button class="sku-filter-button[^>]*>.*?<span class="label-name">([^<]*)</span>', html, re.DOTALL)
            button_labels = [b.strip() for b in button_labels if b.strip()]
            button_data = [{"name": lb, "image_url": None} for lb in button_labels]
        active_button = ""
        m_active = re.search(r'<button class="sku-filter-button[^"]*active[^>]*>.*?<span class="label-name">([^<]*)</span>', html, re.DOTALL)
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
        # 单维但规格名是「xxx（yyy）」拆成尺寸+颜色
        if not prop_names:
            prop_names = ["规格"]
        split_spec = []
        for r in rows_data:
            n = (r["name"] or "").strip()
            m = re.match(r'^(.+?)[（(]([^）)]+)[）)]$', n)
            if m:
                split_spec.append({"dimension": (m.group(1) or "").strip(), "color": (m.group(2) or "").strip(), "full": n})
            else:
                split_spec.append({"dimension": n, "color": "", "full": n})
        has_paren = any(s["color"] for s in split_spec)
        if has_paren and len(prop_names) <= 1:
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


def _save_1688_detail_to_excel(main_window, results: list) -> str:
    """将 1688 详情列表写入 1688_collected 文件夹下的 Excel，返回保存路径。有 skuSelectionHtml 时优先用 DOM 解析写 SKU(skuMap)，否则用 JS 返回的 skuMap；含主图、SKU整块(HTML) 等列。"""
    if not results:
        return ""
    out_dir = _1688_collected_dir()
    try:
        os.makedirs(out_dir, exist_ok=True)
    except Exception as e:
        _log_1688(main_window, f"[1688] 创建目录失败 {out_dir}: {e}")
        return ""
    ts = time.strftime("%Y%m%d_%H%M%S")
    try:
        import pandas as pd
        rows = []
        for o in results:
            sku_html = (o.get("skuSelectionHtml") or "").strip()
            has_any = sku_html or o.get("offerId") or o.get("subject") or o.get("offerImgList") or o.get("mainImage")
            if not has_any:
                continue
            main_img_str, main_url_list_str, main_urls = _normalize_1688_main_images(o)
            sku_html_str = sku_html[:32000] if len(sku_html) > 32000 else sku_html  # 单格约 32767 字符上限
            # 禁止兜底：有 skuSelectionHtml 就用 DOM 解析结果（双维/单维照原样）；没有 HTML 才用 JS 的 skuMap
            if sku_html:
                _props, sku_map = _parse_sku_selection_html(sku_html)
                if not isinstance(sku_map, list):
                    sku_map = []
                img_count = sum(1 for ent in (sku_map or []) if isinstance(ent, dict) for item in (ent.get("specList") or []) if isinstance(item, dict) and item.get("valueImage"))
                if img_count:
                    _log_1688(main_window, f"[1688] 商品 {o.get('offerId')} SKU 解析到 {img_count} 个规格图，将写入 Excel 并用于发布")
            else:
                sku_map = o.get("skuMap")
                if not isinstance(sku_map, list):
                    sku_map = []
            _log_1688(main_window, f"[1688] 商品 {o.get('offerId')} SKU 写入Excel 共 {len(sku_map)} 条")
            _, sku_map = _1688_reorder_sku_for_xianyu([], sku_map)
            sku_map_str = json.dumps(sku_map, ensure_ascii=False)[:32000] if sku_map else ""
            attrs = o.get("productAttributes")
            attrs_str = _format_product_attributes_readable(attrs)
            detail_desc = (o.get("detailDesc") or "")
            if len(detail_desc) > 32000:
                detail_desc = detail_desc[:32000]  # Excel 单格约 32767 字符上限
            video_urls = o.get("videoUrls") or []
            if not isinstance(video_urls, list):
                video_urls = [video_urls] if video_urls else []
            video_links_str = "\n".join(u for u in video_urls if isinstance(u, str) and u)[:32000]
            rows.append({
                "商品ID": o.get("offerId"),
                "标题": (o.get("subject") or "")[:500],
                "价格": o.get("price"),
                "发货地": o.get("location"),
                "详情链接": o.get("detailUrl"),
                "主图": main_img_str[:500] if main_img_str else "",
                "主图URL列表": main_url_list_str,
                "图片数": len(main_urls),
                "视频链接": video_links_str,
                "详情描述": detail_desc,
                "SKU整块(HTML)": sku_html_str,
                "SKU(skuMap)": sku_map_str,
                "商品属性": attrs_str,
                "类目ID": o.get("categoryId"),
                "顶级类目ID": o.get("topCategoryId"),
            })
        df = pd.DataFrame(rows)
        path = os.path.join(out_dir, f"1688_详情_{ts}.xlsx")
        df.to_excel(path, index=False, engine="openpyxl")
        return path
    except ImportError:
        path = os.path.join(out_dir, f"1688_详情_{ts}.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(results, f, ensure_ascii=False, indent=2)
        _log_1688(main_window, f"[1688] 未安装 pandas，已保存为 JSON: {path}")
        return path
    except Exception as e:
        _log_1688(main_window, f"[1688] 保存 Excel 失败: {e}")
        path = os.path.join(out_dir, f"1688_详情_{ts}.json")
        try:
            with open(path, "w", encoding="utf-8") as f:
                json.dump(results, f, ensure_ascii=False, indent=2)
            return path
        except Exception:
            return ""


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
    """从 Excel 价格列解析为 float（元）。支持 143.77、¥143.77、1,234.5、158.55-463.05（只取前面一口价）等。"""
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
    """为 skuProps 每项补全 xianyuProp（尺寸/颜色），便于导出 Excel 后发布时直接使用。若已有则保留。"""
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
    """将 1688 Excel 的 SKU(skuMap) JSON 转为闲鱼 item_properties + item_sku_list。仅读 M 列 SKU(skuMap)，无规格列时从 skuMap 的 specList 推导规格。返回 (item_properties, item_sku_list)，无法解析时返回 (None, None)。"""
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
            if spec_attrs_vals:
                prop_names = ["规格"]
                prop_to_values = {"规格": spec_attrs_vals}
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
        pv_list = []
        for v in vals:
            pv = {"propertyValue": _sanitize_spec_value_for_xianyu(str(v))}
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
            "supportImage": True,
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
                "存在 SKU 未填写价格，禁止用主价兜底以免错价亏本。请检查 Excel 的 SKU(skuMap) 是否包含每条规格的 price，或重新采集带价格的规格后再发布。"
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


def _on_1688_publish_test(main_window):
    """发布测试：用 1688_collected 下最新 Excel 的第一条数据发到闲鱼（仅图片，不发布视频）。"""
    def after():
        # 勾选「上传图片」则先上传闲鱼 CDN；不勾选则直接使用采集的 1688 地址（主图+SKU 一个开关）
        cb = getattr(main_window, "_1688_publish_upload_images_cb", None)
        main_window._1688_use_direct_images = not (cb and cb.isChecked())
        cookie_dict = getattr(main_window, "cookie_dict", None) or {}
        if not cookie_dict or not (cookie_dict.get("_m_h5_tk") or "").strip():
            _log_1688(main_window, "[1688-发布测试] 请先在闲鱼 IM 页登录并获取 Cookie。")
            QMessageBox.warning(main_window, "提示", "请先在闲鱼 IM 页登录并点「获取 Cookie」后再试。")
            return
        out_dir = _1688_collected_dir()
        if not os.path.isdir(out_dir):
            _log_1688(main_window, "[1688-发布测试] 未找到采集目录，请先完成详情采集并导出 Excel。")
            QMessageBox.warning(main_window, "提示", "未找到 1688_collected 目录，请先完成「开始采集详情」并保存到 Excel。")
            return
        xlsx_list = [f for f in os.listdir(out_dir) if f.endswith(".xlsx") and f.startswith("1688_详情_")]
        if not xlsx_list:
            _log_1688(main_window, "[1688-发布测试] 目录下无 1688_详情_*.xlsx，请先采集详情并保存。")
            QMessageBox.warning(main_window, "提示", "1688_collected 下无 1688_详情_*.xlsx，请先完成详情采集。")
            return
        xlsx_list.sort(reverse=True)
        excel_path = os.path.join(out_dir, xlsx_list[0])
        _log_1688(main_window, f"[1688-发布测试] 使用 Excel: {xlsx_list[0]}，准备第一条数据发布到闲鱼（不发布视频）…")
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
                                _sku_list_detail = _publish_sku_to_detail_sku_list(
                                    data_obj.get("publishItemSkuList") or data_obj.get("itemSkuList") or []
                                )
                                out_dir = _1688_collected_dir()
                                if out_dir:
                                    fn = "闲鱼发布_%s.json" % time.strftime("%Y%m%d_%H%M%S")
                                    json_path = os.path.join(out_dir, fn)
                                    pub_props_save = data_obj.get("publishItemProperties") or data_obj.get("itemProperties") or []
                                    cdn_cnt, non_cdn_cnt = _count_sku_image_url_types(pub_props_save)
                                    _tlog("[1688-发布测试] 尝试保存闲鱼发布 JSON: %s（含 SKU 规格图 propertyValueImage: %d 个）" % (json_path, pv_with_img))
                                    _tlog("[1688-发布测试] 保存前 data_obj 内 SKU 图 URL 类型: 闲鱼 CDN %d 个、1688/其他 %d 个" % (cdn_cnt, non_cdn_cnt))
                                    try:
                                        _save_obj = _build_save_json_like_detail_dump(data_obj, _sku_list_detail)
                                        with open(json_path, "w", encoding="utf-8") as f:
                                            json.dump(_save_obj, f, ensure_ascii=False, indent=2)
                                        saved_props = _save_obj.get("publishItemProperties") or []
                                        cdn_after, non_after = _count_sku_image_url_types(saved_props)
                                        _tlog("[1688-发布测试] 闲鱼发布 JSON 保存成功: %s" % json_path)
                                        _tlog("[1688-发布测试] 保存后 JSON 内 SKU 规格图: 闲鱼 CDN %d 个、1688/其他 %d 个" % (cdn_after, non_after))
                                        if (cdn_after + non_after) > 0 and cdn_after == 0:
                                            _tlog("[1688-发布测试] 注意: 保存的 JSON 中 SKU 图均为 1688 链接未替换为闲鱼 CDN，与日志「已替换为 CDN」不符，发布后规格图可能不显示")
                                    except Exception as ex:
                                        _tlog("[1688-发布测试] 闲鱼发布 JSON 保存失败: %s" % ex)
                                else:
                                    _tlog("[1688-发布测试] 未配置 1688_collected 目录，未保存闲鱼发布 JSON")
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
                    _tlog("[1688-发布测试] 步骤4b 尝试上传 SKU 规格图到闲鱼 CDN，共 %d 张；上传成功后将写入发布数据并保存到闲鱼发布_xxx.json" % len(sku_urls))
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
                item_properties = _normalize_item_properties_2_150(item_properties)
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
                            _tlog("[1688-发布测试] 步骤4b 尝试上传 SKU 规格图到闲鱼 CDN，共 %d 张；上传成功后将写入发布数据并保存到闲鱼发布_xxx.json" % len(sku_urls))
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
                        _sku_list_detail = _publish_sku_to_detail_sku_list(
                            data_obj.get("publishItemSkuList") or data_obj.get("itemSkuList") or []
                        )
                        out_dir = _1688_collected_dir()
                        if out_dir:
                            fn = "闲鱼发布_%s.json" % time.strftime("%Y%m%d_%H%M%S")
                            json_path = os.path.join(out_dir, fn)
                            pub_props_save = data_obj.get("publishItemProperties") or data_obj.get("itemProperties") or []
                            cdn_cnt, non_cdn_cnt = _count_sku_image_url_types(pub_props_save)
                            _tlog("[1688-发布测试] 尝试保存闲鱼发布 JSON: %s（含 SKU 规格图 propertyValueImage: %d 个）" % (json_path, pv_with_img))
                            _tlog("[1688-发布测试] 保存前 data_obj 内 SKU 图 URL 类型: 闲鱼 CDN %d 个、1688/其他 %d 个" % (cdn_cnt, non_cdn_cnt))
                            try:
                                _save_obj = _build_save_json_like_detail_dump(data_obj, _sku_list_detail)
                                with open(json_path, "w", encoding="utf-8") as f:
                                    json.dump(_save_obj, f, ensure_ascii=False, indent=2)
                                saved_props = _save_obj.get("publishItemProperties") or []
                                cdn_after, non_after = _count_sku_image_url_types(saved_props)
                                _tlog("[1688-发布测试] 闲鱼发布 JSON 保存成功: %s" % json_path)
                                _tlog("[1688-发布测试] 保存后 JSON 内 SKU 规格图: 闲鱼 CDN %d 个、1688/其他 %d 个" % (cdn_after, non_after))
                                if (cdn_after + non_after) > 0 and cdn_after == 0:
                                    _tlog("[1688-发布测试] 注意: 保存的 JSON 中 SKU 图均为 1688 链接未替换为闲鱼 CDN，与日志「已替换为 CDN」不符，发布后规格图可能不显示")
                            except Exception as e:
                                _tlog("[1688-发布测试] 闲鱼发布 JSON 保存失败: %s" % e)
                        else:
                            _tlog("[1688-发布测试] 未配置 1688_collected 目录，未保存闲鱼发布 JSON")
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

        # Excel 列顺序与 _save_1688_detail_to_excel 一致，按下标读取，不依赖表头、无兜底
        _EXCEL_IDX = {
            "商品ID": 0, "标题": 1, "价格": 2, "发货地": 3, "详情链接": 4, "主图": 5,
            "主图URL列表": 6, "图片数": 7, "视频链接": 8, "详情描述": 9,
            "SKU整块(HTML)": 10, "SKU(skuMap)": 11, "商品属性": 12,
            "类目ID": 13, "顶级类目ID": 14,
        }

        def work():
            try:
                _tlog("[1688-发布测试] 步骤1 读取 Excel…")
                import pandas as pd
                df = pd.read_excel(excel_path, engine="openpyxl")
                if df is None or len(df) == 0:
                    _tlog("[1688-发布测试] 步骤1 失败: Excel 无数据")
                    log_queue.put(("msgbox_warn", ("提示", "Excel 无数据")))
                    log_queue.put(("done", None))
                    return
                _tlog("[1688-发布测试] 步骤1 完成，解析第一行（按列下标）…")
                row = df.iloc[0]
                ncol = len(row)

                def _v(i, default=""):
                    if i >= ncol:
                        return default
                    x = row.iloc[i]
                    if x is None:
                        return default
                    s = str(x).strip()
                    if not s or s.lower() == "nan":
                        return default
                    return s

                title = (_v(_EXCEL_IDX["标题"]) or "采集商品")[:30]
                desc_parts = [
                    _v(_EXCEL_IDX["标题"]),
                    _attrs_str_to_readable_for_desc(_v(_EXCEL_IDX["商品属性"])),
                    _v(_EXCEL_IDX["详情描述"]),
                ]
                desc = "\n".join(p for p in desc_parts if p) or title or "采集商品"
                price = _1688_excel_parse_price(row.iloc[_EXCEL_IDX["价格"]] if _EXCEL_IDX["价格"] < ncol else None)
                orig_price = price

                _tlog("[1688-发布测试] Excel 共 %d 列，列名: %s" % (ncol, [str(c)[:30] for c in row.index.tolist()]))
                sku_html = _v(_EXCEL_IDX["SKU整块(HTML)"])
                sku_map_str = None
                sku_props_str = None  # 有 HTML 时一并传入，保证整块维度取值+SKU图不丢
                _excel_sku_map_col = _v(_EXCEL_IDX["SKU(skuMap)"]) or ""
                if sku_html and "<" in sku_html:
                    _tlog("[1688-发布测试] 优先从 SKU整块(HTML) 解析（可解析颜色/尺寸按钮内的 SKU 图）…")
                    _props, _sku_map = _parse_sku_selection_html(sku_html)
                    if _sku_map:
                        img_count = sum(1 for ent in (_sku_map or []) if isinstance(ent, dict) for item in (ent.get("specList") or []) if isinstance(item, dict) and item.get("valueImage"))
                        _tlog("[1688-发布测试] SKU 解析结果: 从 HTML 解析到 %d 条 SKU；解析到 SKU 图片: %s，共 %d 个规格带图" % (len(_sku_map), "是" if img_count else "否", img_count))
                        if not img_count and _excel_sku_map_col and _excel_sku_map_col.strip().startswith("["):
                            _tlog("[1688-发布测试] HTML 解析无 SKU 图，改用 SKU(skuMap) 列（表格里带 valueImage 的数据）")
                            sku_map_str = _excel_sku_map_col.strip()
                            sku_props_str = None
                        else:
                            sku_map_str = json.dumps(_sku_map, ensure_ascii=False)
                            if _props:
                                sku_props_str = json.dumps(_props, ensure_ascii=False)
                                _tlog("[1688-发布测试] 已带 skuProps（整块维度取值），保证所有按钮/规格与 SKU 图写入发布 JSON")
                            if not img_count:
                                _tlog("[1688-发布测试] 说明: 若页面有颜色/尺寸图但为 0，请确认 HTML 含 button.sku-filter-button 内 img 或 expand-view-item 内 img")
                    else:
                        _tlog("[1688-发布测试] SKU整块(HTML) 解析后 SKU 条数为 0")
                if not sku_map_str:
                    sku_map_str = _excel_sku_map_col
                    if sku_map_str:
                        _tlog("[1688-发布测试] 使用 SKU(skuMap) 列（共 %d 字符）；未从 HTML 解析，SKU 图可能缺失" % len(sku_map_str))
                    else:
                        _tlog("[1688-发布测试] SKU(skuMap) 列为空，按列名查找含 skuMap 的列…")
                        for col in row.index:
                            if col and "skuMap" in str(col):
                                x = row[col]
                                if x is not None:
                                    s = str(x).strip()
                                    if s and s.lower() != "nan" and s.startswith("["):
                                        sku_map_str = s
                                        _tlog("[1688-发布测试] 从列「%s」读取到 SKU(skuMap)，共 %d 字符；未从 HTML 解析，SKU 图可能缺失" % (str(col)[:50], len(sku_map_str)))
                                        break
                                else:
                                    _tlog("[1688-发布测试] 列「%s」存在但单元格为空" % (str(col)[:50]))
                if not sku_map_str:
                    _tlog("[1688-发布测试] 最终未读取到 SKU 内容，将按单规格发布")
                item_properties, item_sku_list = None, None
                if sku_map_str:
                    _tlog("[1688-发布测试] 开始解析 SKU JSON（转闲鱼 item_properties + item_sku_list），共 %d 字符" % len(sku_map_str))
                    try:
                        item_properties, item_sku_list = _1688_excel_sku_to_xianyu(sku_props_str or "", sku_map_str, main_price_yuan=price)
                        if item_properties and item_sku_list:
                            pv_img_count = sum(1 for p in (item_properties or []) if isinstance(p, dict) for x in (p.get("propertyValues") or []) if isinstance(x, dict) and x.get("propertyValueImage"))
                            _tlog("[1688-发布测试] 解析成功: %d 条 SKU；item_properties 中带 propertyValueImage 的规格值: %d 个（将写入发布 JSON 并提交）" % (len(item_sku_list), pv_img_count))
                            if not pv_img_count:
                                _tlog("[1688-发布测试] 说明: 当前 SKU 数据无规格图，发布 JSON 中 publishItemProperties 将无 propertyValueImage")
                        else:
                            try:
                                arr = json.loads(sku_map_str)
                                first_keys = list(arr[0].keys()) if isinstance(arr, list) and arr and isinstance(arr[0], dict) else []
                                _tlog("[1688-发布测试] 解析返回空，首条 SKU 键: %s" % first_keys)
                            except Exception:
                                _tlog("[1688-发布测试] 解析返回空，SKU 列非合法 JSON 或格式异常")
                    except ValueError as e:
                        _tlog("[1688-发布测试] %s" % e)
                        log_queue.put(("msgbox_warn", ("发布测试", str(e))))
                        log_queue.put(("done", None))
                        return
                    except Exception as e:
                        _tlog("[1688-发布测试] 解析异常: %s" % e)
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
                    _tlog(f"[1688-发布测试] 解析出 {len(item_sku_list)} 条 SKU 写入 JSON")
                cat, item_post_fee_dto = None, None
                # 使用采集到的发货地：从 Excel 读取「发货地」，复用商品管理发布的 fill_item_addr_if_incomplete 补全高德 POI 后发布
                location_str = (_v(_EXCEL_IDX["发货地"]) or "").strip()
                addr = None
                if location_str:
                    addr = {"city": location_str, "area": location_str}
                    try:
                        from fetch_item_detail import fill_item_addr_if_incomplete
                        cookie_str = getattr(main_window, "cookie_str", "") or ""
                        addr = fill_item_addr_if_incomplete(addr, cookie_str)
                    except Exception as e:
                        _tlog("[1688-发布测试] 发货地 POI 补全异常: %s，将使用默认地址" % e)
                        addr = None
                    if not (addr and addr.get("poiId") and addr.get("divisionId") and addr.get("gps")):
                        if location_str:
                            _tlog("[1688-发布测试] 发货地「%s」补全未得到有效 POI，将使用默认地址发布" % (location_str[:30]))
                        addr = None
                    else:
                        _tlog("[1688-发布测试] 使用采集发货地「%s」补全 POI 后发布（poiName=%s）" % (location_str[:30], (addr.get("poiName") or "")[:20]))
                # 发布类目只用主图自动获取的推荐类目，不使用 Excel 类目ID
                _tlog("[1688-发布测试] 发布类目将使用主图推荐类目（自动获取）")

                main_urls_str = _v(_EXCEL_IDX["主图URL列表"]) or _v(_EXCEL_IDX["主图"])
                main_urls = [u.strip() for u in main_urls_str.replace("\r\n", "\n").split("\n") if u.strip()][:9]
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


def _on_1688_single(main_window):
    """单商品采集：在 1688 内嵌页打开详情或提示"""
    raw = (main_window.collect_1688_single_input.text() or "").strip()
    if not raw:
        QMessageBox.warning(main_window, "提示", "请输入 1688 商品 ID 或详情页 URL")
        return
    # 若为数字或短数字，视为 offerId，拼 1688 详情页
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


def _on_1688_shop(main_window):
    """整店采集"""
    raw = (main_window.collect_1688_shop_input.text() or "").strip()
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

    # ---------- 设置采集的功能区（与图2一致）----------
    panel = QWidget()
    panel_layout = QVBoxLayout(panel)
    panel_layout.setContentsMargins(8, 8, 8, 16)

    tip = QLabel("双击列表关键字会自动根据你下方设置的条件加入到列队任务，点击开始采集就可以了")
    tip.setWordWrap(True)
    panel_layout.addWidget(tip)

    # 筛选条件
    filter_frame = QFrame()
    filter_frame.setStyleSheet("QFrame { background: #f5f5f5; border-radius: 6px; padding: 4px; }")
    filter_layout = QVBoxLayout(filter_frame)
    row2 = QHBoxLayout()
    main_window.collect_1688_filter_personal = QCheckBox("个人闲置")
    main_window.collect_1688_filter_baoyou = QCheckBox("包邮")
    main_window.collect_1688_filter_new = QCheckBox("全新")
    main_window.collect_1688_filter_appraise = QCheckBox("验货宝")
    main_window.collect_1688_filter_insurance = QCheckBox("验号担保")
    main_window.collect_1688_filter_yxp = QCheckBox("超赞鱼小铺")
    main_window.collect_1688_filter_resell = QCheckBox("转卖")
    for cb in (main_window.collect_1688_filter_personal, main_window.collect_1688_filter_baoyou, main_window.collect_1688_filter_new,
               main_window.collect_1688_filter_appraise, main_window.collect_1688_filter_insurance, main_window.collect_1688_filter_yxp, main_window.collect_1688_filter_resell):
        row2.addWidget(cb)
    row2.addStretch()
    filter_layout.addLayout(row2)
    panel_layout.addWidget(filter_frame)

    # 关键字采集
    kw_row = QHBoxLayout()
    kw_row.addWidget(QLabel("关键字采集:"))
    main_window.collect_1688_keyword_input = QLineEdit()
    main_window.collect_1688_keyword_input.setPlaceholderText("例如: 螺丝刀")
    kw_row.addWidget(main_window.collect_1688_keyword_input)
    kw_row.addWidget(QLabel("  采集多少页"))
    main_window.collect_1688_pages_input = QLineEdit()
    main_window.collect_1688_pages_input.setPlaceholderText("1")
    main_window.collect_1688_pages_input.setText("1")
    main_window.collect_1688_pages_input.setMaximumWidth(50)
    kw_row.addWidget(main_window.collect_1688_pages_input)
    kw_row.addWidget(QLabel("  每采集"))
    main_window.collect_1688_pause_every_input = QLineEdit()
    main_window.collect_1688_pause_every_input.setPlaceholderText("30")
    main_window.collect_1688_pause_every_input.setText("30")
    main_window.collect_1688_pause_every_input.setMaximumWidth(42)
    kw_row.addWidget(main_window.collect_1688_pause_every_input)
    kw_row.addWidget(QLabel("条暂停"))
    main_window.collect_1688_pause_input = QLineEdit()
    main_window.collect_1688_pause_input.setPlaceholderText("30-40")
    main_window.collect_1688_pause_input.setText("30-40")
    main_window.collect_1688_pause_input.setMaximumWidth(80)
    kw_row.addWidget(main_window.collect_1688_pause_input)
    kw_row.addWidget(QLabel("秒"))
    btn_import = QPushButton("导入采集")
    btn_import.clicked.connect(lambda: _on_1688_import(main_window))
    btn_import.setStyleSheet("QPushButton { background: #2196F3; color: white; padding: 6px 12px; }")
    kw_row.addWidget(btn_import)
    btn_add = QPushButton("加入队列")
    btn_add.clicked.connect(lambda: _on_1688_add_queue(main_window))
    btn_add.setStyleSheet("QPushButton { background: #4CAF50; color: white; padding: 6px 12px; }")
    kw_row.addWidget(btn_add)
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
    kw_row.addStretch()
    panel_layout.addLayout(kw_row)

    # 任务表
    main_window.collect_1688_task_table = QTableWidget()
    main_window.collect_1688_task_table.setColumnCount(9)
    main_window.collect_1688_task_table.setHorizontalHeaderLabels(["ID", "关键字", "采集账号", "页数", "暂停(秒)", "状态", "发布状态", "创建时间", "筛选条件"])
    for col in (0, 2, 3, 4, 5, 6):
        main_window.collect_1688_task_table.horizontalHeader().setSectionResizeMode(col, QHeaderView.ResizeMode.Interactive)
    main_window.collect_1688_task_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
    main_window.collect_1688_task_table.horizontalHeader().setSectionResizeMode(8, QHeaderView.ResizeMode.Stretch)
    main_window.collect_1688_task_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    main_window.collect_1688_task_table.setMaximumHeight(160)
    panel_layout.addWidget(main_window.collect_1688_task_table)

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
    btn_publish_test.setToolTip("用 1688_collected 下最新 Excel 的第一条数据发到闲鱼（仅图片，不发布视频）")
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
    detail_row.addStretch()
    panel_layout.addLayout(detail_row)

    # 单商品采集
    single_row = QHBoxLayout()
    single_row.addWidget(QLabel("单商品采集（商品ID或URL）:"))
    main_window.collect_1688_single_input = QLineEdit()
    main_window.collect_1688_single_input.setPlaceholderText("例如: 847577715204 或 https://detail.1688.com/offer/xxx.html")
    single_row.addWidget(main_window.collect_1688_single_input)
    btn_single = QPushButton("采集到数据库")
    btn_single.clicked.connect(lambda: _on_1688_single(main_window))
    btn_single.setStyleSheet("QPushButton { background: #4CAF50; color: white; padding: 6px 12px; }")
    single_row.addWidget(btn_single)
    panel_layout.addLayout(single_row)

    # 整店复制
    shop_row = QHBoxLayout()
    shop_row.addWidget(QLabel("整店复制（店铺链接或 user_id）:"))
    main_window.collect_1688_shop_input = QLineEdit()
    main_window.collect_1688_shop_input.setPlaceholderText("例如: https://shop.1688.com/xxx 或 memberId")
    shop_row.addWidget(main_window.collect_1688_shop_input)
    btn_shop = QPushButton("整店采集")
    btn_shop.clicked.connect(lambda: _on_1688_shop(main_window))
    btn_shop.setStyleSheet("QPushButton { background: #FF9800; color: white; padding: 6px 12px; }")
    shop_row.addWidget(btn_shop)
    panel_layout.addLayout(shop_row)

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
