"""
读 .secrets/sqlcipher_key.txt,自动尝试解开千牛消息库
========================================================

secrets 文件格式(每行一组):
  <db_path>\t<keyLen>\t<hex>

逻辑:
  1. 读 secrets 文件,按 db_path 分组(同一个 db 可能被记录多次,key 也可能略有差异)
  2. 对每个 db_path,把所有可能的 key 都试一遍
  3. 每个 key × 多个 SQLCipher profile (v1/v2/v3/v4 + 不同 page_size/kdf_iter)
  4. 第一个能成功 SELECT 的组合就是对的,记录下来
  5. 输出一份匹配清单 → 后续 read_qn_db.py 可以直接引用

用法:
    python try_keys.py
        默认 secrets 路径 + 默认数据库目录扫描

    python try_keys.py --secrets <path> --data-root <path>
    python try_keys.py --keylen 16     # 只试 16 字节的 key
    python try_keys.py --verbose

输出文件:
    .secrets/key_matches.json  — 哪个 db 用哪个 key + 哪个 profile

依赖:
    pip install sqlcipher3-binary
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import tempfile
from collections import defaultdict
from pathlib import Path

try:
    import sqlcipher3
except ImportError:
    print("ERROR: pip install sqlcipher3-binary", file=sys.stderr); sys.exit(2)


REPO = Path(r"c:\Users\li\Desktop\curosr\qianiu")
DEFAULT_SECRETS = REPO / ".secrets" / "sqlcipher_key.txt"
DEFAULT_MATCHES = REPO / ".secrets" / "key_matches.json"
DEFAULT_QN_DATA = Path(os.environ.get("APPDATA", "")) / "aliwangwangData"


# 完整 profile 矩阵 — 千牛实际用什么不知道,全试
PROFILES = [
    # SQLCipher 4 默认
    ("v4-default", [("cipher_compatibility", "4")]),
    # SQLCipher 3 默认
    ("v3-default", [("cipher_compatibility", "3")]),
    # SQLCipher 3 显式 — kdf_iter 64000, HMAC SHA1, 1024 page
    ("v3-explicit", [
        ("cipher_page_size", "1024"),
        ("kdf_iter", "64000"),
        ("cipher_hmac_algorithm", "HMAC_SHA1"),
        ("cipher_kdf_algorithm", "PBKDF2_HMAC_SHA1"),
    ]),
    # SQLCipher 2 风格
    ("v2-explicit", [
        ("cipher_page_size", "1024"),
        ("kdf_iter", "4000"),
        ("cipher_use_hmac", "OFF"),
    ]),
    # SQLCipher 1 风格
    ("v1-explicit", [
        ("cipher_page_size", "1024"),
        ("kdf_iter", "4000"),
        ("cipher_use_hmac", "OFF"),
        ("cipher_default_kdf_iter", "4000"),
    ]),
    # 阿里魔改可能用更小 kdf_iter 提速
    ("custom-fast-kdf", [
        ("cipher_compatibility", "3"),
        ("kdf_iter", "1"),
    ]),
    ("custom-1k-kdf", [
        ("cipher_compatibility", "3"),
        ("kdf_iter", "1000"),
    ]),
    # 4096 page size
    ("v4-page4k", [
        ("cipher_compatibility", "4"),
        ("cipher_page_size", "4096"),
    ]),
    ("v3-page4k", [
        ("cipher_compatibility", "3"),
        ("cipher_page_size", "4096"),
    ]),
    # 阿里 mmkv 风格?
    ("aes128-no-hmac", [
        ("cipher_page_size", "1024"),
        ("kdf_iter", "1"),
        ("cipher_use_hmac", "OFF"),
    ]),
]


def load_secrets(path: Path) -> list[dict]:
    """Read secrets file. Each entry: {db: str, keyLen: int, hex: str}."""
    if not path.exists():
        return []
    out = []
    for raw in path.read_text(encoding="utf-8", errors="ignore").splitlines():
        raw = raw.strip()
        if not raw or raw.startswith("#"):
            continue
        parts = raw.split("\t")
        if len(parts) < 3:
            # try other separators
            parts = raw.split()
        if len(parts) < 3:
            continue
        try:
            entry = {
                "db": parts[0],
                "keyLen": int(parts[1]),
                "hex": parts[2].lower().strip(),
            }
        except ValueError:
            continue
        out.append(entry)
    return out


def db_path_normalize(p: str) -> str:
    return str(Path(p)).lower()


def db_basename(p: str) -> str:
    return Path(p).name.lower()


def safe_copy_db(src: Path) -> Path:
    """Copy db + wal + shm to temp dir for non-blocking read."""
    tmp = Path(tempfile.mkdtemp(prefix="qn_try_"))
    dst = tmp / src.name
    shutil.copy2(src, dst)
    for suf in ("-wal", "-shm"):
        s = src.with_name(src.name + suf)
        if s.exists():
            try: shutil.copy2(s, tmp / s.name)
            except Exception: pass
    return dst


def try_key_against_db(db_path: Path, key_hex: str, key_len: int, profiles=PROFILES, verbose=False):
    """Try every profile. Return (profile_label, ok) on first success."""
    # Build the PRAGMA key value
    if all(c in "0123456789abcdef" for c in key_hex) and key_hex:
        pragma_key = f"x'{key_hex}'"
    else:
        pragma_key = repr(key_hex)

    for label, pragmas in profiles:
        try:
            conn = sqlcipher3.connect(str(db_path))
            cur = conn.cursor()
            cur.execute(f"PRAGMA key = {pragma_key}")
            for pk, pv in pragmas:
                cur.execute(f"PRAGMA {pk} = {pv}")
            cur.execute("SELECT count(*) FROM sqlite_master")
            count = cur.fetchone()[0]
            conn.close()
            return (label, True, count)
        except Exception as e:
            if verbose:
                print(f"    [profile {label}] {type(e).__name__}: {e}")
            try: conn.close()
            except Exception: pass
            continue
    return (None, False, 0)


def find_dbs(data_root: Path) -> list[Path]:
    if not data_root.exists():
        return []
    pats = [
        "MessageSDK/*/*/conversation-*.db",
        "MessageSDK/*/*/group-*.db",
        "MessageSDK/*/*/profile_relation-*.db",
        "Global.db",
        "appdata/*/User.db",
        "appdata/*/orange/orange.db",
    ]
    out = []
    for p in pats:
        out.extend(sorted(data_root.glob(p)))
    # exclude wal/shm side-files
    return [p for p in out if not p.name.endswith(("-wal", "-shm"))]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--secrets", type=Path, default=DEFAULT_SECRETS)
    ap.add_argument("--data-root", type=Path, default=DEFAULT_QN_DATA)
    ap.add_argument("--out", type=Path, default=DEFAULT_MATCHES)
    ap.add_argument("--keylen", type=int, help="filter to only this keyLen")
    ap.add_argument("--copy-first", action="store_true", default=True, help="copy db+wal to temp before reading (default ON for safety)")
    ap.add_argument("--verbose", action="store_true")
    args = ap.parse_args()

    secrets = load_secrets(args.secrets)
    if not secrets:
        print(f"[-] no secrets in {args.secrets}", file=sys.stderr); return 2
    print(f"[+] loaded {len(secrets)} key events from {args.secrets}")

    if args.keylen:
        before = len(secrets)
        secrets = [s for s in secrets if s["keyLen"] == args.keylen]
        print(f"[+] filtered to keyLen={args.keylen}: {len(secrets)}/{before}")

    # Group keys by db_path (basename match) and by keyLen
    by_db = defaultdict(list)       # db_path -> [(keyLen, hex)]
    by_keylen = defaultdict(list)   # keyLen   -> [hex]
    by_basename = defaultdict(list) # basename -> [(keyLen, hex)]
    for s in secrets:
        by_db[db_path_normalize(s["db"])].append((s["keyLen"], s["hex"]))
        by_keylen[s["keyLen"]].append(s["hex"])
        by_basename[db_basename(s["db"])].append((s["keyLen"], s["hex"]))

    print(f"[+] unique db paths in secrets: {len(by_db)}")
    print(f"[+] keyLen distribution: {dict((k, len(v)) for k, v in by_keylen.items())}")

    # Enumerate actual DB files
    dbs = find_dbs(args.data_root)
    print(f"[+] found {len(dbs)} db files under {args.data_root}")

    matches = []
    for db in dbs:
        norm = db_path_normalize(str(db))
        bn = db_basename(str(db))

        # Build candidate keys: prefer exact path match → basename match → all keys with keyLen >= 16
        candidates = []
        seen = set()
        def push(klen, hx, source):
            tup = (klen, hx)
            if tup in seen: return
            seen.add(tup)
            candidates.append((klen, hx, source))

        for klen, hx in by_db.get(norm, []):
            push(klen, hx, "exact-path")
        for klen, hx in by_basename.get(bn, []):
            push(klen, hx, "basename")
        # Fallback: try all keys with len >= 16 (likely real raw keys)
        for klen in (16, 32):
            for hx in by_keylen.get(klen, []):
                push(klen, hx, f"all-len{klen}")

        if not candidates:
            print(f"[skip] {db.name}: no candidate keys")
            continue

        # Copy db to safe location
        copied = safe_copy_db(db) if args.copy_first else db

        ok = False
        for klen, hx, src in candidates:
            label, success, n_objs = try_key_against_db(copied, hx, klen, verbose=args.verbose)
            if success:
                short_hex = hx[:8] + "..." if len(hx) > 12 else hx
                print(f"[OK]   {db.name}  keyLen={klen}  profile={label}  objs={n_objs}  src={src}  hex={short_hex}")
                matches.append({
                    "db": str(db),
                    "keyLen": klen,
                    "hex": hx,
                    "profile": label,
                    "schema_objects": n_objs,
                    "key_source": src,
                })
                ok = True
                break
        if not ok:
            print(f"[FAIL] {db.name}: tried {len(candidates)} candidate(s), no profile matched")

        # Clean up tmp
        if args.copy_first:
            try: shutil.rmtree(copied.parent, ignore_errors=True)
            except Exception: pass

    # Save matches
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(matches, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"\n[done] {len(matches)} db(s) successfully decrypted")
    print(f"[done] matches saved → {args.out}")
    if matches:
        # Print summary of which profile + keyLen worked
        from collections import Counter
        c = Counter((m["profile"], m["keyLen"]) for m in matches)
        print("\nProfile/keyLen winners:")
        for (prof, klen), cnt in c.most_common():
            print(f"  {prof:>20s}  keyLen={klen}  ×{cnt}")
    return 0 if matches else 3


if __name__ == "__main__":
    sys.exit(main() or 0)
