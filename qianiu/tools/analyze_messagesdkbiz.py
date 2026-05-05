"""
深挖 MessageSDKBiz.dll
=======================
基于 Round 4 已 dump 的 tools/out/ 输出,做针对性分析:
  1. SQL 模板:有没有 INSERT INTO message / im.sqlite / PRAGMA cipher 这些?
  2. SQLite 静态链接证据:sqlite3_* 函数名作为字符串出现?
  3. SQLite 版本字符串
  4. messagesdk:: 命名空间下的核心类层次
  5. 跟 libaim 老 SDK 相关的 C++ 类(IM/AIM/Wangwang)
  6. 跟数据库相关的方法(InsertMessage / SendMessage / OnPush...)

需要的话也会重跑一次更深的 strings 提取(找全部 ASCII 6+ 字符串)。

用法:
    python analyze_messagesdkbiz.py
    python analyze_messagesdkbiz.py --dll D:/软件安装/千牛/9.96.00N/MessageSDKBiz.dll
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path
from collections import Counter, defaultdict

REPO = Path(r"c:\Users\li\Desktop\curosr\qianiu")
OUT = REPO / "tools" / "out"

DEFAULT_DLLS = [
    Path(r"D:\软件安装\千牛\9.96.00N\MessageSDKBiz.dll"),
    Path(r"D:\软件安装\千牛\9.96.00N\MessageSDKModel.dll"),
    Path(r"D:\软件安装\千牛\9.96.00N\AppBiz.dll"),
    Path(r"D:\软件安装\千牛\9.96.00N\qnbiz.dll"),
    Path(r"D:\软件安装\千牛\9.96.00N\qnmodel.dll"),
]

# 类别 → 字符串模式(匹配则归入)
CATEGORIES = {
    "sql_dml": [
        rb"INSERT\s+(?:OR\s+\w+\s+)?INTO\s+\w+",
        rb"REPLACE\s+(?:OR\s+\w+\s+)?INTO\s+\w+",
        rb"UPDATE\s+\w+\s+SET",
        rb"DELETE\s+FROM\s+\w+",
        rb"SELECT\s+.{1,80}\s+FROM\s+\w+",
    ],
    "sql_ddl": [
        rb"CREATE\s+TABLE",
        rb"CREATE\s+(?:UNIQUE\s+)?INDEX",
        rb"CREATE\s+TRIGGER",
        rb"CREATE\s+VIEW",
        rb"CREATE\s+VIRTUAL\s+TABLE",
        rb"DROP\s+TABLE",
    ],
    "sqlcipher": [
        rb"PRAGMA\s+key",
        rb"PRAGMA\s+cipher",
        rb"PRAGMA\s+kdf",
        rb"PRAGMA\s+hmac",
        rb"PRAGMA\s+rekey",
    ],
    "sqlite_api_strings": [
        rb"sqlite3_prepare_v[23]",
        rb"sqlite3_step",
        rb"sqlite3_bind_(text|int|blob|null)",
        rb"sqlite3_open_v2",
        rb"sqlite3_key",
        rb"sqlite3_exec",
        rb"sqlite3_column_",
        rb"sqlite3_finalize",
    ],
    "sqlite_version": [
        rb"3\.\d{2}\.\d{1,2}\b",  # SQLite version like 3.34.0
    ],
    "libaim_paths": [
        rb"im\.sqlite",
        rb"sync\.sqlite",
        rb"libaim",
        rb"@cntaobao",
        rb"libaim/database",
        rb"MessageSDK[\\/]libaim",
    ],
    "im_classes": [
        rb"AIMMsgService",
        rb"AIMMsgDB",
        rb"AIMConv",
        rb"messagesdk::",
        rb"IMessageMgr",
        rb"IMsgMgr",
        rb"IGroupMgr",
        rb"WWMsg",
        rb"WangwangMsg",
        rb"impass::",
        rb"impaas::",
    ],
    "send_recv_methods": [
        rb"::Send(?:Message|Msg|Chat)",
        rb"::Recv(?:Message|Msg|Chat)",
        rb"::OnReceive",
        rb"::OnPush",
        rb"::Insert(?:Message|Msg)",
        rb"::Update(?:Message|Msg)",
        rb"::Query(?:Message|Msg)",
        rb"::HandleMessage",
    ],
    "wal_journal": [
        rb"WAL",
        rb"-wal\b",
        rb"-shm\b",
        rb"journal_mode",
    ],
}

# 一些通用 SQL 关键字 (table names) 我们也想找
TABLE_NAMES_OF_INTEREST = [
    b"message", b"conversation", b"group", b"profile", b"relation",
    b"chat", b"msg", b"contact", b"setting", b"history",
]


def extract_strings(data: bytes, min_len: int = 6) -> list[bytes]:
    """ASCII printable strings >= min_len."""
    return re.findall(rb"[\x20-\x7e]{%d,}" % min_len, data)


def categorize_strings(strings: list[bytes]) -> dict[str, list[tuple[bytes, int]]]:
    """For each category, return matching strings with counts."""
    result = {}
    for cat, pats in CATEGORIES.items():
        compiled = [re.compile(p, re.IGNORECASE) for p in pats]
        matches = []
        for s in strings:
            for c in compiled:
                if c.search(s):
                    matches.append(s)
                    break
        # Dedupe with count
        counter = Counter(matches)
        result[cat] = sorted(counter.items(), key=lambda x: -x[1])
    return result


def find_table_refs(strings: list[bytes]) -> dict[bytes, list[bytes]]:
    """Find strings that mention specific table names."""
    out = defaultdict(list)
    for table in TABLE_NAMES_OF_INTEREST:
        pat = re.compile(rb"\b" + table + rb"\b", re.IGNORECASE)
        for s in strings:
            if pat.search(s) and len(s) < 300:
                out[table].append(s)
    return out


def analyze_dll(dll: Path) -> dict:
    if not dll.exists():
        return {"_error": f"not found: {dll}"}
    try:
        data = dll.read_bytes()
    except Exception as e:
        return {"_error": str(e)}

    strings = extract_strings(data, min_len=6)
    print(f"\n{'='*72}\n{dll.name}  size={len(data)/1024/1024:.2f} MB  ASCII strings={len(strings)}\n{'='*72}")

    cats = categorize_strings(strings)
    out = {"file": str(dll), "size": len(data), "strings_total": len(strings), "categories": {}}

    for cat, items in cats.items():
        if not items: continue
        out["categories"][cat] = items[:20]  # top 20
        print(f"\n--- {cat} ({sum(c for _, c in items)} hits, {len(items)} unique) ---")
        for s, n in items[:15]:
            try:
                txt = s.decode("ascii", "ignore")
            except Exception:
                continue
            if len(txt) > 200:
                txt = txt[:200] + f"... (+{len(txt)-200})"
            print(f"  ×{n:<3d}  {txt}")

    # Table mentions
    table_refs = find_table_refs(strings)
    if any(table_refs.values()):
        print(f"\n--- references to table names ---")
        for tbl, refs in table_refs.items():
            uniq = list(set(refs))
            if not uniq: continue
            print(f"\n  [{tbl.decode()}]  {len(refs)} occurrences, {len(uniq)} unique")
            for r in uniq[:10]:
                txt = r.decode("ascii", "ignore")
                if len(txt) > 200: txt = txt[:200] + "..."
                print(f"      {txt}")

    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--dll", type=Path, action="append", help="specific DLL(s) to analyze; default: a fixed list")
    ap.add_argument("--out-md", type=Path, default=OUT / "MessageSDKBiz_deep.md", help="markdown report path")
    args = ap.parse_args()

    targets = args.dll if args.dll else DEFAULT_DLLS
    targets = [t for t in targets if t.exists()]
    if not targets:
        print("[-] no target DLL found"); return 2

    print(f"[+] analyzing {len(targets)} DLL(s)")
    for t in targets:
        analyze_dll(t)

    print(f"\n[done] reports inline above. Vue raw字符串文件: tools/out/<dll>_strings.txt")
    return 0


if __name__ == "__main__":
    sys.exit(main() or 0)
