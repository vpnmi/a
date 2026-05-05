#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
从浏览器复制的「整段 Cookie」里，提取 Clove / Claude.ai 网页反代常用字段，
输出为一行可粘贴到 Clove「饼干」里的格式。

用法:
  python extract_claude_cookie.py cookie.txt
  type cookie.txt | python extract_claude_cookie.py
  python extract_claude_cookie.py   # 然后粘贴，空行结束 (Windows Ctrl+Z 回车)

仅要 sessionKey 一行时:
  python extract_claude_cookie.py -m cookie.txt
"""

from __future__ import annotations

import argparse
import sys

# 会话、路由、设备/组织、Cloudflare 等与 claude.ai 请求常见相关键（顺序固定）
# （已排除 _fbp、ajs_*、intercom-* 等追踪/客服类；可自行增删）
KEEP_KEYS_ORDER = (
    "sessionKey",
    "sessionKeyLC",
    "routingHint",
    "anthropic-device-id",
    "lastActiveOrg",
    "__ssid",
    "CH-prefers-color-scheme",
    "activitySessionId",
    "g_state",
    "cf_clearance",
    "__cf_bm",
    "_cfuvid",
)
KEEP_KEYS = frozenset(KEEP_KEYS_ORDER)


def parse_cookie_string(raw: str) -> list[tuple[str, str]]:
    raw = raw.strip().replace("\r\n", "\n").replace("\r", "\n")
    raw = " ".join(raw.splitlines())
    pairs: list[tuple[str, str]] = []
    for segment in raw.split(";"):
        segment = segment.strip()
        if not segment or "=" not in segment:
            continue
        name, value = segment.split("=", 1)
        pairs.append((name.strip(), value.strip()))
    return pairs


def filter_cookies(pairs: list[tuple[str, str]], minimal: bool) -> list[tuple[str, str]]:
    if minimal:
        return [(k, v) for k, v in pairs if k == "sessionKey"]
    seen: dict[str, str] = {}
    for k, v in pairs:
        if k in KEEP_KEYS:
            seen[k] = v
    return [(k, seen[k]) for k in KEEP_KEYS_ORDER if k in seen]


def format_cookie_line(pairs: list[tuple[str, str]]) -> str:
    return "; ".join(f"{k}={v}" for k, v in pairs)


def read_input(path: str | None) -> str:
    if path:
        with open(path, encoding="utf-8") as f:
            return f.read()
    data = sys.stdin.read()
    if data.strip():
        return data
    print(
        "请粘贴整段 Cookie，输入结束后 Windows 按 Ctrl+Z 再回车；或: python extract_claude_cookie.py cookie.txt",
        file=sys.stderr,
    )
    return ""


def main() -> None:
    parser = argparse.ArgumentParser(
        description="从完整浏览器 Cookie 中提取 Clove 常用字段（一行输出）"
    )
    parser.add_argument(
        "input_file",
        nargs="?",
        help="含 Cookie 的文本文件；省略则从标准输入读取",
    )
    parser.add_argument(
        "-m",
        "--minimal",
        action="store_true",
        help="仅保留 sessionKey（最小一行）",
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help="缺少 sessionKey 时退出码 1",
    )
    parser.add_argument(
        "-q",
        "--quiet",
        action="store_true",
        help="不在 stderr 打印统计信息",
    )
    args = parser.parse_args()

    raw = read_input(args.input_file)
    if not raw.strip():
        sys.exit(1)

    pairs = parse_cookie_string(raw)
    filtered = filter_cookies(pairs, args.minimal)

    if args.strict and not any(k == "sessionKey" for k, _ in filtered):
        print("错误：未找到 sessionKey", file=sys.stderr)
        sys.exit(1)

    print(format_cookie_line(filtered))

    if not args.quiet:
        kept_names = {k for k, _ in filtered}
        dropped_n = sum(1 for k, _ in pairs if k not in kept_names)
        print(
            f"# stderr: 分段数 {len(pairs)}，保留键 {len(filtered)}，未纳入白名单约 {dropped_n} 段",
            file=sys.stderr,
        )


if __name__ == "__main__":
    main()
