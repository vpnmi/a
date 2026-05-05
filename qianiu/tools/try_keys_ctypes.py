"""
不依赖 sqlcipher3 / pysqlcipher3 的 SQLCipher 解密工具
=====================================================

策略:直接用 ctypes 加载千牛自己的 sqlite3.dll(本来就是 SQLCipher 实现),
      规避所有 Windows pip 编译问题。版本与千牛运行时一模一样,
      行为 100% 兼容(因为这是千牛实际在用的那个 dll)。

用法:
    python try_keys_ctypes.py
    python try_keys_ctypes.py --keylen 16
    python try_keys_ctypes.py --verbose
    python try_keys_ctypes.py --sqlite-dll "D:\软件安装\千牛\9.91.00N\sqlite3.dll"

输出:
    .secrets/key_matches.json  — 哪个 db 用哪个 key + 哪个 profile
"""

from __future__ import annotations

import argparse
import ctypes
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from collections import defaultdict
from pathlib import Path

# ============================================================================
# Paths
# ============================================================================
REPO = Path(r"c:\Users\li\Desktop\curosr\qianiu")
DEFAULT_SECRETS = REPO / ".secrets" / "sqlcipher_key.txt"
DEFAULT_MATCHES = REPO / ".secrets" / "key_matches.json"
DEFAULT_QN_DATA = Path(os.environ.get("APPDATA", "")) / "aliwangwangData"

# Possible install roots — tried in order. None means auto-discover.
QN_INSTALL_ROOTS = [
    Path(r"D:\软件安装\千牛"),
    Path(r"D:\Program Files (x86)\AliWangWang\千牛工作台"),
    Path(r"C:\Program Files (x86)\AliWangWang\千牛工作台"),
    Path(r"C:\Program Files\AliWangWang\千牛工作台"),
    Path(r"D:\AliWangWang\千牛工作台"),
]


def _read_text_any(p: Path) -> str:
    """Read a file trying common Windows encodings."""
    for enc in ("utf-8", "utf-8-sig", "gbk", "mbcs"):
        try:
            return p.read_text(encoding=enc)
        except UnicodeDecodeError:
            continue
        except Exception:
            return ""
    return ""


def _resolve_shortcut() -> Path | None:
    """Resolve the start-menu shortcut to find AliWorkbench.exe install dir."""
    lnk = Path(r"C:\ProgramData\Microsoft\Windows\Start Menu\Programs\千牛工作台\千牛工作台.lnk")
    if not lnk.exists():
        return None
    try:
        ps = subprocess.run([
            "powershell", "-NoProfile", "-Command",
            f"$sh = New-Object -ComObject WScript.Shell; "
            f"$s = $sh.CreateShortcut('{lnk}'); $s.TargetPath"
        ], capture_output=True, text=True, timeout=10)
        target = ps.stdout.strip()
        if target and Path(target).exists():
            return Path(target).parent
    except Exception:
        pass
    return None


def find_qianniu_sqlite_dll() -> Path | None:
    """Locate sqlite3.dll inside Qianniu install. Tries (in order):
       1. AliWorkbench.ini → Version=X.YY.ZZN  → <root>/<X.YY.ZZN>/sqlite3.dll
       2. Glob all subdirs under each candidate root
       3. Resolve start-menu shortcut to find install dir, then repeat
    """
    candidates: list[Path] = list(QN_INSTALL_ROOTS)
    sc = _resolve_shortcut()
    if sc and sc not in candidates:
        candidates.insert(0, sc)

    found: list[Path] = []
    for root in candidates:
        if not root or not root.exists():
            continue
        # Try ini-specified version first (most likely the active one)
        ini = root / "AliWorkbench.ini"
        if ini.exists():
            txt = _read_text_any(ini)
            m = re.search(r"Version\s*=\s*([^\r\n;]+)", txt)
            if m:
                ver = m.group(1).strip()
                p = root / ver / "sqlite3.dll"
                if p.exists():
                    return p  # exact match — strongly prefer this
        # Glob: any version subdir with sqlite3.dll
        for p in root.glob("*/sqlite3.dll"):
            found.append(p)
        # Sometimes the dll is at root
        p = root / "sqlite3.dll"
        if p.exists():
            found.append(p)

    if found:
        # Prefer the lexicographically largest (newest version) when no ini match
        found.sort(key=lambda p: p.parent.name, reverse=True)
        return found[0]
    return None


# Try at import time; fall back to None if not found (will be reported in main)
DEFAULT_SQLITE_DLL = find_qianniu_sqlite_dll()


# ============================================================================
# SQLCipher ctypes binding
# ============================================================================
SQLITE_OK = 0

# Open flags
SQLITE_OPEN_READONLY = 0x01
SQLITE_OPEN_READWRITE = 0x02
SQLITE_OPEN_CREATE = 0x04


class SQLite:
    """Thin ctypes wrapper around the SQLCipher-enabled sqlite3.dll."""

    def __init__(self, dll_path: Path):
        if not dll_path.exists():
            raise FileNotFoundError(f"sqlite3.dll not found: {dll_path}")
        # Load the DLL
        self._dll = ctypes.CDLL(str(dll_path))

        # Bind required functions with proper signatures
        self._open_v2 = self._dll.sqlite3_open_v2
        self._open_v2.argtypes = [ctypes.c_char_p, ctypes.POINTER(ctypes.c_void_p),
                                   ctypes.c_int, ctypes.c_char_p]
        self._open_v2.restype = ctypes.c_int

        self._close = self._dll.sqlite3_close_v2 if hasattr(self._dll, 'sqlite3_close_v2') else self._dll.sqlite3_close
        self._close.argtypes = [ctypes.c_void_p]
        self._close.restype = ctypes.c_int

        self._key = self._dll.sqlite3_key
        self._key.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int]
        self._key.restype = ctypes.c_int

        self._exec = self._dll.sqlite3_exec
        self._exec.argtypes = [ctypes.c_void_p, ctypes.c_char_p,
                                ctypes.c_void_p, ctypes.c_void_p,
                                ctypes.POINTER(ctypes.c_char_p)]
        self._exec.restype = ctypes.c_int

        self._errmsg = self._dll.sqlite3_errmsg
        self._errmsg.argtypes = [ctypes.c_void_p]
        self._errmsg.restype = ctypes.c_char_p

        self._free = self._dll.sqlite3_free
        self._free.argtypes = [ctypes.c_void_p]
        self._free.restype = None

        self._prepare_v2 = self._dll.sqlite3_prepare_v2
        self._prepare_v2.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int,
                                      ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(ctypes.c_char_p)]
        self._prepare_v2.restype = ctypes.c_int

        self._step = self._dll.sqlite3_step
        self._step.argtypes = [ctypes.c_void_p]
        self._step.restype = ctypes.c_int

        self._finalize = self._dll.sqlite3_finalize
        self._finalize.argtypes = [ctypes.c_void_p]
        self._finalize.restype = ctypes.c_int

        self._column_int = self._dll.sqlite3_column_int
        self._column_int.argtypes = [ctypes.c_void_p, ctypes.c_int]
        self._column_int.restype = ctypes.c_int

        self._column_text = self._dll.sqlite3_column_text
        self._column_text.argtypes = [ctypes.c_void_p, ctypes.c_int]
        self._column_text.restype = ctypes.c_char_p

        self._column_count = self._dll.sqlite3_column_count
        self._column_count.argtypes = [ctypes.c_void_p]
        self._column_count.restype = ctypes.c_int

    def open(self, filename: str, readonly: bool = True) -> ctypes.c_void_p:
        db = ctypes.c_void_p()
        flags = SQLITE_OPEN_READONLY if readonly else (SQLITE_OPEN_READWRITE | SQLITE_OPEN_CREATE)
        rc = self._open_v2(filename.encode("utf-8"), ctypes.byref(db), flags, None)
        if rc != SQLITE_OK:
            if db.value:
                self._close(db)
            raise RuntimeError(f"open_v2 rc={rc}: {filename}")
        return db

    def close(self, db):
        if db and db.value:
            self._close(db)

    def key(self, db, key_bytes: bytes) -> int:
        buf = (ctypes.c_ubyte * len(key_bytes))(*key_bytes)
        return self._key(db, buf, len(key_bytes))

    def exec_(self, db, sql: str) -> tuple[int, str | None]:
        errmsg_p = ctypes.c_char_p()
        rc = self._exec(db, sql.encode("utf-8"), None, None, ctypes.byref(errmsg_p))
        msg = None
        if errmsg_p.value:
            msg = errmsg_p.value.decode("utf-8", "ignore")
            # Note: errmsg from sqlite3_exec must be freed with sqlite3_free
            self._free(ctypes.cast(errmsg_p, ctypes.c_void_p))
        return rc, msg

    def errmsg(self, db) -> str:
        m = self._errmsg(db)
        return m.decode("utf-8", "ignore") if m else ""

    def query_one_int(self, db, sql: str) -> int | None:
        stmt = ctypes.c_void_p()
        tail = ctypes.c_char_p()
        rc = self._prepare_v2(db, sql.encode("utf-8"), -1, ctypes.byref(stmt), ctypes.byref(tail))
        if rc != SQLITE_OK:
            return None
        try:
            rc2 = self._step(stmt)
            if rc2 == 100:  # SQLITE_ROW
                return self._column_int(stmt, 0)
            return None
        finally:
            self._finalize(stmt)

    def schema(self, db) -> list[tuple[str, str, str]]:
        """Return list of (type, name, sql) from sqlite_master."""
        out = []
        stmt = ctypes.c_void_p()
        tail = ctypes.c_char_p()
        rc = self._prepare_v2(db, b"SELECT type, name, sql FROM sqlite_master ORDER BY type, name",
                              -1, ctypes.byref(stmt), ctypes.byref(tail))
        if rc != SQLITE_OK:
            return out
        try:
            while True:
                rc2 = self._step(stmt)
                if rc2 != 100:  # not SQLITE_ROW
                    break
                t = self._column_text(stmt, 0)
                n = self._column_text(stmt, 1)
                s = self._column_text(stmt, 2)
                out.append((
                    (t or b"").decode("utf-8", "ignore"),
                    (n or b"").decode("utf-8", "ignore"),
                    (s or b"").decode("utf-8", "ignore"),
                ))
        finally:
            self._finalize(stmt)
        return out


# ============================================================================
# SQLCipher profile matrix (PRAGMA combos)
# ============================================================================
PROFILES = [
    ("v4-default",     [("cipher_compatibility", "4")]),
    ("v3-default",     [("cipher_compatibility", "3")]),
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
    ("custom-fast-kdf", [
        ("cipher_compatibility", "3"),
        ("kdf_iter", "1"),
    ]),
    ("custom-1k-kdf", [
        ("cipher_compatibility", "3"),
        ("kdf_iter", "1000"),
    ]),
    ("custom-100-kdf", [
        ("cipher_compatibility", "3"),
        ("kdf_iter", "100"),
    ]),
    ("v4-page4k",      [("cipher_compatibility", "4"), ("cipher_page_size", "4096")]),
    ("v3-page4k",      [("cipher_compatibility", "3"), ("cipher_page_size", "4096")]),
    ("v4-page2k",      [("cipher_compatibility", "4"), ("cipher_page_size", "2048")]),
    ("aes128-no-hmac", [
        ("cipher_page_size", "1024"),
        ("kdf_iter", "1"),
        ("cipher_use_hmac", "OFF"),
    ]),
    ("ali-mmkv-style", [
        ("cipher_page_size", "4096"),
        ("kdf_iter", "1"),
        ("cipher_use_hmac", "OFF"),
        ("cipher_compatibility", "3"),
    ]),
    # 完全不设置 — 让 dll 用其编译时默认
    ("dll-default", []),
]


# ============================================================================
# Logic
# ============================================================================
def load_secrets(path: Path) -> list[dict]:
    if not path.exists():
        return []
    out = []
    for raw in path.read_text(encoding="utf-8", errors="ignore").splitlines():
        raw = raw.strip()
        if not raw or raw.startswith("#"):
            continue
        parts = raw.split("\t")
        if len(parts) < 3:
            parts = raw.split()
        if len(parts) < 3:
            continue
        try:
            out.append({
                "db": parts[0],
                "keyLen": int(parts[1]),
                "hex": parts[2].lower().strip(),
            })
        except ValueError:
            continue
    return out


def safe_copy_db(src: Path) -> Path:
    tmp = Path(tempfile.mkdtemp(prefix="qn_try_"))
    dst = tmp / src.name
    shutil.copy2(src, dst)
    for suf in ("-wal", "-shm"):
        s = src.with_name(src.name + suf)
        if s.exists():
            try: shutil.copy2(s, tmp / s.name)
            except Exception: pass
    return dst


def try_unlock(sqlite: SQLite, db_path: Path, key_hex: str, verbose=False):
    """Try every PRAGMA profile. Return (profile_name, schema_count) on first success."""
    try:
        key_bytes = bytes.fromhex(key_hex)
    except ValueError:
        # Not hex — treat as utf8 passphrase
        key_bytes = key_hex.encode("utf-8")

    # Two key formats to try:
    #   1. raw bytes via sqlite3_key
    #   2. PRAGMA key = "x'HEX'" via sqlite3_exec (text form)
    formats = [
        ("api-raw", "key_api"),     # call sqlite3_key with raw bytes
        ("pragma-hex", "key_pragma_hex"),  # PRAGMA key = "x'HEX'"
        ("pragma-text", "key_pragma_text"), # PRAGMA key = '<text>' (passphrase mode)
    ]

    for fmt_name, fmt in formats:
        for profile_name, pragmas in PROFILES:
            db = None
            try:
                db = sqlite.open(str(db_path), readonly=True)
                if fmt == "key_api":
                    rc = sqlite.key(db, key_bytes)
                    if rc != SQLITE_OK:
                        if verbose: print(f"      [{fmt_name}/{profile_name}] sqlite3_key rc={rc}")
                        continue
                elif fmt == "key_pragma_hex":
                    rc, err = sqlite.exec_(db, f"PRAGMA key = \"x'{key_hex}'\"")
                    if rc != SQLITE_OK:
                        if verbose: print(f"      [{fmt_name}/{profile_name}] PRAGMA key err: {err}")
                        continue
                elif fmt == "key_pragma_text":
                    # Use the bytes as a passphrase, escape quotes
                    text = key_hex.replace("'", "''")
                    rc, err = sqlite.exec_(db, f"PRAGMA key = '{text}'")
                    if rc != SQLITE_OK:
                        continue

                # Apply profile pragmas
                profile_ok = True
                for pk, pv in pragmas:
                    rc, err = sqlite.exec_(db, f"PRAGMA {pk} = {pv}")
                    if rc != SQLITE_OK:
                        if verbose: print(f"      [{fmt_name}/{profile_name}] PRAGMA {pk} err: {err}")
                        profile_ok = False
                        break
                if not profile_ok:
                    continue

                # Probe: count rows in sqlite_master
                count = sqlite.query_one_int(db, "SELECT count(*) FROM sqlite_master")
                if count is None:
                    if verbose:
                        msg = sqlite.errmsg(db)
                        print(f"      [{fmt_name}/{profile_name}] probe failed: {msg}")
                    continue
                # Success!
                return (profile_name, fmt_name, count)
            except Exception as e:
                if verbose:
                    print(f"      [{fmt_name}/{profile_name}] exception: {e}")
                continue
            finally:
                if db:
                    sqlite.close(db)
    return None


def find_dbs(data_root: Path) -> list[Path]:
    if not data_root.exists():
        return []
    pats = [
        # 已知的会话/群/联系人库
        "MessageSDK/2/*/conversation-*.db",
        "MessageSDK/2/*/group-*.db",
        "MessageSDK/2/*/profile_relation-*.db",
        # ★ 真正的消息内容(channelType0/1 是淘宝/天猫等不同渠道)
        "MessageSDK/2/*/channelType*/message-*.db",
        # ★ 阿里旺旺老 SDK(libaim)— 历史消息可能在这
        "MessageSDK/libaim/*/database/*.sqlite",
        "MessageSDK/libaim/*/database/*.db",
        # 全局
        "Global.db",
        # 账号配置
        "appdata/*/User.db",
        "appdata/*/orange/orange.db",
        "appdata/*/dynamicX_cards/*.db",
        # 兜底:所有 .db 都试一下
        "**/*.db",
        "**/*.sqlite",
    ]
    out: list[Path] = []
    seen: set[str] = set()
    for p in pats:
        for f in data_root.glob(p):
            key = str(f).lower()
            if key in seen:
                continue
            seen.add(key)
            out.append(f)
    # 排除 -wal / -shm 副文件
    return [p for p in out if not p.name.endswith(("-wal", "-shm"))]


def db_basename(p) -> str:
    return Path(str(p)).name.lower()


def db_path_normalize(p) -> str:
    return str(Path(str(p))).lower()


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--secrets", type=Path, default=DEFAULT_SECRETS)
    ap.add_argument("--data-root", type=Path, default=DEFAULT_QN_DATA)
    ap.add_argument("--out", type=Path, default=DEFAULT_MATCHES)
    ap.add_argument("--sqlite-dll", type=Path, default=DEFAULT_SQLITE_DLL)
    ap.add_argument("--keylen", type=int)
    ap.add_argument("--verbose", action="store_true")
    ap.add_argument("--list-roots", action="store_true", help="list scanned install roots and exit")
    args = ap.parse_args()

    if args.list_roots:
        print("Searching for Qianniu sqlite3.dll in:")
        sc = _resolve_shortcut()
        if sc: print(f"  [shortcut→] {sc}")
        for r in QN_INSTALL_ROOTS:
            mark = "✓" if r.exists() else "✗"
            print(f"  [{mark}] {r}")
            if r.exists():
                for sub in sorted(r.glob("*")):
                    if sub.is_dir():
                        has = (sub / "sqlite3.dll").exists()
                        print(f"        {sub.name}/  {'sqlite3.dll ✓' if has else ''}")
        if args.sqlite_dll:
            print(f"\nResolved: {args.sqlite_dll}  (exists={args.sqlite_dll.exists()})")
        else:
            print("\nResolved: <NONE — discovery failed>")
        return 0

    if args.sqlite_dll is None:
        print("[-] could not auto-discover Qianniu's sqlite3.dll", file=sys.stderr)
        print("[-] try:  python try_keys_ctypes.py --list-roots", file=sys.stderr)
        print("[-] or pass:  --sqlite-dll <path-to-sqlite3.dll>", file=sys.stderr)
        return 2
    if not args.sqlite_dll.exists():
        print(f"[-] sqlite3.dll not found at: {args.sqlite_dll}", file=sys.stderr)
        print(f"[-] run with --list-roots to see what's available", file=sys.stderr)
        return 2

    print(f"[+] using sqlite3.dll: {args.sqlite_dll}")
    print(f"    (size={args.sqlite_dll.stat().st_size:,} bytes)")
    sqlite = SQLite(args.sqlite_dll)
    print(f"[+] sqlite3.dll loaded successfully (DLL is the SQLCipher build shipped with Qianniu)")

    secrets = load_secrets(args.secrets)
    if not secrets:
        print(f"[-] no secrets in {args.secrets}", file=sys.stderr); return 2
    print(f"[+] loaded {len(secrets)} key events from {args.secrets}")
    if args.keylen:
        before = len(secrets)
        secrets = [s for s in secrets if s["keyLen"] == args.keylen]
        print(f"[+] filtered to keyLen={args.keylen}: {len(secrets)}/{before}")

    # Group keys
    by_db = defaultdict(list)
    by_keylen = defaultdict(list)
    by_basename = defaultdict(list)
    for s in secrets:
        by_db[db_path_normalize(s["db"])].append((s["keyLen"], s["hex"]))
        by_keylen[s["keyLen"]].append(s["hex"])
        by_basename[db_basename(s["db"])].append((s["keyLen"], s["hex"]))

    print(f"[+] keyLen distribution: {dict((k, len(v)) for k, v in by_keylen.items())}")

    dbs = find_dbs(args.data_root)
    print(f"[+] found {len(dbs)} db files under {args.data_root}\n")

    matches = []
    for db in dbs:
        norm = db_path_normalize(str(db))
        bn = db_basename(str(db))
        # Build candidates: prefer exact path → basename → all 16-byte → all 32-byte
        candidates = []
        seen = set()
        def push(klen, hx, src):
            t = (klen, hx)
            if t in seen: return
            seen.add(t)
            candidates.append((klen, hx, src))

        for klen, hx in by_db.get(norm, []):
            push(klen, hx, "exact-path")
        for klen, hx in by_basename.get(bn, []):
            push(klen, hx, "basename")
        # Prefer larger keyLen first
        for klen in (32, 16, 8, 4):
            for hx in by_keylen.get(klen, []):
                push(klen, hx, f"all-len{klen}")

        if not candidates:
            print(f"[skip] {db.name}: no candidates")
            continue

        copied = safe_copy_db(db)
        ok = False
        try:
            for klen, hx, src in candidates:
                if args.verbose:
                    print(f"  trying {db.name}  keyLen={klen}  src={src}  hex={hx[:8]}...")
                result = try_unlock(sqlite, copied, hx, verbose=args.verbose)
                if result:
                    profile, fmt, schema_count = result
                    short = hx[:8] + "..."
                    print(f"[OK]   {db.name}  keyLen={klen}  format={fmt}  profile={profile}  schemaObjs={schema_count}  src={src}  hex={short}")
                    matches.append({
                        "db": str(db),
                        "keyLen": klen,
                        "hex": hx,
                        "profile": profile,
                        "key_format": fmt,
                        "schema_objects": schema_count,
                        "key_source": src,
                    })
                    ok = True
                    break
            if not ok:
                print(f"[FAIL] {db.name}: tried {len(candidates)} key(s) × {len(PROFILES)} profile(s) × 3 format(s)")
        finally:
            try: shutil.rmtree(copied.parent, ignore_errors=True)
            except Exception: pass

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(matches, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"\n[done] {len(matches)} db(s) decrypted")
    print(f"[done] matches → {args.out}")
    if matches:
        from collections import Counter
        c = Counter((m["profile"], m["key_format"], m["keyLen"]) for m in matches)
        print("\nWinner combos:")
        for (p, f, k), n in c.most_common():
            print(f"  profile={p:>20s}  format={f:<14s}  keyLen={k:<3d}  ×{n}")
    return 0 if matches else 3


if __name__ == "__main__":
    sys.exit(main() or 0)
