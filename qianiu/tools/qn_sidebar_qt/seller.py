"""千牛主窗口枚举 / 卖家检测 — 纯函数,无 Qt 依赖。"""
from __future__ import annotations

import re
import psutil
import win32gui
import win32process

# 千牛标题:`tb<digits>:<nick>-千牛工作台` / `tb<digits>:<nick>-接待中心` / `<店铺名>-...`
QIANNIU_TITLE_RE = re.compile(r'(tb\d+):([^-]+?)-(?:千牛工作台|接待中心)')
QIANNIU_SHOP_TITLE_RE = re.compile(r'^([^-]+?)-(?:千牛工作台|接待中心)$')


def find_all_qianniu_windows() -> list[tuple[int, str]]:
    """枚举所有千牛主窗口,按卖家去重。
    同卖家**优先接待中心**(聊天界面 — sidebar 主要服务的对象),
    仅在没有接待中心时才退到千牛工作台。
    返回 [(hwnd, title), ...]。"""
    found: list[tuple[int, str, int, str, int]] = []  # (hwnd, title, area, seller, priority)

    def enum_handler(hwnd: int, _ctx) -> bool:
        if not win32gui.IsWindowVisible(hwnd):
            return True
        try:
            _, pid = win32process.GetWindowThreadProcessId(hwnd)
            proc = psutil.Process(pid).name().lower()
            if "aliworkbench" not in proc:
                return True
            l, t, r, b = win32gui.GetWindowRect(hwnd)
            w, h = r - l, b - t
            if w < 600 or h < 500:
                return True
            title = win32gui.GetWindowText(hwnd)
            if "接待中心" in title:
                priority = 2
            elif "千牛工作台" in title:
                priority = 1
            else:
                return True
            m = QIANNIU_SHOP_TITLE_RE.match(title)
            if not m:
                return True
            found.append((hwnd, title, w * h, m.group(1).strip(), priority))
        except Exception:
            pass
        return True

    win32gui.EnumWindows(enum_handler, None)
    # 同卖家: 先比 priority(接待中心 > 工作台),priority 相同再比面积
    by_seller: dict[str, tuple[int, str, int, int]] = {}
    for hwnd, title, area, seller, priority in found:
        cur = by_seller.get(seller)
        if cur is None or (priority, area) > (cur[3], cur[2]):
            by_seller[seller] = (hwnd, title, area, priority)
    return [(h, t) for h, t, _, _ in sorted(by_seller.values(),
                                              key=lambda x: (-x[3], -x[2]))]


def find_qianniu_window() -> int | None:
    """单账号兼容版:返回最大的千牛主窗 hwnd。"""
    wins = find_all_qianniu_windows()
    return wins[0][0] if wins else None


def detect_qianniu_seller() -> tuple[str, str] | None:
    """从所有千牛进程相关 hwnd 解析卖家。返回 (tb_id, nick) 或 None。"""
    candidates: list[str] = []

    def enum_handler(hwnd: int, _ctx) -> bool:
        try:
            if not win32gui.IsWindowVisible(hwnd):
                return True
            _, pid = win32process.GetWindowThreadProcessId(hwnd)
            proc = psutil.Process(pid).name().lower()
            if not any(k in proc for k in ("aliworkbench", "qianniu", "alirender")):
                return True
            title = win32gui.GetWindowText(hwnd)
            if title and ":" in title:
                candidates.append(title)
        except Exception:
            pass
        return True

    win32gui.EnumWindows(enum_handler, None)
    for title in candidates:
        m = QIANNIU_TITLE_RE.search(title)
        if m:
            return m.group(1), m.group(2).strip()
    return None


def parse_seller_from_title(title: str) -> tuple[str, str]:
    """(tb_id, shop_name) — tb_id 可能为 ''(纯店铺名 title)。"""
    m = QIANNIU_TITLE_RE.search(title)
    if m:
        return m.group(1), m.group(2).strip()
    m2 = QIANNIU_SHOP_TITLE_RE.match(title)
    if m2:
        return "", m2.group(1).strip()
    return "", title
