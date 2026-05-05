# -*- coding: utf-8 -*-
"""测试 1688 详情子接口 mtop.1688.mmga.offerdetail.service。Cookie：同目录 1688_cookie.txt 或运行后终端粘贴。"""
import os
import sys
import json
import time
import hashlib

try:
    import requests
except ImportError:
    print("需要安装 requests: pip install requests")
    sys.exit(1)

APP_KEY_1688 = "12574478"
URL_OFFERDETAIL = "https://h5api.m.1688.com/h5/mtop.1688.mmga.offerdetail.service/1.0/"

# 要查详情的商品：offerId 与 sellerMemberId（改这里即可换商品）
# 抓包 api1.saz 里详情页对应：offerId=630916659711, sellerMemberId=b2b-1651661976
DEFAULT_OFFER_ID = 630916659711
DEFAULT_SELLER_MEMBER_ID = "b2b-1651661976"


def get_token_from_cookie(cookie_str):
    """从 Cookie 字符串取 _m_h5_tk 的 token 部分（第一段，下划线前）。"""
    for part in (cookie_str or "").split(";"):
        part = part.strip()
        if part.startswith("_m_h5_tk="):
            val = part.split("=", 1)[1].strip()
            if "_" in val:
                return val.split("_", 1)[0]
            return val
    return ""


def sign_1688(token, t, data_str):
    """md5(token&t&appKey&data)"""
    s = f"{token}&{t}&{APP_KEY_1688}&{data_str}"
    return hashlib.md5(s.encode("utf-8")).hexdigest()


def main():
    script_dir = os.path.dirname(os.path.abspath(__file__))
    cookie_file = os.path.join(script_dir, "1688_cookie.txt")
    cookie = None
    if os.path.isfile(cookie_file):
        with open(cookie_file, "r", encoding="utf-8") as f:
            cookie = f.read().strip()
    if cookie:
        print("已从 1688_cookie.txt 读取 Cookie。")
    else:
        print("未找到 1688_cookie.txt 或文件为空。")
        print("请【先粘贴 Cookie，再按回车】：")
        cookie = (sys.stdin.readline() or "").strip()
        if not cookie:
            print("未输入 Cookie，退出。")
            return
        print("已使用终端粘贴的 Cookie。")

    token = get_token_from_cookie(cookie)
    if not token:
        print("Cookie 中无 _m_h5_tk，无法生成签名。")
        return

    # 请求体：offerCertificateService（抓包 087 里的那种）
    mmga = {
        "mmgaRequest": {
            "serviceName": "offerCertificateService",
            "offerId": DEFAULT_OFFER_ID,
            "sellerMemberId": DEFAULT_SELLER_MEMBER_ID,
            "isIndustryOffer": False,
        }
    }
    data_str = json.dumps(mmga, ensure_ascii=False, separators=(",", ":"))
    t = str(int(time.time() * 1000))
    sign = sign_1688(token, t, data_str)

    params = {
        "jsv": "2.7.4",
        "appKey": APP_KEY_1688,
        "t": t,
        "sign": sign,
        "api": "mtop.1688.mmga.offerdetail.service",
        "v": "1.0",
        "type": "originaljson",
        "dataType": "json",
    }
    headers = {
        "accept": "application/json",
        "content-type": "application/x-www-form-urlencoded",
        "origin": "https://detail.1688.com",
        "referer": "https://detail.1688.com/",
        "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/146.0.0.0 Safari/537.36",
        "Cookie": cookie,
    }
    body = {"data": data_str}

    print(f"请求 offerId={DEFAULT_OFFER_ID}, sellerMemberId={DEFAULT_SELLER_MEMBER_ID}")
    print("请求中...")
    try:
        r = requests.post(URL_OFFERDETAIL, params=params, data=body, headers=headers, timeout=15)
    except Exception as e:
        print("请求异常:", e)
        return

    print("状态码:", r.status_code)
    text = (r.text or "").strip()
    if not text:
        print("响应体为空")
        return

    try:
        js = r.json()
    except Exception as e:
        print("JSON 解析失败:", e)
        print("原始响应前 500 字符:", text[:500])
        return

    print("\n======== 响应顶层键 ========")
    print(list(js.keys()) if isinstance(js, dict) else type(js))
    if isinstance(js, dict):
        ret = js.get("ret")
        if ret is not None:
            print("ret:", ret)

    # 取出 data.data.result 并打印
    data = js.get("data") or {}
    inner = data.get("data") or {}
    result = inner.get("result")
    result_code = inner.get("resultCode")

    print("\n======== data.data.resultCode ========")
    print(result_code)

    print("\n======== data.data.result（详情子数据）========")
    if result is not None:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print("(无 result 或为空)")
        print("data.data 的键:", list(inner.keys()) if isinstance(inner, dict) else type(inner))

    # 方便排查：打出完整 data，看服务端实际返回结构
    print("\n======== 完整 data 结构（便于排查）========")
    print(json.dumps(data, ensure_ascii=False, indent=2)[:3000])
    if len(json.dumps(data)) > 3000:
        print("...")


if __name__ == "__main__":
    main()
