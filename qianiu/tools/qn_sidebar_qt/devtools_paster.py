"""自动把 inject.js 粘到千牛 chat webview 的 F12 DevTools console.

千牛 chat webview 的 DevTools 是一个独立的 Chromium 窗口,标题:
    "DevTools - https://alires-webui/web_chat-packer/recent.html?debug=true"

策略:
  1. EnumWindows 找标题含 "DevTools" + "alires" 的窗口
  2. 把 inject.js 写入 Windows 剪贴板
  3. 把窗口拉到前台
  4. UIA 找 console 输入框 (EditControl,通常是 DevTools document 下唯一可编辑的)
  5. SetFocus + SendKeys Ctrl+V + Enter

调用:
    from devtools_paster import auto_paste_inject
    ok, msg = auto_paste_inject(content)
"""
from __future__ import annotations

import sys
import time
from typing import Tuple, List


def _find_devtools_windows() -> List[tuple]:
    """返回 [(hwnd, title)] — 标题含 DevTools+alires 的所有窗口."""
    import win32gui
    found = []

    def cb(hwnd, _):
        if not win32gui.IsWindowVisible(hwnd):
            return
        title = win32gui.GetWindowText(hwnd) or ""
        if "DevTools" in title and ("alires" in title or "web_chat" in title or "recent" in title):
            found.append((hwnd, title))
    win32gui.EnumWindows(cb, None)
    return found


def _set_clipboard(text: str) -> bool:
    import win32clipboard
    import win32con
    for attempt in range(3):
        try:
            win32clipboard.OpenClipboard()
            try:
                win32clipboard.EmptyClipboard()
                win32clipboard.SetClipboardData(win32con.CF_UNICODETEXT, text)
            finally:
                win32clipboard.CloseClipboard()
            return True
        except Exception:
            time.sleep(0.1)
    return False


def _os_send_keys_ctrl_v_enter():
    """OS 级 SendInput 模拟 Ctrl+V + Enter,比 UIA SendKeys 稳定."""
    import win32api
    import win32con
    VK_CONTROL = 0x11
    VK_V = 0x56
    VK_RETURN = 0x0D
    KEYUP = win32con.KEYEVENTF_KEYUP
    # Ctrl down
    win32api.keybd_event(VK_CONTROL, 0, 0, 0)
    time.sleep(0.03)
    # V down
    win32api.keybd_event(VK_V, 0, 0, 0)
    time.sleep(0.03)
    # V up
    win32api.keybd_event(VK_V, 0, KEYUP, 0)
    time.sleep(0.03)
    # Ctrl up
    win32api.keybd_event(VK_CONTROL, 0, KEYUP, 0)
    time.sleep(0.20)
    # Enter
    win32api.keybd_event(VK_RETURN, 0, 0, 0)
    time.sleep(0.03)
    win32api.keybd_event(VK_RETURN, 0, KEYUP, 0)


def _force_foreground(hwnd) -> bool:
    """SetForegroundWindow 经常因为 'foreground lock' 失败,这里多招齐上."""
    import win32gui, win32con, win32api, win32process
    try:
        if win32gui.IsIconic(hwnd):
            win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
    except Exception:
        pass
    # AttachThreadInput trick: 把当前线程 input attach 到目标线程,绕过 foreground lock
    try:
        cur_tid = win32api.GetCurrentThreadId()
        tgt_tid, _ = win32process.GetWindowThreadProcessId(hwnd)
        if cur_tid != tgt_tid:
            try: win32process.AttachThreadInput(cur_tid, tgt_tid, True)
            except Exception: pass
        try:
            win32gui.BringWindowToTop(hwnd)
            win32gui.SetForegroundWindow(hwnd)
            win32gui.SetFocus(hwnd)
        except Exception:
            pass
        if cur_tid != tgt_tid:
            try: win32process.AttachThreadInput(cur_tid, tgt_tid, False)
            except Exception: pass
    except Exception:
        try: win32gui.BringWindowToTop(hwnd)
        except Exception: return False
    # 验证
    try:
        return win32gui.GetForegroundWindow() == hwnd
    except Exception:
        return False


def auto_paste_inject(content: str, timeout: float = 1.5) -> Tuple[bool, str]:
    """
    把 content 粘到千牛 chat webview 的 DevTools console.
    思路:剪贴板 + 强力拉前台 + OS 级 SendInput Ctrl+V + Enter.
    """
    try:
        import win32gui  # noqa
        import win32con  # noqa
    except ImportError:
        return False, "pywin32 not installed"

    wins = _find_devtools_windows()
    if not wins:
        return False, "找不到 DevTools 窗口"

    hwnd, title = wins[0]
    if not _set_clipboard(content):
        return False, "剪贴板写入失败"

    if not _force_foreground(hwnd):
        # 即使前台失败,继续尝试发 keys(可能仍能命中)
        print(f"[paster] 警告:DevTools 拉前台未确认成功,继续尝试发键", file=sys.stderr)
    time.sleep(0.4)   # 让焦点稳定

    # 尝试 Ctrl+` 切到 Console 面板(若已在 console 不影响)
    try:
        import win32api
        import win32con
        VK_CONTROL = 0x11
        VK_BACKQUOTE = 0xC0
        win32api.keybd_event(VK_CONTROL, 0, 0, 0); time.sleep(0.02)
        win32api.keybd_event(VK_BACKQUOTE, 0, 0, 0); time.sleep(0.02)
        win32api.keybd_event(VK_BACKQUOTE, 0, win32con.KEYEVENTF_KEYUP, 0); time.sleep(0.02)
        win32api.keybd_event(VK_CONTROL, 0, win32con.KEYEVENTF_KEYUP, 0)
        time.sleep(0.25)  # 等 console panel 渲染
    except Exception:
        pass

    # 主操作:OS 级 Ctrl+V + Enter
    try:
        _os_send_keys_ctrl_v_enter()
    except Exception as e:
        return False, f"SendInput 失败: {e}"

    return True, f"已粘到 DevTools: {title[:50]}"


def _find_edit_control(ctrl, depth: int = 8):
    """递归找一个 enabled 的 EditControl."""
    try:
        if depth <= 0:
            return None
        ct = getattr(ctrl, "ControlType", None)
        # 50004 = UIA_EditControlTypeId
        if ct == 50004 and getattr(ctrl, "IsEnabled", True):
            return ctrl
        for child in ctrl.GetChildren():
            r = _find_edit_control(child, depth - 1)
            if r:
                return r
    except Exception:
        return None
    return None


def _find_chat_webview_hwnd() -> int:
    """找千牛 chat webview 主窗 hwnd(标题"千牛消息聊天"或类似).返回 0 失败."""
    import win32gui
    found = []

    def cb(hwnd, _):
        if not win32gui.IsWindowVisible(hwnd):
            return
        title = win32gui.GetWindowText(hwnd) or ""
        # 千牛 chat 主窗标题:"千牛消息聊天" 或 包含买家昵称
        # 但避开 DevTools 窗口
        if "DevTools" in title:
            return
        cls = win32gui.GetClassName(hwnd) or ""
        if ("千牛消息聊天" in title or "Chrome_WidgetWin" in cls or "CefBrowserWindow" in cls):
            # 进一步过滤:必须是 AliRender.exe 进程
            try:
                import win32process
                _, pid = win32process.GetWindowThreadProcessId(hwnd)
                import psutil
                proc = psutil.Process(pid)
                if "AliRender" in (proc.name() or ""):
                    found.append((hwnd, title, cls))
            except Exception:
                pass
    win32gui.EnumWindows(cb, None)
    if not found:
        return 0
    # 优先标题含"千牛消息聊天"的
    for hwnd, title, _ in found:
        if "千牛消息聊天" in title:
            return hwnd
    return found[0][0]


def _send_f12(hwnd: int) -> bool:
    """对指定窗口发 F12 键(打开 DevTools)."""
    import win32gui
    import win32con
    import win32api
    try:
        # 方案 1:窗口拉前台 + SendInput VK_F12
        if win32gui.IsIconic(hwnd):
            win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
        try:
            win32gui.SetForegroundWindow(hwnd)
        except Exception:
            win32gui.BringWindowToTop(hwnd)
        time.sleep(0.2)
        # SendInput 模拟物理按键
        VK_F12 = 0x7B
        win32api.keybd_event(VK_F12, 0, 0, 0)
        time.sleep(0.05)
        win32api.keybd_event(VK_F12, 0, win32con.KEYEVENTF_KEYUP, 0)
        return True
    except Exception as e:
        print(f"[devtools_paster] _send_f12 err: {e}", file=sys.stderr)
        return False


def one_click_inject(content: str, open_f12_if_needed: bool = True) -> Tuple[bool, str]:
    """**一键注入**:自动找 chat webview → 按 F12(若没开)→ 等 DevTools → 粘贴 → Enter.

    Returns (ok, msg).
    """
    # 1. 查 DevTools 是否已开
    devs = _find_devtools_windows()
    if not devs:
        if not open_f12_if_needed:
            return False, "F12 没开,且 open_f12_if_needed=False"
        # 找 chat webview 然后按 F12
        chat_hwnd = _find_chat_webview_hwnd()
        if not chat_hwnd:
            return False, "找不到千牛 chat webview 窗口(确认千牛打开,有买家会话)"
        if not _send_f12(chat_hwnd):
            return False, "F12 按键发送失败"
        # 等 DevTools 出现 (最多 5s)
        deadline = time.time() + 5
        while time.time() < deadline:
            devs = _find_devtools_windows()
            if devs:
                break
            time.sleep(0.2)
        if not devs:
            return False, "F12 按了,但 5 秒内 DevTools 没出现"
        time.sleep(0.6)  # 让 DevTools UI 渲染完
    # 2. 粘贴
    return auto_paste_inject(content)


if __name__ == "__main__":
    # CLI 测试模式
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--file", default="tools/qn_chat_inject.js")
    ap.add_argument("--mode", choices=("paste", "one-click"), default="one-click",
                    help="paste=只粘贴(F12 已开);one-click=自动 F12 + 粘")
    args = ap.parse_args()
    with open(args.file, "r", encoding="utf-8") as f:
        content = f.read()
    fn = one_click_inject if args.mode == "one-click" else auto_paste_inject
    ok, msg = fn(content)
    print(f"{'OK' if ok else 'FAIL'}: {msg}", file=sys.stderr)
