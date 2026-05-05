"""主吸附栏 QMainWindow:frameless / topmost / 跟随千牛 hwnd。
顶部 header → status → QTabWidget(4 tab)。"""
from __future__ import annotations

import sys
import time
from pathlib import Path

import ctypes
import time
import win32api
import win32con
import win32gui

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QApplication, QFrame, QHBoxLayout,
    QLabel, QMainWindow, QPushButton, QTabWidget,
    QVBoxLayout, QWidget,
)

# 让自身 / 兄弟 module 能 import
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from qn_sidebar_qt import config as cfg
from qn_sidebar_qt import theme as T
from qn_sidebar_qt.popup_listener import PopupListener
from qn_sidebar_qt.bridge_listener import BridgeListener
from qn_sidebar_qt.follow import FollowThread
from qn_sidebar_qt.seller import (
    detect_qianniu_seller, find_all_qianniu_windows, parse_seller_from_title,
)
from qn_sidebar_qt.tabs.buyer import BuyerTab
# KnowledgeTab 已合并到 SettingsTab(去重)— 改在设置里有 FastGPT 快捷入口
from qn_sidebar_qt.tabs.orders import OrdersTab
from qn_sidebar_qt.tabs.pending import PendingTab
from qn_sidebar_qt.tabs.products import ProductsTab
from qn_sidebar_qt.tabs.settings import SettingsTab
from qn_sidebar_qt.widgets import StatusDot, IconButton
from qn_sidebar_qt.winhook import QianNiuHook

from qn_session import SessionStore


REFRESH_DB_MS = 1500
DEFAULT_SHOP = "学位211"


class Sidebar(QMainWindow):
    def __init__(self, *, db_path: str = "data/qn_sessions.db",
                 shop: str | None = None, pin_hwnd: int | None = None):
        super().__init__()
        self.store = SessionStore(db_path)
        self.pin_hwnd = pin_hwnd

        # ---- seller resolve ----
        if pin_hwnd:
            try:
                title = win32gui.GetWindowText(pin_hwnd)
            except Exception:
                title = ""
            self.tb_id, self.shop = parse_seller_from_title(title)
            if not self.shop:
                self.shop = shop or DEFAULT_SHOP
        else:
            d = detect_qianniu_seller()
            if d:
                self.tb_id, self.shop = d
            else:
                self.tb_id, self.shop = "", (shop or DEFAULT_SHOP)

        # 买家面板缓存(panel inject 推过来的实时画像)
        # key = buyer_nick, value = {credit_score, vip_level, footprint, ...}
        self._buyer_panel_cache: dict[str, dict] = {}

        self._build_window()
        self._build_ui()
        # KB 已切到 FastGPT(https://kf.tejiaapi.com 经 cloudflared 回本地容器),本地 7777 不再自启
        # 想用本地 KB 时手动跑:python tools/qn_kb_server.py
        self._start_follow()
        self._start_refresh_timer()
        # ⭐ 纯事件驱动:气泡是唯一信号源
        # 没气泡 = sidebar 完全 idle(不轮询 ChatView,不切对话,不读 store)
        # 有气泡 → 完整 pipeline:切对话 → 读 ChatView → AI → 发 → 切回
        self._start_buyer_queue()       # ⭐ 显式任务队列:气泡 → enqueue → worker 串行处理
        self._start_popup_listener()
        self._start_bridge_listener()   # ⭐ JS 桥实时事件源(更快,粘 qn_chat_inject.js 启用)
        # 启动后预热 UIA 缓存(让第一次 popup 触发也能命中 fast-path)
        self._warmup_uia_cache()
        # 不再 catchup —— 气泡是唯一任务源,启动前的"积压"等买家重发(千牛会重冒气泡)

    # ============== window chrome ==============

    def _build_window(self):
        self.setWindowTitle(f"千牛 AI · {self.shop}")
        # frameless + topmost; **不**用 WA_TranslucentBackground / Qt.Tool / DropShadowEffect
        # 原因:这堆组合在 Qt 6.x + Windows 上会让 setGeometry 表现不可靠
        # (实测会出现窗口位置/尺寸跟设的不一致 — 用户反馈"覆盖千牛"的根因)
        # **不**用 WindowStaysOnTopHint —— 千牛在哪层 sidebar 就跟在哪层。
        # 通过 SetWindowLongPtr GWLP_HWNDPARENT 把 sidebar 设为千牛的 owned window,
        # Windows 自动维护 z-order:千牛被压到下面 sidebar 也跟着,千牛激活 sidebar 跟着前置。
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.Tool)
        # 不用 setFixedWidth — Qt 的 setFixedWidth 用 logical 像素,Win32 SetWindowPos
        # 用 physical 像素,DPI ≠ 100% 时俩会打架。完全交给 SetWindowPos 控大小。
        # 给个初始 size 防止 show 前的极端值,follow 第一帧后会被 SetWindowPos 覆盖。
        self.resize(T.WIDTH, 600)

        # root 直接做 centralWidget,无外层 margin
        self.root = QWidget()
        self.root.setObjectName("Root")
        self.setCentralWidget(self.root)

        QApplication.instance().setStyleSheet(T.QSS)
        # 隐藏到首次 follow 拿到 hwnd 几何后,再 show — 避免 Qt 默认位置闪一下
        self.hide()
        self._first_geo_seen = False
        self._owner_hwnd_set: int | None = None      # 已设过 owner 的千牛 hwnd
        self._hook: QianNiuHook | None = None        # 跟当前 hwnd 绑定的 WinEventHook
        self._hook_hwnd: int | None = None
        self._collapsed = False                       # 折叠状态(仅 header 可见)

    # ============== UI ==============

    def _build_ui(self):
        v = QVBoxLayout(self.root)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)

        # ---- Header ----
        header = QFrame()
        header.setObjectName("Header")
        header.setFixedHeight(T.HEADER_H)
        hl = QHBoxLayout(header)
        hl.setContentsMargins(14, 0, 6, 0)
        title = QLabel("🤖  千牛 AI 客服")
        title.setObjectName("HeaderTitle")
        hl.addWidget(title)
        hl.addStretch(1)

        # window controls — 折叠 + 关闭
        self.fold_btn = QPushButton("▼"); self.fold_btn.setObjectName("WinBtn")
        self.fold_btn.setCursor(Qt.PointingHandCursor)
        self.fold_btn.setFixedSize(32, T.HEADER_H)
        self.fold_btn.setToolTip("折叠 / 展开")
        self.fold_btn.clicked.connect(self._toggle_fold)
        hl.addWidget(self.fold_btn)
        close_btn = QPushButton("✕"); close_btn.setObjectName("WinBtn")
        close_btn.setCursor(Qt.PointingHandCursor)
        close_btn.setFixedSize(36, T.HEADER_H)
        close_btn.clicked.connect(self.close)
        hl.addWidget(close_btn)
        v.addWidget(header)

        # ---- Status bar ----
        status = QFrame(); status.setObjectName("StatusBar")
        status.setFixedHeight(34)
        sl = QHBoxLayout(status)
        sl.setContentsMargins(12, 4, 12, 4)
        sl.setSpacing(8)
        cur_mode = cfg.get_ai_mode(self.shop)
        self.status_dot = StatusDot(self._mode_label(cur_mode),
                                      "off" if cur_mode == "off" else "on")
        sl.addWidget(self.status_dot)
        sl.addStretch(1)
        # 📋 一键复制 inject.js + bridge 健康指示灯
        # 绿底 = JS 活着 (心跳正常), 红底 = JS 死了 / 没注入
        self.copy_inject_btn = QPushButton("📋")
        self.copy_inject_btn.setFixedSize(28, 24)
        self.copy_inject_btn.setCursor(Qt.PointingHandCursor)
        self.copy_inject_btn.clicked.connect(self._copy_inject_js_to_clipboard)
        sl.addWidget(self.copy_inject_btn)
        self._set_bridge_btn_state("dead")  # 初始红
        # 📋面板 — panel inject 复制按钮(粘到客服信息面板 webview F12)
        self.copy_panel_btn = QPushButton("👤")
        self.copy_panel_btn.setFixedSize(28, 24)
        self.copy_panel_btn.setCursor(Qt.PointingHandCursor)
        self.copy_panel_btn.setToolTip(
            "复制 panel_inject.js 到剪贴板\n"
            "→ 在客服面板(右侧买家信息那个 webview)F12 console 粘贴 + Enter\n"
            "→ AI 回复时会自动用买家足迹/等级做参考"
        )
        self.copy_panel_btn.clicked.connect(self._copy_panel_js_to_clipboard)
        self.copy_panel_btn.setStyleSheet(
            "QPushButton { background:#6366f1; color:white; border-radius:4px; "
            "border:none; font-size:13px; padding:0; }"
        )
        sl.addWidget(self.copy_panel_btn)
        chip_text = self.shop + (f" · {self.tb_id}" if self.tb_id else "")
        self.shop_chip = QLabel(chip_text)
        self.shop_chip.setObjectName("SellerChip")
        sl.addWidget(self.shop_chip)
        v.addWidget(status)

        # ---- Tabs ----
        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)
        self.tabs.tabBar().setExpanding(True)
        self.tabs.tabBar().setDocumentMode(True)
        self.pending  = PendingTab(self.store, self.shop)
        self.orders   = OrdersTab(self.shop)
        self.buyer    = BuyerTab()
        self.products = ProductsTab(self.shop)
        # self.knowledge 移除 — FastGPT 快捷入口已并入 SettingsTab
        self.settings = SettingsTab(self.store, self.shop, self.tb_id)

        self.tabs.addTab(self.pending,    "💬 待回复")
        self.tabs.addTab(self.orders,     "📦 订单")
        self.tabs.addTab(self.products,   "📦 商品")
        self.tabs.addTab(self.buyer,      "👤 画像")
        self.tabs.addTab(self.settings,   "⚙ 设置")
        v.addWidget(self.tabs, 1)

        # 跨 tab 信号
        self.settings.ai_toggled.connect(self._on_ai_toggled)
        self.settings.ai_mode_changed.connect(self._on_ai_mode_changed)
        # cookie_changed / knowledge.refresh_provider_summary 已废:
        # cookie 改在订单 tab 粘,KB UI 已并入设置

        # 第一次 refresh
        self.pending.refresh()

    # ============== follow ==============

    def _start_follow(self):
        self.follow = FollowThread(pin_hwnd=self.pin_hwnd, sidebar_width=T.WIDTH)
        self.follow.geometry_changed.connect(self._on_geo)
        self.follow.visibility_changed.connect(self._on_vis)
        self.follow.hwnd_dead.connect(self._on_hwnd_dead)
        self.follow.seller_changed.connect(self._on_seller_changed)
        self.follow.start()

    def _on_geo(self, x: int, y: int, w: int, h: int):
        """FollowThread 兜底信号(500ms)— 主位置更新走 WinEventHook 同步触发。"""
        qn_hwnd = self.follow.current_hwnd if hasattr(self, "follow") else self.pin_hwnd
        # 首次拿到 hwnd:装 hook + 设 owner
        if qn_hwnd:
            self._ensure_owner(qn_hwnd)
            self._ensure_hook(qn_hwnd)
        # 应用位置(用 follow 给的几何作首帧 / 兜底)
        self._apply_position(x, y, w, h)
        if not self._first_geo_seen:
            self._first_geo_seen = True
            print(f"[sidebar] follow_geo=({x},{y},{w}x{h})  "
                   f"hook={'on' if self._hook else 'off'}", file=sys.stderr)
            self.show()

    def _apply_position(self, x: int, y: int, w: int, h: int):
        """实际写位置 — 给 follow 信号 + WinEventHook 共用。"""
        adj_x, adj_y, adj_w, adj_h = self._fit_to_screen(x, y, w, h)
        # 折叠态 → 高度只保留 header
        if self._collapsed:
            adj_h = T.HEADER_H
        # 用 Win32 SetWindowPos:DPI 缩放下行为可控,frameless 也能正确写
        # hwndInsertAfter=0 + SWP_NOZORDER → 不改 z-order(由 owner 关系自动管)
        try:
            sb_hwnd = int(self.winId())
            win32gui.SetWindowPos(
                sb_hwnd, 0, adj_x, adj_y, adj_w, adj_h,
                win32con.SWP_NOACTIVATE | win32con.SWP_NOZORDER,
            )
        except Exception:
            self.move(adj_x, adj_y)
            self.resize(adj_w, adj_h)

    def _on_qianniu_moved(self):
        """WinEventHook → 千牛位置变(逐像素触发)→ 立即 reposition,无延迟无拖影。"""
        qn_hwnd = self._hook_hwnd or 0
        if not qn_hwnd:
            return
        try:
            l, t, r, b = win32gui.GetWindowRect(qn_hwnd)
        except Exception:
            return
        # 跟 follow 同款几何算法
        x = l - T.WIDTH
        y = t
        w = T.WIDTH
        h = b - t
        self._apply_position(x, y, w, h)

    def _ensure_hook(self, qn_hwnd: int):
        """安装/重装 WinEventHook,绑定到当前千牛 hwnd。"""
        if self._hook_hwnd == qn_hwnd and self._hook:
            return
        # 切换 hwnd:先卸旧
        if self._hook:
            try: self._hook.uninstall()
            except Exception: pass
            self._hook = None
        try:
            hk = QianNiuHook(
                target_hwnd=qn_hwnd,
                on_location_change=self._on_qianniu_moved,
                on_destroy=lambda: self.close(),
                on_minimize=lambda: self.hide(),
                on_restore=self._on_qianniu_restored,
                on_hide=lambda: self.hide(),         # 千牛关闭到托盘 → sidebar 跟着隐藏
                on_show=self._on_qianniu_restored,    # 千牛恢复 → reposition + show
                on_foreground=lambda fg_hwnd: self._sync_zorder(),  # 切窗 → 同步 z-order
            )
            if hk.install():
                self._hook = hk
                self._hook_hwnd = qn_hwnd
                print(f"[sidebar] hook 已装 → hwnd={qn_hwnd:#x} "
                       f"(拖动 0 延迟)", file=sys.stderr)
            else:
                print(f"[sidebar] hook 安装失败,退化到 polling 模式", file=sys.stderr)
        except Exception as e:
            print(f"[sidebar] hook 异常: {e}", file=sys.stderr)

    def _on_qianniu_restored(self):
        self._on_qianniu_moved()
        self.show()

    def _toggle_fold(self):
        """折叠 / 展开 sidebar — 折叠后只剩 header(贴在千牛顶部边上)。"""
        self._collapsed = not self._collapsed
        self.fold_btn.setText("▶" if self._collapsed else "▼")
        self.fold_btn.setToolTip("展开" if self._collapsed else "折叠")
        # 立即应用新高度
        self._on_qianniu_moved()

    def _sync_zorder(self):
        """把 sidebar 紧贴千牛上方(z-order)。
        逻辑:GetWindow(qn, GW_HWNDPREV) → 千牛上面那个 hwnd
              SetWindowPos(sb, after=prev) → sb 插入在 prev 之后(即 qn 上面)
        效果:
          - 千牛在最前 → sidebar 紧跟其上
          - 别的 app 在前压住千牛 → sidebar 也跟着被压(因为 prev=别的app,sb 插在 prev 之后还是在千牛上面)
          - 始终保持 sidebar 紧贴千牛
        """
        qn_hwnd = self._hook_hwnd
        if not qn_hwnd:
            return
        try:
            sb_hwnd = int(self.winId())
            if not win32gui.IsWindow(qn_hwnd):
                return
            GW_HWNDPREV = 3
            prev = ctypes.windll.user32.GetWindow(qn_hwnd, GW_HWNDPREV)
            if prev == sb_hwnd:
                return                          # 已经紧贴,免抖动
            # SetWindowPos 的 hWndInsertAfter:
            #   prev != 0 → sb 插入到 prev 之后(即 prev 下面 / qn 上面)
            #   prev == 0 → qn 已在 z-order 顶,sb 用 HWND_TOP
            HWND_TOP = 0
            target = prev if prev else HWND_TOP
            win32gui.SetWindowPos(
                sb_hwnd, target, 0, 0, 0, 0,
                win32con.SWP_NOMOVE | win32con.SWP_NOSIZE | win32con.SWP_NOACTIVATE,
            )
        except Exception:
            pass

    def _ensure_owner(self, qn_hwnd: int):
        """SetWindowLongPtr(GWLP_HWNDPARENT) 把 sidebar 设为千牛的 owned window。
           效果:千牛在哪层 sidebar 就跟着在哪层(高一格,owned window 始终绘制在 owner 上面)。
           千牛最小化 sidebar 自动隐藏,千牛关闭 sidebar 自动销毁。"""
        if self._owner_hwnd_set == qn_hwnd:
            return
        try:
            sb_hwnd = int(self.winId())
            GWLP_HWNDPARENT = -8
            user32 = ctypes.windll.user32
            user32.SetWindowLongPtrW.argtypes = [
                ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p
            ]
            user32.SetWindowLongPtrW.restype = ctypes.c_void_p
            user32.SetWindowLongPtrW(sb_hwnd, GWLP_HWNDPARENT, qn_hwnd)
            self._owner_hwnd_set = qn_hwnd
            print(f"[sidebar] owner={qn_hwnd:#x} (z-order 跟随千牛)", file=sys.stderr)
        except Exception as e:
            print(f"[sidebar] set_owner failed: {e}", file=sys.stderr)

    def _fit_to_screen(self, x: int, y: int, w: int, h: int) -> tuple[int, int, int, int]:
        """如果 sidebar 会被屏幕左边界裁掉过半,改放千牛右侧。
           跨多屏判定:用 SystemMetrics SM_XVIRTUALSCREEN 拿虚拟桌面左边界。"""
        try:
            virt_left = win32api.GetSystemMetrics(win32con.SM_XVIRTUALSCREEN)
            virt_right = virt_left + win32api.GetSystemMetrics(win32con.SM_CXVIRTUALSCREEN)
        except Exception:
            virt_left, virt_right = -10000, 10000

        # 如果 sidebar 右边缘已飘到屏外左 → 真完全看不见,要 fallback
        # 或者 x 太靠左,可见部分 < 50% → 也 fallback
        visible_left = max(x, virt_left)
        visible_right = min(x + w, virt_right)
        visible_w = max(0, visible_right - visible_left)
        if visible_w < w * 0.5:
            # fallback:放千牛右侧 (x + sidebar_width = qianniu_right + sidebar_width)
            # 由 follow 传入的 (x, y, w, h) 是 sidebar 想要的 rect,
            # 反推 qianniu_left = x + sidebar_width  → qianniu_right 不知道
            # 所以这里直接用 hwnd 重查千牛位置
            qn_hwnd = self.pin_hwnd or 0
            if not qn_hwnd:
                from .seller import find_qianniu_window
                qn_hwnd = find_qianniu_window() or 0
            if qn_hwnd:
                try:
                    ql, qt_, qr, qb = win32gui.GetWindowRect(qn_hwnd)
                    new_x = qr  # 紧贴千牛右边
                    new_y = qt_
                    new_h = qb - qt_
                    # 右侧也要检查不超出虚拟桌面
                    if new_x + w > virt_right:
                        # 再 fallback:覆盖到千牛左边内侧 (作为最后手段)
                        new_x = max(virt_left, ql)
                    return new_x, new_y, w, new_h
                except Exception:
                    pass
        return x, y, w, h

    def _on_vis(self, vis: bool):
        if vis:
            if self._first_geo_seen:
                self.show()
            # 若还没拿到第一帧 geometry,继续等(避免 Qt 默认位置闪)
        else:
            self.hide()

    def _on_hwnd_dead(self):
        print(f"[sidebar] pinned hwnd 已关闭,退出", file=sys.stderr)
        self.close()

    def _on_seller_changed(self, tb_id: str, nick: str):
        if nick == self.shop:
            return
        self.tb_id, self.shop = tb_id, nick
        self.shop_chip.setText(nick + (f" · {tb_id}" if tb_id else ""))
        self.setWindowTitle(f"千牛 AI · {nick}")
        self.pending.set_shop(nick)
        self.orders.set_shop(nick)
        self.products.set_shop(nick)
        self.settings.set_seller(nick, tb_id)

    # ============== 任务队列(气泡 = 唯一任务源)==============

    def _start_buyer_queue(self):
        """显式 buyer 任务队列 + 单 worker 串行处理。
        每个气泡 emit nick → enqueue → worker 取出处理 → 完成释放 → 取下一个。
        同 buyer 已在队列时不重复入(若买家又发新消息,千牛会重冒新气泡触发新任务)。
        """
        import collections, threading
        self._buyer_q = collections.deque()
        self._buyer_q_set: set = set()
        self._buyer_q_lock = threading.Lock()
        self._buyer_q_event = threading.Event()
        self._buyer_q_running = True

        def _worker():
            while self._buyer_q_running:
                self._buyer_q_event.wait(timeout=1.0)
                while self._buyer_q_running:
                    with self._buyer_q_lock:
                        if not self._buyer_q:
                            self._buyer_q_event.clear()
                            break
                        nick, tb_id, content = self._buyer_q.popleft()
                    try:
                        self._handle_popup_pipeline(nick, tb_id, content)
                    except Exception as e:
                        print(f"[queue] pipeline err for {nick!r}: {e}",
                               file=sys.stderr)
                    finally:
                        # 处理完释放队列里的 buyer 标记 → 后续同 buyer 新气泡可入
                        with self._buyer_q_lock:
                            self._buyer_q_set.discard(nick)
                        print(f"[queue] -{nick!r} 处理完(剩余 {len(self._buyer_q)})",
                               file=sys.stderr)

        threading.Thread(target=_worker, daemon=True, name="buyer-queue-worker").start()
        print(f"[sidebar] 任务队列 worker 已启(气泡=任务源)", file=sys.stderr)

    # ============== popup listener (主路径,唯一信号源) ==============

    def _start_popup_listener(self):
        """监听千牛新消息气泡通知,有就立即切对话扫。比 ReceptionScanner 实时,
        UX 也好(没新消息不切)。"""
        try:
            self.popup_listener = PopupListener(shop=self.shop)
            self.popup_listener.new_popup.connect(self._on_popup)
            self.popup_listener.start()
            print(f"[sidebar] popup listener 已启动(shop={self.shop})", file=sys.stderr)
        except Exception as e:
            print(f"[sidebar] popup listener 启动失败: {e}", file=sys.stderr)
            self.popup_listener = None

    def _start_bridge_listener(self):
        """启动 JS 桥(ws://127.0.0.1:18888)接收千牛 chat webview 实时事件.

        优先:CDP 自动注入 inject.js(需千牛带 --remote-debugging-port=9333,
              但 Alibaba launcher 通常会过滤这个 flag).
        兜底:把 inject.js 复制到剪贴板,提示用户在千牛 F12 console 按 Ctrl+V+Enter.
        """
        try:
            self.bridge_listener = BridgeListener()
            self.bridge_listener.new_popup.connect(self._on_popup)
            self.bridge_listener.outbound_seen.connect(self._on_outbound_seen)
            self.bridge_listener.panel_update.connect(self._on_panel_update)
            self.bridge_listener.bridge_status.connect(
                lambda s: print(f"[sidebar] bridge status -> {s}", file=sys.stderr))
            self.bridge_listener.clipboard_inject_request.connect(self._on_clipboard_inject_request)
            self.bridge_listener.bridge_status.connect(self._on_bridge_status_changed)
            self.bridge_listener.start()
            # 注册到 qn_outbound_uia,让 send_text 能走 imsdk.sendMessage 直发(免 UIA)
            try:
                from qn_outbound_uia import register_bridge_listener
                register_bridge_listener(self.bridge_listener)
            except Exception as e:
                print(f"[sidebar] register_bridge_listener 失败: {e}", file=sys.stderr)
            print("[sidebar] bridge listener 已启动 (ws://127.0.0.1:18888/qn)",
                  file=sys.stderr)
        except Exception as e:
            print(f"[sidebar] bridge listener 启动失败: {e}", file=sys.stderr)
            self.bridge_listener = None

    def _on_clipboard_inject_request(self, content: str):
        """bridge 提示:把 inject.js 复制到剪贴板,告诉用户怎么粘."""
        try:
            from PySide6.QtWidgets import QApplication
            QApplication.clipboard().setText(content)
            print("[sidebar] ✅ inject.js 已复制到剪贴板", file=sys.stderr)
            print("[sidebar] 👉 切到千牛聊天窗 → F12 console → Ctrl+V → Enter",
                  file=sys.stderr)
        except Exception as e:
            print(f"[sidebar] 剪贴板写入失败: {e}", file=sys.stderr)

    def _on_bridge_status_changed(self, status: str):
        """bridge_listener.bridge_status 信号 → 按钮颜色 + tooltip 更新.

        status: "listening" | "connected" | "disconnected" | "alive" | "stale"
        """
        # 映射:alive/connected → 绿; 其他 → 红
        if status in ("alive", "connected"):
            self._set_bridge_btn_state("alive")
        elif status == "stale":
            self._set_bridge_btn_state("stale")
        else:  # listening / disconnected
            self._set_bridge_btn_state("dead")

    def _set_bridge_btn_state(self, state: str):
        """state: 'alive' (绿) | 'stale' (橙) | 'dead' (红).
        改 background + tooltip,文字始终 📋."""
        if state == "alive":
            bg, tip = "#22c55e", "✅ JS 活着,心跳正常\n点击重新复制 inject.js"
        elif state == "stale":
            bg, tip = "#f59e0b", "⚠ JS 心跳停了 (>15s),可能 F12 关了 / 页面刷新\n点击复制 → 千牛 F12 重粘"
        else:  # dead
            bg, tip = "#ef4444", "❌ JS 没连上 (千牛 F12 没粘 inject.js)\n点击复制 → 千牛 F12 console → Ctrl+V → Enter"
        self.copy_inject_btn.setStyleSheet(
            f"QPushButton {{ background:{bg}; color:white; border-radius:4px; "
            f"border:none; font-size:13px; padding:0; }}"
            f"QPushButton:hover {{ background:{bg}; opacity:0.85; }}"
        )
        self.copy_inject_btn.setToolTip(tip)

    def _copy_inject_js_to_clipboard(self):
        """[📋] header 按钮:把 tools/qn_chat_inject.js 全文复制到剪贴板,
        按钮文字临时变 ✅ 1 秒提示成功."""
        from pathlib import Path
        from PySide6.QtWidgets import QApplication
        try:
            # tools/qn_sidebar_qt/app.py → tools/qn_chat_inject.js
            p = Path(__file__).resolve().parent.parent / "qn_chat_inject.js"
            content = p.read_text(encoding="utf-8")
            QApplication.clipboard().setText(content)
            self.copy_inject_btn.setText("✅")
            QTimer.singleShot(1200, lambda: self.copy_inject_btn.setText("📋"))
            print(f"[sidebar] 📋 inject.js 已复制 ({len(content)} 字符) → 千牛 F12 → Ctrl+V → Enter",
                  file=sys.stderr)
        except Exception as e:
            self.copy_inject_btn.setText("❌")
            QTimer.singleShot(1500, lambda: self.copy_inject_btn.setText("📋"))
            print(f"[sidebar] 复制 inject.js 失败: {e}", file=sys.stderr)

    def _copy_panel_js_to_clipboard(self):
        """[👤] 复制 panel_inject.js — 粘到客服信息面板 webview F12."""
        from pathlib import Path
        from PySide6.QtWidgets import QApplication
        try:
            p = Path(__file__).resolve().parent.parent / "qn_panel_inject.js"
            content = p.read_text(encoding="utf-8")
            QApplication.clipboard().setText(content)
            self.copy_panel_btn.setText("✅")
            QTimer.singleShot(1200, lambda: self.copy_panel_btn.setText("👤"))
            print(f"[sidebar] 👤 panel_inject.js 已复制 ({len(content)} 字符)",
                   file=sys.stderr)
            print(f"[sidebar] → 在 理客服信息面板(非聊天)F12 console → Ctrl+V → Enter",
                   file=sys.stderr)
        except Exception as e:
            self.copy_panel_btn.setText("❌")
            QTimer.singleShot(1500, lambda: self.copy_panel_btn.setText("👤"))
            print(f"[sidebar] 复制 panel_inject.js 失败: {e}", file=sys.stderr)

    def _on_panel_update(self, buyer_nick: str, panel: dict):
        """panel inject 推过来的买家画像实时缓存。
        key = buyer_nick(同 chat 里的 fromnick),AI pipeline 用。"""
        if not buyer_nick:
            return
        self._buyer_panel_cache[buyer_nick] = panel

    def _on_outbound_seen(self, buyer: str, content: str, mtype: str):
        """JS bridge 看到我们(店家/AI)发出去的消息 → 写库当 assistant 行,
        让 AI 下次 build_messages 拉 history 时看到完整上下文。

        去重:与 store 里该 buyer 最近 3 条 assistant 完全相同文本 → 视为
        ai_brain / pending 已通过 record_outbound 写过的回声,不再重复写。
        """
        if not buyer or not content:
            return
        try:
            recent = self.store.recent_turns(shop=self.shop, buyer=buyer, k=3)
            for t in recent:
                if (t.get("role") == "assistant"
                    and (t.get("content") or "").strip() == content.strip()):
                    return       # 内部 pipeline 已记过
        except Exception:
            pass
        try:
            self.store.record_outbound(
                shop=self.shop, buyer=buyer, text=content,
                ai_decision=f"bridge_native|type={mtype}",
            )
            print(f"[bridge→store] outbound buyer={buyer} type={mtype} text={content[:60]}",
                   file=sys.stderr)
        except Exception as e:
            print(f"[bridge→store] record_outbound err: {e}", file=sys.stderr)

    def _on_popup(self, nick: str, tb_id: str, content: str):
        """气泡/桥触发 = 唯一任务源。仅 enqueue 触发里的 buyer,worker 串行处理。
        队列内同 buyer 不重复入(已在队列等的就合并)。
        额外:同 buyer 3s 窗口去重 — JS bridge 和 popup_listener 双源会 50-200ms 内
        各 emit 一次同消息,3s 窗口能保证只入队一次。"""
        target = nick or tb_id
        if not target:
            return
        # 同 buyer 3 秒窗口去重(account + time-window)— 防 JS+气泡双源重复
        import time as _time
        now = _time.time()
        if not hasattr(self, "_last_popup_ts"):
            self._last_popup_ts: dict[str, float] = {}
        last_ts = self._last_popup_ts.get(target, 0)
        if now - last_ts < 3.0:
            print(f"[queue] {target} 3s 内已收到同 buyer popup,跳过重复触发"
                   f" (距上次 {now - last_ts:.1f}s)", file=sys.stderr)
            return
        self._last_popup_ts[target] = now
        # 注册 nick → tb_id 映射 — aliim autosend 必须数字 ID
        if nick and tb_id:
            try:
                from qn_outbound_uia import register_buyer_tbid
                register_buyer_tbid(nick, tb_id)
            except Exception:
                pass
        print(f"[popup] 🔔 nick={nick!r} tb_id={tb_id!r} content={content[:30]!r}",
               file=sys.stderr)
        try:
            with self._buyer_q_lock:
                # 同 buyer 已在队列 → 不重复入(去重)
                if target in self._buyer_q_set:
                    print(f"[queue] {target} 已在队列,跳过重复入队", file=sys.stderr)
                    return
                self._buyer_q.append((target, tb_id, content))
                self._buyer_q_set.add(target)
                qlen = len(self._buyer_q)
            print(f"[queue] +{target!r} 入队(当前队列长度={qlen})", file=sys.stderr)
            self._buyer_q_event.set()
        except Exception as e:
            print(f"[queue] enqueue err: {e}", file=sys.stderr)

    def _handle_popup_pipeline(self, nick: str, tb_id: str, content: str):
        """完整 AI 客服 pipeline,纯事件驱动。每步打印 trace。"""
        target = nick or tb_id
        if not target:
            return
        log = lambda s: print(f"[pipe:{target}] {s}", file=sys.stderr, flush=True)

        # 注:之前有个 "buyer 不在接待列表 → 跳过" 的防护,目的是防止 _click_buyer_in_list
        # 对不存在 buyer 浪费 15s UIA walk。现在切对话已改走 ensure_chat_with(aliim 优先,
        # 700ms),不依赖接待列表 TreeItem,该防护多余且会因 cache 抓错(分组节点而非买家)
        # 而误杀真买家 → 已删除。

        # 1. 检查 AI 模式
        ai_mode = cfg.get_ai_mode(self.shop)
        if ai_mode == "off":
            log("AI 模式=off → 跳过")
            return
        log(f"AI 模式={ai_mode}")
        # 2. 检查该 buyer 是否已转人工(ai_paused)
        try:
            state = self.store.session_state(shop=self.shop, buyer=target)
            if state.get("ai_paused"):
                log("已转人工 → 跳过")
                return
        except Exception:
            pass

        from qn_outbound_uia import (
            SEND_LOCK, ensure_chat_with, find_chatview, chatview_active_buyer,
        )

        # 3. 记录原激活 buyer(扫完恢复)
        original = None
        try:
            cv = find_chatview()
            if cv: original = chatview_active_buyer(cv)
        except Exception: pass
        log(f"original_buyer={original!r}")

        log("等 SEND_LOCK...")
        t0 = time.time()
        with SEND_LOCK:
            log(f"得 SEND_LOCK ({time.time()-t0:.1f}s)")

            # ⭐ 快速路径:气泡 content 当 user_msg。但要排除 buyer-list 垃圾文本
            # (列表项展示的是 "昵称+末次活动时间",图片消息时无 preview → 抓回来全是垃圾)
            user_msg = (content or "").strip()
            user_msg_meta = "source=popup_content"
            already_switched = False
            # 检测垃圾:如果 content 包含 buyer 昵称 + 日期(YYYY-M-D HH:MM:SS) 几乎肯定是 list-item
            import re as _re
            looks_junk = bool(
                user_msg and target and target.replace(" ", "") in user_msg.replace(" ", "")
                and _re.search(r'\d{4}-\d{1,2}-\d{1,2}\s*\d{1,2}:\d{2}', user_msg)
            )
            if user_msg and not looks_junk:
                log(f"用气泡 content 作 user_msg(跳过 scan_once): {user_msg[:30]!r}")
                try:
                    self.store.record_inbound(
                        shop=self.shop, buyer=target, mid=None, text=user_msg,
                        raw_meta=user_msg_meta,
                    )
                except Exception as e:
                    log(f"record_inbound err: {e}")
            else:
                # fallback:气泡没 content / 是垃圾 → 切对话+scan_once 拿真消息(含图)
                if looks_junk:
                    log(f"气泡 content 是 list-item 垃圾 ('{user_msg[:40]}'),fallback")
                else:
                    log("气泡无 content,fallback 切对话+scan_once")
                t0 = time.time()
                # ensure_chat_with: ① fast-path ② aliim:sendmsg URL 唤起(700ms,
                # 千牛后端按 nick/tb_id 找会话,不依赖 UI tab 是否在 "客服")
                # ③ UIA TreeItem 兜底
                if not ensure_chat_with(target):
                    log(f"❌ 切对话失败 ({time.time()-t0:.1f}s)")
                    return
                switch_dt = time.time() - t0
                if switch_dt >= 0.1:
                    time.sleep(0.15)
                log(f"切对话 OK ({switch_dt:.2f}s)")
                already_switched = True
                t0 = time.time()
                try:
                    self._scan_chatview_once()
                    log(f"scan_once OK ({time.time()-t0:.1f}s)")
                except Exception as e:
                    log(f"scan_once err: {e}")
                # 从 SessionStore 拿最近一条 inbound(含 raw_meta → 图片 media_path)
                try:
                    turns = self.store.recent_turns(shop=self.shop, buyer=target, k=5)
                    last = next((t for t in reversed(turns) if t.get("role") == "user"
                                 and (t.get("content") or "").strip()), None)
                    if last:
                        user_msg = last["content"]
                        user_msg_meta = last.get("raw_meta") or ""
                        log(f"scan 后最新 inbound: text={user_msg[:30]!r} "
                              f"meta={user_msg_meta[:60]!r}")
                except Exception as e:
                    log(f"recent_turns err: {e}")

            if not user_msg:
                log(f"无 user_msg → 跳过")
            else:
                log(f"调 AI: mode={ai_mode} msg={user_msg[:30]!r}")
                t0 = time.time()
                # 抢答闸基准时间戳 = 这条 inbound 写库的 ts(用 store 里
                # 该 buyer 最近一条 user 行的 ts;没有就用 now)
                _inbound_ts = int(time.time())
                try:
                    _last = self.store.recent_turns(shop=self.shop, buyer=target, k=3)
                    for _t in reversed(_last):
                        if _t.get("role") == "user":
                            _inbound_ts = int(_t.get("ts") or _inbound_ts)
                            break
                except Exception:
                    pass
                try:
                    from qn_ai_brain import respond
                    # auto: send=True 直发
                    # semi: send=False,管线层 write_to_input
                    # smart: send=True,ai_brain 内部按 ACTION 自分流
                    will_send = (ai_mode == "auto" or ai_mode == "smart")
                    r = respond(
                        self.shop, target, user_msg,
                        store=self.store, send=will_send,
                        skip_switch=already_switched,
                        user_msg_raw_meta=user_msg_meta,
                        mode=ai_mode,
                        inbound_ts=_inbound_ts,
                        buyer_panel=self._buyer_panel_cache.get(target),
                    )
                    log(f"respond 结束 ({time.time()-t0:.1f}s) "
                          f"sent={r.get('sent')} note={r.get('note','')}")

                    # semi 模式:respond 返 draft → 这里写到千牛输入框
                    if ai_mode == "semi" and r.get("reply"):
                        # semi 模式抢答闸:LLM 生成期间人工已先发 → 草稿也别覆盖输入框
                        if self.store.has_replied_after(shop=self.shop, buyer=target,
                                                         since_ts=_inbound_ts):
                            log("semi 抢答闸命中 → 不覆盖输入框")
                        else:
                            try:
                                from qn_outbound_uia import write_to_input
                                ok = bool(write_to_input(
                                    target, r["reply"],
                                    skip_switch=already_switched,
                                ))
                                log(f"semi 写输入框 ok={ok}")
                            except Exception as e:
                                log(f"semi write_to_input err: {e}")

                    if r.get("sent"):
                        preview = (r.get("reply") or "")[:40]
                        log(f"✅ {preview!r}")
                    elif r.get("error"):
                        log(f"❌ {r['error']}")
                    elif r.get("note"):
                        log(f"ℹ {r['note']}")
                except Exception as e:
                    import traceback
                    log(f"respond 异常: {e}")
                    log(traceback.format_exc())

        log("pipeline 完成")
        # 切回原 buyer 异步:发完消息立即结束 pipeline,切回放后台 daemon
        # (用户体验:不阻塞 SEND_LOCK,后续 popup 能立刻继续)
        if original and original != target:
            def _switch_back():
                from qn_outbound_uia import SEND_LOCK as _L, ensure_chat_with as _switch
                with _L:
                    try: _switch(original)
                    except Exception: pass
            import threading
            threading.Thread(target=_switch_back, daemon=True, name="switch-back").start()

    def _warmup_uia_cache(self):
        """sidebar 启动时预热所有 UIA 缓存:
        - titlename 节点(chatview_active_buyer fast-path,免 1.7s walk)
        - input + send button 节点(send_text fast-path,免 7s walk)
        - 接待列表 buyer 列表(popup nick 黑白名单过滤,免 5s walk)
        没预热的话第一次气泡来都要现 walk,延迟堆积 ~13s。
        """
        def _do():
            time.sleep(2)    # 等 sidebar UI 稳定
            import time as _t
            try:
                from qn_outbound_uia import (
                    find_chatview, chatview_active_buyer, find_input_and_send,
                )
                from qn_sidebar_qt.reception_scanner import list_reception_buyers

                t0 = _t.time()
                cv = find_chatview()
                if cv:
                    chatview_active_buyer(cv)   # 缓存 titlename 节点
                t1 = _t.time()
                find_input_and_send()           # 缓存 input/btn 节点
                t2 = _t.time()
                buyers = list_reception_buyers()
                # 缓存到 popup_listener 实例
                if hasattr(self, "popup_listener") and self.popup_listener:
                    self.popup_listener._buyer_cache = set(buyers)
                    self.popup_listener._buyer_cache_ts = _t.time()
                t3 = _t.time()
                print(f"[warmup] titlename={t1-t0:.1f}s "
                       f"input/btn={t2-t1:.1f}s "
                       f"buyer列表={t3-t2:.1f}s buyers={len(buyers)}",
                       file=sys.stderr)
            except Exception as e:
                print(f"[warmup] err: {e}", file=sys.stderr)
        import threading
        threading.Thread(target=_do, daemon=True, name="warmup").start()


    def _scan_chatview_once(self):
        """一次性读当前 ChatView,写 inbound 到 SessionStore。
        强制 first_time=True 走 _record_history 路径 — 只写库不 emit 实时打印,
        避免日志被切对话时的历史回填刷屏。"""
        if not hasattr(self, "_chat_poller"):
            from qn_inbound_uia_poll import ChatViewPoller
            self._chat_poller = ChatViewPoller(
                out_queue=None,
                db_path="data/qn_sessions.db",
                default_shop=self.shop,
            )
        from qn_inbound_uia_poll import find_chat_views, walk, parse_messages
        chats = [w for w in find_chat_views()
                  if self.shop in (getattr(w, "Name", "") or "")]
        if not chats:
            return
        for win in chats:
            wid = win.Name or "unknown"
            flat = walk(win, max_depth=35, limit=10000)
            msgs = parse_messages(flat)
            for m in msgs:
                # first_time=True 强制走静默 record_history 路径
                self._chat_poller._handle(win_id=wid, msg=m, first_time=True)

    # ============== refresh timer ==============

    def _start_refresh_timer(self):
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._timer.start(REFRESH_DB_MS)

    def _tick(self):
        # 只刷待回复 tab(其它 tab 是按钮触发)
        if self.tabs.currentWidget() is self.pending:
            self.pending.refresh()

    # ============== misc ==============

    def _on_ai_toggled(self, on: bool):
        # 兼容 — 真正的状态文案由 _on_ai_mode_changed 设
        self.status_dot.set_state("on" if on else "off",
                                    self._mode_label(cfg.get_ai_mode(self.shop)))

    def _on_ai_mode_changed(self, mode: str):
        self.status_dot.set_state("off" if mode == "off" else "on",
                                    self._mode_label(mode))

    @staticmethod
    def _mode_label(mode: str) -> str:
        return {
            "auto":  "AI 全自动",
            "semi":  "AI 半自动(草稿)",
            "smart": "AI 智能判断",
            "off":   "AI 未启动",
        }.get(mode, "AI ?")

    def closeEvent(self, e):
        try:
            self.follow.stop()
        except Exception:
            pass
        try:
            if getattr(self, "popup_listener", None):
                self.popup_listener.stop()
        except Exception:
            pass
        try:
            if getattr(self, "bridge_listener", None):
                self.bridge_listener.stop()
        except Exception:
            pass
        try:
            self._buyer_q_running = False
            self._buyer_q_event.set()
        except Exception:
            pass
        if self._hook:
            try: self._hook.uninstall()
            except Exception: pass
        super().closeEvent(e)


# ============== launcher ==============

def _spawn_per_qianniu(this_file: str):
    """多账号:为每个千牛 hwnd 拉起一个子进程。"""
    import subprocess
    wins = find_all_qianniu_windows()
    if not wins:
        print("[launcher] 没找到千牛主窗口,等启动后重试", file=sys.stderr)
        return
    if len(wins) == 1:
        print(f"[launcher] 单千牛: hwnd={wins[0][0]:#x} title={wins[0][1]}")
        run(pin_hwnd=wins[0][0])
        return
    procs = []
    for hwnd, title in wins:
        print(f"[launcher] spawn: hwnd={hwnd:#x} {title}")
        p = subprocess.Popen(
            [sys.executable, this_file, "--hwnd", str(hwnd)],
            creationflags=subprocess.CREATE_NEW_CONSOLE if sys.platform == "win32" else 0,
        )
        procs.append(p)
    print(f"[launcher] 启动 {len(procs)} 个 sidebar 子进程,Ctrl-C 退出本启动器")
    try:
        for p in procs: p.wait()
    except KeyboardInterrupt:
        for p in procs:
            try: p.terminate()
            except Exception: pass


def run(*, pin_hwnd: int | None = None, shop: str | None = None,
         db_path: str = "data/qn_sessions.db"):
    app = QApplication.instance() or QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(True)
    sb = Sidebar(db_path=db_path, shop=shop, pin_hwnd=pin_hwnd)
    sb.show()
    sys.exit(app.exec())


def main():
    import argparse
    ap = argparse.ArgumentParser(prog="qn_sidebar_qt",
                                  description="千牛 AI 吸附栏 (PySide6)")
    ap.add_argument("--hwnd", type=lambda x: int(x, 0), default=None,
                    help="(可选)固定跟随的千牛主窗 hwnd")
    ap.add_argument("--shop", default=None, help="(可选)初始 shop 名(自动检测时不需要)")
    ap.add_argument("--launch-all", action="store_true",
                    help="多账号:每个千牛实例自动拉一个子进程")
    args = ap.parse_args()

    if args.launch_all and not args.hwnd:
        _spawn_per_qianniu(__file__)
        return
    if args.hwnd:
        run(pin_hwnd=args.hwnd, shop=args.shop)
        return
    # 默认:多账号自动 spawn,单账号直跑
    wins = find_all_qianniu_windows()
    if len(wins) > 1:
        print(f"[main] 检测到 {len(wins)} 个千牛实例,自动多进程:")
        for h, t in wins: print(f"   hwnd={h:#x}  {t}")
        _spawn_per_qianniu(__file__)
    else:
        run(pin_hwnd=wins[0][0] if wins else None, shop=args.shop)


if __name__ == "__main__":
    main()
