"""纯文字 chat completions 测试（确认统一浏览器重放路径对纯文字请求够快）。"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import httpx

ENDPOINT = "http://127.0.0.1:5005/v1/chat/completions"
TOKEN_FILE = Path(__file__).parent / "webtoapi" / "data" / "token.txt"


def read_jwt() -> str:
    tokens = [s.strip() for s in TOKEN_FILE.read_text(encoding="utf-8").splitlines()
              if s.strip().startswith("eyJ")]
    if not tokens:
        raise SystemExit("no JWT")
    return tokens[-1]


def main():
    prompt = sys.argv[1] if len(sys.argv) > 1 else "用一句话告诉我勾股定理是什么。"
    token = read_jwt()
    body = {
        "model": "gpt-4o",
        "messages": [{"role": "user", "content": prompt}],
        "stream": False,
    }
    print(f"prompt = {prompt!r}")
    t0 = time.time()
    with httpx.Client(timeout=120.0) as c:
        r = c.post(
            ENDPOINT,
            headers={
                "Authorization": f"Bearer {token}",
                "Content-Type": "application/json; charset=utf-8",
            },
            content=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        )
    elapsed = time.time() - t0
    print(f"HTTP {r.status_code}  elapsed {elapsed:.1f}s")
    try:
        data = r.json()
        content = data["choices"][0]["message"]["content"]
        print(f"--- content ---\n{content}")
    except Exception:
        print(r.text)


if __name__ == "__main__":
    main()
