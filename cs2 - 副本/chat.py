import sys, os, json, uuid, hashlib, base64, time
import curl_cffi.requests as req

sys.stdout.reconfigure(encoding="utf-8")

TOKEN = "eyJhbGciOiJSUzI1NiIsImtpZCI6IjE5MzQ0ZTY1LWJiYzktNDRkMS1hOWQwLWY5NTdiMDc5YmQwZSIsInR5cCI6IkpXVCJ9.eyJhdWQiOlsiaHR0cHM6Ly9hcGkub3BlbmFpLmNvbS92MSJdLCJjbGllbnRfaWQiOiJhcHBfWDh6WTZ2VzJwUTl0UjNkRTduSzFqTDVnSCIsImV4cCI6MTc3NzEyNjY4MiwiaHR0cHM6Ly9hcGkub3BlbmFpLmNvbS9hdXRoIjp7ImNoYXRncHRfYWNjb3VudF9pZCI6IjM2YzMyZTM4LThhZTktNDY0ZC04NGY2LTVlMTMzYjA5OTVkOCIsImNoYXRncHRfYWNjb3VudF91c2VyX2lkIjoidXNlci10bEdPNVhCeGpZdktLOERIQVVNTGtkb2NfXzM2YzMyZTM4LThhZTktNDY0ZC04NGY2LTVlMTMzYjA5OTVkOCIsImNoYXRncHRfY29tcHV0ZV9yZXNpZGVuY3kiOiJub19jb25zdHJhaW50IiwiY2hhdGdwdF9wbGFuX3R5cGUiOiJmcmVlIiwiY2hhdGdwdF91c2VyX2lkIjoidXNlci10bEdPNVhCeGpZdktLOERIQVVNTGtkb2MiLCJ1c2VyX2lkIjoidXNlci10bEdPNVhCeGpZdktLOERIQVVNTGtkb2MifSwiaHR0cHM6Ly9hcGkub3BlbmFpLmNvbS9wcm9maWxlIjp7ImVtYWlsIjoiZ29vZGluZ2FpbDg4OEBnbWFpbC5jb20iLCJlbWFpbF92ZXJpZmllZCI6dHJ1ZX0sImlhdCI6MTc3NjI2MjY4MSwiaXNzIjoiaHR0cHM6Ly9hdXRoLm9wZW5haS5jb20iLCJqdGkiOiJkYmRiZDk1MC04OWYyLTQ1YTEtYWM1YS0wNzgxMjU2N2NlN2YiLCJuYmYiOjE3NzYyNjI2ODEsInB3ZF9hdXRoX3RpbWUiOjE3NzYyNjI2ODA1MDUsInNjcCI6WyJvcGVuaWQiLCJlbWFpbCIsInByb2ZpbGUiLCJvZmZsaW5lX2FjY2VzcyIsIm1vZGVsLnJlcXVlc3QiLCJtb2RlbC5yZWFkIiwib3JnYW5pemF0aW9uLnJlYWQiLCJvcmdhbml6YXRpb24ud3JpdGUiXSwic2Vzc2lvbl9pZCI6ImF1dGhzZXNzX25jaTF2eUF0TzBncE1JYW9zRWxhTlFUbCIsInNsIjp0cnVlLCJzdWIiOiJnb29nbGUtb2F1dGgyfDEwNDg2MDM0Nzg3ODQ1MzQxOTM4NiJ9.GWRztywHgnZfW-NdXpxmrDSAdNHv3PpptGtRM87JP_3VEom6Af2vqMQLMvJTeT-OHUDYKZipTjGBvFs2XEWTOEE96I1lONCrHQIQstNgbU75eOkurqPOD8QE62fXhguBxqPzjxLNkWTl8Av_B1k6oMcxdh0vCNfkD-87vbaS0y_3YCMq3peHkR_8z8_48uPSjYV6rZ1KHXSR8yIzy9Xg0k1DS53npXmKuZBlCfQYm_1azjW9_kTnL3N0a41XcuJ5rx6apJ_NpjpPuFhNZGp0L6zt-K6oX-xOQ5n7Or5QcvVei3QASoBkpZyTCDPh6pbmKnAyDVFzAXcrYx7kti7mC1omdQfUx-ZxHeagbtr4P_BM9gBL9Vjrkf5QzONYHwOF99NRZZRt5C41CLXq-hkr190uw3v7YzZV_JF0O0naDIpWHVq8DYAL7AH9yIWF7CP7CqSWX-yY0rUhwjeM6dHtX2HdzyF2DclfW8npfQj-FClFEGXg_F4p990rWSCrNATjXFS6mGCEk4zLG9XfN8iwfEhD9tgMyQPOBfXjHrmQyQNkrVcIHxHKmyairSqddCLQfY_0IYxL31pn1Mix1FQpHDHbOdLIffn9746wCXAGY3ldyEYVMg94tl3g0eDs1Wn7X1zl7k9JTKdYAa1LHFocFMyTRFwvztJESCuQXMIoyDk"
DEVICE_ID = "18bb4d60-e789-44ea-894d-e1824cbda95d"

script_dir = os.path.dirname(os.path.abspath(__file__))
with open(os.path.join(script_dir, "cookie.txt"), "r", encoding="utf-8") as f:
    cookie_str = f.read().strip()

BASE_HEADERS = {
    "accept": "*/*",
    "accept-encoding": "gzip, deflate, br, zstd",
    "accept-language": "en-US,en;q=0.9",
    "authorization": f"Bearer {TOKEN}",
    "content-type": "application/json",
    "oai-device-id": DEVICE_ID,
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

COOKIES = {}
for item in cookie_str.split("; "):
    if "=" in item:
        k, v = item.split("=", 1)
        COOKIES[k.strip()] = v.strip()


def get_sentinel():
    r = req.post(
        "https://chatgpt.com/backend-api/sentinel/chat-requirements",
        headers=BASE_HEADERS,
        cookies=COOKIES,
        json={"p": "gAAAAA" + "A" * 40},
        impersonate="chrome124",
        timeout=30,
    )
    if r.status_code != 200:
        print(f"[!] sentinel 请求失败: {r.status_code}")
        return None, None
    data = r.json()
    sentinel_token = data.get("token")
    proof_token = None
    pw = data.get("proofofwork")
    if pw and pw.get("required"):
        seed = pw.get("seed", "")
        difficulty = pw.get("difficulty", "")
        config = [
            BASE_HEADERS["user-agent"],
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
            b = base64.b64encode(config_str.encode()).decode()
            h = hashlib.sha3_512((seed + b).encode()).hexdigest()
            if h[: diff_len * 2] <= difficulty:
                proof_token = "gAAAAAB" + b
                break
    return sentinel_token, proof_token


def get_image_from_conversation(conv_id):
    url = f"https://chatgpt.com/backend-api/conversation/{conv_id}"
    try:
        r = req.get(
            url,
            headers=BASE_HEADERS,
            cookies=COOKIES,
            impersonate="chrome124",
            timeout=30,
        )
        if r.status_code != 200:
            return []
        data = r.json()
        mapping = data.get("mapping", {})
        file_ids = []
        for node in mapping.values():
            msg = node.get("message")
            if not msg:
                continue
            parts = msg.get("content", {}).get("parts", [])
            for part in parts:
                if isinstance(part, dict):
                    ap = part.get("asset_pointer", "")
                    if ap.startswith("file-service://"):
                        file_ids.append(ap.replace("file-service://", ""))
        return file_ids
    except:
        return []


def get_download_url(file_id, conv_id):
    url = f"https://chatgpt.com/backend-api/files/download/{file_id}"
    params = {"conversation_id": conv_id}
    try:
        r = req.get(
            url,
            headers=BASE_HEADERS,
            cookies=COOKIES,
            params=params,
            impersonate="chrome124",
            timeout=30,
        )
        if r.status_code == 200:
            ct = r.headers.get("content-type", "")
            if "json" in ct:
                return r.json().get("download_url", "")
            return url
    except:
        pass
    return ""


def send_message(user_msg, conversation_id, parent_message_id):
    sentinel_token, proof_token = get_sentinel()
    if not sentinel_token:
        return None, conversation_id, parent_message_id

    headers = {**BASE_HEADERS, "accept": "text/event-stream"}
    headers["openai-sentinel-chat-requirements-token"] = sentinel_token
    if proof_token:
        headers["openai-sentinel-proof-token"] = proof_token

    body = {
        "action": "next",
        "messages": [
            {
                "id": str(uuid.uuid4()),
                "author": {"role": "user"},
                "content": {"content_type": "text", "parts": [user_msg]},
                "metadata": {},
            }
        ],
        "model": "auto",
        "parent_message_id": parent_message_id,
        "timezone_offset_min": -480,
        "suggestions": [],
        "history_and_training_disabled": False,
        "conversation_mode": {"kind": "primary_assistant"},
        "force_use_sse": True,
    }
    if conversation_id:
        body["conversation_id"] = conversation_id

    r = req.post(
        "https://chatgpt.com/backend-api/conversation",
        headers=headers,
        cookies=COOKIES,
        json=body,
        impersonate="chrome124",
        timeout=300,
    )

    if r.status_code != 200:
        print(f"[!] 请求失败 ({r.status_code}): {r.text[:200]}")
        return None, conversation_id, parent_message_id

    reply_text = ""
    image_pointers = []
    new_conv_id = conversation_id
    new_parent_id = parent_message_id
    has_image_gen = False
    for line in r.text.split("\n"):
        if line.startswith("data: ") and line != "data: [DONE]":
            try:
                d = json.loads(line[6:])
                msg = d.get("message", {})
                parts = msg.get("content", {}).get("parts", [])
                for part in parts:
                    if isinstance(part, str) and part:
                        reply_text = part
                        if "Processing image" in part or "Image created" in part:
                            has_image_gen = True
                    elif isinstance(part, dict):
                        ap = part.get("asset_pointer", "")
                        if ap.startswith("file-service://"):
                            image_pointers.append(ap.replace("file-service://", ""))
                mid = msg.get("id")
                if mid:
                    new_parent_id = mid
                cid = d.get("conversation_id")
                if cid:
                    new_conv_id = cid
            except:
                pass

    image_urls = []
    for fid in image_pointers:
        dl = get_download_url(fid, new_conv_id)
        if dl:
            image_urls.append(dl)

    if not image_urls and has_image_gen and new_conv_id:
        print("[*] 图片生成中，等待推送...")
        known_files = set()
        for attempt in range(30):
            time.sleep(5)
            print(f"[*] 轮询中... ({(attempt + 1) * 5}秒)")
            file_ids = get_image_from_conversation(new_conv_id)
            new_files = [f for f in file_ids if f not in known_files]
            if new_files:
                for fid in new_files:
                    dl = get_download_url(fid, new_conv_id)
                    if dl:
                        image_urls.append(dl)
                    known_files.add(fid)
                break

    reply = reply_text
    if image_urls:
        img_info = "\n".join(f"  [图片] {u}" for u in image_urls)
        reply = f"{reply_text}\n{img_info}" if reply_text else img_info

    return reply, new_conv_id, new_parent_id


def main():
    print("=" * 50)
    print("  ChatGPT 终端对话")
    print("  输入消息后回车发送，输入 q 退出")
    print("  输入 new 开始新对话")
    print("=" * 50)

    conversation_id = None
    parent_message_id = str(uuid.uuid4())

    while True:
        try:
            user_input = input("\n你: ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\n再见!")
            break

        if not user_input:
            continue
        if user_input.lower() == "q":
            print("再见!")
            break
        if user_input.lower() == "new":
            conversation_id = None
            parent_message_id = str(uuid.uuid4())
            print("[*] 已开始新对话")
            continue

        reply, conversation_id, parent_message_id = send_message(
            user_input, conversation_id, parent_message_id
        )

        if reply:
            print(f"\nChatGPT: {reply}")
        else:
            print("\n[!] 未收到回复")


if __name__ == "__main__":
    main()
