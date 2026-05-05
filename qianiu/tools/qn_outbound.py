"""
Qianniu outbound sender — aliim: opens the right chat window, then SendInput
pastes content (text or image) and presses Enter.

Why this layout (empirically verified 2026-04-29 on 千牛 9.96):
- aliim:sendmsg honors `touid` + `siteid` only; `content` and `autosend` are
  silently dropped in 9.96. So we can't autosend via URL — but we CAN reliably
  open the correct buyer's chat window with one official protocol call.
- After the window is foreground, OS-level clipboard + key events do the rest.

Usage:
    from qn_outbound import send_text, send_image
    send_text("tb423108116229", "您好,订单已发货,请查收")
    send_image("tb423108116229", r"C:\path\to\product.png")
"""

from __future__ import annotations

import ctypes
import io
import subprocess
import sys
import time
import urllib.parse
from ctypes import wintypes
from pathlib import Path

WWCMD = r"D:\软件安装\千牛\9.96.00N\wwcmd.exe"
QN_WINDOW_CLASSES = ("Chrome_RenderWidgetHostHWND", "Qt5QWindowIcon", "QWidget")
WAIT_FOR_WINDOW_MS = 2500
PASTE_DEBOUNCE_MS = 150

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)


# ---------- clipboard helpers ----------

def _set_clipboard_text(text: str) -> None:
    import win32clipboard, win32con
    win32clipboard.OpenClipboard()
    try:
        win32clipboard.EmptyClipboard()
        win32clipboard.SetClipboardData(win32con.CF_UNICODETEXT, text)
    finally:
        win32clipboard.CloseClipboard()


def _set_clipboard_image(path: str) -> None:
    """Load image from disk and put it on the clipboard as CF_DIB."""
    from PIL import Image
    import win32clipboard, win32con
    img = Image.open(path).convert("RGB")
    buf = io.BytesIO()
    img.save(buf, "BMP")
    # CF_DIB expects BMP without the 14-byte BITMAPFILEHEADER
    data = buf.getvalue()[14:]
    win32clipboard.OpenClipboard()
    try:
        win32clipboard.EmptyClipboard()
        win32clipboard.SetClipboardData(win32con.CF_DIB, data)
    finally:
        win32clipboard.CloseClipboard()


# ---------- window helpers ----------

def _foreground_class() -> str:
    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return ""
    buf = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(hwnd, buf, 256)
    return buf.value


def _wait_for_qn_foreground(timeout_ms: int) -> bool:
    deadline = time.monotonic() + timeout_ms / 1000.0
    while time.monotonic() < deadline:
        cls = _foreground_class()
        if any(c in cls for c in QN_WINDOW_CLASSES):
            return True
        time.sleep(0.05)
    return False


# ---------- SendInput key events ----------

INPUT_KEYBOARD = 1
KEYEVENTF_KEYUP = 0x0002

VK_CONTROL = 0x11
VK_RETURN = 0x0D
VK_V = 0x56


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD),
                ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD),
                ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong))]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [("ki", KEYBDINPUT), ("padding", ctypes.c_byte * 32)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("u", _INPUT_UNION)]


def _key(vk: int, up: bool) -> INPUT:
    inp = INPUT()
    inp.type = INPUT_KEYBOARD
    inp.u.ki = KEYBDINPUT(vk, 0, KEYEVENTF_KEYUP if up else 0, 0, None)
    return inp


def _send_keys(seq: list[tuple[int, bool]]) -> None:
    arr = (INPUT * len(seq))(*[_key(vk, up) for vk, up in seq])
    user32.SendInput(len(seq), ctypes.byref(arr), ctypes.sizeof(INPUT))


def _paste_and_enter() -> None:
    _send_keys([
        (VK_CONTROL, False), (VK_V, False),
        (VK_V, True), (VK_CONTROL, True),
    ])
    time.sleep(PASTE_DEBOUNCE_MS / 1000.0)
    _send_keys([(VK_RETURN, False), (VK_RETURN, True)])


# ---------- main entry points ----------

def open_chat(buyer_tb_id: str) -> None:
    """Trigger aliim: protocol; Qianniu brings the buyer chat to foreground."""
    url = f"aliim:sendmsg?touid=cntaobao{urllib.parse.quote(buyer_tb_id)}&siteid=cntaobao"
    subprocess.Popen([WWCMD, url], close_fds=True)


def send_text(buyer_tb_id: str, text: str, *, wait_ms: int = WAIT_FOR_WINDOW_MS) -> bool:
    open_chat(buyer_tb_id)
    if not _wait_for_qn_foreground(wait_ms):
        print(f"[!] Qianniu window did not come foreground within {wait_ms}ms", file=sys.stderr)
        return False
    _set_clipboard_text(text)
    time.sleep(0.05)
    _paste_and_enter()
    return True


def send_image(buyer_tb_id: str, image_path: str, *, wait_ms: int = WAIT_FOR_WINDOW_MS) -> bool:
    if not Path(image_path).is_file():
        raise FileNotFoundError(image_path)
    open_chat(buyer_tb_id)
    if not _wait_for_qn_foreground(wait_ms):
        print(f"[!] Qianniu window did not come foreground within {wait_ms}ms", file=sys.stderr)
        return False
    _set_clipboard_image(image_path)
    time.sleep(0.1)
    _paste_and_enter()
    return True


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--to", required=True)
    ap.add_argument("--msg", help="text to send")
    ap.add_argument("--img", help="path to image file to send")
    args = ap.parse_args()
    if args.img:
        ok = send_image(args.to, args.img)
    elif args.msg:
        ok = send_text(args.to, args.msg)
    else:
        ap.error("--msg or --img required")
    print("[ok]" if ok else "[FAIL]")
