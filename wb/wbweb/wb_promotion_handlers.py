# -*- coding: utf-8 -*-
"""Wildberries Promotion 模块 API 代理处理器。

覆盖 3 个上游 host:
  - advert-api.wildberries.ru  ── Adverts / Finance / Stats / Search / Word
  - common-api.wildberries.ru  ── Promotions(促销活动日历)
  - discounts-prices-api.wildberries.ru ── Prices / Club-Discount

前端路径统一用 /api/wb/promo/*,参数带 seller_sid 解析 token。
"""
from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request


ADVERT_API = "https://advert-api.wildberries.ru"
COMMON_API = "https://common-api.wildberries.ru"
DISCOUNTS_PRICES_API = "https://discounts-prices-api.wildberries.ru"


def _bearer_or_apikey(token: str) -> str:
    t = (token or "").strip()
    return f"Bearer {t}" if t.startswith("eyJ") else f"ApiKey {t}"


def _wb_request(base: str, method: str, path: str, token: str, *,
                query: dict | None = None, body=None, timeout: float = 30.0):
    url = base + path
    if query:
        parts = []
        for k, v in query.items():
            if v is None or v == "":
                continue
            if isinstance(v, list):
                for x in v:
                    parts.append(f"{k}={urllib.parse.quote(str(x), safe='')}")
            elif isinstance(v, bool):
                parts.append(f"{k}={'true' if v else 'false'}")
            else:
                parts.append(f"{k}={urllib.parse.quote(str(v), safe='')}")
        if parts:
            url += "?" + "&".join(parts)
    data = None
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
    headers = {
        "Authorization": _bearer_or_apikey(token),
        "Content-Type": "application/json; charset=utf-8",
        "Accept": "application/json",
    }
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        from wb_api import _https_urlopen
        with _https_urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            code = resp.getcode()
            try:
                return code, json.loads(raw) if raw.strip() else {}
            except json.JSONDecodeError:
                return code, {"_raw": raw[:2000]}
    except urllib.error.HTTPError as e:
        try:
            body_text = e.read().decode("utf-8", errors="replace")
        except Exception:
            body_text = ""
        try:
            return e.code, json.loads(body_text) if body_text.strip() else {"error": f"HTTP {e.code}"}
        except json.JSONDecodeError:
            return e.code, {"error": f"HTTP {e.code}", "detail": body_text[:800]}
    except Exception as e:
        return 502, {"error": str(e)}


def _need_token(handler, seller_sid: str):
    code, err, token = handler._resolve_user_shop_token(seller_sid)
    if code:
        handler._send_json({"ok": False, "error": err}, code)
        return None
    return token


def _send_ok_or_upstream(handler, code: int, data):
    if 200 <= code < 300:
        handler._send_json({"ok": True, "data": data if isinstance(data, (dict, list)) else {"raw": data}})
    else:
        payload = {"ok": False, "error": f"WB HTTP {code}"}
        if isinstance(data, dict):
            if data.get("error"):
                payload["error"] = data["error"]
            payload["detail"] = data
        else:
            payload["detail"] = str(data)[:1000]
        handler._send_json(payload, 200)


def _read_json(handler):
    p = handler._read_json_body()
    if not isinstance(p, dict):
        handler._send_json({"ok": False, "error": "请求体须为 JSON 对象"}, 400)
        return None
    return p


def _q_get(parsed, key, default=None):
    return (urllib.parse.parse_qs(parsed.query or "").get(key) or [default])[0]


# ============================================================
#                 Adverts(广告管理)
# ============================================================

def handle_adv_promotion_count(handler, parsed):
    """GET /api/wb/promo/adv/count?seller_sid= - 按状态/类型聚合的广告活动数。"""
    if not handler._ensure_login():
        return
    sid = _q_get(parsed, "seller_sid", "")
    token = _need_token(handler, sid)
    if not token:
        return
    code, data = _wb_request(ADVERT_API, "GET", "/adv/v1/promotion/count", token)
    _send_ok_or_upstream(handler, code, data)


def handle_adv_promotion_adverts(handler):
    """POST /api/wb/promo/adv/adverts  body: {seller_sid, ids: [int], status?: int, type?: int, order?: str}
    拉一批广告详情(≤50 个 ID)。"""
    if not handler._ensure_login():
        return
    p = _read_json(handler)
    if p is None:
        return
    token = _need_token(handler, p.get("seller_sid") or "")
    if not token:
        return
    ids = p.get("ids") or []
    if not isinstance(ids, list) or not ids:
        handler._send_json({"ok": False, "error": "ids 至少 1 个"}, 400)
        return
    ids = [int(x) for x in ids if str(x).strip().lstrip("-").isdigit()][:50]
    q = {}
    if p.get("status") is not None:
        q["status"] = p.get("status")
    if p.get("type") is not None:
        q["type"] = p.get("type")
    if p.get("order"):
        q["order"] = p.get("order")
    if p.get("direction"):
        q["direction"] = p.get("direction")
    code, data = _wb_request(ADVERT_API, "POST", "/adv/v1/promotion/adverts", token,
                             query=q, body=ids)
    _send_ok_or_upstream(handler, code, data)


def handle_adv_control(handler, parsed):
    """GET /api/wb/promo/adv/{start|pause|stop|delete}?seller_sid=&id=  统一的启停/删除入口。

    由 path 尾部决定动作:
      /api/wb/promo/adv/start, /pause, /stop, /delete
    """
    if not handler._ensure_login():
        return
    path = parsed.path or ""
    action = path.rsplit("/", 1)[-1]
    if action not in ("start", "pause", "stop", "delete"):
        handler._send_json({"ok": False, "error": "非法动作"}, 400)
        return
    sid = _q_get(parsed, "seller_sid", "")
    adv_id = _q_get(parsed, "id", "")
    token = _need_token(handler, sid)
    if not token:
        return
    if not adv_id:
        handler._send_json({"ok": False, "error": "缺少广告 id"}, 400)
        return
    code, data = _wb_request(ADVERT_API, "GET", f"/adv/v0/{action}", token, query={"id": adv_id})
    _send_ok_or_upstream(handler, code, data)


def handle_adv_rename(handler):
    """POST /api/wb/promo/adv/rename  body: {seller_sid, advertId, name}"""
    if not handler._ensure_login():
        return
    p = _read_json(handler)
    if p is None:
        return
    token = _need_token(handler, p.get("seller_sid") or "")
    if not token:
        return
    body = {"advertId": int(p.get("advertId") or 0), "name": str(p.get("name") or "").strip()}
    if not body["advertId"] or not body["name"]:
        handler._send_json({"ok": False, "error": "缺少 advertId 或 name"}, 400)
        return
    code, data = _wb_request(ADVERT_API, "POST", "/adv/v0/rename", token, body=body)
    _send_ok_or_upstream(handler, code, data)


def handle_adv_cpm_change(handler):
    """POST /api/wb/promo/adv/cpm  body: {seller_sid, advertId, type, cpm, param?, instrument?}"""
    if not handler._ensure_login():
        return
    p = _read_json(handler)
    if p is None:
        return
    token = _need_token(handler, p.get("seller_sid") or "")
    if not token:
        return
    body = {
        "advertId": int(p.get("advertId") or 0),
        "type": int(p.get("type") or 0),
        "cpm": int(p.get("cpm") or 0),
    }
    if "param" in p and p["param"] is not None:
        body["param"] = int(p["param"])
    if "instrument" in p and p["instrument"] is not None:
        body["instrument"] = int(p["instrument"])
    code, data = _wb_request(ADVERT_API, "POST", "/adv/v0/cpm", token, body=body)
    _send_ok_or_upstream(handler, code, data)


def handle_adv_config(handler, parsed):
    """GET /api/wb/promo/adv/config - 出价范围/参数。"""
    if not handler._ensure_login():
        return
    sid = _q_get(parsed, "seller_sid", "")
    token = _need_token(handler, sid)
    if not token:
        return
    code, data = _wb_request(ADVERT_API, "GET", "/adv/v0/config", token)
    _send_ok_or_upstream(handler, code, data)


def handle_adv_create_auto(handler):
    """POST /api/wb/promo/adv/create-auto  body: {seller_sid, name, subjectId, sum, budget, btype?, on_pause_immediately?}"""
    if not handler._ensure_login():
        return
    p = _read_json(handler)
    if p is None:
        return
    token = _need_token(handler, p.get("seller_sid") or "")
    if not token:
        return
    body = {
        "name": str(p.get("name") or "").strip(),
        "subjectId": int(p.get("subjectId") or 0),
        "sum": int(p.get("sum") or 500),
        "budget": int(p.get("budget") or 0),
        "btype": int(p.get("btype") or 0),
        "on_pause_immediately": bool(p.get("on_pause_immediately") or False),
    }
    if "nms" in p and isinstance(p["nms"], list):
        body["nms"] = [int(x) for x in p["nms"] if str(x).strip().isdigit()]
    if not body["name"] or not body["subjectId"]:
        handler._send_json({"ok": False, "error": "缺少 name 或 subjectId"}, 400)
        return
    code, data = _wb_request(ADVERT_API, "POST", "/adv/v1/save-ad", token, body=body)
    _send_ok_or_upstream(handler, code, data)


def handle_adv_create_seacat(handler):
    """POST /api/wb/promo/adv/create-seacat  搜索+目录(拍卖/CPM)广告。
    body: {seller_sid, name, groups, nms, cpm, sum, subject?, priorityCategoryId?, ...}"""
    if not handler._ensure_login():
        return
    p = _read_json(handler)
    if p is None:
        return
    token = _need_token(handler, p.get("seller_sid") or "")
    if not token:
        return
    # 直接透传 body(字段较多,让前端构造)
    body = {k: v for k, v in p.items() if k != "seller_sid"}
    if not body.get("name"):
        handler._send_json({"ok": False, "error": "缺少 name"}, 400)
        return
    code, data = _wb_request(ADVERT_API, "POST", "/adv/v2/seacat/save-ad", token, body=body)
    _send_ok_or_upstream(handler, code, data)


def handle_adv_subjects(handler, parsed):
    """GET /api/wb/promo/adv/subjects - 可投广告的类目字典。"""
    if not handler._ensure_login():
        return
    sid = _q_get(parsed, "seller_sid", "")
    token = _need_token(handler, sid)
    if not token:
        return
    code, data = _wb_request(ADVERT_API, "GET", "/adv/v1/supplier/subjects", token)
    _send_ok_or_upstream(handler, code, data)


def handle_adv_nms_by_subject(handler):
    """POST /api/wb/promo/adv/nms  body: {seller_sid, subjectId}"""
    if not handler._ensure_login():
        return
    p = _read_json(handler)
    if p is None:
        return
    token = _need_token(handler, p.get("seller_sid") or "")
    if not token:
        return
    body = {"subjectId": int(p.get("subjectId") or 0)}
    if not body["subjectId"]:
        handler._send_json({"ok": False, "error": "缺少 subjectId"}, 400)
        return
    code, data = _wb_request(ADVERT_API, "POST", "/adv/v2/supplier/nms", token, body=body)
    _send_ok_or_upstream(handler, code, data)


def handle_adv_auto_update_nm(handler, parsed):
    """GET /api/wb/promo/adv/auto/update-nm?seller_sid=&id=&plus=..&minus=.. (自动广告增删 SKU)。"""
    if not handler._ensure_login():
        return
    sid = _q_get(parsed, "seller_sid", "")
    adv_id = _q_get(parsed, "id", "")
    token = _need_token(handler, sid)
    if not token:
        return
    if not adv_id:
        handler._send_json({"ok": False, "error": "缺少 id"}, 400)
        return
    q = {"id": adv_id}
    plus_raw = _q_get(parsed, "plus", "")
    minus_raw = _q_get(parsed, "minus", "")
    if plus_raw:
        q["plus"] = plus_raw
    if minus_raw:
        q["minus"] = minus_raw
    code, data = _wb_request(ADVERT_API, "GET", "/adv/v1/auto/updatenm", token, query=q)
    _send_ok_or_upstream(handler, code, data)


# ============================================================
#              Finance of Adverts(广告财务)
# ============================================================

def handle_adv_balance(handler, parsed):
    """GET /api/wb/promo/balance - 账户余额 + 奖励金。"""
    if not handler._ensure_login():
        return
    sid = _q_get(parsed, "seller_sid", "")
    token = _need_token(handler, sid)
    if not token:
        return
    code, data = _wb_request(ADVERT_API, "GET", "/adv/v1/balance", token)
    _send_ok_or_upstream(handler, code, data)


def handle_adv_budget(handler, parsed):
    """GET /api/wb/promo/budget?seller_sid=&id= - 单广告当前预算。"""
    if not handler._ensure_login():
        return
    sid = _q_get(parsed, "seller_sid", "")
    adv_id = _q_get(parsed, "id", "")
    token = _need_token(handler, sid)
    if not token:
        return
    if not adv_id:
        handler._send_json({"ok": False, "error": "缺少 id"}, 400)
        return
    code, data = _wb_request(ADVERT_API, "GET", "/adv/v1/budget", token, query={"id": adv_id})
    _send_ok_or_upstream(handler, code, data)


def handle_adv_budget_deposit(handler):
    """POST /api/wb/promo/budget/deposit  body: {seller_sid, id, sum, type}
    - type: 0=钱包(Баланс) 1=账户(Расчёт) 3=奖励金(Бонус)
    - sum ≥ 500 RUB
    """
    if not handler._ensure_login():
        return
    p = _read_json(handler)
    if p is None:
        return
    token = _need_token(handler, p.get("seller_sid") or "")
    if not token:
        return
    q = {"id": str(p.get("id") or "")}
    if not q["id"]:
        handler._send_json({"ok": False, "error": "缺少广告 id"}, 400)
        return
    try:
        amount = int(p.get("sum") or 0)
    except (TypeError, ValueError):
        amount = 0
    if amount < 500:
        handler._send_json({"ok": False, "error": "充值金额须 ≥ 500₽"}, 400)
        return
    body = {"sum": amount, "type": int(p.get("type") or 0)}
    if "return" in p:
        body["return"] = bool(p.get("return"))
    code, data = _wb_request(ADVERT_API, "POST", "/adv/v1/budget/deposit", token,
                             query=q, body=body)
    _send_ok_or_upstream(handler, code, data)


def handle_adv_payments(handler, parsed):
    """GET /api/wb/promo/payments?seller_sid=&from=&to= - 充值历史(YYYY-MM-DD)。"""
    if not handler._ensure_login():
        return
    sid = _q_get(parsed, "seller_sid", "")
    token = _need_token(handler, sid)
    if not token:
        return
    q = {
        "from": _q_get(parsed, "from"),
        "to": _q_get(parsed, "to"),
    }
    code, data = _wb_request(ADVERT_API, "GET", "/adv/v1/payments", token, query=q)
    _send_ok_or_upstream(handler, code, data)


def handle_adv_upd(handler, parsed):
    """GET /api/wb/promo/upd?seller_sid=&from=&to= - 扣费明细。"""
    if not handler._ensure_login():
        return
    sid = _q_get(parsed, "seller_sid", "")
    token = _need_token(handler, sid)
    if not token:
        return
    q = {
        "from": _q_get(parsed, "from"),
        "to": _q_get(parsed, "to"),
    }
    code, data = _wb_request(ADVERT_API, "GET", "/adv/v1/upd", token, query=q)
    _send_ok_or_upstream(handler, code, data)


# ============================================================
#             Statistics of Adverts(广告统计)
# ============================================================

def handle_adv_fullstats(handler):
    """POST /api/wb/promo/stats/fullstats  body: {seller_sid, items: [{id, dates?}, ...]}
    注意 WB 对 fullstats 限流 1 req/min。"""
    if not handler._ensure_login():
        return
    p = _read_json(handler)
    if p is None:
        return
    token = _need_token(handler, p.get("seller_sid") or "")
    if not token:
        return
    items = p.get("items") or []
    if not isinstance(items, list) or not items:
        handler._send_json({"ok": False, "error": "items 至少 1 条"}, 400)
        return
    # WB 要求 body 为数组 [{ id, dates: [..] }]
    body = items
    code, data = _wb_request(ADVERT_API, "POST", "/adv/v2/fullstats", token,
                             body=body, timeout=90)
    _send_ok_or_upstream(handler, code, data)


def handle_adv_auto_stat(handler, parsed):
    """GET /api/wb/promo/stats/auto-stat?seller_sid=&id= - 自动广告概览。"""
    if not handler._ensure_login():
        return
    sid = _q_get(parsed, "seller_sid", "")
    adv_id = _q_get(parsed, "id", "")
    token = _need_token(handler, sid)
    if not token:
        return
    code, data = _wb_request(ADVERT_API, "GET", "/adv/v1/auto/stat", token, query={"id": adv_id})
    _send_ok_or_upstream(handler, code, data)


def handle_adv_auto_stat_words(handler, parsed):
    """GET /api/wb/promo/stats/auto-stat-words?seller_sid=&id="""
    if not handler._ensure_login():
        return
    sid = _q_get(parsed, "seller_sid", "")
    adv_id = _q_get(parsed, "id", "")
    token = _need_token(handler, sid)
    if not token:
        return
    code, data = _wb_request(ADVERT_API, "GET", "/adv/v1/auto/stat-words", token, query={"id": adv_id})
    _send_ok_or_upstream(handler, code, data)


def handle_adv_stat_words(handler, parsed):
    """GET /api/wb/promo/stats/stat-words?seller_sid=&id= - 搜索+目录按词。"""
    if not handler._ensure_login():
        return
    sid = _q_get(parsed, "seller_sid", "")
    adv_id = _q_get(parsed, "id", "")
    token = _need_token(handler, sid)
    if not token:
        return
    code, data = _wb_request(ADVERT_API, "GET", "/adv/v1/stat/words", token, query={"id": adv_id})
    _send_ok_or_upstream(handler, code, data)


def handle_adv_keywords_daily(handler, parsed):
    """GET /api/wb/promo/stats/keywords?seller_sid=&id=&from=&to= - 每日关键词(≤7 天)。"""
    if not handler._ensure_login():
        return
    sid = _q_get(parsed, "seller_sid", "")
    token = _need_token(handler, sid)
    if not token:
        return
    q = {
        "id": _q_get(parsed, "id"),
        "from": _q_get(parsed, "from"),
        "to": _q_get(parsed, "to"),
    }
    if not q["id"]:
        handler._send_json({"ok": False, "error": "缺少广告 id"}, 400)
        return
    code, data = _wb_request(ADVERT_API, "GET", "/adv/v0/stats/keywords", token, query=q)
    _send_ok_or_upstream(handler, code, data)


# ============================================================
#             Promotions Calendar(促销活动)
# ============================================================

def handle_promo_calendar_list(handler, parsed):
    """GET /api/wb/promo/calendar/list?seller_sid=&startDateTime=&endDateTime=&limit=&offset="""
    if not handler._ensure_login():
        return
    sid = _q_get(parsed, "seller_sid", "")
    token = _need_token(handler, sid)
    if not token:
        return
    q = {
        "startDateTime": _q_get(parsed, "startDateTime"),
        "endDateTime": _q_get(parsed, "endDateTime"),
        "allPromo": _q_get(parsed, "allPromo"),
        "limit": _q_get(parsed, "limit", "100"),
        "offset": _q_get(parsed, "offset", "0"),
    }
    code, data = _wb_request(COMMON_API, "GET", "/api/v1/calendar/promotions", token, query=q)
    _send_ok_or_upstream(handler, code, data)


def handle_promo_calendar_details(handler, parsed):
    """GET /api/wb/promo/calendar/details?seller_sid=&promotionIDs=id1,id2,..."""
    if not handler._ensure_login():
        return
    sid = _q_get(parsed, "seller_sid", "")
    ids_raw = _q_get(parsed, "promotionIDs", "")
    token = _need_token(handler, sid)
    if not token:
        return
    q = {}
    if ids_raw:
        q["promotionIDs"] = [x.strip() for x in ids_raw.split(",") if x.strip()]
    code, data = _wb_request(COMMON_API, "GET", "/api/v1/calendar/promotions/details", token, query=q)
    _send_ok_or_upstream(handler, code, data)


def handle_promo_calendar_nomenclatures(handler, parsed):
    """GET /api/wb/promo/calendar/nomenclatures?seller_sid=&promotionID=&limit=&offset=&inAction="""
    if not handler._ensure_login():
        return
    sid = _q_get(parsed, "seller_sid", "")
    token = _need_token(handler, sid)
    if not token:
        return
    q = {
        "promotionID": _q_get(parsed, "promotionID"),
        "inAction": _q_get(parsed, "inAction"),
        "limit": _q_get(parsed, "limit", "100"),
        "offset": _q_get(parsed, "offset", "0"),
    }
    if not q["promotionID"]:
        handler._send_json({"ok": False, "error": "缺少 promotionID"}, 400)
        return
    code, data = _wb_request(COMMON_API, "GET", "/api/v1/calendar/promotions/nomenclatures", token, query=q)
    _send_ok_or_upstream(handler, code, data)


def handle_promo_calendar_upload(handler):
    """POST /api/wb/promo/calendar/upload  body: {seller_sid, id, nomenclatures: [{id, price, discountOnPromo}]}"""
    if not handler._ensure_login():
        return
    p = _read_json(handler)
    if p is None:
        return
    token = _need_token(handler, p.get("seller_sid") or "")
    if not token:
        return
    body = {
        "id": int(p.get("id") or 0),
        "nomenclatures": p.get("nomenclatures") or [],
    }
    if not body["id"] or not body["nomenclatures"]:
        handler._send_json({"ok": False, "error": "缺少 id 或 nomenclatures"}, 400)
        return
    code, data = _wb_request(COMMON_API, "POST", "/api/v1/calendar/promotions/upload", token, body=body)
    _send_ok_or_upstream(handler, code, data)


# ============================================================
#      Prices & Discounts(discounts-prices-api)
# ============================================================

def handle_prices_list(handler, parsed):
    """GET /api/wb/promo/prices/list?seller_sid=&limit=&offset=&filterNmID="""
    if not handler._ensure_login():
        return
    sid = _q_get(parsed, "seller_sid", "")
    token = _need_token(handler, sid)
    if not token:
        return
    q = {
        "limit": _q_get(parsed, "limit", "100"),
        "offset": _q_get(parsed, "offset", "0"),
        "filterNmID": _q_get(parsed, "filterNmID"),
    }
    code, data = _wb_request(DISCOUNTS_PRICES_API, "GET", "/api/v2/list/goods/filter", token, query=q)
    _send_ok_or_upstream(handler, code, data)


def handle_prices_upload(handler):
    """POST /api/wb/promo/prices/upload  body: {seller_sid, data: [{nmID, price?, discount?}]}"""
    if not handler._ensure_login():
        return
    p = _read_json(handler)
    if p is None:
        return
    token = _need_token(handler, p.get("seller_sid") or "")
    if not token:
        return
    body = {"data": p.get("data") or []}
    if not body["data"]:
        handler._send_json({"ok": False, "error": "data 至少 1 条"}, 400)
        return
    code, data = _wb_request(DISCOUNTS_PRICES_API, "POST", "/api/v2/upload/task", token, body=body)
    _send_ok_or_upstream(handler, code, data)


def handle_prices_club_upload(handler):
    """POST /api/wb/promo/prices/club-upload  body: {seller_sid, data: [{nmID, clubDiscount}]}"""
    if not handler._ensure_login():
        return
    p = _read_json(handler)
    if p is None:
        return
    token = _need_token(handler, p.get("seller_sid") or "")
    if not token:
        return
    body = {"data": p.get("data") or []}
    if not body["data"]:
        handler._send_json({"ok": False, "error": "data 至少 1 条"}, 400)
        return
    code, data = _wb_request(DISCOUNTS_PRICES_API, "POST", "/api/v2/upload/task/club-discount", token, body=body)
    _send_ok_or_upstream(handler, code, data)


def handle_prices_quarantine(handler, parsed):
    """GET /api/wb/promo/prices/quarantine?seller_sid=&limit=&offset="""
    if not handler._ensure_login():
        return
    sid = _q_get(parsed, "seller_sid", "")
    token = _need_token(handler, sid)
    if not token:
        return
    q = {
        "limit": _q_get(parsed, "limit", "100"),
        "offset": _q_get(parsed, "offset", "0"),
    }
    code, data = _wb_request(DISCOUNTS_PRICES_API, "GET", "/api/v2/quarantine/goods", token, query=q)
    _send_ok_or_upstream(handler, code, data)


# ============================================================
#            Search Boost(搜索位置/负向词)
# ============================================================

def handle_adv_search_set_plus(handler):
    """POST /api/wb/promo/search/set-plus  body: {seller_sid, id, pluse: [...]}"""
    if not handler._ensure_login():
        return
    p = _read_json(handler)
    if p is None:
        return
    token = _need_token(handler, p.get("seller_sid") or "")
    if not token:
        return
    q = {"id": str(p.get("id") or "")}
    body = {"pluse": p.get("pluse") or []}
    code, data = _wb_request(ADVERT_API, "POST", "/adv/v1/search/set-plus", token,
                             query=q, body=body)
    _send_ok_or_upstream(handler, code, data)


def handle_adv_search_set_fixed(handler, parsed):
    """GET /api/wb/promo/search/set-plus?seller_sid=&id=&fixed=true|false - 启停固定词。"""
    if not handler._ensure_login():
        return
    sid = _q_get(parsed, "seller_sid", "")
    token = _need_token(handler, sid)
    if not token:
        return
    q = {"id": _q_get(parsed, "id"), "fixed": _q_get(parsed, "fixed", "true")}
    code, data = _wb_request(ADVERT_API, "GET", "/adv/v1/search/set-plus", token, query=q)
    _send_ok_or_upstream(handler, code, data)


def handle_adv_search_set_excluded(handler):
    """POST /api/wb/promo/search/set-excluded  body: {seller_sid, id, excluded: [...]}"""
    if not handler._ensure_login():
        return
    p = _read_json(handler)
    if p is None:
        return
    token = _need_token(handler, p.get("seller_sid") or "")
    if not token:
        return
    q = {"id": str(p.get("id") or "")}
    body = {"excluded": p.get("excluded") or []}
    code, data = _wb_request(ADVERT_API, "POST", "/adv/v1/search/set-excluded", token,
                             query=q, body=body)
    _send_ok_or_upstream(handler, code, data)


def handle_adv_auto_set_excluded(handler):
    """POST /api/wb/promo/auto/set-excluded  body: {seller_sid, id, excluded: [...]}"""
    if not handler._ensure_login():
        return
    p = _read_json(handler)
    if p is None:
        return
    token = _need_token(handler, p.get("seller_sid") or "")
    if not token:
        return
    q = {"id": str(p.get("id") or "")}
    body = {"excluded": p.get("excluded") or []}
    code, data = _wb_request(ADVERT_API, "POST", "/adv/v1/auto/set-excluded", token,
                             query=q, body=body)
    _send_ok_or_upstream(handler, code, data)
