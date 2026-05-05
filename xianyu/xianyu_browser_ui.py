#!/usr/bin/env python3
"""
闲鱼助手 - 内嵌浏览器 UI
手机扫码登录 → 自动获取 Cookie → 获取商品详情 / 发货
"""
# 软件版本号：仅以全局设置保存的「当前软件版本」本地文件为准，界面展示、迁库与升级鉴定均用此单一来源
try:
    from version import get_local_app_version
except Exception:
    get_local_app_version = lambda: ""


def _parse_version(s):
    """将版本字符串转为可比较的元组，如 '1.0.1' -> (1, 0, 1)。"""
    if not s or not isinstance(s, str):
        return (0, 0, 0)
    parts = (s.strip().split("-")[0].split("."))[:4]
    out = []
    for p in parts:
        p = "".join(c for c in p if c.isdigit())
        out.append(int(p) if p else 0)
    while len(out) < 3:
        out.append(0)
    return tuple(out[:3])


def _check_new_version_and_prompt(parent_window):
    """登录后从版本列表中取「比当前新」的最新一条，按策略弹窗。当前版本：读本地保存的「当前软件版本」。"""
    try:
        from db import db_manager
        from PyQt6.QtGui import QDesktopServices
        from PyQt6.QtCore import QUrl
        current_ver = get_local_app_version()
        row = db_manager.get_latest_newer_than(current_ver)
        if not row:
            return
        latest = (row.get("version") or "").strip()
        url = (row.get("download_url") or "").strip()
        force = bool(row.get("force_upgrade"))
        msg = "发现新版本：%s\n当前版本：%s\n请及时更新以获取最新功能。" % (latest, current_ver)
        if url:
            msg += "\n\n下载地址：%s" % url
        box = QMessageBox(parent_window)
        box.setWindowTitle("强制升级" if force else "版本更新提醒")
        box.setText(msg)
        box.setIcon(QMessageBox.Icon.Warning if force else QMessageBox.Icon.Information)
        open_btn = box.addButton("打开下载", QMessageBox.ButtonRole.ActionRole)
        if force:
            quit_btn = box.addButton("退出程序", QMessageBox.ButtonRole.RejectRole)
        else:
            ok_btn = box.addButton("确定", QMessageBox.ButtonRole.AcceptRole)
        box.exec()
        clicked = box.clickedButton()
        if clicked == open_btn and url:
            QDesktopServices.openUrl(QUrl(url))
        if force:
            # 强制升级：无论点哪个，关闭弹窗后退出程序
            if hasattr(parent_window, "close"):
                parent_window.close()
            import sys
            sys.exit(0)
    except Exception:
        pass


import sys
import os
import asyncio
import re
import time
import json
import base64
import queue
import shutil
import threading
import requests
from concurrent.futures import ThreadPoolExecutor

# 打包 exe 无控制台时 stdout/stderr 可能为 None，导致 write 报错，用 devnull 替代
if getattr(sys, 'frozen', False):
    if sys.stdout is None:
        sys.stdout = open(os.devnull, 'w')
    if sys.stderr is None:
        sys.stderr = open(os.devnull, 'w')

# 避免 loguru 在 Windows GBK 下写入 ℹ/🗄️ 等字符导致 'gbk' codec can't encode
try:
    from loguru import logger
    logger.remove()
    logger.add(sys.stderr, format="{time:HH:mm:ss} | {level: <8} | {message}")
except Exception:
    pass

# PyInstaller 打包后：资源在 sys._MEIPASS；未打包时用 __file__ 所在目录
if getattr(sys, 'frozen', False):
    script_dir = sys._MEIPASS
    exe_dir = os.path.dirname(sys.executable)  # exe 所在目录，供用户放置 .env、global_config.yml
    os.chdir(exe_dir)   # 单独包时工作目录设为 exe 目录，避免相对路径写入 _MEIPASS 导致卡死
else:
    script_dir = os.path.dirname(os.path.abspath(__file__))
    exe_dir = script_dir
    os.chdir(script_dir)
sys.path.insert(0, script_dir)

# 加载 .env、.env.local
def _apply_env_file(p):
    if not p or not os.path.isfile(p):
        return
    try:
        from dotenv import load_dotenv
        load_dotenv(p)
    except Exception:
        pass
    try:
        with open(os.path.abspath(p), "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, _, v = line.partition("=")
                    if k.strip():
                        os.environ[k.strip()] = v.strip()
    except Exception:
        pass

try:
    if getattr(sys, 'frozen', False):
        for name in (".env", ".env.local"):
            _apply_env_file(os.path.join(script_dir, name))
    else:
        from dotenv import load_dotenv
        for d in (exe_dir, script_dir):
            load_dotenv(os.path.join(d, ".env"))
            load_dotenv(os.path.join(d, ".env.local"))
except Exception:
    pass

# 采集功能依赖 blackboxprotobuf，必须用项目 venv 的 Python 启动
try:
    import blackboxprotobuf  # noqa: F401
except ModuleNotFoundError:
    print("=" * 60)
    print("缺少 blackboxprotobuf，采集功能无法使用。")
    print("请用「项目虚拟环境」启动本程序：")
    print("  1. 在 Cursor 里打开终端（Ctrl+`）")
    print("  2. 输入: cd d:\\cursor\\xianyu-auto-reply-main")
    print("  3. 输入: .\\venv\\Scripts\\python.exe xianyu_browser_ui.py")
    print("=" * 60)
    input("按回车键退出...")
    sys.exit(1)

try:
    from PyQt6.QtWidgets import (
        QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
        QPushButton, QLabel, QLineEdit, QTextEdit, QGroupBox,
        QMessageBox, QTabWidget, QFrame, QScrollArea, QSizePolicy, QCheckBox,
        QSplitter, QListWidget, QListWidgetItem, QMenu,
        QDialog, QDialogButtonBox, QStackedWidget,
        QTableWidgetItem,
    )
    from PyQt6.QtCore import Qt, QUrl, QTimer, QThread, QBuffer, QByteArray, QIODevice, QLocale, pyqtSignal
    from PyQt6.QtGui import QFont, QColor, QBrush, QTextCursor, QPixmap, QCloseEvent
    from PyQt6.QtNetwork import QNetworkAccessManager, QNetworkRequest
    from PyQt6.QtWebEngineWidgets import QWebEngineView
    from PyQt6.QtWebEngineCore import (
        QWebEngineCookieStore, QWebEngineProfile, QWebEnginePage, QWebEngineSettings,
    )
    PYQT_AVAILABLE = True
except Exception as e:
    PYQT_AVAILABLE = False
    _pyqt_error = e

if not PYQT_AVAILABLE:
    print("请先安装 PyQt6 与 PyQt6-WebEngine: pip install PyQt6 PyQt6-WebEngine")
    print("若已安装仍报错，请用当前 Python 执行: python -m pip install PyQt6 PyQt6-WebEngine")
    print("导入失败详情:", _pyqt_error)
    sys.exit(1)

from xianyu_browser_helpers import (
    get_js_intercept_user_page_head,
    make_address_search_script,
    do_fetch_search_results,
    do_fetch_shop_item_list,
    do_fetch_order_detail,
    do_confirm_ship,
    do_fetch_sell_order_mtop,
    do_fetch_order_list,
    build_sell_order_mtop_url,
    build_buy_order_mtop_request,
    build_update_deliver_address_request,
    build_address_list_request,
    parse_address_list_response,
    build_update_deliver_address_request_v2,
    build_item_detail_request,
    parse_item_detail_response,
    build_gaia_order_price_request,
    parse_gaia_order_price_response,
    build_order_render_request,
    parse_order_render_response,
    build_create_order_request_from_render,
    build_create_order_request,
    parse_create_order_response,
    _parse_full_address_to_region,
    do_update_deliver_address_background_sync,
    build_delete_item_request,
    build_downshelf_item_request,
    build_upshelf_item_request,
    build_upshelf_via_downshelf_request,
    UPSHELF_API_GUESSES,
    UPSHELF_VIA_DOWNSHELF_BODY_GUESSES,
    _parse_sell_order_mtop_response,
    _parse_bought_list_response,
    build_bought_list_request,
    build_comment_publish_request,
    parse_comment_publish_response,
    build_idle_wx_editdetail_request,
    build_idle_wx_edit_request,
    build_order_detail_request,
    parse_order_detail_response,
    build_polish_request,
    _parse_buy_order_mtop_response,
    parse_update_deliver_address_response,
    parse_delete_item_response,
    parse_downshelf_item_response,
    parse_upshelf_item_response,
)

# IM 聊天、滑块、油猴已移至 ui_tab_im.py

# 确保一启动就有输出，便于排查「没反应」（打包 exe 无控制台时 stdout/stderr 可能为 None）
if __name__ == "__main__":
    try:
        if sys.stdout is not None:
            sys.stdout.write("闲鱼助手脚本已加载，即将启动...\n")
            sys.stdout.flush()
        if sys.stderr is not None:
            sys.stderr.write("闲鱼助手脚本已加载，即将启动...\n")
            sys.stderr.flush()
    except Exception:
        pass


# 「同步订单」我卖出：单轮最多拉取页数（防止接口 hasMore 等误判导致长时间拉取）
ORDER_MGMT_SYNC_MAX_PAGES = 30


class _OrderMgmtSaveOrdersWorker(QThread):
    """后台线程：同步订单最后一页时，将 get_source_info + save_sell_orders 放在子线程执行，避免主线程卡死。"""
    done_signal = pyqtSignal(bool, str)  # (success, error_message)

    def __init__(self, db, user_key: str, buf: list, parent=None):
        super().__init__(parent)
        self._db = db
        self._user_key = user_key
        self._buf = buf

    def run(self):
        err_msg = ""
        try:
            if callable(getattr(self._db, "get_source_info_by_my_item_ids", None)):
                from db.db_collected import canonical_my_item_id
                my_ids = [canonical_my_item_id(o.get("itemId") or "") for o in self._buf if canonical_my_item_id(o.get("itemId") or "")]
                if my_ids:
                    source_map = self._db.get_source_info_by_my_item_ids(my_ids) or {}
                    for o in self._buf:
                        mid = canonical_my_item_id(o.get("itemId") or "")
                        info = source_map.get(mid) or {}
                        sid = (info.get("source_item_id") or "").strip()
                        o["sourceItemId"] = sid if sid else "-"
                for o in self._buf:
                    if "sourceItemId" not in o:
                        o["sourceItemId"] = "-"
            else:
                for o in self._buf:
                    o["sourceItemId"] = o.get("sourceItemId", "-")
            self._db.save_sell_orders(self._user_key, self._buf)
            self.done_signal.emit(True, "")
        except Exception as e:
            err_msg = str(e) or "未知错误"
            self.done_signal.emit(False, err_msg)


class XianyuBrowserUI(QMainWindow):
    """闲鱼内嵌浏览器 UI"""

    # 店铺列表异步：从工作线程发到主线程的日志/结果/错误（避免 QTimer.singleShot 在某些环境下不触发）
    shop_list_log_msg = pyqtSignal(str)
    shop_list_finished = pyqtSignal(object, str)  # (result, user_id)
    shop_list_failed = pyqtSignal(object)         # exception
    # 本店商品管理-已发布：从工作线程发到主线程的店铺 API 结果
    collected_mgmt_shop_result = pyqtSignal(object)
    # 本店商品管理-全部/待发布：从工作线程发到主线程的数据库列表结果（异步载入）
    collected_mgmt_db_list_result = pyqtSignal(object)
    # 数据分析页（在售/已下架）：子线程加载快照+日汇总+详情拉取+当前页销售/发布时间后发到主线程渲染，减轻卡顿
    collected_analytics_load_result = pyqtSignal(object)
    # 商品采集：从工作线程发到主线程的日志和完成通知（避免 UI 阻塞）
    collect_log_msg = pyqtSignal(str)
    collect_finished = pyqtSignal(object)  # dict: {ok, total_items?, total_saved?, error?}
    # 采集任务队列更新（刷新任务列表表格）
    collect_queue_updated = pyqtSignal()
    # 队列中单个任务完成后由工作线程 emit，在主线程执行下一项（子线程里 QTimer.singleShot 不会在主线程执行）
    collect_queue_continue = pyqtSignal()
    # 浏览器采集：同上
    browser_collect_log_msg = pyqtSignal(str)
    browser_collect_finished = pyqtSignal(object)
    # Token 获取失败时由子线程 emit，在主线程弹出手动输入 Cookie 对话框
    token_fail_show_manual_cookie = pyqtSignal()
    # 修改收货地址：子线程完成后 emit(success, error)，在主线程打日志并 on_done，避免 QTimer.singleShot 在子线程不触发
    update_address_result_signal = pyqtSignal(bool, str)
    # 转聊/自动回复：子线程 handler 返回后 emit(result)，在主线程执行注入页面，避免 QTimer.singleShot 在子线程不触发
    inject_pending_result_signal = pyqtSignal(object)
    # 上家回复落库成功：子线程落库完成后 emit，在主线程执行转聊（handler+注入），避免 QTimer.singleShot 在子线程不触发
    relay_after_persist_signal = pyqtSignal()
    # AI 改文案（批量发布）：子线程改写结果/日志发到主线程，避免 QTimer.singleShot 在子线程不触发
    rewrite_log_signal = pyqtSignal(str)
    rewrite_result_signal = pyqtSignal(int, object)   # (i, (title, desc))
    rewrite_task_started_signal = pyqtSignal(int)    # 某条 AI 改写任务在后台线程真正开始处理时发出 (i)，用于「按条」计时超时
    rewrite_backend_error_signal = pyqtSignal()
    # 多用户：切换账号标签时发出，供本店商品管理/采集等按当前用户 DB 刷新
    current_user_changed = pyqtSignal()
    # IM 聊天里「删除商品」：后台线程删除完成后 emit(result, my_item_id, my_shop_id_override)，在主线程写库/打日志，避免子线程碰 Qt 卡死
    im_delete_finished = pyqtSignal(object, str, object)  # (result dict, my_item_id, my_shop_id_override)
    # IM 头像拉取：落库在子线程，用 signal 投递到主线程执行（与订单拉取同样：主线程 inject + QTimer 读结果）
    schedule_im_avatar_fetch_signal = pyqtSignal(int, str, object, str)  # (tab_index, customer_uid, user_id, nickname)
    # 全局设置：子线程查库后回传，主线程填表
    settings_shops_table_result = pyqtSignal(object)  # dict: user_id, shops, device_name, id_to_username, id_to_device
    # 订单管理：子线程查库后回传，主线程更新表格
    order_mgmt_db_loaded = pyqtSignal(object, str, object)  # (orders list, user_key, error optional)
    # 已买商品：子线程查库后回传，主线程更新表格
    bought_mgmt_db_loaded = pyqtSignal(object, str, object)  # (orders list, user_key, error optional)
    # IM 消息落库：子线程落库完成后回传，主线程决定是否拉头像 (tab_index, customer_uid, user_id, nickname, sid, existing_avatar, avatar_url)
    im_persist_incoming_done = pyqtSignal(int, str, object, str, object, str, str)

    LOGIN_URL = "https://www.goofish.com"
    IM_URL = "https://www.goofish.com/im"  # 消息/聊天页，一打开就显示此页
    PUBLISH_URL = "https://www.goofish.com/publish"
    ADDRESS_PAGE_URL = "https://h5.m.goofish.com/app/vip/receiver-address/pages/site-list?closeMod=site&pageType=0&site=xianyu"  # 收货地址列表页，弹窗打开后在该页内执行修改地址 JS
    GOOFISH_DOMAIN = ".goofish.com"

    def __init__(self):
        super().__init__()
        self.app_version = get_local_app_version()
        try:
            from device_identity import get_device_display_name
            self.device_name = get_device_display_name()
        except Exception:
            self.device_name = "未知设备"
        self._cookie_sync_start_time = time.time()  # 用于「启动 5 秒后才首次取 Cookie」
        self._waiting_manual_cookie = False  # 为 True 时表示正在等用户输入 Cookie，暂停自动同步
        self.cookie_dict = {}  # 收集的 Cookie {name: value}
        self.cookie_str = ""   # 格式化后的 Cookie 字符串
        self.search_page = 1   # 搜索当前页码
        self.search_has_next = False  # 搜索是否有下一页
        self.order_list_page = 1
        self.order_list_has_next = False
        self.order_list_table_code = ""  # buy_order / sell_order
        self._shop_items = []  # 最近一次「获取店铺商品列表」的结果，供「一键复制全店」使用
        self._popup_windows = []  # 弹窗引用，避免被回收
        self.shop_list_log_msg.connect(self._log)
        self.shop_list_finished.connect(self._on_shop_item_list_result_async)
        self.shop_list_failed.connect(self._on_shop_item_list_error_async)
        self.token_fail_show_manual_cookie.connect(self._on_show_token_fail_manual_cookie_dialog)
        self.schedule_im_avatar_fetch_signal.connect(self._on_schedule_im_avatar_fetch)
        # 预设用系统浏览器打开链接（订单管理点标题等）；IM 页签建立后会覆写为内嵌浏览器
        self._current_webview_load = self._open_url_in_browser
        self._init_ui()

    def _open_url_in_browser(self, url: str):
        """在系统预设浏览器或内嵌浏览器打开 URL（IM 页签建立后会改为内嵌）。"""
        from PyQt6.QtGui import QDesktopServices
        QDesktopServices.openUrl(QUrl(url))

    def _init_ui(self):
        self.setWindowTitle("闲鱼助手 - 扫码登录 · 获取详情 · 订单详情 · 买到的/我卖出的 · 搜索商品 · 店铺商品 · 发货")
        self.setMinimumSize(1280, 800)
        self.resize(1400, 900)

        central = QWidget()
        self.setCentralWidget(central)
        root_layout = QHBoxLayout(central)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(0)

        # 左侧固定导航栏：顶部用户区 + 导航项，统一样式与间距
        self._app_sidebar = QFrame()
        self._app_sidebar.setObjectName("appLeftSidebar")
        self._app_sidebar.setFixedWidth(96)
        self._app_sidebar.setStyleSheet("""
            #appLeftSidebar {
                background: qlineargradient(x1:0,y1:0,x2:1,y2:0, stop:0 #252528, stop:1 #2a2a2e);
                border-right: 1px solid rgba(255,255,255,0.06);
            }
        """)
        sidebar_layout = QVBoxLayout(self._app_sidebar)
        sidebar_layout.setContentsMargins(10, 16, 10, 16)
        sidebar_layout.setSpacing(0)

        # 当前用户区：头像 + 昵称 + 在线状态，略成组
        self._sidebar_user_frame = QFrame()
        self._sidebar_user_frame.setObjectName("sidebarUserFrame")
        self._sidebar_user_frame.setStyleSheet("""
            #sidebarUserFrame {
                background: rgba(255,255,255,0.05);
                border-radius: 10px;
                padding: 2px;
            }
        """)
        user_inner = QVBoxLayout(self._sidebar_user_frame)
        user_inner.setContentsMargins(8, 10, 8, 10)
        user_inner.setSpacing(6)
        self._sidebar_avatar = QLabel()
        self._sidebar_avatar.setFixedSize(40, 40)
        self._sidebar_avatar.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._sidebar_avatar.setScaledContents(True)
        self._sidebar_avatar.setStyleSheet(
            "background: #5ac8fa; border-radius: 20px; color: #fff; font-size: 16px; font-weight: bold;"
        )
        self._sidebar_avatar.setText("?")
        self._sidebar_avatar.setObjectName("sidebarAvatar")
        user_inner.addWidget(self._sidebar_avatar, 0, Qt.AlignmentFlag.AlignCenter)
        self._sidebar_nickname = QLabel()
        self._sidebar_nickname.setStyleSheet("color: #e8e8ed; font-size: 11px; font-weight: 500; background: transparent;")
        self._sidebar_nickname.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._sidebar_nickname.setWordWrap(True)
        self._sidebar_nickname.setMaximumWidth(76)
        self._sidebar_nickname.setText("未登录")
        user_inner.addWidget(self._sidebar_nickname, 0, Qt.AlignmentFlag.AlignCenter)
        self._sidebar_online = QLabel()
        self._sidebar_online.setStyleSheet("color: #34c759; font-size: 10px; background: transparent;")
        self._sidebar_online.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._sidebar_online.setText("在线")
        user_inner.addWidget(self._sidebar_online, 0, Qt.AlignmentFlag.AlignCenter)
        sidebar_layout.addWidget(self._sidebar_user_frame, 0, Qt.AlignmentFlag.AlignCenter)

        sidebar_layout.addSpacing(14)
        _labels = ["消息", "功能区", "商品采集", "浏览器采", "1688采集", "商品管理", "已售商品", "已买商品", "本店数据", "全局设置", "AI客服"]
        self._sidebar_btns = []
        _nav_btn_style = """
            QPushButton {
                color: #a1a1a6; font-size: 12px; border: none; background: transparent;
                border-radius: 8px; padding: 10px 8px; text-align: center; margin: 0 4px;
            }
            QPushButton:hover {
                color: #fff; background: rgba(255,255,255,0.08);
            }
            QPushButton:checked {
                color: #5ac8fa; background: rgba(90,200,250,0.18);
                font-weight: 500;
            }
        """
        for i, text in enumerate(_labels):
            btn = QPushButton(text)
            btn.setCheckable(True)
            btn.setMinimumHeight(44)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setStyleSheet(_nav_btn_style)
            btn.clicked.connect(lambda checked, idx=i: _on_sidebar_click(self, idx))
            self._sidebar_btns.append(btn)
            sidebar_layout.addWidget(btn)
        # 功能区(1)、浏览器采(3) 仅超管显示，其他账号登录后隐藏
        self._sidebar_idx_function = 1
        self._sidebar_idx_browser_collect = 3
        sidebar_layout.addSpacing(10)
        from ui_tab_im import _show_clear_cache_dialog
        btn_clear = QPushButton("清理缓存")
        btn_clear.setMinimumHeight(40)
        btn_clear.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_clear.setStyleSheet("""
            QPushButton {
                color: #6c6c70; font-size: 11px; border: none; background: transparent;
                border-radius: 8px; padding: 8px;
            }
            QPushButton:hover { color: #a1a1a6; background: rgba(255,255,255,0.05); }
        """)
        btn_clear.clicked.connect(lambda: _show_clear_cache_dialog(self))
        sidebar_layout.addWidget(btn_clear)
        sidebar_layout.addStretch()
        self._sidebar_btns[0].setChecked(True)

        def _on_sidebar_click(win, idx):
            for j, b in enumerate(win._sidebar_btns):
                b.setChecked(j == idx)
            if hasattr(win, "main_stack") and 0 <= idx < win.main_stack.count():
                win.main_stack.setCurrentIndex(idx)
            win._update_sidebar_user_display()

        def _on_avatar_reply(idx_for_avatar):
            """网络请求返回后只在仍为当前用户时设置头像图。"""
            reply = self.sender()
            if reply is None:
                return
            try:
                if getattr(self, "_current_im_index", -1) != idx_for_avatar:
                    return
                data = reply.readAll().data()
                if not data:
                    return
                pix = QPixmap()
                if not pix.loadFromData(data):
                    return
                pix = pix.scaled(40, 40, Qt.AspectRatioMode.KeepAspectRatioByExpanding, Qt.TransformationMode.SmoothTransformation)
                self._sidebar_avatar.setPixmap(pix)
                self._sidebar_avatar.setText("")
            except Exception:
                pass
            reply.deleteLater()

        def _update_sidebar_user_display():
            """根据当前选中的 IM 标签对应账号更新侧栏顶部昵称/头像/在线状态。不查库，不轮询鉴权。"""
            users = getattr(self, "_im_users", None)
            idx = getattr(self, "_current_im_index", 0)
            if not users or idx < 0 or idx >= len(users):
                self._sidebar_nickname.setText("未登录")
                self._sidebar_avatar.setPixmap(QPixmap())
                self._sidebar_avatar.setText("?")
                self._sidebar_online.setText("—")
                self._sidebar_online.setStyleSheet("color: #888; font-size: 10px; background: transparent;")
                return
            u = users[idx]
            from ui_tab_im import get_display_name_for_user, get_im_online_by_tab_index
            nickname = get_display_name_for_user(self, idx)
            self._sidebar_nickname.setText(nickname)
            is_online = get_im_online_by_tab_index(idx)
            self._sidebar_online.setText("在线" if is_online else "离线")
            self._sidebar_online.setStyleSheet(
                "color: #34c759; font-size: 10px; background: transparent;" if is_online
                else "color: #888; font-size: 10px; background: transparent;")
            avatar_url = (u.get("avatar_url") or "").strip()
            if avatar_url and avatar_url.startswith(("http://", "https://")):
                if not getattr(self, "_avatar_network", None):
                    self._avatar_network = QNetworkAccessManager(self)
                req = QNetworkRequest(QUrl(avatar_url))
                reply = self._avatar_network.get(req)
                reply.finished.connect(lambda idx_for_avatar=idx: _on_avatar_reply(idx_for_avatar))
            else:
                self._sidebar_avatar.setPixmap(QPixmap())
                self._sidebar_avatar.setText((nickname[0] if nickname else "?")[:1].upper())
        self._update_sidebar_user_display = _update_sidebar_user_display

        def _update_sidebar_admin_only_visibility():
            """仅 super_admin 显示「功能区」「浏览器采」，其他账号隐藏。若当前在二者之一则切回消息页。"""
            try:
                from auth_local import get_current_user
                u = get_current_user()
                is_super_admin = u and (str(u.get("role") or "").strip() == "super_admin")
                for idx in (self._sidebar_idx_function, self._sidebar_idx_browser_collect):
                    if 0 <= idx < len(self._sidebar_btns):
                        self._sidebar_btns[idx].setVisible(is_super_admin)
                if not is_super_admin and hasattr(self, "main_stack"):
                    cur = self.main_stack.currentIndex()
                    if cur == self._sidebar_idx_function or cur == self._sidebar_idx_browser_collect:
                        self.main_stack.setCurrentIndex(0)
                        for j, b in enumerate(self._sidebar_btns):
                            b.setChecked(j == 0)
            except Exception:
                pass
        self._update_sidebar_admin_only_visibility = _update_sidebar_admin_only_visibility

        # 右侧：顶部固定账号标签栏 + 下方内容堆叠（0=IM 聊天内容，1=功能区，2=商品采集，3=浏览器采集，4=本店商品管理），打开功能菜单后账号标签页不被覆盖
        from ui_tab_im import build_im_tab
        from db import db_manager
        im_tab_bar_container, im_content_stack = build_im_tab(self)
        self.get_current_db = lambda: db_manager
        self.im_persist_incoming_done.connect(self._on_im_persist_incoming_done)

        from ui_tab_function import build_function_tab
        func_widget = build_function_tab(self)

        from ui_tab_collect import build_collect_tab, _refresh_collect_task_table, _refresh_collect_task_table_sync, _run_next_queue_task
        collect_widget = build_collect_tab(self)
        self.collect_log_msg.connect(self._on_collect_log)
        self.collect_finished.connect(self._on_collect_finished)
        self.collect_queue_updated.connect(lambda: _refresh_collect_task_table_sync(self, use_main_connection=True))
        self.collect_queue_continue.connect(lambda: _run_next_queue_task(self))
        # 不在切换用户时刷新采集任务表，仅当用户点击「商品采集」切到该页时再刷新

        from ui_tab_browser_collect import build_browser_collect_tab
        browser_collect_widget = build_browser_collect_tab(self)
        from ui_tab_1688_collect import build_1688_collect_tab
        collect_1688_widget = build_1688_collect_tab(self)
        self.browser_collect_log_msg.connect(self._on_browser_collect_log)
        self.browser_collect_finished.connect(self._on_browser_collect_finished)

        from ui_tab_collected_mgmt import build_collected_mgmt_tab, build_analytics_tab, _apply_shop_items_to_table, _apply_db_list_result, _refresh_table, _bind_collected_mgmt_to_current_im_tab, _check_unsynced_publish_batch_and_prompt
        from ui_tab_collected_mgmt_pkg.filters import _recalc_count_stats_then_update_filter_counts
        def _on_shop_result(r):
            _apply_shop_items_to_table(self, r)
            if getattr(self, "collected_analytics_table", None):
                _refresh_table(self, "collected_analytics")
        self.collected_mgmt_shop_result.connect(_on_shop_result)
        self.collected_mgmt_db_list_result.connect(lambda data: _apply_db_list_result(self, data))
        from ui_tab_collected_mgmt_pkg.refresh import _apply_analytics_load_result
        self.collected_analytics_load_result.connect(lambda data: _apply_analytics_load_result(self, data))
        self.rewrite_log_signal.connect(self._on_rewrite_log)
        self.rewrite_result_signal.connect(self._on_rewrite_result)
        self.rewrite_task_started_signal.connect(self._on_rewrite_task_started)
        self.rewrite_backend_error_signal.connect(self._on_rewrite_backend_error)
        mgmt_widget = build_collected_mgmt_tab(self)
        from ui_tab_order_mgmt import build_order_mgmt_tab, build_bought_mgmt_tab
        order_mgmt_widget = build_order_mgmt_tab(self)
        self.order_mgmt_db_loaded.connect(self._on_order_mgmt_db_loaded)
        bought_mgmt_widget = build_bought_mgmt_tab(self)
        self.bought_mgmt_db_loaded.connect(self._on_bought_mgmt_db_loaded)
        analytics_widget = build_analytics_tab(self)

        from ui_tab_settings import build_settings_tab
        settings_widget = build_settings_tab(self)

        from ui_tab_ai_customer import build_ai_customer_tab
        ai_customer_widget = build_ai_customer_tab(self)

        self.main_stack = QStackedWidget()
        self.main_stack.addWidget(im_content_stack)
        self.main_stack.addWidget(func_widget)
        self.main_stack.addWidget(collect_widget)
        self.main_stack.addWidget(browser_collect_widget)
        self.main_stack.addWidget(collect_1688_widget)
        self.main_stack.addWidget(mgmt_widget)
        self.main_stack.addWidget(order_mgmt_widget)
        self.main_stack.addWidget(bought_mgmt_widget)
        self.main_stack.addWidget(analytics_widget)
        self.main_stack.addWidget(settings_widget)
        self.main_stack.addWidget(ai_customer_widget)
        def _on_main_stack_changed(idx):
            # 本店商品管理页要求工具栏（搜索+下架等）不被打压，切到该页时限制内容区最小宽度
            self.main_stack.setMinimumWidth(1020 if idx == 5 else 0)
            if idx == 0:
                from ui_tab_im import _run_im_links_and_relay_once
                _run_im_links_and_relay_once(self)
            elif idx == 2:
                _refresh_collect_task_table(self)
            elif idx == 5 and hasattr(self, "collected_mgmt_table"):
                _bind_collected_mgmt_to_current_im_tab(self)
                _refresh_table(self)
                _check_unsynced_publish_batch_and_prompt(self)
                _recalc_count_stats_then_update_filter_counts(self, async_run=True)
            elif idx == 6:
                # 订单管理：默认从数据库加载；仅点击「同步订单」时拉取 API
                self._load_order_mgmt_from_db()
            elif idx == 7:
                # 已买商品：默认从数据库加载；仅点击「同步」时拉取 API
                self._load_bought_mgmt_from_db()
            elif idx == 8 and hasattr(self, "collected_analytics_table"):
                _bind_collected_mgmt_to_current_im_tab(self)
                _refresh_table(self, "collected_analytics")
            elif idx == 9:
                from ui_tab_settings import _refresh_shops_table
                _refresh_shops_table(self)
            elif idx == 10:
                # AI客服管理：进入页面时刷新分类树并加载整体提示词
                if getattr(self, "_refresh_ai_customer_tree", None) and callable(self._refresh_ai_customer_tree):
                    try:
                        self._refresh_ai_customer_tree()
                    except Exception:
                        pass
                if getattr(self, "_load_ai_kb_global_on_show", None) and callable(self._load_ai_kb_global_on_show):
                    try:
                        self._load_ai_kb_global_on_show()
                    except Exception:
                        pass
        self.main_stack.currentChanged.connect(_on_main_stack_changed)
        # 切换账号时：若当前页已是本店商品管理、订单管理或数据分析，则刷新为当前账号数据；同时更新店铺标签可见性；更新侧栏「功能区」「浏览器采」仅超管可见
        def _on_current_user_changed():
            try:
                self._update_sidebar_admin_only_visibility()
            except Exception:
                pass
            try:
                from ui_tab_im import _update_im_tab_visibility
                _update_im_tab_visibility(self)
            except Exception:
                pass
            idx = self.main_stack.currentIndex()
            if idx == 5 and hasattr(self, "collected_mgmt_table"):
                _bind_collected_mgmt_to_current_im_tab(self)
                _refresh_table(self)
            elif idx == 6:
                self._load_order_mgmt_from_db()
            elif idx == 7:
                self._load_bought_mgmt_from_db()
            elif idx == 8 and hasattr(self, "collected_analytics_table"):
                _bind_collected_mgmt_to_current_im_tab(self)
                _refresh_table(self, "collected_analytics")
        self.current_user_changed.connect(_on_current_user_changed)

        right_widget = QWidget()
        right_layout = QVBoxLayout(right_widget)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.addWidget(im_tab_bar_container)
        right_layout.addWidget(self.main_stack, 1)

        root_layout.addWidget(self._app_sidebar)
        root_layout.addWidget(right_widget, 1)

        self._update_sidebar_user_display()
        self._update_sidebar_admin_only_visibility()

        # 推送任务只用终端/弹窗 Cookie，不再从浏览器定时同步，故不创建 cookie 周期定时器

    def closeEvent(self, event: QCloseEvent):
        """关闭窗口前等待采集任务刷新子线程结束，并保存当前店铺标签数量供下次启动恢复。"""
        # 先停掉 1688 发布测试的定时器，避免关闭过程中仍在轮询队列
        t = getattr(self, "_1688_publish_timer", None)
        if t is not None:
            try:
                t.stop()
            except Exception:
                pass
        thread = getattr(self, "_collect_task_refresh_thread", None)
        if thread is not None and thread.isRunning():
            thread.quit()
            # 只等 500ms，避免点击关闭时主线程长时间阻塞导致界面卡住
            if not thread.wait(500):
                pass  # 超时也继续关闭，避免卡死
        # 保存当前店铺标签数（含 0），否则只关程序不点×时下次启动仍按旧数量恢复
        try:
            from ui_tab_im import _save_im_tab_count
            n = len(getattr(self, "_im_users", None) or [])
            _save_im_tab_count(self, n)
        except Exception:
            pass
        event.accept()

    def _log(self, msg):
        from datetime import datetime
        line = f"[{datetime.now().strftime('%H:%M:%S')}] {msg}"
        if hasattr(self, "log_text") and self.log_text is not None:
            self.log_text.append(line)
            c = self.log_text.textCursor()
            c.movePosition(QTextCursor.MoveOperation.End)
            self.log_text.setTextCursor(c)
            self.log_text.ensureCursorVisible()
        print(line)

    def _on_server_push(self, data, send_ack=None):
        """主线程：收到服务端长连推送时调用。data 为 {"event": str, "payload": dict, "ts": float}；send_ack(msg) 可发回执。"""
        try:
            if not isinstance(data, dict):
                return
            event = data.get("event") or ""
            if event == "config_update":
                pass
            elif event == "sync_orders":
                payload = data.get("payload") or {}
                shop_uid = (payload.get("shop_uid") or "").strip()
                request_id = (payload.get("request_id") or "").strip()

                def _ack(status, sid="", message=None):
                    if callable(send_ack) and request_id:
                        msg = {"type": "ack", "event": "sync_orders", "request_id": request_id, "status": status, "shop_uid": sid or shop_uid}
                        if message is not None:
                            msg["message"] = message
                        send_ack(msg)

                msg_recv = "【同步】本地收到命令 shop_uid=%s" % (shop_uid or "(空)")
                print(msg_recv, flush=True)
                if getattr(self, "order_mgmt_log", None):
                    self.order_mgmt_log.append(msg_recv)
                if not shop_uid:
                    _ack("error", message="缺少 shop_uid")
                    return
                users = getattr(self, "_im_users", None) or []
                idx = None
                shop_uid_norm = str(shop_uid).strip()
                for i, u in enumerate(users):
                    # 与多账号「是否在线」一致：unb 可能来自 cookie_dict 或 page_unb（页面解析出的己方 uid）
                    unb_c = str((u.get("cookie_dict") or {}).get("unb") or "").strip()
                    unb_p = str(u.get("page_unb") or "").strip()
                    if unb_c == shop_uid_norm or unb_p == shop_uid_norm:
                        idx = i
                        break
                if idx is None:
                    # 可能当前 tab 的 cookie_dict 尚未写入 _im_users，先刷新 cookie 再重试一次匹配，匹配到再执行拉单。
                    # 注意：_get_web_cookie_then 内部会按「发起时的 tab 下标」写回 _im_users[该下标]，此处不再用 _current_im_index 写回，避免串店。
                    def _after_cookie_retry():
                        users2 = getattr(self, "_im_users", None) or []
                        idx2 = None
                        for i, u in enumerate(users2):
                            unb_c = str((u.get("cookie_dict") or {}).get("unb") or "").strip()
                            unb_p = str(u.get("page_unb") or "").strip()
                            if unb_c == shop_uid_norm or unb_p == shop_uid_norm:
                                idx2 = i
                                break
                        if idx2 is not None:
                            _ack("received")
                            _ack("received", message="正在拉取第 1 页…")
                            setattr(self, "_order_mgmt_ack_send", send_ack)
                            setattr(self, "_order_mgmt_ack_request_id", request_id)
                            setattr(self, "_order_mgmt_ack_shop_uid", shop_uid)
                            setattr(self, "_current_im_index", idx2)
                            # 同步标签栏与内容栈，避免 uid 与显示内容错位（按 uid 切到对应标签）
                            _bar = getattr(self, "_im_tab_bar", None)
                            if _bar is not None and 0 <= idx2 < _bar.count() - 1:
                                _bar.setCurrentIndex(idx2)
                            setattr(self, "order_mgmt_sync_mode", True)
                            setattr(self, "order_mgmt_sync_buffer", [])
                            if getattr(self, "order_mgmt_log", None):
                                self.order_mgmt_log.append("本地收到命令，去拉取对应店铺订单 API：shop_uid=%s" % shop_uid)
                            webview2 = self._webview_at_index(idx2)
                            if not webview2 or not webview2.page():
                                print("[同步] 重试时无法获取店铺 idx=%s 的 webview 或 page" % idx2, flush=True)
                                _ack("error", message="无法获取该店铺页面，请确保 IM 标签已打开")
                                return
                            def _on_retry_cookie_ready(cookie_dict):
                                if not (cookie_dict.get("_m_h5_tk") or "").strip():
                                    msg = "该店铺 Cookie 缺少 _m_h5_tk，请先在该标签页登录"
                                    if not cookie_dict:
                                        msg = "该店铺页面未返回 Cookie（未登录或取 Cookie 超时）"
                                    _ack("error", message=msg)
                                    return
                                setattr(self, "order_mgmt_sync_cookie_dict", cookie_dict)
                                setattr(self, "order_mgmt_sync_webview", webview2)
                                users2 = getattr(self, "_im_users", None) or []
                                if 0 <= idx2 < len(users2):
                                    users2[idx2]["cookie_dict"] = dict(cookie_dict)
                                if getattr(self, "order_mgmt_log", None):
                                    self.order_mgmt_log.append(f"正在拉取当前用户我卖出 第 1 页（店铺 unb=%s，页面内 fetch）" % (cookie_dict.get("unb") or ""))
                                self._fetch_sell_order_for_order_mgmt(1)
                            self._get_cookie_dict_from_webview(webview2, _on_retry_cookie_ready)
                            return
                        msg_nologin = "本机未登录该店铺，请在本机 IM 中登录该店铺后再同步。"
                        print("同步订单：%s" % msg_nologin, flush=True)
                        if getattr(self, "order_mgmt_log", None):
                            self.order_mgmt_log.append("同步订单：%s（unb=%s）" % (msg_nologin, shop_uid))
                        _ack("error", message=msg_nologin)
                    QTimer.singleShot(0, lambda: self._get_web_cookie_then(_after_cookie_retry))
                    return
                _ack("received")
                setattr(self, "_order_mgmt_ack_send", send_ack)
                setattr(self, "_order_mgmt_ack_request_id", request_id)
                setattr(self, "_order_mgmt_ack_shop_uid", shop_uid)
                setattr(self, "_current_im_index", idx)
                # 同步标签栏与内容栈，避免 uid 与显示内容错位（按 uid 切到对应标签）
                _bar = getattr(self, "_im_tab_bar", None)
                if _bar is not None and 0 <= idx < _bar.count() - 1:
                    _bar.setCurrentIndex(idx)
                _ack("received", message="正在拉取第 1 页…")
                setattr(self, "order_mgmt_sync_mode", True)
                setattr(self, "order_mgmt_sync_buffer", [])
                msg_start = "【同步】开始拉取订单 shop_uid=%s" % shop_uid
                print(msg_start, flush=True)
                if getattr(self, "order_mgmt_log", None):
                    self.order_mgmt_log.append("本地收到命令，去拉取对应店铺订单 API：shop_uid=%s" % shop_uid)
                # 按 uid 取该 tab 的 cookie，再用该 webview 页面内 fetch 拉单（与功能区我卖出一致）
                webview = self._webview_at_index(idx)
                if not webview or not webview.page():
                    print("[同步] 无法获取店铺 idx=%s 的 webview 或 page" % idx, flush=True)
                    _ack("error", message="无法获取该店铺页面，请确保 IM 标签已打开")
                    return
                print("[同步] 使用店铺 idx=%s 的 webview 取 Cookie，随后页面内 fetch 拉单" % idx, flush=True)
                def _on_cookie_ready(cookie_dict):
                    print("[同步] 取 Cookie 回调 键数=%s _m_h5_tk=%s" % (len(cookie_dict), "有" if (cookie_dict.get("_m_h5_tk") or "").strip() else "无"), flush=True)
                    if not (cookie_dict.get("_m_h5_tk") or "").strip():
                        msg = "该店铺 Cookie 缺少 _m_h5_tk，请先在该标签页登录"
                        if not cookie_dict:
                            msg = "该店铺页面未返回 Cookie（未登录或取 Cookie 超时）"
                        print("[同步] %s" % msg, flush=True)
                        _ack("error", message=msg)
                        return
                    setattr(self, "order_mgmt_sync_cookie_dict", cookie_dict)
                    setattr(self, "order_mgmt_sync_webview", webview)
                    users = getattr(self, "_im_users", None) or []
                    if 0 <= idx < len(users):
                        users[idx]["cookie_dict"] = dict(cookie_dict)
                    if getattr(self, "order_mgmt_log", None):
                        self.order_mgmt_log.append(f"正在拉取当前用户我卖出 第 1 页（店铺 unb=%s，页面内 fetch 带完整 Cookie）" % (cookie_dict.get("unb") or ""))
                    print("[同步] 开始页面内 fetch 第 1 页", flush=True)
                    self._fetch_sell_order_for_order_mgmt(1)
                self._get_cookie_dict_from_webview(webview, _on_cookie_ready)
        except Exception as e:
            print("_on_server_push 异常: %s" % e, flush=True)
            import traceback
            traceback.print_exc()

    def _on_show_token_fail_manual_cookie_dialog(self):
        """主线程槽：Token 获取失败时弹出手动输入 Cookie 对话框；弹窗期间暂停自动同步，等待用户操作。"""
        if getattr(self, "_waiting_manual_cookie", False):
            return
        self._waiting_manual_cookie = True
        try:
            _show_token_fail_manual_cookie_dialog(self)
        finally:
            self._waiting_manual_cookie = False

    def _on_collect_log(self, msg: str):
        """采集工作线程发来的日志，在主线程更新 collect_result，并保持滚动条在最新"""
        if getattr(self, "collect_result", None):
            te = self.collect_result
            te.append(msg)
            c = te.textCursor()
            c.movePosition(QTextCursor.MoveOperation.End)
            te.setTextCursor(c)
            te.ensureCursorVisible()
        self._log(msg)

    def _on_collect_finished(self, result: dict):
        """采集完成后在主线程刷新待发布列表（不弹窗，日志中已有完成信息）"""
        if result.get("ok"):
            try:
                from ui_tab_collected_mgmt import _refresh_table
                _refresh_table(self)
            except Exception:
                pass
        else:
            err = result.get("error", "未知错误")
            QMessageBox.warning(self, "错误", str(err))

    def _on_browser_collect_log(self, msg: str):
        """浏览器采集工作线程发来的日志，并保持滚动条在最新"""
        if getattr(self, "browser_collect_result", None):
            te = self.browser_collect_result
            te.append(msg)
            c = te.textCursor()
            c.movePosition(QTextCursor.MoveOperation.End)
            te.setTextCursor(c)
            te.ensureCursorVisible()
        self._log(msg)

    def _on_browser_collect_finished(self, result: dict):
        """浏览器采集完成后在主线程刷新待发布列表（不弹窗，日志中已有完成信息）"""
        if result.get("ok"):
            try:
                from ui_tab_collected_mgmt import _refresh_table
                _refresh_table(self)
            except Exception:
                pass
        else:
            err = result.get("error", "未知错误")
            QMessageBox.warning(self, "错误", str(err))

    def _on_rewrite_log(self, msg: str):
        """AI 改文案工作线程发来的日志，在主线程写入本店商品管理日志。单独包下延后执行避免在槽内 I/O 卡死。"""
        QTimer.singleShot(0, lambda _m=msg: self._run_rewrite_log(_m))

    def _run_rewrite_log(self, msg: str):
        if getattr(self, "collected_mgmt_log", None):
            te = self.collected_mgmt_log
            te.append(msg)
            c = te.textCursor()
            c.movePosition(QTextCursor.MoveOperation.End)
            te.setTextCursor(c)
            te.ensureCursorVisible()
        self._log(msg)

    def _on_rewrite_result(self, i: int, res):
        """AI 改文案单条结果在主线程回调（写 results、尝试继续发布）。单独包下在槽内直接执行 try_continue_publish/_publish_next 易卡死，延后到下一事件循环执行。"""
        cb = getattr(self, "_rewrite_result_callback", None)
        if cb:
            # 用 QTimer.singleShot(0, ...) 延后执行，避免在跨线程 signal 槽调用栈里做 I/O/发布导致单独包卡死
            QTimer.singleShot(0, lambda _i=i, _res=res: self._run_rewrite_result_cb(cb, _i, _res))

    def _run_rewrite_result_cb(self, cb, i: int, res):
        try:
            cb(i, res)
        except Exception as e:
            if getattr(self, "rewrite_log_signal", None):
                self.rewrite_log_signal.emit(f"【AI改文案】回调异常: {e}")

    def _on_rewrite_task_started(self, i: int):
        """某条 AI 改写在后台线程真正开始时：i 为 selected_for_ai 内局部下标，映射为全局下标后记录开始时间"""
        need_ai = getattr(self, "_publish_need_ai_indices", None)
        idx = need_ai[i] if need_ai and i < len(need_ai) else i
        d = getattr(self, "_publish_index_wait_start", None)
        if d is not None:
            d[idx] = time.time()

    def _on_rewrite_backend_error(self):
        """AI 改文案后台异常时在主线程执行（用原文发布）。单独包下延后执行避免槽内卡死。"""
        cb = getattr(self, "_rewrite_backend_error_callback", None)
        if cb:
            QTimer.singleShot(0, lambda: self._run_rewrite_backend_error_cb(cb))

    def _run_rewrite_backend_error_cb(self, cb):
        try:
            cb()
        except Exception:
            pass

    def _on_cookie_added(self, cookie):
        """Cookie 添加时收集（含 HttpOnly，loadAllCookies 可触发既有 Cookie）"""
        try:
            # 仅收集 goofish/taobao 相关域名（token API 需用）
            domain = ""
            try:
                d = cookie.domain()
                domain = d.data().decode('utf-8', errors='ignore') if hasattr(d, 'data') and d else ""
            except Exception:
                pass
            # 有 domain 时过滤；无 domain（host-only）则收
            if domain and 'goofish' not in domain.lower() and 'taobao' not in domain.lower() and 'alicdn' not in domain.lower():
                return
            name_ba = cookie.name()
            value_ba = cookie.value()
            name = name_ba.data().decode('utf-8', errors='ignore') if name_ba else ""
            value = value_ba.data().decode('utf-8', errors='ignore') if value_ba else ""
            if name:
                self.cookie_dict[name] = value
                # 仅用于本窗口内 我卖出/搜索/发货/获取 Cookie 按钮，不用于推送任务
        except Exception:
            pass

    def _maybe_sync_cookie_to_xianyu(self, quiet=False):
        """推送任务只用终端/弹窗输入的 Cookie，不再从浏览器同步。保留空方法供挤爆等回调调用。"""
        return

    def _sync_browser_cookie_to_xianyu(self, quiet=False):
        """推送任务只用终端/弹窗输入的 Cookie，不再把浏览器 Cookie 同步到 XianyuLive。保留空方法供调用。"""
        return

    def _get_cookie(self):
        from cookie_flow import get_cookie as _get_cookie_impl
        _get_cookie_impl(self)

    def _refresh_cookie(self):
        from cookie_flow import refresh_cookie as _refresh_cookie_impl
        return _refresh_cookie_impl(self)

    def _parse_document_cookie(self, doc_cookie: str):
        from cookie_flow import parse_document_cookie as _parse_impl
        _parse_impl(self, doc_cookie)

    def _check_im_logged_in_then(self, callback):
        from cookie_flow import check_im_logged_in_then as _check_impl
        _check_impl(self, callback)

    def _get_cookie_store_then(self, callback, quiet=False):
        from cookie_flow import get_cookie_store_then as _get_store_impl
        _get_store_impl(self, callback, quiet)

    def _after_cookie_store_loaded(self, callback, quiet):
        from cookie_flow import after_cookie_store_loaded as _after_impl
        _after_impl(self, callback, quiet)

    def _get_web_cookie_then(self, callback):
        from cookie_flow import get_web_cookie_then as _get_web_impl
        _get_web_impl(self, callback)

    def _need_cookie(self):
        from cookie_flow import need_cookie as _need_cookie_impl
        return _need_cookie_impl(self)

    def _webview_at_index(self, idx: int):
        """根据 IM 标签下标返回该 tab 的 webview。IM 多账号时 webview 在 _im_users[i][\"view\"]，与 _im_tab_bar 顺序一致。"""
        users = getattr(self, "_im_users", None) or []
        if idx < 0 or idx >= len(users):
            return None
        return users[idx].get("view")

    def _get_cookie_dict_from_webview(self, webview, callback):
        """从指定 webview 的页面取 document.cookie，解析为 dict 后调用 callback(cookie_dict)。无页面或失败则 callback({})。"""
        done = [False]
        def on_result(js_result):
            if done[0]:
                return
            done[0] = True
            doc = (js_result or "") if isinstance(js_result, str) else ""
            print("[同步] document.cookie 回调 长度=%s" % len(doc), flush=True)
            d = {}
            try:
                for part in doc.split(";"):
                    part = part.strip()
                    if "=" in part:
                        k, v = part.split("=", 1)
                        k, v = k.strip(), v.strip()
                        if k:
                            d[k] = v
            except Exception:
                pass
            callback(d)
        if not webview or not webview.page():
            print("[同步] 取 Cookie 失败: 无 webview 或 page", flush=True)
            callback({})
            return
        try:
            print("[同步] 执行 document.cookie 读取…", flush=True)
            webview.page().runJavaScript("document.cookie", on_result)
            # 若 5 秒内未回调则强制 callback({})，避免一直无下文
            def _timeout():
                if not done[0]:
                    done[0] = True
                    print("[同步] 取 Cookie 超时(5s)，将报错提示", flush=True)
                    callback({})
            QTimer.singleShot(5000, _timeout)
        except Exception as e:
            print("[同步] 取 Cookie 异常: %s" % e, flush=True)
            on_result("")

    def _get_current_user_cookie_dict(self):
        """多用户：返回当前选中 IM 用户对应的 cookie_dict（用于按店铺 uid 拉取该用户的订单）。与本店商品管理 _resolve_my_shop_id 一致。"""
        users = getattr(self, "_im_users", None) or []
        if users:
            idx = getattr(self, "_current_im_index", None)
            if idx is None:
                idx = 0
            if 0 <= idx < len(users):
                ck = users[idx].get("cookie_dict")
                if ck:
                    return ck
        return getattr(self, "cookie_dict", None) or {}

    def _get_order_mgmt_user_key(self):
        """订单管理按用户分桶的 key，用于读写 sell_orders 表。当前为 cookie unb。"""
        d = self._get_current_user_cookie_dict() or {}
        return (d.get("unb") or "").strip()

    def do_update_deliver_address_then(self, on_done, receiver_name: str = None, receiver_phone: str = None, receiver_address: str = None):
        """先修改闲鱼收货地址。在 IM 页面内用 fetch 发请求（与拉取订单一致），带完整会话，不弹窗。"""
        def _log_step(msg):
            print("[修改地址] %s" % msg, flush=True)
            log = getattr(self, "order_mgmt_log", None)
            if log:
                log.append("[修改地址] %s" % msg)

        addr = getattr(self, "procurement_default_address", None) or {}
        name = (receiver_name or addr.get("receiverName") or "").strip()
        phone = (receiver_phone or addr.get("receiverPhone") or "").strip()
        full_addr = (receiver_address or addr.get("receiverAddress") or "").strip()
        if not name and not phone and not full_addr:
            _log_step("第一步 未提取到收货地址（本单无收货人/电话/地址）。")
            if callable(on_done):
                on_done(False, "无收货信息，请先设置闲鱼收货地址或传入地址。")
            return
        _log_step("第一步 已提取收货地址: 收货人=%s 电话=%s 地址=%s" % (name or "—", phone or "—", (full_addr or "—")[:50] + ("..." if len(full_addr or "") > 50 else "")))
        v = self._current_webview()
        if not v or not v.page():
            _log_step("第二步 取消: 无可用页面。")
            if callable(on_done):
                on_done(False, "无可用页面，请保持在 IM 聊天页。")
            return

        def _run_in_page(cookie_dict):
            if not (cookie_dict or {}).get("_m_h5_tk"):
                _log_step("第二步 取消: Cookie 缺少 _m_h5_tk。")
                if callable(on_done):
                    on_done(False, "Cookie 缺少 _m_h5_tk，请先在 IM 页登录并点「获取 Cookie」。")
                return
            list_url = build_address_list_request(cookie_dict)
            if not list_url:
                if callable(on_done):
                    on_done(False, "构建地址列表 URL 失败。")
                return
            _log_step("第二步 在 IM 页面内请求地址列表…")
            poll_ms = 400
            max_attempts = 50
            list_url_esc = json.dumps(list_url)
            script_list = (
                "window.__xianyuAddrListResult = null;"
                "fetch(" + list_url_esc + ", { method: 'GET', credentials: 'include' })"
                ".then(function(r){ return r.text(); })"
                ".then(function(t){ window.__xianyuAddrListResult = t || ''; })"
                ".catch(function(){ window.__xianyuAddrListResult = '__ERROR__'; });"
            )
            v.page().runJavaScript(script_list, lambda _: None)

            def poll_list(attempt=0):
                if attempt >= max_attempts:
                    if callable(on_done):
                        on_done(False, "获取地址列表超时。")
                    return
                def on_list_val(val):
                    if val is None or (isinstance(val, str) and val == ""):
                        QTimer.singleShot(poll_ms, lambda: poll_list(attempt + 1))
                        return
                    if val == "__ERROR__":
                        if callable(on_done):
                            on_done(False, "获取地址列表网络错误。")
                        return
                    info = parse_address_list_response(val)
                    deliver_id = (info.get("deliverId") or "").strip()
                    if not deliver_id:
                        err = "未获取到收货地址列表或列表为空"
                        if "SESSION_EXPIRED" in (val or "") or "Session过期" in (val or ""):
                            err = "Session 过期，请刷新 IM 页或重新登录后再试。"
                        _log_step("解析地址列表失败: %s" % err)
                        if callable(on_done):
                            on_done(False, err)
                        return
                    _log_step("第三步 在 IM 页面内发修改地址请求…")
                    update_url = build_update_deliver_address_request_v2(
                        cookie_dict, name, phone, full_addr,
                        deliver_id=deliver_id,
                        division_code=info.get("divisionCode") or "330702002",
                        town_division_code=info.get("townDivisionCode") or "330702002",
                    )
                    if not update_url:
                        if callable(on_done):
                            on_done(False, "构建修改地址 URL 失败。")
                        return
                    update_url_esc = json.dumps(update_url)
                    script_up = (
                        "window.__xianyuUpdateAddrResult = null;"
                        "fetch(" + update_url_esc + ", { method: 'GET', credentials: 'include' })"
                        ".then(function(r){ return r.text(); })"
                        ".then(function(t){ window.__xianyuUpdateAddrResult = t || ''; })"
                        ".catch(function(){ window.__xianyuUpdateAddrResult = '__ERROR__'; });"
                    )
                    v.page().runJavaScript(script_up, lambda _: None)

                    def poll_update(attempt2=0):
                        if attempt2 >= max_attempts:
                            if callable(on_done):
                                on_done(False, "修改地址请求超时。")
                            return
                        def on_up_val(val):
                            if val is None or (isinstance(val, str) and val == ""):
                                QTimer.singleShot(poll_ms, lambda: poll_update(attempt2 + 1))
                                return
                            if val == "__ERROR__":
                                if callable(on_done):
                                    on_done(False, "修改地址网络错误。")
                                return
                            result = parse_update_deliver_address_response(val)
                            ok = result.get("success")
                            err = result.get("error") or ""
                            if not ok and result.get("code") == "592" and result.get("improved_region"):
                                _log_step("收到 592，在 IM 页面内用推荐区划重发…")
                                url2 = build_update_deliver_address_request_v2(
                                    cookie_dict, name, phone, full_addr,
                                    deliver_id=deliver_id,
                                    improved_region=result["improved_region"],
                                    force_direct_save=True,
                                )
                                if url2 and v and v.page():
                                    url2_esc = json.dumps(url2)
                                    script2 = (
                                        "window.__xianyuUpdateAddrResult = null;"
                                        "fetch(" + url2_esc + ", { method: 'GET', credentials: 'include' })"
                                        ".then(function(r){ return r.text(); })"
                                        ".then(function(t){ window.__xianyuUpdateAddrResult = t || ''; })"
                                        ".catch(function(){ window.__xianyuUpdateAddrResult = '__ERROR__'; });"
                                    )
                                    v.page().runJavaScript(script2, lambda _: None)
                                    def poll_retry(a=0):
                                        if a >= max_attempts:
                                            if callable(on_done):
                                                on_done(False, "修改地址（重试）超时。")
                                            return
                                        def on_retry(v2):
                                            if v2 is None or (isinstance(v2, str) and v2 == ""):
                                                QTimer.singleShot(poll_ms, lambda: poll_retry(a + 1))
                                                return
                                            if v2 == "__ERROR__":
                                                if callable(on_done):
                                                    on_done(False, "网络错误。")
                                                return
                                            r2 = parse_update_deliver_address_response(v2)
                                            if r2.get("success"):
                                                _log_step("修改地址成功（已按推荐区划保存）。")
                                            else:
                                                _log_step("修改地址失败: %s" % (r2.get("error") or "未知"))
                                            if callable(on_done):
                                                on_done(r2.get("success"), r2.get("error") or "")
                                        if v and v.page():
                                            v.page().runJavaScript("window.__xianyuUpdateAddrResult", on_retry)
                                    QTimer.singleShot(poll_ms, lambda: poll_retry(0))
                                else:
                                    if callable(on_done):
                                        on_done(False, err or "构建重试 URL 失败。")
                                return
                            if ok:
                                _log_step("修改地址成功。")
                            else:
                                _log_step("修改地址失败: %s" % (err or "未知"))
                            if callable(on_done):
                                on_done(ok, err)
                        if v and v.page():
                            v.page().runJavaScript("window.__xianyuUpdateAddrResult", on_up_val)
                    QTimer.singleShot(poll_ms, lambda: poll_update(0))
                if v and v.page():
                    v.page().runJavaScript("window.__xianyuAddrListResult", on_list_val)
            QTimer.singleShot(poll_ms, lambda: poll_list(0))

        cookie_dict = self._get_current_user_cookie_dict()
        if (cookie_dict or {}).get("_m_h5_tk"):
            _run_in_page(cookie_dict)
            return
        _log_step("第二步 正在从 IM 页面获取 Cookie…")
        def _on_cookie(c):
            base = dict(cookie_dict or {})
            if c:
                base.update(c)
            _run_in_page(base)
        self._get_cookie_dict_from_webview(v, _on_cookie)

    def do_create_order_then(self, on_done, order: dict):
        """根据上家 id 直接购买下单。在 IM 页面内先取地址列表得 deliverId，再 POST 创建订单。order 需含 source_item_id、amount。"""
        def _log_step(msg):
            print("[直接下单] %s" % msg, flush=True)
            log = getattr(self, "order_mgmt_log", None)
            if log:
                log.append("[直接下单] %s" % msg)

        item_id = str(order.get("source_item_id") or order.get("sourceItemId") or "").strip()
        if item_id == "-":
            item_id = ""
        if not item_id:
            _log_step("失败: 本单无上家商品 id。")
            if callable(on_done):
                on_done(False, "本单无上家商品 id", None)
            return
        v = self._current_webview()
        if not v or not v.page():
            _log_step("取消: 无可用页面。")
            if callable(on_done):
                on_done(False, "无可用页面，请保持在 IM 聊天页。", None)
            return

        def _run_in_page(cookie_dict):
            if not (cookie_dict or {}).get("_m_h5_tk"):
                _log_step("取消: Cookie 缺少 _m_h5_tk。")
                if callable(on_done):
                    on_done(False, "Cookie 缺少 _m_h5_tk，请先在 IM 页登录并点「获取 Cookie」。", None)
                return
            list_url = build_address_list_request(cookie_dict)
            if not list_url:
                if callable(on_done):
                    on_done(False, "构建地址列表 URL 失败。", None)
                return
            _log_step("正在获取收货地址…")
            poll_ms = 400
            max_attempts = 50
            list_url_esc = json.dumps(list_url)
            script_list = (
                "window.__xianyuAddrListResult = null;"
                "fetch(" + list_url_esc + ", { method: 'GET', credentials: 'include' })"
                ".then(function(r){ return r.text(); })"
                ".then(function(t){ window.__xianyuAddrListResult = t || ''; })"
                ".catch(function(){ window.__xianyuAddrListResult = '__ERROR__'; });"
            )
            v.page().runJavaScript(script_list, lambda _: None)

            def poll_list(attempt=0):
                if attempt >= max_attempts:
                    if callable(on_done):
                        on_done(False, "获取地址列表超时。", None)
                    return
                def on_list_val(val):
                    if val is None or (isinstance(val, str) and val == ""):
                        QTimer.singleShot(poll_ms, lambda: poll_list(attempt + 1))
                        return
                    if val == "__ERROR__":
                        if callable(on_done):
                            on_done(False, "获取地址列表网络错误。", None)
                        return
                    info = parse_address_list_response(val)
                    deliver_id = (info.get("deliverId") or "").strip()
                    if not deliver_id:
                        err = "未获取到收货地址或列表为空"
                        if "SESSION_EXPIRED" in (val or "") or "Session过期" in (val or ""):
                            err = "Session 过期，请刷新 IM 页或重新登录后再试。"
                        _log_step("失败: %s" % err)
                        if callable(on_done):
                            on_done(False, err, None)
                        return
                    # 写死价格 148 用于调试时可改为 True；正常走 order.render 再 create
                    HARDCODE_ORDER_148 = False
                    def _do_submit_order(webview, ck, iid, did, unit_price, post_fee, mean_item, mean_sku):
                        create_url, body_str = build_create_order_request(
                            ck, item_id=iid, price=unit_price, deliver_id=did, quantity=1,
                            post_fee=post_fee, mean_time_item_id=mean_item, mean_time_sku_id=mean_sku
                        )
                        if not create_url or not body_str:
                            if callable(on_done):
                                on_done(False, "构建下单请求失败。", None)
                            return
                        create_url_esc = json.dumps(create_url)
                        body_esc = json.dumps(body_str)
                        script_post = (
                            "window.__xianyuCreateOrderResult = null;"
                            "fetch(" + create_url_esc + ", { method: 'POST', credentials: 'include', "
                            "headers: { 'Content-Type': 'application/x-www-form-urlencoded' }, "
                            "body: " + body_esc + " })"
                            ".then(function(r){ return r.text(); })"
                            ".then(function(t){ window.__xianyuCreateOrderResult = t || ''; })"
                            ".catch(function(){ window.__xianyuCreateOrderResult = '__ERROR__'; });"
                        )
                        webview.page().runJavaScript(script_post, lambda _: None)

                        def poll_create(attempt2=0):
                            if attempt2 >= max_attempts:
                                if callable(on_done):
                                    on_done(False, "提交订单超时。", None)
                                return
                            def on_create_val(cv):
                                if cv is None or (isinstance(cv, str) and cv == ""):
                                    QTimer.singleShot(poll_ms, lambda: poll_create(attempt2 + 1))
                                    return
                                if cv == "__ERROR__":
                                    if callable(on_done):
                                        on_done(False, "提交订单网络错误。", None)
                                    return
                                result = parse_create_order_response(cv)
                                ok = result.get("success")
                                err = result.get("error") or ""
                                order_id = result.get("orderId") or ""
                                if ok:
                                    _log_step("下单成功，订单号: %s" % (order_id or "—"))
                                else:
                                    _log_step("下单失败: %s" % err)
                                if callable(on_done):
                                    on_done(ok, err, order_id or None)
                            if webview and webview.page():
                                webview.page().runJavaScript("window.__xianyuCreateOrderResult", on_create_val)
                            QTimer.singleShot(poll_ms, lambda: poll_create(0))

                    def _do_submit_order_post(webview, create_url, body_str):
                        if not create_url or not body_str:
                            if callable(on_done):
                                on_done(False, "构建下单请求失败。", None)
                            return
                        create_url_esc = json.dumps(create_url)
                        body_esc = json.dumps(body_str)
                        script_post = (
                            "window.__xianyuCreateOrderResult = null;"
                            "fetch(" + create_url_esc + ", { method: 'POST', credentials: 'include', "
                            "headers: { 'Content-Type': 'application/x-www-form-urlencoded' }, "
                            "body: " + body_esc + " })"
                            ".then(function(r){ return r.text(); })"
                            ".then(function(t){ window.__xianyuCreateOrderResult = t || ''; })"
                            ".catch(function(){ window.__xianyuCreateOrderResult = '__ERROR__'; });"
                        )
                        webview.page().runJavaScript(script_post, lambda _: None)

                        def poll_c(attempt2=0):
                            if attempt2 >= max_attempts:
                                if callable(on_done):
                                    on_done(False, "提交订单超时。", None)
                                return
                            def on_cv(cv):
                                if cv is None or (isinstance(cv, str) and cv == ""):
                                    QTimer.singleShot(poll_ms, lambda: poll_c(attempt2 + 1))
                                    return
                                if cv == "__ERROR__":
                                    if callable(on_done):
                                        on_done(False, "提交订单网络错误。", None)
                                    return
                                result = parse_create_order_response(cv)
                                ok = result.get("success")
                                err = result.get("error") or ""
                                order_id = result.get("orderId") or ""
                                if ok:
                                    _log_step("下单成功，订单号: %s" % (order_id or "—"))
                                else:
                                    _log_step("下单失败: %s" % err)
                                if callable(on_done):
                                    on_done(ok, err, order_id or None)
                            if webview and webview.page():
                                webview.page().runJavaScript("window.__xianyuCreateOrderResult", on_cv)
                        QTimer.singleShot(poll_ms, lambda: poll_c(0))

                    if HARDCODE_ORDER_148:
                        _log_step("使用写死价格 商品140 运费8 合计148，先拉商品详情取 meanTime 再下单…")
                        detail_url, detail_body = build_item_detail_request(cookie_dict, item_id)
                        if not detail_url or not detail_body:
                            if callable(on_done):
                                on_done(False, "构建商品详情请求失败。", None)
                            return
                        detail_url_esc = json.dumps(detail_url)
                        detail_body_esc = json.dumps(detail_body)
                        script_detail = (
                            "window.__xianyuItemDetailResult = null;"
                            "fetch(" + detail_url_esc + ", { method: 'POST', credentials: 'include', "
                            "headers: { 'Content-Type': 'application/x-www-form-urlencoded' }, "
                            "body: " + detail_body_esc + " })"
                            ".then(function(r){ return r.text(); })"
                            ".then(function(t){ window.__xianyuItemDetailResult = t || ''; })"
                            ".catch(function(){ window.__xianyuItemDetailResult = '__ERROR__'; });"
                        )
                        v.page().runJavaScript(script_detail, lambda _: None)

                        def poll_detail_hardcode(attempt_h=0):
                            if attempt_h >= max_attempts:
                                if callable(on_done):
                                    on_done(False, "获取商品详情超时。", None)
                                return
                            def on_detail_h(v2):
                                if v2 is None or (isinstance(v2, str) and v2 == ""):
                                    QTimer.singleShot(poll_ms, lambda: poll_detail_hardcode(attempt_h + 1))
                                    return
                                if v2 == "__ERROR__":
                                    if callable(on_done):
                                        on_done(False, "获取商品详情网络错误。", None)
                                    return
                                dr = parse_item_detail_response(v2)
                                mean_item = (dr.get("meanTimeItemId") or "").strip() or None
                                mean_sku = (dr.get("meanTimeSkuId") or "").strip() or None
                                if not mean_item:
                                    mean_item = None
                                if not mean_sku:
                                    mean_sku = None
                                _log_step("使用写死价格 商品140 运费8 合计148 提交…")
                                _do_submit_order(v, cookie_dict, item_id, deliver_id, "140", "8", mean_item, mean_sku)
                            if v and v.page():
                                v.page().runJavaScript("window.__xianyuItemDetailResult", on_detail_h)
                        QTimer.singleShot(poll_ms, lambda: poll_detail_hardcode(0))
                        return
                    # 先调 order.render 获取下单页参数（价格、meanTimeItemId、deliverId 等），再组单（与抓包流程一致）
                    render_url, render_body = build_order_render_request(cookie_dict, item_id)
                    if not render_url or not render_body:
                        if callable(on_done):
                            on_done(False, "构建下单页渲染请求失败。", None)
                        return
                    _log_step("正在获取下单页参数（order.render）…")
                    render_url_esc = json.dumps(render_url)
                    render_body_esc = json.dumps(render_body)
                    script_render = (
                        "window.__xianyuRenderResult = null;"
                        "fetch(" + render_url_esc + ", { method: 'POST', credentials: 'include', "
                        "headers: { 'Content-Type': 'application/x-www-form-urlencoded' }, "
                        "body: " + render_body_esc + " })"
                        ".then(function(r){ return r.text(); })"
                        ".then(function(t){ window.__xianyuRenderResult = t || ''; })"
                        ".catch(function(){ window.__xianyuRenderResult = '__ERROR__'; });"
                    )
                    v.page().runJavaScript(script_render, lambda _: None)

                    def poll_render(attempt_r=0):
                        if attempt_r >= max_attempts:
                            if callable(on_done):
                                on_done(False, "获取下单页参数超时。", None)
                            return
                        def on_render_val(val):
                            if val is None or (isinstance(val, str) and val == ""):
                                QTimer.singleShot(poll_ms, lambda: poll_render(attempt_r + 1))
                                return
                            if val == "__ERROR__":
                                if callable(on_done):
                                    on_done(False, "获取下单页参数网络错误。", None)
                                return
                            render_result = parse_order_render_response(val)
                            if not render_result.get("success"):
                                err = render_result.get("error") or "无法解析"
                                _log_step("失败: %s" % err)
                                if callable(on_done):
                                    on_done(False, err, None)
                                return
                            info_list = render_result.get("itemBuyInfo") or []
                            if not info_list:
                                if callable(on_done):
                                    on_done(False, "下单页无商品信息", None)
                                return
                            first_item = info_list[0] if isinstance(info_list[0], dict) else {}
                            create_url, body_str = build_create_order_request_from_render(
                                cookie_dict, first_item, deliver_id_override=deliver_id
                            )
                            _log_step("正在提交订单…")
                            _do_submit_order_post(v, create_url, body_str)
                        if v and v.page():
                            v.page().runJavaScript("window.__xianyuRenderResult", on_render_val)
                    QTimer.singleShot(poll_ms, lambda: poll_render(0))
                if v and v.page():
                    v.page().runJavaScript("window.__xianyuAddrListResult", on_list_val)
            QTimer.singleShot(poll_ms, lambda: poll_list(0))

        cookie_dict = self._get_current_user_cookie_dict()
        if (cookie_dict or {}).get("_m_h5_tk"):
            _run_in_page(cookie_dict)
            return
        _log_step("正在从 IM 页面获取 Cookie…")
        def _on_cookie(c):
            base = dict(cookie_dict or {})
            if c:
                base.update(c)
            _run_in_page(base)
        self._get_cookie_dict_from_webview(v, _on_cookie)

    def _on_order_mgmt_db_loaded(self, orders, user_key: str, error):
        """主线程：子线程查库完成后更新订单表格与按钮。"""
        from ui_tab_order_mgmt import _refill_order_mgmt_table
        log = getattr(self, "order_mgmt_log", None)
        if error is not None and log:
            log.append("从数据库加载订单失败: %s" % error)
            orders = []
        self.order_mgmt_orders_cache = orders or []
        counts = self._order_mgmt_status_counts(self.order_mgmt_orders_cache)
        for btn_attr, key in [
            ("order_mgmt_btn_all", "all"),
            ("order_mgmt_btn_pending_ship", "pending_ship"),
            ("order_mgmt_btn_pending_pay", "pending_pay"),
            ("order_mgmt_btn_shipped", "shipped"),
            ("order_mgmt_btn_refunding", "refunding"),
            ("order_mgmt_btn_success", "success"),
            ("order_mgmt_btn_closed", "closed"),
        ]:
            btn = getattr(self, btn_attr, None)
            if btn:
                n = counts.get(key, 0)
                labels = {"all": "全部", "pending_ship": "待发货", "pending_pay": "待付款", "shipped": "已发货", "refunding": "退款中", "success": "已成功", "closed": "已关闭"}
                btn.setText(f"{labels.get(key, key)}({n})")
        self.order_mgmt_has_next = False
        self.order_mgmt_page = 1
        if getattr(self, "order_mgmt_btn_prev", None):
            self.order_mgmt_btn_prev.setEnabled(False)
        if getattr(self, "order_mgmt_btn_next", None):
            self.order_mgmt_btn_next.setEnabled(False)
        if getattr(self, "order_mgmt_lbl_page", None):
            self.order_mgmt_lbl_page.setText("第 1 页（数据库）")
        _refill_order_mgmt_table(self)
        if log:
            n = len(self.order_mgmt_orders_cache)
            sig = (n, user_key or "")
            if getattr(self, "_order_mgmt_load_log_sig", None) != sig:
                self._order_mgmt_load_log_sig = sig
                log.append("卖出订单 已载入 %d 条" % n)

    def _on_im_persist_incoming_done(self, tab_index: int, customer_uid: str, user_id, nickname: str, sid, existing_avatar: str, avatar_url: str):
        """主线程：子线程落库完成后，若需拉头像则触发 schedule_im_avatar_fetch_signal。"""
        if not sid or (avatar_url or "").strip() or (existing_avatar or "").strip() or not (customer_uid or "").strip():
            return
        # 反查用户资料（头像/昵称）：先注释不占资源，聚合端再反查即可
        # if getattr(self, "schedule_im_avatar_fetch_signal", None):
        #     self.schedule_im_avatar_fetch_signal.emit(tab_index, customer_uid, user_id, nickname or "")

    def _load_order_mgmt_from_db(self, user_key_override: str = None):
        """从数据库加载卖出订单到表格（子线程查库，主线程更新 UI）。user_key_override 用于同步完成后强制加载刚写入的店铺。"""
        tbl = getattr(self, "order_mgmt_table", None)
        if not tbl:
            return
        user_key = (user_key_override or "").strip() or self._get_order_mgmt_user_key()

        def _worker():
            err = None
            orders = []
            try:
                db = getattr(self, "get_current_db", lambda: None)()
                if db and user_key and callable(getattr(db, "get_sell_orders", None)):
                    orders = db.get_sell_orders(user_key) or []
            except Exception as e:
                err = e
            if getattr(self, "order_mgmt_db_loaded", None):
                self.order_mgmt_db_loaded.emit(orders, user_key or "", err)

        threading.Thread(target=_worker, daemon=True).start()

    def _on_bought_mgmt_db_loaded(self, orders, user_key: str, error):
        """主线程：子线程查库完成后更新已买商品表格与按钮。"""
        from ui_tab_order_mgmt import _refill_bought_mgmt_table
        log = getattr(self, "bought_mgmt_log", None)
        if error is not None and log:
            log.append("从数据库加载已买订单失败: %s" % error)
            orders = []
        self.bought_mgmt_orders_cache = orders or []
        counts = self._order_mgmt_status_counts(self.bought_mgmt_orders_cache)
        for btn_attr, key in [
            ("bought_mgmt_btn_all", "all"),
            ("bought_mgmt_btn_pending_ship", "pending_ship"),
            ("bought_mgmt_btn_pending_pay", "pending_pay"),
            ("bought_mgmt_btn_shipped", "shipped"),
            ("bought_mgmt_btn_refunding", "refunding"),
            ("bought_mgmt_btn_success", "success"),
            ("bought_mgmt_btn_closed", "closed"),
        ]:
            btn = getattr(self, btn_attr, None)
            if btn:
                n = counts.get(key, 0)
                labels = {"all": "全部", "pending_ship": "待发货", "pending_pay": "待付款", "shipped": "已发货", "refunding": "退款中", "success": "已成功", "closed": "已关闭"}
                btn.setText(f"{labels.get(key, key)}({n})")
        if getattr(self, "bought_mgmt_btn_prev", None):
            self.bought_mgmt_btn_prev.setEnabled(False)
        if getattr(self, "bought_mgmt_btn_next", None):
            self.bought_mgmt_btn_next.setEnabled(False)
        if getattr(self, "bought_mgmt_lbl_page", None):
            self.bought_mgmt_lbl_page.setText("第 1 页（数据库）")
        _refill_bought_mgmt_table(self)
        if log:
            n = len(self.bought_mgmt_orders_cache)
            sig = (n, user_key or "")
            if getattr(self, "_bought_mgmt_load_log_sig", None) != sig:
                self._bought_mgmt_load_log_sig = sig
                log.append("已买订单 已载入 %d 条" % n)

    def _load_bought_mgmt_from_db(self, user_key_override: str = None):
        """从数据库加载已买订单到表格（子线程查库，主线程更新 UI）。"""
        tbl = getattr(self, "bought_mgmt_table", None)
        if not tbl:
            return
        user_key = (user_key_override or "").strip() or self._get_order_mgmt_user_key()

        def _worker():
            err = None
            orders = []
            try:
                db = getattr(self, "get_current_db", lambda: None)()
                if db and user_key and callable(getattr(db, "get_bought_orders", None)):
                    orders = db.get_bought_orders(user_key) or []
            except Exception as e:
                err = e
            if getattr(self, "bought_mgmt_db_loaded", None):
                self.bought_mgmt_db_loaded.emit(orders, user_key or "", err)

        threading.Thread(target=_worker, daemon=True).start()

    def _addr_is_complete(self, addr):
        """判断地址是否包含发布所需关键字段"""
        if not addr or not isinstance(addr, dict):
            return False
        return bool(addr.get("poiId") and addr.get("divisionId") and addr.get("gps"))

    def _search_address_via_browser(self, keyword: str, on_done=None):
        """
        驱动浏览器打开发布页 → JS 搜索地址。不阻塞主线程。
        完成时调用 on_done(itemAddrDTO 或 None)；未传 on_done 时仅写日志。
        """
        if not keyword or not keyword.strip():
            if callable(on_done):
                QTimer.singleShot(0, lambda: on_done(None))
            return None
        kw = keyword.strip()
        self._log(f"浏览器地址搜索 开始 keyword={kw}")
        v = self._current_webview()
        page = v.page() if v else None
        if not page:
            self._log("浏览器地址搜索 失败: 无页面")
            if callable(on_done):
                QTimer.singleShot(0, lambda: on_done(None))
            return None

        finished = [False]

        def _finish(addr):
            if finished[0]:
                return
            finished[0] = True
            try:
                timeout_guard.stop()
            except Exception:
                pass
            try:
                if v:
                    v.loadFinished.disconnect(wrapped_on_load)
            except Exception:
                pass
            if callable(on_done):
                on_done(addr)

        timeout_guard = QTimer(self)
        timeout_guard.setSingleShot(True)
        timeout_guard.timeout.connect(lambda: (self._log("浏览器地址搜索 超时（45s）"), _finish(None)))
        timeout_guard.start(45000)

        def on_load_finished(ok):
            if not ok:
                self._log("浏览器地址搜索 失败: 页面加载失败")
                _finish(None)
                return

            def on_js_done(val):
                addr = None
                try:
                    if isinstance(val, str) and val.startswith("{"):
                        data = json.loads(val)
                        if data.get("ok"):
                            addr = data.get("addr")
                            self._log(f"浏览器地址搜索 成功 poiName={data.get('addr',{}).get('poiName','')}")
                        else:
                            self._log(f"浏览器地址搜索 失败: {data.get('msg','未知')}")
                    else:
                        self._log(f"浏览器地址搜索 失败: 响应异常 {val}")
                except Exception as e:
                    self._log(f"浏览器地址搜索 异常: {e}")
                _finish(addr)

            def run_script():
                js = make_address_search_script(kw)
                page.runJavaScript(js, on_js_done)

            QTimer.singleShot(1500, run_script)

        def wrapped_on_load(ok):
            try:
                if v:
                    v.loadFinished.disconnect(wrapped_on_load)
            except Exception:
                pass
            on_load_finished(ok)
        if v:
            v.loadFinished.connect(wrapped_on_load)
            v.load(QUrl(self.PUBLISH_URL))
        return None

    def _extract_item_id(self, arg):
        from detail_publish_flow import extract_item_id as _extract
        return _extract(arg)

    def _fetch_item_detail(self):
        from detail_publish_flow import fetch_item_detail_flow
        fetch_item_detail_flow(self)

    def _extract_taobao_item_id(self, arg):
        """从淘宝/天猫详情 URL 或纯数字中提取 item id。"""
        arg = (arg or "").strip()
        if not arg:
            return ""
        m = re.search(r"[?&]id=(\d+)", arg)
        if m:
            return m.group(1)
        if arg.isdigit() and len(arg) >= 10:
            return arg
        return ""

    def _fetch_taobao_detail_from_api(self, item_id):
        """同步请求淘宝商品详情 API（getItemDetail），返回解析后的 dict，失败返回 None。API 内通常含 title/price/sku/主图。"""
        try:
            api_base = "https://selfapi.zhinianboke.com/api/getItemDetail"
            if hasattr(self, "config") and self.config:
                cfg = self.config.get("ITEM_DETAIL", {}).get("auto_fetch", {})
                api_base = cfg.get("api_url", api_base)
            api_url = "%s/%s" % (api_base.rstrip("/"), item_id)
            r = requests.get(api_url, timeout=10)
            if r.status_code != 200:
                return None
            result = r.json()
            if result.get("status") != "200" or result.get("data") is None:
                return None
            data = result["data"]
            if isinstance(data, str):
                data = data.strip()
                if data.startswith("{"):
                    try:
                        data = json.loads(data)
                    except Exception:
                        return None
                else:
                    return None
            if not isinstance(data, dict):
                return None
            # 统一字段名：title, price, mainImage, sku, description
            out = {}
            out["title"] = (data.get("title") or data.get("itemTitle") or "")
            out["price"] = (data.get("price") or data.get("priceText") or data.get("price_text") or "")
            out["mainImage"] = (data.get("mainImage") or data.get("main_image") or data.get("pic_url") or data.get("image") or data.get("picUrl") or "")
            sku = data.get("sku") or data.get("skuInfo") or data.get("spec") or data.get("specs")
            if isinstance(sku, (dict, list)):
                out["sku"] = json.dumps(sku, ensure_ascii=False)
            else:
                out["sku"] = (sku or "")
            out["description"] = (data.get("description") or data.get("desc") or data.get("detail") or "")
            return out
        except Exception:
            return None

    def _format_taobao_detail_text(self, data, main_image_max_len=320):
        """把 title/price/mainImage/sku/description 格式化为界面显示文本。主图 URL 超过 main_image_max_len 才截断。"""
        title = (data.get("title") or "").strip()
        price = (data.get("price") or "").strip()
        main_image = (data.get("mainImage") or "").strip()
        sku = (data.get("sku") or "").strip()
        desc = (data.get("description") or "").strip()
        if len(main_image) > main_image_max_len:
            main_image = main_image[:main_image_max_len] + "…"
        if len(desc) > 300:
            desc = desc[:300] + "…"
        lines = [
            "【标题】%s" % title,
            "【价格】%s" % price,
            "【主图】%s" % main_image,
            "【描述】%s" % desc,
            "【SKU】%s" % sku,
        ]
        return "\n".join(lines)

    def _taobao_detail_collect_test(self):
        """淘宝详情采集测试：API 在后台线程请求；成功则主线程展示，否则再加载详情页用 JS 提取。"""
        v = self._current_webview()
        if not v:
            self._log("淘宝详情采集测试：无可用浏览器标签，请先在消息里打开闲鱼或淘宝标签")
            if hasattr(self, "taobao_detail_result") and self.taobao_detail_result:
                self.taobao_detail_result.setText("无可用浏览器标签，请先在消息里打开闲鱼或淘宝标签。")
            return
        arg = self.taobao_detail_input.text().strip() if hasattr(self, "taobao_detail_input") else ""
        item_id = self._extract_taobao_item_id(arg)
        if not item_id:
            self._log("淘宝详情采集测试：请输入淘宝商品 ID 或详情页 URL")
            if hasattr(self, "taobao_detail_result") and self.taobao_detail_result:
                self.taobao_detail_result.setText("请输入淘宝商品 ID 或详情页 URL（如 916390523462 或 https://detail.tmall.com/item.htm?id=xxx）")
            return
        if hasattr(self, "taobao_detail_result") and self.taobao_detail_result:
            self.taobao_detail_result.setText("正在从 API 获取商品详情…")
        mw = self
        wid = item_id

        def worker():
            data = None
            try:
                data = mw._fetch_taobao_detail_from_api(wid)
            except Exception:
                data = None
            QTimer.singleShot(0, lambda d=data, iid=wid, view=v: mw._complete_taobao_detail_test_after_api(d, iid, view))

        threading.Thread(target=worker, daemon=True).start()

    def _complete_taobao_detail_test_after_api(self, api_data, item_id, v):
        """主线程：API 阶段结束后，有数据则展示，否则走详情页 JS 提取。"""
        if api_data and (api_data.get("title") or api_data.get("sku") or api_data.get("mainImage") or api_data.get("price")):
            text = self._format_taobao_detail_text(api_data)
            if hasattr(self, "taobao_detail_result") and self.taobao_detail_result:
                self.taobao_detail_result.setText(text)
            self._log("淘宝详情采集测试 完成（API） title=%s price=%s sku=%s" % (
                (api_data.get("title") or "")[:30], api_data.get("price") or "", (api_data.get("sku") or "")[:50]))
            return
        if not v or not v.page():
            if hasattr(self, "taobao_detail_result") and self.taobao_detail_result:
                self.taobao_detail_result.setText("API 无数据且当前无可用网页，无法加载详情页。")
            return
        url = "https://detail.tmall.com/item.htm?id=" + item_id
        self._log("淘宝详情采集测试：API 未返回数据，加载详情页 %s" % url)
        if hasattr(self, "taobao_detail_result") and self.taobao_detail_result:
            self.taobao_detail_result.setText("正在加载详情页…")

        js_extract = r"""
        (function(){
            var title = "";
            var el = document.querySelector('meta[property="og:title"]');
            if (el && el.content) title = el.content.trim();
            if (!title || title.length <= 4) {
                el = document.querySelector('#J_Title .tb-main-title') || document.querySelector('.tb-detail-hd .tb-main-title') || document.querySelector('.tb-main-title');
                if (el) title = (el.innerText || el.textContent || "").trim();
            }
            if (!title || title.length <= 4) {
                el = document.querySelector('[class*="ItemHeader"] [class*="Title"], [class*="item-header"] [class*="title"], .tb-detail-hd h1');
                if (el) title = (el.innerText || el.textContent || "").trim();
            }
            if (!title || title.length <= 4) {
                var any = document.querySelector('[class*="Title"]');
                if (any) { var t = (any.innerText || any.textContent || "").trim(); if (t && t.length > 4) title = t; }
            }
            var price = "";
            el = document.querySelector('.tb-rmb-num') || document.querySelector('[class*="Price"]') || document.querySelector('[class*="price"]');
            if (el) price = (el.innerText || el.textContent || "").trim();
            var mainImage = "";
            el = document.querySelector('meta[property="og:image"]');
            if (el && el.content) mainImage = el.content;
            if (!mainImage) {
                el = document.querySelector('#J_ImgBooth img') || document.querySelector('.tb-thumb img') || document.querySelector('[class*="mainPic"] img');
                if (el && el.src) mainImage = el.src;
            }
            var description = "";
            el = document.querySelector('#J_DivItemDesc') || document.querySelector('[class*="detail-desc"]') || document.querySelector('.tb-detail-hd');
            if (el) description = (el.innerText || el.textContent || "").trim().substring(0, 500);
            var sku = "";
            var skuParts = [];
            document.querySelectorAll('.tb-sku .tb-prop, .tb-sku .tb-key, [class*="sku"] .tb-prop, [class*="sku"] .tb-key, .tb-key').forEach(function(n){ var t = (n.innerText || n.textContent || "").trim(); if(t && t.length > 0) skuParts.push(t); });
            if (skuParts.length) sku = skuParts.join(" | ");
            if (!sku) {
                document.querySelectorAll('[class*="Spec"] .item, [class*="spec"] .item, .tb-prop .tb-val').forEach(function(n){ var t = (n.innerText || n.textContent || "").trim(); if(t && t.length > 0) skuParts.push(t); });
                if (skuParts.length) sku = skuParts.join(" | ");
            }
            return { title: title, price: price, mainImage: mainImage, description: description, sku: sku };
        })();
        """

        def on_loaded(ok):
            try:
                v.loadFinished.disconnect(on_loaded)
            except Exception:
                pass
            if not ok:
                if hasattr(self, "taobao_detail_result") and self.taobao_detail_result:
                    self.taobao_detail_result.setText("页面加载失败，请确认已登录淘宝且链接有效。")
                self._log("淘宝详情采集测试：页面加载失败")
                return
            try:
                v.page().runJavaScript(js_extract, _on_taobao_js_result)
            except Exception as e:
                self._log("淘宝详情采集测试 JS 执行异常: %s" % e)
                if hasattr(self, "taobao_detail_result") and self.taobao_detail_result:
                    self.taobao_detail_result.setText("执行采集脚本异常: %s" % e)

        def _on_taobao_js_result(result):
            try:
                if result is None:
                    text = "未取到数据（页面结构可能变化或未加载完）"
                elif isinstance(result, dict):
                    data = {
                        "title": result.get("title") or "",
                        "price": result.get("price") or "",
                        "mainImage": result.get("mainImage") or "",
                        "description": result.get("description") or "",
                        "sku": result.get("sku") or "",
                    }
                    text = self._format_taobao_detail_text(data, main_image_max_len=320)
                    self._log("淘宝详情采集测试 完成(JS) title=%s price=%s" % ((data["title"])[:30], data["price"]))
                else:
                    text = str(result)
                if hasattr(self, "taobao_detail_result") and self.taobao_detail_result:
                    self.taobao_detail_result.setText(text)
            except Exception as e:
                self._log("淘宝详情采集测试 解析结果异常: %s" % e)
                if hasattr(self, "taobao_detail_result") and self.taobao_detail_result:
                    self.taobao_detail_result.setText("解析结果异常: %s" % e)

        v.loadFinished.connect(on_loaded)
        v.load(QUrl(url))

    def _collect_and_publish(self):
        from detail_publish_flow import collect_and_publish_flow
        collect_and_publish_flow(self)

    def _on_detail_result(self, result, item_id):
        from detail_publish_flow import on_detail_result
        on_detail_result(self, result, item_id)

    def _extract_user_id(self, arg):
        """从输入中提取用户 ID（店铺 owner）"""
        arg = (arg or "").strip()
        if not arg:
            return ""
        m = re.search(r"userId=(\d+)", arg)
        if m:
            return m.group(1)
        m = re.search(r"(\d{10,})", arg)
        if m:
            return m.group(1)
        return arg if arg.isdigit() else ""

    def _extract_order_id(self, arg):
        """从输入中提取订单号"""
        arg = (arg or "").strip()
        if not arg:
            return ""
        m = re.search(r"orderId=(\d+)", arg)
        if m:
            return m.group(1)
        m = re.search(r"(\d{15,})", arg)
        if m:
            return m.group(1)
        return arg if arg.isdigit() else ""

    def _fetch_order_detail(self):
        """通过 API 获取订单详情（执行前先从网页取最新 Cookie）"""
        def after():
            if not self._need_cookie():
                return
            order_arg = self.order_detail_input.text().strip()
            order_id = self._extract_order_id(order_arg)
            if not order_id:
                QMessageBox.warning(self, "提示", "请输入有效的订单号（15 位以上数字）")
                return
            self.order_detail_result.setText("正在获取订单详情（API 请求）...")
            self._log(f"订单详情 开始 order_id={order_id} 调用 mtop.idle.web.trade.order.detail")
            try:
                result = asyncio.run(do_fetch_order_detail(order_id, self.cookie_str))
                self._on_order_detail_result(result, order_id)
            except Exception as e:
                self._log(f"订单详情 异常: {type(e).__name__}: {e}")
                self.order_detail_result.setText(f"错误: {str(e)}")
        self._get_web_cookie_then(after)

    def _on_order_detail_result(self, result, order_id):
        """处理订单详情 API 结果"""
        self._log(f"订单详情 原始响应 success={result.get('success')} error={result.get('error')}")
        if result.get("success"):
            d = result.get("data", {})
            lines = []
            lines.append(f"订单号: {d.get('orderId', order_id)}")
            lines.append(f"订单状态: {d.get('orderStatus', '')}")
            lines.append(f"商品标题: {d.get('itemTitle', '')}")
            lines.append(f"规格: {d.get('skuInfo', '')}")
            lines.append(f"成交价: {d.get('price', '')}  数量: {d.get('buyAmount', '')}")
            lines.append(f"买家昵称: {d.get('buyerNick', '')}")
            lines.append(f"收货地址: {d.get('address', '')}")
            if d.get("receiverName") or d.get("receiverPhone"):
                lines.append(f"收货人: {d.get('receiverName', '')}  电话: {d.get('receiverPhone', '')}")
            lines.append(f"下单时间: {d.get('createTime', '')}")
            lines.append(f"付款时间: {d.get('payTime', '')}")
            lines.append(f"发货时间: {d.get('consignTime', '')}")
            self.order_detail_result.setText("\n".join(lines))
            self._log("订单详情 获取成功")
        else:
            err = result.get("error", "未知")
            self._log(f"订单详情 失败: {err}")
            self.order_detail_result.setText(f"获取失败: {err}")

    def do_fetch_order_detail_via_page_fetch(self, order_id: str, on_result):
        """在 IM 页面内用 fetch 同源请求订单详情（与修改地址/已买列表一致），避免 Python 侧 Cookie 过期。on_result(success: bool, data_or_error)。"""
        v = self._current_webview()
        if not v or not v.page():
            if callable(on_result):
                on_result(False, "无可用页面，请保持在 IM 聊天页。")
            return

        def _run(cookie_dict):
            url, body_str = build_order_detail_request(cookie_dict or {}, order_id)
            if not url or not body_str:
                if callable(on_result):
                    on_result(False, "Cookie 缺少 _m_h5_tk，请先在 IM 页登录并点「获取 Cookie」。")
                return
            url_esc = json.dumps(url)
            body_esc = json.dumps(body_str)
            script = (
                "window.__xianyuOrderDetailJson = null;"
                "fetch(" + url_esc + ", { method: 'POST', body: " + body_esc + ", "
                "headers: { 'Content-Type': 'application/x-www-form-urlencoded' }, credentials: 'include' })"
                ".then(function(r){ return r.text(); })"
                ".then(function(t){ window.__xianyuOrderDetailJson = t || ''; })"
                ".catch(function(){ window.__xianyuOrderDetailJson = '__ERROR__'; });"
            )
            v.page().runJavaScript(script, lambda _: None)
            poll_ms = 400
            max_attempts = 50

            def poll(attempt=0):
                if attempt >= max_attempts:
                    if callable(on_result):
                        on_result(False, "请求超时，请确认 IM 页已登录后重试。")
                    return
                def on_val(val):
                    if val is None or (isinstance(val, str) and val == ""):
                        QTimer.singleShot(poll_ms, lambda: poll(attempt + 1))
                        return
                    if val == "__ERROR__":
                        if callable(on_result):
                            on_result(False, "网络或跨域错误，请确认在 IM 页使用。")
                        return
                    res = parse_order_detail_response(val)
                    if res.get("success") and res.get("data"):
                        if callable(on_result):
                            on_result(True, res["data"])
                    else:
                        if callable(on_result):
                            on_result(False, res.get("error", "未知"))
                if v and v.page():
                    v.page().runJavaScript("window.__xianyuOrderDetailJson", on_val)
            QTimer.singleShot(poll_ms, lambda: poll(0))

        cookie_dict = self._get_current_user_cookie_dict()
        if (cookie_dict or {}).get("_m_h5_tk"):
            _run(cookie_dict)
            return
        def _on_cookie(c):
            base = dict(cookie_dict or {})
            if c:
                base.update(c)
            _run(base)
        self._get_cookie_dict_from_webview(v, _on_cookie)

    def do_polish_via_page_fetch(self, on_result):
        """在 IM 页面内用 fetch 同源请求一键擦亮（mtop.taobao.idle.item.polish doTask:true）。on_result(success: bool, message: str)。"""
        v = self._current_webview()
        if not v or not v.page():
            if callable(on_result):
                on_result(False, "无可用页面，请保持在 IM 聊天页。")
            return

        def _run(cookie_dict):
            url, body_str = build_polish_request(cookie_dict or {}, do_task=True)
            if not url or not body_str:
                if callable(on_result):
                    on_result(False, "Cookie 缺少 _m_h5_tk，请先在 IM 页登录并点「获取 Cookie」。")
                return
            url_esc = json.dumps(url)
            body_esc = json.dumps(body_str)
            script = (
                "window.__xianyuPolishJson = null;"
                "fetch(" + url_esc + ", { method: 'POST', body: " + body_esc + ", "
                "headers: { 'Content-Type': 'application/x-www-form-urlencoded' }, credentials: 'include' })"
                ".then(function(r){ return r.text(); })"
                ".then(function(t){ window.__xianyuPolishJson = t || ''; })"
                ".catch(function(){ window.__xianyuPolishJson = '__ERROR__'; });"
            )
            v.page().runJavaScript(script, lambda _: None)
            poll_ms = 400
            max_attempts = 50

            def poll(attempt=0):
                if attempt >= max_attempts:
                    if callable(on_result):
                        on_result(False, "请求超时，请确认 IM 页已登录后重试。")
                    return
                def on_val(val):
                    if val is None or (isinstance(val, str) and val == ""):
                        QTimer.singleShot(poll_ms, lambda: poll(attempt + 1))
                        return
                    if val == "__ERROR__":
                        if callable(on_result):
                            on_result(False, "网络或跨域错误，请确认在 IM 页使用。")
                        return
                    try:
                        j = json.loads(val)
                        ret = j.get("ret", [])
                        ok = bool(ret and "SUCCESS" in str(ret[0]))
                        if callable(on_result):
                            on_result(ok, ret[0] if ret else val[:200])
                    except Exception as e:
                        if callable(on_result):
                            on_result(False, str(e))
                if v and v.page():
                    v.page().runJavaScript("window.__xianyuPolishJson", on_val)
            QTimer.singleShot(poll_ms, lambda: poll(0))

        cookie_dict = self._get_current_user_cookie_dict()
        if (cookie_dict or {}).get("_m_h5_tk"):
            _run(cookie_dict)
            return
        def _on_cookie(c):
            base = dict(cookie_dict or {})
            if c:
                base.update(c)
            _run(base)
        self._get_cookie_dict_from_webview(v, _on_cookie)

    def _fetch_order_list(self, table_code: str):
        """获取「我买到」或「我卖出」订单列表（执行前先从网页取最新 Cookie）。"""
        def after():
            if not self._need_cookie():
                return
            self._fetch_order_list_do(table_code)
        self._get_web_cookie_then(after)

    def _fetch_order_list_do(self, table_code: str):
        """获取订单列表具体逻辑（已取最新 Cookie）"""
        self.order_list_table_code = table_code
        self.order_list_page = 1
        label = "我买到" if table_code == "buy_order" else "我卖出"
        self.order_list_result.setText("正在获取 " + label + " 订单列表...")

        # 我卖出：由浏览器页面内 fetch(credentials:'include') 发起请求，自动带齐所有 Cookie（含 HttpOnly），避免 document.cookie 只有 14 个导致 Session 过期
        if table_code == "sell_order":
            self._log("订单列表 我卖出 由页面内 fetch 请求（带完整 Cookie） mtop.taobao.idle.trade.sold.get")
            url = build_sell_order_mtop_url(self.cookie_dict, page_no=1)
            if not url:
                self._log("订单列表 我卖出 缺少 _m_h5_tk，请先在 IM 页登录并点「获取 Cookie」")
                self.order_list_result.setText("获取失败: Cookie 中缺少 _m_h5_tk，请先在 IM 页登录后点「获取 Cookie」。")
                self.order_list_next_btn.setEnabled(False)
                return
            self._fetch_sell_order_via_page_fetch(url, page_no=1, append=False)
            return

        v = self._current_webview()
        current_host = (v.url().host() or "").lower() if v else ""
        on_alimebot = "alimebot.goofish.com" in current_host
        if on_alimebot:
            self._log(f"订单列表 当前页为 alimebot，使用「浏览器内请求」避免 CSRF")
            self._fetch_order_list_via_browser(table_code, 1, append=False)
            return
        # 我买到：与「我卖出」同模式——先对 h5api 发一次 GET（我卖出 URL）预热令牌，再发我买到 POST
        if table_code == "buy_order":
            self._log("订单列表 我买到 与「我卖出」同模式：先请求 h5api 预热，再请求 mtop.idle.web.trade.bought.list")
            sell_url = build_sell_order_mtop_url(self.cookie_dict, page_no=1)
            url, body_str = build_buy_order_mtop_request(self.cookie_dict, page_no=1)
            if not url or not body_str:
                self._log("订单列表 我买到 缺少 _m_h5_tk，请先在 IM 页登录并点「获取 Cookie」")
                self.order_list_result.setText("获取失败: Cookie 中缺少 _m_h5_tk，请先在 IM 页登录后点「获取 Cookie」。")
                self.order_list_next_btn.setEnabled(False)
                return
            self._fetch_buy_order_via_page_fetch(url, body_str, page_no=1, append=False, warmup_url=sell_url)
            return
        has_imsid = bool(self.cookie_dict.get("imSid") or self.cookie_dict.get("imsid"))
        has_xsrf = bool(self.cookie_dict.get("XSRF-TOKEN"))
        self._log(f"订单列表 当前页非 alimebot（host={current_host}），使用 Python 请求")
        self._log(f"订单列表 开始 tableCode={table_code} page=1 | imSid={'有' if has_imsid else '无'} XSRF-TOKEN={'有' if has_xsrf else '无'}")
        self._log(f"订单列表 步骤：1 构建 URL → 2 发送请求 → 3 收 HTTP → 4 读响应体 → 5 解析 JSON")
        try:
            result = asyncio.run(do_fetch_order_list(
                self.cookie_str, self.cookie_dict, table_code, page_no=1, page_size=10
            ))
            self._on_order_list_result(result, append=False)
        except Exception as e:
            self._log(f"订单列表 异常: {type(e).__name__}: {e}")
            self.order_list_result.setText(f"错误: {str(e)}")
            self.order_list_next_btn.setEnabled(False)

    def _fetch_publish_via_page_fetch(self, url: str, body_str: str, callback, webview=None, slot_id=None):
        """发布：在页面内 POST fetch。webview 指定时在该页面发请求；slot_id 可选，多路并发时必传以区分每笔请求结果。"""
        from detail_publish_flow import fetch_publish_via_page_fetch
        fetch_publish_via_page_fetch(self, url, body_str, callback, webview=webview, slot_id=slot_id)

    def _fetch_delete_via_page_fetch(self, url: str, body_str: str, item_id: str, callback, webview=None):
        """根据 id 删除商品：在页面内 POST fetch。webview 指定时在该页面发请求（A 发起的批量始终在 A 的浏览器执行），未指定时用当前选中页。"""
        v = webview if webview is not None else self._current_webview()
        if not v or not v.page():
            callback(parse_delete_item_response("__ERROR__"), item_id)
            return
        url_esc = json.dumps(url)
        body_esc = json.dumps(body_str)
        script = (
            "window.__xianyuDeleteJson = null;"
            "fetch(" + url_esc + ", {"
            "  method: 'POST',"
            "  body: " + body_esc + ","
            "  headers: { 'Content-Type': 'application/x-www-form-urlencoded' },"
            "  credentials: 'include'"
            "}).then(function(r){ return r.text(); })"
            ".then(function(t){ window.__xianyuDeleteJson = t; })"
            ".catch(function(){ window.__xianyuDeleteJson = '__ERROR__'; });"
        )
        v.page().runJavaScript(script, lambda _: None)
        poll_interval_ms = 350
        max_attempts = 30

        def poll(attempt=0):
            if attempt >= max_attempts:
                callback(parse_delete_item_response("__ERROR__"), item_id)
                return
            def on_val(val):
                if val is None or (isinstance(val, str) and val == ""):
                    QTimer.singleShot(poll_interval_ms, lambda: poll(attempt + 1))
                    return
                result = parse_delete_item_response(val)
                callback(result, item_id)
            if v and v.page():
                v.page().runJavaScript("window.__xianyuDeleteJson", on_val)
        QTimer.singleShot(poll_interval_ms, lambda: poll(0))

    def _fetch_downshelf_via_page_fetch(self, url: str, body_str: str, item_id: str, callback, webview=None):
        """根据 id 下架商品：在页面内 POST fetch。webview 指定时在该页面发请求（A 发起的批量始终在 A 的浏览器执行），未指定时用当前选中页。"""
        v = webview if webview is not None else self._current_webview()
        if not v or not v.page():
            callback(parse_downshelf_item_response("__ERROR__"), item_id)
            return
        url_esc = json.dumps(url)
        body_esc = json.dumps(body_str)
        script = (
            "window.__xianyuDownshelfJson = null;"
            "fetch(" + url_esc + ", {"
            "  method: 'POST',"
            "  body: " + body_esc + ","
            "  headers: { 'Content-Type': 'application/x-www-form-urlencoded' },"
            "  credentials: 'include'"
            "}).then(function(r){ return r.text(); })"
            ".then(function(t){ window.__xianyuDownshelfJson = t; })"
            ".catch(function(){ window.__xianyuDownshelfJson = '__ERROR__'; });"
        )
        v.page().runJavaScript(script, lambda _: None)
        poll_interval_ms = 350
        max_attempts = 30

        def poll(attempt=0):
            if attempt >= max_attempts:
                callback(parse_downshelf_item_response("__ERROR__"), item_id)
                return
            def on_val(val):
                if val is None or (isinstance(val, str) and val == ""):
                    QTimer.singleShot(poll_interval_ms, lambda: poll(attempt + 1))
                    return
                result = parse_downshelf_item_response(val)
                callback(result, item_id, val)
            if v and v.page():
                v.page().runJavaScript("window.__xianyuDownshelfJson", on_val)
        QTimer.singleShot(poll_interval_ms, lambda: poll(0))

    def _fetch_upshelf_via_page_fetch(self, url: str, body_str: str, item_id: str, callback):
        """根据 id 上架：页面内 POST fetch，轮询取回后 callback(result, item_id, raw_response)。"""
        v = self._current_webview()
        if not v or not v.page():
            callback(parse_upshelf_item_response("__ERROR__"), item_id, "__ERROR__")
            return
        url_esc = json.dumps(url)
        body_esc = json.dumps(body_str)
        script = (
            "window.__xianyuUpshelfJson = null;"
            "fetch(" + url_esc + ", {"
            "  method: 'POST',"
            "  body: " + body_esc + ","
            "  headers: { 'Content-Type': 'application/x-www-form-urlencoded' },"
            "  credentials: 'include'"
            "}).then(function(r){ return r.text(); })"
            ".then(function(t){ window.__xianyuUpshelfJson = t; })"
            ".catch(function(){ window.__xianyuUpshelfJson = '__ERROR__'; });"
        )
        v.page().runJavaScript(script, lambda _: None)
        poll_interval_ms = 350
        max_attempts = 30

        def poll(attempt=0):
            if attempt >= max_attempts:
                callback(parse_upshelf_item_response("__ERROR__"), item_id, "__TIMEOUT__")
                return
            def on_val(val):
                if val is None or (isinstance(val, str) and val == ""):
                    QTimer.singleShot(poll_interval_ms, lambda: poll(attempt + 1))
                    return
                result = parse_upshelf_item_response(val)
                callback(result, item_id, val)
            if v and v.page():
                v.page().runJavaScript("window.__xianyuUpshelfJson", on_val)
        QTimer.singleShot(poll_interval_ms, lambda: poll(0))

    def _fetch_token_via_browser_impl(self, url: str, body_str: str, future, loop):
        """在浏览器内 fetch token API（与我买到/我卖出同模式），结果通过 future 回传给 asyncio。"""
        v = self._current_webview()
        if not v or not v.page():
            try:
                loop.call_soon_threadsafe(future.set_result, None)
            except Exception:
                pass
            return
        url_esc = json.dumps(url)
        body_esc = json.dumps(body_str)
        script = (
            "window.__xianyuTokenJson = null;"
            "fetch(" + url_esc + ", {"
            "  method: 'POST',"
            "  body: " + body_esc + ","
            "  headers: { 'Content-Type': 'application/x-www-form-urlencoded' },"
            "  credentials: 'include'"
            "}).then(function(r){ return r.text(); })"
            ".then(function(t){ window.__xianyuTokenJson = t || ''; })"
            ".catch(function(){ window.__xianyuTokenJson = '__ERROR__'; });"
        )
        v.page().runJavaScript(script, lambda _: None)
        poll_ms = 350
        max_attempts = 30

        def poll(attempt=0):
            if attempt >= max_attempts:
                try:
                    loop.call_soon_threadsafe(future.set_result, None)
                except Exception:
                    pass
                return
            def on_val(val):
                if val is None or (isinstance(val, str) and val == ""):
                    QTimer.singleShot(poll_ms, lambda: poll(attempt + 1))
                    return
                try:
                    loop.call_soon_threadsafe(future.set_result, val if val != "__ERROR__" else None)
                except Exception:
                    pass
            if v and v.page():
                v.page().runJavaScript("window.__xianyuTokenJson", on_val)
        QTimer.singleShot(poll_ms, lambda: poll(0))

    async def _fetch_token_via_browser(self, url: str, body_str: str):
        """由浏览器代发 Token 请求（与我买到/我卖出同模式，避免挤爆），返回响应文本或 None。"""
        loop = asyncio.get_running_loop()
        future = loop.create_future()
        QTimer.singleShot(0, lambda: self._fetch_token_via_browser_impl(url, body_str, future, loop))
        try:
            return await asyncio.wait_for(future, timeout=15.0)
        except (asyncio.TimeoutError, asyncio.CancelledError):
            return None

    def _fetch_sell_order_via_page_fetch(self, url: str, page_no: int, append: bool):
        """我卖出：在浏览器页面内 fetch(url, credentials:'include')，自动带齐所有 Cookie（含 HttpOnly），再轮询取回结果。"""
        v = self._current_webview()
        if not v or not v.page():
            self.order_list_result.setText("获取失败: 无可用页面，请保持在 IM 聊天页。")
            self.order_list_next_btn.setEnabled(False)
            return
        url_esc = json.dumps(url)
        script = (
            "window.__xianyuOrderListJson = null;"
            "fetch(" + url_esc + ", { credentials: 'include' })"
            ".then(function(r){ return r.text(); })"
            ".then(function(t){ window.__xianyuOrderListJson = t; })"
            ".catch(function(){ window.__xianyuOrderListJson = '__ERROR__'; });"
        )
        v.page().runJavaScript(script, lambda _: None)
        poll_interval_ms = 350
        max_attempts = 45

        def poll(attempt=0):
            if attempt >= max_attempts:
                self._log("订单列表 我卖出 页面 fetch 超时")
                self.order_list_result.setText("获取失败: 请求超时，请确认 IM 页已登录后重试。")
                self.order_list_next_btn.setEnabled(False)
                return
            def on_val(val):
                if val is None or (isinstance(val, str) and val == ""):
                    QTimer.singleShot(poll_interval_ms, lambda: poll(attempt + 1))
                    return
                if val == "__ERROR__":
                    self._log("订单列表 我卖出 页面 fetch 网络错误")
                    self.order_list_result.setText("获取失败: 网络或跨域错误，请确认在 IM 页使用。")
                    self.order_list_next_btn.setEnabled(False)
                    return
                # 功能区测试：把拉取到的完整信息打印/保存，便于查看接口具体返回了哪些字段
                debug_info = None
                try:
                    j = json.loads(val)
                    raw_path = os.path.join(exe_dir, "sell_order_raw_response.json") if getattr(sys, "frozen", False) else os.path.join(script_dir, "sell_order_raw_response.json")
                    with open(raw_path, "w", encoding="utf-8") as f:
                        f.write(json.dumps(j, ensure_ascii=False, indent=2))
                    self._log("我卖出 接口完整响应已保存至 sell_order_raw_response.json")
                    data = j.get("data", {})
                    items = data.get("items") or data.get("list") or data.get("orders") or data.get("data") or []
                    if items and isinstance(items[0], dict):
                        first_keys = list(items[0].keys())
                        self._log("首条订单字段: " + ", ".join(first_keys))
                        # 把所有获取到的首条订单完整内容打印到详细日志，便于查看是否有会话 id 等
                        self._log("首条订单完整内容（接口原始）:")
                        try:
                            first_item_str = json.dumps(items[0], ensure_ascii=False, indent=2)
                            for line in first_item_str.splitlines():
                                self._log(line)
                        except Exception as _e:
                            self._log("打印首条订单内容失败: " + str(_e))
                        self._log("共 %d 条订单，完整响应已保存至 sell_order_raw_response.json" % len(items))
                        debug_info = {"first_item_keys": first_keys, "raw_saved_path": raw_path, "first_item": items[0]}
                except Exception as e:
                    self._log("打印接口原始数据时出错: " + str(e))
                result = _parse_sell_order_mtop_response(val)
                self._on_order_list_result(result, append=append, debug_raw_info=debug_info)
            if v and v.page():
                v.page().runJavaScript("window.__xianyuOrderListJson", on_val)
        QTimer.singleShot(poll_interval_ms, lambda: poll(0))

    def _on_schedule_im_avatar_fetch(self, tab_index: int, customer_uid: str, user_id, nickname: str):
        """与浏览器采集/拉详情一致：不自己发请求，用 iframe 加载 personal 页由页面自己请求 user.page.head，脚本拦截响应后读 iframe 内 __xianyu_avatar_result__。"""
        try:
            from loguru import logger
            from ui_tab_im import _db_im
            users = getattr(self, "_im_users", None) or []
            if tab_index < 0 or tab_index >= len(users):
                logger.info("[IM-头像] 跳过拉取(主线程) tab_index=%s 越界" % tab_index)
                return
            u_tab = users[tab_index] if isinstance(users[tab_index], dict) else {}
            _view = u_tab.get("view")
            if not _view or not _view.page():
                logger.info("[IM-头像] 跳过拉取(主线程) customer_uid=%s 无 view 或 page" % customer_uid)
                return
            db = _db_im(self)
            if not getattr(db, "ensure_im_customer", None):
                return
            _log_uid = customer_uid
            personal_url = "https://www.goofish.com/personal?userId=" + (customer_uid or "").strip()

            def _on_result(json_str):
                try:
                    if json_str is None or (isinstance(json_str, str) and json_str.strip() in ("", "null")):
                        return None
                    _r = json.loads(json_str) if isinstance(json_str, str) else json_str
                    if not isinstance(_r, dict):
                        return None
                    if not _r.get("success") and not (_r.get("avatar_url") or _r.get("nickname")):
                        logger.warning("[IM-头像] 拉取未成功 customer_uid=%s success=%s error=%s" % (_log_uid, _r.get("success"), _r.get("error") or ""))
                        return False
                    # full_data 为 user.page.head 完整响应（含 api/data/ret/traceId/v），整份写入 page_head_json，便于后续在代码中解析 shop/tabs/ylzTags 等
                    full_data = _r.get("full_data")
                    page_head_json_str = None
                    encrypted_user_id = None
                    ip_location = None
                    introduction = None
                    followers = None
                    following = None
                    follow_status = None
                    attention_privacy_protected = None
                    tags_str = None
                    if isinstance(full_data, dict):
                        try:
                            page_head_json_str = json.dumps(full_data, ensure_ascii=False)
                            if len(page_head_json_str) > 1024 * 1024:
                                page_head_json_str = page_head_json_str[:1024 * 1024]
                        except Exception:
                            pass
                        data = full_data.get("data") or {}
                        base_info = data.get("baseInfo") or {}
                        module = data.get("module") or {}
                        base = module.get("base") or {}
                        social = module.get("social") or {}
                        encrypted_user_id = (base_info.get("encryptedUserId") or "").strip() or None
                        ip_location = (base.get("ipLocation") or "").strip() or None
                        introduction = (base.get("introduction") or "").strip() or None
                        fw = social.get("followers")
                        followers = str(fw).strip() if fw is not None else None
                        fg = social.get("following")
                        following = str(fg).strip() if fg is not None else None
                        fs = social.get("followStatus")
                        follow_status = str(fs).strip() if fs is not None else None
                        att = social.get("attentionPrivacyProtected")
                        attention_privacy_protected = str(att).strip() if att is not None else None
                        t = base_info.get("tags")
                        if isinstance(t, dict):
                            try:
                                tags_str = json.dumps(t, ensure_ascii=False)[:512]
                            except Exception:
                                tags_str = None
                    cust_id = db.ensure_im_customer(
                        user_id, _log_uid,
                        nickname=_r.get("nickname") or None,
                        avatar_url=_r.get("avatar_url") or None,
                        encrypted_user_id=encrypted_user_id,
                        ip_location=ip_location,
                        introduction=introduction,
                        followers=followers,
                        following=following,
                        follow_status=follow_status,
                        attention_privacy_protected=attention_privacy_protected,
                        page_head_json=page_head_json_str,
                        tags=tags_str,
                    )
                    if cust_id is not None:
                        logger.info("[IM-头像] 拉取成功 customer_uid=%s avatar=%s nickname=%s 已建档" % (_log_uid, bool(_r.get("avatar_url")), _r.get("nickname") or ""))
                    else:
                        logger.warning("[IM-头像] 拉取成功但客户资料落库失败 customer_uid=%s（请查看上方 ensure_customer 失败日志）" % _log_uid)
                    return cust_id is not None
                except Exception as _e:
                    try:
                        logger.warning("[IM-头像] 解析/回写异常 customer_uid=%s: %s" % (_log_uid, _e))
                    except Exception:
                        pass
                    return False

            # IM 页内插入隐藏 iframe 加载 personal 页，仅靠拦截 iframe 内页面的 user.page.head 响应拿结果，不弹窗、不主动请求
            page = _view.page()
            iframe_id = "__xianyu_af_" + (_log_uid or "").strip().replace("-", "_")
            interceptor_js = get_js_intercept_user_page_head()
            create_script = (
                "(function(){"
                "var iframeId = %s;"
                "var personalUrl = %s;"
                "var interceptorScript = %s;"
                "var iframe = document.createElement('iframe');"
                "iframe.id = iframeId;"
                "iframe.style.cssText = 'position:absolute;width:0;height:0;border:0;visibility:hidden';"
                "iframe.src = personalUrl;"
                "document.body.appendChild(iframe);"
                "var tries = 0, maxTries = 100;"
                "var iv = setInterval(function(){"
                "  tries++;"
                "  try {"
                "    if (iframe.contentWindow && iframe.contentWindow.eval && !iframe.contentWindow.__xianyu_avatar_interceptor_installed__) {"
                "      iframe.contentWindow.eval(interceptorScript);"
                "      clearInterval(iv);"
                "    }"
                "  } catch(e) {}"
                "  if (tries >= maxTries) clearInterval(iv);"
                "}, 30);"
                "iframe.onload = function(){"
                "  try { if (iframe.contentWindow && !iframe.contentWindow.__xianyu_avatar_interceptor_installed__) iframe.contentWindow.eval(interceptorScript); } catch(e) {}"
                "  clearInterval(iv);"
                "};"
                "})();"
            ) % (json.dumps(iframe_id), json.dumps(personal_url), json.dumps(interceptor_js))
            poll_script = (
                "(function(){"
                "var f = document.getElementById(%s);"
                "if (!f || !f.contentWindow) return JSON.stringify({injected:false, result:null});"
                "var r = f.contentWindow.__xianyu_avatar_result__;"
                "return JSON.stringify({ injected: true, result: r != null ? r : null });"
                "})();"
            ) % json.dumps(iframe_id)
            cleanup_script = (
                "(function(){ var f = document.getElementById(%s); if (f) f.remove(); })();"
            ) % json.dumps(iframe_id)

            done_ref = [False]

            def _on_poll_done(raw_val, force_close, poll_step):
                if done_ref[0]:
                    return
                injected = False
                result_str = None
                try:
                    if isinstance(raw_val, str) and raw_val.strip() and raw_val.strip().startswith("{"):
                        obj = json.loads(raw_val)
                        if isinstance(obj, dict) and "injected" in obj:
                            injected = bool(obj.get("injected"))
                            result_str = obj.get("result")
                        else:
                            result_str = raw_val
                    else:
                        result_str = raw_val
                except Exception:
                    result_str = raw_val
                has_result = result_str is not None and (
                    isinstance(result_str, dict) or (isinstance(result_str, str) and result_str.strip() and result_str.strip() != "null")
                )
                logger.info(
                    "[IM-头像] iframe 轮询 customer_uid=%s %s | js已注入=%s 有结果=%s"
                    % (_log_uid, poll_step, injected, has_result)
                )
                if has_result:
                    try:
                        _r = result_str if isinstance(result_str, dict) else json.loads(result_str)
                        if isinstance(_r, dict) and (_r.get("full_data") or _r.get("avatar_url") or _r.get("nickname")):
                            logger.info("[IM-头像] iframe 内拦截到 user.page.head 结果，立即收尾 customer_uid=%s" % _log_uid)
                    except Exception:
                        pass
                    done_ref[0] = True
                    try:
                        page.runJavaScript(cleanup_script, lambda _: None)
                    except Exception:
                        pass
                    _on_result(json.dumps(result_str, ensure_ascii=False) if isinstance(result_str, dict) else result_str)
                elif force_close:
                    logger.info(
                        "[IM-头像] iframe 超时 customer_uid=%s | js已注入=%s 有结果=%s"
                        % (_log_uid, injected, has_result)
                    )
                    done_ref[0] = True
                    try:
                        page.runJavaScript(cleanup_script, lambda _: None)
                    except Exception:
                        pass
                    _on_result(None)

            def _read_from_iframe(force_close=False):
                if done_ref[0]:
                    return
                _read_from_iframe._poll_count = getattr(_read_from_iframe, "_poll_count", 0) + 1
                poll_step = "超时" if force_close else ("第%d次" % _read_from_iframe._poll_count)
                if force_close:
                    logger.info("[IM-头像] iframe 8.2s 超时检查 customer_uid=%s" % _log_uid)
                if not page:
                    if force_close:
                        _on_poll_done(json.dumps({"injected": False, "result": None}), True, poll_step)
                    return
                page.runJavaScript(poll_script, lambda val: _on_poll_done(val, force_close, poll_step))

            logger.info("[IM-头像] 在 IM 页内插入隐藏 iframe 加载 personal 页，仅拦截页内请求 customer_uid=%s" % _log_uid)
            page.runJavaScript(create_script, lambda _: None)
            for ms in [2000, 2800, 3600, 4400, 5200, 6000, 6800, 7600]:
                QTimer.singleShot(ms, lambda _fc=False: _read_from_iframe(force_close=_fc))
            QTimer.singleShot(8200, lambda: _read_from_iframe(force_close=True))
        except Exception as _e:
            try:
                from loguru import logger
                logger.warning("[IM-头像] 主线程拉取异常 customer_uid=%s: %s" % (customer_uid, _e))
            except Exception:
                pass

    def _fetch_sell_order_for_order_mgmt(self, page_no: int):
        """订单管理页：按当前用户（IM 选中标签）拉取该用户的「我卖出」指定页，结果写入订单管理表格。需先取 Cookie，再调用此方法。"""
        # 服务端 sync_orders：用该店铺 webview 在页面内 fetch(credentials:'include')，与功能区我卖出一致，带齐 HttpOnly 避免 Session 过期
        sync_cookie = getattr(self, "order_mgmt_sync_cookie_dict", None)
        sync_webview = getattr(self, "order_mgmt_sync_webview", None)
        has_sync = bool(sync_cookie and isinstance(sync_cookie, dict) and sync_webview and sync_webview.page())
        print("[同步] _fetch_sell_order_for_order_mgmt(%d) sync分支=%s" % (page_no, has_sync), flush=True)
        if has_sync:
            url = build_sell_order_mtop_url(sync_cookie, page_no=page_no)
            if not url:
                if getattr(self, "order_mgmt_log", None):
                    self.order_mgmt_log.append("同步拉单: Cookie 缺少 _m_h5_tk")
                QTimer.singleShot(0, lambda: self._on_order_mgmt_sell_result(
                    {"success": False, "error": "Cookie 缺少 _m_h5_tk", "orders": [], "isLastPage": True, "tableCode": "sell_order"}, page_no))
                return
            print("[同步] 页面内 fetch 第 %s 页 已发起" % page_no, flush=True)
            if getattr(self, "order_mgmt_log", None):
                self.order_mgmt_log.append("正在拉取第 %d 页…" % page_no)
            v = sync_webview
            url_esc = json.dumps(url)
            # 每页用独立变量，避免拉取下一页时把本页结果覆盖导致轮询读不到、后续页不再触发
            js_key = "__xianyuOrderListJson_P%d" % page_no
            script = (
                "window['" + js_key + "'] = null;"
                "fetch(" + url_esc + ", { credentials: 'include' })"
                ".then(function(r){ return r.text(); })"
                ".then(function(t){ window['" + js_key + "'] = t; })"
                ".catch(function(){ window['" + js_key + "'] = '__ERROR__'; });"
            )
            v.page().runJavaScript(script, lambda _: None)
            poll_interval_ms = 350
            max_attempts = 45
            def poll(attempt=0):
                if attempt >= max_attempts:
                    print("[同步] 第 %s 页 轮询超时" % page_no, flush=True)
                    if getattr(self, "order_mgmt_log", None):
                        self.order_mgmt_log.append("同步拉单 第 %d 页 请求超时" % page_no)
                    QTimer.singleShot(0, lambda: self._on_order_mgmt_sell_result(
                        {"success": False, "error": "请求超时", "orders": [], "isLastPage": True, "tableCode": "sell_order"}, page_no))
                    return
                def on_val(val):
                    if val is None or (isinstance(val, str) and val == ""):
                        QTimer.singleShot(poll_interval_ms, lambda: poll(attempt + 1))
                        return
                    if val == "__ERROR__":
                        print("[同步] 第 %s 页 fetch 网络/跨域错误" % page_no, flush=True)
                        if getattr(self, "order_mgmt_log", None):
                            self.order_mgmt_log.append("同步拉单 第 %d 页 网络/跨域错误" % page_no)
                        QTimer.singleShot(0, lambda: self._on_order_mgmt_sell_result(
                            {"success": False, "error": "网络或跨域错误", "orders": [], "isLastPage": True, "tableCode": "sell_order"}, page_no))
                        return
                    # 同步模式：主线程直接解析，保证按页顺序进入 _on_order_mgmt_sell_result，避免线程池+QTimer(0) 乱序导致第2页不触发第3页
                    try:
                        res = _parse_sell_order_mtop_response(val)
                        ok = res.get("success")
                        orders = res.get("orders") or []
                        n = len(orders)
                        is_last = res.get("isLastPage", True)
                        order_ids = [str(o.get("orderId") or "").strip() for o in orders if str(o.get("orderId") or "").strip()]
                        print("[同步] 第 %s 页 结果 success=%s orders=%s isLastPage=%s" % (page_no, ok, n, is_last), flush=True)
                        if order_ids:
                            print("[同步] 第 %s 页 订单号: %s" % (page_no, ", ".join(order_ids)), flush=True)
                        self._on_order_mgmt_sell_result(res, page_no)
                    except Exception as e:
                        print("[同步] 第 %s 页 解析异常: %s" % (page_no, e), flush=True)
                        self._on_order_mgmt_sell_result(
                            {"success": False, "error": str(e), "orders": [], "isLastPage": True, "tableCode": "sell_order"}, page_no)
                if sync_webview and sync_webview.page():
                    sync_webview.page().runJavaScript("window['" + js_key + "']", on_val)
            QTimer.singleShot(poll_interval_ms, lambda: poll(0))
            return
        v = self._current_webview()
        if not v or not v.page():
            if getattr(self, "order_mgmt_log", None):
                self.order_mgmt_log.append("获取失败: 无可用页面，请保持在 IM 聊天页。")
            if getattr(self, "order_mgmt_table", None):
                self.order_mgmt_table.setRowCount(0)
            return
        cookie_dict = self._get_current_user_cookie_dict()
        url = build_sell_order_mtop_url(cookie_dict, page_no=page_no)
        if not url:
            self._log("订单管理 我卖出 缺少 _m_h5_tk，请先在 IM 页登录并点「获取 Cookie」")
            if getattr(self, "order_mgmt_log", None):
                self.order_mgmt_log.append("获取失败: Cookie 中缺少 _m_h5_tk，请先登录后点「获取 Cookie」。")
            return
        if getattr(self, "order_mgmt_log", None):
            unb = (cookie_dict.get("unb") or "").strip()
            self.order_mgmt_log.append(f"正在拉取当前用户我卖出 第 {page_no} 页" + (f"（店铺 unb={unb}）" if unb else "…"))
        url_esc = json.dumps(url)
        script = (
            "window.__xianyuOrderListJson = null;"
            "fetch(" + url_esc + ", { credentials: 'include' })"
            ".then(function(r){ return r.text(); })"
            ".then(function(t){ window.__xianyuOrderListJson = t; })"
            ".catch(function(){ window.__xianyuOrderListJson = '__ERROR__'; });"
        )
        v.page().runJavaScript(script, lambda _: None)
        poll_interval_ms = 350
        max_attempts = 45

        def poll(attempt=0):
            if attempt >= max_attempts:
                print("[订单管理] 请求超时，请确认 IM 页已登录后重试。", flush=True)
                if getattr(self, "order_mgmt_log", None):
                    self.order_mgmt_log.append("请求超时，请确认 IM 页已登录后重试。")
                if getattr(self, "order_mgmt_table", None):
                    self.order_mgmt_table.setRowCount(0)
                return
            def on_val(val):
                if val is None or (isinstance(val, str) and val == ""):
                    QTimer.singleShot(poll_interval_ms, lambda: poll(attempt + 1))
                    return
                if val == "__ERROR__":
                    print("[订单管理] 获取失败: 网络或跨域错误，请确认在 IM 页使用。", flush=True)
                    if getattr(self, "order_mgmt_log", None):
                        self.order_mgmt_log.append("获取失败: 网络或跨域错误，请确认在 IM 页使用。")
                    if getattr(self, "order_mgmt_table", None):
                        self.order_mgmt_table.setRowCount(0)
                    return
                # 解析 JSON 放到后台线程，避免大响应在主线程阻塞导致界面卡死
                _pn = page_no
                _win = self
                _exec = getattr(XianyuBrowserUI, "_order_parse_executor", None)
                if _exec is None:
                    XianyuBrowserUI._order_parse_executor = ThreadPoolExecutor(max_workers=2)
                    _exec = XianyuBrowserUI._order_parse_executor
                def _done(f):
                    try:
                        res = f.result()
                        QTimer.singleShot(0, lambda r=res: _win._on_order_mgmt_sell_result(r, _pn))
                    except Exception as e:
                        err_result = {"success": False, "error": str(e), "orders": [], "isLastPage": True, "tableCode": "sell_order"}
                        QTimer.singleShot(0, lambda: _win._on_order_mgmt_sell_result(err_result, _pn))
                _exec.submit(_parse_sell_order_mtop_response, val).add_done_callback(_done)
            if v and v.page():
                v.page().runJavaScript("window.__xianyuOrderListJson", on_val)
        QTimer.singleShot(poll_interval_ms, lambda: poll(0))

    def _order_mgmt_status_counts(self, orders: list) -> dict:
        """按状态统计订单数（每单只归入一类：退款中 > 已关闭 > 已发货 > 待发货 > 待付款 > 已成功）。"""
        counts = {"all": len(orders), "pending_ship": 0, "pending_pay": 0, "shipped": 0, "refunding": 0, "success": 0, "closed": 0}
        for o in orders:
            ps = (o.get("payStatusStr") or "").strip()
            if "退款" in ps:
                counts["refunding"] += 1
            elif "关闭" in ps or "取消" in ps:
                counts["closed"] += 1
            elif "已发货" in ps:
                counts["shipped"] += 1
            elif "已经付款" in ps or "已經付款" in ps or "待发货" in ps or "待發貨" in ps or ("已付款" in ps and "发货" not in ps and "發貨" not in ps and "还没付款" not in ps and "還沒付款" not in ps):
                counts["pending_ship"] += 1
            elif "还没付款" in ps or "還沒付款" in ps:
                counts["pending_pay"] += 1
            elif "成功" in ps or "已完成" in ps:
                counts["success"] += 1
        return counts

    def _on_order_mgmt_sell_result(self, result: dict, page_no: int):
        """订单管理页：将我卖出接口结果写入表格并更新分页、状态数。"""
        tbl = getattr(self, "order_mgmt_table", None)
        log = getattr(self, "order_mgmt_log", None)
        if not tbl:
            return
        self.order_mgmt_has_next = result.get("isLastPage", True) is False
        self.order_mgmt_page = page_no
        if not result.get("success"):
            if getattr(self, "order_mgmt_sync_mode", False):
                setattr(self, "order_mgmt_sync_mode", False)
                setattr(self, "order_mgmt_sync_buffer", [])
                if hasattr(self, "order_mgmt_sync_user_key"):
                    setattr(self, "order_mgmt_sync_user_key", None)
                if hasattr(self, "order_mgmt_sync_cookie_dict"):
                    delattr(self, "order_mgmt_sync_cookie_dict")
                if hasattr(self, "order_mgmt_sync_webview"):
                    delattr(self, "order_mgmt_sync_webview")
            err = result.get("error", "未知")
            err_str = str(err or "未知")
            if "SESSION_EXPIRED" in err_str or "Session过期" in err_str or "session" in err_str.lower():
                msg = "该店铺登录已过期，请在该标签页重新扫码登录后再同步"
            else:
                msg = "拉取失败: %s" % err_str
            print("[订单管理] 接口报错: %s" % (msg or err_str), flush=True)
            if log:
                log.append(msg)
            ack_send = getattr(self, "_order_mgmt_ack_send", None)
            rid = getattr(self, "_order_mgmt_ack_request_id", "") or ""
            suid = getattr(self, "_order_mgmt_ack_shop_uid", "") or ""
            if callable(ack_send) and rid:
                ack_send({"type": "ack", "event": "sync_orders", "request_id": rid, "status": "error", "shop_uid": suid, "message": msg})
            tbl.setRowCount(0)
            if getattr(self, "order_mgmt_btn_next", None):
                self.order_mgmt_btn_next.setEnabled(False)
            if getattr(self, "order_mgmt_btn_prev", None):
                self.order_mgmt_btn_prev.setEnabled(page_no > 1)
            if getattr(self, "order_mgmt_lbl_page", None):
                self.order_mgmt_lbl_page.setText(f"第 {page_no}/1 页")
            return
        orders = result.get("orders", [])
        # 同步模式下不在主线程每页查库，避免界面卡死；最后一页由后台线程统一填 sourceItemId 并写库
        if not getattr(self, "order_mgmt_sync_mode", False):
            # 依本店商品 id 查采集/发布记录，补全上家商品 id（与已发布商品一致）
            db = getattr(self, "get_current_db", lambda: None)()
            if db and callable(getattr(db, "get_source_info_by_my_item_ids", None)):
                from db.db_collected import canonical_my_item_id
                my_ids = [canonical_my_item_id(o.get("itemId") or "") for o in orders if canonical_my_item_id(o.get("itemId") or "")]
                if my_ids:
                    try:
                        source_map = db.get_source_info_by_my_item_ids(my_ids)
                        for o in orders:
                            mid = canonical_my_item_id(o.get("itemId") or "")
                            info = source_map.get(mid, {})
                            o["sourceItemId"] = (info.get("source_item_id") or "").strip() or "-"
                    except Exception:
                        for o in orders:
                            o["sourceItemId"] = "-"
                else:
                    for o in orders:
                        o["sourceItemId"] = "-"
            else:
                for o in orders:
                    o["sourceItemId"] = "-"
        else:
            for o in orders:
                o["sourceItemId"] = o.get("sourceItemId", "-")
        # 同步模式：拉取全部页直至末页，末页时一次性写库并刷新列表
        if getattr(self, "order_mgmt_sync_mode", False):
            buf = getattr(self, "order_mgmt_sync_buffer", []) or []
            buf.extend(orders)
            setattr(self, "order_mgmt_sync_buffer", buf)
            natural_last = result.get("isLastPage", True) or (len(orders) == 0)
            hit_max_pages = page_no >= ORDER_MGMT_SYNC_MAX_PAGES
            is_last = natural_last or hit_max_pages
            next_page = page_no + 1
            print("[同步] 同步块 第 %d 页 is_last=%s next_page=%d" % (page_no, is_last, next_page), flush=True)
            if log:
                log.append("第 %d 页 返回 共 %d 条，累计 %d 条，是否末页: %s" % (page_no, len(orders), len(buf), "是" if is_last else "否"))
                if not is_last:
                    log.append("（未到末页，将自动拉取下一页）")
                elif hit_max_pages and not natural_last:
                    log.append("已达同步最大页数 %d，停止拉取；未拉全可再次点击同步。" % ORDER_MGMT_SYNC_MAX_PAGES)
            if is_last:
                setattr(self, "order_mgmt_sync_mode", False)
                if hasattr(self, "order_mgmt_sync_cookie_dict"):
                    delattr(self, "order_mgmt_sync_cookie_dict")
                if hasattr(self, "order_mgmt_sync_webview"):
                    delattr(self, "order_mgmt_sync_webview")
                user_key = (getattr(self, "order_mgmt_sync_user_key", None) or "").strip() or self._get_order_mgmt_user_key()
                if getattr(self, "order_mgmt_sync_user_key", None) is not None:
                    setattr(self, "order_mgmt_sync_user_key", None)
                print("[同步] 拉取结束，共 %d 页、%d 条，正在写入数据库 user_key=%s" % (page_no, len(buf), user_key or "(空)"), flush=True)
                if log:
                    log.append("同步拉取结束：共 %d 页、%d 条，正在写入数据库…" % (page_no, len(buf)))
                db = getattr(self, "get_current_db", lambda: None)()
                if db and user_key and callable(getattr(db, "save_sell_orders", None)):
                    worker = _OrderMgmtSaveOrdersWorker(db, user_key, list(buf), parent=self)
                    setattr(self, "_order_mgmt_save_worker", worker)
                    def _on_save_done(success, error_message):
                        if success:
                            self._load_order_mgmt_from_db(user_key_override=user_key)
                            setattr(self, "order_mgmt_sync_buffer", [])
                            if log:
                                log.append("同步完成，共 %d 条已写入数据库 (user_key=%s)。" % (len(buf), user_key or "(空)"))
                            print("[同步] 已写入数据库 %d 条，已刷新列表" % len(buf), flush=True)
                        else:
                            if log:
                                log.append("写入数据库失败: %s" % (error_message or "未知"))
                    worker.done_signal.connect(_on_save_done)
                    worker.start()
                else:
                    setattr(self, "order_mgmt_sync_buffer", [])
                    if log:
                        log.append("无法写库：无数据库或 user_key")
                return
            print("[同步] 继续拉取第 %d 页，50ms 后发起" % next_page, flush=True)
            if log:
                log.append("继续拉取第 %d 页…" % next_page)
            # 延迟 50ms 再拉下一页，确保主线程事件消化完、避免 runJavaScript 回调与下一轮 fetch 竞争
            QTimer.singleShot(50, lambda p=next_page: self._fetch_sell_order_for_order_mgmt(p))
            return
        self.order_mgmt_orders_cache = orders
        # 更新状态 Tab 数量显示
        counts = self._order_mgmt_status_counts(orders)
        for btn_attr, key in [
            ("order_mgmt_btn_all", "all"),
            ("order_mgmt_btn_pending_ship", "pending_ship"),
            ("order_mgmt_btn_pending_pay", "pending_pay"),
            ("order_mgmt_btn_shipped", "shipped"),
            ("order_mgmt_btn_refunding", "refunding"),
            ("order_mgmt_btn_success", "success"),
            ("order_mgmt_btn_closed", "closed"),
        ]:
            btn = getattr(self, btn_attr, None)
            if btn:
                n = counts.get(key, 0)
                labels = {"all": "全部", "pending_ship": "待发货", "pending_pay": "待付款", "shipped": "已发货", "refunding": "退款中", "success": "已成功", "closed": "已关闭"}
                btn.setText(f"{labels.get(key, key)}({n})")
        status_filter = getattr(self, "order_mgmt_status_filter", "all")
        order_id_keyword = (getattr(self, "order_mgmt_order_id_input", None) and self.order_mgmt_order_id_input.text() or "").strip()
        filtered = []
        for o in orders:
            if order_id_keyword and order_id_keyword not in str(o.get("orderId") or ""):
                continue
            ps = (o.get("payStatusStr") or "").strip()
            if status_filter == "all":
                filtered.append(o)
            elif status_filter == "pending_ship" and ("已经付款" in ps or "已經付款" in ps or "待发货" in ps or "待發貨" in ps or ("已付款" in ps and "发货" not in ps and "还没付款" not in ps and "還沒付款" not in ps)):
                filtered.append(o)
            elif status_filter == "pending_pay" and ("还没付款" in ps or "還沒付款" in ps):
                filtered.append(o)
            elif status_filter == "shipped" and "已发货" in ps:
                filtered.append(o)
            elif status_filter == "refunding" and "退款" in ps:
                filtered.append(o)
            elif status_filter == "success" and ("成功" in ps or "已完成" in ps):
                filtered.append(o)
            elif status_filter == "closed" and ("关闭" in ps or "取消" in ps):
                filtered.append(o)
        tbl.setRowCount(0)
        tbl.setRowCount(len(filtered))
        from PyQt6.QtWidgets import QCheckBox
        from ui_tab_order_mgmt import _on_order_detail_clicked
        for i, o in enumerate(filtered):
            tbl.setCellWidget(i, 0, QCheckBox())
            tbl.setItem(i, 1, QTableWidgetItem(str(o.get("orderId") or "")))
            tbl.setItem(i, 2, QTableWidgetItem(str(o.get("tradeTimeStr") or "")))
            tbl.setItem(i, 3, QTableWidgetItem(str(o.get("itemId") or "")))
            tbl.setItem(i, 4, QTableWidgetItem(str(o.get("shopName") or "")))
            title = (o.get("title") or "")[:80]
            if len(o.get("title") or "") > 80:
                title += "..."
            title_item = QTableWidgetItem(title)
            title_item.setForeground(QBrush(QColor(0, 0, 238)))
            f = title_item.font()
            f.setUnderline(True)
            title_item.setFont(f)
            title_item.setToolTip("双击打开商品链接")
            tbl.setItem(i, 5, title_item)
            src_id = str(o.get("sourceItemId") or "-").strip()
            src_item = QTableWidgetItem(src_id if src_id else "-")
            if src_id and src_id != "-":
                src_item.setForeground(QBrush(QColor(0, 0, 238)))
                f = src_item.font()
                f.setUnderline(True)
                src_item.setFont(f)
                src_item.setToolTip("双击打开上家商品链接")
            tbl.setItem(i, 6, src_item)
            tbl.setItem(i, 7, QTableWidgetItem(str(o.get("amount") or "")))
            tbl.setItem(i, 8, QTableWidgetItem("1"))
            tbl.setItem(i, 9, QTableWidgetItem(str(o.get("payStatusStr") or "")))
            tbl.setItem(i, 10, QTableWidgetItem(str(o.get("amount") or "")))
            btn = QPushButton("详情")
            btn.setStyleSheet("QPushButton { padding: 2px 8px; }")
            btn.clicked.connect(lambda checked, o=o: _on_order_detail_clicked(self, o))
            tbl.setCellWidget(i, 11, btn)
        if getattr(self, "order_mgmt_btn_prev", None):
            self.order_mgmt_btn_prev.setEnabled(page_no > 1)
        if getattr(self, "order_mgmt_btn_next", None):
            self.order_mgmt_btn_next.setEnabled(self.order_mgmt_has_next)
        if getattr(self, "order_mgmt_lbl_page", None):
            self.order_mgmt_lbl_page.setText(f"第 {page_no} 页" + (" (有下一页)" if self.order_mgmt_has_next else " (末页)"))
        if log:
            log.append(f"已加载 {len(orders)} 条，本页筛选后 {len(filtered)} 条。")

    def _fetch_bought_list_for_bought_mgmt(self, page_no: int):
        """已买商品页：在 IM 页面内 POST mtop.idle.web.trade.bought.list，结果写库并刷新表格。"""
        v = self._current_webview()
        if not v or not v.page():
            if getattr(self, "bought_mgmt_log", None):
                self.bought_mgmt_log.append("获取失败: 无可用页面，请保持在 IM 聊天页。")
            return
        cookie_dict = self._get_current_user_cookie_dict()
        url, body_str = build_bought_list_request(cookie_dict, page_no=page_no)
        if not url or not body_str:
            if getattr(self, "bought_mgmt_log", None):
                self.bought_mgmt_log.append("获取失败: Cookie 中缺少 _m_h5_tk，请先登录后点「获取 Cookie」。")
            return
        if getattr(self, "bought_mgmt_log", None):
            self.bought_mgmt_log.append("正在拉取已买商品 第 %d 页…" % page_no)
        url_esc = json.dumps(url)
        body_esc = json.dumps(body_str)
        script = (
            "window.__xianyuBoughtListJson = null;"
            "fetch(" + url_esc + ", { method: 'POST', body: " + body_esc + ", "
            "headers: { 'Content-Type': 'application/x-www-form-urlencoded' }, credentials: 'include' })"
            ".then(function(r){ return r.text(); })"
            ".then(function(t){ window.__xianyuBoughtListJson = t; })"
            ".catch(function(){ window.__xianyuBoughtListJson = '__ERROR__'; });"
        )
        v.page().runJavaScript(script, lambda _: None)
        poll_interval_ms = 350
        max_attempts = 45

        def poll(attempt=0):
            if attempt >= max_attempts:
                if getattr(self, "bought_mgmt_log", None):
                    self.bought_mgmt_log.append("请求超时，请确认 IM 页已登录后重试。")
                return
            def on_val(val):
                if val is None or (isinstance(val, str) and val == ""):
                    QTimer.singleShot(poll_interval_ms, lambda: poll(attempt + 1))
                    return
                if val == "__ERROR__":
                    if getattr(self, "bought_mgmt_log", None):
                        self.bought_mgmt_log.append("获取失败: 网络或跨域错误，请确认在 IM 页使用。")
                    return
                try:
                    res = _parse_bought_list_response(val)
                    QTimer.singleShot(0, lambda: self._on_bought_mgmt_bought_result(res, page_no))
                except Exception as e:
                    if getattr(self, "bought_mgmt_log", None):
                        self.bought_mgmt_log.append("解析失败: %s" % e)
            if v and v.page():
                v.page().runJavaScript("window.__xianyuBoughtListJson", on_val)
        QTimer.singleShot(poll_interval_ms, lambda: poll(0))

    def _on_bought_mgmt_bought_result(self, result: dict, page_no: int):
        """已买商品页：接口返回后写库并刷新表格。同步模式下累积全部页再一次性写库。"""
        log = getattr(self, "bought_mgmt_log", None)
        if not result.get("success"):
            if getattr(self, "bought_mgmt_sync_mode", False):
                setattr(self, "bought_mgmt_sync_mode", False)
                setattr(self, "bought_mgmt_sync_buffer", [])
            msg = result.get("error") or "未知错误"
            if log:
                log.append("拉取失败: %s" % msg)
            return
        orders = result.get("orders") or []
        user_key = (self._get_order_mgmt_user_key() or "").strip()
        if not user_key and log:
            log.append("无法写入: 未获取到当前用户 key。")
            return
        is_last = result.get("isLastPage", True)
        if getattr(self, "bought_mgmt_sync_mode", False):
            buf = getattr(self, "bought_mgmt_sync_buffer", []) or []
            buf_ids = {str(o.get("orderId") or "") for o in buf}
            new_orders = [o for o in orders if str(o.get("orderId") or "").strip() and str(o.get("orderId") or "").strip() not in buf_ids]
            buf.extend(new_orders)
            setattr(self, "bought_mgmt_sync_buffer", buf)
            if log:
                log.append("第 %d 页拉取 %d 条（新增 %d），累计 %d 条。" % (page_no, len(orders), len(new_orders), len(buf)))
            # 结束条件：接口返回末页 / 本页无数据 / 本页全是重复（接口循环） / 有 totalPage 且当前页>=总页数 / 达到最大页数
            total_page = result.get("totalPage")
            if total_page is not None and total_page > 0 and page_no >= total_page:
                is_last = True
                if log:
                    log.append("接口返回总页数 %d，当前第 %d 页，结束拉取。" % (total_page, page_no))
            if not orders:
                is_last = True
            elif orders and not new_orders:
                is_last = True
                if log:
                    log.append("本页数据与已拉取重复，视为末页并停止。")
            elif page_no >= 150:
                is_last = True
                if log:
                    log.append("已达最大页数 150，停止拉取（若未拉全可再次点击同步）。")
            if not is_last:
                QTimer.singleShot(80, lambda: self._fetch_bought_list_for_bought_mgmt(page_no + 1))
                return
            setattr(self, "bought_mgmt_sync_mode", False)
            setattr(self, "bought_mgmt_sync_buffer", [])
            orders = buf
        try:
            db = getattr(self, "get_current_db", lambda: None)()
            if db and user_key and callable(getattr(db, "save_bought_orders", None)):
                db.save_bought_orders(user_key, orders)
                if log:
                    log.append("已保存 %d 条已买订单到数据库。" % len(orders))
        except Exception as e:
            if log:
                log.append("写库失败: %s" % e)
            return
        self._load_bought_mgmt_from_db(user_key_override=user_key)

    def _fetch_buy_order_via_page_fetch(self, url: str, body_str: str, page_no: int, append: bool, warmup_url: str = None):
        """我买到：在浏览器页面内 POST fetch（mtop.idle.web.trade.bought.list），带完整 Cookie。
        若提供 warmup_url（与「我卖出」同域的 GET URL），先请求一次以预热 h5api 令牌，再发我买到 POST，与「我卖出」接口模式一致。"""
        v = self._current_webview()
        if not v or not v.page():
            self.order_list_result.setText("获取失败: 无可用页面，请保持在 IM 聊天页。")
            self.order_list_next_btn.setEnabled(False)
            return
        url_esc = json.dumps(url)
        body_esc = json.dumps(body_str)
        # 与「我卖出」同模式：先 GET warmup_url（h5api 我卖出）让浏览器带上/拿到令牌，再 POST 我买到
        if warmup_url:
            warmup_esc = json.dumps(warmup_url)
            script = (
                "window.__xianyuOrderListJson = null;"
                "fetch(" + warmup_esc + ", { credentials: 'include' }).then(function(){ "
                "return fetch(" + url_esc + ", {"
                "  method: 'POST',"
                "  body: " + body_esc + ","
                "  headers: { 'Content-Type': 'application/x-www-form-urlencoded' },"
                "  credentials: 'include'"
                "}).then(function(r){ return r.text(); }); }).then(function(t){ window.__xianyuOrderListJson = t || ''; }).catch(function(){ window.__xianyuOrderListJson = '__ERROR__'; });"
            )
        else:
            script = (
                "window.__xianyuOrderListJson = null;"
                "fetch(" + url_esc + ", {"
                "  method: 'POST',"
                "  body: " + body_esc + ","
                "  headers: { 'Content-Type': 'application/x-www-form-urlencoded' },"
                "  credentials: 'include'"
                "}).then(function(r){ return r.text(); })"
                ".then(function(t){ window.__xianyuOrderListJson = t; })"
                ".catch(function(){ window.__xianyuOrderListJson = '__ERROR__'; });"
            )
        v.page().runJavaScript(script, lambda _: None)
        poll_interval_ms = 350
        max_attempts = 45

        def poll(attempt=0):
            if attempt >= max_attempts:
                self._log("订单列表 我买到 页面 fetch 超时")
                self.order_list_result.setText("获取失败: 请求超时，请确认 IM 页已登录后重试。")
                self.order_list_next_btn.setEnabled(False)
                return
            def on_val(val):
                if val is None or (isinstance(val, str) and val == ""):
                    QTimer.singleShot(poll_interval_ms, lambda: poll(attempt + 1))
                    return
                if val == "__ERROR__":
                    self._log("订单列表 我买到 页面 fetch 网络错误")
                    self.order_list_result.setText("获取失败: 网络或跨域错误，请确认在 IM 页使用。")
                    self.order_list_next_btn.setEnabled(False)
                    return
                result = _parse_buy_order_mtop_response(val)
                self._on_order_list_result(result, append=append)
            if v and v.page():
                v.page().runJavaScript("window.__xianyuOrderListJson", on_val)
        QTimer.singleShot(poll_interval_ms, lambda: poll(0))

    def _fetch_order_list_via_browser(self, table_code: str, page_no: int, append: bool, after_done=None):
        """当前页为 alimebot 时：拦截页面的 XHR（订单接口是 React 用 XHR 发的），
        模拟点击「我买到」/「我卖出」，由页面发起请求，我们只捕获 customTable 的响应。
        after_done: 可选，请求结束（成功/失败/超时）后调用的无参回调。
        """
        from PyQt6.QtCore import QTimer
        def _done():
            if after_done:
                try:
                    after_done()
                except Exception:
                    pass
        tab_text = "我买到" if table_code == "buy_order" else "我卖出"
        tab_esc = tab_text.replace("\\", "\\\\").replace("'", "\\'")
        tc_esc = table_code.replace("'", "\\'")  # buy_order 或 sell_order，用于只捕获目标接口
        # 1) 拦截 XMLHttpRequest，只捕获 URL 含 customTable 且含当前 tableCode 的响应（每次用 window.__xianyuWantTableCode）
        # 2) 先点另一 tab 再点目标 tab，触发页面用 XHR 请求 customTable
        other_esc = ("我卖出" if table_code == "buy_order" else "我买到").replace("'", "\\'")
        script = (
            "window.__xianyuOrderListResult='__PENDING__';"
            "window.__xianyuOrderListDebug='';"
            "window.__xianyuWantTableCode='" + tc_esc + "';"
            "if(!window.__xianyuXHRWrapped){"
            "  var O=window.XMLHttpRequest;"
            "  window.XMLHttpRequest=function(){"
            "    var x=new O();"
            "    var oopen=x.open;"
            "    x.open=function(m,u){ x._u=(u||''); return oopen.apply(this,arguments); };"
            "    var osend=x.send;"
            "    x.send=function(){"
            "      if(x._u&&x._u.indexOf('customTable')!==-1){"
            "        x.addEventListener('load',function(){"
            "          if(x.readyState===4&&window.__xianyuWantTableCode&&x._u.indexOf(window.__xianyuWantTableCode)!==-1) window.__xianyuOrderListResult=x.responseText;"
            "        });"
            "      }"
            "      return osend.apply(this,arguments);"
            "    };"
            "    return x;"
            "  };"
            "  window.__xianyuXHRWrapped=1;"
            "}"
            "var other='" + other_esc + "';"
            "var target='" + tab_esc + "';"
            "function clickTab(t){"
            "  var all=document.querySelectorAll('*');"
            "  for(var i=0;i<all.length;i++){"
            "    var el=all[i], txt=(el.textContent||'').trim();"
            "    if(txt===t){ el.click(); return true; }"
            "  }"
            "  for(var i=0;i<all.length;i++){"
            "    var el=all[i], txt=(el.textContent||'').trim();"
            "    if(txt.indexOf(t)!==-1 && txt.length<80 && (el.offsetWidth>0||el.offsetHeight>0)){ el.click(); return true; }"
            "  }"
            "  return false;"
            "}"
            "var c1=clickTab(other);"
            "window.__xianyuOrderListDebug='other:'+(c1?'ok':'no');"
            "setTimeout(function(){"
            "  var c2=clickTab(target);"
            "  window.__xianyuOrderListDebug+='; target:'+(c2?'ok':'no');"
            "}, 400);"
        )
        self._log(f"订单列表 拦截页面 XHR 并模拟点击「{tab_text}」，由页面发起请求")
        max_attempts = 12
        poll_interval_ms = 500
        def poll_result(attempt=0):
            if attempt >= max_attempts:
                def on_debug(debug_val):
                    debug_str = (debug_val or "") if debug_val else ""
                    self._log("订单列表 浏览器内请求 超时（约 {} 秒无结果） 调试: {}".format(
                        (max_attempts * poll_interval_ms) // 1000, debug_str or "无"))
                    self.order_list_result.setText(
                        "获取失败: 浏览器内请求超时。\n\n若调试显示 target:no，请确认当前页是订单/消息页且已完全加载后再点「我买到」或「我卖出」。")
                    self.order_list_next_btn.setEnabled(False)
                    _done()
                w = self._current_webview()
                if w and w.page():
                    w.page().runJavaScript("window.__xianyuOrderListDebug || ''", on_debug)
                else:
                    _done()
                return
            def on_read(val):
                if val is None or (isinstance(val, str) and val == "__PENDING__"):
                    next_attempt = attempt + 1
                    QTimer.singleShot(poll_interval_ms, lambda n=next_attempt: poll_result(n))
                    return
                on_js_result(val)
            w = self._current_webview()
            if w and w.page():
                w.page().runJavaScript("window.__xianyuOrderListResult", on_read)
        def on_js_result(result):
            if result is None:
                self._log("订单列表 浏览器内请求 返回为空")
                self.order_list_result.setText("获取失败: 浏览器内请求返回为空（请确保当前页为订单/消息页）")
                self.order_list_next_btn.setEnabled(False)
                _done()
                return
            text = str(result)
            self._log(f"订单列表 浏览器内 收到响应 长度={len(text)}")
            try:
                j = json.loads(text)
            except Exception as e:
                self._log(f"订单列表 浏览器内 解析失败: {e} | 前200字: {text[:200]}")
                self.order_list_result.setText(f"获取失败: 响应非 JSON | 前200字: {(text or '')[:200]}")
                self.order_list_next_btn.setEnabled(False)
                _done()
                return
            if not j.get("success"):
                msg = j.get("msgInfo") or j.get("msgCode") or str(j)[:200]
                self._log(f"订单列表 浏览器内 接口失败: {msg}")
                self.order_list_result.setText(f"获取失败: {msg}")
                self.order_list_next_btn.setEnabled(False)
                _done()
                return
            data = j.get("data") or {}
            raw_list = data.get("data") or []
            is_last = data.get("isLastPage", True)
            orders = []
            for row in raw_list:
                children = row.get("childOrders") or []
                if not children:
                    orders.append({
                        "orderId": str(row.get("id") or row.get("idStr") or ""),
                        "title": row.get("title") or "",
                        "shopName": row.get("shopName") or "",
                        "price": row.get("price"),
                        "amount": row.get("amount"),
                        "payStatusStr": row.get("payStatusStr") or "",
                        "tradeTimeStr": row.get("tradeTimeStr") or "",
                    })
                    continue
                for c in children:
                    orders.append({
                        "orderId": str(c.get("id") or c.get("idStr") or ""),
                        "title": c.get("title") or "",
                        "shopName": c.get("shopName") or row.get("shopName") or "",
                        "price": c.get("price"),
                        "amount": c.get("amount"),
                        "payStatusStr": c.get("payStatusStr") or "",
                        "tradeTimeStr": c.get("tradeTimeStr") or "",
                    })
            self.order_list_has_next = not is_last
            self.order_list_next_btn.setEnabled(self.order_list_has_next)
            self._on_order_list_result({"success": True, "orders": orders, "isLastPage": is_last, "tableCode": table_code}, append=append)
            _done()
        w = self._current_webview()
        if w and w.page():
            w.page().runJavaScript(script, lambda _: QTimer.singleShot(500, lambda: poll_result(0)))

    def _fetch_order_list_next_page(self):
        """订单列表下一页（执行前先从网页取最新 Cookie）"""
        def after():
            if not self._need_cookie():
                return
            self._fetch_order_list_next_page_do()
        self._get_web_cookie_then(after)

    def _fetch_order_list_next_page_do(self):
        tc = self.order_list_table_code
        if not tc:
            QMessageBox.information(self, "提示", "请先点击「我买到」或「我卖出」")
            return
        if not self.order_list_has_next:
            QMessageBox.information(self, "提示", "当前已是最后一页")
            return
        self.order_list_page += 1
        label = "我买到" if tc == "buy_order" else "我卖出"
        self.order_list_result.setText(self.order_list_result.toPlainText() + "\n\n正在加载第 " + str(self.order_list_page) + " 页...")

        if tc == "sell_order":
            self._log(f"订单列表 下一页 我卖出 由页面 fetch page={self.order_list_page}")
            url = build_sell_order_mtop_url(self.cookie_dict, page_no=self.order_list_page)
            if not url:
                self.order_list_result.setText(self.order_list_result.toPlainText() + "\n错误: 缺少 _m_h5_tk")
                return
            self._fetch_sell_order_via_page_fetch(url, page_no=self.order_list_page, append=True)
            return

        if tc == "buy_order":
            self._log(f"订单列表 下一页 我买到 由页面 fetch page={self.order_list_page}（同我卖出模式预热）")
            sell_url = build_sell_order_mtop_url(self.cookie_dict, page_no=self.order_list_page)
            url, body_str = build_buy_order_mtop_request(self.cookie_dict, page_no=self.order_list_page)
            if not url or not body_str:
                self.order_list_result.setText(self.order_list_result.toPlainText() + "\n错误: 缺少 _m_h5_tk")
                return
            self._fetch_buy_order_via_page_fetch(url, body_str, page_no=self.order_list_page, append=True, warmup_url=sell_url)
            return

        v = self._current_webview()
        current_host = (v.url().host() or "").lower() if v else ""
        if "alimebot.goofish.com" in current_host:
            self._log(f"订单列表 下一页 使用浏览器内请求 tableCode={tc} page={self.order_list_page}")
            self._fetch_order_list_via_browser(tc, self.order_list_page, append=True)
            return
        self._log(f"订单列表 开始 tableCode={tc} page={self.order_list_page}")
        try:
            result = asyncio.run(do_fetch_order_list(
                self.cookie_str, self.cookie_dict, tc, page_no=self.order_list_page, page_size=10
            ))
            self._on_order_list_result(result, append=True)
        except Exception as e:
            self._log(f"订单列表 异常: {type(e).__name__}: {e}")
            self.order_list_result.setText(self.order_list_result.toPlainText() + "\n错误: " + str(e))

    def _fetch_shop_item_list(self):
        """获取店铺商品列表（执行前先从网页取最新 Cookie）"""
        def after():
            if not self._need_cookie():
                return
            self._fetch_shop_item_list_do()
        self._get_web_cookie_then(after)

    def _fetch_shop_item_list_do(self):
        user_arg = self.shop_user_input.text().strip()
        user_id = self._extract_user_id(user_arg)
        if not user_id:
            QMessageBox.warning(self, "提示", "请输入有效的用户 ID 或店铺 URL（如 https://www.goofish.com/personal?userId=2221001773585）")
            return
        self.shop_result.setText("正在获取店铺商品列表（支持完整分页）...")
        self._log(f"店铺商品列表 开始 userId={user_id} 调用 mtop.idle.web.xyh.item.list（完整分页）")
        self.btn_shop_list.setEnabled(False)

        # 后台线程执行请求；用 Qt 信号把日志/结果/错误发到主线程（比 QTimer 更可靠）
        def thread_log(msg):
            self.shop_list_log_msg.emit(msg)

        raw_max = self.shop_max_count_input.text().strip()
        try:
            max_count = int(raw_max) if raw_max else 0
            if max_count < 0:
                max_count = 0
        except ValueError:
            max_count = 0

        def run():
            try:
                async def _fetch():
                    return await do_fetch_shop_item_list(user_id, self.cookie_str, log_callback=thread_log, max_count=max_count)
                # 整体 65 秒超时，避免无限挂起
                result = asyncio.run(asyncio.wait_for(_fetch(), timeout=65.0))
                self.shop_list_finished.emit(result, user_id)
            except asyncio.TimeoutError:
                self.shop_list_failed.emit(TimeoutError("请求超时（65秒），请检查网络或重试"))
            except Exception as e:
                self.shop_list_failed.emit(e)

        threading.Thread(target=run, daemon=True).start()

        # 兜底：90 秒后若仍显示「正在获取」则恢复按钮并提示
        def on_timeout():
            if not self.btn_shop_list.isEnabled() and "正在获取" in (self.shop_result.toPlainText() or ""):
                self._log("店铺商品列表 请求超时，请检查网络或重试")
                self.shop_result.setText("请求超时，请检查网络或重试。")
                self.btn_shop_list.setEnabled(True)
        QTimer.singleShot(90000, on_timeout)

    def _on_shop_item_list_result_async(self, result, user_id):
        """主线程：异步获取完成后更新 UI"""
        self._on_shop_item_list_result(result, user_id)
        self.btn_shop_list.setEnabled(True)

    def _on_shop_item_list_error_async(self, e):
        """主线程：异步获取异常时更新 UI"""
        self._log(f"店铺商品列表 异常: {type(e).__name__}: {e}")
        self.shop_result.setText(f"错误: {str(e)}")
        self.btn_shop_list.setEnabled(True)

    def _on_order_list_result(self, result, append=False, debug_raw_info=None):
        """处理订单列表 API 结果。debug_raw_info 为功能区我卖出拉取时的调试信息（首条字段等）。"""
        self._log(f"订单列表 原始响应 success={result.get('success')} error={result.get('error')}")
        self.order_list_has_next = result.get("isLastPage", True) is False
        self.order_list_next_btn.setEnabled(self.order_list_has_next)
        if result.get("success"):
            orders = result.get("orders", [])
            label = "我买到" if result.get("tableCode") == "buy_order" else "我卖出"
            if not orders and not append:
                self.order_list_result.setText("暂无订单")
                self._log("订单列表 无数据")
                return
            if append:
                old_text = self.order_list_result.toPlainText()
                old_text = old_text.replace("\n\n正在加载第 " + str(self.order_list_page) + " 页...", "").strip()
                lines = ["--- 第 " + str(self.order_list_page) + " 页 ---"]
                for i, o in enumerate(orders, 1):
                    title = (o.get("title") or "")[:45]
                    if len(o.get("title") or "") > 45:
                        title += "..."
                    lines.append(f"{i}. [{o.get('orderId')}] {o.get('shopName')} | {title}")
                    lines.append(f"   ¥{o.get('amount')} | {o.get('payStatusStr')} | {o.get('tradeTimeStr')}")
                self.order_list_result.setText(old_text + "\n\n" + "\n".join(lines))
            else:
                lines = [f"{label} 共 {len(orders)} 条（第 1 页）", ""]
                for i, o in enumerate(orders, 1):
                    title = (o.get("title") or "")[:45]
                    if len(o.get("title") or "") > 45:
                        title += "..."
                    lines.append(f"{i}. [{o.get('orderId')}] {o.get('shopName')} | {title}")
                    lines.append(f"   ¥{o.get('amount')} | {o.get('payStatusStr')} | {o.get('tradeTimeStr')}")
                if debug_raw_info:
                    keys = debug_raw_info.get("first_item_keys") or []
                    lines.append("")
                    lines.append("【接口返回字段】首条订单: " + ", ".join(keys))
                    lines.append("完整响应已保存至: " + (debug_raw_info.get("raw_saved_path") or "sell_order_raw_response.json"))
                self.order_list_result.setText("\n".join(lines))
            self._log(f"订单列表 成功 本页 {len(orders)} 条，hasNext={self.order_list_has_next}")
        else:
            err = result.get("error", "未知")
            self._log(f"订单列表 失败: {err}")
            if not append:
                if result.get("tableCode") == "sell_order":
                    hint = "获取失败: " + err
                    if "SESSION" in err.upper() or "Session" in err or "过期" in err:
                        hint += "\n\n提示: Session 过期多为 Cookie 未完整同步（含 HttpOnly）。请先切换到「IM聊天」页，按 F5 或点地址栏刷新，等页面加载完后再点「我卖出」；或重新扫码登录后重试。"
                    else:
                        hint += "\n\n提示: 「我卖出」需网页端 Cookie（含 _m_h5_tk），请先在 www.goofish.com 登录后点「获取 Cookie」。"
                    self.order_list_result.setText(hint)
                else:
                    # 我买到：令牌为空多为未在本次会话访问过订单相关页，h5api 未下发/未携带 _m_h5_tk
                    hint = f"获取失败: {err}"
                    if "TOKEN_EMPTY" in (err or "").upper() or "令牌为空" in (err or ""):
                        hint += "\n\n提示: 接口要求「订单令牌」，通常需先让浏览器访问一次订单相关页再请求。请任选其一：\n"
                        hint += "1) 在左侧浏览器中手动点开一次「我买到」或订单页（或访问 alimebot.goofish.com 订单页），再回到 IM 页点「获取 Cookie」后重新点「我买到」；\n"
                        hint += "2) 在 IM 页按 F5 刷新，等页面加载完成后点「获取 Cookie」再试。"
                    else:
                        hint += "\n\n提示: 请先在浏览器中打开 alimebot.goofish.com（订单/消息页）或刷新 IM 页后点击「获取 Cookie」再试。"
                    self.order_list_result.setText(hint)
            self.order_list_next_btn.setEnabled(False)

    def _on_shop_item_list_result(self, result, user_id):
        """处理店铺商品列表 API 结果"""
        self._log(f"店铺商品列表 原始响应 success={result.get('success')} error={result.get('error')}")
        if result.get("success"):
            items = result.get("items", [])
            self._shop_items = items  # 供「一键复制全店」使用
            group_used = result.get("group_used") or "全部"
            if not items:
                self.shop_result.setText("该店铺暂无商品或获取为空")
                self._log("店铺商品列表 无商品")
                return
            lines = [f"共 {len(items)} 个商品（{group_used}，userId={user_id}）", ""]
            for i, it in enumerate(items, 1):
                item_id = it.get("itemId", "")
                title = (it.get("title", "") or "")[:50]
                if len(it.get("title", "") or "") > 50:
                    title += "..."
                price = it.get("price", "")
                lines.append(f"{i}. [{item_id}] {title}  ¥{price}")
                lines.append(f"   https://www.goofish.com/item?id={item_id}")
            self.shop_result.setText("\n".join(lines))
            self._log(f"店铺商品列表 获取成功 共 {len(items)} 个（分组：{group_used}）")
        else:
            err = result.get("error", "未知")
            self._log(f"店铺商品列表 失败: {err}")
            self.shop_result.setText(f"获取失败: {err}")

    def _copy_whole_shop_and_publish(self):
        """一键复制全店：将最近一次「获取店铺商品列表」得到的商品逐个采集并发布到我的店铺。"""
        def after():
            if not self._need_cookie():
                return
            items = getattr(self, "_shop_items", []) or []
            if not items:
                QMessageBox.warning(self, "提示", "请先点击「获取店铺商品列表」获取要复制的店铺商品，再点「一键复制全店」。")
                return
            total = len(items)
            self._log(f"一键复制全店 开始 共 {total} 个商品")
            self.shop_result.setText(self.shop_result.toPlainText() + f"\n\n一键复制全店: 共 {total} 个，开始逐个采集发布…")
            _copy_shop_publish_next(0, total, [], [])

        def _copy_shop_publish_next(index, total, success_ids, fail_list):
            shop_items = getattr(self, "_shop_items", [])
            if index >= total or index >= len(shop_items):
                succ = len(success_ids)
                fail = len(fail_list)
                msg = f"一键复制全店完成\n成功: {succ} 个\n失败: {fail} 个"
                if fail_list:
                    msg += "\n失败商品ID: " + ", ".join(fail_list[:10])
                    if fail > 10:
                        msg += f" 等{fail}个"
                self.shop_result.setText(self.shop_result.toPlainText() + "\n\n" + msg)
                self._log(f"一键复制全店 结束 成功={succ} 失败={fail}")
                return
            item = shop_items[index]
            item_id = str(item.get("itemId") or "").strip()
            if not item_id:
                QTimer.singleShot(50, lambda: _copy_shop_publish_next(index + 1, total, success_ids, fail_list))
                return
            self.shop_result.setText(self.shop_result.toPlainText().rsplit("\n\n", 1)[0] + f"\n\n一键复制全店: 正在处理 {index + 1}/{total} [{item_id}]…")
            self._log(f"一键复制全店 {index + 1}/{total} 采集 item_id={item_id}")

            try:
                from fetch_item_detail import fetch_item_detail_with_fallback
                from publish_1688item import build_publish_data, build_publish_request, parse_publish_response

                detail_result = fetch_item_detail_with_fallback(
                    item_id, self.cookie_str, main_window=self, log_fn=self._log
                )
                if not detail_result.get("success"):
                    err = detail_result.get("error", "未知")
                    self._log(f"一键复制全店 [{item_id}] 采集失败: {err}")
                    fail_list.append(item_id)
                    QTimer.singleShot(50, lambda: _copy_shop_publish_next(index + 1, total, success_ids, fail_list))
                    return
                d = detail_result.get("data", {})
                image_urls = d.get("imageUrls") or ([d.get("mainPic")] if d.get("mainPic") else [])
                if not image_urls:
                    self._log(f"一键复制全店 [{item_id}] 无可用图片，跳过")
                    fail_list.append(item_id)
                    QTimer.singleShot(50, lambda: _copy_shop_publish_next(index + 1, total, success_ids, fail_list))
                    return
                title = d.get("title") or "采集商品"
                desc = d.get("desc") or title
                try:
                    price = float(d.get("price") or 1)
                except (TypeError, ValueError):
                    price = 1.0
                try:
                    orig = float(d.get("maxPrice") or d.get("price") or price)
                except (TypeError, ValueError):
                    orig = None
                use_source_addr = getattr(self, "use_source_addr_cb", None) and self.use_source_addr_cb.isChecked()
                addr_for_publish = d.get("itemAddrDTO") if use_source_addr else None
                data_obj = build_publish_data(
                    title=title,
                    desc=desc,
                    price_yuan=price,
                    image_urls=image_urls,
                    orig_price_yuan=orig,
                    cat=d.get("itemCatDTO"),
                    addr=addr_for_publish,
                    idle_item_sku_list=d.get("rawIdleItemSkuForPublish"),
                    item_properties=d.get("publishItemProperties"),
                    item_sku_list=d.get("publishItemSkuList"),
                    item_post_fee_dto=d.get("itemPostFeeDTO"),
                )
                url, body_str = build_publish_request(self.cookie_dict, data_obj)
                if not url or body_str is None:
                    self._log(f"一键复制全店 [{item_id}] 缺少 _m_h5_tk，跳过")
                    fail_list.append(item_id)
                    QTimer.singleShot(50, lambda: _copy_shop_publish_next(index + 1, total, success_ids, fail_list))
                    return
                def _on_one_publish_done(pub_result):
                    if pub_result.get("success"):
                        new_id = pub_result.get("item_id") or ""
                        success_ids.append(new_id or item_id)
                        self._log(f"一键复制全店 [{item_id}] 发布成功 -> {new_id}")
                    else:
                        fail_list.append(item_id)
                        err = pub_result.get("error", "") or ""
                        if err and "FAIL_SYS_ILLEGAL_ACCESS" in err and "非法请求" in err:
                            err = "FAIL_SYS_ILLEGAL_ACCESS::非法请求非本店商品 请来回切换店铺标签从新获取cookie"
                        self._log(f"一键复制全店 [{item_id}] 发布失败: {err}")
                    delay_ms = 100
                    QTimer.singleShot(delay_ms, lambda: _copy_shop_publish_next(index + 1, total, success_ids, fail_list))
                self._fetch_publish_via_page_fetch(url, body_str, _on_one_publish_done)
            except Exception as e:
                self._log(f"一键复制全店 [{item_id}] 异常: {type(e).__name__}: {e}")
                fail_list.append(item_id)
                QTimer.singleShot(50, lambda: _copy_shop_publish_next(index + 1, total, success_ids, fail_list))

        self._get_web_cookie_then(after)

    def _fetch_search_results(self):
        """搜索商品（执行前先从网页取最新 Cookie）"""
        def after():
            if not self._need_cookie():
                return
            keyword = self.search_keyword_input.text().strip()
            if not keyword:
                QMessageBox.warning(self, "提示", "请输入搜索关键词")
                return
            self.search_page = 1
            self.search_result.setText("正在搜索...")
            self._log(f"搜索 开始 keyword={keyword} page=1 调用 mtop.taobao.idlemtopsearch.pc.search")
            try:
                result = asyncio.run(do_fetch_search_results(keyword, 1, self.cookie_str))
                self._on_search_result(result, keyword)
            except Exception as e:
                self._log(f"搜索 异常: {type(e).__name__}: {e}")
                self.search_result.setText(f"错误: {str(e)}")
        self._get_web_cookie_then(after)

    def _fetch_search_next_page(self):
        """搜索下一页（执行前先从网页取最新 Cookie）"""
        def after():
            if not self._need_cookie():
                return
            keyword = self.search_keyword_input.text().strip()
            if not keyword:
                QMessageBox.warning(self, "提示", "请输入搜索关键词")
                return
            if not self.search_has_next:
                QMessageBox.information(self, "提示", "当前已是最后一页")
                return
            self.search_page += 1
            self.search_result.setText(f"正在加载第 {self.search_page} 页...")
            self._log(f"搜索 开始 keyword={keyword} page={self.search_page}")
            try:
                result = asyncio.run(do_fetch_search_results(keyword, self.search_page, self.cookie_str))
                self._on_search_result(result, keyword, append=True)
            except Exception as e:
                self._log(f"搜索 异常: {type(e).__name__}: {e}")
                self.search_result.setText(f"错误: {str(e)}")
        self._get_web_cookie_then(after)

    def _on_search_result(self, result, keyword, append=False):
        """处理搜索 API 结果"""
        self._log(f"搜索 原始响应 success={result.get('success')} error={result.get('error')}")
        if result.get("success"):
            items = result.get("items", [])
            has_next = result.get("hasNextPage", False)
            self.search_has_next = has_next
            self.search_next_btn.setEnabled(has_next)
            num_found = result.get("numFound", 0)
            if not items and not append:
                self.search_result.setText("未找到相关商品")
                self._log("搜索 无结果")
                return
            if append:
                old_text = self.search_result.toPlainText()
                start_num = (self.search_page - 1) * 30 + 1
                new_lines = []
                for i, it in enumerate(items, 1):
                    item_id = it.get("itemId", "")
                    title = (it.get("title", "") or "")[:50]
                    if len(it.get("title", "") or "") > 50:
                        title += "..."
                    price = it.get("price", "")
                    new_lines.append(f"{start_num + i - 1}. [{item_id}] {title}  ¥{price}")
                    new_lines.append(f"   https://www.goofish.com/item?id={item_id}")
                self.search_result.setText(old_text + "\n\n--- 第 " + str(self.search_page) + " 页 ---\n" + "\n".join(new_lines))
            else:
                lines = [f"共约 {num_found} 个结果 | 第 {self.search_page} 页（每页 30）", f"关键词: {keyword}", ""]
                for i, it in enumerate(items, 1):
                    item_id = it.get("itemId", "")
                    title = (it.get("title", "") or "")[:50]
                    if len(it.get("title", "") or "") > 50:
                        title += "..."
                    price = it.get("price", "")
                    lines.append(f"{i}. [{item_id}] {title}  ¥{price}")
                    lines.append(f"   https://www.goofish.com/item?id={item_id}")
                self.search_result.setText("\n".join(lines))
            self._log(f"搜索 成功 本页 {len(items)} 个，hasNext={has_next}")
        else:
            err = result.get("error", "未知")
            self._log(f"搜索 失败: {err}")
            self.search_result.setText(f"获取失败: {err}")
            self.search_next_btn.setEnabled(False)

    def _delete_item_by_id(self):
        """根据商品 id 删除（执行前先从网页取最新 Cookie，页面内 fetch com.taobao.idle.item.delete）"""
        def after():
            if not self._need_cookie():
                return
            item_arg = self.delete_item_input.text().strip()
            item_id = self._extract_item_id(item_arg)
            if not item_id:
                QMessageBox.warning(self, "提示", "请输入有效的商品 ID 或商品链接")
                return
            self.delete_result.setText("正在删除...")
            self._log(f"删除商品 开始 item_id={item_id} 使用页面 fetch com.taobao.idle.item.delete")
            url, body_str = build_delete_item_request(self.cookie_dict, item_id)
            if not url or not body_str:
                self._log("删除商品 缺少 _m_h5_tk，请先在 IM 页登录并点「获取 Cookie」")
                self.delete_result.setText("删除失败: Cookie 中缺少 _m_h5_tk，请先登录后点「获取 Cookie」。")
                return
            self._fetch_delete_via_page_fetch(url, body_str, item_id, self._on_delete_item_result)

        self._get_web_cookie_then(after)

    def _on_delete_item_result(self, result, item_id):
        """删除商品接口回调"""
        if result.get("success"):
            self._log(f"删除商品 成功 item_id={item_id}")
            self.delete_result.setText(f"删除成功\n商品ID: {item_id}")
        else:
            err = result.get("error", "未知")
            self._log(f"删除商品 失败: {err}")
            self.delete_result.setText(f"删除失败: {err}")

    def _test_create_session(self):
        """检测 (peerUserId, itemId) 能否创建会话：在 IM 页发 create，有 cid 则在售/可聊，无则可能下架。"""
        if not getattr(self, "test_peer_uid_input", None) or not getattr(self, "test_item_id_input", None):
            return
        peer = self.test_peer_uid_input.text().strip()
        item_id = self.test_item_id_input.text().strip()
        if not peer or not item_id:
            QMessageBox.warning(self, "提示", "请填写上家 uid (peerUserId) 和商品 id (itemId)，可从 IM 链接 im?itemId=xxx&peerUserId=xxx 复制。")
            return
        view = getattr(self, "_main_webview", None)
        if not view or not view.page():
            QMessageBox.warning(self, "提示", "请先打开 IM 聊天页（左侧点消息进入），再点「检测」。")
            return
        import json
        js = "try { window.__xianyu_test_create = %s; } catch(e) {}" % json.dumps({"peerUserId": peer, "itemId": item_id})
        view.page().runJavaScript(js, lambda _: None)
        self._waiting_create_test_result = True
        self._log("已发起「检测会话」peerUserId=%s itemId=%s，请稍候（约 5 秒内弹窗出结果）。" % (peer, item_id))

        def on_timeout():
            if getattr(self, "_waiting_create_test_result", False):
                self._waiting_create_test_result = False
                QMessageBox.information(self, "检测会话", "检测超时，未收到 create 响应。请确认 IM 页已打开且网络正常，或该链接无法创建会话（如商品已下架）。")
        QTimer.singleShot(8000, on_timeout)

    def _downshelf_item_by_id(self):
        """根据商品 id 下架（执行前先从网页取最新 Cookie，页面内 fetch mtop.taobao.idle.item.downshelf）"""
        def after():
            if not self._need_cookie():
                return
            item_arg = self.delete_item_input.text().strip()
            item_id = self._extract_item_id(item_arg)
            if not item_id:
                QMessageBox.warning(self, "提示", "请输入有效的商品 ID 或商品链接")
                return
            self.delete_result.setText("正在下架...")
            self._log(f"下架商品 开始 item_id={item_id} 使用页面 fetch mtop.taobao.idle.item.downshelf")
            url, body_str = build_downshelf_item_request(self.cookie_dict, item_id)
            if not url or not body_str:
                self._log("下架商品 缺少 _m_h5_tk，请先在 IM 页登录并点「获取 Cookie」")
                self.delete_result.setText("下架失败: Cookie 中缺少 _m_h5_tk，请先登录后点「获取 Cookie」。")
                return
            self._fetch_downshelf_via_page_fetch(url, body_str, item_id, self._on_downshelf_item_result)

        self._get_web_cookie_then(after)

    def _on_downshelf_item_result(self, result, item_id, raw_response=None):
        """下架商品接口回调；raw_response 为官方原始返回，便于对比上架"""
        if raw_response is not None:
            raw = (raw_response or "")[:500]
            if len((raw_response or "")) > 500:
                raw = raw + "...(截断)"
            self._log(f"下架 官方返回(原始): {raw}")
        if result.get("success"):
            self._log(f"下架商品 成功 item_id={item_id}")
            self.delete_result.setText(f"下架成功\n商品ID: {item_id}")
        else:
            err = result.get("error", "未知")
            self._log(f"下架商品 失败: {err}")
            self.delete_result.setText(f"下架失败: {err}")

    def _upshelf_item_by_id(self):
        """根据商品 id 上架（猜测接口 mtop.taobao.idle.item.upshelf；若失败可改 helpers 里 api 名为 onshelf 等再试）"""
        def after():
            if not self._need_cookie():
                return
            item_arg = self.delete_item_input.text().strip()
            item_id = self._extract_item_id(item_arg)
            if not item_id:
                QMessageBox.warning(self, "提示", "请输入有效的商品 ID 或商品链接")
                return
            self.delete_result.setText("正在上架...")
            self._log(f"上架商品 开始 item_id={item_id} 先试「与下架同 URL + body 参数」避免 CORS")
            url, body_str = build_upshelf_via_downshelf_request(self.cookie_dict, item_id, UPSHELF_VIA_DOWNSHELF_BODY_GUESSES[0] if UPSHELF_VIA_DOWNSHELF_BODY_GUESSES else None)
            if not url or not body_str:
                self._log("上架商品 缺少 _m_h5_tk，请先在 IM 页登录并点「获取 Cookie」")
                self.delete_result.setText("上架失败: Cookie 中缺少 _m_h5_tk，请先登录后点「获取 Cookie」。")
                return
            self._fetch_upshelf_via_page_fetch(url, body_str, item_id, lambda r, i, raw: self._on_upshelf_item_result(r, i, 0, 0, raw))

        self._get_web_cookie_then(after)

    def _on_upshelf_item_result(self, result, item_id, body_guess_index=0, api_guess_index=0, raw_response=None):
        """上架回调。同下架 URL 的 SUCCESS 视为假成功并排除，只信任其他接口的成功。"""
        raw = (raw_response or "")[:800]
        if len((raw_response or "")) > 800:
            raw = raw + "...(截断)"
        self._log(f"上架 官方返回(原始): {raw}")
        if result.get("success"):
            # 假成功排除：下架接口 mtop.taobao.idle.item.downshelf 返回的 SUCCESS 与下架完全一致，无法区分是否真的上架
            if raw_response and "mtop.taobao.idle.item.downshelf" in raw_response:
                self._log("上架 假成功已排除（同下架接口返回，无法区分上架/下架），继续尝试下一方案")
                result = {"success": False, "error": "假成功已排除(同下架接口)"}
            else:
                body_info = ""
                if body_guess_index < len(UPSHELF_VIA_DOWNSHELF_BODY_GUESSES):
                    body_info = f" 使用 body 猜测[{body_guess_index}] {UPSHELF_VIA_DOWNSHELF_BODY_GUESSES[body_guess_index]}"
                self._log(f"上架商品 解析为成功 item_id={item_id}{body_info}")
                self.delete_result.setText(f"上架成功\n商品ID: {item_id}")
                return
        err = result.get("error", "未知")
        self._log(f"上架 解析为失败: {err}")
        # 先试完「同 URL + 不同 body」
        if body_guess_index + 1 < len(UPSHELF_VIA_DOWNSHELF_BODY_GUESSES):
            next_body = UPSHELF_VIA_DOWNSHELF_BODY_GUESSES[body_guess_index + 1]
            self._log(f"上架 尝试同 URL 备用 body [{body_guess_index + 1}] {next_body}")
            self.delete_result.setText(f"上架中… 尝试备用 body {next_body}…")
            url, body_str = build_upshelf_via_downshelf_request(self.cookie_dict, item_id, next_body)
            if url and body_str:
                self._fetch_upshelf_via_page_fetch(url, body_str, item_id, lambda r, i, raw: self._on_upshelf_item_result(r, i, body_guess_index + 1, api_guess_index, raw))
                return
        # 再试「不同 URL」的 api 名（可能 CORS）
        in_api_phase = body_guess_index >= len(UPSHELF_VIA_DOWNSHELF_BODY_GUESSES)
        next_api_idx = (api_guess_index + 1) if in_api_phase else 0
        if next_api_idx < len(UPSHELF_API_GUESSES):
            next_api = UPSHELF_API_GUESSES[next_api_idx]
            self._log(f"上架 尝试备用接口 [{next_api_idx}] {next_api}")
            self.delete_result.setText(f"上架中… 尝试备用接口 {next_api}…")
            url, body_str = build_upshelf_item_request(self.cookie_dict, item_id, next_api)
            if url and body_str:
                self._fetch_upshelf_via_page_fetch(url, body_str, item_id, lambda r, i, raw: self._on_upshelf_item_result(r, i, len(UPSHELF_VIA_DOWNSHELF_BODY_GUESSES), next_api_idx, raw))
                return
        self._log(f"上架商品 全部方案均失败，最后错误: {err}")
        self.delete_result.setText(f"上架失败: {err}\n（已试「同 URL 多组 body」+ 多接口名，均不可用）")

    def _confirm_ship(self):
        """确认发货（执行前先从网页取最新 Cookie）"""
        def after():
            if not self._need_cookie():
                return
            order_id = self.order_input.text().strip()
            if not order_id:
                QMessageBox.warning(self, "提示", "请输入订单号")
                return
            self.ship_result.setText("正在发货（Python 直接请求，与 confirm_ship.py 相同）...")
            self._log(f"发货 开始 order_id={order_id} 使用 Python aiohttp")
            try:
                result = asyncio.run(do_confirm_ship(order_id, self.cookie_str))
                self._on_ship_result(result, order_id)
            except Exception as e:
                self._log(f"发货 异常: {type(e).__name__}: {e}")
                self.ship_result.setText(f"错误: {str(e)}")
        self._get_web_cookie_then(after)

    def _on_ship_result(self, result, order_id):
        """处理发货结果（来自 Python aiohttp，与 confirm_ship.py 相同）"""
        self._log(f"发货 原始响应 success={result.get('success')} error={result.get('error')}")
        if result.get("success"):
            self._log("发货 成功")
            self.ship_result.setText(f"发货成功\n订单号: {order_id}")
        else:
            err = result.get("error", "未知")
            self._log(f"发货 失败: {err}")
            self.ship_result.setText(f"发货失败: {err}")

    def _comment_test_publish(self):
        """留言测试：根据商品 ID 拉详情得卖家信息后，在 IM 页面内同源 fetch 发留言（与已买商品一致，避免 Session 过期）。"""
        def after():
            if not self._need_cookie():
                return
            item_arg = self.comment_item_input.text().strip()
            item_id = self._extract_item_id(item_arg)
            content = (self.comment_content_input.text() or "").strip() or "你好"
            if not item_id:
                QMessageBox.warning(self, "提示", "请输入有效的商品 ID 或链接")
                return
            self.comment_result.setText("正在获取商品详情…")
            self._log("留言测试 开始 根据商品ID拉详情再在 IM 页同源发留言 item_id=%s" % item_id)
            try:
                from fetch_item_detail import fetch_item_detail_with_fallback
                detail_result = fetch_item_detail_with_fallback(
                    item_id, self.cookie_str, main_window=self, log_fn=self._log
                )
                if not detail_result.get("success"):
                    err = detail_result.get("error", "未知")
                    self._log("留言测试 获取详情失败: %s" % err)
                    self.comment_result.setText("获取详情失败: %s" % err)
                    return
                d = detail_result.get("data", {})
                seller_id = d.get("sellerId")
                seller_nick = (d.get("sellerNick") or "").strip() or "卖家"
                title = (d.get("title") or "").strip()
                item_id_resolved = d.get("itemId") or item_id
                try:
                    item_id_int = int(item_id_resolved)
                except (TypeError, ValueError):
                    item_id_int = int(item_id)
                if seller_id is None:
                    self._log("留言测试 详情中无卖家 uid")
                    self.comment_result.setText("该商品详情中未包含卖家 uid，无法发留言。")
                    return
                seller_id_int = int(seller_id)
                self._log("留言测试 卖家 uid=%s 昵称=%s 发留言 content=%s" % (seller_id_int, seller_nick, content[:20]))
                v = self._current_webview()
                if not v or not v.page():
                    self._log("留言测试 无 IM 页面，请先打开 IM 聊天页")
                    self.comment_result.setText("无可用页面，请先打开 IM 聊天页后再试。")
                    return
                self.comment_result.setText("正在发送留言（IM 页同源请求）…")

                def on_cookie(cookie_dict):
                    url, body_str = build_comment_publish_request(
                        cookie_dict or {},
                        content=content,
                        item_id=item_id_int,
                        seller_id=seller_id_int,
                        seller_nick=seller_nick,
                        title=title,
                    )
                    if not url or not body_str:
                        self._log("留言测试 Cookie 中缺少 _m_h5_tk")
                        self.comment_result.setText("Cookie 中缺少 _m_h5_tk，请先登录后点「获取 Cookie」或保持在 IM 页。")
                        return
                    url_esc = json.dumps(url)
                    body_esc = json.dumps(body_str)
                    script = (
                        "window.__xianyuCommentPublishJson = null;"
                        "fetch(" + url_esc + ", { method: 'POST', body: " + body_esc + ", "
                        "headers: { 'Content-Type': 'application/x-www-form-urlencoded' }, credentials: 'include' })"
                        ".then(function(r){ return r.text(); })"
                        ".then(function(t){ window.__xianyuCommentPublishJson = t; })"
                        ".catch(function(){ window.__xianyuCommentPublishJson = '__ERROR__'; });"
                    )
                    v.page().runJavaScript(script, lambda _: None)
                    poll_interval_ms = 350
                    max_attempts = 45

                    def poll(attempt=0):
                        if attempt >= max_attempts:
                            self._log("留言测试 页面 fetch 超时")
                            self.comment_result.setText("请求超时，请确认 IM 页已登录后重试。")
                            return
                        def on_val(val):
                            if val is None or (isinstance(val, str) and val == ""):
                                QTimer.singleShot(poll_interval_ms, lambda: poll(attempt + 1))
                                return
                            if val == "__ERROR__":
                                self._log("留言测试 页面 fetch 网络错误")
                                self.comment_result.setText("网络或跨域错误，请确认在 IM 页使用。")
                                return
                            result = parse_comment_publish_response(val)
                            QTimer.singleShot(0, lambda: self._on_comment_result(result))
                        if v and v.page():
                            v.page().runJavaScript("window.__xianyuCommentPublishJson", on_val)
                    QTimer.singleShot(poll_interval_ms, lambda: poll(0))

                self._get_cookie_dict_from_webview(v, on_cookie)
            except Exception as e:
                self._log("留言测试 异常: %s" % (type(e).__name__, e))
                self.comment_result.setText("错误: %s" % str(e))
        self._get_web_cookie_then(after)

    def _on_comment_result(self, result):
        """处理留言发送结果"""
        self._log("留言测试 响应 success=%s" % result.get("success"))
        if result.get("success"):
            self._log("留言测试 成功")
            self.comment_result.setText("留言发送成功。")
        else:
            err = result.get("error", "未知")
            self._log("留言测试 失败: %s" % err)
            self.comment_result.setText("留言发送失败: %s" % err)

    def _edit_test_fetch_detail(self):
        """编辑商品测试：在 IM 页同源请求 editdetail，获取本店商品编辑数据。"""
        def after():
            if not self._need_cookie():
                return
            item_arg = self.edit_test_item_input.text().strip()
            item_id = self._extract_item_id(item_arg)
            if not item_id:
                QMessageBox.warning(self, "提示", "请输入有效的商品 ID（须为本店在售商品）")
                return
            v = self._current_webview()
            if not v or not v.page():
                self.edit_test_result.setText("无可用页面，请先打开 IM 聊天页后再试。")
                return
            self.edit_test_result.setText("正在获取编辑数据（IM 页同源）…")
            self._log("编辑商品测试 开始 item_id=%s editdetail" % item_id)

            def on_cookie(cookie_dict):
                url, body_str = build_idle_wx_editdetail_request(cookie_dict or {}, item_id)
                if not url or not body_str:
                    self.edit_test_result.setText("Cookie 中缺少 _m_h5_tk，请先登录后点「获取 Cookie」或保持在 IM 页。")
                    return
                url_esc = json.dumps(url)
                body_esc = json.dumps(body_str)
                script = (
                    "window.__xianyuEditDetailJson = null;"
                    "fetch(" + url_esc + ", { method: 'POST', body: " + body_esc + ", "
                    "headers: { 'Content-Type': 'application/x-www-form-urlencoded' }, credentials: 'include' })"
                    ".then(function(r){ return r.text(); })"
                    ".then(function(t){ window.__xianyuEditDetailJson = t; })"
                    ".catch(function(){ window.__xianyuEditDetailJson = '__ERROR__'; });"
                )
                v.page().runJavaScript(script, lambda _: None)
                poll_interval_ms = 350
                max_attempts = 45

                def poll(attempt=0):
                    if attempt >= max_attempts:
                        self.edit_test_result.setText("请求超时，请确认 IM 页已登录后重试。")
                        return
                    def on_val(val):
                        if val is None or (isinstance(val, str) and val == ""):
                            QTimer.singleShot(poll_interval_ms, lambda: poll(attempt + 1))
                            return
                        if val == "__ERROR__":
                            self.edit_test_result.setText("网络或跨域错误，请确认在 IM 页使用。")
                            return
                        QTimer.singleShot(0, lambda: self._on_edit_test_result(val))
                    if v and v.page():
                        v.page().runJavaScript("window.__xianyuEditDetailJson", on_val)
                QTimer.singleShot(poll_interval_ms, lambda: poll(0))

            self._get_cookie_dict_from_webview(v, on_cookie)
        self._get_web_cookie_then(after)

    def _rewrite_xianyu_edit_error(self, msg):
        """将闲鱼编辑接口返回的「小程序暂不支持」等文案替换为本系统提示。"""
        if not msg:
            return msg
        s = str(msg).replace("小程序暂不支持", "本系统不支持").replace("小程序不支持", "本系统不支持")
        return s

    def _on_edit_test_result(self, response_text: str):
        """解析 editdetail 响应：显示可读内容（标题、描述、价格等）并保存数据供提交编辑。若存在 _edit_test_dialog_callback 则仅回调不填功能区。"""
        try:
            j = json.loads(response_text)
        except Exception as e:
            err_msg = "解析响应失败: %s" % str(e)
            cb = getattr(self, "_edit_test_dialog_callback", None)
            if cb:
                setattr(self, "_edit_test_dialog_callback", None)
                try:
                    cb(False, err_msg)
                except Exception:
                    pass
                return
            self.edit_test_result.setText(err_msg)
            return
        ret = j.get("ret", [])
        if ret and "SUCCESS" in str(ret[0]):
            data = j.get("data", {})
            if isinstance(data, str):
                try:
                    data = json.loads(data)
                except Exception:
                    data = {}
            self._log("编辑商品测试 editdetail 成功")
            setattr(self, "_edit_test_last_data", data)
            cb = getattr(self, "_edit_test_dialog_callback", None)
            if cb:
                setattr(self, "_edit_test_dialog_callback", None)
                try:
                    cb(True, data)
                except Exception:
                    pass
                return
            # 解析可读内容并填入可编辑框
            text_dto = data.get("itemTextDTO") or {}
            title = (text_dto.get("title") or "").strip() or ""
            desc_full = (text_dto.get("desc") or "").strip() or ""
            price_dto = data.get("itemPriceDTO") or {}
            price_cent = price_dto.get("priceInCent") or price_dto.get("price") or 0
            try:
                price_yuan = int(price_cent) / 100.0
            except (TypeError, ValueError):
                price_yuan = 0
            imgs = data.get("imageInfoDOList") or []
            cat_dto = data.get("itemCatDTO") or {}
            cat_name = (cat_dto.get("catName") or "").strip() or "(无类目)"
            addr_dto = data.get("itemAddrDTO") or {}
            addr_parts = [addr_dto.get("city"), addr_dto.get("area"), addr_dto.get("poiName")]
            addr_str = " ".join(p for p in addr_parts if p) or "(无地址)"
            item_id = data.get("itemId") or ""
            # 填入可编辑框
            self.edit_test_title_input.setText(title)
            self.edit_test_desc_input.setPlainText(desc_full)
            self.edit_test_price_input.setText("%.2f" % price_yuan if price_yuan else "")
            orig_cent = price_dto.get("origPriceInCent") or price_dto.get("origPrice") or price_cent
            try:
                orig_yuan = int(orig_cent) / 100.0
            except (TypeError, ValueError):
                orig_yuan = 0
            self.edit_test_orig_price_input.setText("%.2f" % orig_yuan if orig_yuan else "")
            qty = data.get("quantity")
            try:
                qty = int(qty) if qty is not None else 1
            except (TypeError, ValueError):
                qty = 1
            self.edit_test_quantity_input.setText(str(qty))
            self.edit_test_can_bargain_cb.setChecked(
                str(data.get("canBargain") or data.get("supportBargainPrice") or "").strip().lower() in ("true", "1", "yes")
            )
            post_fee_dto = data.get("itemPostFeeDTO") or {}
            def _post_fee_bool(v):
                s = str(v or "").strip().lower()
                return s in ("true", "1", "yes")
            self.edit_test_free_ship_cb.setChecked(_post_fee_bool(post_fee_dto.get("canFreeShipping")))
            self.edit_test_only_self_cb.setChecked(_post_fee_bool(post_fee_dto.get("onlyTakeSelf")))
            post_cent = post_fee_dto.get("postPriceInCent") or post_fee_dto.get("postPrice") or 0
            try:
                post_yuan = int(post_cent) / 100.0
            except (TypeError, ValueError):
                post_yuan = 0
            self.edit_test_post_fee_input.setText("%.2f" % post_yuan if post_yuan else "")
            # 只读摘要（含当前状态 itemStatus）
            status_val = data.get("itemStatus")
            if status_val is not None and status_val != "":
                status_tip = "当前状态 itemStatus=%s（1 可能为在售，0 可能为下架）" % status_val
            else:
                status_tip = "当前状态: 未返回 itemStatus，提交时按「提交后状态」选择写入。"
            lines = [
                "商品ID: %s | 图片: %d 张 | 类目: %s | 地址: %s" % (item_id, len(imgs), cat_name, addr_str),
                status_tip,
                "提交时以标题、描述、价格、原价、库存、可讲价、包邮/仅自提/运费、提交后状态为准。",
            ]
            self.edit_test_result.setText("\n".join(lines))
        else:
            err = ret[0] if ret else str(j)
            err = self._rewrite_xianyu_edit_error(err)
            self._log("编辑商品测试 editdetail 失败: %s" % err)
            cb = getattr(self, "_edit_test_dialog_callback", None)
            if cb:
                setattr(self, "_edit_test_dialog_callback", None)
                try:
                    cb(False, "获取失败: %s" % err)
                except Exception:
                    pass
                return
            self.edit_test_result.setText("获取失败: %s" % err)

    def _edit_test_fetch_detail_for_dialog(self, item_id: str, on_done):
        """为编辑弹窗拉取编辑数据。on_done(success: bool, data_or_error) 在主线程回调。"""
        if hasattr(self, "edit_test_item_input"):
            self.edit_test_item_input.setText(str(item_id or "").strip())
        setattr(self, "_edit_test_dialog_callback", on_done)
        self._edit_test_fetch_detail()

    def _edit_test_submit(self):
        """编辑商品测试：用「标题/描述/价格」输入框内容更新缓存数据后提交（IM 页同源）。"""
        data = getattr(self, "_edit_test_last_data", None)
        if not data:
            self.edit_test_result.setText("请先点击「获取编辑数据」获取并缓存数据后再提交。")
            return
        # 用可编辑框内容更新 data
        title = self.edit_test_title_input.text().strip()
        desc = self.edit_test_desc_input.toPlainText().strip()
        price_str = self.edit_test_price_input.text().strip()
        try:
            price_yuan = float(price_str) if price_str else 0
            price_cent = int(round(price_yuan * 100))
        except (TypeError, ValueError):
            price_cent = 0
        if not data.get("itemTextDTO"):
            data["itemTextDTO"] = {}
        data["itemTextDTO"]["title"] = title
        data["itemTextDTO"]["desc"] = desc
        if not data.get("itemPriceDTO"):
            data["itemPriceDTO"] = {}
        data["itemPriceDTO"]["priceInCent"] = price_cent
        orig_str = self.edit_test_orig_price_input.text().strip()
        try:
            orig_cent = int(round(float(orig_str) * 100)) if orig_str else price_cent
        except (TypeError, ValueError):
            orig_cent = price_cent
        data["itemPriceDTO"]["origPriceInCent"] = orig_cent
        qty_str = self.edit_test_quantity_input.text().strip()
        try:
            data["quantity"] = int(qty_str) if qty_str else 1
        except (TypeError, ValueError):
            data["quantity"] = 1
        data["canBargain"] = self.edit_test_can_bargain_cb.isChecked()
        data["supportBargainPrice"] = self.edit_test_can_bargain_cb.isChecked()
        # 运费：itemPostFeeDTO（接口为字符串 "true"/"false" 与数字 postPriceInCent）
        if not data.get("itemPostFeeDTO"):
            data["itemPostFeeDTO"] = {}
        only_self = self.edit_test_only_self_cb.isChecked()
        free_ship = self.edit_test_free_ship_cb.isChecked()
        post_fee_str = self.edit_test_post_fee_input.text().strip()
        try:
            post_fee_yuan = float(post_fee_str) if post_fee_str else 0
            post_price_cent = int(round(post_fee_yuan * 100))
        except (TypeError, ValueError):
            post_price_cent = 0
        if only_self:
            data["itemPostFeeDTO"]["onlyTakeSelf"] = "true"
            data["itemPostFeeDTO"]["canFreeShipping"] = "false"
            data["itemPostFeeDTO"]["supportFreight"] = "false"
            data["itemPostFeeDTO"]["postPriceInCent"] = 0
        elif free_ship:
            data["itemPostFeeDTO"]["onlyTakeSelf"] = "false"
            data["itemPostFeeDTO"]["canFreeShipping"] = "true"
            data["itemPostFeeDTO"]["supportFreight"] = "true"
            data["itemPostFeeDTO"]["postPriceInCent"] = 0
        else:
            data["itemPostFeeDTO"]["onlyTakeSelf"] = "false"
            data["itemPostFeeDTO"]["canFreeShipping"] = "false"
            data["itemPostFeeDTO"]["supportFreight"] = "true"
            data["itemPostFeeDTO"]["postPriceInCent"] = post_price_cent
        data["itemPostFeeDTO"]["idleTemplateId"] = data["itemPostFeeDTO"].get("idleTemplateId", "0")
        data["itemPostFeeDTO"]["templateId"] = data["itemPostFeeDTO"].get("templateId", "0")
        # 提交后状态：维持现状 / 上架 / 下架（写入 itemStatus，抓包 99.saz 中该字段为 null）
        status_choice = self.edit_test_status_combo.currentText().strip()
        if status_choice == "上架":
            data["itemStatus"] = 1
        elif status_choice == "下架":
            data["itemStatus"] = 0
        # 维持现状：不修改 data["itemStatus"]，保留 editdetail 原值
        v = self._current_webview()
        if not v or not v.page():
            self.edit_test_result.setText("无可用页面，请先打开 IM 聊天页后再试。")
            return
        self.edit_test_result.setText("正在提交编辑（IM 页同源）…")
        self._log("编辑商品测试 提交 edit item_id=%s" % data.get("itemId"))

        def on_cookie(cookie_dict):
            url, body_str = build_idle_wx_edit_request(cookie_dict or {}, data)
            if not url or not body_str:
                self.edit_test_result.setText("Cookie 中缺少 _m_h5_tk，请先登录后点「获取 Cookie」或保持在 IM 页。")
                return
            url_esc = json.dumps(url)
            body_esc = json.dumps(body_str)
            script = (
                "window.__xianyuEditSubmitJson = null;"
                "fetch(" + url_esc + ", { method: 'POST', body: " + body_esc + ", "
                "headers: { 'Content-Type': 'application/x-www-form-urlencoded' }, credentials: 'include' })"
                ".then(function(r){ return r.text(); })"
                ".then(function(t){ window.__xianyuEditSubmitJson = t; })"
                ".catch(function(){ window.__xianyuEditSubmitJson = '__ERROR__'; });"
            )
            v.page().runJavaScript(script, lambda _: None)
            poll_interval_ms = 350
            max_attempts = 45

            def poll(attempt=0):
                if attempt >= max_attempts:
                    self.edit_test_result.setText("提交超时，请确认 IM 页已登录后重试。")
                    return
                def on_val(val):
                    if val is None or (isinstance(val, str) and val == ""):
                        QTimer.singleShot(poll_interval_ms, lambda: poll(attempt + 1))
                        return
                    if val == "__ERROR__":
                        self.edit_test_result.setText("网络或跨域错误，请确认在 IM 页使用。")
                        return
                    QTimer.singleShot(0, lambda: self._on_edit_submit_result(val))
                if v and v.page():
                    v.page().runJavaScript("window.__xianyuEditSubmitJson", on_val)
            QTimer.singleShot(poll_interval_ms, lambda: poll(0))

        self._get_cookie_dict_from_webview(v, on_cookie)

    def _edit_test_submit_with_data(self, data: dict, on_result):
        """用给定的 data 提交编辑（供弹窗用）。on_result(success: bool, msg: str) 在主线程回调。"""
        v = self._current_webview()
        if not v or not v.page():
            on_result(False, "无可用页面，请先打开 IM 聊天页后再试。")
            return
        setattr(self, "_edit_test_submit_callback", on_result)
        self._log("编辑商品测试 提交(弹窗) edit item_id=%s" % data.get("itemId"))

        def on_cookie(cookie_dict):
            url, body_str = build_idle_wx_edit_request(cookie_dict or {}, data)
            if not url or not body_str:
                setattr(self, "_edit_test_submit_callback", None)
                on_result(False, "Cookie 中缺少 _m_h5_tk，请先登录后点「获取 Cookie」或保持在 IM 页。")
                return
            url_esc = json.dumps(url)
            body_esc = json.dumps(body_str)
            script = (
                "window.__xianyuEditSubmitJson = null;"
                "fetch(" + url_esc + ", { method: 'POST', body: " + body_esc + ", "
                "headers: { 'Content-Type': 'application/x-www-form-urlencoded' }, credentials: 'include' })"
                ".then(function(r){ return r.text(); })"
                ".then(function(t){ window.__xianyuEditSubmitJson = t; })"
                ".catch(function(){ window.__xianyuEditSubmitJson = '__ERROR__'; });"
            )
            v.page().runJavaScript(script, lambda _: None)
            poll_interval_ms = 350
            max_attempts = 45

            def poll(attempt=0):
                if attempt >= max_attempts:
                    cb = getattr(self, "_edit_test_submit_callback", None)
                    if cb:
                        setattr(self, "_edit_test_submit_callback", None)
                        cb(False, "提交超时，请确认 IM 页已登录后重试。")
                    return
                def on_val(val):
                    if val is None or (isinstance(val, str) and val == ""):
                        QTimer.singleShot(poll_interval_ms, lambda: poll(attempt + 1))
                        return
                    if val == "__ERROR__":
                        cb = getattr(self, "_edit_test_submit_callback", None)
                        if cb:
                            setattr(self, "_edit_test_submit_callback", None)
                            cb(False, "网络或跨域错误，请确认在 IM 页使用。")
                        return
                    QTimer.singleShot(0, lambda: self._on_edit_submit_result(val))
                if v and v.page():
                    v.page().runJavaScript("window.__xianyuEditSubmitJson", on_val)
            QTimer.singleShot(poll_interval_ms, lambda: poll(0))

        self._get_cookie_dict_from_webview(v, on_cookie)

    def _upload_image_for_edit(self, file_path: str, on_done, is_sku: bool = False):
        """上传本地图片到闲鱼 CDN，供编辑弹窗添加图片。在 IM 页内用 fetch(credentials:'include') 上传以携带完整 Cookie。on_done(url_or_none, error_msg) 在主线程回调。is_sku=True 时使用规格图用表单字段名(slot 6)，与抓包一致。"""
        import os
        import base64
        from urllib.parse import urlencode
        v = self._current_webview()
        if not v or not v.page():
            on_done(None, "无可用页面，请先打开 IM 聊天页后再试。")
            return
        if not os.path.isfile(file_path):
            on_done(None, "图片文件不存在: %s" % file_path)
            return
        try:
            with open(file_path, "rb") as f:
                raw = f.read()
            b64 = base64.b64encode(raw).decode("ascii")
        except Exception as e:
            on_done(None, "读取图片失败: %s" % e)
            return
        _, ext = os.path.splitext(file_path)
        short_name = ("upload" + (ext or ".png"))[:32]
        upload_url = "https://stream-upload.goofish.com/api/upload.api?" + urlencode(
            {"floderId": "0", "appkey": "fleamarket", "_input_charset": "utf-8"}
        )
        b64_esc = json.dumps(b64)
        name_esc = json.dumps(short_name)
        url_esc = json.dumps(upload_url)
        # 抓包：主图用 publish_rc-upload-{ts}-2，规格图用 -6，需第二字段服务端才正确归类
        slot = "6" if is_sku else "2"
        script = (
            "window.__xianyuUploadResult = null;"
            "(function(){"
            "var b64 = " + b64_esc + ";"
            "var name = " + name_esc + ";"
            "var url = " + url_esc + ";"
            "var slot = " + json.dumps(slot) + ";"
            "function b64ToAb(b){ var bin = atob(b); var ab = new ArrayBuffer(bin.length); var u = new Uint8Array(ab); for(var i=0;i<bin.length;i++) u[i]=bin.charCodeAt(i); return ab; }"
            "var blob = new Blob([b64ToAb(b64)]);"
            "var fd = new FormData(); fd.append('file', blob, name);"
            "var ts = String(Date.now()); fd.append('publish_rc-upload-' + ts + '-' + slot, blob, name);"
            "fetch(url, { method: 'POST', body: fd, credentials: 'include' })"
            ".then(function(r){ return r.json(); })"
            ".then(function(j){ window.__xianyuUploadResult = JSON.stringify(j); })"
            ".catch(function(e){ window.__xianyuUploadResult = '__ERROR__'; });"
            "})();"
        )
        v.page().runJavaScript(script, lambda _: None)
        poll_interval_ms = 400
        max_attempts = 60

        def poll(attempt=0):
            if attempt >= max_attempts:
                on_done(None, "上传超时，请确认 IM 页已登录后重试。")
                return
            def on_val(val):
                if val is None or (isinstance(val, str) and val == ""):
                    QTimer.singleShot(poll_interval_ms, lambda: poll(attempt + 1))
                    return
                if val == "__ERROR__":
                    on_done(None, "网络或跨域错误，请确认在 IM 页使用。")
                    return
                try:
                    j = json.loads(val)
                    if j.get("success") and (j.get("object") or {}).get("url"):
                        QTimer.singleShot(0, lambda: on_done(j["object"]["url"], None))
                    else:
                        on_done(None, j.get("message") or str(j))
                except Exception as e:
                    on_done(None, "解析响应失败: %s" % e)
            if v and v.page():
                v.page().runJavaScript("window.__xianyuUploadResult", on_val)
        QTimer.singleShot(poll_interval_ms, lambda: poll(0))

    def _fetch_image_for_edit_dialog(self, image_url: str, on_done):
        """在 IM 页内用 fetch(credentials:'include') 拉取图片，回传二进制内容供编辑弹窗显示缩略图。on_done(image_bytes_or_none) 在主线程回调。"""
        import base64
        import re
        v = self._current_webview()
        if not v or not v.page():
            QTimer.singleShot(0, lambda: on_done(None))
            return
        url_esc = json.dumps(image_url.strip())
        script = (
            "window.__xianyuImageB64 = null;"
            "(function(){"
            "var url = " + url_esc + ";"
            "fetch(url, { credentials: 'include' })"
            ".then(function(r){ return r.blob(); })"
            ".then(function(blob){"
            "  return new Promise(function(resolve){"
            "    var fr = new FileReader();"
            "    fr.onload = function(){ resolve(fr.result); };"
            "    fr.readAsDataURL(blob);"
            "  });"
            "})"
            ".then(function(dataUrl){ window.__xianyuImageB64 = dataUrl; })"
            ".catch(function(){ window.__xianyuImageB64 = '__ERROR__'; });"
            "})();"
        )
        v.page().runJavaScript(script, lambda _: None)
        poll_interval_ms = 200
        max_attempts = 50

        def poll(attempt=0):
            if attempt >= max_attempts:
                QTimer.singleShot(0, lambda: on_done(None))
                return
            def on_val(val):
                if val is None or (isinstance(val, str) and val == ""):
                    QTimer.singleShot(poll_interval_ms, lambda: poll(attempt + 1))
                    return
                if val == "__ERROR__":
                    QTimer.singleShot(0, lambda: on_done(None))
                    return
                # val 为 data URL: data:image/xxx;base64,XXXX
                raw = None
                if isinstance(val, str) and val.startswith("data:"):
                    m = re.match(r"data:image/[^;]+;base64,(.+)", val)
                    if m:
                        try:
                            raw = base64.b64decode(m.group(1))
                        except Exception:
                            pass
                QTimer.singleShot(0, lambda: on_done(raw))
            if v and v.page():
                v.page().runJavaScript("window.__xianyuImageB64", on_val)
        QTimer.singleShot(poll_interval_ms, lambda: poll(0))

    def _on_edit_submit_result(self, response_text: str):
        """解析 edit 提交响应。若存在 _edit_test_submit_callback 则仅回调。"""
        try:
            j = json.loads(response_text)
        except Exception as e:
            err_msg = "解析响应失败: %s" % str(e)
            cb = getattr(self, "_edit_test_submit_callback", None)
            if cb:
                setattr(self, "_edit_test_submit_callback", None)
                try:
                    cb(False, err_msg)
                except Exception:
                    pass
                return
            self.edit_test_result.setText(err_msg)
            return
        ret = j.get("ret", [])
        if ret and "SUCCESS" in str(ret[0]):
            self._log("编辑商品测试 提交成功")
            cb = getattr(self, "_edit_test_submit_callback", None)
            if cb:
                setattr(self, "_edit_test_submit_callback", None)
                try:
                    cb(True, "提交编辑成功。")
                except Exception:
                    pass
                return
            self.edit_test_result.setText("提交编辑成功。")
        else:
            err = ret[0] if ret else str(j)
            err = self._rewrite_xianyu_edit_error(err)
            self._log("编辑商品测试 提交失败: %s" % err)
            cb = getattr(self, "_edit_test_submit_callback", None)
            if cb:
                setattr(self, "_edit_test_submit_callback", None)
                try:
                    cb(False, "提交失败: %s" % err)
                except Exception:
                    pass
                return
            self.edit_test_result.setText("提交失败: %s" % err)

def _show_token_fail_manual_cookie_dialog(main_window):
    """Token 获取失败（5 分钟后重试）时弹出：让用户手动粘贴 Cookie 后提交，用新 Cookie 重试推送。"""
    main_window.raise_()
    main_window.activateWindow()
    d = QDialog(main_window)
    d.setWindowTitle("Token 获取失败 — 手动输入 Cookie")
    d.setMinimumSize(520, 280)
    layout = QVBoxLayout(d)
    layout.addWidget(QLabel("请粘贴完整 Cookie（从浏览器 Network 请求头复制），提交后将用新 Cookie 重试推送。\n取消则 5 分钟后自动重试。"))
    te = QTextEdit()
    te.setPlaceholderText("粘贴 Cookie 字符串，需包含 unb=...")
    te.setMinimumHeight(120)
    layout.addWidget(te)
    bbox = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
    bbox.accepted.connect(d.accept)
    bbox.rejected.connect(d.reject)
    layout.addWidget(bbox)

    if d.exec() != QDialog.DialogCode.Accepted:
        return
    cookie_str = (te.toPlainText() or "").strip()
    if not cookie_str:
        return
    if "unb=" not in cookie_str:
        QMessageBox.warning(main_window, "提示", "粘贴的 Cookie 缺少 unb 字段，请粘贴完整 Cookie。")
        return
    try:
        import cookie_manager as cm
        cm.manager.update_cookie("default", cookie_str)
        main_window._log("已使用手动输入的 Cookie 刷新，正在重试推送任务…")
        QMessageBox.information(main_window, "已更新", "Cookie 已更新并已重启推送任务，请查看主窗口日志。若仍报「挤爆」，请稍后再试或粘贴更完整的 Cookie。")
    except Exception as e:
        main_window._log(f"更新 Cookie 失败: {e}")
        QMessageBox.warning(main_window, "错误", f"更新 Cookie 失败: {e}")


def _start_reply_server():
    """后台启动 reply_server，供浏览器推送 / 手动发消息 等接口使用。端口被占用时自动换备用端口。"""
    try:
        try:
            import numpy  # noqa: F401
        except ImportError:
            print("[reply_server] 缺少 numpy，请在本项目 venv 中执行: pip install numpy", flush=True)
            return
        import socket
        import uvicorn
        first_port = int(os.environ.get("API_PORT", "18080"))
        for port in [first_port, 18080, 18081, 18082, 18083]:
            try:
                with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                    s.bind(("127.0.0.1", port))
                os.environ["API_PORT"] = str(port)
                if port != first_port:
                    print(f"[reply_server] 端口 {first_port} 已被占用，改用 {port}", flush=True)
                uvicorn.run("reply_server:app", host="127.0.0.1", port=port, log_level="warning")
                return
            except OSError as e:
                if getattr(e, "winerror", None) == 10048 or getattr(e, "errno", None) in (48, 98):
                    continue
                raise
    except Exception as e:
        print(f"[reply_server] 启动失败: {e}", flush=True)


def _run_asyncio_loop(loop):
    """在专用线程中运行 asyncio 事件循环"""
    asyncio.set_event_loop(loop)
    loop.run_forever()


def main():
    print("闲鱼助手正在启动...", flush=True)
    # 清理小工具传回的 PID：主程序启动后关闭小工具进程
    helper_pid = None
    if "--cleanup-helper-pid" in sys.argv:
        i = sys.argv.index("--cleanup-helper-pid")
        if i + 1 < len(sys.argv):
            try:
                helper_pid = int(sys.argv[i + 1])
            except ValueError:
                pass
        del sys.argv[i : i + 2]
    if helper_pid is not None:
        try:
            os.kill(helper_pid, 9)
        except (OSError, ProcessLookupError):
            pass

    if not PYQT_AVAILABLE:
        print("请先安装 PyQt6 和 PyQt6-WebEngine:")
        print("  pip install PyQt6 PyQt6-WebEngine")
        sys.exit(1)

    # 初始化文件日志
    try:
        from file_log_collector import setup_file_logging
        setup_file_logging()
    except Exception:
        pass

    try:
        # 创建 asyncio 循环并运行于后台线程（用于 XianyuLive、reply_server 等）
        loop = asyncio.new_event_loop()
        asyncio_thread = threading.Thread(target=_run_asyncio_loop, args=(loop,), daemon=True)
        asyncio_thread.start()

        # 创建 CookieManager（浏览器模式）
        import cookie_manager as cm
        cm.manager = cm.CookieManager(loop, browser_mode=True)

        # 启动 reply_server（浏览器推送、手动发消息等需此服务）
        th = threading.Thread(target=_start_reply_server, daemon=True)
        th.start()
        time.sleep(0.15)  # 短等待 reply_server 绑定端口；过长会拖慢启动首帧

        # 自动检查宝塔面板连通与服务器 Python 环境（后台执行，结果打日志）
        try:
            from baota_auto_check import do_auto_check
            threading.Thread(target=do_auto_check, daemon=True).start()
        except Exception:
            pass

        # 一次性修复 quota_database 报错：清除可能损坏的 storage/cache，让 Chromium 重建
        _browser_data_dir = os.path.join(exe_dir, ".browser_data")
        _quota_fix_done = os.path.join(_browser_data_dir, ".quota_fix_done")
        if os.path.isdir(_browser_data_dir) and not os.path.isfile(_quota_fix_done):
            try:
                for _name in os.listdir(_browser_data_dir):
                    if _name.startswith("user_") and os.path.isdir(os.path.join(_browser_data_dir, _name)):
                        _user_dir = os.path.join(_browser_data_dir, _name)
                        for _sub in ("storage", "cache"):
                            _path = os.path.join(_user_dir, _sub)
                            if os.path.isdir(_path):
                                try:
                                    shutil.rmtree(_path)
                                except Exception:
                                    pass
                with open(_quota_fix_done, "w"):
                    pass
            except Exception:
                pass

        # 禁止内嵌浏览器把页面 JS 控制台和 Chromium 内部错误打到终端（噪音日志）
        os.environ.setdefault("QT_LOGGING_RULES", "js=false")
        _chromium_env = os.environ.get("QTWEBENGINE_CHROMIUM_FLAGS", "")
        if "--disable-logging" not in _chromium_env:
            os.environ["QTWEBENGINE_CHROMIUM_FLAGS"] = (_chromium_env.strip() + " --disable-logging").strip()

        # 设为中文，使浏览器右键菜单等显示为中文
        QLocale.setDefault(QLocale(QLocale.Language.Chinese, QLocale.Country.China))
        if "--lang=" not in " ".join(sys.argv):
            sys.argv.append("--lang=zh-CN")

        # 单文件 exe 在部分客户机（显卡/驱动/沙箱）下 IM 页白屏，为 WebEngine 加 Chromium 参数与环境变量提高兼容性
        if getattr(sys, "frozen", False):
            os.environ.setdefault("QTWEBENGINE_DISABLE_SANDBOX", "1")
            _argv = " ".join(sys.argv)
            _chromium_flags = (
                "--disable-gpu",
                "--disable-gpu-sandbox",
                "--disable-software-rasterizer",
                "--no-sandbox",
                "--disable-dev-shm-usage",
                "--disable-accelerated-2d-canvas",
                "--disable-accelerated-video-decode",
                "--disable-gpu-compositing",
                "--disable-features=VizDisplayCompositor",
            )
            for _arg in _chromium_flags:
                if _arg not in _argv:
                    sys.argv.append(_arg)

        app = QApplication(sys.argv)
        app.setStyle("Fusion")

        # 本地用户鉴权：无当前用户则弹出登录/注册，取消则退出（启动不校验版本）
        from db import db_manager
        from login_register_dialog import ensure_logged_in
        if not ensure_logged_in():
            sys.exit(0)

        win = XianyuBrowserUI()
        win._xianyu_cookie_manager = cm.manager
        cm.manager.on_browser_fetch_token = win._fetch_token_via_browser
        cm.manager.on_task_error_log = lambda msg: QTimer.singleShot(0, lambda: win._log(msg))
        # 本地与服务器长连接：心跳保活、接收推送、断线重试；推送经队列交主线程执行（后台线程无 Qt 事件循环，不能用 QTimer.singleShot）
        try:
            from live_connection_client import start_live_connection, _get_ws_url
            _port = int(os.environ.get("API_PORT", "18080"))
            _ws_url = _get_ws_url(_port)
            _push_queue = queue.Queue()

            def _drain_push():
                while True:
                    try:
                        data, ack = _push_queue.get_nowait()
                        win._on_server_push(data, send_ack=ack)
                    except queue.Empty:
                        break

            _push_timer = QTimer(win)
            _push_timer.timeout.connect(_drain_push)
            _push_timer.start(200)

            def _conn_status(connected):
                def _run():
                    log = getattr(win, "order_mgmt_log", None)
                    if log:
                        if connected:
                            log.append("【长连接】已连接服务器 %s，网页点「同步订单」后本地将自动拉单。" % _ws_url)
                        else:
                            log.append("【长连接】已断开，将自动重连…")
                QTimer.singleShot(0, _run)

            def _get_ping_extra():
                try:
                    from db.db_manager import get_device_identifier
                    dev = get_device_identifier()
                    users = getattr(win, "_im_users", None) or []
                    shops = []
                    for u in users:
                        unb = (u.get("cookie_dict") or {}).get("unb")
                        s = str(unb or "").strip()
                        if s:
                            shops.append(s)
                    return {"device_identifier": dev, "online_shops": shops}
                except Exception:
                    return {}

            start_live_connection(
                port=_port,
                on_connected=lambda: _conn_status(True),
                on_disconnected=lambda: _conn_status(False),
                on_push=lambda d, ack=None: _push_queue.put((d, ack)),
                get_ping_extra=_get_ping_extra,
            )
        except Exception as e:
            try:
                from loguru import logger as _log
                _log.warning("长连接启动失败（将无心跳保活与服务器推送）: %s", e)
            except Exception:
                pass
            print("【长连接】启动失败: %s" % e, flush=True)
        print("正在显示窗口，请查看任务栏或其它显示器。", flush=True)
        # 启动时用本地保存的「当前软件版本」同步主窗口显示
        try:
            win.app_version = get_local_app_version()
        except Exception:
            pass
        win.show()
        win.raise_()
        win.activateWindow()
        # 登录后延迟弹窗：若后台设置了更新版本，则提醒用户
        QTimer.singleShot(500, lambda: _check_new_version_and_prompt(win))
        sys.exit(app.exec())
    except Exception as e:
        import traceback
        print(f"启动失败: {e}", flush=True)
        traceback.print_exc()
        sys.exit(1)


if __name__ == "__main__":
    main()
