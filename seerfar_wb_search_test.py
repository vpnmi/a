import argparse
import json
import os
import re
from dataclasses import dataclass
from typing import Any, Dict, Optional, Tuple

import requests


SEARCH_URL_KEYWORDS = [
    "/product-report/browserPlugin/product/wb/search",
]


def _read_text(path: str) -> str:
    with open(path, "r", encoding="utf-8", errors="ignore") as f:
        return f.read()


def _extract_authorization(text: str) -> Optional[str]:
    m = re.search(r"(?im)^authorization:\s*(.+)$", text)
    if not m:
        return None
    return m.group(1).strip()


def _extract_first_json_object(text: str) -> Dict[str, Any]:
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("未找到 JSON body（{ ... }）")
    js = text[start : end + 1]
    return json.loads(js)


def _find_seerfar_search_authorization_and_body_from_capture(capture_path: str) -> Tuple[str, Dict[str, Any]]:
    text = _read_text(capture_path)
    # 如果抓包里不是 search 接口，也可能仍能解析到 token，但不做强校验
    auth = _extract_authorization(text)
    if not auth:
        raise ValueError("抓包文件中未找到 Authorization 头（Bearer token）")
    body = _extract_first_json_object(text)
    return auth, body


def _build_search_body(sku: int) -> Dict[str, Any]:
    # 复刻抓包里 product/wb/search 的请求结构
    return {
        "skus": [sku],
        "page": {"pageNumber": 1, "pageSize": 1, "orders": []},
        "includeFbs": True,
    }


@dataclass
class SearchResultSummary:
    sku: Any
    title: str
    upTime: Any
    upDays: Any
    upMonths: Any
    fulfillment: Any
    stock: Any
    price: Any
    sales: Any
    revenue: Any
    grossMargin: Any


def _summarize_record(rec: Dict[str, Any]) -> SearchResultSummary:
    return SearchResultSummary(
        sku=rec.get("sku"),
        title=str(rec.get("title") or ""),
        upTime=rec.get("upTime"),
        upDays=rec.get("upDays"),
        upMonths=rec.get("upMonths"),
        fulfillment=rec.get("fulfillment"),
        stock=rec.get("stock"),
        price=rec.get("price"),
        sales=rec.get("sales"),
        revenue=rec.get("revenue"),
        grossMargin=rec.get("grossMargin"),
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="seerfar product/wb/search 带 token 测试（抓包提取 Authorization）")
    parser.add_argument("--sku", type=int, required=True, help="WB nmID（seerfar 这边的 sku）")
    parser.add_argument(
        "--capture",
        type=str,
        default=r"c:\Users\li\Desktop\zhuabao\wb2_extracted\raw\130_c.txt",
        help="Fiddler 的 *_c.txt 抓包文件，用于提取 Authorization Bearer（用于获取临时 token）",
    )
    parser.add_argument(
        "--token-env",
        type=str,
        default="SEERFAR_BEARER_TOKEN",
        help="也可以从环境变量读取 Bearer token（不提供抓包时可用）",
    )
    args = parser.parse_args()

    token = os.environ.get(args.token_env)
    if token:
        authorization = token.strip()
    else:
        authorization, _captured_body = _find_seerfar_search_authorization_and_body_from_capture(args.capture)

    url = "https://www.seerfar.cn/product-report/browserPlugin/product/wb/search"
    headers = {
        "Authorization": authorization,
        "Content-Type": "application/json",
        "Origin": "https://www.seerfar.cn",
        "Referer": "https://www.seerfar.cn/",
        "User-Agent": "Mozilla/5.0",
    }
    body = _build_search_body(args.sku)

    resp = requests.post(url, headers=headers, json=body, timeout=30)
    print("HTTP", resp.status_code, "content-type:", resp.headers.get("content-type"))

    data = resp.json()
    recs = data.get("data", {}).get("records")
    if not isinstance(recs, list) or not recs:
        print("未返回 records。返回结构（截断）：", json.dumps(data, ensure_ascii=False)[:600])
        return

    s = _summarize_record(recs[0])
    print("sku:", s.sku)
    print("title:", s.title[:120])
    print("upTime:", s.upTime, "upDays:", s.upDays, "upMonths:", s.upMonths)
    print("fulfillment:", s.fulfillment)
    print("stock:", s.stock)
    print("price:", s.price, "sales:", s.sales, "revenue:", s.revenue, "grossMargin:", s.grossMargin)


if __name__ == "__main__":
    main()

