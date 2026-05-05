# -*- coding: utf-8 -*-
"""测试 1688 翻页 API（p4psearch.1688.com）。Cookie：同目录 1688_cookie.txt 或运行后在终端粘贴。sign/salt 有时效，过期需重新抓包。"""
import os
import sys
import json

try:
    import requests
except ImportError:
    print("需要安装 requests: pip install requests")
    sys.exit(1)
try:
    import urllib3
    urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
except Exception:
    pass

# 本機 SSL 證書驗證失敗時設為 False（僅除錯用）
VERIFY_SSL = False

# 你抓包时的完整 URL（sign/salt 有过期时间，失效需重新抓包）
URL = (
    "https://p4psearch.1688.com/hamlet/async/v1.json"
    "?beginpage=3&asyncreq=1&keywords=&keyword=%E6%B1%BD%E8%BD%A6%E9%85%8D%E4%BB%B6"
    "&sortType=&descendOrder=&province=&city=&priceStart=&priceEnd=&dis=&ptid="
    "&exp=pcSemFumian%3AC%3Bqztf%3AF%3BpcSemWwClick%3AA%3Basst%3AE%3BpcSemDownloadPlugin%3AA"
    "&cosite=&salt=17737711488510&sign=4913854e60a57589cf80e1316a8078a8"
    "&hmaTid=3&hmaQuery=graphDataQuery&pidClass=pc_list_336&cpx=cpc%2Ccpt%2Cfree%2Cnature"
    "&api=pcSearch&pv_id="
)

HEADERS = {
    "accept": "*/*",
    "accept-language": "zh-CN,zh;q=0.9,en;q=0.8",
    "referer": "https://www.1688.com/",
    "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/146.0.0.0 Safari/537.36",
}


def main():
    script_dir = os.path.dirname(os.path.abspath(__file__))
    cookie_file = os.path.join(script_dir, "1688_cookie.txt")
    cookie = None
    if os.path.isfile(cookie_file):
        with open(cookie_file, "r", encoding="utf-8") as f:
            cookie = f.read().strip()
    if cookie:
        print("已从 1688_cookie.txt 读取 Cookie，请求中...")
    else:
        print("未找到 1688_cookie.txt 或文件为空。")
        print("请【先粘贴 Cookie，再按回车】不要先按回车。")
        print("（PowerShell 粘贴 Cookie 若报错，请把 Cookie 存到同目录 1688_cookie.txt 再运行）")
        cookie = (sys.stdin.readline() or "").strip()
        if not cookie:
            print("未输入 Cookie，将不带 Cookie 请求（可能返回验证页）。")
        else:
            print("已使用终端粘贴的 Cookie，请求中...")

    headers = dict(HEADERS)
    if cookie:
        headers["Cookie"] = cookie
    try:
        r = requests.get(URL, headers=headers, timeout=15, verify=VERIFY_SSL)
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

    # 打印完整内容（缩进便于阅读）
    print("\n======== 完整响应 ========")
    print(json.dumps(js, ensure_ascii=False, indent=2))

    # 若有商品列表，再单独打印列表摘要
    offer_list = None
    if isinstance(js, dict):
        module = js.get("module") or {}
        offer = module.get("offer") if isinstance(module, dict) else None
        if isinstance(offer, dict):
            offer_list = offer.get("list")
    if isinstance(offer_list, list) and offer_list:
        print("\n======== 商品列表（共 %d 条）========" % len(offer_list))
        for i, item in enumerate(offer_list, 1):
            if not isinstance(item, dict):
                continue
            offer_id = item.get("offerId") or item.get("id") or "-"
            company = item.get("company") or "-"
            title = item.get("title") or item.get("subject") or "-"
            print("%d. offerId=%s  公司=%s  标题=%s" % (i, offer_id, company, title[:50] if len(str(title)) > 50 else title))


if __name__ == "__main__":
    main()
