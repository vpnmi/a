# -*- coding: utf-8 -*-
"""Scan wb4.saz for buyer/user-related traffic patterns."""
import re
import zipfile
from collections import Counter

SAZ = r"c:\Users\li\Desktop\zhuabao\wb4.saz"

# ASCII-only keyword bytes for client requests
KW_REQ = [
    b"basket", b"cart", b"order", b"checkout", b"profile", b"user",
    b"favorite", b"wishlist", b"delivery", b"address", b"payment",
    b"session", b"cookie", b"auth", b"login", b"personal",
    b"lk.", b"/lk/", b"my-", b"buyer", b"client",
]
# Response body hints (lowercase search)
KW_RESP = [
    b"phone", b"email", b"passport", b"firstname", b"lastname",
    b"deliveryaddress", b"orderid", b"purchase", b"payment",
    b"user_id", b"userid", b"profile", b"personaldata",
]


def main():
    z = zipfile.ZipFile(SAZ, "r")
    req_hits = Counter()
    resp_hits = Counter()
    sample_urls = []
    hosts = Counter()

    for n in z.namelist():
        if n.endswith("_c.txt"):
            try:
                raw = z.read(n)
            except Exception:
                continue
            low = raw.lower()
            for kw in KW_REQ:
                if kw in low:
                    req_hits[kw.decode("ascii")] += 1
            for m in re.finditer(rb"https?://[^\s\r\n\"'<>]+", raw[:12000]):
                u = m.group(0).decode("utf-8", "replace")
                if "wildberries" in u.lower() or "wb." in u.lower():
                    try:
                        from urllib.parse import urlparse

                        hosts[urlparse(u).netloc] += 1
                    except Exception:
                        pass
                    if len(sample_urls) < 25 and any(
                        x in u.lower()
                        for x in (
                            "basket",
                            "order",
                            "lk",
                            "profile",
                            "user",
                            "personal",
                            "delivery",
                            "checkout",
                        )
                    ):
                        sample_urls.append(u[:300])

        elif n.endswith("_s.txt"):
            try:
                raw = z.read(n)
            except Exception:
                continue
            # search in body only (after headers)
            i = raw.find(b"\r\n\r\n")
            body = raw[i + 4 : i + 4 + 80000] if i != -1 else raw[-50000:]
            low = body.lower()
            for kw in KW_RESP:
                if kw in low:
                    resp_hits[kw.decode("ascii")] += 1

    z.close()

    out = []
    out.append("=== wb4.saz request keyword hits (_c.txt) ===")
    for k, v in req_hits.most_common(30):
        out.append(f"{v}\t{k}")
    out.append("\n=== response body keyword hits (_s.txt, first 80k of body) ===")
    for k, v in resp_hits.most_common(30):
        out.append(f"{v}\t{k}")
    out.append("\n=== top hosts in client URLs ===")
    for h, c in hosts.most_common(20):
        out.append(f"{c}\t{h}")
    out.append("\n=== sample URLs (filtered) ===")
    for u in sample_urls:
        out.append(u)

    path = r"c:\Users\li\Desktop\curosr\_saz_wb4_scan.txt"
    open(path, "w", encoding="utf-8").write("\n".join(out))
    print("wrote", path)


if __name__ == "__main__":
    main()
