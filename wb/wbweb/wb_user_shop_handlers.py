# -*- coding: utf-8 -*-
"""用户店铺与仓库缓存相关 HTTP 处理器。"""
from __future__ import annotations

import urllib.parse


def refresh_shop_seller_info_snapshot(
    uid: int, token: str, wb_api, wb_auth_db
) -> tuple[bool, str]:
    """拉取 seller-info 并写入 wb_user_shops（与「提交密钥」同一套 add_user_shop）。"""
    info_r = wb_api.get_seller_info(token)
    if not info_r.get("success"):
        err = (info_r.get("error") if isinstance(info_r, dict) else None) or "拉取 seller-info 失败"
        return False, str(err)
    data_si = info_r.get("data")
    if not isinstance(data_si, dict):
        return False, "seller-info 返回非对象"
    ok_shop, msg_shop, _ = wb_auth_db.add_user_shop(uid, token, data_si, None)
    if ok_shop:
        return True, ""
    return False, str(msg_shop or "写入卖家信息失败")


def handle_user_shops_warehouses_get(
    handler, parsed: urllib.parse.ParseResult
) -> None:
    """GET /api/user/shops/warehouses?seller_sid= — 读取数据库中的店铺仓库缓存。"""
    self = handler

    if not self._ensure_login():
        return
    import wb_auth_db

    qs = urllib.parse.parse_qs(parsed.query or "")
    seller_sid = (qs.get("seller_sid") or [""])[0].strip()
    if not seller_sid:
        self._bad_request("缺少 seller_sid", warehouses=[])
        return
    u = self._get_auth_user()
    uid = int(u["id"])
    if not wb_auth_db.user_has_shop_sid(uid, seller_sid):
        self._forbidden("该店铺未绑定到当前账号", warehouses=[])
        return
    arr = wb_auth_db.list_user_shop_warehouses(uid, seller_sid)
    self._json_ok(warehouses=arr)


def handle_user_shops_warehouses_sync(handler) -> None:
    """
    POST /api/user/shops/warehouses-sync
    JSON: { seller_sid?: string }，不传 seller_sid 则同步当前账号全部已绑定店铺。
    成功时同时写入 wb_warehouse_catalog，供选品市场 wh 显示仓名。
    """
    self = handler

    if not self._ensure_login():
        return
    import wb_api
    import wb_auth_db

    try:
        import wb_db
    except ImportError:
        from wb import wb_db

    p = self._read_json_body()
    if not isinstance(p, dict):
        p = {}
    only_sid = str(p.get("seller_sid") or "").strip()
    u = self._get_auth_user()
    uid = int(u["id"])
    shops = wb_auth_db.list_user_shops(uid)
    targets = []
    for sh in shops:
        sid = str(sh.get("seller_sid") or "").strip()
        if not sid:
            continue
        if only_sid and sid != only_sid:
            continue
        targets.append({"seller_sid": sid, "shop_name": sh.get("shop_name")})
    if only_sid and not targets:
        self._send_json({"ok": False, "error": "未找到该店铺或该店铺未绑定", "results": []}, 400)
        return
    if not targets:
        self._send_json({"ok": False, "error": "当前账号暂无可同步店铺", "results": []}, 400)
        return

    results: list[dict] = []
    ok_count = 0
    total_warehouses = 0
    seller_info_ok_count = 0
    any_wh_catalog_upsert = False
    for sh in targets:
        sid = str(sh.get("seller_sid") or "").strip()
        token = wb_auth_db.get_wb_api_token_for_shop(uid, sid)
        if not token:
            results.append(
                {
                    "seller_sid": sid,
                    "shop_name": sh.get("shop_name") or sid,
                    "ok": False,
                    "error": "该店铺未配置 API Token",
                    "saved_count": 0,
                    "seller_info_refreshed": False,
                    "seller_info_error": "",
                }
            )
            continue
        r = wb_api.get_seller_warehouses(token)
        if not r.get("success"):
            wh_err = r.get("error") or "拉取仓库失败"
            si_ref, si_err = refresh_shop_seller_info_snapshot(uid, token, wb_api, wb_auth_db)
            if si_ref:
                seller_info_ok_count += 1
            results.append(
                {
                    "seller_sid": sid,
                    "shop_name": sh.get("shop_name") or sid,
                    "ok": False,
                    "error": wh_err,
                    "saved_count": 0,
                    "seller_info_refreshed": si_ref,
                    "seller_info_error": si_err,
                }
            )
            continue
        arr = r.get("data") if isinstance(r.get("data"), list) else []
        ok_w, msg_w, n_w = wb_auth_db.replace_user_shop_warehouses(uid, sid, arr)
        si_ref, si_err = refresh_shop_seller_info_snapshot(uid, token, wb_api, wb_auth_db)
        if si_ref:
            seller_info_ok_count += 1
        results.append(
            {
                "seller_sid": sid,
                "shop_name": sh.get("shop_name") or sid,
                "ok": bool(ok_w),
                "error": "" if ok_w else (msg_w or "保存仓库缓存失败"),
                "saved_count": int(n_w or 0),
                "seller_info_refreshed": si_ref,
                "seller_info_error": si_err,
            }
        )
        if ok_w:
            ok_count += 1
            total_warehouses += int(n_w or 0)
            if arr:
                wb_db.upsert_warehouse_catalog_from_norm_rows(arr)
                any_wh_catalog_upsert = True

    if any_wh_catalog_upsert:
        try:
            from wb.wb_office_region_map import invalidate_office_maps
        except ImportError:
            from wb_office_region_map import invalidate_office_maps
        invalidate_office_maps()

    all_ok = ok_count == len(results)
    msg = f"已完成 {ok_count}/{len(results)} 家店铺仓库同步，共写入 {total_warehouses} 条仓库记录"
    if seller_info_ok_count:
        msg += f"；已刷新 {seller_info_ok_count} 家卖家信息（seller-info）"
    self._send_json(
        {
            "ok": all_ok,
            "message": msg,
            "synced_shop_count": ok_count,
            "total_shop_count": len(results),
            "total_warehouses": total_warehouses,
            "seller_info_refreshed_count": seller_info_ok_count,
            "results": results,
        }
    )


def handle_user_shops_warehouses_fetch_test_post(handler) -> None:
    """
    POST /api/user/shops/warehouses-fetch-test
    JSON: { seller_sid?: string }。不传则对当前账号全部已绑定店铺各拉一次 Marketplace GET /api/v3/warehouses，
    成功则写入 wb_warehouse_catalog（选品市场 wh → 仓名）。
    """
    self = handler

    if not self._ensure_login():
        return
    import wb_api
    import wb_auth_db

    try:
        import wb_db
    except ImportError:
        from wb import wb_db

    p = self._read_json_body()
    if not isinstance(p, dict):
        p = {}
    only_sid = str(p.get("seller_sid") or "").strip()
    u = self._get_auth_user()
    uid = int(u["id"])
    shops = wb_auth_db.list_user_shops(uid)
    targets: list[dict] = []
    for sh in shops:
        sid = str(sh.get("seller_sid") or "").strip()
        if not sid:
            continue
        if only_sid and sid != only_sid:
            continue
        targets.append({"seller_sid": sid, "shop_name": sh.get("shop_name")})
    if only_sid and not targets:
        self._send_json(
            {"ok": False, "error": "未找到该店铺或该店铺未绑定", "results": []},
            400,
        )
        return
    if not targets:
        self._send_json(
            {"ok": False, "error": "当前账号暂无可测店铺", "results": []},
            400,
        )
        return

    results: list[dict] = []
    to_save_wh: list[dict] = []
    api_url = getattr(wb_api, "WAREHOUSES_LIST_URL", "")
    for sh in targets:
        sid = str(sh.get("seller_sid") or "").strip()
        token = wb_auth_db.get_wb_api_token_for_shop(uid, sid)
        if not token:
            results.append(
                {
                    "seller_sid": sid,
                    "shop_name": sh.get("shop_name") or sid,
                    "ok": False,
                    "error": "该店铺未配置 API Token",
                    "marketplace_url": api_url,
                    "normalized_count": 0,
                    "normalized": [],
                    "raw": None,
                }
            )
            continue
        v = wb_api.get_seller_warehouses_marketplace_verbose(token)
        if v.get("success"):
            wdata = v.get("data") if isinstance(v.get("data"), list) else []
            for x in wdata:
                if isinstance(x, dict):
                    to_save_wh.append(x)
        results.append(
            {
                "seller_sid": sid,
                "shop_name": sh.get("shop_name") or sid,
                "ok": bool(v.get("success")),
                "error": v.get("error") or "",
                "marketplace_url": api_url,
                "normalized_count": len(v.get("data") or []),
                "normalized": v.get("data") if isinstance(v.get("data"), list) else [],
                "raw": v.get("raw"),
            }
        )

    saved_wh = 0
    save_wh_err: str | None = None
    if to_save_wh:
        saved_wh, save_wh_err = wb_db.upsert_warehouse_catalog_from_norm_rows(to_save_wh)
        try:
            from wb.wb_office_region_map import invalidate_office_maps
        except ImportError:
            from wb_office_region_map import invalidate_office_maps
        invalidate_office_maps()

    self._send_json(
        {
            "ok": all(r.get("ok") for r in results),
            "marketplace_url": api_url,
            "hint": "规范化数据已写入 wb_warehouse_catalog（与 offices 目录不同）。",
            "results": results,
            "saved_warehouse_rows": saved_wh,
            "save_warehouse_error": save_wh_err,
        }
    )


def _marketplace_offices_query_from_body(p: dict) -> dict[str, int]:
    """将前端/JSON 里的 cargo_type、delivery_type 转为 WB 查询参数 cargoType、deliveryType。"""
    out: dict[str, int] = {}
    if not isinstance(p, dict):
        return out
    mapping = (("cargo_type", "cargoType"), ("delivery_type", "deliveryType"))
    for src, dst in mapping:
        if src not in p:
            continue
        try:
            out[dst] = int(p[src])
        except (TypeError, ValueError):
            continue
    return out


def handle_user_shops_offices_fetch_test_post(handler) -> None:
    """
    POST /api/user/shops/offices-fetch-test
    JSON: { seller_sid?: string, cargo_type?: int, delivery_type?: int }
    调用 Marketplace GET /api/v3/offices；成功返回的网点列表写入 MySQL wb_office_catalog。
    """
    self = handler

    if not self._ensure_login():
        return
    import wb_api
    import wb_auth_db

    try:
        import wb_db
    except ImportError:
        from wb import wb_db

    p = self._read_json_body()
    if not isinstance(p, dict):
        p = {}
    only_sid = str(p.get("seller_sid") or "").strip()
    q_off = _marketplace_offices_query_from_body(p)
    u = self._get_auth_user()
    uid = int(u["id"])
    shops = wb_auth_db.list_user_shops(uid)
    targets: list[dict] = []
    for sh in shops:
        sid = str(sh.get("seller_sid") or "").strip()
        if not sid:
            continue
        if only_sid and sid != only_sid:
            continue
        targets.append({"seller_sid": sid, "shop_name": sh.get("shop_name")})
    if only_sid and not targets:
        self._send_json(
            {"ok": False, "error": "未找到该店铺或该店铺未绑定", "results": []},
            400,
        )
        return
    if not targets:
        self._send_json(
            {"ok": False, "error": "当前账号暂无可测店铺", "results": []},
            400,
        )
        return

    results: list[dict] = []
    to_save: list[dict] = []
    to_save_wh: list[dict] = []
    base_hint = getattr(wb_api, "OFFICES_LIST_URL", "")
    for sh in targets:
        sid = str(sh.get("seller_sid") or "").strip()
        token = wb_auth_db.get_wb_api_token_for_shop(uid, sid)
        if not token:
            results.append(
                {
                    "seller_sid": sid,
                    "shop_name": sh.get("shop_name") or sid,
                    "ok": False,
                    "error": "该店铺未配置 API Token",
                    "request_url": base_hint,
                    "query_applied": q_off,
                    "item_count": 0,
                    "raw": None,
                }
            )
            continue
        v = wb_api.get_seller_offices_marketplace_verbose(
            token, q_off if q_off else None
        )
        items = v.get("items") if isinstance(v.get("items"), list) else []
        if v.get("success") and items:
            to_save.extend(x for x in items if isinstance(x, dict))
        vw = wb_api.get_seller_warehouses_marketplace_verbose(token)
        if vw.get("success"):
            wdata = vw.get("data") if isinstance(vw.get("data"), list) else []
            for x in wdata:
                if isinstance(x, dict):
                    to_save_wh.append(x)
        results.append(
            {
                "seller_sid": sid,
                "shop_name": sh.get("shop_name") or sid,
                "ok": bool(v.get("success")),
                "error": v.get("error") or "",
                "request_url": v.get("request_url") or base_hint,
                "query_applied": q_off,
                "item_count": len(items),
                "raw": v.get("raw"),
            }
        )

    saved_n = 0
    save_err: str | None = None
    saved_wh = 0
    save_wh_err: str | None = None
    if to_save:
        saved_n, save_err = wb_db.upsert_office_catalog_from_api_items(to_save)
    if to_save_wh:
        saved_wh, save_wh_err = wb_db.upsert_warehouse_catalog_from_norm_rows(to_save_wh)
    if to_save or to_save_wh:
        try:
            from wb.wb_office_region_map import invalidate_office_maps
        except ImportError:
            from wb_office_region_map import invalidate_office_maps
        invalidate_office_maps()

    self._send_json(
        {
            "ok": all(r.get("ok") for r in results),
            "hint": "offices → wb_office_catalog；warehouses（已绑定卖家仓，商品 wh 多为此 id）→ wb_warehouse_catalog。拉取本接口时会同时写入两张表。",
            "results": results,
            "saved_office_rows": saved_n,
            "save_error": save_err,
            "saved_warehouse_rows": saved_wh,
            "save_warehouse_error": save_wh_err,
        }
    )
