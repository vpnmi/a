# -*- coding: utf-8 -*-
import zipfile
import re
import collections
from urllib.parse import urlparse, parse_qs

SAZ = r"c:\Users\li\Desktop\zhuabao\wb3.saz"

KEYWORDS = [
    b"cross",
    b"border",
    b"crossborder",
    b"china",
    b"import",
    b"export",
    b"foreign",
    b"supplier",
    b"warehouse",
    b"delivery",
    b"logistic",
    b"wh_type",
    b"supplierType",
    b"isCross",
    b"FBS",
    b"FBO",
    b"DBS",
    b"WBGO",
    b"EDBS",
    b"locale",
    b"country",
    b"currency",
    b"abroad",
    b"global",
]


def main():
    z = zipfile.ZipFile(SAZ, "r")
    hits = {k.decode("ascii"): 0 for k in KEYWORDS}
    hosts = collections.Counter()
    wb_urls = []
    json_snips = []

    for n in z.namelist():
        if not n.endswith("_c.txt"):
            continue
        try:
            raw = z.read(n)
        except Exception:
            continue
        low = raw.lower()
        for kw in KEYWORDS:
            if kw in low:
                hits[kw.decode("ascii")] += 1

        head = raw[:8000]
        for m in re.finditer(rb"https?://[^\s\r\n\"'<>]+", head):
            u = m.group(0).decode("utf-8", "replace")
            if "wildberries" in u.lower() or "wb.ru" in u.lower() or "wbx-content" in u.lower():
                try:
                    pr = urlparse(u.split()[0])
                    if pr.netloc:
                        hosts[pr.netloc] += 1
                except Exception:
                    pass
                if len(wb_urls) < 200:
                    wb_urls.append(u[:400])

        # common JSON keys in body
        if b"viewFlags" in raw or b"supplier" in low or b"time1" in raw or b"time2" in raw:
            body_start = raw.find(b"\r\n\r\n")
            if body_start != -1:
                body = raw[body_start + 4 : body_start + 12000]
                if b"{" in body[:2000]:
                    json_snips.append((n, body[:6000]))

    print("=== keyword hits in _c.txt ===")
    for k, v in sorted(hits.items(), key=lambda x: -x[1]):
        if v:
            print(k, v)

    print("\n=== WB-related hosts (from URLs in first 8KB of client) ===")
    for h, c in hosts.most_common(30):
        print(c, h)

    rep_lines = []
    rep_lines.append("\n=== sample WB URLs (first 15) ===")
    for u in wb_urls[:15]:
        rep_lines.append(u.encode("utf-8", "replace").decode("utf-8"))
    open(r"c:\Users\li\Desktop\curosr\_saz_wb_report.txt", "w", encoding="utf-8").write(
        "\n".join(rep_lines) + "\n"
    )

    # Scan responses for product/card JSON
    print("\n=== scan _s.txt for delivery / supplier / flags (sample) ===")
    patts = [
        rb'"viewFlags"\s*:\s*\d+',
        rb'"supplier"\s*:\s*"[^"]*"',
        rb'"time\d+"\s*:\s*\d+',
        rb'"dstOfficeId"\s*:\s*\d+',
        rb'"wh"\s*:\s*\d+',
        rb'"dtype"\s*:\s*\d+',
        rb'"subjectId"\s*:\s*\d+',
        rb'"saleConditions"\s*:\s*\d+',
        rb'"panelPromoId"\s*:\s*\d+',
    ]
    resp_hits = collections.Counter()
    for n in z.namelist():
        if not n.endswith("_s.txt"):
            continue
        try:
            raw = z.read(n)
        except Exception:
            continue
        if b"wildberries" not in raw.lower() and b"nm-id" not in raw.lower() and b'"id"' not in raw[:500]:
            continue
        tail = raw[-200000:] if len(raw) > 200000 else raw
        for pat in patts:
            if re.search(pat, tail):
                resp_hits[pat.decode("ascii")] += 1

    for k, v in resp_hits.most_common(25):
        print(v, k)

    # Dump one card/volatility JSON response containing viewFlags
    for n in z.namelist():
        if not n.endswith("_s.txt"):
            continue
        raw = z.read(n)
        if b"viewFlags" not in raw and b'"sizes"' not in raw:
            continue
        if b"wildberries" not in raw.lower() and b"nmid" not in raw.lower() and b'"id":' not in raw[:2000]:
            continue
        # HTTP body
        i = raw.find(b"\r\n\r\n")
        if i == -1:
            continue
        body = raw[i + 4 : i + 4 + 50000]
        if b"viewFlags" in body:
            out = r"c:\Users\li\Desktop\curosr\_saz_sample_product.json"
            open(out, "wb").write(body)
            print("wrote", out, "from", n)
            break

    z.close()


if __name__ == "__main__":
    main()
