# -*- coding: utf-8 -*-
"""Deep scan wb4.saz for seller/shop identity signals."""
import re
import zipfile
from collections import Counter, defaultdict
from urllib.parse import urlparse

SAZ = r"c:\Users\li\Desktop\zhuabao\wb4.saz"

URL_SUBSTR = (
    "supplier",
    "seller",
    "marketplace",
    "card.wb",
    "u-card",
    "basket",
    "detail",
    "catalog",
    "wbcontent",
    "vol_",
)

BODY_KW = [
    b"supplierid",
    b"suppliername",
    b'"supplier"',
    b"sellerid",
    b"brandname",
    b'"brand"',
    b"legal",
    b"inn",
    b"ogrn",
    b"kpp",
    b"country",
    b"countryoforigin",
    b"countryname",
    b"juridical",
    b"entity",
    b"companyname",
    b"organization",
    b"shopname",
    b"storename",
    b"owner",
    b"producer",
    b"manufacturer",
    b"vendor",
    b"importer",
    b"trademark",
]


def main():
    z = zipfile.ZipFile(SAZ, "r")
    url_hits = Counter()
    host_paths = Counter()
    supplier_urls = []

    for n in z.namelist():
        if not n.endswith("_c.txt"):
            continue
        try:
            raw = z.read(n)
        except Exception:
            continue
        low = raw.lower()
        for s in URL_SUBSTR:
            if s.encode("ascii") in low:
                url_hits[s] += 1
        for m in re.finditer(rb"https?://[^\s\r\n\"'<>]+", raw[:25000]):
            u = m.group(0).decode("utf-8", "replace")
            ul = u.lower()
            if not any(x in ul for x in URL_SUBSTR):
                continue
            try:
                p = urlparse(u)
                host_paths[p.netloc + " " + (p.path or "")[:100]] += 1
            except Exception:
                pass
            if len(supplier_urls) < 80 and any(
                x in ul for x in ("supplier", "card.wb", "u-card", "basket", "detail", "catalog")
            ):
                supplier_urls.append(u[:450])

    body_stats = Counter()
    body_samples = defaultdict(list)

    for n in z.namelist():
        if not n.endswith("_s.txt"):
            continue
        try:
            raw = z.read(n)
        except Exception:
            continue
        i = raw.find(b"\r\n\r\n")
        body = raw[i + 4 :] if i != -1 else raw
        if len(body) > 400000:
            body = body[:400000]
        low = body.lower()
        for kw in BODY_KW:
            if kw in low:
                body_stats[kw.decode("ascii")] += 1
                if len(body_samples[kw]) < 2:
                    pos = low.find(kw)
                    snip = body[max(0, pos - 50) : pos + 140]
                    body_samples[kw].append(
                        snip.decode("utf-8", "replace").replace("\n", " ")[:220]
                    )

    z.close()

    out = []
    out.append("=== URL substring hits (_c.txt) ===")
    for k, v in url_hits.most_common():
        out.append(f"{v}\t{k}")
    out.append("\n=== Top host + path prefix ===")
    for k, v in host_paths.most_common(40):
        out.append(f"{v}\t{k}")
    out.append("\n=== Response body keyword hits (sessions) ===")
    for k, v in body_stats.most_common():
        out.append(f"{v}\t{k}")
    out.append("\n=== Snippets (truncated, for structure only) ===")
    for kw in sorted(body_samples.keys()):
        for s in body_samples[kw]:
            out.append(f"{kw}\t{s}")
    out.append("\n=== Sample URLs ===")
    for u in supplier_urls:
        out.append(u)

    path = r"c:\Users\li\Desktop\curosr\_saz_wb4_seller_identity.txt"
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(out))
    print("wrote", path)


if __name__ == "__main__":
    main()
