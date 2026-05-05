"""
Inspect Qianniu CEF IndexedDB (Chromium LevelDB) to discover whether chat
messages are persisted locally on 9.97.

Storage layout:
    %LOCALAPPDATA%\\QianniuTemp\\<account_id>\\IndexedDB\\
        https_qn.taobao.com_0.indexeddb.leveldb\\
        https_myseller.taobao.com_0.indexeddb.leveldb\\
        ...

Each folder is a Chromium LevelDB store. Keys are IndexedDB binary-encoded
(database_id : object_store_id : row_key). Values are V8 SerializedScriptValue
(JS objects serialized for IDB persistence).

This script:
  1. Enumerates all account folders, picks the one most-recently modified
  2. Tries to open each LevelDB read-only (千牛 holds write lock — verify shared
     read works on Windows; if not, mirror the dir to a temp copy and read that)
  3. Dumps the first 50 keys + value preview
  4. Searches all values for buyer/message-shaped strings ("@cntaobao",
     "sender_nick", "content")
  5. Reports findings

Usage:
    pip install plyvel-win32  (or  pip install plyvel  on Linux)
    python tools/inspect_qianniu_leveldb.py
    python tools/inspect_qianniu_leveldb.py --account 32222386139233
    python tools/inspect_qianniu_leveldb.py --copy-first  (clone files first)
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import sys
import tempfile
from pathlib import Path

QIANNIU_TEMP = Path(os.environ["LOCALAPPDATA"]) / "QianniuTemp"
INTERESTING_DOMAINS = ["qn.taobao.com", "myseller.taobao.com", "market.m.taobao.com"]

ANCHORS = [
    b"@cntaobao",
    b"sender_nick",
    b"receiver_nick",
    b"accs-impaas",
    b"messageContent",
    b"msgContent",
    b"content",
    b"sendTime",
]


def find_active_accounts() -> list[Path]:
    """List account folders sorted by most-recent IndexedDB write."""
    if not QIANNIU_TEMP.is_dir():
        return []
    out = []
    for d in QIANNIU_TEMP.iterdir():
        if not d.is_dir() or not d.name.isdigit():
            continue
        idx = d / "IndexedDB"
        if not idx.is_dir():
            continue
        latest = 0
        for sub in idx.rglob("*"):
            try:
                m = sub.stat().st_mtime
                if m > latest:
                    latest = m
            except OSError:
                pass
        if latest > 0:
            out.append((latest, d))
    out.sort(key=lambda x: x[0], reverse=True)
    return [d for _, d in out]


def list_leveldbs(account: Path) -> list[Path]:
    idx = account / "IndexedDB"
    return sorted([p for p in idx.iterdir() if p.is_dir() and p.name.endswith(".leveldb")])


def mirror_leveldb(src: Path) -> Path:
    """Clone the LevelDB folder to a temp dir so we don't fight千牛's write lock."""
    dst = Path(tempfile.mkdtemp(prefix="qn_ldb_mirror_")) / src.name
    shutil.copytree(src, dst)
    return dst


def inspect_leveldb(path: Path, *, mirror: bool = True) -> None:
    target = mirror_leveldb(path) if mirror else path
    print(f"\n{'='*70}\n  inspecting: {target}")
    print(f"  origin:     {path}")
    print(f"  mirrored:   {mirror}")
    print('='*70)

    try:
        import plyvel  # type: ignore
    except ImportError:
        print("[!] plyvel not installed — pip install plyvel-win32  (or plyvel on linux)")
        # 即使没 plyvel,也能直接拿原始 SST 文件做字节扫描,跳过 leveldb API
        return _raw_scan(target)

    try:
        db = plyvel.DB(str(target), create_if_missing=False)
    except Exception as e:
        print(f"[!] plyvel.DB open failed: {e}")
        print("  fallback: raw byte scan on .ldb / .log files")
        return _raw_scan(target)

    n = 0
    found_anchors: dict[bytes, int] = {}
    samples: list[tuple[bytes, bytes]] = []
    try:
        for k, v in db.iterator():
            n += 1
            for a in ANCHORS:
                if a in v:
                    found_anchors[a] = found_anchors.get(a, 0) + 1
            if len(samples) < 50:
                samples.append((k, v))
            if n >= 5000:
                break
    finally:
        db.close()

    print(f"[+] iterated {n} keys")
    print(f"[+] anchor hits:")
    for a, c in sorted(found_anchors.items(), key=lambda x: -x[1]):
        print(f"      {a.decode('latin-1'):<24} {c}")

    print(f"\n[+] first {len(samples)} keys + value preview:")
    for k, v in samples[:20]:
        kp = k[:80].hex()
        vp_text = re.sub(rb"[\x00-\x1f\x7f-\xff]", b".", v[:120]).decode("latin-1")
        print(f"  k({len(k)}B)={kp[:60]}...  v({len(v)}B)={vp_text[:80]}")


def _raw_scan(path: Path) -> None:
    """Fallback: scan all *.ldb / *.log files for anchor bytes."""
    files = list(path.glob("*.ldb")) + list(path.glob("*.log"))
    print(f"[raw-scan] {len(files)} files")
    for f in files:
        data = f.read_bytes()
        hits = {a: data.count(a) for a in ANCHORS if a in data}
        print(f"  {f.name:<20} {len(data):>10} bytes  hits={hits}")
        # 找第一个 sender_nick 附近的 200 字节,看是不是结构化消息
        idx = data.find(b"sender_nick")
        if idx > 0:
            snippet = data[max(0, idx - 60):idx + 240]
            ascii_snippet = re.sub(rb"[\x00-\x1f\x7f-\xff]", b".", snippet).decode("latin-1")
            print(f"    @sender_nick context:  {ascii_snippet}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--account", help="specific account ID; default = most recently active")
    ap.add_argument("--no-mirror", action="store_true", help="don't clone files (will fail if Qianniu holds lock)")
    args = ap.parse_args()

    accounts = find_active_accounts()
    if not accounts:
        print(f"[!] no Qianniu accounts found under {QIANNIU_TEMP}")
        sys.exit(1)

    if args.account:
        target_acc = next((a for a in accounts if a.name == args.account), None)
        if not target_acc:
            print(f"[!] account {args.account} not found")
            sys.exit(1)
    else:
        target_acc = accounts[0]
        print(f"[+] picked most-recent account: {target_acc.name}")
        print(f"[+] all known accounts (most-recent first):")
        for a in accounts[:10]:
            print(f"      {a.name}")

    ldbs = list_leveldbs(target_acc)
    print(f"\n[+] {len(ldbs)} LevelDB stores in {target_acc.name}:")
    for l in ldbs:
        # 只关心可能含聊天数据的 origin
        if any(d in l.name for d in INTERESTING_DOMAINS):
            print(f"      ★ {l.name}")
        else:
            print(f"        {l.name}")

    for l in ldbs:
        if any(d in l.name for d in INTERESTING_DOMAINS):
            inspect_leveldb(l, mirror=not args.no_mirror)


if __name__ == "__main__":
    main()
