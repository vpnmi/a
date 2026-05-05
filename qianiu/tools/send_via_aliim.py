"""
Send a message to a buyer via Qianniu UI auto-trigger (aliim: URL scheme).

How it works:
- HKCU\Software\Classes\aliim is registered to D:\...\wwcmd.exe (CWWCmdService::OnAliIMSendMsg)
- ShellExecute on aliim:sendmsg?... wakes up Qianniu UI, prefills the message,
  and (with autosend=true) sends it without a button click.

Usage:
    python tools/send_via_aliim.py --to tb423108116229 --msg "hello AI"

Variants — if `aliim:sendmsg?...` does not auto-send on 9.96, try the formats
under `URL_FORMATS` below; on different Qianniu builds one of them works.
"""

import argparse
import subprocess
import sys
import time
import urllib.parse

WWCMD = r"D:\软件安装\千牛\9.96.00N\wwcmd.exe"

URL_FORMATS = [
    # Classic Aliwangwang form (most builds support autosend=true)
    "aliim:sendmsg?touid=cntaobao{to}&siteid=cntaobao&content={msg}&autosend=true",
    # Capitalized verb (some builds parse case-sensitively)
    "aliim:SendMsg?touid=cntaobao{to}&siteid=cntaobao&content={msg}&autosend=true",
    # Without cntaobao prefix (Qianniu shop-side often accepts bare nick)
    "aliim:sendmsg?touid={to}&siteid=cntaobao&content={msg}&autosend=true",
    # status=1 variant from old docs
    "aliim:sendmsg?touid=cntaobao{to}&siteid=cntaobao&content={msg}&status=1",
]


def build_url(fmt: str, to: str, msg: str) -> str:
    return fmt.format(to=urllib.parse.quote(to), msg=urllib.parse.quote(msg))


def fire(url: str, use_wwcmd: bool) -> int:
    if use_wwcmd:
        # Direct invoke wwcmd.exe — bypasses Windows shell URL routing.
        return subprocess.Popen([WWCMD, url]).pid
    # ShellExecute via os.startfile — uses HKCU\Software\Classes\aliim mapping.
    import os
    os.startfile(url)
    return 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--to", required=True, help="receiver tb-id (e.g. tb423108116229) or nick")
    ap.add_argument("--msg", required=True, help="message text")
    ap.add_argument("--variant", type=int, default=0, help=f"URL_FORMATS index 0..{len(URL_FORMATS)-1}")
    ap.add_argument("--all", action="store_true", help="try every variant in sequence (3s gap)")
    ap.add_argument("--shell", action="store_true", help="use os.startfile (registry route) instead of direct wwcmd.exe")
    args = ap.parse_args()

    targets = list(range(len(URL_FORMATS))) if args.all else [args.variant]
    for idx in targets:
        url = build_url(URL_FORMATS[idx], args.to, args.msg)
        print(f"[#{idx}] firing: {url}")
        try:
            pid = fire(url, use_wwcmd=not args.shell)
            print(f"       wwcmd pid={pid}" if pid else "       launched via shell")
        except Exception as e:
            print(f"       failed: {e}")
        if args.all and idx != targets[-1]:
            time.sleep(3)


if __name__ == "__main__":
    main()
