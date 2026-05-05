import urllib.request, json, ssl

BASE = "https://api.tejiaapi.com/v1"
KEYS = [
    "sk-94_bXjTtyM3Db5uEbQjsiOabbECQOj8iGrCxzHO7Dsg",
    "94_bXjTtyM3Db5uEbQjsiOabbECQOj8iGrCxzHO7Dsg",
]

ctx = ssl.create_default_context()


def req_models(auth):
    r = urllib.request.Request(
        BASE + "/models",
        headers={"Authorization": f"Bearer {auth}", "User-Agent": "cline-test"},
        method="GET",
    )
    try:
        resp = urllib.request.urlopen(r, context=ctx, timeout=30)
        body = resp.read().decode()
        print("OK status", resp.status)
        d = json.loads(body)
        print("first models:", [m["id"] for m in d.get("data", [])[:6]])
    except Exception as e:
        if hasattr(e, "read"):
            try:
                print("ERR", e.code, e.read().decode(errors="ignore")[:400])
            except Exception:
                print("ERR", type(e).__name__, e)
        else:
            print("ERR", type(e).__name__, e)


for k in KEYS:
    print("\n=== KEY PREFIX", k[:12], "len", len(k), "===")
    req_models(k)


def chat(auth):
    data = json.dumps(
        {
            "model": "gpt-4o-mini",
            "messages": [{"role": "user", "content": "ping"}],
            "max_tokens": 8,
        }
    ).encode()
    r = urllib.request.Request(
        BASE + "/chat/completions",
        data=data,
        headers={
            "Authorization": f"Bearer {auth}",
            "Content-Type": "application/json",
            "User-Agent": "cline-test",
        },
        method="POST",
    )
    try:
        resp = urllib.request.urlopen(r, context=ctx, timeout=60)
        print("chat status", resp.status)
        print(resp.read().decode()[:300])
    except Exception as e:
        if hasattr(e, "read"):
            try:
                print("chat ERR", e.code, e.read().decode(errors="ignore")[:600])
            except Exception:
                print("chat ERR", type(e).__name__, e)
        else:
            print("chat ERR", type(e).__name__, e)


print("\n=== CHAT sk- prefixed ===")
chat(KEYS[0])
