"""淘宝卖家中心 — 出售中商品 API 包装。

复用已验证可用的 mtop API:
    mtop.taobao.qianniu.cs.item.recommend.item.search   v1.0  POST

这个 API 是千牛 chat 邀请下单 panel 用的店铺商品搜索接口,实证可用,
返回结构包含完整 SKU 列表(价格 / 库存 / propsName)。

CLI:
  python tools/qn_taobao_products.py list --page 1 --size 20
  python tools/qn_taobao_products.py list --q 关键词
  python tools/qn_taobao_products.py list --raw    # 看原始 mtop 响应,便于调试
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from qn_mtop import MtopClient, parse_cookies_from_http_text


API     = "mtop.taobao.qianniu.cs.item.recommend.item.search"
VERSION = "1.0"


# ---------- 调 API ----------

def _call_search(client: MtopClient, *, page: int, page_size: int,
                 keyword: str = "", sort_key: str = "sold",
                 desc: bool = True) -> dict:
    """POST mtop.taobao.qianniu.cs.item.recommend.item.search。
    返回原始 mtop JSON。"""
    if not client.h5_tk_token:
        raise RuntimeError("Cookie _m_h5_tk 缺失,无法签名(cookie 失效?重新粘 cookie)")
    payload = {
        "pageSize": page_size,
        "pageNo":   page,
        "keyWord":  keyword,
        "sortKey":  sort_key,
        "desc":     desc,
        "type":     0,
        "queryGift": False,
        "isExcludeSkuStatus": True,
    }
    return client.call(API, payload, version=VERSION, method="POST")


# ---------- 抽响应 ----------

def _flatten_products(raw: dict) -> tuple[list[dict], int, str]:
    """从 mtop 响应里抠出商品数组。返回 (products, total, err_str)。
    err_str 非空 = 失败原因(把 mtop ret 里的错误码透出来,便于排错)。"""
    if not isinstance(raw, dict):
        return [], 0, "响应不是 dict"
    ret = raw.get("ret") or []
    is_ok = any("SUCCESS" in str(r) for r in ret)
    if not is_ok:
        return [], 0, " | ".join(str(r) for r in ret) or "响应无 ret 字段"
    data = raw.get("data") or {}
    # qn cs.item.recommend.item.search 实证响应:data.data = list[item]
    candidates = [
        data.get("data"),
        data.get("itemList"),
        data.get("list"),
        data.get("rows"),
    ]
    products = next((c for c in candidates if isinstance(c, list)), [])
    total = (data.get("total") or data.get("totalCount") or
              (data.get("pagination") or {}).get("total") or len(products))
    try:
        total = int(total)
    except Exception:
        total = len(products)
    return products, total, ""


# ---------- 字段抽取 ----------

ITEM_ID_RE = re.compile(r'(\d{10,})')   # 10+ 位数字 = 商品 ID

def _extract_item_id(item: dict) -> str | None:
    for k in ("itemId", "id", "numIid", "auctionId", "productId"):
        v = item.get(k)
        if v and str(v).isdigit() and len(str(v)) >= 10:
            return str(v)
    for k in ("detailUrl", "url", "itemUrl", "link", "pic"):
        u = item.get(k)
        if u:
            m = ITEM_ID_RE.search(str(u))
            if m:
                return m.group(1)
    return None


def _extract_field(item: dict, candidates: tuple) -> str:
    for k in candidates:
        v = item.get(k)
        if v not in (None, "", []):
            return str(v).strip()
    return ""


def normalize_product(raw_item: dict) -> dict:
    """把 mtop 返回的 raw 商品对象规整成统一 schema。
    skus 单独保留,因为这个 API 返回完整 SKU 数组。"""
    iid = _extract_item_id(raw_item)
    skus = raw_item.get("skus") or []
    # 库存 = 所有 sku quantity 总和
    total_stock = ""
    if skus:
        try:
            total_stock = str(sum(int(s.get("quantity") or 0) for s in skus))
        except Exception:
            total_stock = ""
    # 价格:优先 item 级,其次最低 SKU 价
    price = _extract_field(raw_item, ("price", "salePrice", "reservePrice", "currentPrice"))
    if not price and skus:
        try:
            price = str(min(float(s.get("price") or 1e18) for s in skus))
        except Exception:
            price = ""
    return {
        "item_id": iid,
        "title":   _extract_field(raw_item, ("title", "name", "itemName", "auctionTitle")),
        "price":   price,
        "stock":   total_stock or _extract_field(raw_item, ("stock", "quantity", "inventory")),
        "image":   _extract_field(raw_item, ("pic", "image", "imageUrl", "picUrl")),
        "url":     (_extract_field(raw_item, ("detailUrl", "url", "itemUrl", "link"))
                    or (f"https://item.taobao.com/item.htm?id={iid}" if iid else "")),
        "skus":    skus,
        "raw":     raw_item,
    }


# ---------- 高级 API ----------

def list_on_sale(cookie_text: str, *, page: int = 1, page_size: int = 20,
                   keyword: str = "", tab: str = "on_sale") -> dict:
    """主入口:列出店铺出售中商品。

    注意:cs.item.recommend.item.search 默认就是返回出售中商品(在售 SKU),
    没有 sold_out / for_sale tab 概念;tab 参数保留但实际忽略。

    返回:
      {
        "ok": True/False,
        "total": int,
        "products": [{item_id, title, price, stock, image, url, skus, raw}, ...],
        "raw": <原始 mtop 响应>,
        "error": "..."   # ok=False 时
      }
    """
    try:
        cookies = parse_cookies_from_http_text(cookie_text)
    except Exception as e:
        return {"ok": False, "error": f"cookie 解析失败: {e}", "products": [], "total": 0}
    if not cookies:
        return {"ok": False, "error": "cookie 文本里没解析到任何 key=value",
                "products": [], "total": 0}
    if not cookies.get("_m_h5_tk"):
        return {"ok": False,
                "error": "cookie 里缺 _m_h5_tk(mtop 签名 token)。请重粘从 .taobao.com 域抓的 cookie,而不是只从 qn.taobao.com 后台抓",
                "products": [], "total": 0}
    client = MtopClient(cookies)
    try:
        raw = _call_search(client, page=page, page_size=page_size, keyword=keyword)
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}",
                "products": [], "total": 0}
    products_raw, total, err = _flatten_products(raw)
    if err:
        return {"ok": False, "error": err, "raw": raw, "products": [], "total": 0}
    products = [normalize_product(it) for it in products_raw]
    return {
        "ok": True,
        "total": total,
        "products": products,
        "raw": raw,
    }


# ---------- CLI ----------

def _read_cookie_from_config(shop: str | None = None) -> str:
    cfg_path = Path(__file__).resolve().parent.parent / "data" / "qn_sidebar_qt.json"
    if not cfg_path.exists():
        return ""
    try:
        cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
        shops = cfg.get("shops", {}) or {}
        if shop and shop in shops:
            return shops[shop].get("cookie_text", "") or ""
        for name, sc in shops.items():
            ct = sc.get("cookie_text", "")
            if ct:
                return ct
    except Exception:
        pass
    return ""


def _cli_main():
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(prog="qn_taobao_products")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sp = sub.add_parser("list", help="列出商品")
    sp.add_argument("--tab", default="on_sale",
                     help="(已 deprecated,API 默认返回在售商品)")
    sp.add_argument("--page", type=int, default=1)
    sp.add_argument("--size", type=int, default=20)
    sp.add_argument("--q", default="", help="关键词搜索")
    sp.add_argument("--shop", default=None, help="从 sidebar config 取哪个 shop 的 cookie")
    sp.add_argument("--cookie-file", default=None, help="从文件读 cookie 文本(覆盖 shop)")
    sp.add_argument("--raw", action="store_true", help="输出 mtop 原始响应")
    args = ap.parse_args()

    if args.cookie_file:
        cookie_text = Path(args.cookie_file).read_text(encoding="utf-8")
    else:
        cookie_text = _read_cookie_from_config(args.shop)
    if not cookie_text:
        print("✗ 没有 cookie。先在 sidebar 订单 tab 粘 cookie,或用 --cookie-file",
               file=sys.stderr)
        sys.exit(1)

    r = list_on_sale(cookie_text, page=args.page, page_size=args.size,
                      keyword=args.q, tab=args.tab)
    if args.raw:
        print(json.dumps(r.get("raw") or r, ensure_ascii=False, indent=2)[:6000])
        return
    if not r["ok"]:
        print(f"✗ 失败: {r.get('error') or '响应无 SUCCESS'}", file=sys.stderr)
        if r.get("raw"):
            print(json.dumps(r["raw"], ensure_ascii=False)[:1500], file=sys.stderr)
        sys.exit(1)
    print(f"=== 共 {r['total']} 件商品(本页 {len(r['products'])} 条)===")
    for p in r["products"]:
        title = (p['title'] or '')[:40]
        print(f"  [{p['item_id']}] {title:40s}  ¥{p['price'] or '-':>8s}  库存 {p['stock'] or '-'}")


if __name__ == "__main__":
    _cli_main()
