"""
基于 try_keys_ctypes.py 解出的 key_matches.json,dump 一个数据库的 schema。

用法:
    python dump_schema.py                   # 自动选 conversation-*.db 的第一个
    python dump_schema.py --basename group   # 选包含 'group' 的第一个
    python dump_schema.py --index 2          # 选 matches 列表里的第 2 项
    python dump_schema.py --all              # dump 所有解出的 db

输出:每个表的 CREATE 语句 + 行数 + 前 3 行样本(脱敏:超过 50 字符截断)
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

# Reuse the SQLite ctypes wrapper from try_keys_ctypes.py
sys.path.insert(0, str(Path(__file__).parent))
from try_keys_ctypes import (
    SQLite, PROFILES, DEFAULT_SQLITE_DLL, safe_copy_db,
)

REPO = Path(r"c:\Users\li\Desktop\curosr\qianiu")
DEFAULT_MATCHES = REPO / ".secrets" / "key_matches.json"

PROFILES_DICT = dict(PROFILES)


def open_with_match(sqlite: SQLite, match: dict):
    """Open a db using the (key, profile, format) recorded in matches.json."""
    src = Path(match["db"])
    if not src.exists():
        raise FileNotFoundError(src)
    copied = safe_copy_db(src)
    db = sqlite.open(str(copied), readonly=True)
    fmt = match["key_format"]
    hex_ = match["hex"]
    if fmt == "api-raw":
        rc = sqlite.key(db, bytes.fromhex(hex_))
        if rc != 0:
            raise RuntimeError(f"sqlite3_key rc={rc}")
    elif fmt == "pragma-hex":
        rc, err = sqlite.exec_(db, f"PRAGMA key = \"x'{hex_}'\"")
        if rc != 0:
            raise RuntimeError(f"PRAGMA key err: {err}")
    elif fmt == "pragma-text":
        text = hex_.replace("'", "''")
        rc, err = sqlite.exec_(db, f"PRAGMA key = '{text}'")
        if rc != 0:
            raise RuntimeError(f"PRAGMA key err: {err}")
    else:
        raise ValueError(f"unknown key_format: {fmt}")

    pragmas = PROFILES_DICT.get(match["profile"], [])
    for pk, pv in pragmas:
        rc, err = sqlite.exec_(db, f"PRAGMA {pk} = {pv}")
        if rc != 0:
            raise RuntimeError(f"PRAGMA {pk} err: {err}")
    return db, copied


def dump(sqlite: SQLite, match: dict, sample_rows: int = 3):
    print(f"\n{'='*72}")
    print(f"DB     : {match['db']}")
    print(f"profile: {match['profile']}   format: {match['key_format']}   keyLen: {match['keyLen']}")
    print('='*72)

    db, copied = open_with_match(sqlite, match)
    try:
        schema = sqlite.schema(db)
        tables = [(t, n, s) for t, n, s in schema if t == "table"]
        indexes = [(t, n, s) for t, n, s in schema if t == "index"]
        triggers = [(t, n, s) for t, n, s in schema if t == "trigger"]
        views = [(t, n, s) for t, n, s in schema if t == "view"]

        print(f"\n[{len(tables)} tables, {len(indexes)} indexes, {len(triggers)} triggers, {len(views)} views]\n")

        # Tables with row counts
        print("--- TABLES ---")
        for typ, name, sql in tables:
            n = sqlite.query_one_int(db, f'SELECT count(*) FROM "{name}"')
            print(f"\n[table] {name}    rows={n}")
            if sql:
                print(sql)
            if n and sample_rows > 0:
                # Print column names + first sample_rows rows (truncated)
                import ctypes
                # Bind sqlite3_column_name once on the dll
                col_name_fn = sqlite._dll.sqlite3_column_name
                col_name_fn.argtypes = [ctypes.c_void_p, ctypes.c_int]
                col_name_fn.restype = ctypes.c_char_p

                stmt = ctypes.c_void_p()
                tail = ctypes.c_char_p()
                rc = sqlite._prepare_v2(db, f'SELECT * FROM "{name}" LIMIT {sample_rows}'.encode("utf-8"),
                                         -1, ctypes.byref(stmt), ctypes.byref(tail))
                if rc == 0:
                    try:
                        col_count = sqlite._column_count(stmt)
                        cols = []
                        for i in range(col_count):
                            cname_b = col_name_fn(stmt, i)
                            cols.append((cname_b or b"").decode("utf-8", "ignore"))
                        print(f"  columns: {cols}")
                        # iterate rows
                        printed = 0
                        while printed < sample_rows:
                            rc2 = sqlite._step(stmt)
                            if rc2 != 100:  # not SQLITE_ROW
                                break
                            row = []
                            for i in range(col_count):
                                v = sqlite._column_text(stmt, i)
                                if v is None:
                                    row.append(sqlite._column_int(stmt, i))
                                else:
                                    s = v.decode("utf-8", "ignore")
                                    if len(s) > 50:
                                        s = s[:50] + f"... (+{len(s)-50})"
                                    row.append(s)
                            print(f"  row: {row}")
                            printed += 1
                    finally:
                        sqlite._finalize(stmt)

        # Indexes (just names + SQL)
        if indexes:
            print(f"\n--- INDEXES ({len(indexes)}) ---")
            for _, name, sql in indexes:
                print(f"  {name}  :: {sql or '(implicit)'}")

        if triggers:
            print(f"\n--- TRIGGERS ({len(triggers)}) ---")
            for _, name, sql in triggers:
                print(f"  {name}\n    {sql}")

    finally:
        sqlite.close(db)
        try:
            import shutil
            shutil.rmtree(copied.parent, ignore_errors=True)
        except Exception:
            pass


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--matches", type=Path, default=DEFAULT_MATCHES)
    ap.add_argument("--basename", default="conversation-",
                    help="substring to match in db filename (default: conversation-)")
    ap.add_argument("--index", type=int, help="explicit index in matches list")
    ap.add_argument("--all", action="store_true", help="dump all matched DBs")
    ap.add_argument("--sample-rows", type=int, default=3, help="sample rows per table (set 0 to skip)")
    ap.add_argument("--sqlite-dll", type=Path, default=DEFAULT_SQLITE_DLL)
    args = ap.parse_args()

    if not args.matches.exists():
        print(f"[-] matches file not found: {args.matches}", file=sys.stderr)
        print(f"[-] run try_keys_ctypes.py first", file=sys.stderr); return 2

    matches = json.loads(args.matches.read_text(encoding="utf-8"))
    if not matches:
        print("[-] no matches in file", file=sys.stderr); return 2

    if args.sqlite_dll is None or not Path(args.sqlite_dll).exists():
        print(f"[-] sqlite3.dll not available", file=sys.stderr); return 2

    sqlite = SQLite(Path(args.sqlite_dll))

    if args.all:
        targets = matches
    elif args.index is not None:
        targets = [matches[args.index]]
    else:
        targets = [m for m in matches if args.basename.lower() in Path(m["db"]).name.lower()]
        if not targets:
            print(f"[!] no match contains '{args.basename}' in name; falling back to first")
            targets = [matches[0]]
        else:
            targets = [targets[0]]

    for m in targets:
        try:
            dump(sqlite, m, sample_rows=args.sample_rows)
        except Exception as e:
            print(f"\n[!] dump failed for {m['db']}: {e}")

    return 0


if __name__ == "__main__":
    sys.exit(main() or 0)
