"""
aim.dll / MessageSDK*.dll 静态分析
==================================

不需要 IDA。提取:
  - 所有导出函数(名字 + RVA)
  - 所有导入函数(看依赖了什么 — 重点是 sqlite3, ssl, ws2_32, schannel, libcef)
  - PE 段信息
  - C++ RTTI 类名(UNDNAME 解析后,识别 IM 类层次,如 AIMMessage, IMessageListener)
  - 字符串中的可疑标志:消息字段名、协议常量、URL 端点
  - 可能是消息处理函数的 RVA(基于交叉引用启发式)

输出三份文件到 ./out/:
  <dll>_exports.txt
  <dll>_imports.txt
  <dll>_strings.txt   (过滤后的关键字符串)
  <dll>_rtti.txt      (C++ 类名)
  <dll>_summary.json  (机器可读摘要)

用法:
    pip install pefile
    python analyze_aim.py
    python analyze_aim.py --dlls "aim.dll,MessageSDKBiz.dll"
    python analyze_aim.py --root "D:/软件安装/千牛/9.91.00N"

依赖: pefile (capstone 可选,只在 --disasm 时需要)
"""

from __future__ import annotations

import argparse
import json
import re
import struct
import subprocess
import sys
from collections import defaultdict
from pathlib import Path

try:
    import pefile
except ImportError:
    print("ERROR: pip install pefile", file=sys.stderr); sys.exit(2)


DEFAULT_ROOT = Path(r"D:\软件安装\千牛\9.91.00N")
DEFAULT_DLLS = [
    "aim.dll",
    "MessageSDKBiz.dll",
    "MessageSDKModel.dll",
    "libaccs.dll",
    "Mtop4Win.dll",
    "syncsdkbiz.dll",
    "qnbiz.dll",
    "AppBiz.dll",
]

OUT = Path(__file__).parent / "out"

# Strings of interest in IM/network code
INTERESTING_PATTERNS = [
    r"sqlite3?_(open|key|exec|prepare|step|column)",
    r"PRAGMA\s+(key|cipher|kdf)",
    r"\b(send|recv|push|on)Message\b",
    r"\b(im|aim|message|conversation|chat)\.[a-z][a-zA-Z]+",
    r"https?://[a-z0-9.-]+\.(taobao|tmall|alibaba|aliyun|alipay|alicdn)\.[a-z]+(/[^\s\"']*)?",
    r"[a-z]+\.taobao\.com",
    r"mtop\.[a-z.]+",
    r"\baccs\b",
    r"WebSocket|wss?://",
    r"protobuf|pb_(encode|decode)",
    r"ssl|TLS|schannel",
    r"AES|HMAC|SHA-?(1|256)|PBKDF2",
    # Likely Java/Cpp method-like tokens
    r"^[A-Z][a-zA-Z0-9]+::[a-zA-Z0-9_]+",
    # JSON-ish protocol fields
    r'"(msgId|messageId|conversationId|senderId|fromId|toId|content|bizType|cid|mid|sentTime|createTime)"',
]


def extract_strings(data: bytes, min_len: int = 6, encoding: str = "ascii") -> list[bytes]:
    """Extract printable strings from binary."""
    if encoding == "ascii":
        # Printable ASCII bytes 0x20..0x7E
        pattern = re.compile(rb"[\x20-\x7e]{%d,}" % min_len)
        return pattern.findall(data)
    elif encoding == "utf16":
        # Pairs of (printable, 0x00)
        out = []
        i = 0
        n = len(data)
        while i < n - 1:
            start = i
            cnt = 0
            while i < n - 1 and 0x20 <= data[i] <= 0x7e and data[i+1] == 0:
                cnt += 1
                i += 2
            if cnt >= min_len:
                out.append(bytes(data[start:i:2]))
            else:
                i += 1
        return out
    return []


def demangle_msvc(names: list[str]) -> dict[str, str]:
    """Use undname.exe (from Visual Studio) if available; else best-effort."""
    out = {}
    # Try undname.exe
    try:
        r = subprocess.run(["undname"] + names, capture_output=True, text=True, timeout=15)
        if r.returncode == 0:
            # undname output is interleaved; not robust for batch — fallback to per-name
            raise RuntimeError("undname batch not parsed; falling back per-name")
    except Exception:
        pass
    # Per-name fallback (slow); skip if undname missing
    for nm in names:
        if "undname_failed" in out: break
        try:
            r = subprocess.run(["undname", nm], capture_output=True, text=True, timeout=2)
            m = re.search(r"is\s*:-\s*\"(.+?)\"", r.stdout)
            if m: out[nm] = m.group(1)
        except FileNotFoundError:
            out["undname_failed"] = "undname.exe not in PATH (install VS Build Tools or skip)"
            break
        except Exception:
            pass
    return out


def find_rtti_class_names(pe: pefile.PE) -> list[str]:
    """C++ RTTI type descriptors store names like '.?AVClassName@@'.
    For MSVC, these appear in .data/.rdata as ASCII strings starting with '.?A'.
    """
    names = set()
    for sec in pe.sections:
        try:
            data = sec.get_data()
        except Exception:
            continue
        for m in re.finditer(rb"\.\?A[VU][^\x00]{1,200}@@", data):
            try:
                names.add(m.group(0).decode("ascii", "ignore"))
            except Exception: pass
    return sorted(names)


def analyze(dll_path: Path) -> dict:
    OUT.mkdir(exist_ok=True)
    base = dll_path.stem
    print(f"\n=== {dll_path.name} ===")

    pe = pefile.PE(str(dll_path), fast_load=False)
    image_base = pe.OPTIONAL_HEADER.ImageBase

    # ---- Exports
    exports = []
    if hasattr(pe, "DIRECTORY_ENTRY_EXPORT"):
        for sym in pe.DIRECTORY_ENTRY_EXPORT.symbols:
            name = sym.name.decode("ascii", "ignore") if sym.name else f"ord_{sym.ordinal}"
            exports.append({"rva": sym.address, "name": name, "ord": sym.ordinal})
    exports.sort(key=lambda x: x["rva"])
    (OUT / f"{base}_exports.txt").write_text(
        "\n".join(f"{e['rva']:08x}  ord={e['ord']:>5}  {e['name']}" for e in exports),
        encoding="utf-8")
    print(f"  exports: {len(exports)} → {base}_exports.txt")

    # ---- Imports
    imports_by_dll = defaultdict(list)
    if hasattr(pe, "DIRECTORY_ENTRY_IMPORT"):
        for ent in pe.DIRECTORY_ENTRY_IMPORT:
            dll_nm = ent.dll.decode("ascii", "ignore").lower()
            for imp in ent.imports:
                nm = imp.name.decode("ascii","ignore") if imp.name else f"ord_{imp.ordinal}"
                imports_by_dll[dll_nm].append(nm)
    lines = []
    interesting_imports = {}
    for d in sorted(imports_by_dll):
        funcs = imports_by_dll[d]
        lines.append(f"\n[{d}]  ({len(funcs)} imports)")
        for f in sorted(funcs):
            lines.append(f"  {f}")
        # Flag interesting deps
        if any(k in d for k in ("sqlite", "ssl", "schannel", "ws2_32", "winhttp", "wininet", "crypt32", "libcef", "libcurl")):
            interesting_imports[d] = funcs
    (OUT / f"{base}_imports.txt").write_text("\n".join(lines), encoding="utf-8")
    print(f"  imports: {sum(len(v) for v in imports_by_dll.values())} from {len(imports_by_dll)} DLLs → {base}_imports.txt")
    if interesting_imports:
        print(f"  ⚠  notable deps: {list(interesting_imports.keys())}")

    # ---- Strings
    raw = dll_path.read_bytes()
    a_strs = extract_strings(raw, min_len=6, encoding="ascii")
    w_strs = extract_strings(raw, min_len=6, encoding="utf16")
    all_strs = [s.decode("ascii","ignore") for s in a_strs] + [s.decode("ascii","ignore") for s in w_strs]
    pats = [re.compile(p, re.IGNORECASE) for p in INTERESTING_PATTERNS]
    flagged = []
    seen = set()
    for s in all_strs:
        if s in seen: continue
        seen.add(s)
        for p in pats:
            if p.search(s):
                flagged.append(s)
                break
    flagged.sort()
    (OUT / f"{base}_strings.txt").write_text("\n".join(flagged), encoding="utf-8")
    print(f"  strings: {len(all_strs)} total, {len(flagged)} interesting → {base}_strings.txt")

    # Top URLs/MTOP API names
    mtop_apis = sorted({s for s in flagged if s.startswith("mtop.")})
    urls = sorted({s for s in flagged if s.startswith("http")})

    # ---- RTTI class names
    rtti = find_rtti_class_names(pe)
    (OUT / f"{base}_rtti.txt").write_text("\n".join(rtti), encoding="utf-8")
    print(f"  RTTI classes: {len(rtti)} → {base}_rtti.txt")
    msg_classes = [c for c in rtti if re.search(r"Message|IM|AIM|Conv|Chat|Push", c, re.IGNORECASE)]
    if msg_classes:
        print(f"  ⚠  IM-related classes ({len(msg_classes)}):")
        for c in msg_classes[:30]:
            print(f"     {c}")
        if len(msg_classes) > 30:
            print(f"     ... (+{len(msg_classes)-30})")

    # ---- Heuristic: message/send candidates from exports
    candidates = [e for e in exports if re.search(r"(?i)msg|message|send|recv|push|notify|chat|conv|key|cipher|encrypt|decrypt|sign|login|auth", e["name"])]
    print(f"  candidate IM exports: {len(candidates)}")
    for c in candidates[:25]:
        print(f"     RVA=0x{c['rva']:08x}  {c['name']}")

    summary = {
        "file": str(dll_path),
        "base": image_base,
        "exports_count": len(exports),
        "imports_dlls": list(imports_by_dll.keys()),
        "interesting_imports": list(interesting_imports.keys()),
        "rtti_total": len(rtti),
        "im_classes": msg_classes[:200],
        "im_export_candidates": [{"rva": c["rva"], "name": c["name"]} for c in candidates[:200]],
        "mtop_apis": mtop_apis[:200],
        "urls": urls[:200],
    }
    (OUT / f"{base}_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    return summary


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--root", type=Path, default=DEFAULT_ROOT)
    ap.add_argument("--dlls", default=",".join(DEFAULT_DLLS), help="comma-separated DLL filenames")
    args = ap.parse_args()

    if not args.root.exists():
        print(f"[-] root not found: {args.root}", file=sys.stderr); return 2
    targets = []
    for nm in args.dlls.split(","):
        p = args.root / nm.strip()
        if not p.exists():
            print(f"  [skip] {p} not found")
            continue
        targets.append(p)

    overall = {}
    for p in targets:
        try:
            overall[p.name] = analyze(p)
        except Exception as e:
            print(f"  [err] {p.name}: {e}")
    (OUT / "_index.json").write_text(json.dumps(overall, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"\n[done] outputs in {OUT}")
    print("\n--- next steps ---")
    print(" 1. open out/aim.dll_strings.txt and look for 'mtop.*', URL endpoints, table names")
    print(" 2. open out/aim.dll_rtti.txt — IM-related classes hint at the class hierarchy")
    print(" 3. in IDA/Ghidra: load aim.dll, jump to RVAs in im_export_candidates, look at xrefs")
    print(" 4. cross-reference with Frida runtime hook output for live argument types")


if __name__ == "__main__":
    sys.exit(main() or 0)
