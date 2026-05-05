# -*- coding: utf-8 -*-
"""
从 1688 详情页 HTML 解析：商品标题、主图 URL、主价格、SKU 价格和 SKU 名称、
商品属性、商品描述、描述中的图片 URL、商品类目。
支持：1）请求 GET detail.1688.com/offer/{offerId}.html  2）或传入本地 HTML 文件路径。
Cookie：同目录 1688_cookie.txt 或运行后终端粘贴（仅在线请求时需要）。
"""
import os
import sys
import re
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

# 本機環境 SSL 證書驗證失敗時可設為 False（僅除錯用）
VERIFY_SSL = False

# 测试商品（可改）：https://detail.1688.com/offer/951787412622.html
DEFAULT_OFFER_ID = 951787412622

# mtop 拼凑接口用（与 fetch_all_detail_apis 一致）
APP_KEY_1688 = "12574478"
MTOP_BASE = "https://h5api.m.1688.com/h5/"


def _extract_desc_image_urls(desc_html):
    """从描述 HTML 中提取所有 img 的 src URL。"""
    if not desc_html or not isinstance(desc_html, str):
        return []
    urls = []
    # <img ... src="..." /> 或 src='...'，含转义
    for m in re.finditer(r'<img[^>]+?src\s*=\s*["\']([^"\']+)["\']', desc_html, re.I):
        u = m.group(1).strip()
        if "\\u" in u:
            try:
                u = u.encode("utf-8").decode("unicode_escape")
            except Exception:
                pass
        if u.startswith("http") or u.startswith("//"):
            if u.startswith("//"):
                u = "https:" + u
            urls.append(u)
    # 可能被转义成 \"
    for m in re.finditer(r'src\\?["\']?\s*[:=]\s*\\?["\']([^"\'\\]+)', desc_html):
        u = m.group(1).strip()
        if u.startswith("http") or u.startswith("//"):
            if u.startswith("//"):
                u = "https:" + u
            urls.append(u)
    # <video poster="..."> 封面图
    for m in re.finditer(r'<video[^>]+?poster\s*=\s*["\']((?:https?:)?//[^"\']+)["\']', desc_html, re.I):
        u = m.group(1).strip()
        if u.startswith("//"):
            u = "https:" + u
        if u.startswith("http"):
            urls.append(u)
    for m in re.finditer(r'poster\s*=\s*["\']((?:https?:)?//[^"\']+)["\']', desc_html, re.I):
        u = m.group(1).strip()
        if u.startswith("//"):
            u = "https:" + u
        if u.startswith("http"):
            urls.append(u)
    return list(dict.fromkeys(urls))


def _extract_desc_video_urls(desc_html):
    """从描述 HTML 中提取所有视频 URL（.mp4、.m3u8、video 标签、videoUrl 等）。
    描述常与图片在同一容器，video 在 div.video-wapper 内；JSON 返回时引号会转义为 \\\"。"""
    if not desc_html or not isinstance(desc_html, str):
        return []
    urls = []

    def _norm(u):
        u = (u or "").strip()
        if "\\u" in u or "\\\\" in u:
            try:
                u = u.replace("\\\"", '"').replace("\\\\", "\\")
                u = u.encode("utf-8").decode("unicode_escape")
            except Exception:
                pass
        if u.startswith("//"):
            u = "https:" + u
        return u

    # <video ... src="..."> 或 src=\"...\"（JSON 转义，与描述图片同容器）
    for m in re.finditer(r'<video[^>]+?src\s*=\s*\\?"\s*((?:https?:)?//[^"\\]+?)\s*\\?"', desc_html, re.I):
        u = _norm(m.group(1))
        if (u.startswith("http") or u.startswith("//")) and ".mp4" in u and u not in urls:
            urls.append(u)
    for m in re.finditer(r'<video[^>]+?src\s*=\s*["\']((?:https?:)?//[^"\']+)["\']', desc_html, re.I):
        u = _norm(m.group(1))
        if (u.startswith("http") or u.startswith("//")) and u not in urls:
            urls.append(u)
    # <source ... src="...">
    for m in re.finditer(r'<source[^>]+?src\s*=\s*\\?"\s*((?:https?:)?//[^"\\]+?)\s*\\?"', desc_html, re.I):
        u = _norm(m.group(1))
        if (".mp4" in u or ".m3u8" in u) and u not in urls:
            urls.append(u)
    for m in re.finditer(r'<source[^>]+?src\s*=\s*["\']([^"\']+)["\']', desc_html, re.I):
        u = _norm(m.group(1))
        if (".mp4" in u or ".m3u8" in u) and u.startswith("http") and u not in urls:
            urls.append(u)
    # 裸 src="...mp4" 或 src=\"...mp4\"（任意位置）
    for m in re.finditer(r'src\s*=\s*\\?"\s*(https://[^"\\]*\.(?:mp4|m3u8)[^"\\]*)\s*\\?"', desc_html, re.I):
        u = _norm(m.group(1))
        if u not in urls:
            urls.append(u)
    for m in re.finditer(r'src\s*=\s*["\'](https://[^"\']*\.(?:mp4|m3u8)[^"\']*)["\']', desc_html, re.I):
        u = _norm(m.group(1))
        if u not in urls:
            urls.append(u)
    # "videoUrl":"...mp4" 等
    for m in re.finditer(r'"(?:videoUrl|video_url|url|src)"\s*:\s*"(https://[^"]*\.(?:mp4|m3u8)[^"]*)"', desc_html, re.I):
        u = _norm(m.group(1))
        if u not in urls:
            urls.append(u)
    # 兜底：描述里任意位置的 cloud.video.taobao.com ... .mp4（含转义 \"）
    for m in re.finditer(r'(https://cloud\.video\.taobao\.com/play/[^\s"\'<>\\]+?\.mp4)', desc_html, re.I):
        u = _norm(m.group(1).rstrip("\\\""))
        if u not in urls:
            urls.append(u)
    return list(dict.fromkeys(urls))


def _extract_video_ids_from_text(text):
    """从任意文本中提取 videoId（数字），用于 getVideoById 兜底。去重返回。"""
    if not text or not isinstance(text, str):
        return []
    ids = []
    # getVideoById.htm?videoId=473043802183 或 videoId=473043802183
    for m in re.finditer(r'getVideoById[^?]*\?[^&]*videoId=(\d+)', text, re.I):
        ids.append(m.group(1))
    for m in re.finditer(r'videoId=(\d+)', text, re.I):
        ids.append(m.group(1))
    # cloud.video.taobao.com/.../t/1/473043802183.mp4 或任意 /t/1/数字.mp4
    for m in re.finditer(r'cloud\.video\.taobao\.com[^/]*/t/1/(\d+)\.mp4', text, re.I):
        ids.append(m.group(1))
    for m in re.finditer(r'/t/1/(\d+)\.mp4', text):
        ids.append(m.group(1))
    for m in re.finditer(r'"videoId"\s*:\s*"?(\d+)"?', text):
        ids.append(m.group(1))
    for m in re.finditer(r'videoId\s*:\s*(\d+)', text, re.I):
        ids.append(m.group(1))
    for m in re.finditer(r'data-video-id=["\']?(\d+)["\']?', text, re.I):
        ids.append(m.group(1))
    return list(dict.fromkeys(ids))


def _fetch_video_by_id(video_id, member_id, cookie, headers):
    """请求 getVideoById 接口，返回 (视频 URL, 封面图 URL) 或 (None, None)。"""
    url = "https://apps.1688.com/event/app/videoInfo/getVideoById.htm"
    params = {
        "site_id": "winport",
        "videoId": video_id,
        "memberId": member_id or "",
        "_": str(int(__import__("time").time() * 1000)),
        "callback": "axiosJsonpCallback1",
    }
    try:
        r = requests.get(url, params=params, headers={**headers, "Cookie": cookie}, timeout=10, verify=VERIFY_SSL)
        if r.status_code != 200 or not r.text:
            return None, None
        body = r.text.strip()
        # JSONP: axiosJsonpCallback1({...})
        m = re.search(r"axiosJsonpCallback1\s*\(\s*(\{[\s\S]*\})\s*\)", body)
        if not m:
            return None, None
        js = json.loads(m.group(1))
        if not isinstance(js, dict):
            return None, None
        address = js.get("address")
        cover = js.get("coverImg") or js.get("cover")
        if isinstance(address, str) and address.startswith("http") and ".mp4" in address:
            return address, (cover if isinstance(cover, str) and cover.startswith("http") else None)
        return None, None
    except Exception:
        return None, None


def _extract_content_from_offer_details_js(body):
    """从 var offer_details={"content":"..."} 形式中抽出 content 字符串（处理 \\\" 转义）。"""
    if not body or "content" not in body:
        return None
    # 找 "content":" 或 \"content\":\" 的起始
    start = None
    for start_pat in (r'"content"\s*:\s*"', r'\\"content\\"\s*:\s*\\"'):
        m = re.search(start_pat, body)
        if m:
            start = m.end()
            break
    if start is None:
        return None
    out = []
    i = start
    while i < len(body):
        if body[i] == "\\" and i + 1 < len(body):
            n = body[i + 1]
            if n == '"':
                out.append('"')
                i += 2
                continue
            if n == "\\":
                out.append("\\")
                i += 2
                continue
            out.append(body[i])
            i += 1
            continue
        if body[i] == '"':
            # 仅当该 " 为 content 值结束（后跟 } 或 , 或 "）时才结束，避免内容中未转义 " 导致截断
            j = i + 1
            while j < len(body) and body[j] in " \t\n\r":
                j += 1
            if j >= len(body) or body[j] in "},\"":
                break
        out.append(body[i])
        i += 1
    raw = "".join(out)
    return raw if len(raw) > 50 else None


def _extract_detail_image_urls_from_html(html):
    """从整份 HTML 中扫描详情区会加载的图片 URL（如 cbu01.alicdn.com/img/ibank/），
    抓包可见这些请求由页面发起，URL 常嵌在 JSON 或字串里。"""
    if not html or not isinstance(html, str):
        return []
    urls = []
    # 匹配 "https://cbu01.alicdn.com/img/ibank/xxx" 或 "//cbu01.alicdn.com/img/ibank/xxx"
    for m in re.finditer(r'(https?:)?//cbu01\.alicdn\.com/img/ibank/[^\s"\'<>\\]+', html):
        u = m.group(0)
        if u.startswith("//"):
            u = "https:" + u
        if "\\u" in u or "\\x" in u:
            try:
                u = u.encode("utf-8").decode("unicode_escape")
            except Exception:
                pass
        u = u.rstrip("\\\"'")
        if ".jpg" in u or ".png" in u or ".jpeg" in u or "-cib." in u:
            urls.append(u)
    return list(dict.fromkeys(urls))


def _extract_sku_id_to_name_from_html(html):
    """从 HTML 中 pieceWeightScaleInfo 等提取 skuId -> (sku1, sku2) 规格名。"""
    sku_id_to_name = {}
    def decode(s):
        if s and ("\\u" in s or "\\x" in s):
            try:
                return s.encode("utf-8").decode("unicode_escape")
            except Exception:
                pass
        return s or ""

    # 顺序可能为 sku2, sku1, skuId 或 sku1, sku2, skuId
    for m in re.finditer(r'"sku1"\s*:\s*"([^"]*)"[^}]*?"sku2"\s*:\s*"([^"]*)"[^}]*?"skuId"\s*:\s*(\d+)', html):
        s1, s2, sid = decode(m.group(1)), decode(m.group(2)), m.group(3)
        sku_id_to_name[sid] = (s1.strip() + " / " + s2.strip()).strip(" /")
    for m in re.finditer(r'"sku2"\s*:\s*"([^"]*)"[^}]*?"sku1"\s*:\s*"([^"]*)"[^}]*?"skuId"\s*:\s*(\d+)', html):
        s2, s1, sid = decode(m.group(1)), decode(m.group(2)), m.group(3)
        sku_id_to_name[sid] = (s1.strip() + " / " + s2.strip()).strip(" /")
    for m in re.finditer(r'"skuId"\s*:\s*(\d+)\s*,[^}]*?"sku1"\s*:\s*"([^"]*)"[^}]*?"sku2"\s*:\s*"([^"]*)"', html):
        sid, s1, s2 = m.group(1), decode(m.group(2)), decode(m.group(3))
        sku_id_to_name[sid] = (s1.strip() + " / " + s2.strip()).strip(" /")
    for m in re.finditer(r'"skuId"\s*:\s*(\d+)\s*,[^}]*?"sku2"\s*:\s*"([^"]*)"[^}]*?"sku1"\s*:\s*"([^"]*)"', html):
        sid, s2, s1 = m.group(1), decode(m.group(2)), decode(m.group(3))
        sku_id_to_name[sid] = (s1.strip() + " / " + s2.strip()).strip(" /")
    return sku_id_to_name


def _extract_sku_map_json_from_html(html):
    """从 HTML 中定位 "skuMap":{ "数字id": {...}, ... } 并做括号匹配解析出 dict。"""
    for m in re.finditer(r'"skuMap"\s*:\s*\{', html):
        start = m.end() - 1
        depth = 0
        for i in range(start, min(start + 500000, len(html))):
            c = html[i]
            if c == "{":
                depth += 1
            elif c == "}":
                depth -= 1
                if depth == 0:
                    try:
                        obj = json.loads(html[start : i + 1])
                        if isinstance(obj, dict) and obj and all(str(k).isdigit() for k in obj.keys()):
                            return obj
                    except Exception:
                        pass
                    break
    return None


def _extract_sku_list_from_sku_map_original(html):
    """1688 详情页 skuMapOriginal 数组，每项含 specAttrs、price、skuId、及可能的 image/picUrl。
    返回 [(名称, 价格, 图片URL 或 None), ...]。"""
    idx = html.find('"skuMapOriginal"')
    if idx == -1:
        return None
    start = html.find("[", idx)
    if start == -1:
        return None
    depth = 0
    for i in range(start, min(start + 500000, len(html))):
        c = html[i]
        if c == "[":
            depth += 1
        elif c == "]":
            depth -= 1
            if depth == 0:
                try:
                    arr = json.loads(html[start : i + 1])
                    if not isinstance(arr, list) or not arr:
                        return None
                    out = []
                    for item in arr:
                        if not isinstance(item, dict):
                            continue
                        name = item.get("specAttrs") or item.get("specName") or item.get("skuName")
                        price = item.get("price") or item.get("discountPrice")
                        if price is not None:
                            if name and "\\u" in str(name):
                                try:
                                    name = name.encode("utf-8").decode("unicode_escape")
                                except Exception:
                                    pass
                            if name and "&gt;" in str(name):
                                name = str(name).replace("&gt;", ">").replace("&lt;", "<")
                            img = item.get("image") or item.get("picUrl") or item.get("skuImage") or item.get("imageUrl") or item.get("pic")
                            if img and not isinstance(img, str):
                                img = str(img)
                            spec_id = item.get("specId")
                            out.append((name or str(item.get("skuId", "")), str(price), spec_id, img if img else None))
                    return out if out else None
                except Exception:
                    pass
                break
    return None


def _extract_sku_image_map_from_html(html):
    """从 HTML 中解析 skuImageMap / specImageMap（specId -> 图片URL）。返回 dict 或 None。"""
    for key in ("skuImageMap", "specImageMap", "skuImage"):
        idx = html.find('"' + key + '"')
        if idx == -1:
            continue
        start = html.find("{", idx)
        if start == -1:
            continue
        depth = 0
        for i in range(start, min(start + 300000, len(html))):
            c = html[i]
            if c == "{":
                depth += 1
            elif c == "}":
                depth -= 1
            if depth == 0:
                try:
                    obj = json.loads(html[start : i + 1])
                    if isinstance(obj, dict) and obj:
                        return obj
                except Exception:
                    pass
                break
    return None


def _extract_gallery_main_image_list(html):
    """从 HTML 的 gallery.fields.mainImage 提取主图/规格图 URL 列表（1688 详情页常按规格顺序放图）。"""
    gallery_idx = html.find('"gallery"')
    if gallery_idx == -1:
        gallery_idx = 0
    idx = html.find('"mainImage"', gallery_idx)
    if idx == -1:
        return []
    start = html.find("[", idx)
    if start == -1:
        return []
    depth = 0
    for i in range(start, min(start + 200000, len(html))):
        c = html[i]
        if c == "[":
            depth += 1
        elif c == "]":
            depth -= 1
            if depth == 0:
                chunk = html[start : i + 1]
                urls = re.findall(r'"(https://[^"]+)"', chunk)
                out = []
                seen = set()
                for u in urls:
                    if "alicdn.com" in u or "img.ibank" in u:
                        base = u.split(".220x220")[0].split(".search.")[0].rstrip(".jpg").rstrip(".png")
                        if base not in seen:
                            seen.add(base)
                            if "\\u" in u:
                                try:
                                    u = u.encode("utf-8").decode("unicode_escape")
                                except Exception:
                                    pass
                            out.append(u)
                return out[:30]
    return []


def _extract_spec_dimension_order_from_html(html, dimension_label="\u989c\u8272"):
    """从 gallery.CpvEnhance.normalCpv / decisionCpv 中按 name 取对应维度的 values 有序列表。"""
    for key in ("normalCpv", "decisionCpv"):
        idx = html.find('"' + key + '"')
        if idx == -1:
            continue
        start = html.find("[", idx)
        if start == -1:
            continue
        depth = 0
        for i in range(start, min(start + 300000, len(html))):
            c = html[i]
            if c == "[":
                depth += 1
            elif c == "]":
                depth -= 1
            if depth == 0:
                try:
                    arr = json.loads(html[start : i + 1])
                except Exception:
                    break
                if not isinstance(arr, list):
                    break
                for item in arr:
                    if not isinstance(item, dict):
                        continue
                    name = item.get("name") or item.get("propName") or ""
                    if name != dimension_label:
                        continue
                    vals = item.get("values") or item.get("valueList") or []
                    if isinstance(vals, list):
                        return [str(v).strip() for v in vals if v is not None][:50]
                break
    return []


def _extract_attrs_from_cpv_enhance(html):
    """从 gallery.CpvEnhance.normalCpv / decisionCpv 解析为商品属性列表 ["name: v1, v2", ...]。"""
    out = []
    seen_names = set()
    for key in ("normalCpv", "decisionCpv"):
        idx = html.find('"' + key + '"')
        if idx == -1:
            continue
        start = html.find("[", idx)
        if start == -1:
            continue
        depth = 0
        for i in range(start, min(start + 300000, len(html))):
            c = html[i]
            if c == "[":
                depth += 1
            elif c == "]":
                depth -= 1
            if depth == 0:
                try:
                    arr = json.loads(html[start : i + 1])
                except Exception:
                    break
                if not isinstance(arr, list):
                    break
                for item in arr:
                    if not isinstance(item, dict):
                        continue
                    name = (item.get("name") or item.get("propName") or "").strip()
                    if not name or name in seen_names:
                        continue
                    vals = item.get("values") or item.get("valueList") or []
                    if isinstance(vals, list):
                        val_str = ", ".join(str(v).strip() for v in vals if v is not None)[:200]
                        if val_str:
                            seen_names.add(name)
                            out.append("%s: %s" % (name, val_str))
                break
    return out[:50]


def _load_cookie(script_dir):
    cookie_file = os.path.join(script_dir, "1688_cookie.txt")
    cookie = None
    if os.path.isfile(cookie_file):
        with open(cookie_file, "r", encoding="utf-8") as f:
            cookie = f.read().strip()
    if cookie:
        return cookie
    print("未找到 1688_cookie.txt。请【先粘贴 Cookie，再按回车】：")
    return (sys.stdin.readline() or "").strip()


def _get_mtop_token(cookie_str):
    """从 Cookie 中取 _m_h5_tk 的 token 部分（用于 mtop 签名）。"""
    for part in (cookie_str or "").split(";"):
        part = part.strip()
        if part.startswith("_m_h5_tk="):
            val = part.split("=", 1)[1].strip()
            if "_" in val:
                return val.split("_", 1)[0]
            return val
    return ""


def _mtop_sign(token, t, data_str):
    import hashlib
    s = "%s&%s&%s&%s" % (token, t, APP_KEY_1688, data_str)
    return hashlib.md5(s.encode("utf-8")).hexdigest()


def _extract_seller_from_html(html):
    """从详情页 HTML 解析 sellerMemberId。"""
    m = re.search(r'"sellerMemberId"\s*:\s*"([^"]+)"', html)
    if m:
        return m.group(1)
    m = re.search(r'"sellerId"\s*:\s*"([^"]+)"', html)
    if m:
        return m.group(1)
    return None


def _fetch_desc_url_and_parse(url, cookie, headers):
    """请求详情描述 URL，返回 (desc_long 或 None, 描述内图片 URL 列表)。"""
    if not url or not url.startswith("http"):
        return None, []
    try:
        r = requests.get(url, headers={**headers, "Cookie": cookie}, timeout=15, verify=VERIFY_SSL)
        if r.status_code != 200 or len(r.text or "") < 10:
            return None, []
        text = (r.text or "").strip()
        imgs = _extract_desc_image_urls(text)
        if len(text) > 100:
            desc = text[:2000] + "..." if len(text) > 2000 else text
            return desc, imgs
        return None, imgs
    except Exception:
        return None, []


def _fetch_mtop_and_merge(cookie, offer_id, seller_id, headers):
    """请求 mtop 详情相关接口，从返回中尝试提取属性/描述，返回 (attrs_list, desc_long 或 None)。"""
    import time
    token = _get_mtop_token(cookie)
    if not token:
        return [], None
    attrs_out = []
    desc_out = None
    # 只请求可能含属性/描述的接口（offerdetail 多种 serviceName）
    api_list = [
        ("mtop.1688.mmga.offerdetail.service", {"mmgaRequest": {"serviceName": "offerCertificateService", "offerId": offer_id, "sellerMemberId": seller_id or "", "isIndustryOffer": False}}),
        ("mtop.1688.mmga.offerdetail.service", {"mmgaRequest": {"serviceName": "saleRankService", "offerId": offer_id, "sellerMemberId": seller_id or ""}}),
    ]
    for api_path, data_obj in api_list:
        try:
            data_str = json.dumps(data_obj, ensure_ascii=False, separators=(",", ":"))
            t = str(int(time.time() * 1000))
            sign = _mtop_sign(token, t, data_str)
            url = MTOP_BASE + api_path + "/1.0/"
            params = {"jsv": "2.7.4", "appKey": APP_KEY_1688, "t": t, "sign": sign, "api": api_path, "v": "1.0", "type": "originaljson", "dataType": "json"}
            post_headers = {"accept": "application/json", "content-type": "application/x-www-form-urlencoded", "origin": "https://detail.1688.com", "referer": "https://detail.1688.com/", "user-agent": headers.get("user-agent", ""), "Cookie": cookie}
            r = requests.post(url, params=params, data={"data": data_str}, headers=post_headers, timeout=10, verify=VERIFY_SSL)
            if r.status_code != 200:
                continue
            js = r.json() if hasattr(r, "json") else {}
            data = js.get("data") if isinstance(js, dict) else None
            if not isinstance(data, dict):
                continue
            if not desc_out:
                for key in ("detailDesc", "detailContent", "content", "description"):
                    v = data.get(key)
                    if isinstance(v, str) and len(v) > 50:
                        desc_out = v[:2000] + "..." if len(v) > 2000 else v
                        break
            if not attrs_out:
                for key in ("offerAttributes", "props", "attributes", "attributeList"):
                    raw = data.get(key)
                    if isinstance(raw, list):
                        for item in raw:
                            if isinstance(item, dict):
                                n = item.get("propName") or item.get("name") or item.get("attrName")
                                v = item.get("propValue") or item.get("value") or item.get("attrValue")
                                if n is not None and v is not None:
                                    attrs_out.append("%s: %s" % (n, v))
                        if attrs_out:
                            break
                    elif isinstance(raw, dict):
                        for k, v in raw.items():
                            if k and v is not None:
                                attrs_out.append("%s: %s" % (k, v))
                        if attrs_out:
                            break
        except Exception:
            continue
    return attrs_out[:50], desc_out


def _extract_json_blocks(html):
    """从 HTML 里抠出可能是详情数据的 JSON 块（含 offerId、subject 等）。"""
    out = []
    for m in re.finditer(r"window\.\w+\s*=\s*(\{[\s\S]*?\});\s*(?:window\.|</script>|$)", html):
        block = m.group(1)
        if '"offerId"' in block and '"subject"' in block:
            out.append(block)
    for m in re.finditer(r"(\{\s*\"offerId\"\s*:\s*\d+[\s\S]*?\"subject\"\s*:\s*\"[^\"]*\"[\s\S]*?\})", html):
        out.append(m.group(1))
    return out


def _try_parse_big_json(html, offer_id):
    """尝试从 HTML 中定位并解析包含当前 offerId 的大 JSON 对象，返回 dict 或 None。"""
    needle = '"offerId":%s' % offer_id
    idx = html.find(needle)
    if idx == -1:
        needle = '"offerId": %s' % offer_id
        idx = html.find(needle)
    if idx == -1:
        return None
    # 从 offerId 位置向前找最近的未匹配的 "{"
    start = html.rfind("{", 0, idx)
    if start == -1:
        return None
    depth = 0
    for i in range(start, min(start + 500000, len(html))):
        c = html[i]
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                try:
                    return json.loads(html[start : i + 1])
                except Exception:
                    pass
                break
    return None


def _deep_get(obj, *keys, default=None):
    """递归取 dict 中的键，如 _deep_get(d, 'data', 'offer', 'subject')。"""
    for k in keys:
        if not isinstance(obj, dict):
            return default
        obj = obj.get(k)
    return obj if obj is not None else default


def main():
    script_dir = os.path.dirname(os.path.abspath(__file__))
    html = ""
    offer_id = DEFAULT_OFFER_ID
    from_network = False
    cookie = None
    headers = {
        "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/146.0.0.0 Safari/537.36",
        "referer": "https://www.1688.com/",
    }

    # 支持传入本地 HTML 文件：python get_detail_from_html.py captured_api/01_detail_html.html
    if len(sys.argv) >= 2 and os.path.isfile(sys.argv[1]):
        local_path = os.path.abspath(sys.argv[1])
        print("从本地文件读取 HTML: %s" % local_path)
        with open(local_path, "r", encoding="utf-8", errors="replace") as f:
            html = f.read()
        m = re.search(r'"offerId"\s*:\s*(\d+)', html)
        if m:
            offer_id = int(m.group(1))
            print("解析到 offerId: %s" % offer_id)
    else:
        cookie = _load_cookie(script_dir)
        if not cookie:
            print("未输入 Cookie，退出。")
            return
        headers["Cookie"] = cookie
        url = f"https://detail.1688.com/offer/{offer_id}.html"
        print(f"请求详情页 offerId={offer_id} …")
        try:
            r = requests.get(url, headers=headers, timeout=15, verify=VERIFY_SSL)
        except Exception as e:
            print("请求异常:", e)
            return
        print("状态码:", r.status_code)
        html = (r.text or "")
        if len(html) < 1000:
            print("响应过短，可能被风控或未登录。")
            return
        from_network = True

    title, price, desc = None, None, None
    category = None
    sku_list = []  # [(规格描述, 价格), ...] 或 [价格, ...]
    attrs = []     # 商品属性 ["key: value", ...]
    desc_long = None  # 详情描述（长）
    sku_prices = []  # 价格列表或 [(规格, 价格), ...]
    main_images = []  # 商品主图 URL 列表
    sku_props = []    # 多维度规格 [{propName, valueList: [{specId, name}]}, ...]
    sku_map_raw = {}  # specId -> {price, ...} 或 specId -> price，用于拼「名称+价格」
    detail_desc_cdn_url = None  # 详情描述 CDN 地址（detailDescription.offerDetail.detailUrl，如 itemcdn.tmall.com）
    main_video_url = None      # 主图视频播放地址（1 个）
    desc_video_ids_from_json = []  # 从首屏 offer_detail 等提取的描述用 videoId，供 getVideoById 兜底

    # 优先从「大 JSON」里一次性解析（1688 常把整块数据塞在 script 里）
    big = _try_parse_big_json(html, offer_id)
    if big:
        # 可能嵌套在 data.offer 下
        offer = _deep_get(big, "data", "offer") or _deep_get(big, "offer") or big
        title = title or _deep_get(offer, "subject")

        # gallery：主图轮播 = mainImage（可能含 1 个视频 + 5 张图）+ offerImgList，优先取满 5 张主图 + 1 个视频
        gallery = _deep_get(big, "result", "data", "gallery") or _deep_get(big, "data", "gallery")
        if isinstance(gallery, dict):
            for arr_key in ("mainImage", "offerImgList"):
                arr = gallery.get(arr_key)
                if not isinstance(arr, list):
                    continue
                for it in arr:
                    if isinstance(it, str) and it.startswith("http") and (".mp4" not in it and "video" not in it.lower()):
                        if it not in main_images:
                            main_images.append(it)
                    elif isinstance(it, dict):
                        u = it.get("url") or it.get("picUrl") or it.get("imageUrl") or it.get("imgUrl")
                        if u and isinstance(u, str):
                            if ".mp4" in u or it.get("type") == "video" or "video" in (it.get("mediaType") or "").lower():
                                if not main_video_url:
                                    main_video_url = u
                            elif u not in main_images:
                                main_images.append(u)
                    if len(main_images) >= 50:
                        break
                if len(main_images) >= 50:
                    break
            main_images = main_images[:50]

        # 商品主图：images / picUrlList / imageList / offerImages / picUrl（gallery 无或不足时用）
        if len(main_images) < 50:
            for key in ("images", "picUrlList", "imageList", "offerImages", "picList", "imageUrls"):
                imgs = _deep_get(offer, key)
                if isinstance(imgs, list):
                    for u in imgs:
                        if isinstance(u, str) and u.startswith("http") and ".mp4" not in u:
                            if u not in main_images:
                                main_images.append(u)
                        elif isinstance(u, dict):
                            url = u.get("url") or u.get("picUrl") or u.get("imgUrl") or u.get("imageUrl")
                            if url and ".mp4" not in str(url) and url not in main_images:
                                main_images.append(url if isinstance(url, str) else str(url))
                    if len(main_images) >= 50:
                        break
                elif isinstance(imgs, str) and imgs.startswith("http") and imgs not in main_images:
                    main_images.append(imgs)
            main_images = main_images[:50]
        if not main_images:
            single = _deep_get(offer, "picUrl") or _deep_get(offer, "imgUrl") or _deep_get(offer, "mainPicUrl")
            if single:
                main_images.append(single if isinstance(single, str) else str(single))
        if _deep_get(offer, "price") is not None:
            price = price or str(_deep_get(offer, "price"))
        if price is None and _deep_get(offer, "priceRange") is not None:
            pr = _deep_get(offer, "priceRange")
            if isinstance(pr, dict):
                price = str(pr.get("min") or pr.get("minPrice") or "")
        category = category or _deep_get(offer, "fullCategoryName") or _deep_get(offer, "categoryName")
        if not category and _deep_get(offer, "catId") is not None:
            category = "catId:" + str(_deep_get(offer, "catId"))

        # 属性：offerAttributes / props / attributeList / specAttrs
        for key in ("offerAttributes", "props", "attributeList", "specAttrs", "attributes"):
            raw_attrs = _deep_get(offer, key)
            if isinstance(raw_attrs, list):
                for item in raw_attrs:
                    if isinstance(item, dict):
                        n = item.get("propName") or item.get("name") or item.get("attrName") or item.get("key")
                        v = item.get("propValue") or item.get("value") or item.get("attrValue")
                        if n is not None and v is not None and len(str(n)) < 80:
                            attrs.append("%s: %s" % (n, v))
                if attrs:
                    break
            elif isinstance(raw_attrs, dict):
                for k, v in raw_attrs.items():
                    if k and v is not None and len(str(k)) < 80:
                        attrs.append("%s: %s" % (k, v))
                if attrs:
                    break
            elif isinstance(raw_attrs, str) and len(raw_attrs) > 2:
                try:
                    arr = json.loads(raw_attrs)
                    if isinstance(arr, list):
                        for item in arr:
                            if isinstance(item, dict):
                                n = item.get("propName") or item.get("name") or item.get("key")
                                v = item.get("propValue") or item.get("value")
                                if n is not None and v is not None:
                                    attrs.append("%s: %s" % (n, v))
                except Exception:
                    pass
                if attrs:
                    break

        # 详情描述（长）
        for key in ("detailDesc", "detailContent", "description", "content", "detail"):
            val = _deep_get(offer, key)
            if isinstance(val, str) and len(val) > 50:
                desc_long = val[:2000] + "..." if len(val) > 2000 else val
                break

        # detailDescription.offerDetail：描述 CDN 地址 + 商品属性（featureAttributes）
        offer_detail = _deep_get(big, "result", "data", "detailDescription", "offerDetail") or _deep_get(big, "data", "detailDescription", "offerDetail")
        if isinstance(offer_detail, dict):
            u = offer_detail.get("detailUrl")
            if isinstance(u, str) and u.startswith("http"):
                detail_desc_cdn_url = u
            if not main_video_url:
                main_video_url = offer_detail.get("videoUrl") or offer_detail.get("videoUrlList")
                if isinstance(main_video_url, list) and main_video_url:
                    main_video_url = main_video_url[0]
                if not isinstance(main_video_url, str) or not main_video_url.startswith("http"):
                    main_video_url = None
            if not main_video_url:
                detail_video_id = offer_detail.get("detailVideoId")
                if detail_video_id is not None:
                    try:
                        vid = str(int(detail_video_id))
                        main_video_url = "https://cloud.video.taobao.com/play/u/0/p/2/e/6/t/1/%s.mp4" % vid
                    except Exception:
                        pass
            fa = offer_detail.get("featureAttributes")
            if isinstance(fa, list):
                seen_keys = {a.split(":", 1)[0].strip() for a in attrs}
                for item in fa:
                    if isinstance(item, dict):
                        n = item.get("name")
                        v = item.get("value")
                        if v is None:
                            vals = item.get("values")
                            v = vals[0] if isinstance(vals, list) and vals else None
                        if n is not None and v is not None and len(str(n)) < 80 and n not in seen_keys:
                            attrs.append("%s: %s" % (n, v))
                            seen_keys.add(n)
            # 描述用视频 ID（与主图 detailVideoId 区分），供 getVideoById 兜底
            for key in ("detailDescVideoId", "descVideoId", "descriptionVideoId"):
                v = offer_detail.get(key)
                if v is not None:
                    try:
                        desc_video_ids_from_json.append(str(int(v)))
                    except Exception:
                        pass
            for key in ("detailDescVideoIds", "descriptionVideoIds", "descVideoIds"):
                arr = offer_detail.get(key)
                if isinstance(arr, list):
                    for v in arr:
                        if v is not None:
                            try:
                                desc_video_ids_from_json.append(str(int(v)))
                            except Exception:
                                pass

        # SKU 多维度：skuProps（规格维度名 + 每维可选值）
        _sku_props_raw = _deep_get(offer, "skuProps") or _deep_get(offer, "skuPropsList")
        if isinstance(_sku_props_raw, list):
            sku_props = _sku_props_raw
        # skuMap：specId -> price，并尽量把 specId 转成「维度名:值名」
        sku_map = _deep_get(offer, "skuMap") or _deep_get(offer, "skuPriceMap")
        if isinstance(sku_map, dict):
            sku_map_raw.update(sku_map)
        # 建 specId -> (维度名, 值名) 映射，用于把 skuMap 的 key 解析成可读规格
        spec_id_to_name = {}  # specId -> (propName, valueName)
        if isinstance(sku_props, list):
            for dim in sku_props:
                if not isinstance(dim, dict):
                    continue
                pname = dim.get("propName") or dim.get("name") or dim.get("propId") or ""
                vlist = dim.get("valueList") or dim.get("value") or dim.get("values") or []
                if isinstance(vlist, list):
                    for v in vlist:
                        if isinstance(v, dict):
                            sid = v.get("specId") or v.get("valueId") or v.get("id")
                            n = v.get("name") or v.get("value") or v.get("specText")
                            if sid is not None:
                                spec_id_to_name[str(sid)] = (pname, n or str(sid))
                        elif isinstance(v, str):
                            pass  # 无 specId 时无法映射
                elif isinstance(vlist, str):
                    pass
        # 解析 skuMap 每条：key 可能是 "28383;3" 或 "20509:28383;2:3"
        def _spec_id_to_label(spec_key):
            parts = []
            for seg in str(spec_key).split(";"):
                seg = seg.strip()
                if ":" in seg:
                    # 格式 20509:28383
                    _, vid = seg.split(":", 1)
                    t = spec_id_to_name.get(str(vid).strip())
                    parts.append(t[1] if t else vid)
                else:
                    t = spec_id_to_name.get(seg)
                    parts.append(t[1] if t else seg)
            return "; ".join(parts) if parts else spec_key

        if isinstance(sku_map, dict):
            for spec_id, info in list(sku_map.items()):
                if isinstance(info, dict):
                    p = info.get("price")
                    if p is None and isinstance(info.get("priceRange"), dict):
                        p = info.get("priceRange", {}).get("min")
                    if p is not None:
                        label = _spec_id_to_label(spec_id)
                        sku_prices.append((label, str(p)))
                elif isinstance(info, (int, float)):
                    label = _spec_id_to_label(spec_id)
                    sku_prices.append((label, str(info)))
            if not sku_prices:
                for k, v in sku_map.items():
                    if isinstance(v, (int, float)):
                        sku_prices.append((_spec_id_to_label(k), str(v)))
        if not sku_prices:
            price_list = _deep_get(offer, "skuPriceList") or _deep_get(offer, "priceList")
            if isinstance(price_list, list):
                for p in price_list[:200]:
                    if p is not None:
                        sku_prices.append((None, str(p)))

    # 主图正则兜底：优先匹配 cbu01 商品主图（imageUrl），再匹配其他 picUrl
    if not main_images:
        seen_url = set()
        for m in re.finditer(r'"imageUrl"\s*:\s*"(https://[^"]+)"', html):
            u = m.group(1).strip()
            if "\\u" in u:
                try:
                    u = u.encode("utf-8").decode("unicode_escape")
                except Exception:
                    pass
            if not u.startswith("http"):
                continue
            base = u.split(".220x220")[0].split(".search.")[0].split(".summ.")[0].rstrip(".jpg").rstrip(".png")
            if base in seen_url:
                continue
            seen_url.add(base)
            if "cbu01.alicdn.com" in u or "img.ibank" in u or "alicdn.com/img" in u:
                main_images.append(u)
        if not main_images:
            for m in re.finditer(r'"(?:picUrl|imageUrl|imgUrl|mainPic)"\s*:\s*"((?:https?:[^"\\]|\\.)*)"', html):
                u = m.group(1)
                if "\\u" in u:
                    try:
                        u = u.encode("utf-8").decode("unicode_escape")
                    except Exception:
                        pass
                if u.startswith("http") and u not in main_images:
                    main_images.append(u)
        main_images = list(dict.fromkeys(main_images))

    # 主图不足时用 gallery.mainImage 兜底；主图区最多保留 50 张（全抓）
    if len(main_images) < 50:
        gallery_main = _extract_gallery_main_image_list(html)
        for u in gallery_main:
            if u not in main_images:
                main_images.append(u)
            if len(main_images) >= 50:
                break
    main_images = main_images[:50]
    if not main_video_url:
        m = re.search(r'"videoUrl"\s*:\s*"(https://[^"]+)"', html)
        if m:
            main_video_url = m.group(1)
            if "\\u" in main_video_url:
                try:
                    main_video_url = main_video_url.encode("utf-8").decode("unicode_escape")
                except Exception:
                    pass
        if not main_video_url:
            m = re.search(r'"detailVideoId"\s*:\s*"?(\d+)"?', html)
            if m:
                main_video_url = "https://cloud.video.taobao.com/play/u/0/p/2/e/6/t/1/%s.mp4" % m.group(1)

    # 1) 标题（正则兜底）
    m = re.search(r'"subject"\s*:\s*"((?:[^"\\]|\\.)*)"', html)
    if m:
        raw = m.group(1)
        if "\\u" in raw or "\\x" in raw:
            try:
                title = raw.encode("utf-8").decode("unicode_escape")
            except Exception:
                title = raw
        else:
            title = raw
    m = re.search(r'"price"\s*:\s*"?([0-9.]+)"?', html)
    if m:
        price = m.group(1)
    if price is None:
        m = re.search(r'"priceRange"\s*:\s*\{[^}]*"min"\s*:\s*"?([0-9.]+)"?', html)
        if m:
            price = m.group(1)

    # 价格区间（起批价/区间）
    price_min, price_max = None, None
    m = re.search(r'"priceRange"\s*:\s*\{[^}]*"min"\s*:\s*"?([0-9.]+)"?[^}]*"max"\s*:\s*"?([0-9.]+)"?', html)
    if m:
        price_min, price_max = m.group(1), m.group(2)
    if price_min is None:
        m = re.search(r'"min"\s*:\s*"?([0-9.]+)"?', html)
        if m:
            price_min = m.group(1)

    # SKU 价格：仅当大 JSON 未提供时用正则兜底
    if not sku_prices:
        for pattern in [
            r'"skuMap"\s*:\s*(\{[^}]+\})',
            r'"skuPrice"\s*:\s*\[([^\]]+)\]',
            r'"price"\s*:\s*"?([0-9.]+)"?\s*[,}]',
        ]:
            for m in re.finditer(pattern, html):
                if m.lastindex >= 1:
                    sku_prices.append((None, m.group(1).strip()[:200]))
        if not sku_prices:
            for m in re.finditer(r'"price"\s*:\s*([0-9.]+)', html):
                sku_prices.append((None, m.group(1)))
            # 去重：按价格
            seen = set()
            new_list = []
            for t in sku_prices:
                v = t[1] if isinstance(t, tuple) else t
                if v not in seen:
                    seen.add(v)
                    new_list.append(t if isinstance(t, tuple) else (None, t))
            sku_prices = new_list[:120]

    # 从 HTML 再抽 SKU 名称+价格+图片：优先 skuMapOriginal 数组，并尝试 skuImageMap 补全图片
    sku_map_original_list = _extract_sku_list_from_sku_map_original(html)
    sku_image_map = _extract_sku_image_map_from_html(html)
    if sku_map_original_list:
        new_sku = []
        for t in sku_map_original_list:
            name, price = t[0], t[1]
            spec_id = t[2] if len(t) > 2 else None
            img = t[3] if len(t) > 3 else None
            image = img or (sku_image_map.get(spec_id) if (sku_image_map and spec_id is not None) else None)
            new_sku.append((name, price, image))
        sku_prices = new_sku
    else:
        html_sku_map = _extract_sku_map_json_from_html(html)
        sku_id_to_name = _extract_sku_id_to_name_from_html(html)
        if isinstance(html_sku_map, dict) and html_sku_map:
            keys_are_sku_ids = all(str(k).isdigit() for k in html_sku_map.keys())
            if keys_are_sku_ids:
                new_sku_prices = []
                for k, v in html_sku_map.items():
                    price = None
                    if isinstance(v, dict):
                        price = v.get("price") or (v.get("priceRange") or {}).get("min") if isinstance(v.get("priceRange"), dict) else None
                    elif isinstance(v, (int, float)):
                        price = v
                    if price is not None:
                        name = sku_id_to_name.get(str(k), str(k)) if sku_id_to_name else str(k)
                        new_sku_prices.append((name, str(price)))
                if new_sku_prices:
                    sku_prices = new_sku_prices

    # 用 gallery.mainImage 按规格维度（如颜色）对应到 SKU 图（1688 详情页规格图顺序与 normalCpv 一致）
    gallery_main = _extract_gallery_main_image_list(html)
    spec_dimension_order = _extract_spec_dimension_order_from_html(html, "\u989c\u8272")  # 颜色
    if not spec_dimension_order:
        spec_dimension_order = _extract_spec_dimension_order_from_html(html, "\u5c3a\u5bf8")  # 尺寸（若颜色无则试尺寸）
    if gallery_main and spec_dimension_order and sku_prices:
        _mapped = []
        for item in sku_prices:
            if not isinstance(item, tuple) or len(item) < 2:
                _mapped.append(item)
                continue
            name, price = item[0], item[1]
            img = item[2] if len(item) > 2 else None
            if img:
                _mapped.append(item)
                continue
            first_spec = (name or "").split(">")[0].strip()
            if first_spec and "&gt;" in first_spec:
                first_spec = first_spec.replace("&gt;", ">").split(">")[0].strip()
            idx = -1
            for i, v in enumerate(spec_dimension_order):
                if v == first_spec or (v in first_spec or first_spec in v):
                    idx = i
                    break
            if idx >= 0 and idx < len(gallery_main):
                _mapped.append((name, price, gallery_main[idx]))
            else:
                _mapped.append(item)
        sku_prices = _mapped

    # 主图中排除 SKU 规格图：凡已作为某 SKU 图片的 URL 不再出现在主图列表
    sku_img_urls = set()
    for it in (sku_prices or []):
        if isinstance(it, tuple) and len(it) > 2 and it[2]:
            sku_img_urls.add(it[2].strip())
    if sku_img_urls:
        main_images = [u for u in main_images if (u or "").strip() not in sku_img_urls]
        main_images = list(dict.fromkeys(main_images))  # 去重保序

    m = re.search(r'"description"\s*:\s*"((?:[^"\\]|\\.)*)"', html)
    if not m:
        m = re.search(r'"content"\s*:\s*"((?:[^"\\]|\\.)*)"', html)
    if m:
        raw = m.group(1)
        if "\\u" in raw or "\\x" in raw:
            try:
                desc = raw.encode("utf-8").decode("unicode_escape")[:500]
            except Exception:
                desc = raw[:500]
        else:
            desc = raw[:500]
        if len(raw) > 500:
            desc = (desc or "") + "..."

    # 类目：categoryName / catId / fullCategoryName
    m = re.search(r'"categoryName"\s*:\s*"((?:[^"\\]|\\.)*)"', html)
    if m:
        category = m.group(1)
    if not category:
        m = re.search(r'"fullCategoryName"\s*:\s*"((?:[^"\\]|\\.)*)"', html)
        if m:
            category = m.group(1)
    if not category:
        m = re.search(r'"catId"\s*:\s*"?(\d+)"?', html)
        if m:
            category = "catId:" + m.group(1)

    # 商品属性：先试 HTML 里的 offer-attr-item（1688 详情页常见结构）
    if not attrs:
        for m in re.finditer(
            r'<span\s+class="offer-attr-item-name">([^<]*)</span>\s*<span\s+class="offer-attr-item-value"[^>]*(?:title="([^"]*)")?[^>]*>([^<]*)</span>',
            html,
            re.DOTALL,
        ):
            name = (m.group(1) or "").strip()
            val = (m.group(2) or m.group(3) or "").strip()
            if name and len(name) < 80:
                attrs.append(name + ": " + val)
    # 再从 gallery.CpvEnhance.normalCpv/decisionCpv 解析（尺寸、颜色、品牌等）
    if not attrs:
        attrs = _extract_attrs_from_cpv_enhance(html)
    # 再试 JSON 兜底（propName/propValue、name/value）
    if not attrs:
        for m in re.finditer(r'"propName"\s*:\s*"([^"]*)"\s*,\s*"propValue"\s*:\s*"([^"]*)"', html):
            attrs.append(m.group(1) + ": " + m.group(2))
        if not attrs:
            for m in re.finditer(r'"name"\s*:\s*"([^"]*)"\s*,\s*"value"\s*:\s*"([^"]*)"', html):
                if len(m.group(1)) < 50 and len(m.group(2)) < 200:
                    attrs.append(m.group(1) + ": " + m.group(2))
        if not attrs:
            for m in re.finditer(r'"attrName"\s*:\s*"([^"]*)"\s*,\s*"attrValue"\s*:\s*"([^"]*)"', html):
                attrs.append(m.group(1) + ": " + m.group(2))
    attrs = attrs[:50]

    # 详情描述（长）：正则兜底
    if not desc_long:
        for key in ("detailDesc", "detailContent", "content", "description"):
            m = re.search(r'"%s"\s*:\s*"((?:[^"\\]|\\.)*)"' % key, html)
            if m:
                raw = m.group(1)
                if "\\u" in raw or "\\x" in raw:
                    try:
                        raw = raw.encode("utf-8").decode("unicode_escape")
                    except Exception:
                        pass
                if len(raw) > 100:
                    desc_long = raw[:2000] + "..." if len(raw) > 2000 else raw
                    break

    # 描述 CDN 地址兜底：detailDescription.offerDetail.detailUrl（如 itemcdn.tmall.com）
    if not detail_desc_cdn_url:
        m = re.search(r'"detailUrl"\s*:\s*"(https://itemcdn\.tmall\.com/[^"]+)"', html)
        if m:
            detail_desc_cdn_url = m.group(1)

    # 网络模式：拼凑其它接口（detailDescUrl + detailDescCdn + mtop）
    desc_image_urls_from_fetch = []  # 从 detailDescUrl 拉到的描述图
    full_desc_html = None  # 完整描述 HTML（用于提取描述中全部图片/视频，不截断）
    raw_desc_body = None   # detailUrl 原始响应（未解析时用于视频兜底）
    if from_network and cookie:
        seller_id = _extract_seller_from_html(html)
        if not desc_long:
            m_desc = re.search(r'"(?:detailDescUrl|descUrl|descriptionUrl)"\s*:\s*"([^"]+)"', html)
            if m_desc:
                desc_url = m_desc.group(1)
                if "\\u" in desc_url:
                    try:
                        desc_url = desc_url.encode("utf-8").decode("unicode_escape")
                    except Exception:
                        pass
                if desc_url.startswith("//"):
                    desc_url = "https:" + desc_url
                print("请求详情描述 URL 拼凑 …")
                desc_long_fetched, desc_imgs_fetched = _fetch_desc_url_and_parse(desc_url, cookie, headers)
                if desc_long_fetched:
                    full_desc_html = desc_long_fetched
                    desc_long = desc_long_fetched[:2000] + "..." if len(desc_long_fetched) > 2000 else desc_long_fetched
                if desc_imgs_fetched:
                    desc_image_urls_from_fetch = desc_imgs_fetched
            # 若无 detailDescUrl 但有 detailUrl（itemcdn），尝试 GET 取描述
            if not desc_long and detail_desc_cdn_url:
                print("请求描述 CDN (detailUrl) …")
                try:
                    r = requests.get(detail_desc_cdn_url, headers=headers, timeout=10, verify=VERIFY_SSL)
                    if r.status_code == 200 and r.text:
                        raw_desc_body = r.text
                        ct = (r.headers.get("content-type") or "").lower()
                        content = None
                        if "json" in ct:
                            try:
                                js = r.json()
                                content = js.get("content") or js.get("html") or js.get("detailDesc") or (js.get("data") if isinstance(js.get("data"), str) else None)
                            except Exception:
                                pass
                        if isinstance(content, str) and len(content) > 50:
                            full_desc_html = content
                            desc_long = content[:2000] + "..." if len(content) > 2000 else content
                            desc_image_urls_from_fetch = _extract_desc_image_urls(content)
                        else:
                            # 响应可能是 var offer_details={"content":"..."}，抽出 content 供图/视频提取
                            extracted = _extract_content_from_offer_details_js(r.text)
                            if extracted and len(extracted) > 50:
                                full_desc_html = extracted
                                desc_long = extracted[:2000] + "..." if len(extracted) > 2000 else extracted
                                desc_image_urls_from_fetch = _extract_desc_image_urls(extracted)
                            else:
                                full_desc_html = r.text
                                desc_long = r.text[:2000] + "..." if len(r.text) > 2000 else r.text
                                desc_image_urls_from_fetch = _extract_desc_image_urls(r.text)
                except Exception as e:
                    print("  detailUrl 请求失败: %s" % e)
        print("请求 mtop 接口拼凑 …")
        attrs_mtop, desc_mtop = _fetch_mtop_and_merge(cookie, offer_id, seller_id, headers)
        if attrs_mtop and not attrs:
            attrs = attrs_mtop
        elif attrs_mtop:
            seen_a = {a.split(":", 1)[0].strip() for a in attrs}
            for a in attrs_mtop:
                if a.split(":", 1)[0].strip() not in seen_a:
                    attrs.append(a)
                    seen_a.add(a.split(":", 1)[0].strip())
            attrs = attrs[:50]
        if desc_mtop and not desc_long:
            desc_long = desc_mtop

    # 从描述内容中提取图片 URL（描述中的图片）
    desc_image_urls = _extract_desc_image_urls(desc_long) if desc_long else []
    if desc_image_urls_from_fetch and not desc_image_urls:
        desc_image_urls = desc_image_urls_from_fetch
    # 若无描述正文，从整页 HTML 扫描 cbu01/img/ibank 等详情图 URL（与抓包中加载的请求一致）
    if not desc_image_urls:
        scanned = _extract_detail_image_urls_from_html(html)
        # 排除已作为主图或 SKU 图出现的 URL，只保留详情区独有图
        main_set = set(main_images or [])
        sku_img_set = set()
        for it in (sku_prices or []):
            if isinstance(it, tuple) and len(it) > 2 and it[2]:
                sku_img_set.add(it[2])
        for u in scanned:
            if u not in main_set and u not in sku_img_set:
                desc_image_urls.append(u)
        desc_image_urls = list(dict.fromkeys(desc_image_urls))

    # 描述中的视频 URL（从完整描述 HTML 或 desc_long 提取；未取到时用原始响应兜底）
    desc_video_urls = _extract_desc_video_urls(full_desc_html or desc_long or "")
    if not desc_video_urls and raw_desc_body:
        desc_video_urls = _extract_desc_video_urls(raw_desc_body)
    # 兜底：未解析到描述视频时，用页面/描述中的 videoId 或首屏 JSON 的描述 videoId 请求 getVideoById 取 address（及封面 coverImg）
    if not desc_video_urls and from_network and cookie:
        combined = (full_desc_html or "") + "\n" + (raw_desc_body or "") + "\n" + (html or "")
        # 首屏未解析到描述 videoId 时，从 HTML 正则再试 detailDescVideoId
        if not desc_video_ids_from_json and html:
            for m in re.finditer(r'"detailDescVideoId"\s*:\s*"?(\d+)"?', html):
                desc_video_ids_from_json.append(m.group(1))
        video_ids = list(dict.fromkeys(_extract_video_ids_from_text(combined) + (desc_video_ids_from_json or [])))
        member_id = seller_id  # 已在上面 from_network 分支中解析
        for vid in video_ids:
            video_url, cover_url = _fetch_video_by_id(vid, member_id, cookie, headers)
            if video_url:
                if video_url != main_video_url and video_url not in desc_video_urls:
                    desc_video_urls.append(video_url)
                if cover_url and cover_url not in desc_image_urls:
                    desc_image_urls.append(cover_url)

    print("\n======== 1. 商品标题 ======== ")
    print(title or "(未解析到)")
    print("\n======== 2. 主图 URL（全部）+ 主图视频 URL ======== ")
    if main_images:
        for i, u in enumerate(main_images, 1):
            print("  [%d] %s" % (i, u))
        print("  共 %d 张" % len(main_images))
    else:
        print("  主图: (未解析到)")
    if main_video_url:
        print("  主图视频: %s" % main_video_url)
    else:
        print("  主图视频: (未解析到)")
    print("\n======== 3. 主价格 ======== ")
    print(price if price is not None else "(未解析到)")
    if price_min is not None or price_max is not None:
        print("价格区间: min=%s, max=%s" % (price_min, price_max))
    print("\n======== 4. 商品类目 ======== ")
    print(category or "(未解析到)")
    print("\n======== 5. SKU 价格 + SKU 名称 + SKU 图片 ======== ")
    has_any_sku_img = any(
        isinstance(it, tuple) and len(it) > 2 and it[2]
        for it in (sku_prices or [])
    )
    if sku_prices and not has_any_sku_img:
        print("（本页未解析到规格图，仅显示名称与价格）")
    if sku_prices:
        for i, item in enumerate(sku_prices, 1):
            if isinstance(item, tuple):
                spec, p = item[0], item[1]
                img_url = item[2] if len(item) > 2 else None
                if spec:
                    print("  [%d] %s  ->  价格: %s" % (i, spec, p))
                else:
                    print("  [%d] (无规格名)  ->  价格: %s" % (i, p))
                if img_url:
                    print("       图片: %s" % img_url)
            else:
                print("  [%d] %s" % (i, item))
        print("  共 %d 条" % len(sku_prices))
    else:
        print("(未解析到)")
    print("\n======== 6. 商品属性 ======== ")
    if attrs:
        for a in attrs[:25]:
            print("  ", a)
        if len(attrs) > 25:
            print("  ... 共 %d 条" % len(attrs))
    else:
        print("(未解析到)")
    print("\n======== 7. 商品描述 ======== ")
    print("短描述(服务说明):", (desc or "(无)")[:300])
    if desc_long:
        print("详情描述(长, 前2000字):", desc_long[:2000] if len(desc_long) > 2000 else desc_long)
    else:
        m = re.search(r'"(?:detailDescUrl|descUrl|descriptionUrl)"\s*:\s*"([^"]+)"', html)
        if m:
            print("详情描述(长): (未内嵌，可能由此 URL 加载)", m.group(1)[:200])
        elif detail_desc_cdn_url:
            print("详情描述(长): (未内嵌，描述 CDN 地址) %s" % detail_desc_cdn_url[:200])
        else:
            print("详情描述(长): (未解析到)")
    print("\n======== 8. 描述中的图片 URL + 描述中的视频 URL ======== ")
    if desc_image_urls:
        print("  描述中的图片：")
        for i, u in enumerate(desc_image_urls, 1):
            print("    [%d] %s" % (i, u))
        print("  共 %d 张" % len(desc_image_urls))
        if not desc_long and not desc_image_urls_from_fetch:
            print("  （由整页 HTML 扫描 cbu01.alicdn.com/img/ibank/，与抓包中加载一致）")
    else:
        print("  描述中的图片: (未解析到)")
    if desc_video_urls:
        print("  描述中的视频：")
        for i, u in enumerate(desc_video_urls, 1):
            print("    [%d] %s" % (i, u))
        print("  共 %d 个" % len(desc_video_urls))
    else:
        print("  描述中的视频: (未解析到)")


if __name__ == "__main__":
    main()
