"""
Hunt for a known message text across all Qianniu local storage to locate
where chat messages are actually persisted (or prove they aren't).

Strategy: brute-force grep for an exact byte sequence (the test text you just
typed in the chat) in EVERY file under %LOCALAPPDATA%\\QianniuTemp\\, plus a
few other plausible roots. Match against utf-8, utf-16le, and gzip-decompressed
contents.

Usage:
    # 1. send a unique message in Qianniu first, e.g. "leveldb-hunt-XYZ-9527"
    # 2. then run:
    python tools/hunt_qianniu_storage.py --needle "leveldb-hunt-XYZ-9527"
    # 3. add more roots if needed:
    python tools/hunt_qianniu_storage.py --needle "..." --extra "C:/another/dir"

If the needle is found ANYWHERE → that file is our inbound source.
If never found → Qianniu doesn't persist locally at all (or encrypts).
"""

from __future__ import annotations

import argparse
import gzip
import os
import sys
import zlib
from pathlib import Path

ROOTS_DEFAULT = [
    Path(os.environ["LOCALAPPDATA"]) / "QianniuTemp",
    Path(os.environ["APPDATA"]) / "TaobaoProtect",
    Path(os.environ["APPDATA"]) / "Taobao",
    Path(os.environ.get("APPDATA", "")) / "AliWorkbench",
    Path(os.environ.get("LOCALAPPDATA", "")) / "AliWorkbench",
    Path(os.environ.get("LOCALAPPDATA", "")) / "Taobao",
]

MAX_FILE_BYTES = 50 * 1024 * 1024  # skip files > 50MB to keep it fast
DECOMPRESS_TRY_OFFSETS = [0, 1, 2, 4, 8, 12]  # IndexedDB SerializedScriptValue often skips a small header


def encode_needles(text: str) -> list[tuple[str, bytes]]:
    """Return [(label, bytes)] for all encodings the needle might appear as."""
    out = []
    out.append(("utf8", text.encode("utf-8")))
    out.append(("utf16le", text.encode("utf-16-le")))
    out.append(("ascii_lower", text.lower().encode("utf-8")))
    return out


def try_decompress(blob: bytes) -> list[tuple[str, bytes]]:
    """Try gzip/zlib at small offsets; return successful (label, decompressed)."""
    out = []
    for off in DECOMPRESS_TRY_OFFSETS:
        if len(blob) <= off + 8:
            continue
        chunk = blob[off:]
        # gzip magic 1f 8b
        if chunk[:2] == b"\x1f\x8b":
            try:
                d = gzip.decompress(chunk)
                out.append((f"gzip@+{off}", d))
            except Exception:
                pass
        # zlib magic 78 9c / 78 da / 78 01
        if chunk[:1] == b"\x78":
            try:
                d = zlib.decompress(chunk)
                if len(d) > 16:
                    out.append((f"zlib@+{off}", d))
            except Exception:
                pass
    return out


def search_file(path: Path, needles: list[tuple[str, bytes]]) -> list[tuple[str, str, int]]:
    """Return [(needle_label, encoding/decompression_label, offset)] for all hits."""
    try:
        size = path.stat().st_size
        if size == 0 or size > MAX_FILE_BYTES:
            return []
        data = path.read_bytes()
    except (OSError, PermissionError):
        return []

    hits: list[tuple[str, str, int]] = []
    for label, needle in needles:
        idx = data.find(needle)
        if idx >= 0:
            hits.append((label, "raw", idx))

    # try decompression on the FILE level only when no raw hits (cheap heuristic)
    if not hits:
        for label_d, decomp in try_decompress(data):
            for label, needle in needles:
                idx = decomp.find(needle)
                if idx >= 0:
                    hits.append((label, label_d, idx))

    return hits


def hunt(roots: list[Path], needle: str) -> None:
    needles = encode_needles(needle)
    print(f"[+] hunting needle = {needle!r}")
    print(f"[+] encodings: {[label for label, _ in needles]}")
    print(f"[+] roots:")
    for r in roots:
        print(f"      {r}  exists={r.is_dir()}")

    n_files = 0
    n_hits = 0
    for root in roots:
        if not root.is_dir():
            continue
        for f in root.rglob("*"):
            if not f.is_file():
                continue
            n_files += 1
            hits = search_file(f, needles)
            if hits:
                n_hits += 1
                rel = f.relative_to(root)
                print(f"\n  ★ HIT  {root.name}/{rel}")
                print(f"      size={f.stat().st_size}")
                for nl, dl, off in hits[:5]:
                    print(f"      needle={nl}  via={dl}  offset=0x{off:x}")
                # print ~120B context around first hit
                try:
                    data = f.read_bytes()
                    if hits[0][1] == "raw":
                        off = hits[0][2]
                        ctx = data[max(0, off - 60):off + 200]
                        ascii_ctx = bytes(b if 0x20 <= b < 0x7f else 0x2e for b in ctx).decode("latin-1")
                        print(f"      ctx: {ascii_ctx}")
                except Exception:
                    pass

    print(f"\n[+] scanned {n_files} files, {n_hits} hits")
    if n_hits == 0:
        print(f"\n[!] needle NOT found anywhere — possible reasons:")
        print(f"    1. Qianniu doesn't persist plaintext messages locally on 9.97")
        print(f"    2. Encrypted at rest (rare on Chromium IndexedDB)")
        print(f"    3. Different storage path (not under QianniuTemp)")
        print(f"    4. Storage flushed; try re-running --search shortly after sending")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--needle", required=True, help="exact text you just typed in Qianniu chat")
    ap.add_argument("--extra", action="append", default=[], help="extra root path to search (can repeat)")
    args = ap.parse_args()

    roots = [r for r in ROOTS_DEFAULT if r and str(r) != "."]
    for e in args.extra:
        roots.append(Path(e))

    hunt(roots, args.needle)


if __name__ == "__main__":
    main()
