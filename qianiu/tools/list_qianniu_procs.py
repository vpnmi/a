"""List ALL Qianniu/AliWorkbench processes with their loaded DLLs + memory.

Use this instead of check_env.py --pid-only when we need to identify the
RIGHT live process to attach Frida to.

The main UI subprocess (the one we want):
  - has BOTH libaccs.dll AND aim.dll loaded
  - is the largest by RSS (Resident Set Size, actual memory in use)
  - has a parent process (it's not the launcher)

Run:
    python tools/list_qianniu_procs.py
    python tools/list_qianniu_procs.py --watch  # repeat every 2s, for life monitoring
"""

from __future__ import annotations

import argparse
import sys
import time

import psutil

KEY_DLLS = ("libaccs.dll", "aim.dll", "wtnet.dll", "messagesdkbiz.dll")


def scan_qianniu():
    rows = []
    for p in psutil.process_iter(["pid", "name", "ppid", "memory_info", "create_time"]):
        try:
            n = (p.info.get("name") or "").lower()
            if not any(k in n for k in ("aliworkbench", "alirender", "qianniu", "windmill", "wwcmd")):
                continue
            entry = {
                "pid": p.info["pid"],
                "name": p.info["name"],
                "ppid": p.info["ppid"],
                "rss_mb": p.info["memory_info"].rss / 1024 / 1024,
                "age_s": time.time() - p.info["create_time"],
                "dlls": {},
                "exe": "",
            }
            try:
                entry["exe"] = p.exe()
            except (psutil.AccessDenied, psutil.NoSuchProcess):
                pass
            try:
                paths = [m.path.lower() for m in p.memory_maps() if m.path]
                for k in KEY_DLLS:
                    entry["dlls"][k] = any(k in path for path in paths)
            except (psutil.AccessDenied, psutil.NoSuchProcess):
                entry["dlls"] = {k: None for k in KEY_DLLS}
            rows.append(entry)
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    return rows


def render(rows):
    # 优先级排序:同时有 libaccs+aim 的最大 RSS 排前
    def score(r):
        d = r["dlls"]
        s = 0
        if d.get("libaccs.dll"): s += 100
        if d.get("aim.dll"):     s += 100
        if d.get("wtnet.dll"):   s += 50
        s += r["rss_mb"]
        return -s
    rows.sort(key=score)

    print(f"{'PID':>6}  {'PPID':>6}  {'RSS(MB)':>8}  {'AGE(s)':>7}  {'NAME':<28}  libaccs aim wtnet msb")
    print("-" * 120)
    for r in rows:
        d = r["dlls"]
        def mark(k):
            v = d.get(k)
            if v is True:  return " ✓"
            if v is False: return "  "
            return " ?"
        print(f"{r['pid']:>6}  {r['ppid']:>6}  {r['rss_mb']:>8.1f}  {r['age_s']:>7.0f}  {r['name']:<28} "
              f"{mark('libaccs.dll')} {mark('aim.dll')} {mark('wtnet.dll')} {mark('messagesdkbiz.dll')}")
    print()
    # 推荐 PID
    best = next((r for r in rows if r["dlls"].get("libaccs.dll") and r["dlls"].get("aim.dll")), None)
    if best:
        print(f"[★ 推荐 attach 这个 PID]: {best['pid']}  ({best['name']}, RSS={best['rss_mb']:.0f}MB, age={best['age_s']:.0f}s)")
        print(f"   命令: $env:QN_PID = \"{best['pid']}\"")
    else:
        none_have_aim = not any(r["dlls"].get("aim.dll") for r in rows)
        if none_have_aim:
            print("[!] 没有任何进程同时加载 libaccs+aim")
            print("    → 千牛主 UI 进程可能没启动,或者还在初始化中")
            print("    → 请确认: 千牛已登录,主工作台界面可见")
        else:
            print("[!] 找到 aim 但没找到 libaccs+aim 同时加载的进程,情况异常")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--watch", action="store_true", help="repeat every 2s")
    args = ap.parse_args()

    if args.watch:
        try:
            while True:
                rows = scan_qianniu()
                print("\033[2J\033[H", end="")  # clear screen
                print(f"[scan @ {time.strftime('%H:%M:%S')}]")
                render(rows)
                time.sleep(2)
        except KeyboardInterrupt:
            print("\n[stopped]")
    else:
        rows = scan_qianniu()
        render(rows)


if __name__ == "__main__":
    main()
