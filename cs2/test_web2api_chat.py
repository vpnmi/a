"""
Web2API 模式自检：请求本机 chat2api（与浏览器同一条链路），不调 OpenAI Platform 计费 API。

前置：Docker 里 chat2api 已启动，宿主机映射 5005（或改环境变量）。

把从浏览器复制的整段 Cookie 字符串（与 token_manager / webtoapi 里填的相同）
保存到文件：gpt_web_cookie.txt（UTF-8，一行即可）

用法:
  set CHAT2API_BASE=http://127.0.0.1:5005
  python test_web2api_chat.py
  python test_web2api_chat.py C:\\path\\to\\cookie.txt

环境变量:
  CHAT2API_BASE   默认 http://127.0.0.1:5005
  GPT_COOKIE_FILE 默认 gpt_web_cookie.txt（相对当前目录）
"""
from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.request


def main() -> int:
    base = os.environ.get("CHAT2API_BASE", "http://127.0.0.1:5005").rstrip("/")
    url = f"{base}/v1/chat/completions"
    path = (
        sys.argv[1]
        if len(sys.argv) > 1
        else os.environ.get("GPT_COOKIE_FILE", "gpt_web_cookie.txt")
    )
    if not os.path.isfile(path):
        print(f"ERROR: 找不到 Cookie 文件: {path}")
        print("请把浏览器里整段 GPT Cookie 字符串保存为该文件（与 web2api 里用的一致）。")
        return 2
    with open(path, "r", encoding="utf-8") as f:
        cookie = f.read().strip()
    if not cookie:
        print("ERROR: Cookie 文件为空")
        return 2

    body = json.dumps(
        {
            "model": "gpt-4o-mini",
            "messages": [{"role": "user", "content": "只回复一个词：OK"}],
            "stream": False,
        }
    ).encode("utf-8")

    req = urllib.request.Request(
        url,
        data=body,
        method="POST",
        headers={
            "Authorization": f"Bearer {cookie}",
            "Content-Type": "application/json",
        },
    )

    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as e:
        err = e.read().decode("utf-8", errors="replace")
        print(f"HTTP {e.code} {url}")
        print(err[:3000])
        return 1
    except OSError as e:
        print(f"连接失败 ({url}): {e}")
        print("确认 chat2api 容器已运行且端口已映射到本机。")
        return 1

    try:
        out = json.loads(raw)
    except json.JSONDecodeError:
        print("非 JSON 响应:")
        print(raw[:2000])
        return 1

    if "error" in out:
        print("接口返回 error:")
        print(json.dumps(out, ensure_ascii=False)[:2000])
        return 1

    try:
        text = out["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError):
        print(json.dumps(out, ensure_ascii=False)[:2000])
        return 1

    print("SUCCESS (web2api / 网页链路)")
    print(text.strip())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
