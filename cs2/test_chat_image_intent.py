"""测试 /v1/chat/completions 里的画图意图自动路由。

发送一条普通聊天请求，但 content 是"画 xxx" —— chat2api 应该识别为图片意图，
自动走 native_image 拿到真实 DALL-E 图，再包成标准 ChatCompletion 返回。

用法:
    python test_chat_image_intent.py
    python test_chat_image_intent.py stream   # 测流式
    python test_chat_image_intent.py "画一只橘猫"
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import httpx

PROMPT_DEFAULT = "生成一张老师在教室里给小朋友上数学课的写实照片"
ENDPOINT = "http://127.0.0.1:5005/v1/chat/completions"
TOKEN_FILE = Path(__file__).parent / "webtoapi" / "data" / "token.txt"


def read_jwt() -> str:
    """优先用 token.txt 里**最后一个** JWT —— 一般就是用户最新添加的号。"""
    tokens = [s.strip() for s in TOKEN_FILE.read_text(encoding="utf-8").splitlines()
              if s.strip().startswith("eyJ")]
    if not tokens:
        raise SystemExit(f"no JWT found in {TOKEN_FILE}")
    return tokens[-1]


def main() -> None:
    prompt = PROMPT_DEFAULT
    stream = False
    for a in sys.argv[1:]:
        if a == "stream":
            stream = True
        else:
            prompt = a

    token = read_jwt()
    body = {
        "model": "gpt-4o",
        "messages": [{"role": "user", "content": prompt}],
        "stream": stream,
    }
    print(f"POST   {ENDPOINT}")
    print(f"prompt = {prompt!r}")
    print(f"stream = {stream}")
    print(f"token  = {token[:20]}...{token[-10:]}")

    with httpx.Client(timeout=300.0) as c:
        if stream:
            with c.stream(
                "POST",
                ENDPOINT,
                headers={
                    "Authorization": f"Bearer {token}",
                    "Content-Type": "application/json; charset=utf-8",
                },
                content=json.dumps(body, ensure_ascii=False).encode("utf-8"),
            ) as r:
                print(f"HTTP   {r.status_code}")
                for line in r.iter_lines():
                    if line:
                        print(line)
        else:
            r = c.post(
                ENDPOINT,
                headers={
                    "Authorization": f"Bearer {token}",
                    "Content-Type": "application/json; charset=utf-8",
                },
                content=json.dumps(body, ensure_ascii=False).encode("utf-8"),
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
