#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
将 Bootstrap / Font Awesome / Bootstrap Icons 拉到 wbweb/vendor/，供 HTML 同源引用（不依赖 CDN）。

用法（在任意目录执行均可）：
  python path/to/wb/wbweb/vendor/fetch_vendor_assets.py

或：
  cd wb/wbweb && python vendor/fetch_vendor_assets.py
"""
from __future__ import annotations

import os
import ssl
import sys
import urllib.request

# 与本文件同目录的 vendor 根 = wbweb/vendor
_HERE = os.path.dirname(os.path.abspath(__file__))
_VENDOR_ROOT = _HERE

# (相对 vendor 根的路径, [URL 候选，依次尝试])
ASSETS: list[tuple[str, list[str]]] = [
    (
        "bootstrap/css/bootstrap.min.css",
        [
            "https://cdn.jsdelivr.net/npm/bootstrap@5.3.3/dist/css/bootstrap.min.css",
            "https://unpkg.com/bootstrap@5.3.3/dist/css/bootstrap.min.css",
        ],
    ),
    (
        "bootstrap/js/bootstrap.bundle.min.js",
        [
            "https://cdn.jsdelivr.net/npm/bootstrap@5.3.3/dist/js/bootstrap.bundle.min.js",
            "https://unpkg.com/bootstrap@5.3.3/dist/js/bootstrap.bundle.min.js",
        ],
    ),
    (
        "font-awesome/css/font-awesome.min.css",
        [
            "https://cdn.jsdelivr.net/npm/font-awesome@4.7.0/css/font-awesome.min.css",
            "https://unpkg.com/font-awesome@4.7.0/css/font-awesome.min.css",
            "https://cdn.bootcdn.net/ajax/libs/font-awesome/4.7.0/css/font-awesome.min.css",
        ],
    ),
    (
        "font-awesome/fonts/fontawesome-webfont.woff2",
        [
            "https://cdn.jsdelivr.net/npm/font-awesome@4.7.0/fonts/fontawesome-webfont.woff2",
            "https://unpkg.com/font-awesome@4.7.0/fonts/fontawesome-webfont.woff2",
            "https://cdn.bootcdn.net/ajax/libs/font-awesome/4.7.0/fonts/fontawesome-webfont.woff2",
        ],
    ),
    (
        "font-awesome/fonts/fontawesome-webfont.woff",
        [
            "https://cdn.jsdelivr.net/npm/font-awesome@4.7.0/fonts/fontawesome-webfont.woff",
            "https://unpkg.com/font-awesome@4.7.0/fonts/fontawesome-webfont.woff",
            "https://cdn.bootcdn.net/ajax/libs/font-awesome/4.7.0/fonts/fontawesome-webfont.woff",
        ],
    ),
    (
        "font-awesome/fonts/fontawesome-webfont.ttf",
        [
            "https://cdn.jsdelivr.net/npm/font-awesome@4.7.0/fonts/fontawesome-webfont.ttf",
            "https://unpkg.com/font-awesome@4.7.0/fonts/fontawesome-webfont.ttf",
            "https://cdn.bootcdn.net/ajax/libs/font-awesome/4.7.0/fonts/fontawesome-webfont.ttf",
        ],
    ),
    (
        "bootstrap-icons/font/bootstrap-icons.min.css",
        [
            "https://cdn.jsdelivr.net/npm/bootstrap-icons@1.11.3/font/bootstrap-icons.min.css",
            "https://unpkg.com/bootstrap-icons@1.11.3/font/bootstrap-icons.min.css",
        ],
    ),
    (
        "bootstrap-icons/font/fonts/bootstrap-icons.woff2",
        [
            "https://cdn.jsdelivr.net/npm/bootstrap-icons@1.11.3/font/fonts/bootstrap-icons.woff2",
            "https://unpkg.com/bootstrap-icons@1.11.3/font/fonts/bootstrap-icons.woff2",
        ],
    ),
    (
        "echarts/echarts.min.js",
        [
            "https://cdn.jsdelivr.net/npm/echarts@5.5.1/dist/echarts.min.js",
            "https://unpkg.com/echarts@5.5.1/dist/echarts.min.js",
            "https://cdn.bootcdn.net/ajax/libs/echarts/5.5.1/echarts.min.js",
        ],
    ),
]


def _download_one(urls: list[str], out: str, ctx: ssl.SSLContext) -> None:
    last: Exception | None = None
    for url in urls:
        try:
            print("GET", url)
            req = urllib.request.Request(url, headers={"User-Agent": "wb-vendor-fetch/1"})
            with urllib.request.urlopen(req, context=ctx, timeout=120) as r:
                data = r.read()
            with open(out, "wb") as f:
                f.write(data)
            print(" ->", out, len(data), "bytes")
            return
        except Exception as e:
            last = e
            print("  fail:", e)
    raise RuntimeError(f"全部镜像失败: {out}") from last


def main() -> int:
    ctx = ssl.create_default_context()
    for rel, urls in ASSETS:
        out = os.path.join(_VENDOR_ROOT, rel.replace("/", os.sep))
        os.makedirs(os.path.dirname(out), exist_ok=True)
        _download_one(urls, out, ctx)
    print("完成。")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as e:
        print("失败:", e, file=sys.stderr)
        raise SystemExit(1)
