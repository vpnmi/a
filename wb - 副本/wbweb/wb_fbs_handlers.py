# -*- coding: utf-8 -*-
"""Wildberries FBS 订单与供货单相关 HTTP 处理器。"""
from __future__ import annotations

import threading
import urllib.parse


def handle_wb_fbs_orders_db(handler, parsed: urllib.parse.ParseResult) -> None:
    """GET /api/wb/fbs/orders/db — 本地 FBS 订单分页。"""
    self = handler
    import wbweb.api_server as api

    if not self._ensure_login():
        return
    import wb_auth_db
    import wb_db
    
    qs = urllib.parse.parse_qs(parsed.query or "")
    seller_sid = (qs.get("seller_sid") or [""])[0].strip()
    if not seller_sid:
        self._send_json({"ok": False, "error": "缺少 seller_sid", "items": [], "total": 0}, 400)
        return
    u = self._get_auth_user()
    uid = int(u["id"])
    if not wb_auth_db.user_has_shop_sid(uid, seller_sid):
        self._send_json({"ok": False, "error": "该店铺未绑定到当前账号", "items": [], "total": 0}, 403)
        return
    shop_id = wb_auth_db.get_shop_db_id_for_user_sid(uid, seller_sid)
    if shop_id is None:
        self._send_json({"ok": False, "error": "无法定位店铺记录", "items": [], "total": 0}, 400)
        return
    try:
        page = max(1, int((qs.get("page") or ["1"])[0].strip() or 1))
    except (TypeError, ValueError):
        page = 1
    try:
        page_size = int((qs.get("page_size") or ["20"])[0].strip() or 20)
    except (TypeError, ValueError):
        page_size = 20
    sup_st = (qs.get("supplier_status") or [""])[0].strip() or None
    nm_id = api._coerce_int_or_none((qs.get("nm_id") or [None])[0])
    supply_id = (qs.get("supply_id") or [""])[0].strip() or None
    wb_oid = api._coerce_int_or_none((qs.get("wb_order_id") or [None])[0])
    df = api._coerce_int_or_none((qs.get("date_from_ts") or [None])[0])
    dt = api._coerce_int_or_none((qs.get("date_to_ts") or [None])[0])
    items, total, err = wb_db.query_fbs_orders_page(
        uid,
        int(shop_id),
        page=page,
        page_size=page_size,
        supplier_status=sup_st,
        nm_id=nm_id,
        supply_id=supply_id,
        date_from_ts=df,
        date_to_ts=dt,
        wb_order_id=wb_oid,
    )
    if err:
        self._send_json({"ok": False, "error": err, "items": [], "total": 0}, 400)
        return
    self._send_json(
        {
            "ok": True,
            "items": items,
            "total": int(total),
            "page": page,
            "page_size": page_size,
            "seller_sid": seller_sid,
        }
    )

def handle_wb_fbs_sync_status(handler, parsed: urllib.parse.ParseResult) -> None:
    """GET /api/wb/fbs/sync-status?run_id=…"""
    self = handler
    import wbweb.api_server as api

    if not self._ensure_login():
        return
    import wb_db
    
    qs = urllib.parse.parse_qs(parsed.query or "")
    raw = (qs.get("run_id") or [""])[0].strip()
    if not raw:
        self._send_json({"ok": False, "error": "缺少 run_id"}, 400)
        return
    try:
        run_id = int(raw)
    except ValueError:
        self._send_json({"ok": False, "error": "run_id 无效"}, 400)
        return
    u = self._get_auth_user()
    uid = int(u["id"])
    row = wb_db.get_fbs_sync_run(run_id)
    if not row:
        self._send_json({"ok": False, "error": "找不到该同步任务"}, 404)
        return
    if int(row.get("user_id") or -1) != uid:
        self._send_json({"ok": False, "error": "无权查看该任务"}, 403)
        return
    fin = row.get("finished_at")
    st = str(row.get("status") or "")
    running = fin is None and st == "running"
    self._send_json(
        {
            "ok": True,
            "running": running,
            "run_id": run_id,
            "status": st,
            "kind": str(row.get("kind") or ""),
            "fetched_count": int(row.get("fetched_count") or 0),
            "upsert_count": int(row.get("upsert_count") or 0),
            "failed_count": int(row.get("failed_count") or 0),
            "note": str(row.get("note") or ""),
            "started_at": row.get("started_at"),
            "finished_at": fin,
            "seller_sid": str(row.get("seller_sid") or ""),
            "shop_id": int(row.get("shop_id") or 0),
        }
    )

def handle_wb_fbs_orders_sync_new(handler) -> None:
    """POST /api/wb/fbs/orders/sync-new"""
    self = handler
    import wbweb.api_server as api

    if not self._ensure_login():
        return
    import wb_api
    import wb_auth_db
    import wb_db
    
    p = self._read_json_body()
    if not isinstance(p, dict):
        self._send_json({"ok": False, "error": "请求体须为 JSON 对象"}, 400)
        return
    seller_sid = (p.get("seller_sid") or "").strip()
    if not seller_sid:
        self._send_json({"ok": False, "error": "缺少 seller_sid"}, 400)
        return
    code, err, token = self._resolve_user_shop_token(seller_sid)
    if code:
        self._send_json({"ok": False, "error": err}, code)
        return
    u = self._get_auth_user()
    uid = int(u["id"])
    shop_id = wb_auth_db.get_shop_db_id_for_user_sid(uid, seller_sid)
    if shop_id is None:
        self._send_json({"ok": False, "error": "无法定位店铺记录"}, 400)
        return
    r = wb_api.get_fbs_orders_new(token)
    if not r.get("success"):
        self._send_json({"ok": False, "error": r.get("error") or "拉取新单失败"}, 400)
        return
    orders = r.get("orders") or []
    ids: list[int] = []
    for o in orders:
        if isinstance(o, dict) and o.get("id") is not None:
            try:
                ids.append(int(o["id"]))
            except (TypeError, ValueError):
                pass
    ids = list(dict.fromkeys(ids))
    status_rows: list[dict] = []
    if ids:
        sr = wb_api.post_fbs_orders_status(token, ids)
        if not sr.get("success"):
            self._send_json({"ok": False, "error": sr.get("error") or "状态接口失败"}, 400)
            return
        status_rows = sr.get("orders") or []
    n, uperr = wb_db.upsert_fbs_orders_from_api(
        uid, int(shop_id), seller_sid, orders, status_rows
    )
    if uperr:
        self._send_json({"ok": False, "error": uperr, "fetched": len(orders), "upserted": n}, 400)
        return
    self._send_json({"ok": True, "fetched": len(orders), "upserted": n})

def handle_wb_fbs_orders_sync_range(handler) -> None:
    """POST /api/wb/fbs/orders/sync-range JSON { seller_sid, date_from_ts?, date_to_ts? }"""
    self = handler
    import wbweb.api_server as api

    if not self._ensure_login():
        return
    import wb_auth_db
    import wb_db
    
    p = self._read_json_body()
    if not isinstance(p, dict):
        self._send_json({"ok": False, "error": "请求体须为 JSON 对象"}, 400)
        return
    seller_sid = (p.get("seller_sid") or "").strip()
    if not seller_sid:
        self._send_json({"ok": False, "error": "缺少 seller_sid"}, 400)
        return
    code, err, token = self._resolve_user_shop_token(seller_sid)
    if code:
        self._send_json({"ok": False, "error": err}, code)
        return
    u = self._get_auth_user()
    uid = int(u["id"])
    shop_id = wb_auth_db.get_shop_db_id_for_user_sid(uid, seller_sid)
    if shop_id is None:
        self._send_json({"ok": False, "error": "无法定位店铺记录"}, 400)
        return
    df = api._coerce_int_or_none(p.get("date_from_ts"))
    dt = api._coerce_int_or_none(p.get("date_to_ts"))
    existing = api._fbs_range_peek_active(uid, seller_sid)
    if existing is not None:
        self._send_json(
            {
                "ok": False,
                "error": "该店铺已有区间同步任务进行中",
                "run_id": int(existing),
            },
            400,
        )
        return
    run_id, re = wb_db.insert_fbs_sync_run(uid, int(shop_id), seller_sid, "sync_range")
    if run_id is None:
        self._send_json({"ok": False, "error": "创建同步批次失败: " + (re or "")}, 500)
        return
    rid = int(run_id)
    api._fbs_range_register(uid, seller_sid, rid)
    th = threading.Thread(
        target=api._run_fbs_sync_range_worker,
        args=(rid, uid, int(shop_id), seller_sid, token, df, dt),
        daemon=True,
        name=f"fbs_range_{rid}",
    )
    th.start()
    self._send_json({"ok": True, "async": True, "run_id": rid})

def handle_wb_fbs_orders_status_refresh(handler) -> None:
    """POST body { seller_sid, order_ids: number[] }"""
    self = handler
    import wbweb.api_server as api

    if not self._ensure_login():
        return
    import wb_api
    import wb_auth_db
    import wb_db
    
    p = self._read_json_body()
    if not isinstance(p, dict):
        self._send_json({"ok": False, "error": "请求体须为 JSON 对象"}, 400)
        return
    seller_sid = (p.get("seller_sid") or "").strip()
    raw_ids = p.get("order_ids")
    if not seller_sid:
        self._send_json({"ok": False, "error": "缺少 seller_sid"}, 400)
        return
    code, err, token = self._resolve_user_shop_token(seller_sid)
    if code:
        self._send_json({"ok": False, "error": err}, code)
        return
    u = self._get_auth_user()
    uid = int(u["id"])
    shop_id = wb_auth_db.get_shop_db_id_for_user_sid(uid, seller_sid)
    if shop_id is None:
        self._send_json({"ok": False, "error": "无法定位店铺记录"}, 400)
        return
    ids: list[int] = []
    if isinstance(raw_ids, list):
        for x in raw_ids:
            try:
                ids.append(int(x))
            except (TypeError, ValueError):
                pass
    ids = list(dict.fromkeys(ids))
    if not ids:
        self._send_json({"ok": False, "error": "缺少 order_ids"}, 400)
        return
    status_accum: list[dict] = []
    for i in range(0, len(ids), 1000):
        chunk = ids[i : i + 1000]
        sr = wb_api.post_fbs_orders_status(token, chunk)
        if not sr.get("success"):
            self._send_json({"ok": False, "error": sr.get("error") or "状态接口失败"}, 400)
            return
        status_accum.extend(sr.get("orders") or [])
    n, uperr = wb_db.upsert_fbs_order_status_only(
        uid, int(shop_id), seller_sid, status_accum
    )
    if uperr:
        self._send_json({"ok": False, "error": uperr, "updated": n}, 400)
        return
    self._send_json({"ok": True, "updated": n})

def handle_wb_fbs_orders_cancel(handler) -> None:
    """POST { seller_sid, order_id }"""
    self = handler
    import wbweb.api_server as api

    if not self._ensure_login():
        return
    import wb_api
    
    p = self._read_json_body()
    if not isinstance(p, dict):
        self._send_json({"ok": False, "error": "请求体须为 JSON 对象"}, 400)
        return
    seller_sid = (p.get("seller_sid") or "").strip()
    if not seller_sid:
        self._send_json({"ok": False, "error": "缺少 seller_sid"}, 400)
        return
    code, err, token = self._resolve_user_shop_token(seller_sid)
    if code:
        self._send_json({"ok": False, "error": err}, code)
        return
    oid = api._coerce_int_or_none(p.get("order_id"))
    if oid is None:
        self._send_json({"ok": False, "error": "order_id 无效"}, 400)
        return
    r = wb_api.patch_fbs_order_cancel(token, oid)
    if not r.get("success"):
        self._send_json(
            {"ok": False, "error": r.get("error") or "取消失败", "http_status": r.get("http_status")},
            400,
        )
        return
    self._send_json({"ok": True, "http_status": r.get("http_status")})

def handle_wb_fbs_orders_stickers(handler) -> None:
    """POST { seller_sid, order_ids, type, width, height }"""
    self = handler
    import wbweb.api_server as api

    if not self._ensure_login():
        return
    import wb_api
    
    p = self._read_json_body()
    if not isinstance(p, dict):
        self._send_json({"ok": False, "error": "请求体须为 JSON 对象"}, 400)
        return
    seller_sid = (p.get("seller_sid") or "").strip()
    if not seller_sid:
        self._send_json({"ok": False, "error": "缺少 seller_sid"}, 400)
        return
    code, err, token = self._resolve_user_shop_token(seller_sid)
    if code:
        self._send_json({"ok": False, "error": err}, code)
        return
    raw_ids = p.get("order_ids")
    ids: list[int] = []
    if isinstance(raw_ids, list):
        for x in raw_ids:
            try:
                ids.append(int(x))
            except (TypeError, ValueError):
                pass
    if not ids:
        self._send_json({"ok": False, "error": "缺少 order_ids"}, 400)
        return
    st = str(p.get("type") or "png").strip()
    try:
        w = int(p.get("width") or 58)
        h = int(p.get("height") or 40)
    except (TypeError, ValueError):
        self._send_json({"ok": False, "error": "width/height 无效"}, 400)
        return
    r = wb_api.post_fbs_orders_stickers(token, ids, st, w, h)
    if not r.get("success"):
        self._send_json({"ok": False, "error": r.get("error") or "取贴纸失败"}, 400)
        return
    self._send_json({"ok": True, "stickers": r.get("stickers") or []})

def handle_wb_fbs_orders_stickers_cross_border(handler) -> None:
    """POST { seller_sid, order_ids }"""
    self = handler
    import wbweb.api_server as api

    if not self._ensure_login():
        return
    import wb_api
    
    p = self._read_json_body()
    if not isinstance(p, dict):
        self._send_json({"ok": False, "error": "请求体须为 JSON 对象"}, 400)
        return
    seller_sid = (p.get("seller_sid") or "").strip()
    if not seller_sid:
        self._send_json({"ok": False, "error": "缺少 seller_sid"}, 400)
        return
    code, err, token = self._resolve_user_shop_token(seller_sid)
    if code:
        self._send_json({"ok": False, "error": err}, code)
        return
    raw_ids = p.get("order_ids")
    ids: list[int] = []
    if isinstance(raw_ids, list):
        for x in raw_ids:
            try:
                ids.append(int(x))
            except (TypeError, ValueError):
                pass
    if not ids:
        self._send_json({"ok": False, "error": "缺少 order_ids"}, 400)
        return
    r = wb_api.post_fbs_orders_stickers_cross_border(token, ids)
    if not r.get("success"):
        self._send_json({"ok": False, "error": r.get("error") or "取跨境贴纸失败"}, 400)
        return
    self._send_json({"ok": True, "stickers": r.get("stickers") or []})

def handle_wb_fbs_orders_meta(handler) -> None:
    """POST { seller_sid, order_ids }"""
    self = handler
    import wbweb.api_server as api

    if not self._ensure_login():
        return
    import wb_api
    
    p = self._read_json_body()
    if not isinstance(p, dict):
        self._send_json({"ok": False, "error": "请求体须为 JSON 对象"}, 400)
        return
    seller_sid = (p.get("seller_sid") or "").strip()
    if not seller_sid:
        self._send_json({"ok": False, "error": "缺少 seller_sid"}, 400)
        return
    code, err, token = self._resolve_user_shop_token(seller_sid)
    if code:
        self._send_json({"ok": False, "error": err}, code)
        return
    raw_ids = p.get("order_ids")
    ids: list[int] = []
    if isinstance(raw_ids, list):
        for x in raw_ids:
            try:
                ids.append(int(x))
            except (TypeError, ValueError):
                pass
    if not ids:
        self._send_json({"ok": False, "error": "缺少 order_ids"}, 400)
        return
    r = wb_api.post_fbs_orders_meta(token, ids)
    if not r.get("success"):
        self._send_json({"ok": False, "error": r.get("error") or "元数据查询失败"}, 400)
        return
    self._send_json({"ok": True, "orders": r.get("orders") or []})

def handle_wb_fbs_supplies_db(handler, parsed: urllib.parse.ParseResult) -> None:
    """GET /api/wb/fbs/supplies/db"""
    self = handler
    import wbweb.api_server as api

    if not self._ensure_login():
        return
    import wb_auth_db
    import wb_db
    
    qs = urllib.parse.parse_qs(parsed.query or "")
    seller_sid = (qs.get("seller_sid") or [""])[0].strip()
    if not seller_sid:
        self._send_json({"ok": False, "error": "缺少 seller_sid", "items": [], "total": 0}, 400)
        return
    u = self._get_auth_user()
    uid = int(u["id"])
    if not wb_auth_db.user_has_shop_sid(uid, seller_sid):
        self._send_json({"ok": False, "error": "该店铺未绑定到当前账号", "items": [], "total": 0}, 403)
        return
    shop_id = wb_auth_db.get_shop_db_id_for_user_sid(uid, seller_sid)
    if shop_id is None:
        self._send_json({"ok": False, "error": "无法定位店铺记录", "items": [], "total": 0}, 400)
        return
    try:
        page = max(1, int((qs.get("page") or ["1"])[0].strip() or 1))
    except (TypeError, ValueError):
        page = 1
    try:
        page_size = int((qs.get("page_size") or ["20"])[0].strip() or 20)
    except (TypeError, ValueError):
        page_size = 20
    open_only = (qs.get("open_only") or ["0"])[0].strip() in ("1", "true", "yes")
    items, total, err = wb_db.query_fbs_supplies_page(
        uid, int(shop_id), page=page, page_size=page_size, open_only=open_only
    )
    if err:
        self._send_json({"ok": False, "error": err, "items": [], "total": 0}, 400)
        return
    self._send_json(
        {"ok": True, "items": items, "total": total, "page": page, "page_size": page_size}
    )

def handle_wb_fbs_supplies_sync(handler) -> None:
    """POST { seller_sid } — 拉 WB supplies 列表入库。"""
    self = handler
    import wbweb.api_server as api

    if not self._ensure_login():
        return
    import wb_api
    import wb_auth_db
    import wb_db
    
    p = self._read_json_body()
    if not isinstance(p, dict):
        self._send_json({"ok": False, "error": "请求体须为 JSON 对象"}, 400)
        return
    seller_sid = (p.get("seller_sid") or "").strip()
    if not seller_sid:
        self._send_json({"ok": False, "error": "缺少 seller_sid"}, 400)
        return
    code, err, token = self._resolve_user_shop_token(seller_sid)
    if code:
        self._send_json({"ok": False, "error": err}, code)
        return
    u = self._get_auth_user()
    uid = int(u["id"])
    shop_id = wb_auth_db.get_shop_db_id_for_user_sid(uid, seller_sid)
    if shop_id is None:
        self._send_json({"ok": False, "error": "无法定位店铺记录"}, 400)
        return
    all_sup: list[dict] = []
    next_c = 0
    for _ in range(400):
        r = wb_api.get_fbs_supplies(token, 1000, next_c)
        if not r.get("success"):
            self._send_json({"ok": False, "error": r.get("error") or "拉供货单失败"}, 400)
            return
        batch = r.get("supplies") or []
        if not batch:
            break
        all_sup.extend(batch)
        if len(batch) < 1000:
            break
        next_c = int(r.get("next") or 0)
        if next_c == 0:
            break
    n, uperr = wb_db.upsert_fbs_supplies_from_api(uid, int(shop_id), seller_sid, all_sup)
    if uperr:
        self._send_json({"ok": False, "error": uperr, "fetched": len(all_sup), "upserted": n}, 400)
        return
    self._send_json({"ok": True, "fetched": len(all_sup), "upserted": n})

def handle_wb_fbs_supplies_create(handler) -> None:
    """POST { seller_sid, name }"""
    self = handler
    import wbweb.api_server as api

    if not self._ensure_login():
        return
    import wb_api
    
    p = self._read_json_body()
    if not isinstance(p, dict):
        self._send_json({"ok": False, "error": "请求体须为 JSON 对象"}, 400)
        return
    seller_sid = (p.get("seller_sid") or "").strip()
    name = (p.get("name") or "").strip()
    if not seller_sid:
        self._send_json({"ok": False, "error": "缺少 seller_sid"}, 400)
        return
    code, err, token = self._resolve_user_shop_token(seller_sid)
    if code:
        self._send_json({"ok": False, "error": err}, code)
        return
    r = wb_api.post_fbs_supplies_create(token, name)
    if not r.get("success"):
        self._send_json({"ok": False, "error": r.get("error") or "创建失败"}, 400)
        return
    self._send_json({"ok": True, "supply_id": r.get("supply_id") or ""})

def handle_wb_fbs_supplies_add_orders(handler) -> None:
    """POST { seller_sid, supply_id, order_ids }"""
    self = handler
    import wbweb.api_server as api

    if not self._ensure_login():
        return
    import wb_api
    
    p = self._read_json_body()
    if not isinstance(p, dict):
        self._send_json({"ok": False, "error": "请求体须为 JSON 对象"}, 400)
        return
    seller_sid = (p.get("seller_sid") or "").strip()
    supply_id = (p.get("supply_id") or "").strip()
    if not seller_sid or not supply_id:
        self._send_json({"ok": False, "error": "缺少 seller_sid 或 supply_id"}, 400)
        return
    code, err, token = self._resolve_user_shop_token(seller_sid)
    if code:
        self._send_json({"ok": False, "error": err}, code)
        return
    raw_ids = p.get("order_ids")
    ids: list[int] = []
    if isinstance(raw_ids, list):
        for x in raw_ids:
            try:
                ids.append(int(x))
            except (TypeError, ValueError):
                pass
    if not ids:
        self._send_json({"ok": False, "error": "缺少 order_ids"}, 400)
        return
    r = wb_api.patch_fbs_supply_add_orders(token, supply_id, ids)
    if not r.get("success"):
        self._send_json(
            {"ok": False, "error": r.get("error") or "加单失败", "http_status": r.get("http_status")},
            400,
        )
        return
    self._send_json({"ok": True, "http_status": r.get("http_status")})

def handle_wb_fbs_supplies_deliver(handler) -> None:
    """POST { seller_sid, supply_id }"""
    self = handler
    import wbweb.api_server as api

    if not self._ensure_login():
        return
    import wb_api
    
    p = self._read_json_body()
    if not isinstance(p, dict):
        self._send_json({"ok": False, "error": "请求体须为 JSON 对象"}, 400)
        return
    seller_sid = (p.get("seller_sid") or "").strip()
    supply_id = (p.get("supply_id") or "").strip()
    if not seller_sid or not supply_id:
        self._send_json({"ok": False, "error": "缺少 seller_sid 或 supply_id"}, 400)
        return
    code, err, token = self._resolve_user_shop_token(seller_sid)
    if code:
        self._send_json({"ok": False, "error": err}, code)
        return
    r = wb_api.patch_fbs_supply_deliver(token, supply_id)
    if not r.get("success"):
        self._send_json(
            {"ok": False, "error": r.get("error") or "交货失败", "http_status": r.get("http_status")},
            400,
        )
        return
    self._send_json({"ok": True, "http_status": r.get("http_status")})

def handle_wb_fbs_supplies_detail(handler, parsed: urllib.parse.ParseResult) -> None:
    """GET supply_id seller_sid"""
    self = handler
    import wbweb.api_server as api

    if not self._ensure_login():
        return
    import wb_api
    
    qs = urllib.parse.parse_qs(parsed.query or "")
    seller_sid = (qs.get("seller_sid") or [""])[0].strip()
    supply_id = (qs.get("supply_id") or [""])[0].strip()
    if not seller_sid or not supply_id:
        self._send_json({"ok": False, "error": "缺少 seller_sid 或 supply_id"}, 400)
        return
    code, err, token = self._resolve_user_shop_token(seller_sid)
    if code:
        self._send_json({"ok": False, "error": err}, code)
        return
    d = wb_api.get_fbs_supply_detail(token, supply_id)
    if not d.get("success"):
        self._send_json({"ok": False, "error": d.get("error") or "详情失败"}, 400)
        return
    oi = wb_api.get_fbs_supply_order_ids(token, supply_id)
    order_ids = oi.get("order_ids") if oi.get("success") else []
    if not oi.get("success"):
        self._send_json(
            {
                "ok": True,
                "detail": d.get("detail"),
                "order_ids": [],
                "order_ids_error": oi.get("error"),
            }
        )
        return
    self._send_json({"ok": True, "detail": d.get("detail"), "order_ids": order_ids})

def handle_wb_fbs_supplies_trbx_get(handler, parsed: urllib.parse.ParseResult) -> None:
    self = handler
    import wbweb.api_server as api

    if not self._ensure_login():
        return
    import wb_api
    
    qs = urllib.parse.parse_qs(parsed.query or "")
    seller_sid = (qs.get("seller_sid") or [""])[0].strip()
    supply_id = (qs.get("supply_id") or [""])[0].strip()
    if not seller_sid or not supply_id:
        self._send_json({"ok": False, "error": "缺少 seller_sid 或 supply_id"}, 400)
        return
    code, err, token = self._resolve_user_shop_token(seller_sid)
    if code:
        self._send_json({"ok": False, "error": err}, code)
        return
    r = wb_api.get_fbs_supply_trbx_list(token, supply_id)
    if not r.get("success"):
        self._send_json({"ok": False, "error": r.get("error") or "读取箱子失败"}, 400)
        return
    self._send_json({"ok": True, "trbxes": r.get("trbxes") or []})

def handle_wb_fbs_supplies_trbx_add(handler) -> None:
    self = handler
    import wbweb.api_server as api

    if not self._ensure_login():
        return
    import wb_api
    
    p = self._read_json_body()
    if not isinstance(p, dict):
        self._send_json({"ok": False, "error": "请求体须为 JSON 对象"}, 400)
        return
    seller_sid = (p.get("seller_sid") or "").strip()
    supply_id = (p.get("supply_id") or "").strip()
    if not seller_sid or not supply_id:
        self._send_json({"ok": False, "error": "缺少 seller_sid 或 supply_id"}, 400)
        return
    code, err, token = self._resolve_user_shop_token(seller_sid)
    if code:
        self._send_json({"ok": False, "error": err}, code)
        return
    try:
        amount = int(p.get("amount") or 1)
    except (TypeError, ValueError):
        self._send_json({"ok": False, "error": "amount 无效"}, 400)
        return
    r = wb_api.post_fbs_supply_trbx_add(token, supply_id, amount)
    if not r.get("success"):
        self._send_json({"ok": False, "error": r.get("error") or "添加箱子失败"}, 400)
        return
    self._send_json({"ok": True, "trbx_ids": r.get("trbx_ids") or []})

def handle_wb_fbs_supplies_trbx_delete(handler) -> None:
    self = handler
    import wbweb.api_server as api

    if not self._ensure_login():
        return
    import wb_api
    
    p = self._read_json_body()
    if not isinstance(p, dict):
        self._send_json({"ok": False, "error": "请求体须为 JSON 对象"}, 400)
        return
    seller_sid = (p.get("seller_sid") or "").strip()
    supply_id = (p.get("supply_id") or "").strip()
    raw = p.get("trbx_ids")
    if not seller_sid or not supply_id:
        self._send_json({"ok": False, "error": "缺少 seller_sid 或 supply_id"}, 400)
        return
    code, err, token = self._resolve_user_shop_token(seller_sid)
    if code:
        self._send_json({"ok": False, "error": err}, code)
        return
    tids: list[str] = []
    if isinstance(raw, list):
        for x in raw:
            s = str(x).strip()
            if s:
                tids.append(s)
    if not tids:
        self._send_json({"ok": False, "error": "缺少 trbx_ids"}, 400)
        return
    r = wb_api.delete_fbs_supply_trbx(token, supply_id, tids)
    if not r.get("success"):
        self._send_json(
            {"ok": False, "error": r.get("error") or "删除箱子失败", "http_status": r.get("http_status")},
            400,
        )
        return
    self._send_json({"ok": True, "http_status": r.get("http_status")})

def handle_wb_fbs_supplies_trbx_stickers(handler) -> None:
    self = handler
    import wbweb.api_server as api

    if not self._ensure_login():
        return
    import wb_api
    
    p = self._read_json_body()
    if not isinstance(p, dict):
        self._send_json({"ok": False, "error": "请求体须为 JSON 对象"}, 400)
        return
    seller_sid = (p.get("seller_sid") or "").strip()
    supply_id = (p.get("supply_id") or "").strip()
    st = str(p.get("type") or "png").strip()
    raw = p.get("trbx_ids")
    if not seller_sid or not supply_id:
        self._send_json({"ok": False, "error": "缺少 seller_sid 或 supply_id"}, 400)
        return
    code, err, token = self._resolve_user_shop_token(seller_sid)
    if code:
        self._send_json({"ok": False, "error": err}, code)
        return
    tids: list[str] = []
    if isinstance(raw, list):
        for x in raw:
            s = str(x).strip()
            if s:
                tids.append(s)
    if not tids:
        self._send_json({"ok": False, "error": "缺少 trbx_ids"}, 400)
        return
    r = wb_api.post_fbs_supply_trbx_stickers(token, supply_id, tids, st)
    if not r.get("success"):
        self._send_json({"ok": False, "error": r.get("error") or "取箱子贴纸失败"}, 400)
        return
    self._send_json({"ok": True, "stickers": r.get("stickers") or []})

def handle_wb_fbs_supplies_barcode(handler, parsed: urllib.parse.ParseResult) -> None:
    self = handler
    import wbweb.api_server as api

    if not self._ensure_login():
        return
    import wb_api
    
    qs = urllib.parse.parse_qs(parsed.query or "")
    seller_sid = (qs.get("seller_sid") or [""])[0].strip()
    supply_id = (qs.get("supply_id") or [""])[0].strip()
    bt = (qs.get("type") or ["png"])[0].strip()
    if not seller_sid or not supply_id:
        self._send_json({"ok": False, "error": "缺少 seller_sid 或 supply_id"}, 400)
        return
    code, err, token = self._resolve_user_shop_token(seller_sid)
    if code:
        self._send_json({"ok": False, "error": err}, code)
        return
    r = wb_api.get_fbs_supply_barcode(token, supply_id, bt)
    if not r.get("success"):
        self._send_json({"ok": False, "error": r.get("error") or "取条码失败"}, 400)
        return
    self._send_json({"ok": True, "barcode": r.get("barcode") or "", "file": r.get("file") or ""})

def handle_wb_fbs_reshipment(handler, parsed: urllib.parse.ParseResult) -> None:
    self = handler
    import wbweb.api_server as api

    if not self._ensure_login():
        return
    import wb_api
    
    qs = urllib.parse.parse_qs(parsed.query or "")
    seller_sid = (qs.get("seller_sid") or [""])[0].strip()
    if not seller_sid:
        self._send_json({"ok": False, "error": "缺少 seller_sid"}, 400)
        return
    code, err, token = self._resolve_user_shop_token(seller_sid)
    if code:
        self._send_json({"ok": False, "error": err}, code)
        return
    r = wb_api.get_fbs_reshipment_orders(token)
    if not r.get("success"):
        self._send_json({"ok": False, "error": r.get("error") or "补发列表失败"}, 400)
        return
    self._send_json({"ok": True, "orders": r.get("orders") or []})
