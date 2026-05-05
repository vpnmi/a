"""Extract printable strings (ASCII + UTF-16LE) from wwcmd.exe and grep for likely URL-scheme parameter names."""
import re, sys, pathlib

p = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else r"D:\软件安装\千牛\9.96.00N\wwcmd.exe")
data = p.read_bytes()

ascii_strs = re.findall(rb"[\x20-\x7e]{4,}", data)
utf16_strs = re.findall((rb"(?:[\x20-\x7e]\x00){4,}"), data)

ascii_decoded = [s.decode("ascii", errors="ignore") for s in ascii_strs]
utf16_decoded = [s.decode("utf-16-le", errors="ignore").rstrip("\x00") for s in utf16_strs]

all_strs = ascii_decoded + utf16_decoded

KEYWORDS = [
    "aliim", "sendmsg", "tribesendmsg", "tribevisit", "tribejoin",
    "touid", "uid", "siteid", "gid", "status", "content", "msg",
    "text", "body", "auto", "autosend", "autoreply", "send", "mid",
    "cntaobao", "cntalk", "tb_seller", "buyer_nick", "sender_nick",
    "param", "scheme", "command", "%1", "argv", "lpcmdline",
    "imurl", "MessageSend", "QnSendMsg",
]

print("=" * 70)
print(f" wwcmd.exe size = {len(data)}B  ascii_strs={len(ascii_strs)}  utf16_strs={len(utf16_strs)}")
print("=" * 70)

print("\n[ keyword hits ]")
seen = set()
for s in all_strs:
    sl = s.lower()
    for k in KEYWORDS:
        if k.lower() in sl:
            line = s.strip()
            if line and line not in seen:
                seen.add(line)
                print(f"  {line!r}")
            break

print("\n[ all strings containing '=' or 'aliim' or '?' (URL-scheme-shaped) ]")
seen2 = set()
for s in all_strs:
    if ("=" in s or "?" in s or "aliim" in s.lower() or "sendmsg" in s.lower()) and 4 <= len(s) <= 200:
        if s not in seen2:
            seen2.add(s)
            print(f"  {s!r}")
