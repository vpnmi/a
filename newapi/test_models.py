import json
import urllib.request

token = "sk-94_bXjTtyM3Db5uEbQjsiOabbECQOj8iGrCxzHO7Dsg"

# Test /v1/models endpoint
for url in ["http://127.0.0.1:3000/v1/models", "http://localhost:3000/v1/models"]:
    req = urllib.request.Request(url, headers={
        "Authorization": f"Bearer {token}",
    })
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read())
            models = [m['id'] for m in data.get('data', [])]
            print(f"{url} -> OK, {len(models)} models: {models[:5]}...")
    except urllib.error.HTTPError as e:
        body = e.read().decode()[:200]
        print(f"{url} -> HTTP {e.code}: {body}")
    except Exception as e:
        print(f"{url} -> Error: {e}")

# Also test with wrong key to see error message
print()
req2 = urllib.request.Request("http://127.0.0.1:3000/v1/models", headers={
    "Authorization": "Bearer sk-wrongkey123",
})
try:
    with urllib.request.urlopen(req2, timeout=10) as resp:
        print(f"Wrong key -> {resp.status}")
except urllib.error.HTTPError as e:
    body = e.read().decode()[:300]
    print(f"Wrong key -> HTTP {e.code}: {body}")
