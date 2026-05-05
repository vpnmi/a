"""
[仅测 OpenAI Platform API 额度] 不是 web2api / 浏览器 Cookie 链路。
若你要测本机 chat2api，请用 test_web2api_chat.py。

Standalone test: send one chat message using the ChatGPT web session JSON
(from GET https://chatgpt.com/api/auth/session).

Usage:
  1. Save the full JSON response to a file (default name: chatgpt_session.json in cwd).
  2. Run: python test_openai_session_file.py [path/to/session.json]

Env:
  OPENAI_CHAT_MODEL  default gpt-4o-mini
  CHATGPT_SESSION_JSON  default path if no argv

Does not use token_manager / chat2api / Docker.
"""
from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.request
from typing import Any


def _load_session(path: str) -> dict[str, Any]:
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def main() -> int:
    path = os.environ.get("CHATGPT_SESSION_JSON", "chatgpt_session.json")
    if len(sys.argv) > 1:
        path = sys.argv[1]
    if not os.path.isfile(path):
        print(f"ERROR: file not found: {path}")
        print("Save your /api/auth/session JSON to this path, then run again.")
        return 2

    data = _load_session(path)
    token = data.get("accessToken")
    if not token or not isinstance(token, str):
        print("ERROR: JSON must contain a string field 'accessToken'.")
        return 2

    model = os.environ.get("OPENAI_CHAT_MODEL", "gpt-4o-mini")
    body = json.dumps(
        {
            "model": model,
            "messages": [
                {"role": "user", "content": "Reply with exactly: OK_SESSION_FILE_TEST"}
            ],
            "max_tokens": 64,
        }
    ).encode("utf-8")

    req = urllib.request.Request(
        "https://api.openai.com/v1/chat/completions",
        data=body,
        method="POST",
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        },
    )

    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as e:
        err_body = e.read().decode("utf-8", errors="replace")
        print(f"HTTP {e.code} from api.openai.com")
        print(err_body[:2000])
        return 1
    except OSError as e:
        print(f"Request failed: {e}")
        return 1

    try:
        out = json.loads(raw)
    except json.JSONDecodeError:
        print("Non-JSON response:")
        print(raw[:2000])
        return 1

    try:
        text = out["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError):
        print("Unexpected response shape:")
        print(json.dumps(out, ensure_ascii=False)[:2000])
        return 1

    print("SUCCESS — model replied:")
    print(text.strip())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
