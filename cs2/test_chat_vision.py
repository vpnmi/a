"""发送一条 user message 携带本地图片（data URI），验证 gpt-5-3 能看图回答。"""
from __future__ import annotations

import base64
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
        raise SystemExit("no JWT in token.txt")
    return tokens[-1]


def main() -> None:
    img_path = Path(sys.argv[1]) if len(sys.argv) > 1 else None
    if not img_path or not img_path.exists():
        raise SystemExit("usage: python test_chat_vision.py <image_path> [prompt]")
    prompt = sys.argv[2] if len(sys.argv) > 2 else "这张图里的是什么东西？"

    mime = "image/png" if img_path.suffix.lower() == ".png" else "image/jpeg"
    b64 = base64.b64encode(img_path.read_bytes()).decode("ascii")
    data_uri = f"data:{mime};base64,{b64}"

    body = {
        "model": "gpt-4o",
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": prompt},
                    {"type": "image_url", "image_url": {"url": data_uri}},
                ],
            }
        ],
        "stream": False,
    }
    token = read_jwt()
    print(f"prompt = {prompt!r}  image = {img_path.name} ({len(b64)//1024} KB b64)")
    t0 = time.time()
    with httpx.Client(timeout=180.0) as c:
        r = c.post(
            ENDPOINT,
            headers={
                "Authorization": f"Bearer {token}",
                "Content-Type": "application/json; charset=utf-8",
            },
            content=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        )
    print(f"HTTP {r.status_code}  elapsed {time.time()-t0:.1f}s")
    try:
        data = r.json()
        print("--- content ---")
        print(data["choices"][0]["message"]["content"])
    except Exception:
        print(r.text[:1500])


if __name__ == "__main__":
    main()
