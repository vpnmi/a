"""
千牛 SQLCipher 消息库离线读取
=============================

用法:
    # 1. 拿到 key(从 probe_qianniu.js 输出里复制 hex)
    # 2. 关闭千牛(避免 WAL 锁竞争),或者 copy 一份 db 出来读
    python read_qn_db.py --key 0123abcd...  --db <path-to-conversation-0.db>

    # 列出所有表 + 行数:
    python read_qn_db.py --key <hex> --db <db> --schema

    # 导出最近 N 条消息:
    python read_qn_db.py --key <hex> --db <db> --tail 50

    # 增量监听(基于 WAL/mtime 轮询):
    python read_qn_db.py --key <hex> --db <db> --watch

    # 自动找数据库:
    python read_qn_db.py --key <hex> --autofind

依赖:
    pip install sqlcipher3-binary

注意:
    - SQLCipher 有 v1/v2/v3/v4 几代,千牛大概率是 v3 或 v4。脚本会逐个尝试。
    - key 形式有两种:
        a) 32 字节 raw key  → 用 PRAGMA key = "x'HEX'"
        b) ASCII passphrase → 用 PRAGMA key = '<text>'
      脚本两种都会试。
    - 千牛运行时 db 文件可能被独占。WAL 模式下 reader 不会被 writer 阻塞,但
      要设置正确的 cipher 参数。建议先 copy:
        copy conversation-0.db   conversation-0.db.copy
        copy conversation-0.db-wal conversation-0.db.copy-wal  (如有)
        copy conversation-0.db-shm conversation-0.db.copy-shm  (如有)
"""

from __future__ import annotations

import argparse
import binascii
import glob
import json
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

try:
    import sqlcipher3  # sqlcipher3-binary
except ImportError:
    print("ERROR: pip install sqlcipher3-binary", file=sys.stderr)
    sys.exit(2)


DEFAULT_QN_DATA = Path(os.environ.get("APPDATA", "")) / "aliwangwangData"


# SQLCipher version → cipher_compatibility / page_size / kdf_iter / hmac defaults
SQLCIPHER_PROFILES = [
    # (label, pragmas[]):
    ("v4-default", [
        ("cipher_compatibility", "4"),
    ]),
    ("v3-default", [
        ("cipher_compatibility", "3"),
    ]),
    ("v3-explicit", [
        ("cipher_page_size", "1024"),
        ("kdf_iter", "64000"),
        ("cipher_hmac_algorithm", "HMAC_SHA1"),
        ("cipher_kdf_algorithm", "PBKDF2_HMAC_SHA1"),
    ]),
    ("v2-explicit", [
        ("cipher_page_size", "1024"),
        ("kdf_iter", "4000"),
        ("cipher_use_hmac", "OFF"),
    ]),
    ("v1-explicit", [
        ("cipher_page_size", "1024"),
        ("kdf_iter", "4000"),
        ("cipher_use_hmac", "OFF"),
        ("cipher_default_kdf_iter", "4000"),
    ]),
]


def normalize_key(raw: str) -> tuple[str, str]:
    """Return (sqlite_pragma_value, kind). kind ∈ {'hex','text'}."""
    s = raw.strip()
    # strip 0x/x prefix and whitespace
    if s.lower().startswith("0x"):
        s = s[2:]
    s_clean = s.replace(" ", "").replace(":", "")
    if all(c in "0123456789abcdefABCDEF" for c in s_clean) and len(s_clean) in (32, 64, 96, 128):
        return f"x'{s_clean}'", "hex"
    return repr(raw), "text"  # quoted as text


def try_open(db_path: Path, key: str) -> tuple[sqlcipher3.Connection | None, str | None]:
    pragma_key, kind = normalize_key(key)
    last_err = None
    for label, pragmas in SQLCIPHER_PROFILES:
        try:
            conn = sqlcipher3.connect(str(db_path))
            cur = conn.cursor()
            cur.execute(f"PRAGMA key = {pragma_key}")
            for pk, pv in pragmas:
                cur.execute(f"PRAGMA {pk} = {pv}")
            # Probe by reading sqlite_master
            cur.execute("SELECT count(*) FROM sqlite_master")
            cur.fetchone()
            print(f"[+] opened with profile={label} keyKind={kind}")
            return conn, label
        except Exception as e:
            last_err = e
            try: conn.close()
            except Exception: pass
    print(f"[-] all profiles failed; last error: {last_err}", file=sys.stderr)
    return None, None


def cmd_schema(conn: sqlcipher3.Connection):
    cur = conn.cursor()
    cur.execute("SELECT type, name, sql FROM sqlite_master ORDER BY type, name")
    rows = cur.fetchall()
    print(f"\n=== schema objects: {len(rows)} ===")
    for typ, name, sql in rows:
        print(f"\n--- {typ}: {name} ---")
        if sql:
            print(sql)
        if typ == "table":
            try:
                cur.execute(f'SELECT count(*) FROM "{name}"')
                n = cur.fetchone()[0]
                print(f"[rows: {n}]")
            except Exception as e:
                print(f"[count failed: {e}]")


def find_message_table(conn) -> str | None:
    """Heuristic: look for a table whose name + columns suggest 'messages'."""
    cur = conn.cursor()
    cur.execute("SELECT name FROM sqlite_master WHERE type='table'")
    tables = [r[0] for r in cur.fetchall()]
    # Common patterns: 'message', 'msg', 'chat_message', 'conversation_msg'
    candidates = [t for t in tables if any(k in t.lower() for k in ("message", "msg", "chat"))]
    # Score candidates by column hints
    best, best_score = None, -1
    for t in candidates:
        try:
            cur.execute(f'PRAGMA table_info("{t}")')
            cols = [r[1].lower() for r in cur.fetchall()]
        except Exception:
            continue
        score = 0
        for hint in ("content", "text", "body", "msg", "send", "from", "sender", "time", "create"):
            score += sum(1 for c in cols if hint in c)
        if score > best_score:
            best, best_score = t, score
    return best


def cmd_tail(conn, n: int):
    table = find_message_table(conn)
    if not table:
        print("[!] could not auto-detect message table — falling back to schema dump", file=sys.stderr)
        cmd_schema(conn)
        return
    print(f"[+] message table guess: {table}")
    cur = conn.cursor()
    cur.execute(f'PRAGMA table_info("{table}")')
    cols = [r[1] for r in cur.fetchall()]
    # Find a time-like column to order by
    time_col = next((c for c in cols if any(k in c.lower() for k in ("time", "create", "date", "ts"))), None)
    order = f'ORDER BY "{time_col}" DESC' if time_col else 'ORDER BY rowid DESC'
    cur.execute(f'SELECT * FROM "{table}" {order} LIMIT ?', (n,))
    rows = cur.fetchall()
    out = []
    for r in rows:
        out.append({c: (v.hex() if isinstance(v, (bytes, bytearray)) else v) for c, v in zip(cols, r)})
    print(json.dumps(out, ensure_ascii=False, indent=2, default=str))


def cmd_watch(conn, db_path: Path, interval: float):
    """Poll the messages table and emit new rows."""
    table = find_message_table(conn)
    if not table:
        print("[!] could not auto-detect message table", file=sys.stderr); return
    cur = conn.cursor()
    cur.execute(f'SELECT MAX(rowid) FROM "{table}"')
    last = cur.fetchone()[0] or 0
    print(f"[+] watching {table}, starting after rowid={last}")
    while True:
        try:
            cur.execute(f'SELECT rowid, * FROM "{table}" WHERE rowid > ? ORDER BY rowid ASC', (last,))
            rows = cur.fetchall()
            cur.execute(f'PRAGMA table_info("{table}")')
            cols = ["rowid"] + [r[1] for r in cur.fetchall()]
            for r in rows:
                rec = {c: (v.hex() if isinstance(v, (bytes, bytearray)) else v) for c, v in zip(cols, r)}
                print(json.dumps(rec, ensure_ascii=False, default=str))
                last = rec["rowid"]
        except Exception as e:
            print(f"[watch] {e}", file=sys.stderr)
        time.sleep(interval)


def autofind_dbs() -> list[Path]:
    if not DEFAULT_QN_DATA.exists():
        return []
    return sorted(DEFAULT_QN_DATA.glob("MessageSDK/*/*/conversation-*.db"))


def safe_copy(src: Path) -> Path:
    """Copy db + wal + shm to a temp location for hot-reading."""
    tmp = Path(tempfile.mkdtemp(prefix="qn_db_"))
    dst = tmp / src.name
    shutil.copy2(src, dst)
    for suf in ("-wal", "-shm"):
        s = src.with_name(src.name + suf)
        if s.exists():
            shutil.copy2(s, tmp / s.name)
    return dst


def main():
    ap = argparse.ArgumentParser(formatter_class=argparse.RawTextHelpFormatter, description=__doc__)
    ap.add_argument("--key", required=True, help="SQLCipher key (hex or passphrase)")
    ap.add_argument("--db", help="path to .db file")
    ap.add_argument("--autofind", action="store_true", help="scan default Qianniu data dir for DBs")
    ap.add_argument("--copy-first", action="store_true", help="copy db to temp dir before opening (safer if Qianniu running)")
    ap.add_argument("--schema", action="store_true", help="dump schema and row counts")
    ap.add_argument("--tail", type=int, metavar="N", help="dump latest N rows from message table")
    ap.add_argument("--watch", action="store_true", help="follow new messages")
    ap.add_argument("--interval", type=float, default=1.0, help="watch poll interval seconds")
    args = ap.parse_args()

    targets: list[Path] = []
    if args.db:
        targets = [Path(args.db)]
    elif args.autofind:
        targets = autofind_dbs()
        if not targets:
            print("[-] no DBs found in default location"); return 2
        print(f"[+] auto-found {len(targets)} DB(s):")
        for t in targets: print(f"    {t}")
    else:
        ap.error("provide --db or --autofind")

    for t in targets:
        if not t.exists():
            print(f"[-] missing: {t}"); continue
        print(f"\n========== {t} ==========")
        path = safe_copy(t) if args.copy_first else t
        conn, profile = try_open(path, args.key)
        if not conn:
            continue
        try:
            if args.schema or (not args.tail and not args.watch):
                cmd_schema(conn)
            if args.tail:
                cmd_tail(conn, args.tail)
            if args.watch:
                cmd_watch(conn, path, args.interval)
        finally:
            conn.close()
    return 0


if __name__ == "__main__":
    sys.exit(main() or 0)
