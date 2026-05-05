"""Win32 SetWinEventHook 助手 — 监听千牛 hwnd 的 LOCATIONCHANGE 事件,
   千牛动一像素就立即触发回调(同步,无 polling 延迟),sidebar 在同帧 reposition。

  Qt 6 在 Windows 上的事件循环内置 Win32 message pump,所以 WINEVENT_OUTOFCONTEXT
  hook 的 callback 会派到调用线程(主 GUI 线程)处理。
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt

# ---- constants ----
WINEVENT_OUTOFCONTEXT     = 0x0000
WINEVENT_SKIPOWNPROCESS   = 0x0002

EVENT_OBJECT_LOCATIONCHANGE = 0x800B
EVENT_SYSTEM_FOREGROUND     = 0x0003
EVENT_SYSTEM_MINIMIZESTART  = 0x0016
EVENT_SYSTEM_MINIMIZEEND    = 0x0017
EVENT_OBJECT_DESTROY        = 0x8001
EVENT_OBJECT_SHOW           = 0x8002
EVENT_OBJECT_HIDE           = 0x8003

OBJID_WINDOW = 0
OBJID_CURSOR = -9
OBJID_CARET  = -8

# ---- types ----
WinEventProcType = ctypes.WINFUNCTYPE(
    None,
    wt.HANDLE, wt.DWORD, wt.HWND, wt.LONG, wt.LONG, wt.DWORD, wt.DWORD,
)

_user32 = ctypes.windll.user32
_user32.SetWinEventHook.argtypes = [
    wt.DWORD, wt.DWORD, wt.HMODULE, WinEventProcType,
    wt.DWORD, wt.DWORD, wt.DWORD,
]
_user32.SetWinEventHook.restype = wt.HANDLE
_user32.UnhookWinEvent.argtypes = [wt.HANDLE]
_user32.UnhookWinEvent.restype = wt.BOOL


class QianNiuHook:
    """监听 1 个千牛 hwnd(及其进程)的位置变化事件。

       Hook 用 idProcess 参数过滤到千牛的 PID,WINEVENT_OUTOFCONTEXT 让回调跨进程递送。
       事件流量被 PID 过滤后已经很小,callback 内再用 hwnd 做精确匹配。
    """

    def __init__(self, target_hwnd: int, on_location_change, on_destroy=None,
                  on_minimize=None, on_restore=None,
                  on_hide=None, on_show=None, on_foreground=None):
        self.target_hwnd = target_hwnd
        self.on_location_change = on_location_change
        self.on_destroy = on_destroy
        self.on_minimize = on_minimize
        self.on_restore = on_restore
        self.on_hide = on_hide
        self.on_show = on_show
        self.on_foreground = on_foreground
        self._handles: list[int] = []
        # callback 必须保存引用 — 否则 GC 一收 ctypes hook 会 crash
        self._cb_ref = WinEventProcType(self._dispatch)
        # 拿千牛的 PID 用于 hook 过滤
        pid = wt.DWORD(0)
        _user32.GetWindowThreadProcessId(target_hwnd, ctypes.byref(pid))
        self._pid = pid.value

    def install(self) -> bool:
        """安装 hook。成功返回 True。"""
        if not self._pid:
            return False

        # 1. LOCATIONCHANGE — 拖动/resize
        h1 = _user32.SetWinEventHook(
            EVENT_OBJECT_LOCATIONCHANGE, EVENT_OBJECT_LOCATIONCHANGE,
            None, self._cb_ref,
            self._pid, 0,
            WINEVENT_OUTOFCONTEXT | WINEVENT_SKIPOWNPROCESS,
        )
        if h1: self._handles.append(h1)

        # 2. MINIMIZESTART / MINIMIZEEND — 最小化/恢复
        h2 = _user32.SetWinEventHook(
            EVENT_SYSTEM_MINIMIZESTART, EVENT_SYSTEM_MINIMIZEEND,
            None, self._cb_ref,
            self._pid, 0,
            WINEVENT_OUTOFCONTEXT | WINEVENT_SKIPOWNPROCESS,
        )
        if h2: self._handles.append(h2)

        # 3. DESTROY — 千牛关掉
        h3 = _user32.SetWinEventHook(
            EVENT_OBJECT_DESTROY, EVENT_OBJECT_DESTROY,
            None, self._cb_ref,
            self._pid, 0,
            WINEVENT_OUTOFCONTEXT | WINEVENT_SKIPOWNPROCESS,
        )
        if h3: self._handles.append(h3)

        # 4. SHOW / HIDE — 千牛"关闭到托盘"= SW_HIDE,需要这条 sidebar 才会跟着隐藏
        h4 = _user32.SetWinEventHook(
            EVENT_OBJECT_SHOW, EVENT_OBJECT_HIDE,
            None, self._cb_ref,
            self._pid, 0,
            WINEVENT_OUTOFCONTEXT | WINEVENT_SKIPOWNPROCESS,
        )
        if h4: self._handles.append(h4)

        # 5. FOREGROUND — 全局监听(idProcess=0),任何 app 切到前台都触发
        # 用来让 sidebar 主动 sync z-order 紧贴千牛(替代单靠 owner-window 关系,
        # 后者在 Qt frameless+Tool 组合下时灵时不灵)
        h5 = _user32.SetWinEventHook(
            EVENT_SYSTEM_FOREGROUND, EVENT_SYSTEM_FOREGROUND,
            None, self._cb_ref,
            0, 0,    # idProcess=0 → 全局,捕获所有 app 切换
            WINEVENT_OUTOFCONTEXT | WINEVENT_SKIPOWNPROCESS,
        )
        if h5: self._handles.append(h5)

        return bool(self._handles)

    def uninstall(self):
        for h in self._handles:
            try: _user32.UnhookWinEvent(h)
            except Exception: pass
        self._handles.clear()

    # ---- internal dispatch ----

    def _dispatch(self, hWinEventHook, event, hwnd, idObject, idChild,
                   dwEventThread, dwmsEventTime):
        # 过滤:只关心目标 hwnd 自己(OBJID_WINDOW = 0)
        try:
            if event == EVENT_OBJECT_LOCATIONCHANGE:
                if hwnd == self.target_hwnd and idObject == OBJID_WINDOW:
                    if self.on_location_change:
                        self.on_location_change()
            elif event == EVENT_SYSTEM_MINIMIZESTART:
                if hwnd == self.target_hwnd and self.on_minimize:
                    self.on_minimize()
            elif event == EVENT_SYSTEM_MINIMIZEEND:
                if hwnd == self.target_hwnd and self.on_restore:
                    self.on_restore()
            elif event == EVENT_OBJECT_DESTROY:
                if hwnd == self.target_hwnd and idObject == OBJID_WINDOW:
                    if self.on_destroy:
                        self.on_destroy()
            elif event == EVENT_OBJECT_HIDE:
                if hwnd == self.target_hwnd and idObject == OBJID_WINDOW:
                    if self.on_hide:
                        self.on_hide()
            elif event == EVENT_OBJECT_SHOW:
                if hwnd == self.target_hwnd and idObject == OBJID_WINDOW:
                    if self.on_show:
                        self.on_show()
            elif event == EVENT_SYSTEM_FOREGROUND:
                # 全局事件:任何 app 切到前台都触发,sidebar sync z-order
                if self.on_foreground:
                    self.on_foreground(hwnd)
        except Exception as e:
            # callback 抛异常会让 ctypes 报错满天飞 — 必须吞掉
            import sys
            print(f"[winhook] dispatch error: {e}", file=sys.stderr)
