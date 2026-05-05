"""千牛卖家中心订单 API 客户端 —— 全店订单批量获取(不依赖 chat / UIA)。

API:POST https://trade.taobao.com/trade/itemlist/asyncSold.htm?event_submit_do_query=1&_input_charset=utf8
Auth:cookie(_tb_token_ + cookie2 + unb + ... 从千牛 web 端登录态)
Body:application/x-www-form-urlencoded
  isQnNew=true&isHideNick=true&prePageNo=1&sifg=0&action=itemlist/SoldQueryAction
  &close=0&pageNum=1&orderStatus=&rateStatus=&queryMore=false
  &auctionStatus=PAID                  ← 状态过滤
  &tabCode=waitSend                    ← Tab(对应"待发货")
  &dateBegin=&dateEnd=                 ← 时间范围
Response:application/json;charset=GBK,顶层 {mainOrders, page, tabs, ...}

状态 tab 映射:
  latest3Months          近 3 个月所有
  waitBuyerPay           待付款 (auctionStatus=NOT_PAID)
  confirmation           确认中 (auctionStatus=HOLD)
  waitSend               待发货 (auctionStatus=PAID)            ← 自动发货核心
  deliveryWillTimeOut    即将超时 (auctionStatus=PAID + deliveryTimeType)
  deliveryHadTimeOut     发货已超时
  ... 等

Cookie 来源:
  - 从 SAZ 抓包 / cURL 文本提取(load_cookies_from_file)
  - 或将来从千牛 CEF SQLite 自动加载

cookies 关键字段:
  _tb_token_        ← 必需(form 校验 token)
  cookie2           ← 必需
  unb               ← 卖家 unb
  cnaui             ← 卖家 internal id
"""
from __future__ import annotations

import json
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Optional

sys.path.insert(0, str(Path(__file__).parent))
from qn_mtop import load_cookies_from_file  # 复用从 cURL 解析 cookies 的工具

ENDPOINT = "https://trade.taobao.com/trade/itemlist/asyncSold.htm?event_submit_do_query=1&_input_charset=utf8"
USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/147.0.0.0 Safari/537.36"

# 状态 → form 参数映射(基于 tabs 接口逆向)
STATUS_PARAMS = {
    "all":              {"tabCode": "latest3Months"},
    "wait_pay":         {"auctionStatus": "NOT_PAID", "tabCode": "waitBuyerPay"},
    "confirmation":     {"auctionStatus": "HOLD",     "tabCode": "confirmation"},
    "wait_ship":        {"auctionStatus": "PAID",     "tabCode": "waitSend"},
    "ship_will_timeout":{"auctionStatus": "PAID",     "tabCode": "deliveryWillTimeOut"},
    "ship_timeout":     {"auctionStatus": "PAID",     "tabCode": "deliveryHadTimeOut"},
}


class OrdersClient:
    def __init__(self, cookies: dict[str, str]):
        self.cookies = cookies

    def _cookie_header(self) -> str:
        return "; ".join(f"{k}={v}" for k, v in self.cookies.items())

    def query(self, *, status: str = "all", page_num: int = 1,
              date_begin: int = 0, date_end: int = 0,
              buyer_nick: str = "", extra_form: dict | None = None) -> dict:
        """fire 一次订单查询。返回原始 JSON dict(含 mainOrders / page / tabs)。"""
        form: dict[str, str] = {
            "isQnNew":     "true",
            "isHideNick":  "true",
            "prePageNo":   "1",
            "sifg":        "0",
            "action":      "itemlist/SoldQueryAction",
            "close":       "0",
            "pageNum":     str(page_num),
            "orderStatus": "",
            "rateStatus":  "",
            "queryMore":   "false",
            "buyerNick":   buyer_nick,
            "dateBegin":   str(date_begin),
            "dateEnd":     str(date_end),
        }
        # 状态特定参数
        sp = STATUS_PARAMS.get(status, {})
        form.update(sp)
        if extra_form:
            form.update(extra_form)

        body = urllib.parse.urlencode(form).encode()
        req = urllib.request.Request(ENDPOINT, data=body, method="POST")
        req.add_header("Content-Type", "application/x-www-form-urlencoded; charset=UTF-8")
        req.add_header("Accept", "application/json, text/plain, */*")
        req.add_header("User-Agent", USER_AGENT)
        req.add_header("Origin", "https://qn.taobao.com")
        req.add_header("Referer", "https://qn.taobao.com/home.htm/trade-platform/tp/sold")
        req.add_header("Cookie", self._cookie_header())

        with urllib.request.urlopen(req, timeout=15) as resp:
            raw = resp.read()
        # 响应是 GBK 编码 JSON
        text = raw.decode("gbk", errors="replace")
        return json.loads(text)

    def recent_orders(self, *, status: str = "all", page_num: int = 1, page_size: int = 15) -> list[dict]:
        """返回结构化订单列表(把原始 mainOrders 转成精简 schema)。"""
        raw = self.query(status=status, page_num=page_num)
        out = []
        for o in raw.get("mainOrders", []):
            order = self._normalize_order(o)
            out.append(order)
        return out

    def all_orders(self, *, status: str = "wait_ship", max_pages: int = 10) -> list[dict]:
        """翻页拿某状态下所有订单(默认拿"待发货",每页 15 条,最多 10 页 = 150 单)。"""
        all_out: list[dict] = []
        for pg in range(1, max_pages + 1):
            raw = self.query(status=status, page_num=pg)
            mains = raw.get("mainOrders", []) or []
            for o in mains:
                all_out.append(self._normalize_order(o))
            page_info = raw.get("page", {})
            if pg >= page_info.get("totalPage", 1):
                break
        return all_out

    def status_counts(self) -> dict[str, int]:
        """各状态订单数(从 tabs 字段读;调一次 query 即可拿全部 tab 计数)。"""
        raw = self.query(status="all")
        out = {}
        for tab in raw.get("tabs", []):
            code = tab.get("code", "")
            text = tab.get("text", "")
            # tabs 里没直接 count,得看 query.tabCode 时返回的 page.totalNumber,这里只列 tab 名
            out[code] = text
        return out

    @staticmethod
    def _normalize_order(o: dict) -> dict:
        """精简一条订单:只保留对自动发货有用的字段。"""
        sub_orders = []
        for s in o.get("subOrders", []) or []:
            ii = s.get("itemInfo", {}) or {}
            pi = s.get("priceInfo", {}) or {}
            sub_orders.append({
                "sub_id":     s.get("idStr") or s.get("id"),
                "title":      ii.get("title"),
                "pic":        ii.get("pic"),
                "sku_text":   ii.get("skuText") or [],   # list,可能空
                "sku_id":     ii.get("skuId"),
                "quantity":   s.get("quantity"),
                "real_total": pi.get("realTotal"),
                "item_url":   ii.get("itemUrl"),
            })
        return {
            "order_id":     o.get("id"),
            "created_at":   (o.get("orderInfo") or {}).get("createTime"),
            "status_text":  (o.get("statusInfo") or {}).get("text"),
            "status_type":  (o.get("statusInfo") or {}).get("type"),
            "actual_fee":   (o.get("payInfo") or {}).get("actualFee"),
            "post_type":    (o.get("payInfo") or {}).get("postType"),
            "buyer_nick":   (o.get("buyer") or {}).get("nick"),
            "is_b2c":       (o.get("orderInfo") or {}).get("b2C"),
            "is_closed":    (o.get("extra") or {}).get("closed", False),
            "sub_orders":   sub_orders,
        }


# ---------- 高层便捷函数 ----------

def orders_pending_ship(cookies: dict | None = None,
                         curl_or_saz_path: str | None = None,
                         max_pages: int = 5) -> list[dict]:
    """拿全店"待发货"订单清单(自动发货核心入口)。
       cookies 二选一来源:
         - dict 直接传
         - curl_or_saz_path 从 cURL/SAZ 文本解析"""
    if cookies is None:
        if not curl_or_saz_path:
            raise ValueError("cookies / curl_or_saz_path 必须提供一个")
        cookies = load_cookies_from_file(curl_or_saz_path)
    client = OrdersClient(cookies)
    return client.all_orders(status="wait_ship", max_pages=max_pages)


# ---------- CLI ----------

if __name__ == "__main__":
    import argparse
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--cookies-from", required=True, help="cURL/SAZ 文本路径,从中解析 cookie")
    ap.add_argument("--status", default="wait_ship",
                    choices=list(STATUS_PARAMS.keys()), help="订单状态过滤")
    ap.add_argument("--page", type=int, default=1)
    ap.add_argument("--all", action="store_true", help="翻页拿全部")
    args = ap.parse_args()

    cookies = load_cookies_from_file(args.cookies_from)
    print(f"cookies 加载 {len(cookies)} 个,unb={cookies.get('unb')} cnaui={cookies.get('cnaui')}")
    client = OrdersClient(cookies)

    if args.all:
        orders = client.all_orders(status=args.status, max_pages=10)
        print(f"\n[{args.status}] 共 {len(orders)} 单(全部页):")
    else:
        orders = client.recent_orders(status=args.status, page_num=args.page)
        print(f"\n[{args.status}] 第 {args.page} 页 共 {len(orders)} 单:")
    for o in orders:
        sub = o['sub_orders'][0] if o['sub_orders'] else {}
        sku = (sub.get('sku_text') or [None])[0] if sub.get('sku_text') else None
        print(f"  [{o['status_text']:8}] {o['order_id']}  ¥{o['actual_fee']}  {o['created_at']}  "
              f"buyer={o['buyer_nick']}  item={(sub.get('title') or '')[:30]}  sku={sku}")
