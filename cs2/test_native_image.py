"""测试 chat2api 新加的 /v1/native/image 浏览器重放生图路径。

用法：  python test_native_image.py "生成一张老师上课的图片"
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import httpx

PROMPT_DEFAULT = "生成一张老师在教室里给小朋友上数学课的写实照片"
ENDPOINT = "http://127.0.0.1:5005/v1/native/image"
TOKEN_FILE = Path(__file__).parent / "webtoapi" / "data" / "token.txt"


def read_first_token() -> str:
    """优先挑 JWT (eyJ 开头) 作为 chat2api 的 Bearer；退化到任意非空行。"""
    candidates: list[str] = []
    for raw in TOKEN_FILE.read_text(encoding="utf-8").splitlines():
        s = raw.strip()
        if s and not s.startswith("#"):
            candidates.append(s)
    for s in candidates:
        if s.startswith("eyJ"):
            return s
    if candidates:
        return candidates[0]
    raise SystemExit(f"no token found in {TOKEN_FILE}")


def main() -> None:
    prompt = sys.argv[1] if len(sys.argv) > 1 else PROMPT_DEFAULT
    token = read_first_token()
    print(f"prompt = {prompt!r}")
    print(f"token  = {token[:20]}...{token[-10:]}")
    print(f"POST   {ENDPOINT}")
    with httpx.Client(timeout=180.0) as c:
        r = c.post(
            ENDPOINT,
            headers={
                "Authorization": f"Bearer {token}",
                "Content-Type": "application/json; charset=utf-8",
            },
            content=json.dumps({"prompt": prompt}, ensure_ascii=False).encode("utf-8"),
        )
    print(f"HTTP   {r.status_code}")
    try:
        data = r.json()
    except Exception:
        print(r.text)
        return
    print(json.dumps(data, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
