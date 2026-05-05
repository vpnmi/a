# -*- coding: utf-8 -*-
"""Wildberries FBW 供应(Fulfilled by Wildberries)API 代理处理器。

涵盖 `supplies-api.wildberries.ru` 下的:
- Information for Forming Supplies(仓库系数、装箱类型、组货校验)
- Supplies(供货单 CRUD — 本迭代先做查询和提交)

前端前缀 /api/wb/fbw/*
"""
from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request


SUPPLIES_API_BASE = "https://supplies-api.wildberries.ru"


def _bearer_or_apikey(token: str) -> str:
    t = (token or "").strip()
    return f"Bearer {t}" if t.startswith("eyJ") else f"ApiKey {t}"


def _wb_request(method: str, path: str, token: str, *, query: dict | None = None,
                body=None, timeout: float = 30.0):
    url = SUPPLIES_API_BASE + path
    if query:
        parts = []
        for k, v in query.items():
            if v is None or v == "":
                continue
            if isinstance(v, list):
                for item in v:
                    parts.append(f"{k}={urllib.parse.quote(str(item), safe='')}")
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
        if isinstance(data, dict):
            handler._send_json({"ok": True, "data": data})
        else:
            handler._send_json({"ok": True, "data": {"raw": data}})
    else:
        payload = {"ok": False, "error": f"WB HTTP {code}"}
        if isinstance(data, dict):
            if data.get("error"):
                payload["error"] = data["error"]
            payload["detail"] = data
        else:
            payload["detail"] = str(data)[:1000]
        handler._send_json(payload, 200)


# ============================================================
#       Information for Forming Supplies(组货前校验)
# ============================================================

def handle_fbw_acceptance_coefficients(handler, parsed):
    """GET /api/wb/fbw/acceptance/coefficients?seller_sid=&warehouseIDs=id1,id2
    返回各仓库在未来 ~14 天的接收系数(0=关闭,1=正常,>1=加价)。
    """
    if not handler._ensure_login():
        return
    qs = urllib.parse.parse_qs(parsed.query or "")
    sid = (qs.get("seller_sid") or [""])[0]
    token = _need_token(handler, sid)
    if not token:
        return
    q = {}
    wh_raw = (qs.get("warehouseIDs") or [""])[0]
    if wh_raw:
        ids = [x.strip() for x in wh_raw.split(",") if x.strip()]
        if ids:
            q["warehouseIDs"] = ids
    code, data = _wb_request("GET", "/api/v1/acceptance/coefficients", token, query=q)
    _send_ok_or_upstream(handler, code, data)


def handle_fbw_acceptance_options(handler):
    """POST /api/wb/fbw/acceptance/options
    body: { seller_sid, warehouseID?, items: [{ quantity, barcode }, ...] }
    返回每个商品在每个仓库/每种装箱类型下是否可接受(以及错误码)。
    """
    if not handler._ensure_login():
        return
    p = handler._read_json_body()
    if not isinstance(p, dict):
        handler._send_json({"ok": False, "error": "请求体须为 JSON 对象"}, 400)
        return
    token = _need_token(handler, p.get("seller_sid") or "")
    if not token:
        return
    items = p.get("items")
    if not isinstance(items, list) or not items:
        handler._send_json({"ok": False, "error": "items 至少 1 条"}, 400)
        return
    norm_items = []
    for it in items:
        if not isinstance(it, dict):
            continue
        bc = str(it.get("barcode") or "").strip()
        try:
            qty = int(it.get("quantity") or 1)
        except (TypeError, ValueError):
            qty = 1
        if not bc:
            continue
        norm_items.append({"barcode": bc, "quantity": max(1, qty)})
    if not norm_items:
        handler._send_json({"ok": False, "error": "barcode 不能为空"}, 400)
        return
    q = {}
    if p.get("warehouseID") not in (None, ""):
        q["warehouseID"] = p.get("warehouseID")
    code, data = _wb_request("POST", "/api/v1/acceptance/options", token,
                             body=norm_items, query=q)
    _send_ok_or_upstream(handler, code, data)


def handle_fbw_warehouses(handler, parsed):
    """GET /api/wb/fbw/warehouses?seller_sid= - WB 可选仓库清单。"""
    if not handler._ensure_login():
        return
    sid = (urllib.parse.parse_qs(parsed.query or "").get("seller_sid") or [""])[0]
    token = _need_token(handler, sid)
    if not token:
        return
    code, data = _wb_request("GET", "/api/v1/warehouses", token)
    _send_ok_or_upstream(handler, code, data)


# ============================================================
#                     Supplies(供货单)
# ============================================================

def handle_fbw_supplies_list(handler, parsed):
    """GET /api/wb/fbw/supplies/list?seller_sid=&limit=&next=
    返回 FBW 供货单列表(分页)。"""
    if not handler._ensure_login():
        return
    qs = urllib.parse.parse_qs(parsed.query or "")
    sid = (qs.get("seller_sid") or [""])[0]
    token = _need_token(handler, sid)
    if not token:
        return
    q = {
        "limit": (qs.get("limit") or ["50"])[0],
        "next": (qs.get("next") or [None])[0],
    }
    code, data = _wb_request("GET", "/api/v1/supplies", token, query=q)
    _send_ok_or_upstream(handler, code, data)


def handle_fbw_supply_detail(handler, parsed):
    """GET /api/wb/fbw/supplies/detail?seller_sid=&supplyID=xxx"""
    if not handler._ensure_login():
        return
    qs = urllib.parse.parse_qs(parsed.query or "")
    sid = (qs.get("seller_sid") or [""])[0]
    supply_id = (qs.get("supplyID") or [""])[0]
    token = _need_token(handler, sid)
    if not token:
        return
    if not supply_id:
        handler._send_json({"ok": False, "error": "缺少 supplyID"}, 400)
        return
    code, data = _wb_request("GET", f"/api/v1/supplies/{urllib.parse.quote(supply_id, safe='')}", token)
    _send_ok_or_upstream(handler, code, data)
