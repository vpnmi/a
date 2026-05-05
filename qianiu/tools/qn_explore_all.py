"""
千牛全窗口探测 — 找到消息页面在哪
================================
v1 探明:dashboard 窗口是 CEF。但切到消息页后 CEF 子树为 0。
   说明消息页要么:
     a) 在另一个独立窗口
     b) 用 WindMill 框架(非 CEF)
     c) Qt 原生

本工具:
  1. 枚举所有桌面顶级窗口 + 千牛进程拥有的子窗口
  2. 每个窗口记录:PID/Class/Size/Name + 是否含 chat-like 内容
  3. 启发式给每个窗口"消息页可能性"打分:
     - 含 tb_id → +50
     - 含 "消息"/"聊天"/"客户" 关键词 → +20
     - 含 Edit 控件 → +30
     - 含很多 Text 节点(>20条短文本)→ +10
  4. 最高分窗口的树 dump

用法:
    python qn_explore_all.py             # 全扫,打分,dump 最高分窗口
    python qn_explore_all.py --all-trees # 每个候选窗口都 dump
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

QN_PROCESSES = {'AliWorkbench.exe', 'AliRender.exe', 'AliWorkBenchAssist.exe', 'windmillworker.exe'}
TB_ID_RE = re.compile(r'tb\d{6,}', re.IGNORECASE)
CHAT_KEYWORDS_RE = re.compile(r'消息|聊天|客户|对话|会话|顾客|买家', re.IGNORECASE)

CONTROL_TYPE_NAMES = {
    50000: 'Button', 50004: 'Edit', 50005: 'Hyperlink', 50007: 'ListItem',
    50008: 'List', 50020: 'Text', 50025: 'Custom', 50026: 'Group',
    50029: 'DataItem', 50030: 'Document', 50032: 'Window', 50033: 'Pane',
}


def find_qn_pids():
    pids = set()
    pid_to_name = {}
    try:
        import psutil
        for p in psutil.process_iter(['pid', 'name', 'ppid']):
            try:
                if p.info['name'] in QN_PROCESSES:
                    pids.add(p.info['pid'])
                    pid_to_name[p.info['pid']] = p.info['name']
            except Exception: continue
    except ImportError: pass
    return pids, pid_to_name


def safe_get(c, attr, default=''):
    try:
        v = getattr(c, attr)
        return v if v is not None else default
    except Exception: return default


def collect_all_windows_for_pids(qn_pids):
    """枚举所有桌面顶级窗口 + 千牛 PID 的子窗口。"""
    out = []
    desktop = auto.GetRootControl()
    for w in desktop.GetChildren():
        try:
            if w.ProcessId in qn_pids:
                out.append(w)
        except Exception: continue
    return out


def score_window(window):
    """给窗口打分判断是不是消息页。"""
    score = 0
    stats = {'tb_count': 0, 'edit_count': 0, 'text_count': 0, 'short_text': 0,
             'chat_keyword': 0, 'sample_texts': []}

    def visit(c, d=0):
        if d > 25 or stats['text_count'] > 1000: return
        try:
            ct = safe_get(c, 'ControlType', 0)
            name = (safe_get(c, 'Name') or '').strip()
            if name:
                if TB_ID_RE.search(name):
                    stats['tb_count'] += 1
                    if len(stats['sample_texts']) < 5:
                        stats['sample_texts'].append(f'TB: {name[:60]}')
                if CHAT_KEYWORDS_RE.search(name):
                    stats['chat_keyword'] += 1
                if 5 < len(name) < 200:
                    stats['short_text'] += 1
                    if len(stats['sample_texts']) < 15:
                        stats['sample_texts'].append(f'  {name[:80]!r}')
                stats['text_count'] += 1
            if ct == 50004:  # Edit
                stats['edit_count'] += 1
        except Exception: pass
        try:
            for child in c.GetChildren(): visit(child, d + 1)
        except Exception: pass

    visit(window)
    score += stats['tb_count'] * 50
    score += stats['chat_keyword'] * 20
    score += stats['edit_count'] * 30
    if stats['short_text'] > 20: score += 10
    return score, stats


def dump_tree(c, max_depth=15, max_nodes=1500, only_with_text=True):
    out = []
    nodes = [0]

    def visit(c, depth=0):
        if depth > max_depth or nodes[0] > max_nodes: return
        nodes[0] += 1
        try:
            ct = safe_get(c, 'ControlType', 0)
            cname = CONTROL_TYPE_NAMES.get(ct, str(ct))
            name = (safe_get(c, 'Name') or '').strip()
            cls = safe_get(c, 'ClassName') or ''
            if only_with_text and not name and ct not in (50004,):
                # skip but still recurse
                pass
            else:
                marker = ''
                if name and TB_ID_RE.search(name): marker = '★ TB'
                elif ct == 50004: marker = '✎ EDIT'
                elif name and len(name) > 30: marker = '📝'
                short = name[:80].replace('\n', ' ').replace('\r', ' ')
                line = f'{"  "*depth}{marker:<6}{cname:<10} {short!r}'
                if cls and cls not in cname: line += f' cls={cls!r}'
                if name and CHAT_KEYWORDS_RE.search(name): line += '  [CHAT-KW]'
                out.append(line)
        except Exception: pass
        try:
            for child in c.GetChildren(): visit(child, depth + 1)
        except Exception: pass

    visit(c)
    return out, nodes[0]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument('--all-trees', action='store_true')
    ap.add_argument('--max-depth', type=int, default=15)
    ap.add_argument('--max-nodes', type=int, default=1500)
    args = ap.parse_args()

    pids, names = find_qn_pids()
    if not pids:
        print('[!] Qianniu not running'); return 2
    print(f'[+] Qianniu processes ({len(pids)}):')
    for pid in sorted(pids):
        print(f'    PID={pid}  {names.get(pid, "?")}')
    print()

    windows = collect_all_windows_for_pids(pids)
    print(f'[+] top-level windows owned by Qianniu PIDs: {len(windows)}\n')

    scored = []
    for i, w in enumerate(windows):
        try:
            cls = safe_get(w, 'ClassName')
            name = safe_get(w, 'Name')
            r = w.BoundingRectangle
            wd = max(r.right - r.left, 0)
            ht = max(r.bottom - r.top, 0)
            score, stats = score_window(w)
            scored.append((score, i, w, cls, name, wd, ht, stats))
        except Exception as e:
            print(f'  [{i}] err: {e}')

    scored.sort(reverse=True, key=lambda x: x[0])

    print(f'{"="*70}')
    print('Window ranking (by chat-likelihood score):')
    print(f'{"="*70}')
    for score, i, w, cls, name, wd, ht, stats in scored:
        marker = '★' if score >= 50 else (' ' if score == 0 else '?')
        print(f'\n{marker} [#{i}] score={score:>4}  {wd}x{ht}  cls={cls!r}')
        print(f'        name={name[:80]!r}')
        print(f'        tb_id={stats["tb_count"]}  edit={stats["edit_count"]}  short_text={stats["short_text"]}  chat_kw={stats["chat_keyword"]}')
        if stats['sample_texts']:
            print(f'        samples:')
            for s in stats['sample_texts'][:8]:
                print(f'          {s}')

    # dump 最高分
    if scored and scored[0][0] > 0:
        print(f'\n{"="*70}')
        print(f'TREE OF #{scored[0][1]} (score={scored[0][0]}):')
        print(f'{"="*70}')
        lines, nodes = dump_tree(scored[0][2], max_depth=args.max_depth, max_nodes=args.max_nodes)
        print(f'(visited {nodes} nodes, showing {len(lines)} with text)\n')
        for line in lines[:300]:
            print(line)
        if len(lines) > 300:
            print(f'... (+{len(lines) - 300} more)')

    if args.all_trees:
        for score, i, w, *_ in scored[1:]:
            if score == 0: continue
            print(f'\n{"="*70}')
            print(f'TREE OF #{i} (score={score}):')
            print(f'{"="*70}')
            lines, nodes = dump_tree(w, max_depth=args.max_depth, max_nodes=args.max_nodes)
            for line in lines[:200]:
                print(line)


if __name__ == '__main__':
    sys.exit(main() or 0)
