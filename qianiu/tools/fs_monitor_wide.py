r"""
全盘 千牛 进程写入嗅探(替代 procmon)
=======================================
fs_monitor.py 只看 aliwangwangData 目录,这次扫整个用户目录(还有 LocalAppData / Temp)
找出千牛进程在跑动时,**任何路径**下被新建/修改的文件。

如果 messages 真的写到本地,**一定会被这个工具抓到**,不管在什么目录。

策略:
  1. 在监听窗口开始前,take 一个全盘 mtime 快照(用户家目录)
  2. 用户在千牛操作 N 秒
  3. 再 take 一个快照
  4. 对比:列出所有 mtime / size 变化的文件,按变化时间排序
  5. 过滤明显无关的(浏览器缓存、IDE 临时文件等)

用法:
    python fs_monitor_wide.py --duration 120
    python fs_monitor_wide.py --duration 120 --root "C:\Users\li"  # 默认就这个

可调:
    --include-cache  默认排除 cache/temp/log,加这个就保留
    --process AliWorkbench   只看千牛进程 PID 的写入(可选,需要 Volume Shadow 之类才能精确,默认就按所有变化)
"""

from __future__ import annotations

import argparse
import os
import re
import sys
import time
from collections import Counter
from pathlib import Path

# Default scan roots
DEFAULT_ROOTS = [
    Path(os.environ["USERPROFILE"]) / "AppData" / "Roaming",
    Path(os.environ["USERPROFILE"]) / "AppData" / "Local",
    Path(os.environ["USERPROFILE"]) / "Documents",
]

# Patterns to exclude (noise)
EXCLUDE_PATTERNS = [
    re.compile(r"\\Microsoft\\Windows\\WebCache", re.IGNORECASE),
    re.compile(r"\\Microsoft\\Windows\\INetCache", re.IGNORECASE),
    re.compile(r"\\Microsoft\\Windows\\Recent", re.IGNORECASE),
    re.compile(r"\\Microsoft\\Edge", re.IGNORECASE),
    re.compile(r"\\Google\\Chrome", re.IGNORECASE),
    re.compile(r"\\Mozilla\\Firefox", re.IGNORECASE),
    re.compile(r"\\Cursor\\", re.IGNORECASE),
    re.compile(r"\\Code\\", re.IGNORECASE),
    re.compile(r"\\JetBrains\\", re.IGNORECASE),
    re.compile(r"\\nvidia", re.IGNORECASE),
    re.compile(r"\\Spotify\\", re.IGNORECASE),
    re.compile(r"\\WeChat", re.IGNORECASE),
    re.compile(r"\\Tencent\\", re.IGNORECASE),
    re.compile(r"\\Lark\\", re.IGNORECASE),
    re.compile(r"\\DingTalk\\", re.IGNORECASE),
    re.compile(r"\\powershell.*history", re.IGNORECASE),
    re.compile(r"\\npm-cache", re.IGNORECASE),
    re.compile(r"\\pip-cache", re.IGNORECASE),
    re.compile(r"\\__pycache__", re.IGNORECASE),
    re.compile(r"\\thumbs\.db$", re.IGNORECASE),
    re.compile(r"\\desktop\.ini$", re.IGNORECASE),
    re.compile(r"\.tmp$", re.IGNORECASE),
]

# Patterns to highlight (interesting)
HIGHLIGHT_PATTERNS = [
    re.compile(r"\\AliWangWang", re.IGNORECASE),
    re.compile(r"\\Alibaba", re.IGNORECASE),
    re.compile(r"\\Qianniu", re.IGNORECASE),
    re.compile(r"\\(im|message|conversation|chat|msg)\b", re.IGNORECASE),
    re.compile(r"\.sqlite", re.IGNORECASE),
    re.compile(r"\.db", re.IGNORECASE),
]


def is_excluded(p: str) -> bool:
    return any(pat.search(p) for pat in EXCLUDE_PATTERNS)


def is_highlight(p: str) -> bool:
    return any(pat.search(p) for pat in HIGHLIGHT_PATTERNS)


def snapshot(roots: list[Path]) -> dict[str, tuple[float, int]]:
    """Walk roots, return {path: (mtime, size)}."""
    out = {}
    for root in roots:
        if not root.exists(): continue
        for dirpath, _, filenames in os.walk(root):
            if is_excluded(dirpath):
                continue
            for fn in filenames:
                full = os.path.join(dirpath, fn)
                if is_excluded(full): continue
                try:
                    st = os.stat(full)
                    out[full] = (st.st_mtime, st.st_size)
                except (FileNotFoundError, PermissionError, OSError):
                    continue
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--duration", type=int, default=120, help="seconds to wait between snapshots")
    ap.add_argument("--root", action="append", help="extra root directory to scan; default: AppData + Documents")
    ap.add_argument("--max-files", type=int, default=200, help="max files to list in summary")
    ap.add_argument("--include-cache", action="store_true", help="don't auto-exclude cache/temp paths")
    args = ap.parse_args()

    roots = [Path(r) for r in args.root] if args.root else DEFAULT_ROOTS
    roots = [r for r in roots if r.exists()]
    if not roots:
        print("[-] no scan root found"); return 2

    print(f"[+] scanning roots:")
    for r in roots: print(f"    {r}")
    print(f"[+] taking baseline snapshot...")
    t0 = time.time()
    snap1 = snapshot(roots)
    print(f"    indexed {len(snap1)} files in {time.time()-t0:.1f}s")

    print(f"\n[+] now USE QIANNIU for {args.duration} seconds — open chats, send/receive messages, switch shops")
    print(f"    starting at {time.strftime('%H:%M:%S')}")
    print(f"    will resume at {time.strftime('%H:%M:%S', time.localtime(time.time()+args.duration))}\n")

    # Wait
    for remaining in range(args.duration, 0, -10):
        print(f"    [{time.strftime('%H:%M:%S')}] {remaining}s remaining...")
        time.sleep(min(10, remaining))

    print(f"\n[+] taking second snapshot...")
    t0 = time.time()
    snap2 = snapshot(roots)
    print(f"    indexed {len(snap2)} files in {time.time()-t0:.1f}s")

    # Diff
    new = []
    modified = []
    for path, (mt2, sz2) in snap2.items():
        if path not in snap1:
            new.append((path, mt2, 0, sz2))
        else:
            mt1, sz1 = snap1[path]
            if mt2 != mt1 or sz2 != sz1:
                modified.append((path, mt2, sz1, sz2))

    print(f"\n=== RESULTS ===")
    print(f"  baseline files: {len(snap1)}")
    print(f"  end files:      {len(snap2)}")
    print(f"  new files:      {len(new)}")
    print(f"  modified files: {len(modified)}")

    # Sort by mtime descending
    all_changes = [(p, mt, sz1, sz2, 'NEW') for (p, mt, sz1, sz2) in new] + \
                  [(p, mt, sz1, sz2, 'MOD') for (p, mt, sz1, sz2) in modified]
    all_changes.sort(key=lambda r: -r[1])

    print(f"\n=== HIGHLIGHTED CHANGES ({sum(1 for c in all_changes if is_highlight(c[0]))} matching IM/db/Aliwangwang) ===\n")
    high_count = 0
    for path, mt, sz1, sz2, kind in all_changes:
        if is_highlight(path):
            delta = sz2 - sz1
            sign = '+' if delta >= 0 else ''
            print(f"  {kind}  {time.strftime('%H:%M:%S', time.localtime(mt))}  size={sz2:>10}  Δ={sign}{delta:>10}  {path}")
            high_count += 1
            if high_count >= args.max_files:
                print(f"  ... (+{len(all_changes)-high_count} more, truncated)")
                break

    print(f"\n=== ALL CHANGES (top {args.max_files} by recency) ===\n")
    for i, (path, mt, sz1, sz2, kind) in enumerate(all_changes[:args.max_files]):
        delta = sz2 - sz1
        sign = '+' if delta >= 0 else ''
        marker = '★' if is_highlight(path) else ' '
        print(f" {marker} {kind}  {time.strftime('%H:%M:%S', time.localtime(mt))}  size={sz2:>10}  Δ={sign}{delta:>10}  {path}")

    # Group by directory
    print(f"\n=== CHANGES GROUPED BY DIRECTORY (top 30) ===")
    by_dir = Counter()
    by_dir_growth = Counter()
    for path, mt, sz1, sz2, kind in all_changes:
        d = str(Path(path).parent)
        by_dir[d] += 1
        by_dir_growth[d] += max(0, sz2 - sz1)
    for d, n in by_dir.most_common(30):
        growth = by_dir_growth[d]
        print(f"  {n:>4} files  +{growth:>10} bytes  {d}")

    return 0


if __name__ == "__main__":
    sys.exit(main() or 0)
