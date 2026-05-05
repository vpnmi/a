# -*- coding: utf-8 -*-
"""
第三方 API 参考：aldsidle.agiso.com 商品管理接口
- 搜索商品列表 SearchGoodsList
- 编辑/上架 等可套用同一风格：Authorization: Bearer、Content-Type: application/json、JSON body
"""
import json
import urllib.request
import urllib.error

BASE_URL = "https://aldsidle.agiso.com"
SEARCH_GOODS_LIST = "/api/GoodsManage/SearchGoodsList"


def _headers(bearer_token: str) -> dict:
    """统一请求头：Bearer + JSON"""
    return {
        "Accept": "application/json, text/plain, */*",
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
        "Authorization": f"Bearer {bearer_token}",
        "Content-Type": "application/json",
        "Origin": BASE_URL,
        "Referer": BASE_URL + "/",
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/144.0.0.0 Safari/537.36",
        "X-Requested-With": "XMLHttpRequest",
    }


def search_goods_list(
    bearer_token: str,
    page: int = 1,
    page_size: int = 20,
    category_id: str = "",
    status: str = "",
) -> dict:
    """
    搜索商品列表（第三 API 参考）
    bearer_token: 格式如 "07518CD54B3FDBE5C876CDC2847A06D7:35cdf112ddb84d96..."
    """
    url = BASE_URL + SEARCH_GOODS_LIST
    data = {
        "pageSize": page_size,
        "page": page,
        "categoryId": category_id,
        "status": status,
    }
    body = json.dumps(data, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=body, headers=_headers(bearer_token), method="POST")
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        return {"success": False, "error": str(e), "code": e.code}
    except Exception as e:
        return {"success": False, "error": str(e)}


def edit_or_upshelf_goods(bearer_token: str, payload: dict) -> dict:
    """
    编辑/上架商品（第三 API 参考入口，与 SearchGoodsList 同风格）
    若 aldsidle.agiso.com 提供编辑或上架接口，可在此调用：
    - 同风格：POST + Bearer + application/json + JSON body
    - payload 示例：{"goodsId": "xxx", "status": "onshelf"} 或 {"itemId": "xxx", "action": "publish"}
    具体字段以该第三方文档为准。
    """
    # 占位：实际端点需根据第三方文档填写，如 /api/GoodsManage/EditGoods 或 /api/GoodsManage/OnShelf
    endpoint = getattr(edit_or_upshelf_goods, "_endpoint", None) or "/api/GoodsManage/EditGoods"
    url = BASE_URL + endpoint
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=body, headers=_headers(bearer_token), method="POST")
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        return {"success": False, "error": str(e), "code": e.code}
    except Exception as e:
        return {"success": False, "error": str(e)}


if __name__ == "__main__":
    import sys
    token = sys.argv[1] if len(sys.argv) > 1 else "YOUR_BEARER_TOKEN"
    r = search_goods_list(token, page=1, page_size=20)
    print(json.dumps(r, ensure_ascii=False, indent=2))
