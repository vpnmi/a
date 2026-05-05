# -*- coding: utf-8 -*-
"""
闲鱼发布与编辑商品（一个脚本两套逻辑）

1) 发布（网页端，默认）
   - 调用 mtop.idle.pc.idleitem.publish，用网页 Cookie（cookie.txt、_m_h5_tk）
   - 用法: python publish_1688item.py --image-file ./pic.jpg --title "标题" --price 11
   - 根据别人商品直接发布: python publish_1688item.py --from-item 1013722987216

2) 编辑（微信端，加 --edit）
   - 调用 mtop.idle.wx.idleitem.edit，用微信 c 参数（wx_c.txt 或 --wx-c）
   - 用法: python publish_1688item.py --edit --item-id 1019677229731 --title "新标题" --price 45

图片：--image-file 会先上传（发布用网页 Cookie，编辑时也复用同一上传接口+ cookie.txt）。
--from-item：先拉取该商品详情（标题、描述、图片、价格），再发布到自己店铺；可用 --title/--desc/--price 覆盖。
"""
import os
import sys
import json
import time
import argparse
import asyncio
import aiohttp
from urllib.parse import urlencode, quote

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, SCRIPT_DIR)
from utils.xianyu_utils import trans_cookies, generate_sign

try:
    import requests
except ImportError:
    requests = None
try:
    import zstandard as zstd
except ImportError:
    zstd = None


# 写死类目已注释，不再使用默认类目 ID
# # 默认分类：游戏-游戏其他（抓包用，可改）
# DEFAULT_CAT = {
#     "catId": "50023914",
#     "catName": "游戏其他",
#     "channelCatId": "201409706",
#     "tbCatId": "50010609",
# }
#
# # 1688 发布默认类目：家具（沙发）
# DEFAULT_CAT_1688 = {
#     "catId": "50025401",
#     "catName": "类目-50025401",
#     "channelCatId": "126866820",
#     "tbCatId": "50020632",
# }

# 默认地址：上海松江（可改为你自己的 divisionId/poiId）
DEFAULT_ADDR = {
    "area": "松江区",
    "city": "上海",
    "divisionId": 310117,
    "gps": "31.11352,121.287332",
    "poiId": "B00155L4DF",
    "poiName": "丽水豪庭",
}

# 闲鱼图片上传接口（stream-upload.goofish.com）
UPLOAD_API_URL = "https://stream-upload.goofish.com/api/upload.api"
UPLOAD_QUERY = {"floderId": "0", "appkey": "fleamarket", "_input_charset": "utf-8"}


def _to_bool_post_fee(v) -> bool:
    """将接口/JSON 可能返回的 '1'/'true'/1 转为 bool"""
    if v is None:
        return False
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)):
        return bool(v)
    if isinstance(v, str):
        return v.strip().lower() in ("1", "true", "yes", "是")
    return False


# 闲鱼要求 SKU 属性项名称 1-20 个字符，超长会报 ITEM_SKU_PROPERTY_VALUE_NAME_LENGTH_ILLEGAL。
# 设为 30 可减少长规格名截断后前 20 字相同导致的 SKU 重复；若接口仍报长度非法再改回 20 并依赖截断后后缀去重。
_SKU_PROP_VALUE_MAX_LEN = 30


def _truncate_sku_prop_value(s: str) -> str:
    """将规格值截断为允许的最大字符数，避免超长报错。"""
    if s is None:
        return ""
    t = str(s).strip()
    if len(t) > _SKU_PROP_VALUE_MAX_LEN:
        return t[:_SKU_PROP_VALUE_MAX_LEN]
    return t


def _truncate_and_dedupe_prop_value(v: str, seen: set, max_len: int = 20):
    """截断到 max_len 后若与 seen 重复，则用短后缀（·2、·3…）保证唯一且总长不超过 max_len。
    返回 (final_value, t20_for_mapping)：后者为用于与 SKU 行对齐的 20 字键（同一 t20 可能对应多条 final）。"""
    v = _truncate_sku_prop_value(v)
    if not v:
        return "", ""
    base_len = max(1, max_len - 3)  # 留出 "·99" 等后缀
    if len(v) > max_len:
        v = v[:max_len]
    t20 = v[:20]
    if v not in seen:
        return v, t20
    base = v[:base_len]
    for i in range(2, 100):
        candidate = base + "·" + str(i)
        if len(candidate) > max_len:
            candidate = (base[: max_len - len("·" + str(i))]) + "·" + str(i)
        if candidate not in seen:
            return candidate, t20
    return base + "·2", t20


def _normalize_item_properties_2_150(item_properties: list):
    """闲鱼要求每个规格项 2–150 个「不重复」属性值。不足时用该维度已有真实取值复制补足，不用「默认」替代未采集到的分类名。
    属性值先按 _SKU_PROP_VALUE_MAX_LEN 截断；若截断后同一维度内重复则加后缀·2、·3 去重（总长不超过 20 以满足接口）。
    多规格只允许一个属性上传图片：仅「颜色」维度（若有）或第一个维度 supportImage=True，其余为 False。
    返回 (out, dim_queues)：dim_queues[i] = [(t20, final_value), ...]，供 SKU 的 valueText 按序对齐。"""
    if not item_properties or not isinstance(item_properties, list):
        return (item_properties or [], [])
    # 确定哪个维度允许带图：优先颜色，否则第一个
    image_dim_index = 0
    for i, p in enumerate(item_properties):
        if isinstance(p, dict) and (p.get("propertyName") or "").strip() == "颜色":
            image_dim_index = i
            break
    out = []
    dim_queues = []
    for i, p in enumerate(item_properties):
        if not isinstance(p, dict):
            dim_queues.append([])
            continue
        p = dict(p)
        pv = p.get("propertyValues") or []
        valid = []
        seen = set()
        queue_row = []
        # 仅颜色维度（或第一个维度）保留 propertyValueImage，其余维度不带图
        allow_image = i == image_dim_index
        for x in pv:
            if isinstance(x, dict) and "propertyValue" in x:
                v = x.get("propertyValue")
                if v is not None and str(v).strip() != "":
                    v, t20 = _truncate_and_dedupe_prop_value(v, seen, max_len=20)
                    if v:
                        seen.add(v)
                        queue_row.append((t20, v))
                        entry = {"propertyValue": v}
                        if allow_image and x.get("propertyValueImage"):
                            entry["propertyValueImage"] = x.get("propertyValueImage")
                        valid.append(entry)
        if len(valid) > 150:
            valid = valid[:150]
            queue_row = queue_row[:150]
        elif len(valid) < 2 and valid:
            while len(valid) < 2:
                first = valid[0]
                dup = {"propertyValue": first["propertyValue"]}
                if allow_image and first.get("propertyValueImage"):
                    dup["propertyValueImage"] = first["propertyValueImage"]
                valid.append(dup)
                queue_row.append((queue_row[0][0], first["propertyValue"]))
        elif not valid:
            dim_queues.append([])
            continue
        # 与闲鱼详情 dump 一致：propertyValues 末尾带空对象 {}
        p["propertyValues"] = valid + [{}]
        p["supportImage"] = allow_image
        out.append(p)
        dim_queues.append(queue_row)
    return out, dim_queues


# 闲鱼 PC 发布接口（抓包 skutu.saz #125）：规格图需 propertyValueImg 对象 + propertyImageList，否则 SKU 图不显示
def _sku_image_url_to_value_img(url: str, height: int = 800, width: int = 800) -> dict:
    """将规格图 URL 转为接口要求的 propertyValueImg 对象。"""
    if not url or not isinstance(url, str) or not url.strip().startswith(("http://", "https://")):
        return None
    return {
        "extraInfo": {"isH": "false", "isT": "false", "raw": "false"},
        "isQrCode": False,
        "url": url.strip(),
        "heightSize": height,
        "widthSize": width,
        "type": 0,
        "status": "done",
    }


def _ensure_property_value_img_and_build_image_list(item_properties: list):
    """
    为 itemProperties 中带 propertyValueImage（字符串）的条目补充 propertyValueImg（对象），
    并返回 propertyImageList（抓包中规格图需此列表）。原地修改 item_properties。
    """
    property_image_list = []
    for p in item_properties or []:
        if not isinstance(p, dict):
            continue
        pname = (p.get("propertyName") or "").strip()
        for x in p.get("propertyValues") or []:
            if not isinstance(x, dict):
                continue
            url = (x.get("propertyValueImage") or "").strip()
            if not url or not url.startswith(("http://", "https://")):
                continue
            img_obj = _sku_image_url_to_value_img(url)
            if img_obj:
                x["propertyValueImg"] = img_obj
                pval = (x.get("propertyValue") or "").strip()
                if pval:
                    property_image_list.append({
                        "property": {"propertyText": pname, "valueText": pval},
                        "url": url,
                    })
    return property_image_list


# 闲鱼规则：规格1 一般用颜色，规格2 用剩下的（尺寸/尺码等），propertyList 与 itemProperties 同序
_XIANYU_PROP_ORDER = ("颜色", "尺寸")


def _reorder_properties_and_sku_like_xianyu(item_properties: list, item_sku_list: list):
    """将 itemProperties 按闲鱼规则重排：规格1=颜色、规格2=剩下的（尺寸等），并同步重排每个 SKU 的 propertyList。返回 (props, sku_list)。"""
    if not item_properties or not item_sku_list:
        return item_properties or [], item_sku_list or []
    names = [p.get("propertyName") or "" for p in item_properties if isinstance(p, dict)]
    if not names:
        return item_properties, item_sku_list
    # 目标顺序：先 颜色（若存在），再 尺寸（若存在），再按原顺序补其余
    ordered = []
    seen = set()
    for k in _XIANYU_PROP_ORDER:
        if k in names and k not in seen:
            seen.add(k)
            idx = names.index(k)
            ordered.append((idx, item_properties[idx]))
    for i, p in enumerate(item_properties):
        n = p.get("propertyName") or ""
        if n not in seen:
            seen.add(n)
            ordered.append((i, p))
    ordered_props = [p for _, p in ordered]
    name_order = [p.get("propertyName") or "" for p in ordered_props]
    first_val_by_dim = {}
    for op in ordered_props:
        n = op.get("propertyName") or ""
        pv = op.get("propertyValues") or []
        if n and pv and isinstance(pv[0], dict):
            first_val_by_dim[n] = (pv[0].get("propertyValue") or "").strip()
    # 每个 SKU 的 propertyList 按 name_order 重排；缺维时用该维度第一个真实取值，不用「默认」
    out_skus = []
    for sku in item_sku_list:
        if not isinstance(sku, dict):
            out_skus.append(sku)
            continue
        pl = sku.get("propertyList") or []
        by_name = {str(x.get("propertyText") or "").strip(): x for x in pl if isinstance(x, dict)}
        new_pl = []
        for n in name_order:
            vt = first_val_by_dim.get(n, "")
            if n in by_name and isinstance(by_name[n], dict):
                vt = (by_name[n].get("valueText") or "").strip() or vt
            if vt:
                new_pl.append({"propertyText": n, "valueText": vt})
        if not new_pl and pl:
            new_pl = [{"propertyText": (x.get("propertyText") or "规格"), "valueText": (x.get("valueText") or "").strip()} for x in pl if isinstance(x, dict) and (x.get("valueText") or "").strip()]
        if not new_pl and name_order and first_val_by_dim:
            new_pl = [{"propertyText": n, "valueText": first_val_by_dim.get(n, "")} for n in name_order if first_val_by_dim.get(n)]
        out_skus.append({
            "priceInCent": sku.get("priceInCent"),
            "quantity": sku.get("quantity", 1),
            "propertyList": new_pl if new_pl else [{"propertyText": name_order[0], "valueText": first_val_by_dim.get(name_order[0], "")}] if name_order else [],
        })
    return ordered_props, out_skus


def _ensure_every_property_value_in_sku(item_properties: list, item_sku_list: list) -> list:
    """确保每个维度的每个 propertyValue 都至少出现在一个 SKU 中，否则接口可能报 ITEM_SKU_PROPERTY_VALUE_SET_SIZE_ILLETAL。缺的补一条 SKU。"""
    if not item_properties or not item_sku_list:
        return item_sku_list
    name_order = [p.get("propertyName") or "" for p in item_properties if isinstance(p, dict)]
    # 每个维度在 propertyValues 里的值集合
    prop_values = {}
    for p in item_properties:
        if not isinstance(p, dict):
            continue
        n = p.get("propertyName") or ""
        pv = p.get("propertyValues") or []
        vals = set()
        for x in pv:
            if isinstance(x, dict):
                v = (x.get("propertyValue") or "").strip()
                if v:
                    vals.add(v)
        if n:
            prop_values[n] = vals
    # 每个维度在 SKU 里已出现的值集合
    used = {n: set() for n in name_order}
    for sku in item_sku_list:
        if not isinstance(sku, dict):
            continue
        for x in sku.get("propertyList") or []:
            if isinstance(x, dict):
                pt = (x.get("propertyText") or "").strip()
                vt = (x.get("valueText") or "").strip()
                if pt and vt:
                    used[pt].add(vt)
    # 找出未出现在任何 SKU 的值
    missing_per_dim = {}  # dim -> [val1, val2]
    for n in name_order:
        need = prop_values.get(n) or set()
        have = used.get(n) or set()
        m = list(need - have)
        if m:
            missing_per_dim[n] = m
    if not missing_per_dim:
        return item_sku_list
    # 用第一个 SKU 为模板，为每个缺失值补一条（只改该维度为该值）
    base = item_sku_list[0] if isinstance(item_sku_list[0], dict) else {}
    extra = []
    for dim, missing_vals in missing_per_dim.items():
        for val in missing_vals:
            pl = list(base.get("propertyList") or [])
            new_pl = []
            for x in pl:
                if not isinstance(x, dict):
                    continue
                pt = (x.get("propertyText") or "").strip()
                if pt == dim:
                    new_pl.append({"propertyText": pt, "valueText": val})
                else:
                    first_v = next(iter(prop_values.get(pt, set())), "") or (x.get("valueText") or "").strip()
                    new_pl.append({"propertyText": pt, "valueText": first_v})
            if not new_pl:
                new_pl = [{"propertyText": n, "valueText": val if n == dim else next(iter(prop_values.get(n, set())), "")} for n in name_order]
            extra.append({
                "priceInCent": base.get("priceInCent", "0"),
                "quantity": int(base.get("quantity", 1)),
                "propertyList": new_pl,
            })
    return list(item_sku_list) + extra


def _normalize_item_sku_list_to_detail_format(item_sku_list: list, norm_properties: list = None, dim_queues: list = None) -> list:
    """将 itemSkuList 规范为与闲鱼详情 dump 一致：priceInCent 字符串、quantity 整数、propertyList 仅 propertyText/valueText。
    若传入 norm_properties 与 dim_queues（由 _normalize_item_properties_2_150 返回），则每个 valueText 截断到 20 字后与 dim_queues 按序对齐，避免截断后重复导致 SKU 重复报错。"""
    if not item_sku_list or not isinstance(item_sku_list, list):
        return item_sku_list or []
    if dim_queues is None:
        dim_queues = []
    dim_name_to_index = {}
    if norm_properties:
        for i, p in enumerate(norm_properties):
            if isinstance(p, dict):
                n = (p.get("propertyName") or "").strip()
                if n:
                    dim_name_to_index[n] = i
    out = []
    for s in item_sku_list:
        if not isinstance(s, dict):
            continue
        price_cent = s.get("priceInCent")
        if price_cent is None:
            price_cent = 0
        price_cent = str(int(price_cent)) if str(price_cent).isdigit() else str(price_cent)
        qty = s.get("quantity", 1)
        try:
            qty = int(qty)
        except (TypeError, ValueError):
            qty = 1
        pl = s.get("propertyList") or []
        property_list = []
        for x in pl:
            if not isinstance(x, dict):
                continue
            pt = (x.get("propertyText") or "").strip() or "规格"
            raw_vt = (x.get("valueText") or "").strip()
            t20 = _truncate_sku_prop_value(raw_vt)
            if len(t20) > 20:
                t20 = t20[:20]
            vt = t20
            if dim_queues and pt in dim_name_to_index:
                idx = dim_name_to_index[pt]
                q = dim_queues[idx]
                for qi, (t20_key, final_val) in enumerate(q):
                    if t20_key == t20:
                        vt = final_val
                        q.pop(qi)
                        break
            if len(vt) > 20:
                vt = vt[:20]
            if pt or vt:
                property_list.append({"propertyText": pt, "valueText": vt})
        out.append({
            "priceInCent": price_cent,
            "quantity": qty,
            "propertyList": property_list,
        })
    return out


def _item_cat_dto_like_detail(cat: dict = None) -> dict:
    """与闲鱼详情 dump 一致：itemCatDTO 含 catId, catName, channelCatId, tbCatId, leafId。"""
    if not cat or not isinstance(cat, dict):
        return {}
    return {
        "catId": str(cat.get("catId", "")),
        "catName": str(cat.get("catName", "")),
        "channelCatId": str(cat.get("channelCatId", "")),
        "tbCatId": str(cat.get("tbCatId", "")),
        "leafId": str(cat.get("leafId", "")),
    }


def get_recommend_category(cookie_dict: dict, first_image_url: str, width: int = 800, height: int = 800, return_reason: bool = False):
    """
    根据第一张主图 URL 调用闲鱼推荐类目接口 mtop.taobao.idle.kgraph.property.recommend，
    返回与 _item_cat_dto_like_detail 兼容的类目 dict（catId/catName/channelCatId/tbCatId/leafId），失败返回 None。
    若 return_reason=True，失败时返回 (None, "具体原因说明")，成功时返回 (cat, None)。
    """
    def fail(reason):
        return (None, reason) if return_reason else None
    def ok(cat):
        return (cat, None) if return_reason else cat

    if not cookie_dict or not first_image_url:
        return fail("缺少 Cookie 或主图 URL")
    if requests is None:
        return fail("requests 模块不可用")
    token = (cookie_dict.get("_m_h5_tk") or "").split("_")[0]
    if not token:
        return fail("Cookie 中缺少 _m_h5_tk 或 token 为空，请重新在闲鱼 IM 页获取 Cookie")
    data_obj = {
        "lockCpv": False,
        "multiSKU": False,
        "publishScene": "mainPublish",
        "scene": "newPublishChoice",
        "imageInfos": [
            {
                "extraInfo": {"isH": "false", "isT": "false", "raw": "false"},
                "isQrCode": False,
                "url": first_image_url,
                "heightSize": height,
                "widthSize": width,
                "major": True,
                "type": 0,
                "status": "done",
            }
        ],
        "uniqueCode": str(int(time.time() * 1000)) + "08",
    }
    data_str = json.dumps(data_obj, separators=(",", ":"), ensure_ascii=False)
    t = str(int(time.time() * 1000))
    sign = generate_sign(t, token, data_str)
    params = {
        "jsv": "2.7.2",
        "appKey": "34839810",
        "t": t,
        "sign": sign,
        "v": "2.0",
        "type": "originaljson",
        "accountSite": "xianyu",
        "dataType": "json",
        "timeout": "20000",
        "api": "mtop.taobao.idle.kgraph.property.recommend",
        "sessionOption": "AutoLoginOnly",
    }
    url = "https://h5api.m.goofish.com/h5/mtop.taobao.idle.kgraph.property.recommend/2.0/?" + urlencode(params)
    cookie_str = "; ".join(f"{k}={v}" for k, v in cookie_dict.items() if v)
    headers = {
        "accept": "application/json",
        "content-type": "application/x-www-form-urlencoded",
        "origin": "https://www.goofish.com",
        "referer": "https://www.goofish.com/",
        "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/133.0.0.0 Safari/537.36",
        "cookie": cookie_str,
        "Accept-Encoding": "identity",
    }
    body = {"data": data_str}
    try:
        r = requests.post(url, headers=headers, data=body, timeout=25)
        raw = r.content
        if not raw:
            return fail("接口响应体为空 (HTTP %s)" % getattr(r, "status_code", ""))
        content_encoding = (r.headers.get("Content-Encoding") or "").strip().lower()
        if content_encoding == "zstd" and zstd is not None:
            try:
                dctx = zstd.ZstdDecompressor()
                raw = dctx.decompress(raw, max_output_size=5 * 1024 * 1024)
            except Exception as e:
                return fail("接口响应 zstd 解压失败: %s" % e)
        try:
            text = raw.decode("utf-8", errors="replace")
        except Exception as e:
            return fail("接口响应解码失败: %s" % e)
        try:
            j = json.loads(text)
        except Exception as e:
            return fail("接口响应非 JSON: %s" % e)
        ret = j.get("ret", [])
        ret0 = str(ret[0]) if ret else ""
        if not ret or "SUCCESS::调用成功" not in ret0:
            return fail("接口返回非成功: %s（可能是签名过期、限流或拒绝）" % (ret0 or "ret 为空"))
        data = j.get("data", {}) or {}
        cat = _extract_recommend_category_from_data(data)
        if cat:
            return ok(_item_cat_dto_like_detail(cat))
        return fail("接口成功但响应中无类目信息（data 中无 itemCatDTO/category/recommendCategory 等）")
    except requests.exceptions.Timeout:
        return fail("请求超时（25s）")
    except requests.exceptions.RequestException as e:
        return fail("请求异常: %s" % e)
    except Exception as e:
        return fail("异常: %s" % e)


def build_recommend_category_request(cookie_dict: dict, first_image_url: str, width: int = 800, height: int = 800):
    """构建推荐类目接口的 POST 请求 (url, body_str)，供 IM 页面内 fetch(credentials:'include') 使用，与「我卖出」同模式。"""
    if not cookie_dict or not first_image_url:
        return ("", "")
    token = (cookie_dict.get("_m_h5_tk") or "").split("_")[0]
    if not token:
        return ("", "")
    data_obj = {
        "lockCpv": False,
        "multiSKU": False,
        "publishScene": "mainPublish",
        "scene": "newPublishChoice",
        "imageInfos": [
            {
                "extraInfo": {"isH": "false", "isT": "false", "raw": "false"},
                "isQrCode": False,
                "url": first_image_url,
                "heightSize": height,
                "widthSize": width,
                "major": True,
                "type": 0,
                "status": "done",
            }
        ],
        "uniqueCode": str(int(time.time() * 1000)) + "08",
    }
    data_str = json.dumps(data_obj, separators=(",", ":"), ensure_ascii=False)
    t = str(int(time.time() * 1000))
    sign = generate_sign(t, token, data_str)
    params = {
        "jsv": "2.7.2",
        "appKey": "34839810",
        "t": t,
        "sign": sign,
        "v": "2.0",
        "type": "originaljson",
        "accountSite": "xianyu",
        "dataType": "json",
        "timeout": "20000",
        "api": "mtop.taobao.idle.kgraph.property.recommend",
        "sessionOption": "AutoLoginOnly",
    }
    url = "https://h5api.m.goofish.com/h5/mtop.taobao.idle.kgraph.property.recommend/2.0/?" + urlencode(params)
    body_str = "data=" + quote(data_str)
    return (url, body_str)


def parse_recommend_category_response(response_text: str):
    """解析推荐类目接口响应文本，返回 (cat_dict 或 None, 失败原因 或 None)。"""
    if not response_text or not isinstance(response_text, str) or response_text.strip() in ("", "__ERROR__"):
        return (None, "响应为空或网络错误" if response_text == "__ERROR__" else "响应为空")
    try:
        j = json.loads(response_text)
    except Exception as e:
        return (None, "响应非 JSON: %s" % e)
    ret = j.get("ret", [])
    ret0 = str(ret[0]) if ret else ""
    if not ret or "SUCCESS::调用成功" not in ret0:
        return (None, "接口返回非成功: %s" % (ret0 or "ret 为空"))
    data = j.get("data", {}) or {}
    cat = _extract_recommend_category_from_data(data)
    if cat:
        return (_item_cat_dto_like_detail(cat), None)
    return (None, "接口成功但响应中无类目信息")


def _extract_recommend_category_from_data(data: dict) -> dict:
    """从推荐接口 data 中提取类目对象（含 catId/catName/channelCatId/tbCatId/leafId 等）。支持 data.cardList[].cardData.valuesList[] 结构。"""
    if not data or not isinstance(data, dict):
        return {}
    # 接口新结构：data.cardList[].cardData.valuesList[]，取 isClicked 为 1 或第一个有效项
    card_list = data.get("cardList")
    if isinstance(card_list, list) and card_list:
        for card in card_list:
            if not isinstance(card, dict):
                continue
            card_data = card.get("cardData")
            if not isinstance(card_data, dict):
                continue
            values_list = card_data.get("valuesList")
            if not isinstance(values_list, list) or not values_list:
                continue
            for v in values_list:
                if isinstance(v, dict) and (v.get("catId") or v.get("channelCatId") or v.get("leafId")):
                    if v.get("isClicked") == "1":
                        return v
            for v in values_list:
                if isinstance(v, dict) and (v.get("catId") or v.get("channelCatId") or v.get("leafId")):
                    return v
    for key in ("itemCatDTO", "category", "recommendCategory", "cat"):
        obj = data.get(key)
        if isinstance(obj, dict) and (obj.get("catId") or obj.get("leafId")):
            return obj
    for key in ("categoryList", "recommendCategoryList", "catList"):
        lst = data.get(key)
        if isinstance(lst, list) and lst:
            first = lst[0]
            if isinstance(first, dict) and (first.get("catId") or first.get("leafId")):
                return first
    if "recommendResult" in data:
        return _extract_recommend_category_from_data(data["recommendResult"])
    for v in data.values():
        if isinstance(v, dict):
            found = _extract_recommend_category_from_data(v)
            if found:
                return found
        if isinstance(v, list):
            for item in v:
                if isinstance(item, dict):
                    found = _extract_recommend_category_from_data(item)
                    if found:
                        return found
    return {}


def _normalize_item_post_fee_dto(d: dict = None) -> dict:
    """归一化为发布接口需要的 itemPostFeeDTO：canFreeShipping, supportFreight, onlyTakeSelf 均为 bool。未传或无效则默认包邮。"""
    if not d or not isinstance(d, dict):
        return {"canFreeShipping": True, "supportFreight": True, "onlyTakeSelf": False}
    return {
        "canFreeShipping": _to_bool_post_fee(d.get("canFreeShipping", True)),
        "supportFreight": _to_bool_post_fee(d.get("supportFreight", True)),
        "onlyTakeSelf": _to_bool_post_fee(d.get("onlyTakeSelf", False)),
    }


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


def _raw_sku_to_publish_format(idle_item_sku_list):
    """
    将采集的 rawIdleItemSkuForPublish 转为发布接口需要的 itemProperties + itemSkuList。
    返回 (item_properties, item_sku_list)，若无法解析出规格则返回 ([], []).
    """
    if not idle_item_sku_list:
        return [], []
    prop_to_values = {}
    sku_entries = []
    for raw_sku in idle_item_sku_list:
        features = raw_sku.get("features") or {}
        pairs = _parse_idle_pv_pairs_to_list(features.get("idlePvPairs") or "")
        for prop_name, prop_val in pairs:
            prop_to_values.setdefault(prop_name, set()).add(prop_val)
        property_list = [{"propertyText": pn, "valueText": pv} for pn, pv in pairs if pn or pv]
        if not property_list and prop_to_values:
            pn = next(iter(prop_to_values), "规格")
            property_list = [{"propertyText": pn, "valueText": next(iter(prop_to_values[pn]), "")}]
        sku_entries.append({
            "priceInCent": str(raw_sku.get("priceInCent", 0)),
            "quantity": int(raw_sku.get("quantity", 1)),
            "propertyList": property_list,
        })
    if not prop_to_values:
        return [], []
    prop_names = sorted(prop_to_values.keys())
    item_properties = [
        {
            "propertyName": pname,
            "supportImage": (i == 0),
            "propertyValues": [{"propertyValue": v} for v in sorted(prop_to_values[pname])],
        }
        for i, pname in enumerate(prop_names)
    ]
    return item_properties, sku_entries


def _upload_form_field_slot(for_sku: bool) -> int:
    """抓包：主图上传用 publish_rc-upload-*-2，规格/SKU 图用 -*-6。"""
    return 6 if for_sku else 2


async def upload_image(cookie_str: str, image_path: str, for_sku: bool = False) -> str:
    """
    将本地图片上传到闲鱼 CDN，返回可用的图片 URL。
    调用 stream-upload.goofish.com/api/upload.api（multipart/form-data）。
    for_sku=True 时使用规格图用的表单字段名（slot 6），否则为主图（slot 2），与闲鱼前端一致。
    """
    if not os.path.isfile(image_path):
        raise FileNotFoundError("图片文件不存在: %s" % image_path)

    url = UPLOAD_API_URL + "?" + urlencode(UPLOAD_QUERY)
    headers = {
        "accept": "application/json",
        "origin": "https://www.goofish.com",
        "referer": "https://www.goofish.com/",
        "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/133.0.0.0 Safari/537.36",
        "cookie": cookie_str,
        "X-Requested-With": "XMLHttpRequest",
    }
    # 闲鱼接口限制「文件名称长度」，用短文件名上传（保留扩展名）
    _, ext = os.path.splitext(image_path)
    short_name = ("upload" + (ext or ".png"))[:32]
    with open(image_path, "rb") as f:
        body = f.read()
    data = aiohttp.FormData()
    data.add_field("file", body, filename=short_name)
    # 抓包：闲鱼主图用 publish_rc-upload-{ts}-2，规格图用 -6，需带第二字段服务端才正确归类
    slot = _upload_form_field_slot(for_sku)
    ts = str(int(__import__("time").time() * 1000))
    data.add_field("publish_rc-upload-%s-%s" % (ts, slot), body, filename=short_name)

    async with aiohttp.ClientSession() as session:
        async with session.post(url, headers=headers, data=data) as r:
            text = await r.text()
            try:
                j = json.loads(text)
            except Exception as e:
                raise RuntimeError("上传响应非 JSON: %s" % (text[:200],)) from e

    if not j.get("success"):
        raise RuntimeError("上传失败: %s" % (j.get("message") or j))

    obj = j.get("object") or {}
    cdn_url = obj.get("url")
    if not cdn_url:
        raise RuntimeError("上传响应中无 object.url: %s" % obj)
    return cdn_url


def _parse_label_properties(properties: str):
    """解析 itemLabelExtList 条目的 properties 字符串：propertyId##propertyName:valueId##valueText。返回 (property_id, property_name, value_id, value_text)。"""
    if not properties or not isinstance(properties, str):
        return None, None, None, None
    parts = properties.split("##")
    if len(parts) < 2:
        return None, None, None, None
    property_id = (parts[0] or "").strip()
    value_text = (parts[2] if len(parts) > 2 else "").strip()
    mid = (parts[1] or "").strip()
    if ":" in mid:
        property_name, value_id = mid.split(":", 1)
        property_name = (property_name or "").strip()
        value_id = (value_id or "").strip()
    else:
        property_name = mid
        value_id = ""
    return property_id, property_name, value_id, value_text


def build_publish_data(
    title: str,
    desc: str,
    price_yuan: float,
    image_urls: list,
    orig_price_yuan: float = None,
    cat: dict = None,
    addr: dict = None,
    game_name_value_id: str = None,
    game_name_text: str = None,
    quantity: int = 1,
    idle_item_sku_list: list = None,
    item_properties: list = None,
    item_sku_list: list = None,
    source_item_label_ext_list: list = None,
    item_post_fee_dto: dict = None,
) -> dict:
    """
    组装 mtop.idle.pc.idleitem.publish 的 data 参数（JSON 对象）。
    item_post_fee_dto: 上家运费/自提信息 { canFreeShipping, supportFreight, onlyTakeSelf }，与上家对齐（仅自提/包邮）；不传则默认包邮。
    价格单位：元，内部会转为分（整数）。quantity 为库存数量（件数）。
    多 SKU 发布（与抓包一致）：
      - 优先使用 item_properties + item_sku_list（采集结果中的 publishItemProperties / publishItemSkuList）。
      - 若未传则从 idle_item_sku_list（rawIdleItemSkuForPublish）解析出 itemProperties + itemSkuList。
    source_item_label_ext_list：采集到的商品属性（品牌、成色等），会合并进 itemLabelExtList，分类仍用当前 cat。
    """
    # 闲鱼标题不能超过 30 个字，统一截断避免 FAIL_BIZ_TITLE_LENGTH_TOO_LONG
    title = (title or "")[:30]
    price_cent = int(round(price_yuan * 100))
    orig_cent = int(round((orig_price_yuan or price_yuan) * 100))

    # cat = cat or DEFAULT_CAT  # 写死类目已注释，不兜底
    cat = cat
    if not cat or not isinstance(cat, dict):
        raise ValueError("发布需要类目，当前未获取到推荐类目。请使用 IM 页面 fetch 方式发布并确保推荐类目接口返回类目。")
    addr = addr or DEFAULT_ADDR

    # 统一为发布接口格式：itemProperties + itemSkuList
    if (item_properties is None or item_sku_list is None) and idle_item_sku_list:
        item_properties, item_sku_list = _raw_sku_to_publish_format(idle_item_sku_list)
    use_multi_sku = item_properties and item_sku_list and len(item_sku_list) > 0

    image_list = []
    for i, url in enumerate(image_urls):
        if not url:
            continue
        image_list.append({
            "extraInfo": {"isH": "false", "isT": "false", "raw": "false"},
            "isQrCode": False,
            "url": url.strip(),
            "heightSize": 326,
            "widthSize": 360,
            "major": i == 0,
            "type": 0,
            "status": "done",
        })
    if not image_list:
        raise ValueError("至少需要一张图片 URL")

    item_label_ext_list = [
        {
            "channelCateName": cat["catName"],
            "valueId": None,
            "channelCateId": cat["channelCatId"],
            "valueName": None,
            "tbCatId": cat["tbCatId"],
            "subPropertyId": None,
            "labelType": "common",
            "subValueId": None,
            "labelId": None,
            "propertyName": "分类",
            "isUserClick": "0",
            "isUserCancel": None,
            "from": "newPublishChoice",
            "propertyId": "-10000",
            "labelFrom": "newPublish",
            "text": cat["catName"],
            "properties": f"-10000##分类:{cat['channelCatId']}##{cat['catName']}",
        },
    ]
    if game_name_value_id and game_name_text:
        item_label_ext_list.append({
            "channelCateName": None,
            "valueId": game_name_value_id,
            "channelCateId": cat["channelCatId"],
            "valueName": game_name_text,
            "tbCatId": cat["tbCatId"],
            "subPropertyId": None,
            "labelType": "common",
            "subValueId": None,
            "labelId": None,
            "propertyName": "游戏名称",
            "isUserClick": "1",
            "isUserCancel": None,
            "from": "newPublishChoice",
            "propertyId": "226419188",
            "labelFrom": "newPublish",
            "properties": f"226419188##游戏名称:{game_name_value_id}##{game_name_text}",
            "text": game_name_text,
        })

    # 合并采集到的商品属性（品牌、成色等），分类已用当前 cat，此处只追加非分类标签；优先用源条目的 channelCateId/tbCatId 与详情 API 一致
    if source_item_label_ext_list and isinstance(source_item_label_ext_list, list):
        for label in source_item_label_ext_list:
            if not isinstance(label, dict):
                continue
            props_str = label.get("properties") or ""
            pid, pname, vid, vtext = _parse_label_properties(props_str)
            if not pid or pid == "-10000" or (pname and "分类" in pname):
                continue
            text = label.get("text") or vtext or ""
            # 成色/品牌等沿用源条目的 channelCateId、tbCatId（与对方商品一致），缺失时用当前 cat
            ch_cat_id = label.get("channelCateId") if label.get("channelCateId") is not None else cat.get("channelCatId")
            tb_cat_id = label.get("tbCatId") if label.get("tbCatId") is not None else cat.get("tbCatId")
            item_label_ext_list.append({
                "channelCateName": cat.get("catName"),
                "valueId": vid,
                "channelCateId": ch_cat_id,
                "valueName": vtext,
                "tbCatId": tb_cat_id,
                "subPropertyId": None,
                "labelType": label.get("labelType") or "common",
                "subValueId": None,
                "labelId": label.get("labelId"),
                "propertyName": pname or "规格",
                "isUserClick": "0",
                "isUserCancel": None,
                "from": label.get("from") or "newPublishChoice",
                "propertyId": pid,
                "labelFrom": "newPublish",
                "properties": props_str,
                "text": text,
            })

    unique_code = str(int(time.time() * 1000)) + "576"

    total_qty = sum(int(s.get("quantity", 1)) for s in item_sku_list) if use_multi_sku else max(1, min(int(quantity), 9999))
    if use_multi_sku and total_qty > 9999:
        total_qty = 9999  # 闲鱼：宝贝规格库存数量必须在 0 与 9999 之间
    # 多规格时也传 itemPriceDTO（首价/原价），否则详情页一口价会显示成默认 ¥1
    if use_multi_sku and item_sku_list:
        first_cent = int(item_sku_list[0].get("priceInCent", 0) or 0)
        if first_cent <= 0:
            first_cent = price_cent
        display_orig = str(orig_cent)
        display_price = str(first_cent)
    else:
        display_orig = str(orig_cent)
        display_price = str(price_cent)
    data = {
        "freebies": False,
        "itemTypeStr": "b",
        "quantity": str(total_qty),
        "simpleItem": "false" if use_multi_sku else "true",
        "imageInfoDOList": image_list,
        "itemTextDTO": {
            "desc": desc,
            "title": title,
            "titleDescSeparate": True,
        },
        "itemLabelExtList": item_label_ext_list,
        "itemPriceDTO": {"origPriceInCent": display_orig, "priceInCent": display_price},
        "userRightsProtocols": [
            {"enable": "false", "serviceCode": "FAST_DELIVERY_48_HOUR"},
            {"enable": "false", "serviceCode": "FAST_DELIVERY_24_HOUR"},
            {"enable": "false", "serviceCode": "NONCONFORMITY_FREE_REFUND"},
        ],
        "itemPostFeeDTO": _normalize_item_post_fee_dto(item_post_fee_dto),
        "itemAddrDTO": addr,
        "defaultPrice": False,
        "itemCatDTO": _item_cat_dto_like_detail(cat),
        "uniqueCode": unique_code,
        "sourceId": "pcMainPublish",
        "bizcode": "pcMainPublish",
        "publishScene": "pcMainPublish",
    }
    if use_multi_sku:
        norm_props, dim_queues = _normalize_item_properties_2_150(item_properties)
        norm_skus = _normalize_item_sku_list_to_detail_format(item_sku_list, norm_props, dim_queues)
        # 闲鱼规则：规格1=颜色、规格2=剩下的，SKU 的 propertyList 同序；多出的属性值已在上面截断为 150
        norm_props, norm_skus = _reorder_properties_and_sku_like_xianyu(norm_props, norm_skus)
        # 确保每个 propertyValue 都至少出现在一个 SKU 中，缺的补 SKU，避免接口报 ITEM_SKU_PROPERTY_VALUE_SET_SIZE_ILLETAL
        norm_skus = _ensure_every_property_value_in_sku(norm_props, norm_skus)
        # 抓包：PC 发布接口要 propertyValueImg 对象 + propertyImageList，SKU 图才能显示在规格区
        property_image_list = _ensure_property_value_img_and_build_image_list(norm_props)
        data["itemProperties"] = norm_props
        data["itemSkuList"] = norm_skus
        if property_image_list:
            data["propertyImageList"] = property_image_list
        # 与详情接口字段名一致，部分环境可能按 publish* 存/展示多规格
        data["publishItemProperties"] = norm_props
        data["publishItemSkuList"] = norm_skus
    return data


def get_cookie() -> str:
    if len(sys.argv) >= 2 and not sys.argv[1].startswith("-"):
        return sys.argv[1].strip()
    cookie_file = os.path.join(SCRIPT_DIR, "cookie.txt")
    if os.path.isfile(cookie_file):
        with open(cookie_file, "r", encoding="utf-8") as f:
            return f.read().strip()
    print("未从 cookie.txt 读到 Cookie。")
    print("请直接在下方粘贴网页端闲鱼 Cookie 后回车（www.goofish.com 登录后复制，无需保存到记事本）：")
    s = (input().strip() or "").strip('"\'')
    return s


def build_publish_request(cookie_dict: dict, data_obj: dict):
    """
    构建发布请求的 URL 与 body（供页面内 fetch 使用，浏览器自动带 Cookie）。
    返回 (url, body_str)，body_str 为 application/x-www-form-urlencoded。
    """
    if not cookie_dict:
        return None, None
    token = (cookie_dict.get("_m_h5_tk") or "").split("_")[0]
    if not token:
        return None, None
    data_str = json.dumps(data_obj, separators=(",", ":"), ensure_ascii=False)
    t = str(int(time.time() * 1000))
    sign = generate_sign(t, token, data_str)
    params = {
        "jsv": "2.7.2",
        "appKey": "34839810",
        "t": t,
        "sign": sign,
        "v": "1.0",
        "type": "originaljson",
        "accountSite": "xianyu",
        "dataType": "json",
        "timeout": "20000",
        "api": "mtop.idle.pc.idleitem.publish",
        "sessionOption": "AutoLoginOnly",
        "spm_cnt": "a21ybx.publish.0.0",
        "spm_pre": "a21ybx.item.sidebar.1.1ec56758ebnrfE",
    }
    url = "https://h5api.m.goofish.com/h5/mtop.idle.pc.idleitem.publish/1.0/?" + urlencode(params)
    from urllib.parse import quote
    body_str = "data=" + quote(data_str, safe="")
    return url, body_str


def parse_publish_response(text: str) -> dict:
    """解析 mtop.idle.pc.idleitem.publish 响应，返回与 publish_item 相同结构。"""
    if not text or text == "__ERROR__":
        return {"success": False, "error": "网络或跨域错误", "item_id": None}
    try:
        j = json.loads(text)
    except Exception as e:
        return {"success": False, "error": str(e), "item_id": None, "raw_preview": text[:400]}
    ret = j.get("ret", [])
    if not ret or "SUCCESS::调用成功" not in str(ret[0]):
        err = ret[0] if ret else j
        return {"success": False, "error": err, "item_id": None, "raw": j}
    data = j.get("data", {}) or {}
    raw_item_id = data.get("itemId")
    item_id = str(raw_item_id) if raw_item_id is not None else None
    jump_url = data.get("jumpUrl") or data.get("redirectUrl") or ""
    return {
        "success": True,
        "item_id": item_id,
        "jump_url": jump_url,
        "data": data,
        "raw": j,
    }


async def publish_item(cookie_str: str, data_obj: dict) -> dict:
    """调用 mtop.idle.pc.idleitem.publish 发布商品"""
    c = trans_cookies(cookie_str)
    token = (c.get("_m_h5_tk") or "").split("_")[0]
    if not token:
        return {"success": False, "error": "Cookie 中缺少 _m_h5_tk", "item_id": None}

    data_str = json.dumps(data_obj, separators=(",", ":"), ensure_ascii=False)
    t = str(int(time.time() * 1000))
    sign = generate_sign(t, token, data_str)

    params = {
        "jsv": "2.7.2",
        "appKey": "34839810",
        "t": t,
        "sign": sign,
        "v": "1.0",
        "type": "originaljson",
        "accountSite": "xianyu",
        "dataType": "json",
        "timeout": "20000",
        "api": "mtop.idle.pc.idleitem.publish",
        "sessionOption": "AutoLoginOnly",
        "spm_cnt": "a21ybx.publish.0.0",
        "spm_pre": "a21ybx.item.sidebar.1.1ec56758ebnrfE",
    }
    url = "https://h5api.m.goofish.com/h5/mtop.idle.pc.idleitem.publish/1.0/?" + urlencode(params)
    headers = {
        "accept": "application/json",
        "content-type": "application/x-www-form-urlencoded",
        "origin": "https://www.goofish.com",
        "referer": "https://www.goofish.com/",
        "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/133.0.0.0 Safari/537.36",
        "cookie": cookie_str,
    }
    body = {"data": data_str}

    async with aiohttp.ClientSession() as session:
        async with session.post(url, headers=headers, data=body) as r:
            text = await r.text()
            try:
                j = json.loads(text)
            except Exception as e:
                return {"success": False, "error": str(e), "item_id": None, "raw_preview": text[:400]}

    ret = j.get("ret", [])
    if not ret or "SUCCESS::调用成功" not in str(ret[0]):
        err = ret[0] if ret else j
        return {"success": False, "error": err, "item_id": None, "raw": j}

    data = j.get("data", {}) or {}
    raw_item_id = data.get("itemId")
    item_id = str(raw_item_id) if raw_item_id is not None else None
    jump_url = data.get("jumpUrl") or data.get("redirectUrl") or ""
    return {
        "success": True,
        "item_id": item_id,
        "jump_url": jump_url,
        "data": data,
        "raw": j,
    }


# ---------- 微信端编辑（与发布共用本脚本） ----------
WX_EDIT_API = "mtop.idle.wx.idleitem.edit"
WX_EDIT_HOST = "https://acs.m.goofish.com"
WX_APP_KEY = "12574478"
WX_JSV = "2.4.12"


def get_wx_c() -> str:
    """从 wx_c.txt 或环境变量读取微信端 c 参数"""
    env_c = os.environ.get("XIANYU_WX_C", "").strip()
    if env_c:
        return env_c
    p = os.path.join(SCRIPT_DIR, "wx_c.txt")
    if os.path.isfile(p):
        with open(p, "r", encoding="utf-8") as f:
            return (f.read().strip().split("\n")[0] or "").strip()
    return ""


def token_from_wx_c(wx_c: str) -> str:
    """从微信 c 参数中取出用于签名的 token"""
    if not wx_c:
        return ""
    first = wx_c.split(";")[0].strip()
    return first.split("_")[0] if "_" in first else first


def build_edit_data(
    item_id: str,
    title: str = None,
    desc: str = None,
    price_yuan: float = None,
    orig_price_yuan: float = None,
    image_urls: list = None,
    quantity: int = None,
    utdid: str = "5fAHIk8rvxQCAXJcbrhwuDA3",
) -> dict:
    """组装 mtop.idle.wx.idleitem.edit 的 data 参数（微信端）。"""
    data = {
        "utdid": utdid,
        "platform": "windows",
        "miniAppVersion": "9.9.9",
        "itemId": str(item_id),
    }
    if title is not None:
        data.setdefault("itemTextDTO", {})["title"] = title
    if desc is not None:
        data.setdefault("itemTextDTO", {})["desc"] = desc
    if price_yuan is not None:
        price_cent = int(round(price_yuan * 100))
        orig_cent = int(round((orig_price_yuan or price_yuan) * 100))
        data["itemPriceDTO"] = {
            "priceInCent": str(price_cent),
            "origPriceInCent": str(orig_cent),
        }
    if quantity is not None:
        data["quantity"] = str(max(1, min(int(quantity), 9999)))
    if image_urls:
        image_list = []
        for i, url in enumerate((image_urls or [])):
            if not url:
                continue
            image_list.append({
                "major": i == 0,
                "widthSize": "360",
                "heightSize": "326",
                "type": 0,
                "url": url.strip(),
                "extraInfo": {"raw": "false", "isT": "false", "isH": "false"},
            })
        if image_list:
            data["imageInfoDOList"] = image_list
    return data


async def edit_item(wx_c: str, data_obj: dict) -> dict:
    """调用 mtop.idle.wx.idleitem.edit 编辑商品（微信端）"""
    if not wx_c:
        return {"success": False, "error": "缺少微信端 c 参数（--wx-c 或 wx_c.txt）", "raw": None}
    token = token_from_wx_c(wx_c)
    if not token:
        return {"success": False, "error": "无法从 c 解析出 token", "raw": None}

    data_str = json.dumps(data_obj, separators=(",", ":"), ensure_ascii=False)
    t = str(int(time.time() * 1000))
    sign = generate_sign(t, token, data_str, app_key=WX_APP_KEY)

    params = {
        "jsv": WX_JSV,
        "appKey": WX_APP_KEY,
        "t": t,
        "sign": sign,
        "c": wx_c,
        "v": "1.0",
        "type": "originaljson",
        "accountSite": "xianyu",
        "dataType": "json",
        "timeout": "20000",
        "api": WX_EDIT_API,
        "_bx-m": "1",
    }
    url = f"{WX_EDIT_HOST}/h5/{WX_EDIT_API}/1.0/2.0/?{urlencode(params)}"
    headers = {
        "accept": "application/json",
        "content-type": "application/x-www-form-urlencoded",
        "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/133.0.0.0 Safari/537.36",
    }
    body = {"data": data_str}

    async with aiohttp.ClientSession() as session:
        async with session.post(url, headers=headers, data=body) as r:
            text = await r.text()
            try:
                j = json.loads(text)
            except Exception as e:
                return {"success": False, "error": str(e), "raw_preview": text[:500], "raw": None}

    ret = j.get("ret", [])
    if ret and "SUCCESS" in str(ret[0]):
        return {"success": True, "data": j.get("data"), "raw": j}
    return {"success": False, "error": ret[0] if ret else j, "raw": j}


async def edit_item_with_web_cookie(cookie_str: str, data_obj: dict) -> dict:
    """
    猜想测试：用网页 cookie（_m_h5_tk）调微信端编辑接口 acs.m.goofish.com。
    若服务端不认网页 cookie，会返回失败。
    """
    c = trans_cookies(cookie_str)
    token = (c.get("_m_h5_tk") or "").split("_")[0]
    if not token:
        return {"success": False, "error": "Cookie 中缺少 _m_h5_tk", "raw": None}

    data_str = json.dumps(data_obj, separators=(",", ":"), ensure_ascii=False)
    t = str(int(time.time() * 1000))
    sign = generate_sign(t, token, data_str, app_key=WX_APP_KEY)

    params = {
        "jsv": WX_JSV,
        "appKey": WX_APP_KEY,
        "t": t,
        "sign": sign,
        "v": "1.0",
        "type": "originaljson",
        "accountSite": "xianyu",
        "dataType": "json",
        "timeout": "20000",
        "api": WX_EDIT_API,
        "_bx-m": "1",
    }
    url = f"{WX_EDIT_HOST}/h5/{WX_EDIT_API}/1.0/2.0/?{urlencode(params)}"
    headers = {
        "accept": "application/json",
        "content-type": "application/x-www-form-urlencoded",
        "origin": "https://www.goofish.com",
        "referer": "https://www.goofish.com/",
        "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/133.0.0.0 Safari/537.36",
        "cookie": cookie_str,
    }
    body = {"data": data_str}

    async with aiohttp.ClientSession() as session:
        async with session.post(url, headers=headers, data=body) as r:
            text = await r.text()
            try:
                j = json.loads(text)
            except Exception as e:
                return {"success": False, "error": str(e), "raw_preview": text[:500], "raw": None}

    ret = j.get("ret", [])
    if ret and "SUCCESS" in str(ret[0]):
        return {"success": True, "data": j.get("data"), "raw": j}
    return {"success": False, "error": ret[0] if ret else j, "raw": j}


def main():
    parser = argparse.ArgumentParser(description="闲鱼发布/编辑商品（默认发布，加 --edit 为微信端编辑）")
    parser.add_argument("--edit", action="store_true", help="编辑模式（微信端），需同时指定 --item-id 和 wx_c.txt 或 --wx-c")
    parser.add_argument("--item-id", help="编辑时必填：要编辑的商品 ID")
    parser.add_argument("--from-item", dest="from_item", default="", help="发布时：根据该商品 ID 或链接采集详情后发布到自己店铺")
    parser.add_argument("--wx-c", dest="wx_c", default="", help="编辑时可选：微信端 c 参数，不填则读 wx_c.txt")
    parser.add_argument("--title", default=None, help="标题（发布默认你好测试；编辑为可选，不传则不改；--from-item 时可覆盖采集标题）")
    parser.add_argument("--desc", default=None, help="描述（发布默认你好测试；编辑为可选；--from-item 时可覆盖采集描述）")
    parser.add_argument("--price", type=float, default=11.0, help="售价（元）；--from-item 时未传则用采集价格")
    parser.add_argument("--orig", type=float, default=None, help="原价（元），不填则与售价相同")
    parser.add_argument("--image", default="", help="主图 URL（多图逗号分隔）；与 --image-file 二选一或可同时使用")
    parser.add_argument("--image-file", dest="image_file", default="", help="本地图片路径，先上传再发布/编辑；多图逗号分隔")
    parser.add_argument("--quantity", "-q", type=int, default=1, help="库存（件数），默认 1，范围 1～9999")
    parser.add_argument("--game", default="世界之外", help="仅发布时有效：游戏名称（选填）")
    args = parser.parse_args()

    # ---------- 编辑模式（微信端） ----------
    if args.edit:
        item_id = (args.item_id or "").strip()
        if not item_id:
            print("编辑模式需指定 --item-id。")
            return 1
        wx_c = (args.wx_c or "").strip() or get_wx_c()
        cookie_str = get_cookie() if not wx_c else ""
        if not wx_c and not cookie_str:
            print("编辑模式需提供其一：微信 c 参数（--wx-c 或 wx_c.txt）或网页 cookie（cookie.txt）。")
            return 1

        image_urls = [u.strip() for u in (args.image or "").split(",") if u.strip()]
        image_files = [p.strip() for p in (args.image_file or "").split(",") if p.strip()]

        if image_files:
            upload_cookie = get_cookie()
            if not upload_cookie:
                print("--image-file 需先配置 cookie.txt（用于上传），或改用 --image 传入 CDN URL。")
                return 1
            if not cookie_str:
                cookie_str = upload_cookie
            print("正在上传 %d 张本地图片..." % len(image_files))
            async def upload_all():
                urls = []
                for i, path in enumerate(image_files):
                    url = await upload_image(upload_cookie, path)
                    urls.append(url)
                    print("  上传 [%d/%d] %s" % (i + 1, len(image_files), path))
                return urls
            try:
                image_urls = asyncio.run(upload_all())
            except Exception as e:
                print("图片上传失败:", e)
                return 1

        data_obj = build_edit_data(
            item_id=item_id,
            title=args.title,
            desc=args.desc,
            price_yuan=args.price,
            orig_price_yuan=args.orig,
            image_urls=image_urls if image_urls else None,
            quantity=args.quantity,
        )
        print("编辑参数: item_id=%s" % item_id)
        if wx_c:
            print("请求 mtop.idle.wx.idleitem.edit（微信 c）...")
            result = asyncio.run(edit_item(wx_c, data_obj))
        else:
            print("请求 mtop.idle.wx.idleitem.edit（猜想：网页 cookie）...")
            result = asyncio.run(edit_item_with_web_cookie(cookie_str, data_obj))

        if result.get("success"):
            print("编辑成功。")
            if result.get("data"):
                print("  返回:", json.dumps(result["data"], ensure_ascii=False)[:300])
            return 0
        print("编辑失败:", result.get("error"))
        if result.get("raw_preview"):
            print("响应预览:", result["raw_preview"])
        return 1

    # ---------- 发布模式（网页端） ----------
    cookie_str = get_cookie()
    if not cookie_str:
        print("未输入 Cookie，已退出。")
        return 1

    # ----- 根据别人商品直接发布（--from-item） -----
    from_item_id = (args.from_item or "").strip()
    if from_item_id:
        from fetch_item_detail import fetch_item_detail, extract_item_id
        src_id = extract_item_id(from_item_id)
        if not src_id:
            print("--from-item 无效，请填写商品 ID 或链接。")
            return 1
        print("正在获取源商品详情: %s ..." % src_id)
        detail_result = asyncio.run(fetch_item_detail(src_id, cookie_str))
        if not detail_result.get("success"):
            print("获取商品详情失败:", detail_result.get("error"))
            return 1
        d = detail_result.get("data", {})
        # ---------- 采集详情日志（便于排查 SKU 等） ----------
        print("\n【采集详情日志】")
        raw = detail_result.get("raw", {})
        api_data = raw.get("data", {})
        item_do = api_data.get("itemDO", {})
        print("  API 返回 data 的键: %s" % list(api_data.keys()))
        cat_keys_in_data = [k for k in api_data.keys() if "cat" in k.lower() or "categ" in k.lower()]
        if cat_keys_in_data:
            print("  API 返回 data 中与类目相关的键: %s" % cat_keys_in_data)
            for k in cat_keys_in_data:
                v = api_data[k]
                if isinstance(v, dict):
                    print("    %s: %s" % (k, v))
                else:
                    print("    %s: %s" % (k, repr(v)[:120]))
        print("  API 返回 itemDO 的键: %s" % list(item_do.keys()))
        sku_keys = [k for k in (item_do or {}).keys() if "sku" in k.lower()]
        if sku_keys:
            print("  itemDO 中与 SKU 相关的键: %s" % sku_keys)
            for k in sku_keys:
                v = item_do[k]
                if isinstance(v, list):
                    print("    %s: 列表长度=%d，首条=%s" % (k, len(v), json.dumps(v[0] if v else {}, ensure_ascii=False)[:180]))
                else:
                    print("    %s: %s" % (k, repr(v)[:120]))
        else:
            print("  itemDO 中无 sku 相关键（API 未返回 SKU）")
        sku_list = d.get("skuList", [])
        print("  解析出的 skuList 条数: %d" % len(sku_list))
        if sku_list:
            print("  解析出的 skuList(含规格文案): 前3条 %s" % json.dumps(sku_list[:3], ensure_ascii=False))
        raw_sku_for_publish = d.get("rawIdleItemSkuForPublish") or []
        publish_props = d.get("publishItemProperties") or []
        publish_skus = d.get("publishItemSkuList") or []
        print("  供发布用的 rawIdleItemSkuForPublish 条数: %d" % len(raw_sku_for_publish))
        print("  发布用 itemProperties+itemSkuList: 规格数=%d SKU数=%d" % (len(publish_props), len(publish_skus)))
        if publish_props and publish_skus:
            print("  当前发布使用: 完整多规格（itemProperties + itemSkuList）共 %d 个 SKU" % len(publish_skus))
            args.publish_item_properties = publish_props
            args.publish_item_sku_list = publish_skus
            args.idle_item_sku_list = None
        elif raw_sku_for_publish:
            print("  当前发布使用: 多规格（从 raw 解析）共 %d 个" % len(raw_sku_for_publish))
            args.publish_item_properties = None
            args.publish_item_sku_list = None
            args.idle_item_sku_list = raw_sku_for_publish
        else:
            print("  当前发布使用: 单价=%s，无多 SKU（仅单价格）" % d.get("price"))
            args.publish_item_properties = None
            args.publish_item_sku_list = None
            args.idle_item_sku_list = None
        cat_from_detail = d.get("itemCatDTO")
        if cat_from_detail and isinstance(cat_from_detail, dict) and cat_from_detail.get("channelCatId") and cat_from_detail.get("tbCatId"):
            args.cat_from_item = cat_from_detail
            print("  采集到上家类目，发布时将使用: %s (channelCatId=%s, tbCatId=%s)\n" % (
                cat_from_detail.get("catName") or "", cat_from_detail.get("channelCatId"), cat_from_detail.get("tbCatId")))
        else:
            args.cat_from_item = None
            print("  未采集到完整类目（缺 channelCatId/tbCatId），发布将使用默认类目\n")
        # 上家发货地址：有则用上家的，没有再用默认地址
        addr_from_detail = d.get("itemAddrDTO")
        if addr_from_detail and isinstance(addr_from_detail, dict) and (addr_from_detail.get("divisionId") or addr_from_detail.get("city") or addr_from_detail.get("area")):
            args.addr_from_item = addr_from_detail
            print("  采集到上家地址，发布时将使用: %s %s %s\n" % (
                addr_from_detail.get("city") or "", addr_from_detail.get("area") or "", addr_from_detail.get("poiName") or ""))
        else:
            args.addr_from_item = None
            print("  未采集到上家地址，发布将使用默认地址\n")
        # 用采集结果填充，命令行参数可覆盖
        args.title = args.title or d.get("title") or "采集商品"
        args.desc = args.desc or d.get("desc") or d.get("title") or "采集商品"
        try:
            args.price = float(d.get("price") or 1) if "--price" not in sys.argv else args.price
        except (TypeError, ValueError):
            args.price = 1.0
        args.orig = args.orig if "--orig" in sys.argv else (float(d.get("maxPrice") or d.get("price") or args.price) if d.get("maxPrice") or d.get("price") else None)
        image_urls_from_detail = d.get("imageUrls") or ([d.get("mainPic")] if d.get("mainPic") else [])
        if not image_urls_from_detail:
            print("源商品无可用图片，请使用 --image 或 --image-file 提供图片。")
            return 1
        # 若用户未传 --image / --image-file，则用采集的图片
        if not args.image and not args.image_file:
            args.image = ",".join(image_urls_from_detail)
        print("采集结果: 标题=%s 价格=%s 图片数=%d" % (args.title[:40] + "..." if len(args.title or "") > 40 else args.title, args.price, len(image_urls_from_detail)))

    image_urls = [u.strip() for u in (args.image or "").split(",") if u.strip()]
    image_files = [p.strip() for p in (args.image_file or "").split(",") if p.strip()]

    if image_files:
        print("正在上传 %d 张本地图片..." % len(image_files))
        async def upload_all():
            urls = []
            for i, path in enumerate(image_files):
                try:
                    url = await upload_image(cookie_str, path)
                    urls.append(url)
                    print("  上传 [%d/%d] %s -> %s" % (i + 1, len(image_files), path, url[:60] + "..." if len(url) > 60 else url))
                except Exception as e:
                    print("  上传失败 %s: %s" % (path, e))
                    raise
            return urls
        try:
            image_urls = asyncio.run(upload_all())
        except Exception as e:
            print("图片上传失败:", e)
            return 1
        if not image_urls:
            print("未得到任何图片 URL，已退出。")
            return 1

    if not image_urls:
        print("请提供至少一张图片：--image（CDN URL）或 --image-file（本地路径）")
        return 1

    title = args.title or "你好测试"
    desc = args.desc or "你好测试"
    game_value_id = "718464947" if args.game == "世界之外" else None
    game_text = args.game if game_value_id else None

    # 优先使用采集的类目、上家地址（有则用上家的），否则用默认
    cat = getattr(args, "cat_from_item", None) or None
    addr = getattr(args, "addr_from_item", None) or None
    idle_sku_list = getattr(args, "idle_item_sku_list", None) or None
    item_properties = getattr(args, "publish_item_properties", None) or None
    item_sku_list = getattr(args, "publish_item_sku_list", None) or None
    try:
        data_obj = build_publish_data(
            title=title,
            desc=desc,
            price_yuan=args.price,
            image_urls=image_urls,
            orig_price_yuan=args.orig,
            cat=cat,
            addr=addr,
            game_name_value_id=game_value_id,
            game_name_text=game_text,
            quantity=args.quantity,
            idle_item_sku_list=idle_sku_list,
            item_properties=item_properties,
            item_sku_list=item_sku_list,
        )
    except Exception as e:
        print("组装请求失败:", e)
        return 1

    print("发布参数: 标题=%s 描述=%s 价格=%s 元 库存=%d 图片数=%d" % (title, desc, args.price, args.quantity, len(image_urls)))
    print("请求 mtop.idle.pc.idleitem.publish ...")
    result = asyncio.run(publish_item(cookie_str, data_obj))

    if result.get("success"):
        print("发布成功!")
        print("  商品 ID:", result.get("item_id"))
        if result.get("jump_url"):
            print("  链接:", result.get("jump_url"))
        return 0
    print("发布失败:", result.get("error"))
    if result.get("raw_preview"):
        print("响应预览:", result["raw_preview"])
    return 1


if __name__ == "__main__":
    sys.exit(main())
