#!/usr/bin/env python3
"""
获取商品详情 - 根据商品 ID 调用闲鱼 mtop API 直接获取，无需浏览器
用法: python fetch_item_detail.py <商品ID或URL>
      商品ID: 1013722987216
      URL: https://www.goofish.com/item?id=1013722987216

示例: python fetch_item_detail.py 1013722987216
      python fetch_item_detail.py 1013722987216 -c "你的cookie"
"""

import asyncio
import sys
import os
import time
import re
import json
from typing import Optional, List
import aiohttp

script_dir = os.path.dirname(os.path.abspath(__file__))
# 单独包时不要改 cwd：主程序已设为 exe 目录，此处再 chdir 到 _MEIPASS/临时目录会导致发布等写入操作卡死
if not getattr(sys, "frozen", False):
    os.chdir(script_dir)
sys.path.insert(0, script_dir)

_data_dir = os.path.dirname(sys.executable) if getattr(sys, "frozen", False) else script_dir
# 采集时 POI 本地缓存：先读内存/本地 JSON，减少每条打数据库；打包 exe 时写 exe 目录避免 _MEIPASS 只读
_poi_memory_cache = {}  # keyword -> result dict
_poi_json_path = os.path.join(_data_dir, ".browser_data", "poi_cache.json")

AMAP_WEB_KEY = os.environ.get("AMAP_WEB_KEY", "342ae28063ef35c330534d51b8141a1e")
AMAP_GEOCODE_API = "https://restapi.amap.com/v3/geocode/geo"

# 常用城市中心坐标（高德失败时直接用闲鱼 POI 接口，不依赖高德 key）
CITY_CENTER_COORDS = {
    "北京": (116.407526, 39.904030),
    "上海": (121.473701, 31.230416),
    "天津": (117.201509, 39.084158),
    "重庆": (106.551557, 29.563010),
    "广州": (113.264385, 23.129163),
    "深圳": (114.057868, 22.543099),
    "杭州": (120.155070, 30.274084),
    "成都": (104.066541, 30.572269),
    "南京": (118.796877, 32.060255),
    "武汉": (114.305539, 30.593098),
    "西安": (108.940174, 34.341568),
    "苏州": (120.595380, 31.298886),
    "郑州": (113.625368, 34.746599),
    "长沙": (112.938814, 28.228209),
    "济南": (117.120098, 36.651992),
    "青岛": (120.382639, 36.067082),
    "大连": (121.614682, 38.914003),
    "宁波": (121.544007, 29.868336),
    "厦门": (118.089425, 24.479834),
    "福州": (119.296494, 26.074507),
    "合肥": (117.227239, 31.820586),
    "南昌": (115.858197, 28.683160),
    "哈尔滨": (126.534967, 45.803775),
    "沈阳": (123.431474, 41.805698),
    "石家庄": (114.502461, 38.045474),
    "昆明": (102.712251, 25.040609),
    "贵阳": (106.707410, 26.598194),
    "太原": (112.549248, 37.857014),
    "南宁": (108.366543, 22.817002),
    "兰州": (103.834303, 36.061379),
    "海口": (110.331187, 20.031066),
    "乌鲁木齐": (87.616848, 43.825592),
    "银川": (106.258754, 38.468066),
    "西宁": (101.778228, 36.617144),
    "拉萨": (91.117212, 29.646923),
    "呼和浩特": (111.670801, 40.818311),
    "长春": (125.323544, 43.817071),
    "珠海": (113.576726, 22.270715),
    "佛山": (113.121586, 23.021351),
    "东莞": (113.751765, 23.020536),
    "无锡": (120.301663, 31.574729),
    "常州": (119.974061, 31.772752),
    "温州": (120.699361, 28.000575),
    "绍兴": (120.582003, 30.029752),
    "嘉兴": (120.750511, 30.746129),
    "金华": (119.649506, 29.078208),
    "台州": (121.428599, 28.661378),
    "湖州": (120.086823, 30.894348),
}


def extract_item_id(arg: str) -> str:
    """从商品 ID 或 URL 中提取 itemId"""
    arg = (arg or "").strip()
    if not arg:
        return ""
    m = re.search(r"id=(\d+)", arg)
    if m:
        return m.group(1)
    if arg.isdigit():
        return arg
    return arg


async def fetch_item_detail(item_id: str, cookie_str: str) -> dict:
    """调用闲鱼商品详情 API mtop.taobao.idle.pc.detail"""
    from utils.xianyu_utils import trans_cookies, generate_sign

    cookies = trans_cookies(cookie_str)
    token = cookies.get("_m_h5_tk", "").split("_")[0] if cookies.get("_m_h5_tk") else ""
    if not token:
        return {
            "success": False,
            "error": "Cookie 缺少 _m_h5_tk，请刷新闲鱼页面后重新复制 Cookie",
            "item_id": item_id,
        }

    params = {
        "jsv": "2.7.2",
        "appKey": "34839810",
        "t": str(int(time.time() * 1000)),
        "sign": "",
        "v": "1.0",
        "type": "originaljson",
        "accountSite": "xianyu",
        "dataType": "json",
        "timeout": "20000",
        "api": "mtop.taobao.idle.pc.detail",
        "sessionOption": "AutoLoginOnly",
        "spm_cnt": "a21ybx.item.0.0",
    }

    data_val = '{"itemId":"' + item_id + '"}'
    data = {"data": data_val}

    params["sign"] = generate_sign(params["t"], token, data_val)

    item_url = f"https://www.goofish.com/item?id={item_id}"
    headers = {
        "accept": "application/json",
        "accept-encoding": "gzip, deflate, br",
        "accept-language": "zh-CN,zh;q=0.9",
        "content-type": "application/x-www-form-urlencoded",
        "origin": "https://www.goofish.com",
        "referer": item_url,
        "sec-ch-ua": '"Chromium";v="133", "Google Chrome";v="133", "Not_A Brand";v="24"',
        "sec-ch-ua-mobile": "?0",
        "sec-ch-ua-platform": '"Windows"',
        "sec-fetch-dest": "empty",
        "sec-fetch-mode": "cors",
        "sec-fetch-site": "same-site",
        "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/133.0.0.0 Safari/537.36",
        "cookie": cookie_str,
    }

    url = "https://h5api.m.goofish.com/h5/mtop.taobao.idle.pc.detail/1.0/"

    try:
        async with aiohttp.ClientSession() as session:
            async with session.post(url, params=params, data=data, headers=headers) as response:
                res_json = await response.json()
                ret = res_json.get("ret", [])
                if ret and "SUCCESS::调用成功" in str(ret[0]):
                    parsed_data = _parse_detail(res_json)
                    await _maybe_fill_addr_with_poi(parsed_data, cookie_str)
                    return {
                        "success": True,
                        "item_id": item_id,
                        "raw": res_json,
                        "data": parsed_data,
                    }
                error_msg = ret[0] if ret else str(res_json)
                hint = ""
                if "FAIL_SYS_USER_VALIDATE" in str(error_msg):
                    hint = "\n提示：请先打开商品页 https://www.goofish.com/item?id=" + item_id + " 刷新，再立即复制 Cookie 运行（_m_h5_tk 需新鲜）"
                return {"success": False, "error": error_msg + hint, "item_id": item_id}
    except Exception as e:
        return {"success": False, "error": str(e), "item_id": item_id}


async def fetch_item_detail_stats_only(item_id: str, cookie_str: str) -> dict:
    """
    仅拉取详情用于数据统计（浏览量/已售/想要/收藏/数量），不做地址补全。
    与 fetch_item_detail 同源 API，供数据分析页「拉取详情」专用，与复制店铺/发布逻辑分离。
    """
    from utils.xianyu_utils import trans_cookies, generate_sign

    cookies = trans_cookies(cookie_str)
    token = cookies.get("_m_h5_tk", "").split("_")[0] if cookies.get("_m_h5_tk") else ""
    if not token:
        return {
            "success": False,
            "error": "Cookie 缺少 _m_h5_tk，请刷新闲鱼页面后重新复制 Cookie",
            "item_id": item_id,
        }

    params = {
        "jsv": "2.7.2",
        "appKey": "34839810",
        "t": str(int(time.time() * 1000)),
        "sign": "",
        "v": "1.0",
        "type": "originaljson",
        "accountSite": "xianyu",
        "dataType": "json",
        "timeout": "20000",
        "api": "mtop.taobao.idle.pc.detail",
        "sessionOption": "AutoLoginOnly",
        "spm_cnt": "a21ybx.item.0.0",
    }

    data_val = '{"itemId":"' + item_id + '"}'
    data = {"data": data_val}

    params["sign"] = generate_sign(params["t"], token, data_val)

    item_url = f"https://www.goofish.com/item?id={item_id}"
    headers = {
        "accept": "application/json",
        "accept-encoding": "gzip, deflate, br",
        "accept-language": "zh-CN,zh;q=0.9",
        "content-type": "application/x-www-form-urlencoded",
        "origin": "https://www.goofish.com",
        "referer": item_url,
        "sec-ch-ua": '"Chromium";v="133", "Google Chrome";v="133", "Not_A Brand";v="24"',
        "sec-ch-ua-mobile": "?0",
        "sec-ch-ua-platform": '"Windows"',
        "sec-fetch-dest": "empty",
        "sec-fetch-mode": "cors",
        "sec-fetch-site": "same-site",
        "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/133.0.0.0 Safari/537.36",
        "cookie": cookie_str,
    }

    url = "https://h5api.m.goofish.com/h5/mtop.taobao.idle.pc.detail/1.0/"

    try:
        async with aiohttp.ClientSession() as session:
            async with session.post(url, params=params, data=data, headers=headers) as response:
                res_json = await response.json()
                ret = res_json.get("ret", [])
                if ret and "SUCCESS::调用成功" in str(ret[0]):
                    parsed_data = _parse_detail(res_json)
                    # 不做地址补全，仅用于统计 browseCnt/soldCnt/wantCnt/collectCnt/quantity
                    return {
                        "success": True,
                        "item_id": item_id,
                        "raw": res_json,
                        "data": parsed_data,
                    }
                error_msg = ret[0] if ret else str(res_json)
                hint = ""
                if "FAIL_SYS_USER_VALIDATE" in str(error_msg):
                    hint = "\n提示：请先打开商品页 https://www.goofish.com/item?id=" + item_id + " 刷新，再立即复制 Cookie 运行（_m_h5_tk 需新鲜）"
                return {"success": False, "error": error_msg + hint, "item_id": item_id}
    except Exception as e:
        return {"success": False, "error": str(e), "item_id": item_id}


def fetch_item_detail_stats_only_with_fallback(item_id: str, cookie_str: str, main_window=None, log_fn=None) -> dict:
    """
    仅统计用拉详情，先试 Python API（不做地址补全），挤爆时回退浏览器注入，回退路径同样不做地址补全。
    """
    result = asyncio.run(fetch_item_detail_stats_only(item_id, cookie_str))
    if result.get("success"):
        return result
    err = result.get("error", "")
    if "RGV587" not in err and "被挤爆" not in err:
        return result
    if not main_window or not hasattr(main_window, "_current_webview"):
        if log_fn:
            log_fn("检测到挤爆，但无可用浏览器页面，无法回退到浏览器注入")
        return result
    try:
        v = main_window._current_webview()
        if not v or not v.page():
            if log_fn:
                log_fn("检测到挤爆，但无可用浏览器页面，无法回退")
            return result
        if log_fn:
            log_fn("检测到挤爆，尝试浏览器注入采集...")
        from fetch_detail_browser import fetch_detail_raw_via_browser
        raw = fetch_detail_raw_via_browser(v.page(), item_id, cookie_str, log_fn=log_fn)
        if not raw:
            if log_fn:
                log_fn("浏览器注入采集失败")
            return result
        ret = raw.get("ret", [])
        if not ret or "SUCCESS::调用成功" not in str(ret[0]):
            err_msg = ret[0] if ret else str(raw)
            if log_fn:
                log_fn(f"浏览器注入返回失败: {err_msg}")
            return result
        parsed_data = _parse_detail(raw)
        # 回退路径也不做地址补全，仅统计用
        return {"success": True, "item_id": item_id, "raw": raw, "data": parsed_data}
    except Exception as e:
        if log_fn:
            log_fn(f"浏览器注入采集异常: {type(e).__name__}: {e}")
        return result


def fetch_item_detail_with_fallback(item_id: str, cookie_str: str, main_window=None, log_fn=None) -> dict:
    """
    先试 Python API，若返回挤爆（RGV587/被挤爆）则回退到浏览器注入采集。
    main_window 需有 _current_webview() 方法，且当前页面为 goofish.com 域。
    """
    result = asyncio.run(fetch_item_detail(item_id, cookie_str))
    if result.get("success"):
        return result
    err = result.get("error", "")
    if "RGV587" not in err and "被挤爆" not in err:
        return result
    if not main_window or not hasattr(main_window, "_current_webview"):
        if log_fn:
            log_fn("检测到挤爆，但无可用浏览器页面，无法回退到浏览器注入")
        return result
    try:
        v = main_window._current_webview()
        if not v or not v.page():
            if log_fn:
                log_fn("检测到挤爆，但无可用浏览器页面，无法回退")
            return result
        if log_fn:
            log_fn("检测到挤爆，尝试浏览器注入采集...")
        from fetch_detail_browser import fetch_detail_raw_via_browser
        raw = fetch_detail_raw_via_browser(v.page(), item_id, cookie_str, log_fn=log_fn)
        if not raw:
            if log_fn:
                log_fn("浏览器注入采集失败")
            return result
        ret = raw.get("ret", [])
        if not ret or "SUCCESS::调用成功" not in str(ret[0]):
            err_msg = ret[0] if ret else str(raw)
            if log_fn:
                log_fn(f"浏览器注入返回失败: {err_msg}")
            return result
        parsed_data = _parse_detail(raw)
        asyncio.run(_maybe_fill_addr_with_poi(parsed_data, cookie_str))
        return {"success": True, "item_id": item_id, "raw": raw, "data": parsed_data}
    except Exception as e:
        if log_fn:
            log_fn(f"浏览器注入采集异常: {type(e).__name__}: {e}")
        return result


def _to_bool(v) -> bool:
    """将接口可能返回的 '1'/'true'/1/True 转为 bool"""
    if v is None:
        return False
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)):
        return bool(v)
    if isinstance(v, str):
        return v.strip().lower() in ("1", "true", "yes", "是")
    return False


def _parse_item_post_fee_dto(data: dict, item_do: dict) -> dict:
    """
    从详情 API 解析运费/自提信息，供发布时与上家对齐（包邮 vs 仅自提）。
    返回 { "canFreeShipping": bool, "supportFreight": bool, "onlyTakeSelf": bool }。
    """
    # 1. 优先用接口直接返回的 itemPostFeeDTO
    raw = data.get("itemPostFeeDTO") or item_do.get("itemPostFeeDTO")
    if isinstance(raw, dict) and (raw.get("onlyTakeSelf") is not None or raw.get("canFreeShipping") is not None):
        return {
            "canFreeShipping": _to_bool(raw.get("canFreeShipping", True)),
            "supportFreight": _to_bool(raw.get("supportFreight", True)),
            "onlyTakeSelf": _to_bool(raw.get("onlyTakeSelf", False)),
        }
    # 2. 从价格标签推断：仅自提 vs 包邮
    tags = item_do.get("priceRelativeTags") or []
    only_self = False
    free_ship = False
    for t in tags:
        if not isinstance(t, dict):
            continue
        text = (t.get("text") or "").strip()
        tag_type = (t.get("tagType") or "").strip().lower()
        if "仅自提" in text or "自提" == text or tag_type in ("ziti", "onlytakeself"):
            only_self = True
            break
        if "包邮" in text or text == "包邮" or tag_type == "baoyou":
            free_ship = True
    if only_self:
        return {"canFreeShipping": False, "supportFreight": False, "onlyTakeSelf": True}
    if free_ship:
        return {"canFreeShipping": True, "supportFreight": True, "onlyTakeSelf": False}
    # 3. 默认按包邮（与当前发布行为一致）
    return {"canFreeShipping": True, "supportFreight": True, "onlyTakeSelf": False}


def _parse_detail(res_json: dict) -> dict:
    """从 API 返回中解析常用字段，含 desc、imageUrls 等供发布用"""
    data = res_json.get("data", {})
    item_do = data.get("itemDO", {})
    if not item_do:
        return {}

    share = item_do.get("shareData", {}) or {}
    info = {}
    try:
        if isinstance(share.get("shareInfoJsonString"), str):
            info = json.loads(share["shareInfoJsonString"]) or {}
    except Exception:
        pass

    main_params = (info.get("contentParams") or {}).get("mainParams") or {}
    header_params = (info.get("contentParams") or {}).get("headerParams") or {}

    # 所有图片 URL 列表（供一键发布用）
    image_infos = item_do.get("imageInfos") or []
    image_urls = []
    for img in image_infos:
        u = (img.get("url") or "").strip()
        if u:
            image_urls.append(u)
    main_pic = image_urls[0] if image_urls else ""

    # 商品描述：优先 itemDO.desc / description / content，其次从 share 等取
    desc = (
        (item_do.get("desc") or item_do.get("description") or item_do.get("content") or "")
        if isinstance(item_do.get("desc"), str) or isinstance(item_do.get("description"), str) or isinstance(item_do.get("content"), str)
        else ""
    )
    if not desc and isinstance(main_params.get("content"), str):
        desc = main_params.get("content", "") or ""
    # 若接口里描述和标题合一，可把标题当描述兜底
    title_raw = main_params.get("content") or item_do.get("title") or ""
    if not desc and title_raw:
        desc = title_raw

    # 类目：尽量拼出与发布接口一致的 itemCatDTO（catId, catName, channelCatId, tbCatId）
    category_id = item_do.get("categoryId")
    category_name = ""
    category_do = data.get("categoryDO") or data.get("category") or data.get("itemCategoryDO") or {}
    if isinstance(category_do, dict):
        category_name = category_do.get("categoryName") or category_do.get("name") or category_do.get("catName") or ""
    elif isinstance(category_do, str):
        category_name = category_do
    # 优先用 API 直接返回的 itemCatDTO；否则用 categoryDO / item_do 拼
    item_cat_dto = data.get("itemCatDTO") or item_do.get("itemCatDTO") or item_do.get("categoryDTO") or {}
    if isinstance(item_cat_dto, dict) and (item_cat_dto.get("catId") or item_cat_dto.get("channelCatId")):
        cat_id = str(item_cat_dto.get("catId") or item_cat_dto.get("categoryId") or category_id or "")
        cat_name = item_cat_dto.get("catName") or item_cat_dto.get("categoryName") or category_name
        channel_cat_id = str(item_cat_dto.get("channelCatId") or item_cat_dto.get("channelCategoryId") or cat_id or "")
        tb_cat_id = str(item_cat_dto.get("tbCatId") or item_cat_dto.get("tbCategoryId") or cat_id or "")
    else:
        cat_id = str(category_id or "")
        cat_name = category_name
        if isinstance(category_do, dict):
            channel_cat_id = str(category_do.get("channelCatId") or category_do.get("channelCategoryId") or cat_id or "")
            tb_cat_id = str(category_do.get("tbCatId") or category_do.get("tbCategoryId") or cat_id or "")
        else:
            channel_cat_id = cat_id
            tb_cat_id = cat_id
    # 发布用类目对象（四字段齐全时才给发布用；leafId 若有则带上，发布接口需要）
    item_cat_for_publish = None
    if cat_id and channel_cat_id and tb_cat_id:
        item_cat_for_publish = {
            "catId": cat_id,
            "catName": cat_name or ("类目-%s" % cat_id),
            "channelCatId": channel_cat_id,
            "tbCatId": tb_cat_id,
        }
        if isinstance(item_cat_dto, dict) and item_cat_dto.get("leafId") is not None:
            item_cat_for_publish["leafId"] = str(item_cat_dto.get("leafId"))

    # 上家发货地址：供采集发布时使用，与发布接口 itemAddrDTO 格式一致（area, city, divisionId, gps, poiId, poiName）
    item_addr_dto = data.get("itemAddrDTO") or item_do.get("itemAddrDTO") or item_do.get("sellerAddrDTO") or {}
    if not isinstance(item_addr_dto, dict) or not (item_addr_dto.get("divisionId") or item_addr_dto.get("area") or item_addr_dto.get("city")):
        seller_do = data.get("sellerDO") or data.get("b2cSellerDO") or {}
        if isinstance(seller_do, dict) and (seller_do.get("area") or seller_do.get("city") or seller_do.get("locationText")):
            item_addr_dto = {
                "area": str(seller_do.get("area") or ""),
                "city": str(seller_do.get("city") or ""),
                "divisionId": seller_do.get("divisionId"),
                "gps": str(seller_do.get("gps") or ""),
                "poiId": str(seller_do.get("poiId") or ""),
                "poiName": str(seller_do.get("poiName") or seller_do.get("locationText") or ""),
            }
    addr_for_publish = None
    if isinstance(item_addr_dto, dict) and (item_addr_dto.get("divisionId") or item_addr_dto.get("area") or item_addr_dto.get("city")):
        addr_for_publish = {
            "area": str(item_addr_dto.get("area") or ""),
            "city": str(item_addr_dto.get("city") or ""),
            "divisionId": item_addr_dto.get("divisionId") if item_addr_dto.get("divisionId") is not None else 0,
            "gps": str(item_addr_dto.get("gps") or ""),
            "poiId": str(item_addr_dto.get("poiId") or ""),
            "poiName": str(item_addr_dto.get("poiName") or ""),
        }
        if isinstance(item_addr_dto.get("divisionId"), (int, float)):
            addr_for_publish["divisionId"] = int(item_addr_dto["divisionId"])

    # SKU 列表：闲鱼详情里 skuList 有价格，idleItemSkuList 有 features.idlePvPairs（规格文案）和 quantity
    api_sku_list = item_do.get("skuList") or data.get("skuList") or []
    api_idle_sku_list = item_do.get("idleItemSkuList") or []
    sku_list = []
    raw_idle_item_sku_for_publish = []

    def _parse_idle_pv_pairs(s):
        """从 idlePvPairs 如 0#规格^0#单桌$0#尺寸^0#120x70cm羊脂玉白 解析出规格文案"""
        if not s or not isinstance(s, str):
            return ""
        parts = []
        for seg in s.split("$"):
            if "#" in seg:
                parts.append(seg.split("#")[-1].strip())
            elif seg.strip():
                parts.append(seg.strip())
        return " ".join(parts) if parts else ""

    def _parse_idle_pv_pairs_to_list(s):
        """从 idlePvPairs 如 0#大小^0#22 或 0#规格^0#单桌$0#尺寸^0#120x70cm 解析为 [(规格名, 规格值), ...]"""
        if not s or not isinstance(s, str):
            return []
        out = []
        for seg in s.split("$"):
            seg = seg.strip()
            if "^" in seg and "#" in seg:
                left, right = seg.split("^", 1)
                prop = left.split("#")[-1].strip() if left else ""
                val = right.split("#")[-1].strip() if right else ""
                if prop or val:
                    out.append((prop or "规格", val or ""))
        return out

    for i, sku in enumerate(api_sku_list):
        if not isinstance(sku, dict):
            continue
        price_cent = sku.get("priceInCent") or sku.get("price")
        if price_cent is None:
            continue
        try:
            price_cent = int(price_cent)
        except (TypeError, ValueError):
            continue
        # 同序取 idleItemSkuList 的 features 与 quantity
        idle_sku = api_idle_sku_list[i] if i < len(api_idle_sku_list) and isinstance(api_idle_sku_list[i], dict) else {}
        features = idle_sku.get("features") or {}
        if isinstance(features, dict):
            spec_text = _parse_idle_pv_pairs(features.get("idlePvPairs") or "")
        else:
            spec_text = ""
        quantity = idle_sku.get("quantity")
        if quantity is None:
            quantity = 1
        try:
            quantity = int(quantity)
        except (TypeError, ValueError):
            quantity = 1
        sku_list.append({
            "spec": spec_text or sku.get("spec") or sku.get("specText") or sku.get("name") or "",
            "price": price_cent / 100.0,
            "priceInCent": price_cent,
            "quantity": quantity,
            "features": features,
        })
        # 供发布用：保留 features + priceInCent + quantity，不传 itemId/inventoryId
        raw_idle_item_sku_for_publish.append({
            "features": {k: v for k, v in (features or {}).items() if isinstance(v, (str, int, float)) and v is not None},
            "priceInCent": price_cent,
            "quantity": quantity,
        })

    # 若只有 idleItemSkuList 没有 skuList，从 idleItemSkuList 取 quantity，价格用 minPrice
    if not sku_list and api_idle_sku_list:
        min_price = item_do.get("minPrice") or item_do.get("soldPrice") or 0
        try:
            min_price_cent = int(min_price) if int(min_price) > 100 else int(float(min_price) * 100)
        except (TypeError, ValueError):
            min_price_cent = 0
        for idle_sku in api_idle_sku_list:
            if not isinstance(idle_sku, dict):
                continue
            features = idle_sku.get("features") or {}
            spec_text = _parse_idle_pv_pairs(features.get("idlePvPairs") or "") if isinstance(features, dict) else ""
            qty = idle_sku.get("quantity") or 1
            try:
                qty = int(qty)
            except (TypeError, ValueError):
                qty = 1
            sku_list.append({
                "spec": spec_text,
                "price": min_price_cent / 100.0,
                "priceInCent": min_price_cent,
                "quantity": qty,
                "features": features,
            })
            raw_idle_item_sku_for_publish.append({
                "features": {k: v for k, v in (features or {}).items() if isinstance(v, (str, int, float)) and v is not None},
                "priceInCent": min_price_cent,
                "quantity": qty,
            })

    # 供发布接口 mtop.idle.pc.idleitem.publish 使用的完整 SKU 结构：itemProperties + publishItemSkuList（仅当有规格时）
    publish_item_properties = []
    publish_item_sku_list = []
    if raw_idle_item_sku_for_publish:
        prop_to_values = {}  # 规格名 -> set(规格值)
        for raw_sku in raw_idle_item_sku_for_publish:
            features = raw_sku.get("features") or {}
            pairs = _parse_idle_pv_pairs_to_list(features.get("idlePvPairs") or "")
            for prop_name, prop_val in pairs:
                if prop_name not in prop_to_values:
                    prop_to_values[prop_name] = set()
                if prop_val:
                    prop_to_values[prop_name].add(prop_val)
        if prop_to_values:
            publish_item_properties = [
                {
                    "propertyName": pname,
                    "supportImage": True,
                    "propertyValues": [{"propertyValue": v} for v in sorted(prop_to_values[pname])] + [{}],
                }
                for pname in sorted(prop_to_values.keys())
            ]
            for raw_sku in raw_idle_item_sku_for_publish:
                features = raw_sku.get("features") or {}
                pairs = _parse_idle_pv_pairs_to_list(features.get("idlePvPairs") or "")
                property_list = [{"propertyText": pn, "valueText": pv} for pn, pv in pairs if pn or pv]
                publish_item_sku_list.append({
                    "priceInCent": str(raw_sku.get("priceInCent", 0)),
                    "quantity": int(raw_sku.get("quantity", 1)),
                    "propertyList": property_list if property_list else [{"propertyText": "规格", "valueText": "默认"}],
                })

    # 卖家昵称与卖家 ID：优先 shareData.headerParams，否则从 sellerDO 取（供留言接口等使用）
    seller_do = data.get("sellerDO") or data.get("b2cSellerDO") or {}
    seller_nick = (header_params.get("title") or "").strip()
    if not seller_nick and isinstance(seller_do, dict):
        seller_nick = (
            seller_do.get("nick")
            or seller_do.get("sellerNick")
            or seller_do.get("nickname")
            or seller_do.get("name")
            or seller_do.get("userNick")
            or seller_do.get("fishNick")
            or seller_do.get("title")
            or ""
        )
        if isinstance(seller_nick, str):
            seller_nick = seller_nick.strip()
        else:
            seller_nick = str(seller_nick or "").strip()

    seller_id_raw = None
    if isinstance(seller_do, dict):
        seller_id_raw = seller_do.get("userId") or seller_do.get("sellerId") or seller_do.get("id")
    if seller_id_raw is None:
        seller_id_raw = header_params.get("userId") or header_params.get("sellerId")
    try:
        seller_id = int(seller_id_raw) if seller_id_raw is not None else None
    except (TypeError, ValueError):
        seller_id = None

    return {
        "itemId": item_do.get("itemId"),
        "title": title_raw,
        "desc": desc,
        "price": item_do.get("minPrice") or item_do.get("soldPrice") or main_params.get("extra", {}).get("soldPrice") or "",
        "maxPrice": item_do.get("maxPrice"),
        "sellerNick": seller_nick,
        "sellerId": seller_id,
        "sellerAvatar": header_params.get("userAvatar") or "",
        "mainPic": main_pic,
        "imageUrls": image_urls,
        "browseCnt": item_do.get("browseCnt"),
        "soldCnt": item_do.get("soldCnt"),
        "wantCnt": item_do.get("wantCnt"),
        "collectCnt": item_do.get("collectCnt"),
        "quantity": item_do.get("quantity"),
        "categoryId": category_id,
        "categoryName": category_name or "",
        "itemCatDTO": item_cat_for_publish,
        "skuList": sku_list,
        "rawIdleItemSkuForPublish": raw_idle_item_sku_for_publish,
        "publishItemProperties": publish_item_properties,
        "publishItemSkuList": publish_item_sku_list,
        "itemAddrDTO": addr_for_publish,
        "url": f"https://www.goofish.com/item?id={item_do.get('itemId')}",
        # 商品属性（品牌、成色等），发布时需一并提交 itemLabelExtList
        "itemLabelExtList": item_do.get("itemLabelExtList") or [],
        # 运费/自提：供发布时与上家对齐（包邮 vs 仅自提）
        "itemPostFeeDTO": _parse_item_post_fee_dto(data, item_do),
    }


def _addr_is_complete(addr: dict) -> bool:
    """判断地址是否包含发布所需关键字段"""
    if not addr or not isinstance(addr, dict):
        return False
    return bool(addr.get("poiId") and addr.get("divisionId") and addr.get("gps"))


def fill_item_addr_if_incomplete(addr: dict, cookie_str: str) -> dict:
    """
    若地址不完整（缺 poiId/divisionId/gps）则用高德/闲鱼 POI 接口按城市关键词补全。
    供同步调用方（如待发布列表发布）复用，与一键采集发布同源逻辑。
    返回可用于发布的地址 dict，失败则返回原 addr。
    """
    if not addr or not isinstance(addr, dict) or not cookie_str:
        return addr or {}
    if _addr_is_complete(addr):
        return addr
    parsed = {"itemAddrDTO": addr}
    try:
        asyncio.run(_maybe_fill_addr_with_poi(parsed, cookie_str))
    except Exception as e:
        _log_addr(f"待发布地址补全异常: {e}")
    return parsed.get("itemAddrDTO") or addr


def _log_addr(msg: str) -> None:
    try:
        from loguru import logger
        logger.info(msg)
    except Exception:
        print("[fetch_item_detail] " + msg)


async def _maybe_fill_addr_with_poi(parsed_data: dict, cookie_str: str) -> bool:
    """若采集地址不完整，尝试通过城市关键词 + 高德/闲鱼 POI 接口补全"""
    if not parsed_data or not cookie_str:
        return False
    addr = parsed_data.get("itemAddrDTO")
    if _addr_is_complete(addr):
        return False
    keyword = ""
    if isinstance(addr, dict):
        keyword = addr.get("area") or addr.get("city") or ""
    keyword = (keyword or "").strip()
    if not keyword:
        return False
    poi_addr = await _fetch_poi_by_keyword(keyword, cookie_str)
    if poi_addr:
        parsed_data["itemAddrDTO"] = poi_addr
        parsed_data["itemAddrResolvedKeyword"] = keyword
        _log_addr(f"地址补全成功 keyword={keyword} -> poiName={poi_addr.get('poiName')} poiId={poi_addr.get('poiId')}")
        return True
    _log_addr(f"地址补全失败 keyword={keyword} 高德/闲鱼接口均未返回有效 POI")
    return False


def _is_province_or_city_name(name: str) -> bool:
    """判断是否为省/市名（这些不能作为具体建筑物）"""
    if not name or not isinstance(name, str):
        return True
    s = name.strip()
    return s.endswith("省") or s.endswith("市") or s == "自治区"


def _save_poi_to_local_json(keyword: str, result: dict) -> None:
    """将单条 POI 写入本地 JSON 文件（读全量、更新 key、写回），便于下次采集直接读本地。"""
    global _poi_memory_cache, _poi_json_path
    if not keyword or not result or not isinstance(result, dict):
        return
    key = (keyword or "").strip()
    if not key or not _addr_is_complete(result):
        return
    try:
        data = {}
        if os.path.isfile(_poi_json_path):
            with open(_poi_json_path, "r", encoding="utf-8") as f:
                data = json.load(f)
        if not isinstance(data, dict):
            data = {}
        data[key] = result
        os.makedirs(os.path.dirname(_poi_json_path), exist_ok=True)
        with open(_poi_json_path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    except Exception as e:
        _log_addr(f"写 POI 本地 JSON 失败 keyword={key}: {e}")


def load_poi_cache_for_collect() -> None:
    """采集开始时调用：先从数据库拉全量 POI 写入本地 JSON 并灌入内存；若数据库不可用则从本地 JSON 加载到内存。"""
    global _poi_memory_cache, _poi_json_path
    _poi_memory_cache.clear()
    try:
        from db import db_manager as _dm
        all_poi = _dm.get_all_amap_poi_cache()
        if all_poi:
            _poi_memory_cache.update(all_poi)
            os.makedirs(os.path.dirname(_poi_json_path), exist_ok=True)
            with open(_poi_json_path, "w", encoding="utf-8") as f:
                json.dump(all_poi, f, ensure_ascii=False, indent=2)
            _log_addr(f"POI 缓存已从数据库加载 {len(_poi_memory_cache)} 条并写入本地 JSON")
            return
    except Exception as e:
        _log_addr(f"从数据库加载 POI 缓存失败: {e}")
    if os.path.isfile(_poi_json_path):
        try:
            with open(_poi_json_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                for k, v in data.items():
                    if k and isinstance(v, dict) and _addr_is_complete(v):
                        _poi_memory_cache[k] = v
                _log_addr(f"POI 缓存已从本地 JSON 加载 {len(_poi_memory_cache)} 条")
        except Exception as e:
            _log_addr(f"从本地 JSON 加载 POI 缓存失败: {e}")


async def _fetch_poi_by_keyword(keyword: str, cookie_str: str) -> Optional[dict]:
    """根据关键词调用高德 POI 搜索或 Geocode+闲鱼接口，返回完整 itemAddrDTO。优先读内存/本地缓存，无缓存再走 API，拿到后写回缓存与数据库。"""
    if not keyword or not cookie_str:
        return None
    key = (keyword or "").strip()
    if not key:
        return None
    # 1) 先读内存缓存（采集前已通过 load_poi_cache_for_collect 灌入）
    cached = _poi_memory_cache.get(key)
    if cached and isinstance(cached, dict) and _addr_is_complete(cached):
        _log_addr(f"高德 POI 内存缓存命中 keyword={key}")
        return cached
    db_manager = None
    try:
        from db import db_manager as _dm
        db_manager = _dm
        cached = db_manager.get_amap_poi_cache(key)
        if cached and isinstance(cached, dict):
            if _addr_is_complete(cached):
                _log_addr(f"高德 POI 数据库缓存命中 keyword={key}")
                _poi_memory_cache[key] = cached
                return cached
            _log_addr(f"高德 POI 缓存有数据但地址不完整未使用 keyword={key}（缺 poiId/divisionId/gps 之一）")
    except Exception as e:
        _log_addr(f"读高德缓存异常: {e}")

    def _save_cache(res: dict) -> dict:
        if res and _addr_is_complete(res):
            _poi_memory_cache[key] = res
            _save_poi_to_local_json(key, res)
            if db_manager:
                try:
                    db_manager.set_amap_poi_cache(key, res)
                    _log_addr(f"高德 POI 已写入缓存 keyword={key}")
                except Exception as e:
                    _log_addr(f"写高德缓存异常: {e}")
        return res

    # 1. 尝试高德地点搜索（需 Web 服务 key），选第 3 条或之后的具体建筑物
    if AMAP_WEB_KEY:
        pois = await _search_amap_poi_list(keyword)
        concrete = []
        for p in pois:
            name = (p.get("name") or "").strip()
            if not name or not p.get("location") or "," not in str(p.get("location", "")):
                continue
            if _is_province_or_city_name(name) or name == keyword:
                continue
            concrete.append(p)
        idx = 2 if len(concrete) > 2 else (1 if len(concrete) > 1 else 0)
        selected = concrete[idx] if concrete else None
        if selected:
            loc = (selected.get("location") or "").strip()
            lng, lat = loc.split(",", 1)
            lng_s, lat_s = lng.strip(), lat.strip()
            gps = f"{lat_s},{lng_s}"
            division = selected.get("adcode") or ""
            try:
                division = int(division)
            except (TypeError, ValueError):
                division = 0
            if division == 0 and lng_s and lat_s:
                division = await _get_adcode_by_location(lng_s, lat_s)
            return _save_cache({
                "area": str(selected.get("adname") or ""),
                "city": str(selected.get("cityname") or selected.get("pname") or keyword),
                "divisionId": division,
                "gps": gps,
                "poiId": str(selected.get("id") or ""),
                "poiName": str(selected.get("name") or ""),
            })
        # 2. 高德 Geocode + 闲鱼 mtop.taobao.idle.local.poi.get
        result = await _fallback_geocode_and_xianyu_poi(keyword, cookie_str)
        if result:
            return _save_cache(result)
    # 3. 兜底：内置城市中心坐标 + 闲鱼 POI 接口
    # 注意：mtop.taobao.idle.local.poi.get 可能返回当前用户默认地址而非坐标处 POI，需校验城市
    coords = CITY_CENTER_COORDS.get(keyword)
    if coords:
        result = await _call_xianyu_poi_get(coords[0], coords[1], cookie_str, city_hint=keyword)
        if result and _city_matches_keyword(result.get("city") or "", keyword):
            return _save_cache(result)
        if result:
            _log_addr(f"闲鱼 POI 接口返回城市={result.get('city')} 与上家={keyword} 不符，已忽略")
    return None


def _city_matches_keyword(returned_city: str, keyword: str) -> bool:
    """校验返回的城市是否与上家关键词一致（闲鱼接口可能返回用户默认地址）"""
    rc = (returned_city or "").strip()
    kw = (keyword or "").strip()
    if not kw:
        return True
    if not rc:
        return False
    return kw in rc or rc in kw or kw == rc


async def _call_xianyu_poi_get(lng: float, lat: float, cookie_str: str, city_hint: str = "", area_hint: str = "") -> Optional[dict]:
    """调用闲鱼 mtop.taobao.idle.local.poi.get，根据经纬度获取 POI，返回 itemAddrDTO"""
    from utils.xianyu_utils import trans_cookies, generate_sign

    cookies = trans_cookies(cookie_str)
    token = (cookies.get("_m_h5_tk") or "").split("_")[0]
    if not token:
        return None
    data_obj = {"longitude": lng, "latitude": lat}
    data_val = json.dumps(data_obj, separators=(",", ":"), ensure_ascii=False)
    params = {
        "jsv": "2.7.2",
        "appKey": "34839810",
        "t": str(int(time.time() * 1000)),
        "sign": "",
        "v": "1.0",
        "type": "originaljson",
        "accountSite": "xianyu",
        "dataType": "json",
        "timeout": "20000",
        "api": "mtop.taobao.idle.local.poi.get",
        "sessionOption": "AutoLoginOnly",
        "spm_cnt": "a21ybx.publish.0.0",
    }
    params["sign"] = generate_sign(params["t"], token, data_val)
    headers = {
        "accept": "application/json",
        "content-type": "application/x-www-form-urlencoded",
        "origin": "https://www.goofish.com",
        "referer": "https://www.goofish.com/",
        "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/133.0.0.0 Safari/537.36",
        "cookie": cookie_str,
    }
    url = "https://h5api.m.goofish.com/h5/mtop.taobao.idle.local.poi.get/1.0/"
    try:
        async with aiohttp.ClientSession() as session:
            async with session.post(url, params=params, data={"data": data_val}, headers=headers, timeout=10) as resp:
                poi_resp = await resp.json()
    except Exception:
        return None
    ret = poi_resp.get("ret", [])
    if not ret or "SUCCESS::调用成功" not in str(ret[0]):
        return None
    selected = (poi_resp.get("data") or {}).get("selectedPoi") or {}
    if not selected:
        return None
    lat_str = str(selected.get("latitude") or lat)
    lng_str = str(selected.get("longitude") or lng)
    gps = f"{lat_str},{lng_str}"
    division = selected.get("divisionId") or 0
    try:
        division = int(division)
    except (TypeError, ValueError):
        division = 0
    return {
        "area": str(selected.get("area") or area_hint),
        "city": str(selected.get("city") or city_hint),
        "divisionId": division,
        "gps": gps,
        "poiId": str(selected.get("poiId") or selected.get("aoiId") or ""),
        "poiName": str(selected.get("poiName") or selected.get("poi") or selected.get("aoi") or ""),
    }


async def _fallback_geocode_and_xianyu_poi(keyword: str, cookie_str: str) -> Optional[dict]:
    """高德地理编码 + 闲鱼 POI 接口（需高德 Web 服务 key）"""
    if not AMAP_WEB_KEY:
        return None
    try:
        async with aiohttp.ClientSession() as session:
            params = {"address": keyword, "output": "json", "key": AMAP_WEB_KEY}
            async with session.get(AMAP_GEOCODE_API, params=params, timeout=10) as resp:
                geo = await resp.json()
    except Exception:
        return None
    if not geo or geo.get("status") != "1":
        return None
    geocodes = geo.get("geocodes") or []
    if not geocodes:
        return None
    location = (geocodes[0].get("location") or "").strip()
    if not location or "," not in location:
        return None
    lng_s, lat_s = location.split(",", 1)
    try:
        lng_f = float(lng_s.strip())
        lat_f = float(lat_s.strip())
    except ValueError:
        return None
    area_hint = geocodes[0].get("district") or ""
    city_hint = geocodes[0].get("city") or geocodes[0].get("province") or keyword
    result = await _call_xianyu_poi_get(lng_f, lat_f, cookie_str, city_hint=city_hint, area_hint=area_hint)
    if result and _city_matches_keyword(result.get("city") or "", city_hint):
        result["area"] = result.get("area") or area_hint
        result["city"] = result.get("city") or city_hint
        return result
    if result:
        _log_addr(f"闲鱼 POI 返回 city={result.get('city')} 与 Geocode 城市={city_hint} 不符，已忽略")
    return None


async def _get_adcode_by_location(lng: str, lat: str) -> int:
    """逆地理编码：根据经纬度获取 adcode（行政区划代码）"""
    if not lng or not lat or not AMAP_WEB_KEY:
        return 0
    loc = f"{lng.strip()},{lat.strip()}"
    try:
        async with aiohttp.ClientSession() as session:
            params = {"location": loc, "output": "json", "key": AMAP_WEB_KEY}
            async with session.get("https://restapi.amap.com/v3/geocode/regeo", params=params, timeout=10) as resp:
                j = await resp.json()
    except Exception:
        return 0
    if not j or j.get("status") != "1":
        _log_addr(f"高德逆地理未返回有效结果 location={loc} status={j.get('status') if j else None} infocode={j.get('infocode')} info={j.get('info')}")
        return 0
    regeo = j.get("regeocode") or {}
    comp = regeo.get("addressComponent") or {}
    adcode = comp.get("adcode") or ""
    try:
        return int(adcode)
    except (TypeError, ValueError):
        return 0


async def _search_amap_poi_list(keyword: str) -> List[dict]:
    """调用高德地点搜索接口返回 POI 列表"""
    params = {
        "keywords": keyword,
        "offset": 20,
        "page": 1,
        "extensions": "all",
        "key": AMAP_WEB_KEY,
    }
    try:
        async with aiohttp.ClientSession() as session:
            async with session.get("https://restapi.amap.com/v3/place/text", params=params, timeout=10) as resp:
                data = await resp.json()
    except Exception as e:
        _log_addr(f"高德 POI 请求异常 keyword={keyword}: {e}")
        return []
    if not data or data.get("status") != "1":
        # 高德未返回 POI 时打日志，便于排查：配额超限(10003)、访问过频(10004)、key 无效(10001) 等
        info = data.get("info", "") if data else ""
        infocode = data.get("infocode", "") if data else ""
        _log_addr(f"高德 POI 未返回有效结果 keyword={keyword} status={data.get('status') if data else None} infocode={infocode} info={info}")
        return []
    return data.get("pois") or []


def main():
    item_arg = None
    cookie_str = None

    args = sys.argv[1:]
    i = 0
    while i < len(args):
        if args[i] in ("-c", "--cookie") and i + 1 < len(args):
            cookie_str = args[i + 1]
            i += 2
        else:
            item_arg = args[i]
            i += 1

    item_id = extract_item_id(item_arg) if item_arg else ""

    if not item_id:
        print("用法: python fetch_item_detail.py <商品ID或URL> [-c \"Cookie\"]")
        print("示例: python fetch_item_detail.py 1013722987216")
        print("      python fetch_item_detail.py https://www.goofish.com/item?id=1013722987216")
        print()
        item_arg = input("请输入商品 ID 或 URL: ").strip()
        item_id = extract_item_id(item_arg)

    if not item_id:
        print("\n错误: 未提供商品 ID")
        sys.exit(1)

    if not cookie_str:
        print("\n请粘贴闲鱼 Cookie：")
        cookie_str = input().strip()
        if cookie_str and cookie_str.lower().startswith("cookie:"):
            cookie_str = cookie_str[7:].strip()

    if not cookie_str:
        print("\n错误: 未提供 Cookie")
        sys.exit(1)

    print(f"\n正在获取商品详情... 商品ID: {item_id}")
    result = asyncio.run(fetch_item_detail(item_id, cookie_str))

    print("\n" + "=" * 60)
    if result.get("success"):
        d = result.get("data", {})
        print("  商品详情获取成功（纯 API，无需浏览器）")
        print(f"  商品ID: {d.get('itemId')}")
        print(f"  标题: {d.get('title', '')[:80]}{'...' if len(d.get('title', '')) > 80 else ''}")
        print(f"  描述长度: {len(d.get('desc', ''))} 字")
        print(f"  图片数: {len(d.get('imageUrls', []))}")
        print(f"  价格: {d.get('price')}")
        if d.get("maxPrice"):
            print(f"  价格区间: {d.get('price')} - {d.get('maxPrice')}")
        if d.get("categoryName") or d.get("categoryId"):
            print(f"  类目: {d.get('categoryName') or '(无名称)'} (categoryId: {d.get('categoryId')})")
        if d.get("itemCatDTO"):
            print(f"  发布用类目 itemCatDTO: {d.get('itemCatDTO')}")
        print(f"  卖家: {d.get('sellerNick')}")
        print(f"  浏览量: {d.get('browseCnt')} | 已售: {d.get('soldCnt')}")
        print(f"  URL: {d.get('url')}")
        # ---------- 详情 API 日志（便于排查是否返回 SKU） ----------
        print("\n  【详情 API 日志】")
        raw = result.get("raw", {})
        api_data = raw.get("data", {})
        item_do = api_data.get("itemDO", {})
        print("    API 返回 data 的键: %s" % list(api_data.keys()))
        print("    API 返回 itemDO 的键: %s" % list(item_do.keys()))
        sku_keys = [k for k in item_do.keys() if "sku" in k.lower()]
        if sku_keys:
            print("    itemDO 中与 SKU 相关的键: %s" % sku_keys)
            for k in sku_keys:
                v = item_do[k]
                if isinstance(v, list):
                    print("      %s: 列表，长度=%d，首条预览=%s" % (k, len(v), json.dumps(v[0] if v else {}, ensure_ascii=False)[:200]))
                else:
                    print("      %s: %s" % (k, repr(v)[:150]))
        else:
            print("    itemDO 中无 sku 相关键（API 未返回 SKU 或字段名不同）")
        sku_list = d.get("skuList", [])
        print("    解析出的 skuList 条数: %d" % len(sku_list))
        if sku_list:
            print("    解析出的 skuList 内容: %s" % json.dumps(sku_list, ensure_ascii=False))
    else:
        print("  获取失败")
        print(f"  错误: {result.get('error', '未知')}")
    print("=" * 60 + "\n")


if __name__ == "__main__":
    main()
