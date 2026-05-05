# -*- coding: utf-8 -*-
"""粘贴 Cookie 文本规范化。"""


def normalize_pasted_cookie_header(raw: str) -> str:
    """去掉 Cookie: 前缀、换行与多余空白，得到一行 name=value; ..."""
    s = (raw or "").strip()
    if not s:
        return ""
    if s.lower().startswith("cookie:"):
        s = s[7:].lstrip()
    for ch in "\r\n\t":
        s = s.replace(ch, " ")
    while "  " in s:
        s = s.replace("  ", " ")
    return s.strip()
