"""跟随千牛主窗口的 QThread。100ms 轮询 hwnd 几何,信号转发主线程。"""
from __future__ import annotations

import time
import win32gui
from PySide6.QtCore import QThread, Signal

from .seller import find_qianniu_window, detect_qianniu_seller


# 主轮询从 100ms 降到 500ms — 拖动跟随由 WinEventHook 接管(0 延迟),
# polling 只兜底:hwnd 死了 / 千牛切账号(单账号模式)。
POLL_MS = 500
SELLER_RECHECK_S = 10


class FollowThread(QThread):
    geometry_changed = Signal(int, int, int, int)   # x, y, w, h
    visibility_changed = Signal(bool)               # show/hide
    hwnd_dead = Signal()                            # pin_hwnd 不再存在
    seller_changed = Signal(str, str)               # tb_id, nick (单账号检测模式)

    def __init__(self, pin_hwnd: int | None, sidebar_width: int):
        super().__init__()
        self.pin_hwnd = pin_hwnd
        self.sidebar_width = sidebar_width
        self._running = True
        self._last_geo: tuple[int, int, int, int] | None = None
        self._last_visible = True
        self._last_seller: str | None = None
        self._last_seller_check = 0.0
        # 给主线程读 — 当前正在跟随的千牛 hwnd(给 owner-window 用)
        self.current_hwnd: int | None = None

    def stop(self):
        self._running = False
        self.wait(2000)

    def run(self):
        while self._running:
            try:
                hwnd = self._resolve_hwnd()
                self.current_hwnd = hwnd
                if not hwnd:
                    self._set_visible(False)
                    time.sleep(0.5)
                    continue

                if win32gui.IsIconic(hwnd):
                    self._set_visible(False)
                    time.sleep(0.2)
                    continue

                # 千牛"关闭到托盘"= SW_HIDE(IsIconic=False 但 IsWindowVisible=False)
                if not win32gui.IsWindowVisible(hwnd):
                    self._set_visible(False)
                    time.sleep(0.2)
                    continue

                l, t, r, b = win32gui.GetWindowRect(hwnd)
                if l <= -2000 and t <= -2000:
                    # 完全飘出屏外(类似最小化前的死飘),不显示
                    self._set_visible(False)
                    time.sleep(0.2)
                    continue

                self._set_visible(True)
                my_x = l - self.sidebar_width
                my_y = t
                my_w = self.sidebar_width
                my_h = b - t
                geo = (my_x, my_y, my_w, my_h)
                if geo != self._last_geo:
                    self._last_geo = geo
                    self.geometry_changed.emit(*geo)
            except Exception:
                pass
            time.sleep(POLL_MS / 1000.0)

    # --- internal ---

    def _resolve_hwnd(self) -> int | None:
        if self.pin_hwnd:
            now = time.monotonic()
            if now - self._last_seller_check > SELLER_RECHECK_S:
                self._last_seller_check = now
                if not win32gui.IsWindow(self.pin_hwnd):
                    self.hwnd_dead.emit()
                    self._running = False
                    return None
            return self.pin_hwnd

        # 单账号:全局检测
        now = time.monotonic()
        if now - self._last_seller_check > SELLER_RECHECK_S:
            self._last_seller_check = now
            detected = detect_qianniu_seller()
            if detected and detected[1] != self._last_seller:
                self._last_seller = detected[1]
                self.seller_changed.emit(*detected)
        return find_qianniu_window()

    def _set_visible(self, vis: bool):
        if vis != self._last_visible:
            self._last_visible = vis
            self.visibility_changed.emit(vis)
