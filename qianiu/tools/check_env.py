"""Pre-flight check before launching qn_inbound.py / qn_sidebar.py.

Verifies:
  - Python deps importable
  - Qianniu process running (any PID)
  - libaccs.dll loaded in some PID (the candidate to attach)
  - probe_runtime.js + qn_session.py + qn_outbound.py present

Run:
    python tools/check_env.py
    python tools/check_env.py --pid-only   # only print the candidate PID, exit
"""

from __future__ import annotations

import importlib
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TOOLS = ROOT / "tools"

REQUIRED_FILES = [
    TOOLS / "probe_runtime.js",
    TOOLS / "qn_session.py",
    TOOLS / "qn_outbound.py",
    TOOLS / "qn_inbound.py",
    TOOLS / "qn_sidebar.py",
]

REQUIRED_MODULES = [
    ("frida", "frida"),
    ("psutil", "psutil"),
    ("win32gui", "pywin32"),
    ("win32process", "pywin32"),
    ("win32clipboard", "pywin32"),
    ("PIL", "pillow"),
]


def check_module(modname: str, pkg_hint: str) -> tuple[bool, str]:
    try:
        importlib.import_module(modname)
        return True, ""
    except ImportError as e:
        return False, f"pip install {pkg_hint}  (import failed: {e})"


def find_qianniu_pids() -> list[tuple[int, str]]:
    try:
        import psutil
    except ImportError:
        return []
    out = []
    for p in psutil.process_iter(["pid", "name"]):
        try:
            n = (p.info["name"] or "").lower()
            if "aliworkbench" in n or "qianniu" in n:
                out.append((p.info["pid"], p.info["name"]))
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    return out


def _has_libaccs_via_psutil(pid: int) -> tuple[bool, str]:
    """Use psutil.memory_maps() to check loaded DLLs — no frida needed."""
    try:
        import psutil
    except ImportError:
        return False, "psutil missing"
    try:
        proc = psutil.Process(pid)
        for m in proc.memory_maps():
            if m.path and m.path.lower().endswith("libaccs.dll"):
                return True, m.path
        return False, "libaccs.dll not in memory_maps"
    except (psutil.NoSuchProcess, psutil.AccessDenied) as e:
        return False, f"psutil: {type(e).__name__}"
    except Exception as e:
        return False, f"psutil error: {e}"


def _has_libaccs_via_frida(pid: int) -> tuple[bool, str]:
    try:
        import frida
    except ImportError:
        return False, "frida missing"
    try:
        ses = frida.attach(pid)
        try:
            for m in ses.enumerate_modules():
                if m.name.lower() == "libaccs.dll":
                    return True, m.path or m.name
            return False, "libaccs.dll not in enumerate_modules"
        finally:
            try: ses.detach()
            except Exception: pass
    except Exception as e:
        return False, f"frida.attach: {type(e).__name__}: {e}"


def find_pid_with_libaccs(verbose: bool = False) -> int | None:
    candidates = find_qianniu_pids()
    if verbose:
        print(f"  [scan] {len(candidates)} Qianniu-related processes:")
    for pid, name in candidates:
        ok_p, info_p = _has_libaccs_via_psutil(pid)
        if verbose:
            print(f"    pid={pid:<6} name={name:<25} psutil={'YES' if ok_p else 'no '}  ({info_p})")
        if ok_p:
            if not verbose:
                return pid
            # in verbose mode keep scanning to print all
            globals().setdefault("_winner", pid)
        else:
            ok_f, info_f = _has_libaccs_via_frida(pid)
            if verbose:
                print(f"      └ frida={'YES' if ok_f else 'no '}  ({info_f})")
            if ok_f and not verbose:
                return pid
            elif ok_f and verbose:
                globals().setdefault("_winner", pid)
    return globals().pop("_winner", None) if verbose else None


def main():
    pid_only = "--pid-only" in sys.argv
    debug = "--debug" in sys.argv or "-v" in sys.argv

    if pid_only:
        pid = find_pid_with_libaccs(verbose=False)
        if pid:
            print(pid)
            sys.exit(0)
        else:
            sys.exit(1)

    print("=" * 60)
    print(" Qianniu AI customer-service env check")
    print("=" * 60)

    fails: list[str] = []

    # files
    print("\n[1/4] required files")
    for f in REQUIRED_FILES:
        if f.is_file():
            print(f"  [OK]   {f.name}")
        else:
            print(f"  [FAIL] missing: {f}")
            fails.append(str(f))

    # modules
    print("\n[2/4] python modules")
    for modname, pkg in REQUIRED_MODULES:
        ok, hint = check_module(modname, pkg)
        if ok:
            print(f"  [OK]   {modname}")
        else:
            print(f"  [FAIL] {modname}  →  {hint}")
            fails.append(modname)

    # qianniu running
    print("\n[3/4] Qianniu process")
    qn_pids = find_qianniu_pids()
    if not qn_pids:
        print("  [FAIL] no AliWorkbench/qianniu process running — start Qianniu first")
        fails.append("qianniu running")
    else:
        for pid, name in qn_pids:
            print(f"  [OK]   pid={pid}  name={name}")

    # libaccs PID
    print("\n[4/4] PID with libaccs.dll loaded")
    if not qn_pids:
        print("  [SKIP] no Qianniu running")
        fails.append("libaccs PID")
    else:
        winner = find_pid_with_libaccs(verbose=debug)
        if winner:
            print(f"  [OK]   winner PID = {winner}  (use:  $env:QN_PID = \"{winner}\")")
        else:
            print("  [FAIL] no Qianniu PID has libaccs.dll loaded")
            if not debug:
                print("         re-run with --debug to see why each PID failed:")
                print("         python tools\\check_env.py --debug")
            fails.append("libaccs PID")

    # summary
    print("\n" + "=" * 60)
    if fails:
        print(f" [FAIL]  {len(fails)} check(s) did not pass:")
        for f in fails:
            print(f"   - {f}")
        sys.exit(1)
    else:
        print(" [OK] all checks passed — proceed with STEP 1 in RUN_AICUSTOMER.md")
        sys.exit(0)


if __name__ == "__main__":
    main()
