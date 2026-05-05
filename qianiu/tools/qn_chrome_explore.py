"""
千牛 Chrome/CEF 内容探测
========================
v1 探明:千牛主窗口是 Qt 外壳 + CEF (Chrome_RenderWidgetHostHWND)。
   chat 内容、列表、输入框都在 web 层。

本工具两路:
  1. 把 UIA 递归限制取消 + 接受 Custom/Pane 节点(web app 用 div 不是 ListItem)
     dump Chrome HWND 子树所有带文本的节点
  2. 检测千牛 CEF 是否开 DevTools 端口(9222 系列),如果开了直接连进去
     如果没开,提示如何加启动参数

用法:
    python qn_chrome_explore.py --uia          # UIA 路径,dump web tree
    python qn_chrome_explore.py --cdp          # CDP 路径,扫端口 + 列 webview
    python qn_chrome_explore.py --uia --cdp    # 两个都试
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import time
from pathlib import Path

try:
    import uiautomation as auto
except ImportError:
    print("ERROR: pip install uiautomation comtypes psutil requests", file=sys.stderr)
    sys.exit(2)

QN_PROCESSES = {'AliWorkbench.exe', 'AliRender.exe', 'AliWorkBenchAssist.exe'}
TB_ID_RE = re.compile(r'tb\d{6,}', re.IGNORECASE)

CONTROL_TYPE_NAMES = {
    50000: 'Button', 50004: 'Edit', 50005: 'Hyperlink', 50007: 'ListItem',
    50008: 'List', 50020: 'Text', 50025: 'Custom', 50026: 'Group',
    50030: 'Document', 50032: 'Window', 50033: 'Pane',
}


def find_qn_pids():
    pids = set()
    try:
        import psutil
        for p in psutil.process_iter(['pid', 'name']):
            try:
                if p.info['name'] in QN_PROCESSES: pids.add(p.info['pid'])
            except Exception: continue
    except ImportError: pass
    return pids


def find_main_window(qn_pids):
    desktop = auto.GetRootControl()
    candidates = []
    for w in desktop.GetChildren():
        try:
            if w.ProcessId not in qn_pids: continue
            r = w.BoundingRectangle
            score = max(r.right - r.left, 0) * max(r.bottom - r.top, 0)
            cls = ''
            try: cls = w.ClassName or ''
            except Exception: pass
            if 'Qt' in cls and '工作台' in (w.Name or ''):
                candidates.append((score, w))
        except Exception: continue
    candidates.sort(reverse=True)
    return candidates[0][1] if candidates else None


def find_chrome_subtree(window):
    """找 Chrome_RenderWidgetHostHWND 子树根。"""
    found = []
    def visit(c, d=0):
        if d > 6: return
        try:
            cls = c.ClassName or ''
            if 'Chrome' in cls or 'CefBrowser' in cls or 'RenderWidget' in cls:
                found.append(c)
        except Exception: pass
        try:
            for cc in c.GetChildren(): visit(cc, d + 1)
        except Exception: pass
    visit(window)
    return found


def walk_dump_web(root, max_depth=30, max_nodes=5000, only_text=True):
    """递归 dump web 树,只输出带文本/或关键控件类型的节点。"""
    out = []
    nodes = [0]

    def visit(c, depth=0):
        if depth > max_depth or nodes[0] > max_nodes: return
        nodes[0] += 1
        try:
            name = (c.Name or '').strip()
            ct = 0
            try: ct = c.ControlType
            except Exception: pass
            cname = CONTROL_TYPE_NAMES.get(ct, str(ct))
            cls = ''
            try: cls = c.ClassName or ''
            except Exception: pass
            aid = ''
            try: aid = c.AutomationId or ''
            except Exception: pass
            r_str = ''
            try:
                r = c.BoundingRectangle
                r_str = f"{r.right-r.left}x{r.bottom-r.top}"
            except Exception: pass

            # 输出条件:有文本 或 是关键控件
            interesting = name and len(name) > 0
            if not interesting and ct in (50004, 50007, 50000, 50008):
                interesting = True

            if interesting or not only_text:
                marker = ''
                if name and TB_ID_RE.search(name): marker = '★ TB'
                elif ct == 50004: marker = '✎ EDIT'
                elif name and len(name) > 20: marker = '📝 TEXT'
                prefix = '  ' * depth
                short_name = name[:80] if name else ''
                line = f"{prefix}{marker:<8}{cname:<10} {short_name!r:<82}"
                if aid: line += f" aid={aid!r}"
                if r_str: line += f" {r_str}"
                out.append(line)
        except Exception: pass
        try:
            for cc in c.GetChildren(): visit(cc, depth + 1)
        except Exception: pass

    visit(root)
    return out, nodes[0]


def cdp_scan(qn_pids):
    """检查千牛 CEF 是否已开 --remote-debugging-port,以及哪些进程开了。"""
    try:
        import requests
    except ImportError:
        print('[!] pip install requests for CDP probe')
        return

    # 1. 看千牛进程的命令行
    print('[CDP] checking process command lines for --remote-debugging-port...')
    ps = subprocess.run(
        ['powershell', '-NoProfile', '-Command',
         "Get-CimInstance Win32_Process | "
         "Where-Object {$_.Name -match 'AliWorkbench|AliRender|windmillworker'} | "
         "Select-Object ProcessId,Name,CommandLine | ConvertTo-Json -Compress"],
        capture_output=True, text=True
    )
    debug_port = None
    if ps.returncode == 0 and ps.stdout.strip():
        try:
            data = json.loads(ps.stdout)
            if isinstance(data, dict): data = [data]
            for p in data:
                cmd = p.get('CommandLine') or ''
                m = re.search(r'--remote-debugging-port[= ](\d+)', cmd)
                if m:
                    debug_port = int(m.group(1))
                    print(f'  [+] PID {p["ProcessId"]} ({p["Name"]}) has port {debug_port}')
                    break
        except Exception as e:
            print(f'  [err] parse: {e}')

    # 2. 探测常见端口
    print('\n[CDP] probing ports 9220-9230...')
    for port in range(9220, 9231):
        try:
            r = requests.get(f'http://127.0.0.1:{port}/json/version', timeout=0.3)
            if r.ok:
                v = r.json()
                print(f'  [+] port {port} reachable: {v.get("Browser", "?")}')
                if not debug_port: debug_port = port
        except Exception: continue

    if not debug_port:
        print('\n[!] No CEF debug port detected.')
        print('[!] To enable: edit qianniu shortcut, add --remote-debugging-port=9222 to args')
        print('[!] Or run probe_cef.py enable --port 9222')
        return

    # 3. 列 targets
    try:
        r = requests.get(f'http://127.0.0.1:{debug_port}/json', timeout=2)
        targets = r.json()
        print(f'\n[+] CDP targets at port {debug_port}: {len(targets)}')
        for i, t in enumerate(targets):
            print(f'  [{i}] type={t.get("type"):<10} title={(t.get("title", ""))[:60]!r}')
            print(f'      url={t.get("url", "")[:100]}')
    except Exception as e:
        print(f'[err] {e}')


def uia_explore(window):
    chrome_subtrees = find_chrome_subtree(window)
    print(f'[UIA] found {len(chrome_subtrees)} Chrome subtree(s):')
    for i, c in enumerate(chrome_subtrees):
        try:
            r = c.BoundingRectangle
            print(f'  [{i}] {c.ClassName!r}  rect=({r.right-r.left}x{r.bottom-r.top})  name={(c.Name or "")[:50]!r}')
        except Exception: pass

    if not chrome_subtrees:
        print('[!] no Chrome subtree found in main window')
        return

    # 取最大的 Chrome 子树
    largest = max(chrome_subtrees, key=lambda c: (c.BoundingRectangle.right - c.BoundingRectangle.left) *
                                                  (c.BoundingRectangle.bottom - c.BoundingRectangle.top))
    print(f'\n[UIA] dumping largest Chrome subtree (deep walk)...')
    lines, total = walk_dump_web(largest, max_depth=30, max_nodes=3000, only_text=True)
    print(f'[UIA] visited {total} nodes, {len(lines)} interesting:\n')

    # 找 tb_id
    tb_count = sum(1 for l in lines if '★ TB' in l)
    edit_count = sum(1 for l in lines if '✎ EDIT' in l)
    print(f'[UIA] highlights: tb_id nodes={tb_count}, edit nodes={edit_count}\n')

    # 输出前 N 行
    for line in lines[:200]:
        print(line)
    if len(lines) > 200:
        print(f'... (+{len(lines) - 200} more)')


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument('--uia', action='store_true')
    ap.add_argument('--cdp', action='store_true')
    args = ap.parse_args()
    if not args.uia and not args.cdp:
        args.uia = args.cdp = True

    pids = find_qn_pids()
    if not pids:
        print('[!] Qianniu not running'); return 2
    print(f'[+] Qianniu PIDs: {sorted(pids)}\n')

    if args.cdp:
        print('=' * 60)
        print(' CDP path')
        print('=' * 60)
        cdp_scan(pids)
        print()

    if args.uia:
        print('=' * 60)
        print(' UIA path')
        print('=' * 60)
        window = find_main_window(pids)
        if not window:
            print('[!] main window not found'); return 2
        print(f'[+] main window: {window.Name}')
        uia_explore(window)


if __name__ == '__main__':
    sys.exit(main() or 0)
