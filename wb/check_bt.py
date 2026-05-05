import urllib.request, ssl

ctx = ssl.create_default_context()
ctx.check_hostname = False
ctx.verify_mode = ssl.CERT_NONE

# Try Baota on HTTPS common ports
for url in [
    "https://130.94.30.195:8888/",
    "https://130.94.30.195:8080/",
    "https://130.94.30.195/",
    "http://130.94.30.195:8888/",
]:
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=8, context=ctx if url.startswith("https") else None) as r:
            data = r.read(200)
            print(f"{url}: {r.status} {data[:100]}")
    except Exception as e:
        print(f"{url}: {type(e).__name__}: {str(e)[:80]}")
