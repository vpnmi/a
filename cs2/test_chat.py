import curl_cffi.requests as req
import json, uuid, hashlib, base64, time, random, struct

token = "eyJhbGciOiJSUzI1NiIsImtpZCI6IjE5MzQ0ZTY1LWJiYzktNDRkMS1hOWQwLWY5NTdiMDc5YmQwZSIsInR5cCI6IkpXVCJ9.eyJhdWQiOlsiaHR0cHM6Ly9hcGkub3BlbmFpLmNvbS92MSJdLCJjbGllbnRfaWQiOiJhcHBfWDh6WTZ2VzJwUTl0UjNkRTduSzFqTDVnSCIsImV4cCI6MTc3NzEyNjY4MiwiaHR0cHM6Ly9hcGkub3BlbmFpLmNvbS9hdXRoIjp7ImNoYXRncHRfYWNjb3VudF9pZCI6IjM2YzMyZTM4LThhZTktNDY0ZC04NGY2LTVlMTMzYjA5OTVkOCIsImNoYXRncHRfYWNjb3VudF91c2VyX2lkIjoidXNlci10bEdPNVhCeGpZdktLOERIQVVNTGtkb2NfXzM2YzMyZTM4LThhZTktNDY0ZC04NGY2LTVlMTMzYjA5OTVkOCIsImNoYXRncHRfY29tcHV0ZV9yZXNpZGVuY3kiOiJub19jb25zdHJhaW50IiwiY2hhdGdwdF9wbGFuX3R5cGUiOiJmcmVlIiwiY2hhdGdwdF91c2VyX2lkIjoidXNlci10bEdPNVhCeGpZdktLOERIQVVNTGtkb2MiLCJ1c2VyX2lkIjoidXNlci10bEdPNVhCeGpZdktLOERIQVVNTGtkb2MifSwiaHR0cHM6Ly9hcGkub3BlbmFpLmNvbS9wcm9maWxlIjp7ImVtYWlsIjoiZ29vZGluZ2FpbDg4OEBnbWFpbC5jb20iLCJlbWFpbF92ZXJpZmllZCI6dHJ1ZX0sImlhdCI6MTc3NjI2MjY4MSwiaXNzIjoiaHR0cHM6Ly9hdXRoLm9wZW5haS5jb20iLCJqdGkiOiJkYmRiZDk1MC04OWYyLTQ1YTEtYWM1YS0wNzgxMjU2N2NlN2YiLCJuYmYiOjE3NzYyNjI2ODEsInB3ZF9hdXRoX3RpbWUiOjE3NzYyNjI2ODA1MDUsInNjcCI6WyJvcGVuaWQiLCJlbWFpbCIsInByb2ZpbGUiLCJvZmZsaW5lX2FjY2VzcyIsIm1vZGVsLnJlcXVlc3QiLCJtb2RlbC5yZWFkIiwib3JnYW5pemF0aW9uLnJlYWQiLCJvcmdhbml6YXRpb24ud3JpdGUiXSwic2Vzc2lvbl9pZCI6ImF1dGhzZXNzX25jaTF2eUF0TzBncE1JYW9zRWxhTlFUbCIsInNsIjp0cnVlLCJzdWIiOiJnb29nbGUtb2F1dGgyfDEwNDg2MDM0Nzg3ODQ1MzQxOTM4NiJ9.GWRztywHgnZfW-NdXpxmrDSAdNHv3PpptGtRM87JP_3VEom6Af2vqMQLMvJTeT-OHUDYKZipTjGBvFs2XEWTOEE96I1lONCrHQIQstNgbU75eOkurqPOD8QE62fXhguBxqPzjxLNkWTl8Av_B1k6oMcxdh0vCNfkD-87vbaS0y_3YCMq3peHkR_8z8_48uPSjYV6rZ1KHXSR8yIzy9Xg0k1DS53npXmKuZBlCfQYm_1azjW9_kTnL3N0a41XcuJ5rx6apJ_NpjpPuFhNZGp0L6zt-K6oX-xOQ5n7Or5QcvVei3QASoBkpZyTCDPh6pbmKnAyDVFzAXcrYx7kti7mC1omdQfUx-ZxHeagbtr4P_BM9gBL9Vjrkf5QzONYHwOF99NRZZRt5C41CLXq-hkr190uw3v7YzZV_JF0O0naDIpWHVq8DYAL7AH9yIWF7CP7CqSWX-yY0rUhwjeM6dHtX2HdzyF2DclfW8npfQj-FClFEGXg_F4p990rWSCrNATjXFS6mGCEk4zLG9XfN8iwfEhD9tgMyQPOBfXjHrmQyQNkrVcIHxHKmyairSqddCLQfY_0IYxL31pn1Mix1FQpHDHbOdLIffn9746wCXAGY3ldyEYVMg94tl3g0eDs1Wn7X1zl7k9JTKdYAa1LHFocFMyTRFwvztJESCuQXMIoyDk"

with open("cookie.txt", "r", encoding="utf-8") as f:
    cookie_str = f.read().strip()

base_headers = {
    "accept": "*/*",
    "accept-encoding": "gzip, deflate, br, zstd",
    "accept-language": "en-US,en;q=0.9",
    "authorization": f"Bearer {token}",
    "content-type": "application/json",
    "oai-device-id": "18bb4d60-e789-44ea-894d-e1824cbda95d",
    "oai-language": "en-US",
    "origin": "https://chatgpt.com",
    "referer": "https://chatgpt.com/",
    "sec-ch-ua": '"Chromium";v="124", "Google Chrome";v="124", "Not-A.Brand";v="99"',
    "sec-ch-ua-mobile": "?0",
    "sec-ch-ua-platform": '"Windows"',
    "sec-fetch-dest": "empty",
    "sec-fetch-mode": "cors",
    "sec-fetch-site": "same-origin",
    "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
}

cookies = {}
for item in cookie_str.split("; "):
    if "=" in item:
        k, v = item.split("=", 1)
        cookies[k.strip()] = v.strip()


def solve_proof_of_work(seed, difficulty):
    prefix = "0" * difficulty
    nonce = 0
    while True:
        data = f"{seed}{nonce}"
        h = hashlib.sha256(data.encode()).hexdigest()
        if h.startswith(prefix):
            return str(nonce)
        nonce += 1
        if nonce > 1000000:
            return str(nonce)


print("=== Step 1: sentinel chat-requirements ===")
r1 = req.post(
    "https://chatgpt.com/backend-api/sentinel/chat-requirements",
    headers=base_headers,
    cookies=cookies,
    json={"p": "gAAAAA" + "A" * 40},
    impersonate="chrome124",
    timeout=30
)
print(f"状态码: {r1.status_code}")
sentinel_data = r1.json()
print(f"完整响应: {json.dumps(sentinel_data, indent=2)}")

sentinel_token = sentinel_data.get("token")
proofofwork = sentinel_data.get("proofofwork")
turnstile = sentinel_data.get("turnstile")

proof_token = None
if proofofwork:
    print(f"\n需要 proof-of-work: {json.dumps(proofofwork, indent=2)}")
    required = proofofwork.get("required", False)
    if required:
        seed = proofofwork.get("seed", "")
        difficulty = proofofwork.get("difficulty", "")
        print(f"seed: {seed}, difficulty: {difficulty}")

        config = [
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
            "en-US,en;q=0.9",
            "4",
            "1920x1080",
            str(int(time.time())),
            "",
            "plugins-[object PluginArray]",
        ]
        diff_len = len(difficulty) // 2
        for i in range(100000):
            config_str = json.dumps(config + [i])
            base = base64.b64encode(config_str.encode()).decode()
            hash_val = hashlib.sha3_512((seed + base).encode()).hexdigest()
            if hash_val[:diff_len * 2] <= difficulty:
                proof_token = "gAAAAAB" + base
                print(f"proof-of-work solved at iteration {i}")
                break

if turnstile:
    print(f"\n需要 turnstile: {json.dumps(turnstile, indent=2)}")

print(f"\n=== Step 2: 发送对话 ===")
chat_headers = {**base_headers, "accept": "text/event-stream"}
if sentinel_token:
    chat_headers["openai-sentinel-chat-requirements-token"] = sentinel_token
if proof_token:
    chat_headers["openai-sentinel-proof-token"] = proof_token

body = {
    "action": "next",
    "messages": [{
        "id": str(uuid.uuid4()),
        "author": {"role": "user"},
        "content": {"content_type": "text", "parts": ["say hi"]},
        "metadata": {}
    }],
    "model": "auto",
    "parent_message_id": str(uuid.uuid4()),
    "timezone_offset_min": -480,
    "suggestions": [],
    "history_and_training_disabled": False,
    "conversation_mode": {"kind": "primary_assistant"},
    "force_use_sse": True
}

r2 = req.post(
    "https://chatgpt.com/backend-api/conversation",
    headers=chat_headers,
    cookies=cookies,
    json=body,
    impersonate="chrome124",
    timeout=60
)
print(f"状态码: {r2.status_code}")

if r2.status_code == 200:
    reply = ""
    for line in r2.text.split("\n"):
        if line.startswith("data: ") and line != "data: [DONE]":
            try:
                d = json.loads(line[6:])
                parts = d.get("message", {}).get("content", {}).get("parts", [])
                if parts and isinstance(parts[0], str) and parts[0]:
                    reply = parts[0]
            except:
                pass
    safe_reply = reply.encode('gbk', errors='replace').decode('gbk') if reply else '(未提取到回复)'
    print(f"AI回复: {safe_reply}")
    if not reply:
        safe_text = r2.text[:2000].encode('gbk', errors='replace').decode('gbk')
        print(f"原始前2000字: {safe_text}")
else:
    safe_err = r2.text[:500].encode('gbk', errors='replace').decode('gbk')
    print(f"错误: {safe_err}")
