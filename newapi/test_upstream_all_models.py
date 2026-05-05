"""
Probe each model from GET /v1/models with a tiny chat request.
Usage: set SHQBB_KEY in environment, then: python test_upstream_all_models.py
"""
import json
import os
import ssl
import urllib.error
import urllib.request

BASE = "https://api.shqbb.com/v1"
KEY = os.environ.get("SHQBB_KEY", "").strip()
if not KEY:
    raise SystemExit("Set SHQBB_KEY")

ctx = ssl.create_default_context()
headers = {
    "Authorization": f"Bearer {KEY}",
    "Content-Type": "application/json",
    "User-Agent": "upstream-batch-chat-probe",
}


def get_models():
    req = urllib.request.Request(
        f"{BASE}/models",
        headers={**headers, "Content-Type": ""},
        method="GET",
    )
    resp = urllib.request.urlopen(req, context=ctx, timeout=45)
    data = json.loads(resp.read().decode())
    return sorted({m["id"] for m in data.get("data", []) if m.get("id")})


def chat(model_id: str):
    payload = {
        "model": model_id,
        "messages": [{"role": "user", "content": "ping"}],
        "max_tokens": 4,
    }
    req = urllib.request.Request(
        f"{BASE}/chat/completions",
        data=json.dumps(payload).encode(),
        headers=headers,
        method="POST",
    )
    try:
        resp = urllib.request.urlopen(req, context=ctx, timeout=45)
        body = resp.read().decode()
        d = json.loads(body)
        txt = ""
        try:
            txt = (
                d.get("choices", [{}])[0]
                .get("message", {})
                .get("content", "")
                or ""
            )[:80]
        except Exception:
            pass
        return resp.status, "OK", txt
    except urllib.error.HTTPError as e:
        raw = e.read().decode(errors="ignore")[:400]
        return e.code, "HTTPError", raw


def main():
    models = get_models()
    print(f"FOUND {len(models)} models from /v1/models\n")
    for mid in models:
        code, tag, detail = chat(mid)
        ok = tag == "OK" and code == 200
        status = "PASS" if ok else "FAIL"
        print(f"[{status}] {mid}")
        print(f"         HTTP {code} | {tag}")
        if detail:
            line = detail.replace("\n", " ")[:200]
            print(f"         {line}")
        print()


if __name__ == "__main__":
    main()
