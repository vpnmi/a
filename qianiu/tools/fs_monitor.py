r"""
千牛数据文件实时变化监听
========================
不上 Frida,用最朴素的 mtime + size 轮询监听:
  - 用户在千牛操作时,哪些 db 真的在写? 哪些 -wal 在长?
  - app.log 在记什么?长得多快?
  - 给出文件级别的"数据流向"物证

用法:
    python fs_monitor.py                          # 默认 1 秒轮询
    python fs_monitor.py --interval 0.5
    python fs_monitor.py --duration 300           # 跑 5 分钟自动退出
    python fs_monitor.py --no-app-log             # 不监控 app.log(它很吵)
    python fs_monitor.py --sample-applog 200      # 用户操作后 dump app.log 最后 N 行

输出:
    控制台:每个变化事件一行
    文件:  c:\Users\li\Desktop\curosr\qianiu\.secrets\fs_changes.log
    汇总:  退出时打印每个文件的变化次数 + 总增长字节
"""

from __future__ import annotations

import argparse
import os
import re
import signal
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

REPO = Path(r"c:\Users\li\Desktop\curosr\qianiu")
DEFAULT_LOG = REPO / ".secrets" / "fs_changes.log"
DEFAULT_DATA = Path(os.environ.get("APPDATA", "")) / "aliwangwangData"


def find_files(root: Path, include_log: bool) -> list[Path]:
    if not root.exists():
        return []
    patterns = [
        "**/*.db", "**/*.db-wal", "**/*.db-shm",
        "**/*.sqlite", "**/*.sqlite-wal", "**/*.sqlite-shm",
        "**/*.sqlite_fts", "**/*.sqlite_fts-wal",
    ]
    if include_log:
        patterns.append("app.log")
    out = set()
    for pat in patterns:
        for f in root.glob(pat):
            if f.is_file():
                out.add(f)
    return sorted(out)


def fmt_size(n: int) -> str:
    if n < 1024: return f"{n}B"
    if n < 1024*1024: return f"{n/1024:.1f}K"
    return f"{n/(1024*1024):.2f}M"


def fmt_delta(d: int) -> str:
    sign = '+' if d > 0 else ('-' if d < 0 else '')
    return f"{sign}{fmt_size(abs(d))}"


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--root", type=Path, default=DEFAULT_DATA)
    ap.add_argument("--interval", type=float, default=1.0)
    ap.add_argument("--duration", type=float, help="auto-stop after N seconds")
    ap.add_argument("--log", type=Path, default=DEFAULT_LOG)
    ap.add_argument("--no-app-log", action="store_true")
    ap.add_argument("--sample-applog", type=int, default=0,
                    help="on exit, dump last N lines of app.log to console")
    args = ap.parse_args()

    if not args.root.exists():
        print(f"[-] root not found: {args.root}", file=sys.stderr); return 2

    files = find_files(args.root, include_log=not args.no_app_log)
    print(f"[+] monitoring {len(files)} file(s) under {args.root}")
    print(f"[+] interval={args.interval}s log={args.log}")
    if args.duration:
        print(f"[+] will stop after {args.duration}s")
    print()

    # Build initial state
    state = {}
    for f in files:
        try:
            st = f.stat()
            state[f] = (st.st_mtime, st.st_size)
        except FileNotFoundError:
            continue

    # Stats
    change_count = Counter()
    total_growth = Counter()
    first_change = {}
    last_change = {}

    args.log.parent.mkdir(parents=True, exist_ok=True)
    log_fp = args.log.open("a", encoding="utf-8")
    log_fp.write(f"\n=== monitor started {time.strftime('%Y-%m-%d %H:%M:%S')} ===\n")
    log_fp.flush()

    print(f"{'time':<10} {'event':<7} {'file':<60} {'delta':>9} {'size':>9}")
    print("-" * 110)

    started = time.time()
    interrupted = False

    def stop_handler(*_):
        nonlocal interrupted
        interrupted = True
    signal.signal(signal.SIGINT, stop_handler)
    if hasattr(signal, "SIGBREAK"):
        signal.signal(signal.SIGBREAK, stop_handler)

    try:
        while not interrupted:
            if args.duration and (time.time() - started) >= args.duration:
                break
            # Check existing files
            for f, (old_mtime, old_size) in list(state.items()):
                try:
                    st = f.stat()
                except FileNotFoundError:
                    # file deleted
                    line = f"[{time.strftime('%H:%M:%S')}] DEL    {str(f.relative_to(args.root)):<60} {'':>9} {'-':>9}"
                    print(line); log_fp.write(line + "\n"); log_fp.flush()
                    del state[f]
                    change_count[str(f)] += 1
                    continue
                if st.st_mtime != old_mtime or st.st_size != old_size:
                    delta = st.st_size - old_size
                    line = (f"[{time.strftime('%H:%M:%S')}] WRITE  "
                            f"{str(f.relative_to(args.root)):<60} {fmt_delta(delta):>9} {fmt_size(st.st_size):>9}")
                    print(line); log_fp.write(line + "\n"); log_fp.flush()
                    state[f] = (st.st_mtime, st.st_size)
                    change_count[str(f)] += 1
                    if delta > 0:
                        total_growth[str(f)] += delta
                    last_change[str(f)] = time.time()
                    first_change.setdefault(str(f), time.time())
            # Check new files
            current_files = set(find_files(args.root, include_log=not args.no_app_log))
            for f in current_files - set(state.keys()):
                try:
                    st = f.stat()
                    state[f] = (st.st_mtime, st.st_size)
                    line = (f"[{time.strftime('%H:%M:%S')}] NEW    "
                            f"{str(f.relative_to(args.root)):<60} {'':>9} {fmt_size(st.st_size):>9}")
                    print(line); log_fp.write(line + "\n"); log_fp.flush()
                    change_count[str(f)] += 1
                    last_change[str(f)] = time.time()
                    first_change[str(f)] = time.time()
                except Exception:
                    continue

            time.sleep(args.interval)
    finally:
        log_fp.write(f"=== monitor stopped {time.strftime('%Y-%m-%d %H:%M:%S')} ===\n")
        log_fp.close()

    # Summary
    print("\n" + "=" * 70)
    print("SUMMARY (sorted by total growth bytes, descending)")
    print("=" * 70)
    rows = []
    for f, growth in total_growth.most_common():
        rel = str(Path(f).relative_to(args.root))
        rows.append((rel, change_count[f], growth))
    # Add files with changes but no growth
    for f, n in change_count.items():
        if f not in total_growth:
            rel = str(Path(f).relative_to(args.root))
            rows.append((rel, n, 0))

    rows.sort(key=lambda r: (-r[2], -r[1]))
    if not rows:
        print("\n[!] NO CHANGES detected during monitoring.")
        print("[!] User may not have triggered any actual data writes.")
    else:
        print(f"\n{'file':<60} {'changes':>8} {'growth':>10}")
        print("-" * 80)
        for rel, n, g in rows[:30]:
            print(f"{rel:<60} {n:>8} {fmt_delta(g):>10}")

    # By directory subtree
    print("\nGROWTH BY SUBTREE")
    print("-" * 60)
    by_subtree = defaultdict(int)
    for f, g in total_growth.items():
        rel = Path(f).relative_to(args.root)
        # group by first 2 path components
        parts = rel.parts
        key = "/".join(parts[:3]) if len(parts) >= 3 else "/".join(parts[:2]) if len(parts) >= 2 else parts[0]
        by_subtree[key] += g
    for k, g in sorted(by_subtree.items(), key=lambda x: -x[1])[:15]:
        print(f"  {k:<55s} {fmt_delta(g):>10}")

    # Sample app.log if requested
    if args.sample_applog and not args.no_app_log:
        applog = args.root / "app.log"
        if applog.exists():
            print(f"\n=== last {args.sample_applog} lines of app.log ===")
            try:
                # Read last N lines (no need for fancy; this file is text)
                with applog.open("r", encoding="utf-8", errors="ignore") as f:
                    lines = f.readlines()
                for l in lines[-args.sample_applog:]:
                    print(l.rstrip())
            except Exception as e:
                print(f"[!] read app.log err: {e}")

    return 0


if __name__ == "__main__":
    sys.exit(main() or 0)
