# -*- coding: utf-8 -*-
"""临时脚本：从整页 HTML 统计 SKU 价格组合数量，不依赖 PyQt6。"""
import json
import re
import sys

def _extract_json_after_key(html: str, key: str, bracket_char: str = "{"):
    idx = html.find(key)
    if idx == -1:
        return None
    close_char = "}" if bracket_char == "{" else "]"
    idx = html.find(bracket_char, idx)
    if idx == -1:
        return None
    start = idx
    depth = 0
    i = idx
    in_string = False
    escape = False
    quote_char = None
    while i < len(html):
        c = html[i]
        if escape:
            escape = False
            i += 1
            continue
        if in_string:
            if c == "\\":
                escape = True
            elif c == quote_char:
                in_string = False
            i += 1
            continue
        if c in ('"', "'"):
            in_string = True
            quote_char = c
            i += 1
            continue
        if c == bracket_char:
            depth += 1
        elif c == close_char:
            depth -= 1
            if depth == 0:
                return html[start : i + 1]
        i += 1
    return None

def count_sku_in_html(html: str):
    count = 0
    # 1) skuInfoMap 对象
    raw = _extract_json_after_key(html, '"skuInfoMap"', "{")
    if raw:
        try:
            data = json.loads(raw)
            if isinstance(data, dict):
                count = len(data)
                return count, "skuInfoMap"
        except Exception:
            pass
    # 2) skuMap 数组
    raw = _extract_json_after_key(html, '"skuMap"', "[")
    if raw:
        try:
            arr = json.loads(raw)
            if isinstance(arr, list):
                count = len(arr)
                return count, "skuMap"
        except Exception:
            pass
    return 0, None

if __name__ == "__main__":
    path = sys.argv[1] if len(sys.argv) > 1 else r"1688_collected/1688_详情_整页_20260313_213937/974353838591_整页.html"
    with open(path, "r", encoding="utf-8") as f:
        html = f.read()
    n, source = count_sku_in_html(html)
    print(f"SKU 价格组合数量: {n}")
    if source:
        print(f"数据来源: {source}")
