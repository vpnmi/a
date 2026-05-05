"""
千牛 UI 控件树侦察
==================
用 Windows UIAutomation 读千牛主窗口的控件树,定位:
  - 会话列表(左侧)
  - 当前打开的聊天面板(中间)
  - 消息气泡(往上滚动的历史)
  - 输入框(底部)
  - 发送按钮

Qt 5 应用走 QAccessible 桥接 UIAutomation,所以基本所有控件都能读到。
读到的就是千牛在屏幕上显示的明文 — 跟客户看到的、跟用户看到的完全一致。

用法:
    pip install uiautomation
    python probe_ui_tree.py                  # 列出千牛所有顶级窗口
    python probe_ui_tree.py --dump           # 打印完整控件树(可能很大)
    python probe_ui_tree.py --depth 5        # 限制递归深度
    python probe_ui_tree.py --window "千牛"  # 只看包含"千牛"的窗口
    python probe_ui_tree.py --filter chat    # 只显示包含 chat/msg/聊天 的控件

输出:
    控件类型 / Name / AutomationId / ClassName / RuntimeId / 文本(若有)
    每个控件可点击的属性(可用于后续 Hook)
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

try:
    import uiautomation as auto
except ImportError:
    print("ERROR: pip install uiautomation comtypes", file=sys.stderr)
    sys.exit(2)


CTRL_TYPE_NAMES = {
    50000: 'Button', 50001: 'Calendar', 50002: 'CheckBox', 50003: 'ComboBox',
    50004: 'Edit', 50005: 'Hyperlink', 50006: 'Image', 50007: 'ListItem',
    50008: 'List', 50009: 'Menu', 50010: 'MenuBar', 50011: 'MenuItem',
    50012: 'ProgressBar', 50013: 'RadioButton', 50014: 'ScrollBar', 50015: 'Slider',
    50016: 'Spinner', 50017: 'StatusBar', 50018: 'Tab', 50019: 'TabItem',
    50020: 'Text', 50021: 'ToolBar', 50022: 'ToolTip', 50023: 'Tree',
    50024: 'TreeItem', 50025: 'Custom', 50026: 'Group', 50027: 'Thumb',
    50028: 'DataGrid', 50029: 'DataItem', 50030: 'Document', 50031: 'SplitButton',
    50032: 'Window', 50033: 'Pane', 50034: 'Header', 50035: 'HeaderItem',
    50036: 'Table', 50037: 'TitleBar', 50038: 'Separator', 50039: 'SemanticZoom',
    50040: 'AppBar',
}


def safe_text(c, max_len: int = 100) -> str:
    """Get readable text from a control safely."""
    try:
        n = c.Name or ''
    except Exception:
        n = ''
    if len(n) > max_len:
        n = n[:max_len] + f"...(+{len(n)-max_len})"
    return n


def attrs_for_control(c) -> dict:
    out = {}
    try: out['Name'] = c.Name
    except Exception: out['Name'] = '<err>'
    try: out['AutomationId'] = c.AutomationId
    except Exception: pass
    try: out['ClassName'] = c.ClassName
    except Exception: pass
    try:
        ct = c.ControlType
        out['ControlType'] = CTRL_TYPE_NAMES.get(ct, str(ct))
    except Exception: pass
    try:
        rect = c.BoundingRectangle
        out['Rect'] = f"({rect.left},{rect.top})-({rect.right},{rect.bottom})"
    except Exception: pass
    try: out['IsEnabled'] = c.IsEnabled
    except Exception: pass
    try: out['IsOffscreen'] = c.IsOffscreen
    except Exception: pass
    return out


def matches_filter(c, filter_str: str) -> bool:
    if not filter_str:
        return True
    f = filter_str.lower()
    try:
        if f in (c.Name or '').lower(): return True
    except Exception: pass
    try:
        if f in (c.AutomationId or '').lower(): return True
    except Exception: pass
    try:
        if f in (c.ClassName or '').lower(): return True
    except Exception: pass
    return False


def dump_tree(c, depth: int = 0, max_depth: int = 8, filter_str: str = "",
              show_all: bool = False, found_match=None):
    """Recursively dump control tree, marking interesting nodes."""
    if depth > max_depth:
        return found_match

    # Get info
    attrs = attrs_for_control(c)
    txt = safe_text(c, 80)
    cls = attrs.get('ClassName', '')
    ct = attrs.get('ControlType', '')
    aid = attrs.get('AutomationId', '')
    rect = attrs.get('Rect', '')

    # Match filter?
    is_match = matches_filter(c, filter_str)
    if filter_str and is_match:
        if found_match is not None:
            found_match.append(c)

    # Print this node if no filter, or if matched, or if has any descendants
    indent = '  ' * depth
    if not filter_str or is_match or show_all:
        marker = '★' if (filter_str and is_match) else ' '
        line = f"{indent}{marker} {ct:<10}"
        if cls:    line += f" cls={cls!r}"
        if aid:    line += f" aid={aid!r}"
        if txt:    line += f" name={txt!r}"
        if rect:   line += f" rect={rect}"
        print(line)

    # Recurse children
    try:
        children = c.GetChildren()
    except Exception:
        children = []
    for child in children:
        dump_tree(child, depth + 1, max_depth, filter_str, show_all, found_match)
    return found_match


def find_qianniu_windows():
    """Find top-level windows belonging to Qianniu."""
    desktop = auto.GetRootControl()
    out = []
    try:
        for w in desktop.GetChildren():
            try:
                cls = w.ClassName or ''
                name = w.Name or ''
            except Exception:
                continue
            # Heuristic match: name contains 千牛 or class is Qt
            keywords = ['千牛', 'AliWorkbench', 'AliWangWang', 'Qianniu']
            if any(k in name for k in keywords) or any(k in cls for k in keywords):
                out.append(w)
            # Also match Qt5QWindowIcon (千牛 main windows class)
            elif 'Qt5QWindowIcon' in cls or 'Qt5QWindow' in cls:
                # Process name check
                try:
                    pid = w.ProcessId
                    import psutil  # type: ignore
                    p = psutil.Process(pid)
                    if 'AliWorkbench' in p.name() or 'AliRender' in p.name():
                        out.append(w)
                except Exception:
                    out.append(w)  # add anyway
    except Exception as e:
        print(f"[!] enumerate desktop err: {e}")
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--dump", action="store_true", help="dump full control tree of each Qianniu window")
    ap.add_argument("--depth", type=int, default=8)
    ap.add_argument("--window", help="filter by window name substring")
    ap.add_argument("--filter", default="", help="show only controls matching this string in name/aid/class")
    ap.add_argument("--show-all", action="store_true", help="when filtering, also show non-matching nodes")
    args = ap.parse_args()

    print("[+] searching Qianniu top-level windows...")
    wins = find_qianniu_windows()
    if not wins:
        print("[-] no Qianniu windows found.", file=sys.stderr)
        print("    is Qianniu running and visible? UIAutomation requires the window to be loaded.")
        # Also list ALL desktop windows to help diagnose
        print("\n[diag] all desktop top-level windows:")
        try:
            for w in auto.GetRootControl().GetChildren():
                try:
                    print(f"  ClassName={w.ClassName!r:<30}  Name={(w.Name or '')[:60]!r}  PID={w.ProcessId}")
                except Exception:
                    continue
        except Exception:
            pass
        return 1

    print(f"[+] found {len(wins)} Qianniu top-level window(s):\n")
    for i, w in enumerate(wins):
        attrs = attrs_for_control(w)
        print(f"  [{i}] PID={getattr(w, 'ProcessId', '?')}  Class={attrs.get('ClassName')}  Name={attrs.get('Name')!r}")
        if attrs.get('Rect'): print(f"       rect={attrs['Rect']}  enabled={attrs.get('IsEnabled')}")

    if args.window:
        wins = [w for w in wins if args.window in (w.Name or '')]
        print(f"\n[+] filtered to {len(wins)} matching '{args.window}'")

    if args.dump or args.filter:
        for i, w in enumerate(wins):
            print(f"\n{'='*70}\n[Window {i}] {w.Name!r}  Class={w.ClassName}\n{'='*70}")
            matches = []
            dump_tree(w, max_depth=args.depth, filter_str=args.filter,
                      show_all=args.show_all, found_match=matches)
            if args.filter:
                print(f"\n[filter] {len(matches)} controls matched '{args.filter}'")
    else:
        print("\n[*] use --dump to see control tree, or --filter <text> to find specific nodes")
        print("[*] suggestions:")
        print("    python probe_ui_tree.py --dump --depth 3        # shallow overview")
        print("    python probe_ui_tree.py --filter 聊天          # find chat-related controls")
        print("    python probe_ui_tree.py --filter Edit           # find input boxes")
        print("    python probe_ui_tree.py --filter ListItem       # find list items (chats)")

    return 0


if __name__ == "__main__":
    sys.exit(main() or 0)
