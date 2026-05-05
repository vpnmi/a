"""
找出 libaim 静态链接 SQLite 的宿主 DLL
======================================

策略:
  1. 扫描千牛安装目录所有 DLL,grep 字符串 "im.sqlite" / "libaim" / "sqlite3"
  2. 对找到的 DLL 进一步分析:有多少 sqlite_* 字符串(暗示静态链接 SQLite)
  3. 输出嫌疑排行 — 嫌疑最大的 DLL 就是 libaim 宿主

  补充识别:静态链接的 SQLite 通常有特征字符串:
    - "sqlite3" 版本字符串如 "3.34.0"
    - "INSERT", "SELECT" 等关键字
    - "main", "temp" 等数据库名
    - "PRAGMA cipher_*" 系列(SQLCipher 特征)

用法:
    python find_libaim_host.py
    python find_libaim_host.py --root "D:\软件安装\千牛\9.96.00N"
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path
from collections import Counter

DEFAULT_ROOTS = [
    Path(r"D:\软件安装\千牛\9.96.00N"),
    Path(r"D:\软件安装\千牛\9.97.00N"),
    Path(r"D:\软件安装\千牛\9.93.00N"),
]

# 这些字符串出现在 DLL 里,几乎可以确定它静态链接了 SQLite
STATIC_SQLITE_MARKERS = [
    rb"sqlite3_prepare_v2",
    rb"sqlite3_step",
    rb"sqlite3_bind_text",
    rb"sqlite3_open_v2",
    rb"sqlite3_key",
    rb"PRAGMA cipher_",
    rb"PRAGMA cipher_compatibility",
    rb"PRAGMA cipher_page_size",
]

# libaim 特征
LIBAIM_MARKERS = [
    rb"im.sqlite",
    rb"libaim",
    rb"@cntaobao",
    rb"sync.sqlite",
    rb"im.sqlite_fts",
    rb"libaim/database",
    rb"AIMSdk",
]

# 一般 SQLite 关键字(噪声指标)
SQL_KEYWORDS = [
    rb"INSERT INTO",
    rb"REPLACE INTO",
    rb"SELECT ",
    rb"UPDATE ",
    rb"DELETE FROM",
    rb"CREATE TABLE",
    rb"PRAGMA ",
]

# SQLite 版本字符串模式
SQLITE_VERSION_RE = re.compile(rb"3\.\d+\.\d+(\.\d+)?")


def scan_file(p: Path) -> dict:
    if not p.exists() or p.stat().st_size == 0:
        return None
    try:
        data = p.read_bytes()
    except Exception:
        return None

    out = {
        "path": str(p),
        "size": len(data),
        "static_sqlite_markers": Counter(),
        "libaim_markers": Counter(),
        "sql_keywords": Counter(),
        "sqlite_versions": set(),
    }
    for m in STATIC_SQLITE_MARKERS:
        n = data.count(m)
        if n > 0:
            out["static_sqlite_markers"][m.decode()] = n
    for m in LIBAIM_MARKERS:
        n = data.count(m)
        if n > 0:
            out["libaim_markers"][m.decode()] = n
    for m in SQL_KEYWORDS:
        n = data.count(m)
        if n > 0:
            out["sql_keywords"][m.decode()] = n
    for vm in SQLITE_VERSION_RE.finditer(data):
        try:
            v = vm.group().decode()
            # filter to plausible SQLite versions (3.30 - 3.50)
            major, minor, *_ = v.split(".")
            if int(major) == 3 and 25 <= int(minor) <= 50:
                out["sqlite_versions"].add(v)
        except Exception:
            pass
    return out


def score(report: dict) -> float:
    """Return suspicion score: higher = more likely libaim host."""
    s = 0.0
    s += sum(report["static_sqlite_markers"].values()) * 1.0
    s += sum(report["libaim_markers"].values()) * 5.0   # libaim 标记权重更高
    s += sum(report["sql_keywords"].values()) * 0.1
    s += len(report["sqlite_versions"]) * 10.0
    return s


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--root", type=Path)
    ap.add_argument("--top", type=int, default=10)
    args = ap.parse_args()

    if args.root:
        roots = [args.root]
    else:
        roots = [r for r in DEFAULT_ROOTS if r.exists()]
    if not roots:
        print("[-] no Qianniu install root found"); return 2
    root = roots[0]
    print(f"[+] scanning: {root}")

    files = sorted(root.glob("*.dll")) + sorted(root.glob("*.exe"))
    print(f"[+] {len(files)} binaries to scan\n")

    reports = []
    for f in files:
        r = scan_file(f)
        if r and (r["static_sqlite_markers"] or r["libaim_markers"] or r["sql_keywords"]):
            reports.append(r)

    reports.sort(key=lambda r: -score(r))

    print(f"=== Top {args.top} suspects (by static-sqlite + libaim markers) ===\n")
    for r in reports[:args.top]:
        s = score(r)
        name = Path(r["path"]).name
        print(f"┌─ [{s:>6.1f}]  {name}  (size={r['size']/1024/1024:.1f} MB)")
        if r["libaim_markers"]:
            print(f"│   libaim markers:")
            for k, v in r["libaim_markers"].most_common():
                print(f"│     {k:<30s} ×{v}")
        if r["static_sqlite_markers"]:
            print(f"│   static SQLite markers:")
            for k, v in r["static_sqlite_markers"].most_common():
                print(f"│     {k:<30s} ×{v}")
        if r["sqlite_versions"]:
            print(f"│   SQLite versions: {sorted(r['sqlite_versions'])}")
        if r["sql_keywords"]:
            top_sql = r["sql_keywords"].most_common(3)
            print(f"│   SQL keywords (top 3): {top_sql}")
        print(f"└─\n")

    # Special check: which binaries claim to embed sqlite3 vs link external?
    print("\n=== Diagnosis ===")
    print("Binaries with `sqlite3_prepare_v2` string occurring 3+ times = likely STATIC link:")
    for r in reports:
        n = r["static_sqlite_markers"].get("sqlite3_prepare_v2", 0)
        if n >= 3:
            print(f"  ★ {Path(r['path']).name}  ({n} occurrences)")
    print()
    print("Binaries containing 'im.sqlite' string = libaim host:")
    for r in reports:
        n = r["libaim_markers"].get("im.sqlite", 0) + r["libaim_markers"].get("libaim", 0)
        if n > 0:
            print(f"  ★ {Path(r['path']).name}  (im.sqlite ×{r['libaim_markers'].get('im.sqlite', 0)}, libaim ×{r['libaim_markers'].get('libaim', 0)})")


if __name__ == "__main__":
    sys.exit(main() or 0)
