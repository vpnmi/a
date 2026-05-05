"""
Qianniu outbound — UIA control of chat input + PostMessage Enter to send.

Send pipeline (verified 2026-04-30 on 9.97):
  1. UIA SetValue writes directly to the QPlainTextEdit's value buffer
     (no clipboard, no keyboard events).
  2. UIA SetFocus puts the caret in the input widget (HasKeyboardFocus=True).
  3. PostMessage WM_KEYDOWN/WM_KEYUP VK_RETURN to ChatView.NativeWindowHandle.
     Qt routes the synthesized key event to the focused widget; the input's
     keyPressEvent fires; Qianniu's "按 Enter 发送" business handler sends.
     PostMessage is queued (NOT SendInput), so it does NOT steal global
     keyboard focus from the foreground app.

Why NOT InvokePattern on the 发送 button (tried & confirmed dead on 9.97):
  Qt's QPushButton.IInvokeProvider just calls click() internally — no real
  mousePressEvent fires, so Qianniu's send handler never triggers.
  The "send" semantic in 9.97 lives on the input widget's keyPressEvent
  (the dropdown next to the button shows "✓ 按 Enter 发送" by default).

Scope:
  - send_text(buyer, text)            text-only, fastest path
  - send_image(buyer, path)           via clipboard + SendInput Ctrl+V (UIA
                                       SetValue can't carry binary)
  - send_screenshot(buyer, region)    PIL.ImageGrab → clipboard → paste
  - click_screenshot_button(buyer)    invoke Qianniu's built-in 截图 button
                                       (user picks region; gets auto-pasted)

Each path:
  1. Make sure ChatView is showing the target buyer (aliim:sendmsg if not)
  2. Find the input EditControl + send Button via AutomationId suffix
  3. Set content, Invoke send button

Run standalone CLI:
    python tools/qn_outbound_uia.py --to tb423108116229 --msg "你好,有什么可以帮您"
    python tools/qn_outbound_uia.py --to tb423108116229 --img c:\\path\\img.png
    python tools/qn_outbound_uia.py --to tb423108116229 --screenshot
    python tools/qn_outbound_uia.py --to tb423108116229 --msg "test" --dry-run
"""

from __future__ import annotations

import argparse
import ctypes
import io
import os
import re
import subprocess
import sys
import threading
import time
import urllib.parse
from collections import deque
from pathlib import Path

import uiautomation as auto

_user32 = ctypes.WinDLL("user32", use_last_error=True)
_WM_KEYDOWN = 0x0100
_WM_KEYUP   = 0x0101
_VK_RETURN  = 0x0D
# Enter scan code 0x1C; lParam encodes (repeat=1, scan=0x1C, ext=0, ctx=0, prev=0/1, trans=0/1)
_LPARAM_KEYDOWN = 0x001C0001
_LPARAM_KEYUP   = 0xC01C0001
_SWP_NOSIZE     = 0x0001
_SWP_NOZORDER   = 0x0004
_SWP_NOACTIVATE = 0x0010
_SWP_SHOWWINDOW = 0x0040


class _MONITORINFO(ctypes.Structure):
    from ctypes import wintypes as _wt
    _fields_ = [("cbSize", _wt.DWORD), ("rcMonitor", _wt.RECT),
                ("rcWork", _wt.RECT), ("dwFlags", _wt.DWORD)]


def _post_enter_to(hwnd: int) -> None:
    """PostMessage WM_KEYDOWN/UP VK_RETURN to hwnd. Queued, non-blocking, no focus steal."""
    _user32.PostMessageW(hwnd, _WM_KEYDOWN, _VK_RETURN, _LPARAM_KEYDOWN)
    time.sleep(0.02)
    _user32.PostMessageW(hwnd, _WM_KEYUP,   _VK_RETURN, _LPARAM_KEYUP)


def _enum_monitor_rects() -> list[tuple[int, int, int, int]]:
    """返回所有真实 monitor 的 rcMonitor 列表 [(l,t,r,b), ...]"""
    from ctypes import wintypes as _wt
    monitors: list = []

    @ctypes.WINFUNCTYPE(_wt.BOOL, _wt.HMONITOR, _wt.HDC, ctypes.POINTER(_wt.RECT), _wt.LPARAM)
    def _cb(hmon, hdc, lprc, lp):
        monitors.append(hmon); return 1

    _user32.EnumDisplayMonitors(0, 0, _cb, 0)
    rects: list[tuple[int, int, int, int]] = []
    for hm in monitors:
        mi = _MONITORINFO(); mi.cbSize = ctypes.sizeof(_MONITORINFO)
        if _user32.GetMonitorInfoW(hm, ctypes.byref(mi)):
            r = mi.rcMonitor
            rects.append((r.left, r.top, r.right, r.bottom))
    return rects


def _ensure_chatview_onscreen(cv) -> bool:
    """ChatView 完全在所有 monitor 之外时,SetWindowPos 拉回主屏 (10,10)。
    与任一 monitor 相交 → 不动(尊重用户故意放副屏)。
    返回 True = 当前可见(挪了或本来可见),False = 拿不到 hwnd / monitor 列表。"""
    from ctypes import wintypes as _wt
    if not cv:
        return False
    hwnd = cv.NativeWindowHandle
    if not hwnd:
        return False
    r = _wt.RECT()
    if not _user32.GetWindowRect(hwnd, ctypes.byref(r)):
        return False
    wnd = (r.left, r.top, r.right, r.bottom)

    monitors = _enum_monitor_rects()
    if not monitors:
        return False

    def _intersects(a, b):
        al, at, ar, ab = a; bl, bt, br, bb = b
        return ar > bl and al < br and ab > bt and at < bb

    if any(_intersects(wnd, m) for m in monitors):
        return True

    # 完全离屏 → 挪到主屏(0,0 那个)左上角 (10, 10),保持原大小
    primary = next((m for m in monitors if m[0] == 0 and m[1] == 0), monitors[0])
    print(f"[recover] ChatView 完全离屏 rect={wnd},挪回 ({primary[0]+10},{primary[1]+10})",
          file=sys.stderr)
    _user32.SetWindowPos(hwnd, 0, primary[0] + 10, primary[1] + 10, 0, 0,
                         _SWP_NOSIZE | _SWP_NOZORDER | _SWP_NOACTIVATE | _SWP_SHOWWINDOW)
    time.sleep(0.3)
    return True

WWCMD = r"D:\软件安装\千牛\9.96.00N\wwcmd.exe"   # 9.96 wwcmd 仍由 9.97 注册表使用
INPUT_AID_SUFFIX = ".chatInputArea.plainTextEdit"
SEND_AID_SUFFIX = ".enterAreaKeyWidget.sendMsg"
SCREENSHOT_AID_SUFFIX = ".leftToolBarWidget.screenshot"
CLOSE_AID_SUFFIX = ".enterAreaKeyWidget.closecon"

CHATVIEW_TITLE_BUYER_RE = re.compile(r"^([^:]+(?::[^-]*)?)-接待中心$")

# 速率限制 + 串行(如有风控顾虑可调高)
PER_BUYER_MIN_INTERVAL_SEC = 3.0   # 同买家最少间隔(从 10s 降到 3s,AI 自动回复更快)
PER_SHOP_MAX_PER_MIN = 30          # 全店每分钟上限(从 6/min 升到 30/min,多买家不卡)
SEND_VERIFY_TIMEOUT_SEC = 3.0      # button.Click() 后千牛清空输入框正常 <200ms,
                                   # 慢机器/重负载下偶尔 1.5s+,3s 给足余量(原 1s 误判过)
# sidebar 启动时把 BridgeListener 注册进来,send_text 优先走 JS imsdk.sendMessage,
# UIA 当兜底(解决 verify_timeout / React Click 不响应等问题)
_BRIDGE_LISTENER = None

def register_bridge_listener(bl) -> None:
    """sidebar 启动 BridgeListener 后调:让 send_text 能走 bridge.send_msg_via_bridge。"""
    global _BRIDGE_LISTENER
    _BRIDGE_LISTENER = bl


# nick → tb_id 映射(数字 ID)— aliim autosend 必须用 tb_id 不是中文 nick
_NICK_TO_TBID: dict = {}

def register_buyer_tbid(nick: str, tb_id: str) -> None:
    """popup_listener / bridge_listener 收到含 tb_id 的事件时调用,
    让 aliim_send_autosend 能用数字 ID 拼 URL(否则 autosend 无效)。"""
    if nick and tb_id:
        _NICK_TO_TBID[nick] = str(tb_id).removeprefix("cntaobao")


def _resolve_buyer_uid(buyer: str) -> str:
    """nick → cntaobao{tb_id};买家是 tb_id 时直接前缀拼;否则查表;查不到回退 nick。"""
    if buyer.startswith("cntaobao"):
        return buyer
    # 已经是数字 tb_id 的话(纯数字)直接前缀
    if buyer.isdigit() or buyer.startswith("tb"):
        return "cntaobao" + buyer.removeprefix("tb")
    # 中文 nick → 查表
    tbid = _NICK_TO_TBID.get(buyer)
    if tbid:
        return "cntaobao" + tbid
    # 查不到 → 退回老行为(nick 直拼,切对话能用,autosend 不灵)
    return "cntaobao" + buyer

SEND_LOCK = threading.RLock()      # 全局发送锁(可重入):
                                   # _handle_popup_pipeline 持锁后调 respond → send_text
                                   # 也会 acquire 同一锁,RLock 同线程可重入避免死锁。
_last_send_per_buyer: dict[str, float] = {}
_recent_sends_ts: deque = deque(maxlen=200)


def _enforce_rate_limit(buyer: str):
    """阻塞直到满足速率限制(同买家间隔 + 全店速率)。"""
    now = time.monotonic()
    last = _last_send_per_buyer.get(buyer, 0.0)
    wait = max(0.0, PER_BUYER_MIN_INTERVAL_SEC - (now - last))
    if wait > 0:
        time.sleep(wait)
    # 全店速率
    while True:
        now = time.monotonic()
        cutoff = now - 60.0
        while _recent_sends_ts and _recent_sends_ts[0] < cutoff:
            _recent_sends_ts.popleft()
        if len(_recent_sends_ts) < PER_SHOP_MAX_PER_MIN:
            break
        time.sleep(0.5)


def _record_send(buyer: str):
    _last_send_per_buyer[buyer] = time.monotonic()
    _recent_sends_ts.append(time.monotonic())


# ---------- helpers ----------

def find_chatview():
    """返回当前 ChatView UIA control,或 None。"""
    for w in auto.GetRootControl().GetChildren():
        try:
            if w.ClassName == "ChatView":
                return w
        except Exception:
            pass
    return None


def find_by_aid_suffix(root, suffix: str, max_depth: int = 40):
    """递归查找 AutomationId 以 suffix 结尾的第一个控件。
    max_depth 控制 walk 深度,titlename 在 ~d=8,input/btn 在 ~d=12,
    限制深度可大幅减少消息历史区域的 walk 时间(message bubble 在 d=15+)。"""
    found: list = [None]
    def rec(c, d=0):
        if d > max_depth or found[0]:
            return
        try:
            aid = c.AutomationId or ""
            if aid.endswith(suffix):
                found[0] = c
                return
        except Exception:
            pass
        try:
            for ch in c.GetChildren():
                rec(ch, d + 1)
        except Exception:
            pass
    rec(root)
    return found[0]


_titlename_node_cache = None        # cached titleWidget.titlename TextControl


def chatview_active_buyer(cv) -> str | None:
    """获取当前 ChatView 激活的买家 nick。
    千牛 9.97 主窗 title 是 '<店铺>-接待中心',提取不出 buyer,
    但内部有个 ContentView.titleWidget.titlename TextControl 显示当前 buyer name。

    性能:find_by_aid_suffix 全 walk ~3s,缓存节点引用后 .Name 读取 ~0.01s。
    UIA 节点失效则 fallback 重新 walk。
    """
    global _titlename_node_cache
    if not cv:
        return None
    # 试用缓存(0.01s)
    if _titlename_node_cache is not None:
        try:
            n = (_titlename_node_cache.Name or "").strip()
            if n:
                return n
        except Exception:
            _titlename_node_cache = None    # 节点失效,重 walk
    # 限制 max_depth=12 大幅减少 walk(titlename 在 ~d=8,无需深入消息区)
    try:
        node = find_by_aid_suffix(cv, "titleWidget.titlename", max_depth=12)
        if node:
            _titlename_node_cache = node
            n = (node.Name or "").strip()
            if n:
                return n
    except Exception:
        pass
    # 兜底:解析主窗 title(老路径,接待中心 8.x 格式)
    try:
        title = cv.Name or ""
    except Exception:
        return None
    m = CHATVIEW_TITLE_BUYER_RE.match(title)
    if m:
        return m.group(1)
    return None


def ensure_chat_with(buyer: str, wait_sec: float = 1.5) -> bool:
    """如果 ChatView 当前不是 target buyer,切换并等待。返回是否切到位。

    策略顺序(快→慢):
      1. fast-path:已是 target → True
      2. **aliim:sendmsg URL 协议**(~1s,千牛后端查 nick 自动唤起,适合 tb 前缀
         ID 和**未改名的中文昵称**;改名后淘宝没同步的 nick 会失败)
      3. **UIA 点接待列表 TreeItem**(~3-7s walk;改名 buyer 唯一可用路径)
    """
    cv = find_chatview()
    if cv:
        cur = chatview_active_buyer(cv)
        if cur and (cur == buyer or buyer in cur):
            return True

    # 策略 2:aliim URL — 快路径(0.7s sleep + 1 次 walk verify ≈ 总 2.4s)
    full_uid = _resolve_buyer_uid(buyer)
    url = f"aliim:sendmsg?touid={urllib.parse.quote(full_uid)}&siteid=cntaobao"
    try:
        # os.startfile 走 ShellExecute,跟浏览器点 aliim 链接完全同一条 OS 路径
        # 比 subprocess.Popen([wwcmd, url]) 更"像用户交互",千牛不当自动化屏蔽
        os.startfile(url)
    except Exception as e:
        print(f"[!] aliim ShellExecute failed: {e},fallback wwcmd spawn", file=sys.stderr)
        try: subprocess.Popen([WWCMD, url], close_fds=True)
        except Exception as e2:
            print(f"[!] wwcmd launch failed: {e2}", file=sys.stderr)
    # 等千牛切对话稳定(0.7s 经验值),然后 invalidate cache 一次 walk 验证
    time.sleep(0.7)
    global _titlename_node_cache
    _titlename_node_cache = None
    cv2 = find_chatview()
    cur = chatview_active_buyer(cv2) if cv2 else None
    if cur and (cur == buyer or buyer in cur):
        return True

    # 策略 3:aliim 不响应(改名 buyer)→ fallback UIA 点 TreeItem
    print(f"[!] aliim 唤起 {buyer!r} 失败({wait_sec}s 内 ChatView 未切到),"
           f"fallback UIA 点 TreeItem", file=sys.stderr)
    if _click_buyer_in_list(buyer):
        deadline = time.monotonic() + wait_sec
        while time.monotonic() < deadline:
            cv = find_chatview()
            cur = chatview_active_buyer(cv) if cv else None
            if cur and (cur == buyer or buyer in cur):
                return True
            time.sleep(0.15)
        cv = find_chatview()
        if cv and chatview_active_buyer(cv):
            return True
    return False


def _click_buyer_in_list(buyer: str) -> bool:
    """在千牛接待中心的接待列表(TreeControl 下的 TreeItem)里
    找 name == buyer 的节点点击 → 切换 ChatView 到该买家。
    成功返回 True;没找到 / 点击失败返回 False。

    fast-path: 如果 ChatView 当前已激活 target,直接 return True(0 延迟)。

    如果用户当前不在 "客服" 主 tab(在订单/机器人/客户管理 等),
    买家列表 TreeItem 在 UIA 树里压根不可见 — 自动尝试激活 "客服" tab 后重试。
    """
    # ⭐ fast-path: 已经是 target,免切
    try:
        cv = find_chatview()
        if cv:
            cur = chatview_active_buyer(cv)
            if cur and (cur == buyer or buyer in cur or cur in buyer):
                return True
    except Exception:
        pass

    # 第 1 次直接试
    if _try_click_buyer_direct(buyer):
        return True

    # 失败 → 可能不在 客服 主 tab,激活后再试
    if _ensure_reception_tab_active():
        time.sleep(0.4)     # 等 UI re-render(React 树重建)
        if _try_click_buyer_direct(buyer):
            return True

    return False


def _try_click_buyer_direct(buyer: str) -> bool:
    """在接待中心窗口里直接搜 buyer 的 TreeItem 并点击。"""
    try:
        import uiautomation as auto
    except Exception:
        return False
    try:
        for w in auto.GetRootControl().GetChildren():
            try:
                title = w.Name or ""
            except Exception:
                continue
            if "接待中心" not in title:
                continue
            target = _find_tree_item(w, buyer, max_depth=20)
            if not target:
                continue
            try:
                sel = target.GetSelectionItemPattern()
                if sel:
                    sel.Select()
                    return True
            except Exception:
                pass
            try:
                target.Click(simulateMove=False)
                return True
            except Exception:
                pass
    except Exception:
        pass
    return False


def _ensure_reception_tab_active() -> bool:
    """确保接待中心顶部 '客服' tab 已激活(否则买家列表 TreeItem 在 UIA 看不见)。
    候选 tab 名按优先级:客服 / 接待 / 正在接待 / 聊天。
    返回 True 如果已激活或激活成功;False 找不到 tab(UI 变更或非接待中心)。
    """
    try:
        import uiautomation as auto
    except Exception:
        return False
    TAB_CANDIDATES = ("客服", "接待", "正在接待", "聊天")
    try:
        for w in auto.GetRootControl().GetChildren():
            try:
                title = w.Name or ""
            except Exception:
                continue
            if "接待中心" not in title:
                continue
            # tab 通常浅(2-6 层),max_depth 给小避免无谓耗时
            tab = _find_tab_item(w, TAB_CANDIDATES, max_depth=10)
            if not tab:
                # 退路:有些主题/版本千牛 tab 是 ButtonControl / TextControl
                tab = _find_clickable_by_name(w, TAB_CANDIDATES, max_depth=10)
            if not tab:
                continue
            # 已选中?
            try:
                sel = tab.GetSelectionItemPattern()
                if sel and sel.IsSelected:
                    return True
                if sel:
                    sel.Select()
                    print(f"[switch] 自动激活 '客服' tab → Select", file=sys.stderr)
                    return True
            except Exception:
                pass
            # 退路:Click
            try:
                tab.Click(simulateMove=False)
                print(f"[switch] 自动激活 '客服' tab → Click", file=sys.stderr)
                return True
            except Exception:
                pass
    except Exception:
        pass
    return False


def _find_tree_item(node, buyer: str, max_depth: int = 20):
    """递归找 ControlType=TreeItem 且 Name==buyer 的节点。"""
    if max_depth <= 0:
        return None
    try:
        ct = node.ControlTypeName
        name = node.Name or ""
        if ct == "TreeItemControl" and name == buyer:
            return node
        for c in node.GetChildren():
            r = _find_tree_item(c, buyer, max_depth - 1)
            if r:
                return r
    except Exception:
        pass
    return None


def _find_tab_item(node, names: tuple, max_depth: int = 10):
    """递归找 TabItemControl 名字命中 names 之一的节点。"""
    if max_depth <= 0:
        return None
    try:
        ct = node.ControlTypeName
        nm = (node.Name or "").strip()
        if ct == "TabItemControl" and nm in names:
            return node
        for c in node.GetChildren():
            r = _find_tab_item(c, names, max_depth - 1)
            if r:
                return r
    except Exception:
        pass
    return None


def _find_clickable_by_name(node, names: tuple, max_depth: int = 10):
    """退路:找 ButtonControl/TextControl/HyperlinkControl 名字命中的节点。"""
    if max_depth <= 0:
        return None
    try:
        ct = node.ControlTypeName
        nm = (node.Name or "").strip()
        if nm in names and ct in (
            "ButtonControl", "TextControl", "HyperlinkControl",
            "ListItemControl", "MenuItemControl",
        ):
            return node
        for c in node.GetChildren():
            r = _find_clickable_by_name(c, names, max_depth - 1)
            if r:
                return r
    except Exception:
        pass
    return None


_input_node_cache = None        # cached chatInputArea.plainTextEdit
_send_btn_node_cache = None     # cached enterAreaKeyWidget.sendMsg


def _find_two_by_aid_suffix(root, suffix_a: str, suffix_b: str):
    """一次 walk 同时找两个 aid 后缀(代替两次 walk)。"""
    found = {suffix_a: None, suffix_b: None}
    def rec(c, d=0):
        if d > 40 or all(found.values()):
            return
        try:
            aid = c.AutomationId or ""
            for s in (suffix_a, suffix_b):
                if not found[s] and aid.endswith(s):
                    found[s] = c
            for child in c.GetChildren():
                rec(child, d + 1)
        except Exception:
            pass
    rec(root)
    return found[suffix_a], found[suffix_b]


def find_input_and_send():
    """返回 (input_edit, send_button) 或 (None, None)。
    优化:1 次 walk 同时找 input + send btn(代替 2 次 walk)。
    模块级缓存,失效自动重 walk。
    """
    global _input_node_cache, _send_btn_node_cache
    # 试缓存
    if _input_node_cache is not None and _send_btn_node_cache is not None:
        try:
            _ = _input_node_cache.AutomationId
            _ = _send_btn_node_cache.AutomationId
            return _input_node_cache, _send_btn_node_cache
        except Exception:
            _input_node_cache = None
            _send_btn_node_cache = None
    # 1 次 walk 找两个
    cv = find_chatview()
    if not cv:
        return None, None
    inp, btn = _find_two_by_aid_suffix(cv, INPUT_AID_SUFFIX, SEND_AID_SUFFIX)
    if inp and btn:
        _input_node_cache = inp
        _send_btn_node_cache = btn
    return inp, btn


# ---------- senders ----------

def aliim_send_autosend(buyer: str, text: str, *, wait_sec: float = 2.0) -> bool:
    """走 aliim URL 协议直发(autosend=true),通过 ShellExecute(跟浏览器点链接同一个 OS API)。
       URL: aliim:sendmsg?touid=cntaobao<buyer>&siteid=cntaobao&content=...&autosend=true

       关键:用 os.startfile(URL)走 ShellExecute,父进程是 Explorer 上下文,
       千牛识别为"用户交互"放行 autosend。subprocess.Popen([wwcmd,...])父进程是
       python.exe,千牛 9.97 反爬策略会屏蔽 autosend。

       返回 True = 验证成功(input box 为空 / 不含我们的 text);
       返回 False = autosend 没生效(input 还残留我们的 text 没发出)。"""
    if not text or not text.strip():
        return False
    full_uid = _resolve_buyer_uid(buyer)     # nick → cntaobao{tb_id} 数字 ID
    if not any(ch.isdigit() for ch in full_uid.removeprefix("cntaobao")):
        print(f"[!] aliim autosend 跳过:{buyer!r} 无 tb_id 映射,autosend 必须数字 ID",
               file=sys.stderr)
        return False
    url = (f"aliim:sendmsg?touid={urllib.parse.quote(full_uid)}"
           f"&siteid=cntaobao&content={urllib.parse.quote(text)}&autosend=true")
    try:
        # ShellExecute 路径(=浏览器点链接同一个 OS API)
        os.startfile(url)
    except Exception as e:
        print(f"[!] aliim autosend (os.startfile) launch failed: {e}", file=sys.stderr)
        # 兜底:subprocess 直 spawn(可能被千牛屏蔽 autosend,但至少能切对话)
        try:
            subprocess.Popen([WWCMD, url], close_fds=True)
        except Exception as e2:
            print(f"[!] aliim autosend fallback subprocess failed: {e2}", file=sys.stderr)
            return False
    # 等千牛后端处理(切对话 + 填消息 + 自动发)
    time.sleep(wait_sec)
    # 验证:输入框是空的 = autosend 成功了
    try:
        # invalidate caches first(切对话后节点可能变了)
        global _input_node_cache, _send_btn_node_cache, _titlename_node_cache
        _input_node_cache = None
        _send_btn_node_cache = None
        _titlename_node_cache = None
        inp, _btn = find_input_and_send()
        if inp:
            value = (inp.GetValuePattern().Value or "")
            if not value.strip():
                return True
            # 如果 input 含我们刚才的 text → autosend 没生效,千牛只 prefill 了
            if text.strip() in value:
                print(f"[aliim] autosend 失败:input 残留我们的 text,需 fallback Click send",
                       file=sys.stderr)
                return False
    except Exception as e:
        print(f"[aliim] verify err: {e}", file=sys.stderr)
    # 不能验证 → 假设失败,让上层 fallback(宁可重试 Click,不漏发)
    return False


def write_to_input(buyer: str, text: str, *, skip_switch: bool = False) -> bool:
    """把 text 写到千牛输入框,**不点发送 / 不清空**。等人工审。
    用于 AI 半自动 / 智能模式 DRAFT 决策。

    skip_switch=True 时跳过切对话(信任调用方已切)。
    """
    if not text or not text.strip():
        return False
    with SEND_LOCK:
        if not skip_switch and not ensure_chat_with(buyer):
            print(f"[!] write_to_input 切对话失败 buyer={buyer}", file=sys.stderr)
            return False
        _ensure_chatview_onscreen(find_chatview())
        inp, _btn = find_input_and_send()
        if not inp:
            print(f"[!] write_to_input 找不到 input 控件", file=sys.stderr)
            return False
        try:
            inp.GetValuePattern().SetValue(text)
            print(f"[draft→input] buyer={buyer}  text={text[:60]!r}", file=sys.stderr)
            return True
        except Exception as e:
            print(f"[!] write_to_input SetValue 失败: {e}", file=sys.stderr)
            return False


def send_text(buyer: str, text: str, *, dry_run: bool = False, verify: bool = True,
                skip_switch: bool = False) -> bool:
    """发文本。
    dry_run=True 只写入输入框不点发送。
    verify=True 真发后等待最多 1 秒,确认输入框被千牛清空(=发出去成功)。
    skip_switch=True 信任调用方已切对话,跳过 ensure_chat_with(省 ~2s 重复 UIA walk)。

    通过全局 SEND_LOCK 串行;遵守 PER_BUYER_MIN_INTERVAL + PER_SHOP_MAX_PER_MIN 速率。
    """
    if not text or not text.strip():
        print("[!] 空文本不发", file=sys.stderr)
        return False

    _trace = lambda step, t: print(f"[send:{buyer}] {step}={t:.2f}s",
                                     file=sys.stderr, flush=True)

    with SEND_LOCK:
        _t0 = time.time()
        _enforce_rate_limit(buyer)
        _trace("rate_limit_wait", time.time() - _t0)

        # 砍掉 aliim_autosend 首选路径 —
        # 现实:千牛 9.97 不可靠 honor autosend=true,输入框为空也可能没发,
        # 我们的"verify"会误报 True 导致漏发。
        # 现回 ensure_chat_with(aliim 切对话,os.startfile 走 ShellExecute)
        # + UIA SetValue + Click 老路径(verify 检查输入框被千牛清空才算发)。
        _t0 = time.time()
        if skip_switch:
            _trace("ensure_chat[skip]", 0.0)
        else:
            if not ensure_chat_with(buyer):
                print(f"[!] 切换到 {buyer} 失败", file=sys.stderr)
                return False
            _trace("ensure_chat", time.time() - _t0)

        _t0 = time.time()
        # 多屏幕健壮性:副屏断开后 ChatView 可能 stuck 在虚拟坐标,自动拉回。
        _ensure_chatview_onscreen(find_chatview())
        inp, btn = find_input_and_send()
        if not inp or not btn:
            print(f"[!] 未找到 input/send 控件", file=sys.stderr)
            return False
        _trace("find_input_btn", time.time() - _t0)

        try:
            _t0 = time.time()
            vp_in = inp.GetValuePattern()
            vp_in.SetValue(text)
            _trace("setvalue", time.time() - _t0)
        except Exception as e:
            print(f"[!] SetValue 失败: {e}", file=sys.stderr)
            return False

        # 删了回读校验 — SetValue 不抛异常基本就成功,verify 那步会再 catch

        if dry_run:
            print(f"[dry-run] 已写入输入框,未触发发送  text={text!r}")
            time.sleep(1.0)
            try: vp_in.SetValue("")
            except Exception: pass
            return True

        # 发送:首选 button.Click(),退路 PostMessage VK_RETURN
        sent_via = ""
        _t0 = time.time()
        try:
            inp.SetFocus()
            # 删掉 sleep 0.05s — Click 不需要等 SetFocus 完成,UIA 同步
        except Exception:
            pass
        try:
            btn.Click(simulateMove=False, waitTime=0)
            sent_via = "Click"
        except Exception as e:
            print(f"[!] btn.Click 失败,fallback PostMessage Enter: {e}", file=sys.stderr)
            cv = find_chatview()
            cv_hwnd = cv.NativeWindowHandle if cv else 0
            if not cv_hwnd:
                print("[!] ChatView hwnd 为空", file=sys.stderr)
                return False
            _post_enter_to(cv_hwnd)
            sent_via = "PostMessage"
        _trace(f"click_or_post[{sent_via}]", time.time() - _t0)

        if not verify:
            _record_send(buyer)
            print(f"[ok] 已发送(未验证 via {sent_via})  buyer={buyer}  text={text[:60]}")
            return True

        # 验证:轮询输入框 value,千牛发出后会清空(1.5s budget)
        _t0 = time.time()
        def _wait_verified(budget: float) -> bool:
            end = time.monotonic() + budget
            while time.monotonic() < end:
                try:
                    cur = vp_in.Value
                    if not cur:
                        return True
                except Exception:
                    pass
                time.sleep(0.03)
            return False

        if _wait_verified(1.5):
            _trace("verify", time.time() - _t0)
            _record_send(buyer)
            print(f"[ok] 已发送(via {sent_via})  buyer={buyer}  text={text[:60]}")
            return True

        # Click verify 没过 — 输入框/发送按钮可能不在可视范围,React onSubmit 不响应 Click 事件
        # 退路:PostMessage VK_RETURN(键盘 Enter,React 通常不管按钮可见性都响应 input.onSubmit)
        print(f"[!] {sent_via} verify 1.5s 失败,retry PostMessage Enter (按钮可能不可见)",
               file=sys.stderr)
        try:
            inp.SetFocus()
            cv = find_chatview()
            cv_hwnd = cv.NativeWindowHandle if cv else 0
            if cv_hwnd:
                _post_enter_to(cv_hwnd)
                sent_via = sent_via + "+Enter"
                if _wait_verified(1.5):
                    _trace("verify[enter]", time.time() - _t0)
                    _record_send(buyer)
                    print(f"[ok] 已发送(via {sent_via})  buyer={buyer}  text={text[:60]}")
                    return True
        except Exception as e:
            print(f"[!] Enter retry 异常: {e}", file=sys.stderr)
        _trace("verify_timeout", time.time() - _t0)

        # 双路径都失败 = 真没发出去。最常见原因:
        #   1. 淘宝风控屏蔽(违禁品牌词 Claude/Gemini/ChatGPT 等)
        #   2. 输入框/按钮不在可视范围 + Enter 也被吃了(罕见)
        BANNED_HINTS = ('claude', 'gemini', 'chatgpt', 'anthropic', 'openai', '账号', '会员')
        lt = text.lower()
        hits = [w for w in BANNED_HINTS if w in lt]
        if hits:
            print(f"[!] 发送被屏蔽(via {sent_via})— 文本含敏感词 {hits},改 FastGPT prompt 用代号",
                   file=sys.stderr)
        else:
            print(f"[!] 发送验证超时(via {sent_via})  buyer={buyer}  text={text[:60]}",
                   file=sys.stderr)
        try: vp_in.SetValue("")  # 清掉残留(避免影响下一条)
        except Exception: pass
        return False


def send_image(buyer: str, image_path: str, *, dry_run: bool = False) -> bool:
    """发图片(二进制 → 剪贴板 CF_DIB → SendInput Ctrl+V → PostMessage Enter)。
       UIA SetValue 不支持二进制,只有图片这条仍需混合 SendInput。"""
    if not Path(image_path).is_file():
        raise FileNotFoundError(image_path)
    if not ensure_chat_with(buyer):
        return False
    _ensure_chatview_onscreen(find_chatview())
    _set_clipboard_image(image_path)
    inp, btn = find_input_and_send()
    if not inp or not btn:
        return False
    inp.SetFocus()
    time.sleep(0.1)
    _send_ctrl_v()
    time.sleep(0.4)  # 等图片渲染到输入框
    if dry_run:
        print(f"[dry-run] 图片已粘贴到输入框,未触发发送")
        return True
    cv = find_chatview()
    cv_hwnd = cv.NativeWindowHandle if cv else 0
    if not cv_hwnd:
        print("[!] ChatView hwnd 为空", file=sys.stderr)
        return False
    inp.SetFocus()
    time.sleep(0.1)
    _post_enter_to(cv_hwnd)
    print(f"[ok] 已发送图片  buyer={buyer}  img={image_path}")
    return True


def send_file(buyer: str, file_path: str, *, dry_run: bool = False) -> bool:
    """发文件(Excel/PDF/zip 等非图片)。
       机制:CF_HDROP 剪贴板(模拟资源管理器里 Ctrl+C 文件)→ Ctrl+V → **千牛自动发送,不需要回车**。
       图片用 send_image(CF_DIB + 回车)。"""
    p = Path(file_path)
    if not p.is_file():
        raise FileNotFoundError(file_path)
    if not ensure_chat_with(buyer):
        return False
    _ensure_chatview_onscreen(find_chatview())
    _set_clipboard_files([str(p.resolve())])
    inp, btn = find_input_and_send()
    if not inp:
        print(f"[!] 未找到 input 控件", file=sys.stderr)
        return False
    inp.SetFocus()
    time.sleep(0.1)
    if dry_run:
        print(f"[dry-run] 已设置 CF_HDROP 剪贴板,未粘贴  file={file_path}")
        return True
    _send_ctrl_v()
    # 文件粘贴后千牛自动发送(无需 Enter)。等业务层处理一会儿。
    time.sleep(0.6)
    print(f"[ok] 已粘贴文件,千牛会自动发送  buyer={buyer}  file={file_path}")
    return True


def send_url(buyer: str, url: str, *, dry_run: bool = False, timeout: int = 30) -> bool:
    """从 URL 下载文件后发送。
       根据 Content-Type/URL 推断类型:image/* 走 send_image(CF_DIB+回车),其他走 send_file(CF_HDROP 自动)。
       临时文件落 data/_tmp_url_send/,不主动删(千牛异步上传需要文件继续存在)。"""
    import shutil
    import urllib.request
    from urllib.parse import urlparse, parse_qs, unquote

    parsed = urlparse(url)
    base_name = Path(unquote(parsed.path)).name or "url_file"
    qs = parse_qs(parsed.query)
    if "id" in qs:
        base_name = f"{Path(base_name).stem}_{qs['id'][0][:8]}{Path(base_name).suffix}"

    tmp_dir = Path("data/_tmp_url_send")
    tmp_dir.mkdir(parents=True, exist_ok=True)
    tmp_path = tmp_dir / base_name

    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 qn-outbound-uia"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            ct = (resp.headers.get("Content-Type") or "").lower().split(";")[0].strip()
            # 没后缀时根据 Content-Type 推断。
            # PSD 走 send_image(扁平化为图片预览,PIL.PsdImagePlugin 能读 → CF_DIB);TIFF 走 send_file(原文件)。
            if not tmp_path.suffix:
                ext = {
                    # 图片(可粘贴的位图,或可被 PIL 扁平化为位图)
                    "image/jpeg": ".jpg", "image/jpg": ".jpg", "image/png": ".png",
                    "image/gif": ".gif", "image/webp": ".webp", "image/bmp": ".bmp",
                    "image/vnd.adobe.photoshop": ".psd", "application/x-photoshop": ".psd",
                    # TIFF 走 send_file 保留原文件(避免大尺寸/多页 TIFF 在 CF_DIB 时丢失)
                    "image/tiff": ".tif",
                    # 视频
                    "video/mp4": ".mp4", "video/webm": ".webm", "video/quicktime": ".mov",
                    "video/x-msvideo": ".avi", "video/x-matroska": ".mkv",
                    # 音频
                    "audio/mpeg": ".mp3", "audio/wav": ".wav", "audio/x-m4a": ".m4a",
                    # 文档
                    "application/pdf": ".pdf", "application/zip": ".zip",
                    "application/x-rar-compressed": ".rar", "application/x-7z-compressed": ".7z",
                    "application/vnd.ms-excel": ".xls",
                    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": ".xlsx",
                    "application/msword": ".doc",
                    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": ".docx",
                    "application/vnd.ms-powerpoint": ".ppt",
                    "application/vnd.openxmlformats-officedocument.presentationml.presentation": ".pptx",
                    "text/plain": ".txt", "text/csv": ".csv",
                }.get(ct, ".bin")
                tmp_path = tmp_path.with_suffix(ext)
            with open(tmp_path, "wb") as f:
                shutil.copyfileobj(resp, f)
    except Exception as e:
        print(f"[!] URL 下载失败: {e}", file=sys.stderr)
        return False

    size = tmp_path.stat().st_size
    print(f"[url] 下载完成  {tmp_path}  size={size}  ct={ct}")

    # 路由:图片(含 PSD)走 send_image(CF_DIB + 回车);其他文件类型走 send_file(CF_HDROP 自动)。
    # PSD 会被 PIL 读取并扁平化为 RGB 位图,聊天里显示为图片预览;若需保留原 PSD 文件,用 --file 而非 --url。
    IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".psd"}
    if tmp_path.suffix.lower() in IMAGE_EXTS:
        return send_image(buyer, str(tmp_path), dry_run=dry_run)
    return send_file(buyer, str(tmp_path), dry_run=dry_run)


def send_screenshot(
    buyer: str,
    region: tuple[int, int, int, int] | None = None,
    *, dry_run: bool = False,
) -> bool:
    """截图发送。region=(left,top,right,bottom),None=全屏。"""
    from PIL import ImageGrab
    img = ImageGrab.grab(bbox=region)
    tmp = Path("data/_tmp_screenshot.png")
    tmp.parent.mkdir(parents=True, exist_ok=True)
    img.save(tmp, "PNG")
    return send_image(buyer, str(tmp), dry_run=dry_run)


def click_screenshot_button(buyer: str) -> bool:
    """触发千牛内置截图工具(用户自己选区域,千牛自动粘到输入框)。"""
    if not ensure_chat_with(buyer):
        return False
    cv = find_chatview()
    btn = find_by_aid_suffix(cv, SCREENSHOT_AID_SUFFIX)
    if not btn:
        print("[!] 未找到截图按钮", file=sys.stderr)
        return False
    try:
        btn.GetInvokePattern().Invoke()
        print("[ok] 已唤起千牛截图工具")
        return True
    except Exception as e:
        print(f"[!] Invoke 截图按钮失败: {e}", file=sys.stderr)
        return False


# ---------- clipboard + SendInput helpers (only for image path) ----------

def _set_clipboard_files(paths: list[str]) -> None:
    """设置 CF_HDROP 剪贴板(模拟资源管理器里 Ctrl+C 选中文件)。
       paths 是绝对路径列表。粘贴到千牛输入框,千牛会识别为"发送文件",自动送出。"""
    import struct
    import win32clipboard, win32con
    # DROPFILES { DWORD pFiles=20; POINT pt={0,0}; BOOL fNC=0; BOOL fWide=1 }
    header = struct.pack("=IiiII", 20, 0, 0, 0, 1)
    file_list = b"".join(p.encode("utf-16-le") + b"\x00\x00" for p in paths) + b"\x00\x00"
    data = header + file_list
    win32clipboard.OpenClipboard()
    try:
        win32clipboard.EmptyClipboard()
        win32clipboard.SetClipboardData(win32con.CF_HDROP, data)
    finally:
        win32clipboard.CloseClipboard()


def _set_clipboard_image(path: str) -> None:
    from PIL import Image
    import win32clipboard, win32con
    img = Image.open(path).convert("RGB")
    buf = io.BytesIO()
    img.save(buf, "BMP")
    data = buf.getvalue()[14:]  # skip BMP header
    win32clipboard.OpenClipboard()
    try:
        win32clipboard.EmptyClipboard()
        win32clipboard.SetClipboardData(win32con.CF_DIB, data)
    finally:
        win32clipboard.CloseClipboard()


def _send_ctrl_v() -> None:
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    INPUT_KEYBOARD = 1
    KEYEVENTF_KEYUP = 0x0002
    VK_CONTROL = 0x11
    VK_V = 0x56

    class KEYBDINPUT(ctypes.Structure):
        _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD),
                    ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD),
                    ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong))]

    class _INPUT_UNION(ctypes.Union):
        _fields_ = [("ki", KEYBDINPUT), ("padding", ctypes.c_byte * 32)]

    class INPUT(ctypes.Structure):
        _fields_ = [("type", wintypes.DWORD), ("u", _INPUT_UNION)]

    def k(vk, up):
        i = INPUT(); i.type = INPUT_KEYBOARD
        i.u.ki = KEYBDINPUT(vk, 0, KEYEVENTF_KEYUP if up else 0, 0, None)
        return i

    seq = [k(VK_CONTROL, False), k(VK_V, False), k(VK_V, True), k(VK_CONTROL, True)]
    arr = (INPUT * 4)(*seq)
    user32.SendInput(4, ctypes.byref(arr), ctypes.sizeof(INPUT))


# ---------- CLI ----------

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--to", required=True, help="买家 tb-id 或 nick(无 cntaobao 前缀)")
    ap.add_argument("--msg", help="文本消息")
    ap.add_argument("--img", help="图片文件路径(JPG/PNG,走 CF_DIB + 回车)")
    ap.add_argument("--file", help="文件路径(Excel/PDF/zip 等,走 CF_HDROP,千牛自动发送不需回车)")
    ap.add_argument("--url", help="URL(下载到 data/_tmp_url_send/ 后自动按类型路由发送)")
    ap.add_argument("--screenshot", action="store_true", help="截图发送(全屏)")
    ap.add_argument("--screenshot-region", help="截图区域 left,top,right,bottom")
    ap.add_argument("--screenshot-button", action="store_true", help="只点截图按钮(让千牛自带工具弹出,用户自己选)")
    ap.add_argument("--dry-run", action="store_true", help="只写入输入框,不点发送(测试用)")
    args = ap.parse_args()

    if args.msg:
        send_text(args.to, args.msg, dry_run=args.dry_run)
    elif args.img:
        send_image(args.to, args.img, dry_run=args.dry_run)
    elif args.file:
        send_file(args.to, args.file, dry_run=args.dry_run)
    elif args.url:
        send_url(args.to, args.url, dry_run=args.dry_run)
    elif args.screenshot:
        region = None
        if args.screenshot_region:
            region = tuple(int(x) for x in args.screenshot_region.split(","))
        send_screenshot(args.to, region, dry_run=args.dry_run)
    elif args.screenshot_button:
        click_screenshot_button(args.to)
    else:
        ap.error("--msg / --img / --file / --url / --screenshot / --screenshot-button 至少一个")


if __name__ == "__main__":
    main()
