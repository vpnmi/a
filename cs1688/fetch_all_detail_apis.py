# -*- coding: utf-8 -*-
"""
把抓包里和业务相关的 API 全部请求一遍，响应保存到 cs1688/captured_api/ 目录，
后面可逐个打开看，有用的留下、无用的删或忽略。
Cookie：同目录 1688_cookie.txt 或运行后终端粘贴。
"""
import os
import sys
import re
import json
import time
import hashlib

try:
    import requests
except ImportError:
    print("需要安装 requests: pip install requests")
    sys.exit(1)

APP_KEY_1688 = "12574478"
MTOP_BASE = "https://h5api.m.1688.com/h5/"
DEFAULT_OFFER_ID = 951787412622
DEFAULT_SELLER_ID = "b2b-2220818564667"  # 可与 offerId 对应；也可从详情页 HTML 解析


def _load_cookie(script_dir):
    cookie_file = os.path.join(script_dir, "1688_cookie.txt")
    if os.path.isfile(cookie_file):
        with open(cookie_file, "r", encoding="utf-8") as f:
            cookie = f.read().strip()
        if cookie:
            return cookie
    print("未找到 1688_cookie.txt。请【先粘贴 Cookie，再按回车】：")
    return (sys.stdin.readline() or "").strip()


def get_token_from_cookie(cookie_str):
    for part in (cookie_str or "").split(";"):
        part = part.strip()
        if part.startswith("_m_h5_tk="):
            val = part.split("=", 1)[1].strip()
            if "_" in val:
                return val.split("_", 1)[0]
            return val
    return ""


def sign_1688(token, t, data_str):
    s = f"{token}&{t}&{APP_KEY_1688}&{data_str}"
    return hashlib.md5(s.encode("utf-8")).hexdigest()


def _extract_seller_from_html(html, offer_id):
    """从详情页 HTML 里抠 sellerMemberId。"""
    m = re.search(r'"sellerMemberId"\s*:\s*"([^"]+)"', html)
    if m:
        return m.group(1)
    m = re.search(r'"sellerId"\s*:\s*"([^"]+)"', html)
    if m:
        return m.group(1)
    return None


# --------------- 业务相关 API 列表（抓包 api1.saz 里的）---------------
# 每项: (简短名, mtop_api_name, 是否需签名, data 构建函数(offer_id, seller_id) -> dict，None 表示 GET 或无 body)
def _data_offerdetail(offer_id, seller_id):
    return {
        "mmgaRequest": {
            "serviceName": "offerCertificateService",
            "offerId": offer_id,
            "sellerMemberId": seller_id,
            "isIndustryOffer": False,
        }
    }


def _data_offerdetail_sale_rank(offer_id, seller_id):
    return {
        "mmgaRequest": {
            "serviceName": "saleRankService",
            "offerId": offer_id,
            "sellerMemberId": seller_id,
        }
    }


def _data_shop(offer_id, seller_id):
    return {"sellerMemberId": seller_id}


def _data_freight(offer_id, seller_id):
    return {"offerId": offer_id, "sellerMemberId": seller_id}


def _data_dsr(offer_id, seller_id):
    return {"sellerMemberId": seller_id}


def _data_favorite(offer_id, seller_id):
    return {"offerId": offer_id}


def _data_live(offer_id, seller_id):
    return {"offerId": offer_id}


def _data_distribute_tag(offer_id, seller_id):
    return {"offerId": offer_id, "sellerMemberId": seller_id}


def _data_proxy_advice(offer_id, seller_id):
    return {"offerId": offer_id}


def _data_offer_creation(offer_id, seller_id):
    return {"offerId": offer_id}


def _data_placement(offer_id, seller_id):
    return {"offerId": offer_id}


def _data_distribution_shop(offer_id, seller_id):
    return {"sellerMemberId": seller_id}


def _data_widget(offer_id, seller_id):
    return {"page": "detail", "componentKey": "detail"}


def _data_ltpp(offer_id, seller_id):
    return {"offerId": offer_id}


# 部分接口可能用不同 appKey 或无需 data，先统一用同一套 sign；若失败再单独调
API_LIST = [
    ("detail_html", "GET detail.1688.com/offer/{id}.html", None, None),
    ("mtop_offerdetail_cert", "mtop.1688.mmga.offerdetail.service", True, _data_offerdetail),
    ("mtop_offerdetail_saleRank", "mtop.1688.mmga.offerdetail.service", True, _data_offerdetail_sale_rank),
    ("mtop_shop_data", "mtop.1688.shop.data.get", True, _data_shop),
    ("mtop_freight", "mtop.1688.freightinfoservice.getfreightinfowithscene", True, _data_freight),
    ("mtop_dsr", "mtop.1688.trade.service.mtoprateservice.querydsrratedatav2", True, _data_dsr),
    ("mtop_favorite", "mtop.com.alibaba.china.buy.service.favorite.queryfavoritestatus", True, _data_favorite),
    ("mtop_live", "mtop.alibaba.wireless.live.offer.getliveinfobyofferidwap", True, _data_live),
    ("mtop_distribute_tag", "mtop.alibaba.cbu.distribute.distributeoffertag.query", True, _data_distribute_tag),
    ("mtop_proxy_advice", "mtop.alibaba.cbu.distribute.proxyadvice.query", True, _data_proxy_advice),
    ("mtop_offer_creation", "mtop.1688.new.find.factory.ic.buyer.offer.creation.query", True, _data_offer_creation),
    ("mtop_placement", "mtop.1688.pc.plugin.placement.decision.batchget", True, _data_placement),
    ("mtop_distribution_shop", "mtop.com.alibaba.cbu.distribution.shop.query", True, _data_distribution_shop),
    ("mtop_widget", "mtop.taobao.widgetservice.getjsoncomponent", True, _data_widget),
    ("mtop_widget_login", "mtop.taobao.widgetservice.getjsoncomponentrequirelogin", True, _data_widget),
    ("mtop_ltpp", "mtop.cbu.user.undertake.common.ltpp", True, _data_ltpp),
]


def safe_filename(name):
    return re.sub(r"[^\w\-]", "_", name)


def main():
    script_dir = os.path.dirname(os.path.abspath(__file__))
    out_dir = os.path.join(script_dir, "captured_api")
    os.makedirs(out_dir, exist_ok=True)

    cookie = _load_cookie(script_dir)
    if not cookie:
        print("未输入 Cookie，退出。")
        return

    offer_id = DEFAULT_OFFER_ID
    seller_id = DEFAULT_SELLER_ID

    # 先请求详情页 HTML，顺带解析 sellerMemberId
    print("先请求详情页 HTML 以解析 sellerMemberId …")
    detail_url = "https://detail.1688.com/offer/%s.html" % offer_id
    headers = {
        "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/146.0.0.0 Safari/537.36",
        "referer": "https://www.1688.com/",
        "Cookie": cookie,
    }
    r0 = None
    try:
        r0 = requests.get(detail_url, headers=headers, timeout=15)
        if r0 and r0.status_code == 200 and len(r0.text or "") > 1000:
            parsed_seller = _extract_seller_from_html(r0.text, offer_id)
            if parsed_seller:
                seller_id = parsed_seller
                print("  从 HTML 解析到 sellerMemberId: %s" % seller_id)
    except Exception as e:
        print("  请求详情页异常: %s，将用默认 sellerId" % e)

    token = get_token_from_cookie(cookie)
    if not token:
        print("Cookie 中无 _m_h5_tk，mtop 签名接口可能失败，仍会请求并保存响应。")

    results = []
    for idx, (short_name, api_desc, need_sign, data_fn) in enumerate(API_LIST, 1):
        file_name = "%02d_%s.json" % (idx, safe_filename(short_name))
        file_path = os.path.join(out_dir, file_name)
        status_code = None
        err_msg = None
        summary = ""

        try:
            if short_name == "detail_html":
                # 已在上面的 r0 请求过，这里直接保存
                if r0 and r0.status_code == 200:
                    # 存 HTML 太大，改存为 .html；再存一份“仅摘要”的 json 说明
                    html_path = os.path.join(out_dir, "01_detail_html.html")
                    with open(html_path, "w", encoding="utf-8", errors="replace") as f:
                        f.write(r0.text)
                    summary_obj = {"_note": "详情页 HTML 已存为 01_detail_html.html", "len": len(r0.text)}
                    with open(file_path, "w", encoding="utf-8") as f:
                        json.dump(summary_obj, f, ensure_ascii=False, indent=2)
                    status_code = 200
                    summary = "HTML 已存 01_detail_html.html"
                else:
                    status_code = r0.status_code if r0 else None
                    summary = "未请求或失败"
            else:
                # mtop POST，路径为 /h5/{api名}/1.0/，api 名保留点号
                api_path = api_desc  # 如 mtop.1688.shop.data.get
                url = MTOP_BASE + api_path + "/1.0/"

                data_obj = data_fn(offer_id, seller_id) if data_fn else {}
                data_str = json.dumps(data_obj, ensure_ascii=False, separators=(",", ":"))
                t = str(int(time.time() * 1000))
                sign = sign_1688(token, t, data_str) if token and need_sign else ""

                params = {
                    "jsv": "2.7.4",
                    "appKey": APP_KEY_1688,
                    "t": t,
                    "sign": sign,
                    "api": api_path,
                    "v": "1.0",
                    "type": "originaljson",
                    "dataType": "json",
                }
                post_headers = {
                    "accept": "application/json",
                    "content-type": "application/x-www-form-urlencoded",
                    "origin": "https://detail.1688.com",
                    "referer": "https://detail.1688.com/",
                    "user-agent": headers["user-agent"],
                    "Cookie": cookie,
                }
                r = requests.post(url, params=params, data={"data": data_str}, headers=post_headers, timeout=15)
                status_code = r.status_code
                text = (r.text or "").strip()
                try:
                    js = r.json()
                    with open(file_path, "w", encoding="utf-8") as f:
                        json.dump(js, f, ensure_ascii=False, indent=2)
                    ret = js.get("ret") if isinstance(js, dict) else None
                    summary = str(ret)[:80] if ret else ("data 键: " + str(list(js.keys())[:5]))
                except Exception:
                    with open(file_path, "w", encoding="utf-8") as f:
                        f.write(text)
                    summary = "非 JSON，已存原文"
        except Exception as e:
            err_msg = str(e)
            summary = "异常: " + err_msg[:60]
            try:
                with open(file_path, "w", encoding="utf-8") as f:
                    json.dump({"_error": err_msg, "api": api_desc}, f, ensure_ascii=False, indent=2)
            except Exception:
                pass

        results.append((short_name, api_desc, status_code, err_msg, file_name, summary))
        print("  [%02d] %s -> %s  %s" % (idx, short_name, status_code or "err", summary[:50]))

    # 写索引
    index_path = os.path.join(out_dir, "index.md")
    with open(index_path, "w", encoding="utf-8") as f:
        f.write("# 抓包业务 API 请求结果索引\n\n")
        f.write("offerId=%s, sellerMemberId=%s\n\n" % (offer_id, seller_id))
        f.write("| 序号 | 简短名 | 接口 | 状态码 | 文件 | 摘要 |\n")
        f.write("|------|--------|------|--------|------|------|\n")
        for idx, (short_name, api_desc, status_code, err_msg, file_name, summary) in enumerate(results, 1):
            sc = str(status_code) if status_code else ("err: " + (err_msg or "")[:30])
            f.write("| %d | %s | %s | %s | %s | %s |\n" % (idx, short_name, api_desc[:40], sc, file_name, summary[:40]))
        f.write("\n后面可逐个打开 JSON 看内容，有用的留下、无用的忽略或删。\n")
    print("\n结果已保存到: %s" % out_dir)
    print("索引: %s" % index_path)


if __name__ == "__main__":
    main()
