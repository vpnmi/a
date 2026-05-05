import sys, os, json, uuid, hashlib, base64, time, threading, re
from urllib.parse import quote, unquote, urlencode
import curl_cffi.requests as creq
from flask import Flask, request, jsonify, Response

app = Flask(__name__)

PROXY = "http://127.0.0.1:7890"
PROXIES = {"http": PROXY, "https": PROXY}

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

conversation_state = {
    "conversation_id": None,
    "parent_message_id": str(uuid.uuid4()),
}

# ============ Gemini ============
gemini_cookie_path = os.path.join(script_dir, "gemini_cookie.txt")
GEMINI_COOKIES = {}
if os.path.exists(gemini_cookie_path):
    with open(gemini_cookie_path, "r", encoding="utf-8") as f:
        _gc = f.read().strip()
    for item in _gc.split("; "):
        if "=" in item:
            k, v = item.split("=", 1)
            GEMINI_COOKIES[k.strip()] = v.strip()
    print(f"[GEMINI] 已加载 {len(GEMINI_COOKIES)} 个 cookie", flush=True)
else:
    print("[GEMINI] gemini_cookie.txt 不存在，跳过 Gemini 初始化", flush=True)

gemini_state = {
    "at": "",
    "fsid": "",
    "bl": "",
    "conversation_id": "",
    "response_id": "",
    "choice_id": "",
    "reqid": 100000,
    "msg_count": 0,
}


def gemini_init_session():
    print("[GEMINI] 初始化会话...", flush=True)
    r = creq.get(
        "https://gemini.google.com/app",
        headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/146.0.0.0 Safari/537.36",
        },
        cookies=GEMINI_COOKIES,
        impersonate="chrome124",
        timeout=30,
        proxies=PROXIES,
    )
    if r.status_code != 200:
        print(f"[GEMINI] 获取页面失败: {r.status_code}", flush=True)
        return False
    html = r.text

    at_match = re.search(r'"SNlM0e":"(.*?)"', html)
    fsid_match = re.search(r'"FdrFJe":"(.*?)"', html)
    bl_match = re.search(r'"cfb2h":"(.*?)"', html)

    if not at_match:
        print("[GEMINI] 未找到 at token (SNlM0e)", flush=True)
        return False
    if not fsid_match:
        print("[GEMINI] 未找到 f.sid (FdrFJe)", flush=True)
        return False
    if not bl_match:
        print("[GEMINI] 未找到 bl (cfb2h)", flush=True)
        return False

    gemini_state["at"] = at_match.group(1)
    gemini_state["fsid"] = fsid_match.group(1)
    gemini_state["bl"] = bl_match.group(1)

    print(f"[GEMINI] at={gemini_state['at'][:20]}...", flush=True)
    print(f"[GEMINI] fsid={gemini_state['fsid']}", flush=True)
    print(f"[GEMINI] bl={gemini_state['bl']}", flush=True)
    return True


def gemini_send_message(user_msg):
    if not gemini_state["at"]:
        ok = gemini_init_session()
        if not ok:
            return {"error": "Gemini 会话初始化失败"}

    inner = [None] * 80

    inner[0] = [user_msg, 0, None, None, None, None, 0]
    inner[1] = ["en"]

    if gemini_state["conversation_id"]:
        inner[2] = [
            gemini_state["conversation_id"],
            gemini_state["response_id"],
            gemini_state["choice_id"],
            None, None, None, None, None, None,
            "",
        ]
    else:
        inner[2] = ["", "", "", None, None, None, None, None, None, ""]

    inner[3] = None
    inner[4] = None
    inner[5] = None
    inner[6] = [0]
    inner[7] = 1
    inner[10] = 1
    inner[11] = 0
    inner[17] = [[gemini_state["msg_count"]]]
    inner[18] = 0
    inner[27] = 1
    inner[30] = [4]
    inner[41] = [1]
    inner[53] = 0
    inner[59] = str(uuid.uuid4()).upper()
    inner[61] = []
    inner[68] = 1
    inner[79] = 1

    outer = [None, json.dumps(inner, ensure_ascii=False)]
    f_req = json.dumps(outer, ensure_ascii=False)

    body_str = urlencode({"f.req": f_req, "at": gemini_state["at"]}) + "&"

    params = {
        "bl": gemini_state["bl"],
        "f.sid": gemini_state["fsid"],
        "hl": "en",
        "_reqid": str(gemini_state["reqid"]),
        "rt": "c",
    }

    headers = {
        "Content-Type": "application/x-www-form-urlencoded;charset=UTF-8",
        "X-Same-Domain": "1",
        "Origin": "https://gemini.google.com",
        "Referer": "https://gemini.google.com/",
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/146.0.0.0 Safari/537.36",
    }

    print(f"[GEMINI] 发送消息: {user_msg[:50]}...", flush=True)
    print(f"[GEMINI] reqid={gemini_state['reqid']} msg_count={gemini_state['msg_count']}", flush=True)

    r = creq.post(
        "https://gemini.google.com/_/BardChatUi/data/assistant.lamda.BardFrontendService/StreamGenerate",
        params=params,
        headers=headers,
        cookies=GEMINI_COOKIES,
        data=body_str,
        impersonate="chrome124",
        timeout=120,
        proxies=PROXIES,
    )

    if r.status_code != 200:
        print(f"[GEMINI] 请求失败: {r.status_code}", flush=True)
        print(f"[GEMINI] 响应: {r.text[:500]}", flush=True)
        return {"error": f"Gemini 请求失败 ({r.status_code})"}

    raw = r.text
    print(f"[GEMINI] 响应长度: {len(raw)}", flush=True)

    # 跳过 )]}' 前缀
    if raw.startswith(")]}'"):
        raw = raw[4:]

    reply_text = ""
    conv_id = ""
    resp_id = ""
    choice_id = ""

    chunks = re.split(r'\n\d+\n', raw)
    for chunk in chunks:
        chunk = chunk.strip()
        if not chunk:
            continue
        try:
            parsed = json.loads(chunk)
            if not isinstance(parsed, list):
                continue
            for item in parsed:
                if not isinstance(item, list) or len(item) < 3:
                    continue
                if item[0] != "wrb.fr":
                    continue
                inner_str = item[2]
                if not isinstance(inner_str, str):
                    continue
                inner_data = json.loads(inner_str)
                if not isinstance(inner_data, list):
                    continue

                # 提取文本 [4][0][1][0]
                try:
                    text_candidate = inner_data[4][0][1][0]
                    if isinstance(text_candidate, str) and text_candidate:
                        reply_text = text_candidate
                except (IndexError, TypeError):
                    pass

                # 提取 conversation_id [1][0]
                try:
                    cid = inner_data[1][0]
                    if isinstance(cid, str) and cid:
                        conv_id = cid
                except (IndexError, TypeError):
                    pass

                # 提取 response_id [1][1]
                try:
                    rid = inner_data[1][1]
                    if isinstance(rid, str) and rid:
                        resp_id = rid
                except (IndexError, TypeError):
                    pass

                # 提取 choice_id [4][0][0]
                try:
                    chid = inner_data[4][0][0]
                    if isinstance(chid, str) and chid:
                        choice_id = chid
                except (IndexError, TypeError):
                    pass

        except (json.JSONDecodeError, TypeError):
            continue

    if not reply_text:
        print(f"[GEMINI] 未能解析到回复文本", flush=True)
        print(f"[GEMINI] 原始响应前1000字符: {r.text[:1000]}", flush=True)
        return {"error": "Gemini 返回内容解析失败"}

    gemini_state["reqid"] += 100000
    gemini_state["msg_count"] += 1
    if conv_id:
        gemini_state["conversation_id"] = conv_id
    if resp_id:
        gemini_state["response_id"] = resp_id
    if choice_id:
        gemini_state["choice_id"] = choice_id

    print(f"[GEMINI] 回复: {reply_text[:100]}...", flush=True)
    print(f"[GEMINI] conv={conv_id} resp={resp_id} choice={choice_id}", flush=True)

    return {"text": reply_text}


def get_sentinel():
    r = creq.post(
        "https://chatgpt.com/backend-api/sentinel/chat-requirements",
        headers=BASE_HEADERS,
        cookies=COOKIES,
        json={"p": "gAAAAA" + "A" * 40},
        impersonate="chrome124",
        timeout=30,
        proxies=PROXIES,
    )
    if r.status_code != 200:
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
        r = creq.get(
            url, headers=BASE_HEADERS, cookies=COOKIES,
            impersonate="chrome124", timeout=30, proxies=PROXIES,
        )
        if r.status_code != 200:
            print(f"[WARN] conversation GET 返回 {r.status_code}", flush=True)
            return []
        data = r.json()
        top_keys = list(data.keys())
        print(f"[DEBUG] conv response keys: {top_keys}", flush=True)
        mapping = data.get("mapping", {})
        file_ids = []
        for nid, node in mapping.items():
            msg = node.get("message")
            if not msg:
                continue
            content = msg.get("content", {})
            ct = content.get("content_type", "")
            parts = content.get("parts", [])
            for part in parts:
                if isinstance(part, dict):
                    ap = part.get("asset_pointer", "")
                    print(f"[POLL] node={nid[:8]} ct={ct} asset_pointer='{ap}'", flush=True)
                    if ap and ap != "file-service://":
                        fid = ap.split("//")[-1] if "//" in ap else ap
                        if fid:
                            file_ids.append(fid)
                            print(f"[POLL] 提取到 file_id: {fid}", flush=True)
            meta = msg.get("metadata", {})
            if meta.get("image_gen_task_id"):
                print(f"[DEBUG] found image_gen_task_id in node {nid[:8]}", flush=True)
        if not file_ids:
            raw = json.dumps(data, ensure_ascii=False)[:500]
            print(f"[DEBUG] conv snapshot: {raw}", flush=True)
        return file_ids
    except Exception as e:
        print(f"[WARN] conversation GET 异常: {e}", flush=True)
        return []


def get_download_url(file_id, conv_id):
    url = f"https://chatgpt.com/backend-api/files/download/{file_id}"
    params = {"conversation_id": conv_id}
    try:
        r = creq.get(
            url, headers=BASE_HEADERS, cookies=COOKIES,
            params=params, impersonate="chrome124", timeout=30, proxies=PROXIES,
        )
        if r.status_code == 200:
            ct = r.headers.get("content-type", "")
            if "json" in ct:
                return r.json().get("download_url", "")
    except:
        pass
    return ""


def upload_image_to_chatgpt(file_data, file_name, mime_type):
    try:
        print(f"[UPLOAD] 开始上传: name={file_name} size={len(file_data)} mime={mime_type}", flush=True)

        r1 = creq.post(
            "https://chatgpt.com/backend-api/files",
            headers=BASE_HEADERS, cookies=COOKIES,
            json={
                "file_name": file_name,
                "file_size": len(file_data),
                "use_case": "multimodal",
                "timezone_offset_min": -480,
                "reset_rate_limits": False,
                "store_in_library": True,
            },
            impersonate="chrome124", timeout=30, proxies=PROXIES,
        )
        print(f"[UPLOAD] step1 status={r1.status_code} body={r1.text[:500]}", flush=True)
        if r1.status_code != 200:
            return None
        info = r1.json()
        upload_url = info.get("upload_url", "")
        file_id = info.get("file_id", "")
        if not upload_url or not file_id:
            print(f"[UPLOAD] missing upload_url or file_id in response", flush=True)
            return None
        print(f"[UPLOAD] file_id={file_id}", flush=True)

        upload_headers = {
            "x-ms-blob-type": "BlockBlob",
            "x-ms-blob-content-type": mime_type,
            "origin": "https://chatgpt.com",
        }
        r2 = creq.put(upload_url, headers=upload_headers, data=file_data, timeout=60, proxies=PROXIES)
        print(f"[UPLOAD] step2 blob status={r2.status_code} body={r2.text[:300]}", flush=True)
        if r2.status_code not in (200, 201):
            return None

        r3 = creq.post(
            "https://chatgpt.com/backend-api/files/process_upload_stream",
            headers=BASE_HEADERS, cookies=COOKIES,
            json={
                "file_id": file_id,
                "use_case": "multimodal",
                "index_for_retrieval": False,
                "file_name": file_name,
                "metadata": {"store_in_library": True},
            },
            impersonate="chrome124", timeout=30, proxies=PROXIES,
        )
        print(f"[UPLOAD] step3 process status={r3.status_code} body={r3.text[:500]}", flush=True)
        if r3.status_code != 200:
            return None

        print(f"[UPLOAD] 上传完成!", flush=True)
        return {"file_id": file_id, "size": len(file_data), "name": file_name, "mime": mime_type}
    except Exception as e:
        import traceback
        print(f"[UPLOAD] 异常: {e}", flush=True)
        traceback.print_exc()
        return None


def send_message_to_chatgpt(user_msg, conv_id, parent_id, image_file_ids=None):
    sentinel_token, proof_token = get_sentinel()
    if not sentinel_token:
        return {"error": "sentinel 失败"}, conv_id, parent_id

    headers = {**BASE_HEADERS, "accept": "text/event-stream"}
    headers["openai-sentinel-chat-requirements-token"] = sentinel_token
    if proof_token:
        headers["openai-sentinel-proof-token"] = proof_token

    if image_file_ids:
        parts = []
        attachments = []
        for img in image_file_ids:
            parts.append({
                "content_type": "image_asset_pointer",
                "asset_pointer": f"sediment://{img['file_id']}",
                "size_bytes": img["size"],
                "width": img.get("width", 800),
                "height": img.get("height", 800),
            })
            attachments.append({
                "id": img["file_id"],
                "size": img["size"],
                "name": img["name"],
                "mime_type": img["mime"],
            })
        if user_msg:
            parts.append(user_msg)
        content = {"content_type": "multimodal_text", "parts": parts}
        metadata = {"attachments": attachments}
    else:
        content = {"content_type": "text", "parts": [user_msg]}
        metadata = {}

    body = {
        "action": "next",
        "messages": [{
            "id": str(uuid.uuid4()),
            "author": {"role": "user"},
            "content": content,
            "metadata": metadata,
        }],
        "model": "auto",
        "parent_message_id": parent_id,
        "timezone_offset_min": -480,
        "suggestions": [],
        "history_and_training_disabled": False,
        "conversation_mode": {"kind": "primary_assistant"},
        "force_use_sse": True,
    }
    if conv_id:
        body["conversation_id"] = conv_id

    r = creq.post(
        "https://chatgpt.com/backend-api/conversation",
        headers=headers, cookies=COOKIES, json=body,
        impersonate="chrome124", timeout=300, proxies=PROXIES,
    )

    if r.status_code != 200:
        return {"error": f"请求失败 ({r.status_code})"}, conv_id, parent_id

    reply_text = ""
    image_pointers = []
    new_conv_id = conv_id
    new_parent_id = parent_id
    has_image_gen = False

    def extract_from_msg(msg, cid_override=None):
        nonlocal reply_text, new_conv_id, new_parent_id, has_image_gen
        if not isinstance(msg, dict):
            return
        content = msg.get("content", {})
        ct = content.get("content_type", "")
        if ct in ("multimodal_text", "image_asset_pointer"):
            has_image_gen = True
        for part in content.get("parts", []):
            if isinstance(part, str) and part:
                reply_text = part
            elif isinstance(part, dict):
                ap = part.get("asset_pointer", "")
                if ap:
                    fid = ap.split("//")[-1] if "//" in ap else ap
                    image_pointers.append(fid)
                    print(f"[SSE] asset_pointer={ap}", flush=True)
        meta = msg.get("metadata", {})
        if meta.get("image_gen_task_id"):
            has_image_gen = True
        mid = msg.get("id")
        if mid:
            new_parent_id = mid
        if cid_override:
            new_conv_id = cid_override

    print("=" * 60, flush=True)
    print("[SSE] 完整 SSE 流:", flush=True)
    for line in r.text.split("\n"):
        line = line.strip()
        if line:
            print(f"[SSE] {line[:300]}", flush=True)
    print("=" * 60, flush=True)

    for line in r.text.split("\n"):
        line = line.strip()
        if not line.startswith("data: ") or line == "data: [DONE]":
            continue
        try:
            d = json.loads(line[6:])
            cid_evt = d.get("conversation_id")
            if cid_evt:
                new_conv_id = cid_evt
            msg = d.get("message")
            if isinstance(msg, dict):
                extract_from_msg(msg, cid_evt)
            v = d.get("v")
            if isinstance(v, dict):
                vmsg = v.get("message")
                if isinstance(vmsg, dict):
                    extract_from_msg(vmsg, v.get("conversation_id") or cid_evt)
                vcid = v.get("conversation_id")
                if vcid:
                    new_conv_id = vcid
        except:
            pass

    if any(kw in reply_text for kw in ["正在处理图片", "Processing image", "Image created"]):
        has_image_gen = True

    print(f"[INFO] pointers={len(image_pointers)}, img_gen={has_image_gen}, conv={new_conv_id}", flush=True)

    image_urls = []
    for fid in image_pointers:
        dl = get_download_url(fid, new_conv_id)
        if dl:
            image_urls.append(dl)

    if not image_urls and has_image_gen and new_conv_id:
        print("[INFO] 图片异步生成，开始轮询...", flush=True)
        initial_files = set(get_image_from_conversation(new_conv_id))
        print(f"[INFO] 初始文件数: {len(initial_files)}", flush=True)
        for attempt in range(40):
            time.sleep(5)
            current_files = set(get_image_from_conversation(new_conv_id))
            new_files = current_files - initial_files
            print(f"[INFO] #{attempt+1} 当前={len(current_files)} 新增={len(new_files)}", flush=True)
            if new_files:
                for fid in new_files:
                    dl = get_download_url(fid, new_conv_id)
                    if dl:
                        image_urls.append(dl)
                        print(f"[INFO] 拿到图片!", flush=True)
                break

    proxied_urls = [f"/api/image?url={quote(u, safe='')}" for u in image_urls]
    return {
        "text": reply_text,
        "images": proxied_urls,
    }, new_conv_id, new_parent_id


@app.route("/")
def index():
    return HTML_PAGE


@app.route("/api/upload", methods=["POST"])
def api_upload():
    print(f"[API] /api/upload 收到请求, files={list(request.files.keys())}", flush=True)
    f = request.files.get("file")
    if not f:
        print(f"[API] 没有 file 字段", flush=True)
        return jsonify({"error": "no file"}), 400
    file_data = f.read()
    fname = f.filename or "image.png"
    mime = f.mimetype or "image/png"
    print(f"[API] 文件: name={fname} size={len(file_data)} mime={mime}", flush=True)
    result = upload_image_to_chatgpt(file_data, fname, mime)
    if not result:
        return jsonify({"error": "上传失败"}), 500
    print(f"[API] 上传成功: {result}", flush=True)
    return jsonify(result)


@app.route("/api/send", methods=["POST"])
def api_send():
    data = request.get_json()
    user_msg = data.get("message", "").strip()
    image_files = data.get("images", [])

    if not user_msg and not image_files:
        return jsonify({"error": "消息不能为空"}), 400

    result, new_cid, new_pid = send_message_to_chatgpt(
        user_msg,
        conversation_state["conversation_id"],
        conversation_state["parent_message_id"],
        image_file_ids=image_files if image_files else None,
    )
    conversation_state["conversation_id"] = new_cid
    conversation_state["parent_message_id"] = new_pid

    if "error" in result:
        return jsonify(result), 500
    return jsonify(result)


@app.route("/api/new", methods=["POST"])
def api_new():
    conversation_state["conversation_id"] = None
    conversation_state["parent_message_id"] = str(uuid.uuid4())
    return jsonify({"ok": True})


@app.route("/api/image")
def api_image():
    url = request.args.get("url", "")
    if not url:
        return "missing url", 400
    try:
        r = creq.get(
            url, headers=BASE_HEADERS, cookies=COOKIES,
            impersonate="chrome124", timeout=60, proxies=PROXIES,
        )
        if r.status_code == 200:
            ct = r.headers.get("content-type", "image/png")
            return Response(r.content, mimetype=ct)
        return f"upstream {r.status_code}", r.status_code
    except Exception as e:
        return str(e), 500


@app.route("/api/gemini/send", methods=["POST"])
def api_gemini_send():
    data = request.get_json()
    user_msg = data.get("message", "").strip()
    if not user_msg:
        return jsonify({"error": "消息不能为空"}), 400
    if not GEMINI_COOKIES:
        return jsonify({"error": "Gemini cookie 未加载"}), 500
    result = gemini_send_message(user_msg)
    if "error" in result:
        return jsonify(result), 500
    return jsonify(result)


@app.route("/api/gemini/new", methods=["POST"])
def api_gemini_new():
    gemini_state["conversation_id"] = ""
    gemini_state["response_id"] = ""
    gemini_state["choice_id"] = ""
    gemini_state["reqid"] = 100000
    gemini_state["msg_count"] = 0
    gemini_state["at"] = ""
    print("[GEMINI] 已重置会话", flush=True)
    return jsonify({"ok": True})


HTML_PAGE = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>AI Chat</title>
<style>
* { margin: 0; padding: 0; box-sizing: border-box; }

body {
    font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;
    background: #212121;
    color: #e0e0e0;
    height: 100vh;
    display: flex;
    flex-direction: column;
}

.header {
    background: #171717;
    padding: 14px 24px;
    display: flex;
    align-items: center;
    justify-content: space-between;
    border-bottom: 1px solid #333;
    flex-shrink: 0;
}

.header h1 {
    font-size: 18px;
    font-weight: 600;
    color: #fff;
}

.btn-new {
    background: #2e2e2e;
    color: #e0e0e0;
    border: 1px solid #444;
    padding: 8px 16px;
    border-radius: 8px;
    cursor: pointer;
    font-size: 13px;
    transition: background 0.2s;
}
.btn-new:hover { background: #3a3a3a; }

.chat-area {
    flex: 1;
    overflow-y: auto;
    padding: 24px 0;
    scroll-behavior: smooth;
}

.msg-row {
    max-width: 780px;
    margin: 0 auto 20px;
    padding: 0 24px;
    display: flex;
    gap: 16px;
}

.msg-row.user { justify-content: flex-end; }

.avatar {
    width: 36px;
    height: 36px;
    border-radius: 50%;
    flex-shrink: 0;
    display: flex;
    align-items: center;
    justify-content: center;
    font-size: 14px;
    font-weight: 700;
}

.msg-row.assistant .avatar { background: #10a37f; color: #fff; }
.msg-row.user .avatar { background: #5436da; color: #fff; order: 2; }

.bubble {
    max-width: 85%;
    padding: 12px 18px;
    border-radius: 16px;
    line-height: 1.7;
    font-size: 15px;
    white-space: pre-wrap;
    word-break: break-word;
}

.msg-row.user .bubble {
    background: #2e2e2e;
    border-radius: 16px 16px 4px 16px;
}

.msg-row.assistant .bubble {
    background: #2a2a2a;
    border-radius: 16px 16px 16px 4px;
}

.bubble img {
    max-width: 100%;
    border-radius: 12px;
    margin-top: 10px;
    cursor: pointer;
    transition: transform 0.2s;
}
.bubble img:hover { transform: scale(1.02); }

.typing-dot {
    display: inline-flex;
    gap: 4px;
    padding: 4px 0;
}
.typing-dot span {
    width: 8px; height: 8px;
    background: #888;
    border-radius: 50%;
    animation: blink 1.4s infinite both;
}
.typing-dot span:nth-child(2) { animation-delay: 0.2s; }
.typing-dot span:nth-child(3) { animation-delay: 0.4s; }
@keyframes blink {
    0%, 80%, 100% { opacity: 0.3; }
    40% { opacity: 1; }
}

.input-area {
    flex-shrink: 0;
    background: #171717;
    border-top: 1px solid #333;
    padding: 16px 24px;
}

.composer {
    max-width: 780px;
    margin: 0 auto;
    background: #2e2e2e;
    border: 1px solid #444;
    border-radius: 16px;
    overflow: hidden;
    transition: border-color 0.2s;
}
.composer:focus-within { border-color: #10a37f; }

.img-preview-area {
    display: none;
    padding: 10px 12px 4px;
    gap: 8px;
    flex-wrap: wrap;
}
.img-preview-area.has-img { display: flex; }

.img-thumb {
    position: relative;
    width: 64px; height: 64px;
    border-radius: 8px;
    overflow: hidden;
    flex-shrink: 0;
}
.img-thumb img { width: 100%; height: 100%; object-fit: cover; }
.img-thumb .remove-btn {
    position: absolute;
    top: 2px; right: 2px;
    width: 20px; height: 20px;
    background: rgba(0,0,0,0.7);
    color: #fff;
    border: none;
    border-radius: 50%;
    font-size: 12px;
    cursor: pointer;
    display: flex;
    align-items: center;
    justify-content: center;
    line-height: 1;
}

.input-row {
    display: flex;
    align-items: flex-end;
    gap: 8px;
    padding: 8px 12px;
}

.btn-attach {
    background: none;
    border: none;
    color: #888;
    font-size: 22px;
    cursor: pointer;
    padding: 6px;
    border-radius: 8px;
    flex-shrink: 0;
    transition: color 0.2s;
}
.btn-attach:hover { color: #e0e0e0; }

.input-row textarea {
    flex: 1;
    resize: none;
    background: transparent;
    border: none;
    padding: 6px 0;
    color: #e0e0e0;
    font-size: 15px;
    font-family: inherit;
    line-height: 1.5;
    max-height: 120px;
    outline: none;
}
.input-row textarea::placeholder { color: #777; }

.btn-send {
    background: #10a37f;
    color: #fff;
    border: none;
    width: 38px;
    height: 38px;
    border-radius: 10px;
    cursor: pointer;
    font-size: 18px;
    display: flex;
    align-items: center;
    justify-content: center;
    transition: background 0.2s;
    flex-shrink: 0;
}
.btn-send:hover { background: #0d8c6d; }
.btn-send:disabled { background: #444; cursor: not-allowed; }

.status-bar {
    text-align: center;
    font-size: 12px;
    color: #666;
    padding: 4px 0 0;
    max-width: 780px;
    margin: 0 auto;
}

.bubble .user-img-preview { max-width: 200px; border-radius: 8px; margin-bottom: 6px; }

.img-modal {
    display: none;
    position: fixed;
    inset: 0;
    background: rgba(0,0,0,0.85);
    z-index: 1000;
    align-items: center;
    justify-content: center;
    cursor: zoom-out;
}
.img-modal.show { display: flex; }
.img-modal img {
    max-width: 90vw;
    max-height: 90vh;
    border-radius: 8px;
}

.header-left {
    display: flex;
    align-items: center;
    gap: 16px;
}

.tabs {
    display: flex;
    gap: 4px;
}

.tab {
    padding: 6px 16px;
    border-radius: 8px;
    cursor: pointer;
    font-size: 14px;
    color: #888;
    background: transparent;
    border: 1px solid transparent;
    transition: all 0.2s;
}

.tab.active {
    color: #fff;
    background: #2e2e2e;
    border-color: #444;
}

.tab:hover:not(.active) {
    color: #ccc;
}
</style>
</head>
<body>

<div class="header">
    <div class="header-left">
        <h1>AI Chat</h1>
        <div class="tabs">
            <button class="tab active" data-provider="chatgpt" onclick="switchProvider('chatgpt')">ChatGPT</button>
            <button class="tab" data-provider="gemini" onclick="switchProvider('gemini')">Gemini</button>
        </div>
    </div>
    <button class="btn-new" onclick="newChat()">+ 新对话</button>
</div>

<div class="chat-area" id="chatArea">
    <div class="msg-row assistant">
        <div class="avatar">G</div>
        <div class="bubble">你好！有什么可以帮你的？</div>
    </div>
</div>

<div class="input-area">
    <div class="composer" id="composer">
        <div class="img-preview-area" id="imgPreview"></div>
        <div class="input-row">
            <button class="btn-attach" onclick="fileInput.click()" title="上传图片">&#128206;</button>
            <input type="file" id="fileInput" accept="image/*" multiple style="display:none" onchange="handleFiles(this.files)">
            <textarea id="msgInput" rows="1" placeholder="输入消息，可粘贴图片..."
                      onkeydown="handleKey(event)" oninput="autoGrow(this)"></textarea>
            <button class="btn-send" id="btnSend" onclick="sendMsg()">&#10148;</button>
        </div>
    </div>
    <div class="status-bar" id="statusBar"></div>
</div>

<div class="img-modal" id="imgModal" onclick="this.classList.remove('show')">
    <img id="modalImg" src="">
</div>

<script>
const chatArea = document.getElementById('chatArea');
const msgInput = document.getElementById('msgInput');
const btnSend = document.getElementById('btnSend');
const statusBar = document.getElementById('statusBar');
const imgPreview = document.getElementById('imgPreview');
const fileInput = document.getElementById('fileInput');
const btnAttach = document.querySelector('.btn-attach');
let sending = false;
let pendingImages = [];
let currentProvider = 'chatgpt';
const chatHistories = { chatgpt: null, gemini: null };

function switchProvider(provider) {
    if (provider === currentProvider) return;
    chatHistories[currentProvider] = chatArea.innerHTML;
    currentProvider = provider;
    document.querySelectorAll('.tab').forEach(function(t) {
        t.classList.toggle('active', t.dataset.provider === provider);
    });
    if (chatHistories[provider] !== null) {
        chatArea.innerHTML = chatHistories[provider];
    } else {
        chatArea.innerHTML = '';
        const avatar = provider === 'gemini' ? 'G' : 'G';
        addMsg('assistant', '你好！有什么可以帮你的？');
    }
    if (provider === 'gemini') {
        btnAttach.style.display = 'none';
        pendingImages = [];
        renderPreviews();
    } else {
        btnAttach.style.display = '';
    }
    msgInput.focus();
}

function autoGrow(el) {
    el.style.height = 'auto';
    el.style.height = Math.min(el.scrollHeight, 120) + 'px';
}

function handleKey(e) {
    if (e.key === 'Enter' && !e.shiftKey) {
        e.preventDefault();
        sendMsg();
    }
}

function scrollBottom() {
    chatArea.scrollTop = chatArea.scrollHeight;
}

msgInput.addEventListener('paste', function(e) {
    const items = e.clipboardData && e.clipboardData.items;
    if (!items) return;
    for (let i = 0; i < items.length; i++) {
        if (items[i].type.startsWith('image/')) {
            e.preventDefault();
            const file = items[i].getAsFile();
            if (file) addPendingImage(file);
            return;
        }
    }
});

function handleFiles(files) {
    for (let i = 0; i < files.length; i++) {
        if (files[i].type.startsWith('image/')) addPendingImage(files[i]);
    }
    fileInput.value = '';
}

function addPendingImage(file) {
    const reader = new FileReader();
    reader.onload = function(e) {
        const idx = pendingImages.length;
        pendingImages.push({ file: file, dataUrl: e.target.result });
        renderPreviews();
    };
    reader.readAsDataURL(file);
}

function removePendingImage(idx) {
    pendingImages.splice(idx, 1);
    renderPreviews();
}

function renderPreviews() {
    imgPreview.innerHTML = '';
    if (pendingImages.length === 0) {
        imgPreview.classList.remove('has-img');
        return;
    }
    imgPreview.classList.add('has-img');
    pendingImages.forEach(function(item, idx) {
        const thumb = document.createElement('div');
        thumb.className = 'img-thumb';
        thumb.innerHTML = '<img src="' + item.dataUrl + '"><button class="remove-btn" data-idx="' + idx + '">&times;</button>';
        thumb.querySelector('.remove-btn').onclick = function() { removePendingImage(idx); };
        imgPreview.appendChild(thumb);
    });
}

function addMsg(role, content, userImages) {
    const row = document.createElement('div');
    row.className = 'msg-row ' + role;

    const avatar = document.createElement('div');
    avatar.className = 'avatar';
    avatar.textContent = role === 'user' ? '我' : (currentProvider === 'gemini' ? 'G' : 'G');

    const bubble = document.createElement('div');
    bubble.className = 'bubble';

    if (role === 'user' && userImages && userImages.length) {
        userImages.forEach(function(dataUrl) {
            const img = document.createElement('img');
            img.src = dataUrl;
            img.className = 'user-img-preview';
            bubble.appendChild(img);
        });
    }

    if (typeof content === 'string') {
        const p = document.createElement('div');
        p.textContent = content;
        bubble.appendChild(p);
    } else {
        if (content.text) {
            const p = document.createElement('div');
            p.textContent = content.text;
            bubble.appendChild(p);
        }
        if (content.images && content.images.length) {
            content.images.forEach(function(url) {
                const img = document.createElement('img');
                img.src = url;
                img.alt = '生成的图片';
                img.onclick = function(e) {
                    e.stopPropagation();
                    document.getElementById('modalImg').src = url;
                    document.getElementById('imgModal').classList.add('show');
                };
                bubble.appendChild(img);
            });
        }
    }

    row.appendChild(avatar);
    row.appendChild(bubble);
    chatArea.appendChild(row);
    scrollBottom();
    return bubble;
}

function addLoading() {
    const row = document.createElement('div');
    row.className = 'msg-row assistant';
    row.id = 'loadingRow';
    row.innerHTML = '<div class="avatar">G</div><div class="bubble"><div class="typing-dot"><span></span><span></span><span></span></div></div>';
    chatArea.appendChild(row);
    scrollBottom();
}

function removeLoading() {
    const el = document.getElementById('loadingRow');
    if (el) el.remove();
}

async function uploadImage(file) {
    const fd = new FormData();
    fd.append('file', file, file.name || 'image.png');
    const resp = await fetch('/api/upload', { method: 'POST', body: fd });
    if (!resp.ok) return null;
    return await resp.json();
}

async function sendMsg() {
    if (sending) return;
    const text = msgInput.value.trim();
    const imgs = pendingImages.slice();
    if (!text && imgs.length === 0) return;

    sending = true;
    btnSend.disabled = true;
    msgInput.value = '';
    msgInput.style.height = 'auto';

    const previewUrls = imgs.map(function(i) { return i.dataUrl; });
    addMsg('user', text || '(图片)', previewUrls);
    pendingImages = [];
    renderPreviews();

    addLoading();

    let uploadedImgs = [];
    if (imgs.length > 0 && currentProvider === 'chatgpt') {
        statusBar.textContent = '上传图片中...';
        for (let i = 0; i < imgs.length; i++) {
            statusBar.textContent = '上传图片 ' + (i+1) + '/' + imgs.length + '...';
            const result = await uploadImage(imgs[i].file);
            if (result && result.file_id) {
                uploadedImgs.push(result);
            } else {
                removeLoading();
                addMsg('assistant', '图片上传失败');
                statusBar.textContent = '';
                sending = false;
                btnSend.disabled = false;
                return;
            }
        }
    }

    statusBar.textContent = '等待回复...';

    try {
        const payload = { message: text };
        let apiUrl = '/api/send';
        if (currentProvider === 'gemini') {
            apiUrl = '/api/gemini/send';
        } else {
            if (uploadedImgs.length > 0) payload.images = uploadedImgs;
        }
        const resp = await fetch(apiUrl, {
            method: 'POST',
            headers: {'Content-Type': 'application/json'},
            body: JSON.stringify(payload),
        });
        removeLoading();

        if (!resp.ok) {
            const err = await resp.json();
            addMsg('assistant', (err.error || '请求失败'));
            statusBar.textContent = '出错了';
        } else {
            const data = await resp.json();
            addMsg('assistant', data);
            statusBar.textContent = '';
        }
    } catch (e) {
        removeLoading();
        addMsg('assistant', '网络错误: ' + e.message);
        statusBar.textContent = '连接失败';
    }

    sending = false;
    btnSend.disabled = false;
    msgInput.focus();
}

async function newChat() {
    const url = currentProvider === 'gemini' ? '/api/gemini/new' : '/api/new';
    await fetch(url, {method: 'POST'});
    chatArea.innerHTML = '';
    pendingImages = [];
    renderPreviews();
    addMsg('assistant', '已开始新对话，有什么可以帮你的？');
    statusBar.textContent = '';
}

document.addEventListener('dragover', function(e) { e.preventDefault(); });
document.addEventListener('drop', function(e) {
    e.preventDefault();
    if (e.dataTransfer && e.dataTransfer.files) handleFiles(e.dataTransfer.files);
});

msgInput.focus();
</script>
</body>
</html>"""

if __name__ == "__main__":
    print("=" * 50)
    print("  AI Chat 已启动 (ChatGPT + Gemini)")
    print("  打开浏览器访问: http://127.0.0.1:5000")
    print("=" * 50)
    app.run(host="127.0.0.1", port=5000, debug=False)
