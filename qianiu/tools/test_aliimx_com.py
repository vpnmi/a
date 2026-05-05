"""Try invoking AliIMX.WangWangX.1 ExecCmd directly via COM.

If 9.96 still honors content+autosend at the COM entry point (different code
path than browser-triggered URL scheme), this prints the message and returns.
If it only opens the window like the URL path does, COM is no better — fall
back to qn_outbound.py (aliim+SendInput) or v43 memory injection.
"""

import sys
import urllib.parse


def fire_com(touid: str, content: str, autosend: bool = True) -> None:
    import win32com.client
    cmd = (
        f"aliim:sendmsg?touid=cntaobao{urllib.parse.quote(touid)}"
        f"&siteid=cntaobao&content={urllib.parse.quote(content)}"
        f"{'&autosend=true' if autosend else ''}"
    )
    print(f"[COM] cmd = {cmd}")
    ww = win32com.client.Dispatch("AliIMX.WangWangX.1")
    print(f"[COM] dispatched: {ww}")
    ret = ww.ExecCmd(cmd)
    print(f"[COM] ExecCmd returned: {ret!r}")


def fire_com_byuid(uid_self: str, touid: str, content: str) -> None:
    import win32com.client
    cmd = (
        f"aliim:sendmsg?touid=cntaobao{urllib.parse.quote(touid)}"
        f"&siteid=cntaobao&content={urllib.parse.quote(content)}&autosend=true"
    )
    ww = win32com.client.Dispatch("AliIMX.WangWangX.1")
    ret = ww.ExecCmdByUid(uid_self, cmd)
    print(f"[COM-ByUid] uid={uid_self} ret={ret!r}")


if __name__ == "__main__":
    if len(sys.argv) < 3:
        print("usage: python test_aliimx_com.py <touid> <message> [self_uid]")
        sys.exit(1)
    touid, msg = sys.argv[1], sys.argv[2]
    print("=== ExecCmd (no self uid) ===")
    fire_com(touid, msg, autosend=True)
    if len(sys.argv) >= 4:
        print("\n=== ExecCmdByUid (with self uid) ===")
        fire_com_byuid(sys.argv[3], touid, msg)
