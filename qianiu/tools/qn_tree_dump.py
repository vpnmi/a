"""
千牛控件树智能 dump (无障碍模式优化版)
======================================
开启千牛无障碍模式后,UIA 能完整读到 Qt 控件树。
即使主窗口最小化,树依然在 OS 层面存在 — 这个工具就是拿来 dump 它。

输出三种信息:
  1. 全部千牛顶级窗口列表(包括最小化的)
  2. 每个窗口的完整控件树(分类标记)
  3. 关键节点提取:
     - 聊天列表项(ListItem 含未读数)
     - 当前聊天气泡(Text 节点)
     - 输入框(Edit + ValuePattern)
     - 客户 tb_id 信息

用法:
    python qn_tree_dump.py                          # 全 dump
    python qn_tree_dump.py --depth 6                # 限制深度
    python qn_tree_dump.py --filter chat            # 只看含 chat 的
    python qn_tree_dump.py --highlights-only        # 只输出关键节点
    python qn_tree_dump.py --out tree.txt           # 保存到文件
    python qn_tree_dump.py --watch                  # 持续监听树变化(每 3s)
"""

from __future__ import annotations

import argparse
import re
import sys
import time
from pathlib import Path

try:
    import uiautomation as auto
except ImportError:
    print("ERROR: pip install uiautomation comtypes psutil", file=sys.stderr)
    sys.exit(2)

QN_PROCESSES = {'AliWorkbench.exe', 'AliRender.exe', 'AliWorkBenchAssist.exe'}

CONTROL_TYPE_NAMES = {
    50000: 'Button', 50002: 'CheckBox', 50003: 'ComboBox', 50004: 'Edit',
    50005: 'Hyperlink', 50006: 'Image', 50007: 'ListItem', 50008: 'List',
    50011: 'MenuItem', 50019: 'TabItem', 50020: 'Text', 50023: 'Tree',
    50024: 'TreeItem', 50025: 'Custom', 50026: 'Group', 50029: 'DataItem',
    50030: 'Document', 50032: 'Window', 50033: 'Pane',
}

TB_ID_RE = re.compile(r'tb\d{6,}', re.IGNORECASE)
UNREAD_RE = re.compile(r'(\d+)\s*[条新未读]', re.IGNORECASE)


def find_qn_pids() -> set:
    pids = set()
    try:
        import psutil
        for p in psutil.process_iter(['pid', 'name']):
            try:
                if p.info['name'] in QN_PROCESSES:
                    pids.add(p.info['pid'])
            except Exception: continue
    except ImportError: pass
    return pids


def safe_get(c, attr, default=''):
    try:
        v = getattr(c, attr)
        return v if v is not None else default
    except Exception:
        return default


def control_summary(c):
    """单个控件简要信息。"""
    name = safe_get(c, 'Name', '')
    aid = safe_get(c, 'AutomationId', '')
    cls = safe_get(c, 'ClassName', '')
    ct = safe_get(c, 'ControlType', 0)
    ctype = CONTROL_TYPE_NAMES.get(ct, str(ct))
    rect = ''
    try:
        r = c.BoundingRectangle
        rect = f"{r.right - r.left}x{r.bottom - r.top}@({r.left},{r.top})"
    except Exception: pass
    parts = [ctype]
    if name:
        n = name[:60].replace('\n', ' ').replace('\r', ' ')
        parts.append(f"name={n!r}")
    if aid:
        parts.append(f"aid={aid!r}")
    if cls and cls != ctype:
        parts.append(f"cls={cls!r}")
    if rect:
        parts.append(f"rect={rect}")
    return '  '.join(parts)


def is_highlight(c):
    """关键节点判断:聊天/未读/客户ID/输入框。"""
    name = safe_get(c, 'Name', '') or ''
    aid = safe_get(c, 'AutomationId', '') or ''
    ct = safe_get(c, 'ControlType', 0)
    text = (name + ' ' + aid).lower()
    if TB_ID_RE.search(text): return 'TB_ID'
    if UNREAD_RE.search(text): return 'UNREAD'
    if any(k in text for k in ['聊天', '消息', '会话', 'chat', 'message', 'conversat']):
        return 'CHAT'
    if ct == 50004:  # Edit
        return 'EDIT'
    return None


def walk_tree(c, depth=0, max_depth=10, lines=None, filter_str='', show_only_highlights=False):
    if lines is None: lines = []
    if depth > max_depth: return lines
    summary = control_summary(c)
    h = is_highlight(c)
    matches_filter = (not filter_str) or (filter_str.lower() in summary.lower())
    should_print = (
        (matches_filter and not show_only_highlights) or
        (h and (matches_filter if filter_str else True))
    )
    if should_print:
        marker = f'★[{h}]' if h else '   '
        prefix = '  ' * depth
        lines.append(f"{prefix}{marker} {summary}")
    try:
        children = c.GetChildren()
    except Exception: children = []
    for child in children:
        try:
            if child.IsOffscreen and not safe_get(child, 'Name'):
                continue
        except Exception: pass
        walk_tree(child, depth + 1, max_depth, lines, filter_str, show_only_highlights)
    return lines


def find_qn_windows(qn_pids):
    """所有千牛顶级窗口(含最小化)。"""
    desktop = auto.GetRootControl()
    out = []
    for w in desktop.GetChildren():
        try:
            if w.ProcessId not in qn_pids: continue
            out.append(w)
        except Exception: continue
    return out


def collect_highlights(window):
    """遍历提取关键节点。"""
    out = {'tb_ids': set(), 'unread': [], 'chats': [], 'edits': []}

    def visit(c, depth=0):
        if depth > 12: return
        try:
            name = safe_get(c, 'Name', '') or ''
            aid = safe_get(c, 'AutomationId', '') or ''
            text = name + ' ' + aid
            for m in TB_ID_RE.finditer(text):
                out['tb_ids'].add(m.group(0))
            if UNREAD_RE.search(text):
                out['unread'].append((name, aid))
            t = text.lower()
            if any(k in t for k in ['聊天', '会话', 'chat', 'conversat']):
                out['chats'].append((control_summary(c), name[:80]))
            if safe_get(c, 'ControlType', 0) == 50004:  # Edit
                out['edits'].append(control_summary(c))
        except Exception: pass
        try:
            for child in c.GetChildren():
                visit(child, depth + 1)
        except Exception: pass

    visit(window)
    return out


def dump_once(args, fp=None):
    pids = find_qn_pids()
    if not pids:
        msg = '[!] no Qianniu process running'
        print(msg, file=fp or sys.stdout); return

    out_lines = []
    out_lines.append(f'=== Qianniu UI tree dump @ {time.strftime("%H:%M:%S")} ===')
    out_lines.append(f'Qianniu PIDs: {pids}')
    windows = find_qn_windows(pids)
    out_lines.append(f'Top-level windows: {len(windows)}')
    out_lines.append('')

    for i, w in enumerate(windows):
        try:
            attrs = control_summary(w)
            r = w.BoundingRectangle
            wd = r.right - r.left; ht = r.bottom - r.top
            iconified = wd <= 0 or ht <= 0  # 最小化的窗口 rect 可能 (0,0)
        except Exception:
            attrs = '<err>'
            iconified = False
        out_lines.append(f'--- Window {i} {"(MINIMIZED)" if iconified else ""}---')
        out_lines.append(f'  {attrs}')

        # 关键节点提取
        hl = collect_highlights(w)
        out_lines.append(f'  highlights:')
        out_lines.append(f'    tb_ids: {sorted(hl["tb_ids"])}')
        out_lines.append(f'    unread items: {len(hl["unread"])}')
        for n, a in hl['unread'][:8]:
            out_lines.append(f'      - name={n[:80]!r}')
        out_lines.append(f'    chat-related: {len(hl["chats"])}')
        for s, n in hl['chats'][:8]:
            out_lines.append(f'      - {s}')
        out_lines.append(f'    edit boxes: {len(hl["edits"])}')
        for s in hl['edits'][:5]:
            out_lines.append(f'      - {s}')
        out_lines.append('')

        # 树结构(若不限定 highlights-only)
        if not args.highlights_only:
            out_lines.append('  [tree]')
            tree_lines = walk_tree(w, max_depth=args.depth, filter_str=args.filter,
                                   show_only_highlights=args.highlights_only_in_tree)
            for line in tree_lines:
                out_lines.append('    ' + line)
            out_lines.append('')

    text = '\n'.join(out_lines)
    print(text, file=fp or sys.stdout)
    if fp: fp.flush()


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument('--depth', type=int, default=8)
    ap.add_argument('--filter', default='', help='only nodes whose summary contains this')
    ap.add_argument('--highlights-only', action='store_true', help='skip full tree, show only key extracted nodes')
    ap.add_argument('--highlights-only-in-tree', action='store_true', help='in tree, show only highlighted nodes')
    ap.add_argument('--out', type=Path, help='save to file instead of stdout')
    ap.add_argument('--watch', action='store_true', help='re-dump every 3 seconds')
    ap.add_argument('--interval', type=float, default=3.0)
    args = ap.parse_args()

    fp = None
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        fp = args.out.open('w', encoding='utf-8')
        print(f'[+] writing to {args.out}')

    try:
        if args.watch:
            while True:
                if fp:
                    fp.seek(0); fp.truncate()
                dump_once(args, fp=fp)
                if not fp:
                    print('---' * 25)
                time.sleep(args.interval)
        else:
            dump_once(args, fp=fp)
    except KeyboardInterrupt:
        pass
    finally:
        if fp: fp.close()


if __name__ == '__main__':
    sys.exit(main() or 0)
