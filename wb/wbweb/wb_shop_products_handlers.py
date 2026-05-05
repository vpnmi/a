# -*- coding: utf-8 -*-
from __future__ import annotations

import json
import os
import threading
import time
import traceback
import copy
import urllib.parse


def handle_wb_all_products_db(handler, parsed: urllib.parse.ParseResult) -> None:
    self = handler
    import wbweb.api_server as api

    """GET /api/wb/all-products/db?...&time_field=publish|update&time_from=&time_to= — 本地店铺商品分页；tag_id 按 raw_json.tags；时间按 wb_created_at / wb_updated_at 日期（与列表「发布时间」「更新时间」一致）。"""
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
    page, page_size, nm_id_val, subject_leaf_ids, wh_id_val, tag_id_val, list_search_val, time_mode, time_from_d, time_to_d, price_sort_val, sort_time_val, sort_time_field_val, qerr = (
        api._wb_parse_all_products_db_qs(qs)
    )
    if qerr:
        self._send_json({"ok": False, "error": qerr, "items": [], "total": 0}, 400)
        return
    zero_stock = api._wb_parse_zero_stock_flag(qs)
    if zero_stock and wh_id_val is not None:
        self._send_json(
            {"ok": False, "error": "zero_stock 与 warehouse_id 不能同时使用", "items": [], "total": 0},
            400,
        )
        return
    wh_prefix, wh_err = api._wb_resolve_warehouse_filter_name(uid, seller_sid, None if zero_stock else wh_id_val)
    if wh_err:
        self._send_json({"ok": False, "error": wh_err, "items": [], "total": 0}, 400)
        return
    items, total, err = wb_db.query_shop_products_page(
        user_id=uid,
        shop_id=int(shop_id),
        page=page,
        page_size=page_size,
        nm_id=nm_id_val,
        list_search=list_search_val,
        subject_leaf_ids=subject_leaf_ids if subject_leaf_ids else None,
        attach_raw_json=False,
        stock_warehouse_name_prefix=wh_prefix,
        filter_zero_stock=bool(zero_stock),
        filter_tag_id=tag_id_val,
        time_field=time_mode,
        time_from=time_from_d,
        time_to=time_to_d,
        sort_price=price_sort_val,
        sort_time=sort_time_val,
        sort_time_field=sort_time_field_val,
    )
    if err:
        self._bad_request(err, items=[], total=0)
        return
    _cr = api._wb_resolve_cny_rub_rate_for_list_api()
    payload: dict = {
        "ok": True,
        "source": "db",
        "items": items,
        "total": int(total),
        "page": max(1, page),
        "page_size": page_size,
        "seller_sid": seller_sid,
        "shop_id": int(shop_id),
        "cny_rub_rate": _cr,
    }
    if zero_stock:
        payload["warehouse_filter"] = {"mode": "zero_stock"}
    elif wh_id_val is not None and wh_prefix:
        payload["warehouse_filter"] = {"id": int(wh_id_val), "name": wh_prefix}
    if tag_id_val is not None:
        payload["tag_filter"] = {"id": int(tag_id_val)}
    self._send_json(payload)

def handle_wb_all_products_db_warehouses(handler, parsed: urllib.parse.ParseResult) -> None:
    self = handler
    import wbweb.api_server as api

    """GET /api/wb/all-products/db/warehouses — 与 db 同分页参数，仅返回本页 Marketplace 仓库库存（供前端第二阶段合并）。"""
    if not self._ensure_login():
        return
    import wb_auth_db
    import wb_db
    
    qs = urllib.parse.parse_qs(parsed.query or "")
    seller_sid = (qs.get("seller_sid") or [""])[0].strip()
    if not seller_sid:
        self._bad_request("缺少 seller_sid", rows=[])
        return
    u = self._get_auth_user()
    uid = int(u["id"])
    if not wb_auth_db.user_has_shop_sid(uid, seller_sid):
        self._forbidden("该店铺未绑定到当前账号", rows=[])
        return
    shop_id = wb_auth_db.get_shop_db_id_for_user_sid(uid, seller_sid)
    if shop_id is None:
        self._bad_request("无法定位店铺记录", rows=[])
        return

    # 允许按 nm_ids=1,2,3... 直接补齐价格快照（供「批量列队发布」任务展开缺价自动回填）。
    nm_ids_list: list[int] = []
    nm_ids_raw = (qs.get("nm_ids") or [""])[0]
    if nm_ids_raw is not None and str(nm_ids_raw).strip() != "":
        try:
            parts = str(nm_ids_raw).replace("，", ",").split(",")
        except Exception:
            parts = []
        seen_nm: set[int] = set()
        for p0 in parts:
            t = str(p0).strip()
            if not t:
                continue
            try:
                n = int(t)
            except (TypeError, ValueError):
                continue
            if n > 0 and n not in seen_nm:
                seen_nm.add(n)
                nm_ids_list.append(n)
    page, page_size, nm_id_val, subject_leaf_ids, wh_id_val, tag_id_val, list_search_val, time_mode, time_from_d, time_to_d, price_sort_val, sort_time_val, sort_time_field_val, qerr = (
        api._wb_parse_all_products_db_qs(qs)
    )
    if qerr:
        self._bad_request(qerr, rows=[])
        return
    zero_stock = api._wb_parse_zero_stock_flag(qs)
    if zero_stock and wh_id_val is not None:
        self._bad_request("zero_stock 与 warehouse_id 不能同时使用", rows=[])
        return
    wh_prefix, wh_err = api._wb_resolve_warehouse_filter_name(uid, seller_sid, None if zero_stock else wh_id_val)
    if wh_err:
        self._bad_request(wh_err, rows=[])
        return
    items, _total, err = wb_db.query_shop_products_page(
        user_id=uid,
        shop_id=int(shop_id),
        page=page,
        page_size=page_size,
        nm_id=nm_id_val,
        list_search=list_search_val,
        subject_leaf_ids=subject_leaf_ids if subject_leaf_ids else None,
        attach_raw_json=True,
        stock_warehouse_name_prefix=wh_prefix,
        filter_zero_stock=bool(zero_stock),
        filter_tag_id=tag_id_val,
        time_field=time_mode,
        time_from=time_from_d,
        time_to=time_to_d,
        sort_price=price_sort_val,
        sort_time=sort_time_val,
        sort_time_field=sort_time_field_val,
    )
    if err:
        self._bad_request(err, rows=[])
        return
    wh_hint_extra = ""
    if not items:
        self._json_ok(
            page=max(1, page),
            page_size=page_size,
            rows=[],
            hint=(
                "0 库存筛选：本页无匹配商品。"
                if zero_stock
                else ("" if not wh_prefix else f"按仓库「{wh_prefix}」筛选：本页无商品或无匹配库存快照。")
            ),
        )
        return
    raw_cards: list[dict] = []
    for it in items:
        rs = it.pop("_raw_json", None)
        card: dict = {}
        if rs is not None:
            s = str(rs).strip()
            if s:
                try:
                    parsed_card = json.loads(s)
                    if isinstance(parsed_card, dict):
                        card = parsed_card
                except json.JSONDecodeError:
                    card = {}
        raw_cards.append(card)
    token_wh = wb_auth_db.get_wb_api_token_for_shop(uid, seller_sid)
    if not token_wh:
        wh_hint_extra = " 仓库列：未配置 API Token，无法实时查询 Marketplace 库存。"
        for it in items:
            it.setdefault("warehouses", [])
            it.setdefault("warehouses_text", "")
    else:
        wh_hint_extra = api._wb_enrich_items_warehouse_stocks(token_wh, items, raw_cards)
    rows_out: list[dict] = []
    for it in items:
        rows_out.append(
            {
                "nm_id": it.get("nm_id"),
                "chrt_id": it.get("chrt_id"),
                "warehouses": it.get("warehouses") if isinstance(it.get("warehouses"), list) else [],
                "warehouses_text": (it.get("warehouses_text") or "") if it.get("warehouses_text") is not None else "",
            }
        )
    wh_persist_hint = ""
    persist_ok = False
    persist_fail = False
    if token_wh:
        snapshots: list[tuple[int, str]] = []
        for it in items:
            nm = it.get("nm_id")
            if nm is None:
                continue
            try:
                nmid = int(nm)
            except (TypeError, ValueError):
                continue
            lines = it.get("warehouses") if isinstance(it.get("warehouses"), list) else []
            text = (it.get("warehouses_text") or "") if it.get("warehouses_text") is not None else ""
            try:
                js = json.dumps({"lines": lines, "text": text}, ensure_ascii=False)
            except Exception:
                js = '{"lines":[],"text":""}'
            snapshots.append((nmid, js))
        if snapshots:
            upd, uerr = wb_db.apply_shop_product_stock_snapshots(uid, int(shop_id), snapshots)
            if uerr:
                persist_fail = True
                wh_persist_hint = " 本页库存回写数据库失败：" + (uerr or "")[:300]
            else:
                persist_ok = True
                wh_persist_hint = " 合计更新数据库行数：%s。" % int(upd)
    if not token_wh:
        wh_head = "所在仓库为本页展示用（未配置 Token 时无法拉 Marketplace，未写入数据库）。"
    elif persist_ok:
        wh_head = "所在仓库为本页从 Marketplace 拉取，并已写入 stock_warehouses_json / stock_synced_at，供下次直接读库。"
    elif persist_fail:
        wh_head = "所在仓库为本页从 Marketplace 拉取，但写库失败（仍以本次响应展示）。"
    else:
        wh_head = "所在仓库为本页从 Marketplace 拉取（本页无有效 nm 快照条目，未写库）。"
    self._json_ok(
        page=max(1, page),
        page_size=page_size,
        rows=rows_out,
        hint=wh_head + wh_persist_hint + wh_hint_extra,
    )

def handle_wb_all_products_db_prices(handler, parsed: urllib.parse.ParseResult) -> None:
    self = handler
    import wbweb.api_server as api

    if not self._ensure_login():
        return
    import wb_api
    import wb_auth_db
    import wb_db
    
    qs = urllib.parse.parse_qs(parsed.query or "")
    seller_sid = (qs.get("seller_sid") or [""])[0].strip()
    if not seller_sid:
        self._bad_request("缺少 seller_sid", rows=[])
        return
    u = self._get_auth_user()
    uid = int(u["id"])
    if not wb_auth_db.user_has_shop_sid(uid, seller_sid):
        self._forbidden("该店铺未绑定到当前账号", rows=[])
        return
    shop_id = wb_auth_db.get_shop_db_id_for_user_sid(uid, seller_sid)
    if shop_id is None:
        self._bad_request("无法定位店铺记录", rows=[])
        return

    # 支持 nm_ids=1,2,3... 用于按需补齐价格快照（不依赖分页）。
    nm_ids_list: list[int] = []
    nm_ids_raw = (qs.get("nm_ids") or [""])[0]
    if nm_ids_raw is not None and str(nm_ids_raw).strip() != "":
        try:
            parts = str(nm_ids_raw).replace("，", ",").split(",")
        except Exception:
            parts = []
        seen_nm: set[int] = set()
        for p0 in parts:
            t = str(p0).strip()
            if not t:
                continue
            try:
                n = int(t)
            except (TypeError, ValueError):
                continue
            if n > 0 and n not in seen_nm:
                seen_nm.add(n)
                nm_ids_list.append(n)
    page, page_size, nm_id_val, subject_leaf_ids, wh_id_val, tag_id_val, list_search_val, time_mode, time_from_d, time_to_d, price_sort_val, sort_time_val, sort_time_field_val, qerr = (
        api._wb_parse_all_products_db_qs(qs)
    )
    if qerr:
        self._bad_request(qerr, rows=[])
        return
    zero_stock = api._wb_parse_zero_stock_flag(qs)
    if zero_stock and wh_id_val is not None:
        self._bad_request("zero_stock 与 warehouse_id 不能同时使用", rows=[])
        return
    wh_prefix, wh_err = api._wb_resolve_warehouse_filter_name(uid, seller_sid, None if zero_stock else wh_id_val)
    if wh_err:
        self._bad_request(wh_err, rows=[])
        return
    items: list[dict] = []
    err = ""
    _total = 0
    if nm_ids_list:
        by_nm, berr = wb_db.shop_product_price_fields_for_nm_ids_batch(uid, int(shop_id), nm_ids_list)
        if berr:
            self._bad_request(berr, rows=[])
            return
        for nmid in nm_ids_list:
            row = by_nm.get(int(nmid)) or {}
            if not isinstance(row, dict):
                row = {}
            row.setdefault("nm_id", int(nmid))
            items.append(row)
        _total = len(items)
        page = 1
        page_size = max(1, len(items))
    else:
        items, _total, err = wb_db.query_shop_products_page(
            user_id=uid,
            shop_id=int(shop_id),
            page=page,
            page_size=page_size,
            nm_id=nm_id_val,
            list_search=list_search_val,
            subject_leaf_ids=subject_leaf_ids if subject_leaf_ids else None,
            attach_raw_json=False,
            stock_warehouse_name_prefix=wh_prefix,
            filter_zero_stock=bool(zero_stock),
            filter_tag_id=tag_id_val,
            time_field=time_mode,
            time_from=time_from_d,
            time_to=time_to_d,
            sort_price=price_sort_val,
            sort_time=sort_time_val,
            sort_time_field=sort_time_field_val,
        )
    if err:
        self._bad_request(err, rows=[])
        return
    list_cny_rub = api._wb_resolve_cny_rub_rate_for_list_api()
    if not items:
        self._json_ok(
            page=max(1, page),
            page_size=page_size,
            rows=[],
            cny_rub_rate=list_cny_rub,
            hint=(
                "0 库存筛选：本页无匹配商品。"
                if zero_stock
                else ("" if not wh_prefix else f"按仓库「{wh_prefix}」筛选：本页无商品。")
            ),
        )
        return
    collect_cny_rate = list_cny_rub
    
    token = wb_auth_db.get_wb_api_token_for_shop(uid, seller_sid)
    rows_out: list[dict] = []
    persist_prices: list[tuple] = []
    if not token:
        for it in items:
            rows_out.append(
                {
                    "nm_id": it.get("nm_id"),
                    "list_price_cny_main": it.get("list_price_cny_main"),
                    "price_api_final_cny": it.get("price_api_final_cny"),
                    "price_api_basic_cny": it.get("price_api_basic_cny"),
                    "price_api_discount_pct": it.get("price_api_discount_pct"),
                }
            )
        self._json_ok(
            page=max(1, page),
            page_size=page_size,
            rows=rows_out,
            cny_rub_rate=list_cny_rub,
            hint="价格列：未配置 API Token，无法从「Цены и скидки」拉取。",
        )
        return
    
    rows_out = []
    need_pairs: list[tuple[int, int]] = []
    for idx, it in enumerate(items):
        ps = it.get("price_synced_at")
        if ps is not None and str(ps).strip() != "":
            rows_out.append(
                {
                    "nm_id": it.get("nm_id"),
                    "list_price_cny_main": it.get("list_price_cny_main"),
                    "price_api_final_cny": it.get("price_api_final_cny"),
                    "price_api_basic_cny": it.get("price_api_basic_cny"),
                    "price_api_discount_pct": it.get("price_api_discount_pct"),
                }
            )
            continue
        nm = it.get("nm_id")
        try:
            nm_i = int(nm) if nm is not None else 0
        except (TypeError, ValueError):
            nm_i = 0
        if nm_i > 0:
            need_pairs.append((len(rows_out), nm_i))
        rows_out.append(
            {
                "nm_id": nm,
                "list_price_cny_main": it.get("list_price_cny_main"),
                "price_api_final_cny": it.get("price_api_final_cny"),
                "price_api_basic_cny": it.get("price_api_basic_cny"),
                "price_api_discount_pct": it.get("price_api_discount_pct"),
            }
        )
    
    api_batches = 0
    nm_to_pack: dict[int, tuple[int, int, int]] = {}
    for chunk_start in range(0, len(need_pairs), 1000):
        if chunk_start > 0:
            time.sleep(api._WB_PRICES_API_MIN_INTERVAL_SEC)
        chunk = need_pairs[chunk_start : chunk_start + 1000]
        seen_b: set[int] = set()
        nms: list[int] = []
        for _, nmi in chunk:
            if nmi in seen_b:
                continue
            seen_b.add(nmi)
            nms.append(nmi)
        if not nms:
            continue
        api_batches += 1
        pres = wb_api.prices_list_goods_filter_by_nm_list(token, nms)
        if not pres.get("success"):
            continue
        for g in pres.get("list_goods") or []:
            if not isinstance(g, dict):
                continue
            nmid, fk, bk, disc = api._wb_prices_list_goods_row_nm_final_basic_disc(g)
            if nmid is not None and fk is not None and fk > 0:
                bb = bk if (bk is not None and bk > 0) else fk
                dd = int(disc) if disc is not None else 0
                if dd < 0 or dd > 99:
                    dd = 0
                nm_to_pack[nmid] = (int(fk), int(bb), int(dd))
    
    for row_idx, nm_i in need_pairs:
        pack = nm_to_pack.get(nm_i)
        final_y: float | None = None
        basic_y: float | None = None
        disc_pct: int | None = None
        lcny: float | None = None
        if pack is not None:
            fk, bk, dp = pack
            if fk > 0:
                persist_prices.append((nm_i, fk, bk, dp))
                final_y = round(float(fk) / 100.0, 2)
                basic_y = round(float(bk) / 100.0, 2)
                disc_pct = int(dp)
                # 列表第一行人民币输入框默认用最终价
                lcny = float(int(round(final_y)))
        else:
            for it0 in items:
                try:
                    if int(it0.get("nm_id")) == int(nm_i):
                        lcny = it0.get("list_price_cny_main")
                        final_y = it0.get("price_api_final_cny")
                        basic_y = it0.get("price_api_basic_cny")
                        disc_pct = it0.get("price_api_discount_pct")
                        break
                except (TypeError, ValueError):
                    continue
        cur = rows_out[row_idx]
        cur["list_price_cny_main"] = lcny
        cur["price_api_final_cny"] = final_y
        cur["price_api_basic_cny"] = basic_y
        cur["price_api_discount_pct"] = disc_pct
    
    api_called = api_batches
    
    hint_tail = ""
    if persist_prices:
        upd_p, uerr_p = wb_db.apply_shop_product_price_snapshots(uid, int(shop_id), persist_prices)
        if uerr_p:
            hint_tail = " 本页价格回写数据库失败：" + (uerr_p or "")[:300]
        else:
            hint_tail = " 本页已写入价格快照（最终/划线/折扣）共 %s 行。" % int(upd_p)
    if api_called == 0:
        head = "价格列：本页均已从本地库读取「价格快照」，未请求「Цены и скидки」。"
    else:
        head = (
            "价格列：本页无快照商品已分 %s 批 POST（nmList，每批≤1000）拉取「Цены и скидки」（全尺码取最低展示价）；其余行已读库。"
            % int(api_called)
        )
    self._send_json(
        {
            "ok": True,
            "page": max(1, page),
            "page_size": page_size,
            "rows": rows_out,
            "cny_rub_rate": list_cny_rub,
            "hint": head + hint_tail,
        }
    )

def handle_wb_all_products_inline_price(handler) -> None:
    self = handler
    import wbweb.api_server as api

    if not self._ensure_login():
        return
    import wb_api
    import wb_auth_db
    import wb_db
    
    try:
            handle_wb_all_products_inline_price_impl(self, wb_api, wb_auth_db, wb_db)
    except Exception as e:
        try:
            api._wbweb_log_line(f"[inline-price] {e!r}\n{traceback.format_exc()}")
        except Exception:
            pass
        self._send_json({"ok": False, "error": f"服务端异常: {e!s}"[:800]}, 500)

def handle_wb_all_products_inline_price_impl(handler, wb_api, wb_auth_db, wb_db) -> None:
    self = handler
    import wbweb.api_server as api

    p = self._read_json_body()
    if not isinstance(p, dict):
        self._send_json({"ok": False, "error": "请求体须为 JSON 对象"}, 400)
        return
    seller_sid = (p.get("seller_sid") or "").strip()
    if not seller_sid:
        self._send_json({"ok": False, "error": "缺少 seller_sid"}, 400)
        return
    try:
        nm_id = int(p.get("nm_id"))
    except (TypeError, ValueError):
        self._send_json({"ok": False, "error": "nm_id 无效"}, 400)
        return
    if nm_id < 1:
        self._send_json({"ok": False, "error": "nm_id 无效"}, 400)
        return
    try:
        price_cny = float(p.get("price_cny"))
    except (TypeError, ValueError):
        self._send_json({"ok": False, "error": "price_cny 须为有效数字"}, 400)
        return
    if price_cny <= 0 or price_cny >= 1_000_000_000:
        self._send_json({"ok": False, "error": "人民币金额须在有效范围内"}, 400)
        return
    
    disc_req: int | None = None
    if "discount_pct" in p:
        dr = p.get("discount_pct")
        if dr is None or dr == "":
            disc_req = None
        else:
            try:
                disc_req = int(round(float(dr)))
            except (TypeError, ValueError):
                self._send_json({"ok": False, "error": "discount_pct 须为 0–99 的整数"}, 400)
                return
            if disc_req < 0 or disc_req > 99:
                self._send_json({"ok": False, "error": "discount_pct 须为 0–99 的整数"}, 400)
                return
    
    u = self._get_auth_user()
    uid = int(u["id"])
    if not wb_auth_db.user_has_shop_sid(uid, seller_sid):
        self._send_json({"ok": False, "error": "该店铺未绑定到当前账号"}, 403)
        return
    shop_id = wb_auth_db.get_shop_db_id_for_user_sid(uid, seller_sid)
    if shop_id is None:
        self._send_json({"ok": False, "error": "无法定位店铺记录"}, 400)
        return
    token = wb_auth_db.get_wb_api_token_for_shop(uid, seller_sid)
    if not token:
        self._send_json({"ok": False, "error": "该店铺未配置 API Token"}, 400)
        return
    
    # 业务口径：price_cny 为折后价（人民币元，四舍五入为整数参与 task）；discount 为当前卖家折扣%；
    # upload/task：折前整数 = round(折后整数/(1-折扣%))，与折扣一并提交（不经 cny_rub）。
    disc_use = disc_req
    if disc_use is None:
        d_db, _derr = wb_db.get_shop_product_price_api_discount_pct(uid, int(shop_id), int(nm_id))
        disc_use = int(d_db) if d_db is not None else 0
    list_rate = api._wb_resolve_cny_rub_rate_for_list_api()
    price_task, disc_task = api._wb_inline_task_price_discount_from_discounted_cny(
        float(price_cny), int(disc_use)
    )
    sale_int = int(round(float(price_cny)))
    if sale_int < 1:
        sale_int = 1
    strike_int = int(price_task)
    disc_int = int(disc_task)
    goods = [{"nmID": int(nm_id), "price": strike_int, "discount": disc_int}]
    try:
        api._wbweb_log_line(
            "[inline-price] request "
            f"nm_id={nm_id} price_cny={price_cny!s} list_cny_rub_rate={list_rate!s} (display only) disc_use={disc_use} "
            f"task_price_int={price_task} task_discount_pct={disc_task} goods={goods!s}"
        )
    except Exception:
        pass
    r = wb_api.discounts_prices_upload_task(token, goods)
    try:
        _raw_snip = str(r.get("raw") or "")[:800]
        _err_snip = str(r.get("error") or "")
        if len(_err_snip) > 400:
            _err_snip = _err_snip[:400] + "..."
        api._wbweb_log_line(
            "[inline-price] upload_task "
            f"success={bool(r.get('success'))} http_status={r.get('http_status')!s} "
            f"error={_err_snip!s} raw_head={_raw_snip!s}"
        )
    except Exception:
        pass
    if not r.get("success"):
        self._send_json(
            {
                "ok": False,
                "error": r.get("error") or "提交价格失败",
            },
            400,
        )
        return
    
    # 提交后回读 prices 接口，取最终/划线/折扣，并写库（能拉多少写多少）。
    final_k: int | None = None
    basic_k: int | None = None
    disc_pct: int | None = None
    pres2 = wb_api.prices_list_goods_filter_by_nm(token, nm_id)
    if pres2.get("success"):
        sz2 = pres2.get("sizes") or []
        if isinstance(sz2, list) and sz2:
            fk, sk = api._wb_sizes_min_final_and_strike_kopecks(sz2)
            if fk is not None and fk > 0:
                final_k = int(fk)
                basic_k = int(sk) if sk is not None and sk > 0 else int(fk)
                disc_pct = int(api._wb_discount_pct_from_strike_final_kopecks(basic_k, final_k))
    try:
        api._wbweb_log_line(
            "[inline-price] prices_list nm_id="
            f"{nm_id} success={bool(pres2.get('success'))} final_k={final_k!s} basic_k={basic_k!s} disc_pct={disc_pct!s}"
        )
    except Exception:
        pass
    if final_k is not None and final_k > 0:
        _, _upd_err = wb_db.apply_shop_product_price_snapshots(
            uid, int(shop_id), [(nm_id, int(final_k), int(basic_k or final_k), int(disc_pct or 0))]
        )

    # 响应给前端「折后/折前/折扣」：与本次提交的整数口径一致（人民币语义），
    # 不把价库回读的卢布÷100误标成 ¥（否则与输入混算会出现乱套）。
    final_y = float(sale_int)
    basic_y = float(strike_int) if disc_int > 0 else float(sale_int)
    lcny = float(sale_int)

    self._send_json(
        {
            "ok": True,
            "message": "已提交价格更新",
            "list_price_cny_main": lcny,
            "price_api_final_cny": final_y,
            "price_api_basic_cny": basic_y,
            "price_api_discount_pct": disc_int,
        }
    )


def _all_products_batch_anchor_cny(fields: dict) -> float | None:
    import math

    pf = fields.get("price_api_final_cny")
    pl = fields.get("list_price_cny_main")
    for raw in (pf, pl):
        if raw is None:
            continue
        try:
            x = float(raw)
        except (TypeError, ValueError):
            continue
        if math.isfinite(x) and x > 0:
            return x
    return None


def _all_products_batch_synth_publish_row(fields: dict, anchor: float) -> dict:
    import math

    s: dict = {"publish_price_cny": float(anchor)}
    pb = fields.get("price_api_basic_cny")
    if pb is not None:
        try:
            b = float(pb)
            if math.isfinite(b) and b > 0:
                s["publish_basic_cny"] = b
        except (TypeError, ValueError):
            pass
    pd = fields.get("price_api_discount_pct")
    if pd is not None and str(pd).strip() != "":
        try:
            di = int(pd)
            if 0 <= di <= 99:
                s["publish_discount_pct"] = di
        except (TypeError, ValueError):
            pass
    return s


def _wb_resolve_merge_target_imt_auto(
    nm_ids: list[int],
    ctx_map: dict[int, dict],
    pend_map: dict[int, int],
) -> tuple[int | None, str]:
    """
    未传 merge_target_imt 时自动推断主 targetIMT（稳定优先于勾选顺序）：
    1) 所选 nm 中同一 imt_id（快照）出现 ≥2 次 → 取该 imt（已同步的同组）；
    2) 否则若 wb_shop_merge_pending 在所选 nm 上仅有一种 target_imt → 取该值（待同步同批）；
    3) 若 pending 上存在多种 target_imt → 返回错误文案，须手填「合并目标 imt」；
    4) 否则退回勾选顺序第一条的 imt。
    """
    from collections import Counter

    imt_vals: list[int] = []
    for nmid in nm_ids:
        row = ctx_map.get(int(nmid)) or {}
        iv = row.get("imt_id")
        try:
            ii = int(iv) if iv is not None else 0
        except (TypeError, ValueError):
            ii = 0
        if ii > 0:
            imt_vals.append(ii)
    if imt_vals:
        cnt = Counter(imt_vals)
        best_imt, fq = cnt.most_common(1)[0]
        if fq >= 2:
            return int(best_imt), ""

    if pend_map:
        uniq_t: set[int] = set()
        for t in pend_map.values():
            try:
                ti = int(t)
            except (TypeError, ValueError):
                continue
            if ti > 0:
                uniq_t.add(ti)
        if len(uniq_t) > 1:
            return None, (
                "所选行存在多种不同的「待同步合并目标 imt」，无法自动判定主 imt；"
                "请在「合并目标 imt」中填写本次要并入的 target imt"
            )
        if len(uniq_t) == 1:
            return next(iter(uniq_t)), ""

    first_nm = int(nm_ids[0])
    row0 = ctx_map.get(first_nm) or {}
    iv0 = row0.get("imt_id")
    try:
        t0 = int(iv0) if iv0 is not None else 0
    except (TypeError, ValueError):
        t0 = 0
    if t0 < 1:
        return None, "无法确定 targetIMT"
    return t0, ""


def _wb_batch_edit_fetch_price_snapshots_with_retries(
    token: str,
    to_refresh: list[int],
    chunk_sz: int,
    *,
    intended: dict[int, tuple[int, int, int]] | None = None,
) -> tuple[list[tuple[int, int, int, int]], list[int]]:
    """
    POST /api/v2/upload/task 成功后，用 list/goods/filter 回读现价并组装 apply_shop_product_price_snapshots 行。

    WB 的 upload/task 是异步队列，提交后 10s~几分钟才真正落店铺；这里把"等待 + 重试"的预算加大到约 30s：
      - max_rounds=8，退避 1.5→2.2→3.0→...；
      - 若传入 intended（本次提交的目标价），则读回的值**等于 intended** 时视为已落店铺提前退出，加速大多数场景。

    未命中的 nm 通过返回值第二项暴露给调用方，由调用方决定是否用 intended 作为回写兜底。
    """
    import wbweb.api_server as api

    import wb_api

    want: set[int] = set()
    for x in to_refresh:
        try:
            v = int(x)
        except (TypeError, ValueError):
            continue
        if v > 0:
            want.add(v)
    if not want:
        return [], []
    by_nm: dict[int, tuple[int, int, int]] = {}
    # 总预算 ~30s（1.5 + 2.2 + 3.0 + 3.8 + 4.6 + 5.4 + 6.2 + 7.0 ≈ 33.7s）
    delays = [1.5, 2.2, 3.0, 3.8, 4.6, 5.4, 6.2, 7.0]
    for rnd, pause_sec in enumerate(delays):
        if not want:
            break
        if rnd > 0:
            time.sleep(pause_sec)
        remaining = sorted(want)
        for j in range(0, len(remaining), chunk_sz):
            if j > 0:
                time.sleep(api._WB_PRICES_API_MIN_INTERVAL_SEC)
            part = remaining[j : j + chunk_sz]
            pres = wb_api.prices_list_goods_filter_by_nm_list(token, part)
            if not pres.get("success"):
                continue
            for g in pres.get("list_goods") or []:
                nmid, fk, bk, disc = api._wb_prices_list_goods_row_nm_final_basic_disc(g)
                if nmid is None or fk is None or fk < 1:
                    continue
                basic_k = int(bk) if bk is not None and bk > 0 else int(fk)
                d = int(disc) if disc is not None else 0
                # 若传了 intended，只有当读回值和目标值匹配时才算"已落店铺"，防止把 WB 异步队列里的旧值当成最新状态
                if intended is not None:
                    exp = intended.get(int(nmid))
                    if exp is not None:
                        ef, eb, ed = exp
                        if int(fk) != int(ef) or int(basic_k) != int(eb) or d != int(ed):
                            # 还是旧值或中间态——不要覆盖 intended，继续等下一轮
                            continue
                by_nm[int(nmid)] = (int(fk), int(basic_k), d)
                want.discard(int(nmid))
    snap_rows = [(n, t[0], t[1], t[2]) for n, t in sorted(by_nm.items())]
    failed = sorted(want)
    return snap_rows, failed


def handle_wb_all_products_batch_edit(handler) -> None:
    """
    POST /api/wb/all-products/batch-edit
    直接调 WB（upload/task 价、Marketplace 库存、content 更新品牌、moveNm 合并 SKU）并写回本地快照；不进任务列队。
    JSON：seller_sid, nm_ids,
      apply_merge_sku：true 时仅提交官方 POST /content/v2/cards/moveNm（targetIMT+nmIDs），
        与改价/库存/品牌互斥；须 2–30 个 nm（追加合并不必全选原组，含组内 1 条 + 新商品即可），
        本地须同一 subject；各 nm 须有 imtID。未传 merge_target_imt 时 targetIMT 自动推断：优先「所选中快照 imt
        出现次数 ≥2 的多数派」，其次「所选 nm 在 wb_shop_merge_pending 中唯一一致的 target_imt」，否则取勾选
        顺序第一条的 imt；pending 多种目标时须手填 merge_target_imt。
      apply_price +（百分比/固定/折扣/折后一口价 与采集批量一致）；
      publish_discount_price_mode：可选 adjust_strike（默认，调整折前价）| adjust_final（调整折后价），
        仅在填写 publish_discount_pct 时生效；adjust_final 时不要同时传百分比或固定加减，
      apply_stock + warehouse_id + stock_amount（≥0）,
      apply_brand + brand_mode clear|set + brand_name（set 时必填；所选须同一 subject_id）
    """
    self = handler
    import math

    import wbweb.api_server as api

    import wb_api
    import wb_auth_db
    import wb_collected_batch_price as wcbp
    import wb_db

    if not self._ensure_login():
        return
    p = self._read_json_body()
    if not isinstance(p, dict):
        self._send_json({"ok": False, "error": "请求体须为 JSON 对象"}, 400)
        return
    seller_sid = (p.get("seller_sid") or "").strip()
    if not seller_sid:
        self._send_json({"ok": False, "error": "缺少 seller_sid"}, 400)
        return
    nm_ids_raw = p.get("nm_ids")
    if not isinstance(nm_ids_raw, list) or not nm_ids_raw:
        self._send_json({"ok": False, "error": "请选择 nm_ids"}, 400)
        return
    nm_ids: list[int] = []
    seen_nm: set[int] = set()
    for x in nm_ids_raw:
        try:
            n = int(x)
        except (TypeError, ValueError):
            continue
        if n > 0 and n not in seen_nm:
            seen_nm.add(n)
            nm_ids.append(n)
    if not nm_ids:
        self._send_json({"ok": False, "error": "nm_ids 无效"}, 400)
        return
    if len(nm_ids) > 1000:
        self._send_json({"ok": False, "error": "单次最多 1000 个 nm_id"}, 400)
        return

    apply_merge_sku = bool(p.get("apply_merge_sku"))
    apply_price = bool(p.get("apply_price"))
    apply_stock = bool(p.get("apply_stock"))
    apply_brand = bool(p.get("apply_brand"))

    u = self._get_auth_user()
    uid = int(u["id"])
    if not wb_auth_db.user_has_shop_sid(uid, seller_sid):
        self._send_json({"ok": False, "error": "该店铺未绑定到当前账号"}, 403)
        return
    shop_id = wb_auth_db.get_shop_db_id_for_user_sid(uid, seller_sid)
    if shop_id is None:
        self._send_json({"ok": False, "error": "无法定位店铺记录"}, 400)
        return

    code, err_tok, token = self._resolve_user_shop_token(seller_sid)
    if code != 0:
        self._send_json({"ok": False, "error": err_tok}, code)
        return

    if apply_merge_sku:
        if apply_price or apply_stock or apply_brand:
            self._send_json(
                {
                    "ok": False,
                    "error": "合并 SKU 时不要同时提交改价、改库存或改品牌（请取消勾选或分次提交）",
                },
                400,
            )
            return
        if len(nm_ids) < 2:
            self._send_json(
                {"ok": False, "error": "合并 SKU 须至少勾选 2 个商品"},
                400,
            )
            return
        if len(nm_ids) > 30:
            self._send_json(
                {"ok": False, "error": "官方 moveNm 单次最多 30 个 nmID"},
                400,
            )
            return
        ctx_map, cerr = wb_db.shop_product_move_nm_merge_context_batch(
            uid, int(shop_id), nm_ids
        )
        if cerr:
            self._send_json({"ok": False, "error": cerr}, 500)
            return
        missing = [n for n in nm_ids if n not in ctx_map]
        if missing:
            self._send_json(
                {
                    "ok": False,
                    "error": "部分 nm 在本地库不存在: "
                    + ",".join(str(x) for x in missing[:20]),
                },
                400,
            )
            return
        subj_set: set[int] = set()
        bad_imt: list[int] = []
        bad_subj: list[int] = []
        for nmid in nm_ids:
            row = ctx_map.get(nmid) or {}
            imt = row.get("imt_id")
            sj = row.get("subject_id")
            if imt is None or int(imt) < 1:
                bad_imt.append(int(nmid))
            if sj is None or int(sj) < 1:
                bad_subj.append(int(nmid))
            else:
                subj_set.add(int(sj))
        if bad_imt:
            self._send_json(
                {
                    "ok": False,
                    "error": "以下 nm 缺少有效 imtID（请先「同步商品」或确认卡片已关联 imt）: "
                    + ",".join(str(x) for x in bad_imt[:25]),
                },
                400,
            )
            return
        if bad_subj:
            self._send_json(
                {
                    "ok": False,
                    "error": "以下 nm 未设置 subject（类目），请先同步商品: "
                    + ",".join(str(x) for x in bad_subj[:25]),
                },
                400,
            )
            return
        if len(subj_set) != 1:
            self._send_json(
                {
                    "ok": False,
                    "error": "所选商品末级类目 subject 不一致，无法合并（官方要求仅相同 subject）",
                },
                400,
            )
            return
        pend_map, perr = wb_db.shop_merge_pending_targets_for_nm_ids(
            uid, int(shop_id), nm_ids
        )
        if perr:
            self._send_json({"ok": False, "error": "读取合并待同步标记失败: " + perr[:500]}, 500)
            return

        allowed: set[int] = set()
        for nmid in nm_ids:
            rr = ctx_map.get(int(nmid)) or {}
            iv = rr.get("imt_id")
            try:
                if iv is not None and int(iv) >= 1:
                    allowed.add(int(iv))
            except (TypeError, ValueError):
                pass
        for _pt in pend_map.values():
            if _pt and int(_pt) > 0:
                allowed.add(int(_pt))

        mti_raw = p.get("merge_target_imt")
        if mti_raw is not None and str(mti_raw).strip() != "":
            try:
                override_imt = int(mti_raw)
            except (TypeError, ValueError):
                override_imt = 0
            if override_imt < 1:
                self._send_json(
                    {"ok": False, "error": "merge_target_imt 须为正整数"},
                    400,
                )
                return
            if override_imt not in allowed:
                self._send_json(
                    {
                        "ok": False,
                        "error": "merge_target_imt 须为所选商品之一当前的 imtID，或其在待同步记录中的 target imt",
                    },
                    400,
                )
                return
            target_imt = override_imt
        else:
            auto_t, auto_err = _wb_resolve_merge_target_imt_auto(nm_ids, ctx_map, pend_map)
            if auto_err:
                self._send_json({"ok": False, "error": auto_err}, 400)
                return
            if auto_t is None or int(auto_t) < 1:
                self._send_json(
                    {
                        "ok": False,
                        "error": "无法自动确定 targetIMT，请填写「合并目标 imt」",
                    },
                    400,
                )
                return
            target_imt = int(auto_t)
        r_mv = wb_api.content_cards_move_nm_merge_by_imt(token, target_imt, nm_ids)
        if not r_mv.get("success"):
            self._send_json(
                {
                    "ok": False,
                    "error": r_mv.get("error") or "moveNm 请求失败",
                    "wb_body": r_mv.get("data"),
                },
                400,
            )
            return
        data_mv = r_mv.get("data")
        if isinstance(data_mv, dict) and data_mv.get("error") is True:
            self._send_json(
                {
                    "ok": False,
                    "error": str(
                        data_mv.get("errorText") or data_mv.get("message") or data_mv
                    )[:2000],
                    "wb_body": data_mv,
                },
                400,
            )
            return
        import uuid

        _batch_uid = str(uuid.uuid4())
        _mperr = wb_db.shop_merge_pending_upsert_batch(
            uid, int(shop_id), nm_ids, int(target_imt), _batch_uid
        )
        if _mperr:
            print(
                f"[wb_shop_products] merge pending 写入失败: {_mperr}",
                flush=True,
            )
        self._send_json(
            {
                "ok": True,
                "message": (
                    f"已向 WB 提交合并 SKU（moveNm）：targetIMT={target_imt}，共 {len(nm_ids)} 个 nmID"
                    "（未手填时由系统自动推断：优先所选中重复出现的快照 imt，其次唯一待同步目标；冲突时请填"
                    "「合并目标 imt」）"
                ),
                "target_imt": int(target_imt),
                "merge_pending_batch_id": _batch_uid,
                "wb_body": data_mv,
            }
        )
        return

    if not apply_price and not apply_stock and not apply_brand:
        self._send_json(
            {"ok": False, "error": "请至少勾选改价、改库存、改品牌或合并 SKU 之一"},
            400,
        )
        return

    try:
        from config import get_cny_rub_rate
    except ImportError:
        from wb.config import get_cny_rub_rate

    try:
        rate_f = float(get_cny_rub_rate())
    except (TypeError, ValueError):
        rate_f = 11.5
    if not math.isfinite(rate_f) or rate_f <= 0:
        rate_f = 11.5

    fields_map, ferr = wb_db.shop_product_price_fields_for_nm_ids_batch(
        uid, int(shop_id), nm_ids
    )
    if ferr:
        self._send_json({"ok": False, "error": ferr}, 500)
        return
    missing = [n for n in nm_ids if n not in fields_map]
    if missing:
        self._send_json(
            {
                "ok": False,
                "error": "部分 nm_id 在本地店铺库中不存在: " + ",".join(str(x) for x in missing[:20]),
            },
            400,
        )
        return

    price_percent: float | None = None
    price_fixed_add: float | None = None
    discount_override: int | None = None
    final_cny_override: float | None = None

    if apply_price:
        discount_price_mode = str(p.get("publish_discount_price_mode") or "").strip().lower()
        if discount_price_mode not in ("adjust_strike", "adjust_final"):
            discount_price_mode = "adjust_strike"

        raw_pub_final = p.get("publish_final_price_cny")
        if raw_pub_final is not None and not (
            isinstance(raw_pub_final, str) and not str(raw_pub_final).strip()
        ):
            try:
                final_cny_override = float(raw_pub_final)
            except (TypeError, ValueError):
                self._send_json(
                    {"ok": False, "error": "publish_final_price_cny 须为数字"},
                    400,
                )
                return
            if not math.isfinite(final_cny_override) or final_cny_override <= 0:
                self._send_json(
                    {"ok": False, "error": "publish_final_price_cny 须为大于 0 的有限数"},
                    400,
                )
                return

        raw_po = p.get("publish_discount_pct")
        if raw_po is not None and not (isinstance(raw_po, str) and not str(raw_po).strip()):
            try:
                di = int(round(float(raw_po)))
            except (TypeError, ValueError):
                self._send_json(
                    {"ok": False, "error": "publish_discount_pct 须为 0–99 的整数"},
                    400,
                )
                return
            if di < 0 or di > 99:
                self._send_json(
                    {"ok": False, "error": "publish_discount_pct 须在 0–99 之间"},
                    400,
                )
                return
            discount_override = di

        price_percent_raw = p.get("price_percent")
        price_fixed_raw = p.get("price_fixed_add")

        if final_cny_override is not None:
            if price_percent_raw is not None:
                self._send_json(
                    {"ok": False, "error": "填写折后一口价时请勿同时填写百分比调整"},
                    400,
                )
                return
            if price_fixed_raw is not None:
                self._send_json(
                    {"ok": False, "error": "填写折后一口价时请勿同时填写固定加减"},
                    400,
                )
                return
        else:
            if price_percent_raw is not None:
                try:
                    price_percent = float(price_percent_raw)
                except (TypeError, ValueError):
                    self._send_json({"ok": False, "error": "price_percent 无效"}, 400)
                    return
                if not math.isfinite(price_percent):
                    self._send_json({"ok": False, "error": "price_percent 无效"}, 400)
                    return
                if price_percent <= -100:
                    self._send_json(
                        {"ok": False, "error": "百分比调整不能 ≤ -100"},
                        400,
                    )
                    return
            if price_fixed_raw is not None:
                try:
                    price_fixed_add = float(price_fixed_raw)
                except (TypeError, ValueError):
                    self._send_json({"ok": False, "error": "price_fixed_add 无效"}, 400)
                    return
                if not math.isfinite(price_fixed_add):
                    self._send_json({"ok": False, "error": "price_fixed_add 无效"}, 400)
                    return

            if (
                discount_price_mode == "adjust_final"
                and discount_override is not None
                and (price_percent is not None or price_fixed_add is not None)
            ):
                self._send_json(
                    {
                        "ok": False,
                        "error": "选择「调整折后价」且已填写卖家折扣时，请勿同时填写按百分比或固定加减价",
                    },
                    400,
                )
                return

            if (
                price_percent is None
                and price_fixed_add is None
                and discount_override is None
            ):
                self._send_json(
                    {
                        "ok": False,
                        "error": "改价时请填写百分比、固定加减或卖家折扣(0–99)之一",
                    },
                    400,
                )
                return

        no_anchor: list[int] = []
        for nmid in nm_ids:
            anchor = _all_products_batch_anchor_cny(fields_map[nmid])
            if anchor is None:
                no_anchor.append(nmid)
        if no_anchor:
            self._send_json(
                {
                    "ok": False,
                    "error": "以下商品缺少有效折后价锚点（请先同步价格）: "
                    + ",".join(str(x) for x in no_anchor[:30]),
                },
                400,
            )
            return

    warehouse_id: int | None = None
    stock_amount: int | None = None
    if apply_stock:
        try:
            warehouse_id = int(p.get("warehouse_id"))
        except (TypeError, ValueError):
            self._send_json({"ok": False, "error": "warehouse_id 无效"}, 400)
            return
        if warehouse_id <= 0:
            self._send_json({"ok": False, "error": "请选择卖家仓库"}, 400)
            return
        try:
            stock_amount = int(p.get("stock_amount"))
        except (TypeError, ValueError):
            self._send_json({"ok": False, "error": "stock_amount 须为整数"}, 400)
            return
        if stock_amount < 0:
            self._send_json({"ok": False, "error": "库存数量须 ≥0"}, 400)
            return

    brand_mode = str(p.get("brand_mode") or "").strip().lower()
    brand_name_req = str(p.get("brand_name") or "").strip()
    brand_name_final = ""
    if apply_brand:
        if brand_mode not in ("clear", "set"):
            self._send_json({"ok": False, "error": "brand_mode 须为 clear 或 set"}, 400)
            return
        if brand_mode == "set":
            subjects_chk: set[int] = set()
            for nmid in nm_ids:
                frow = fields_map[nmid]
                sid_raw = frow.get("subject_id")
                try:
                    si = int(sid_raw) if sid_raw is not None and str(sid_raw).strip() != "" else 0
                except (TypeError, ValueError):
                    si = 0
                if si <= 0:
                    self._send_json(
                        {
                            "ok": False,
                            "error": f"nm_id={nmid} 未设置类目 subject_id，无法批量指定品牌",
                        },
                        400,
                    )
                    return
                subjects_chk.add(si)
            if len(subjects_chk) != 1:
                self._send_json(
                    {
                        "ok": False,
                        "error": "所选商品末级类目 subject_id 不一致，无法批量指定品牌（清空品牌不受此限制）",
                    },
                    400,
                )
                return
            if not brand_name_req:
                self._send_json({"ok": False, "error": "指定品牌时请填写品牌名称"}, 400)
                return
            brand_name_final = brand_name_req[:200]

    goods: list[dict] = []
    price_pull_failed: list[int] = []
    if apply_price:
        for nmid in nm_ids:
            frow = fields_map[nmid]
            anchor = _all_products_batch_anchor_cny(frow)
            if anchor is None:
                continue
            s0 = _all_products_batch_synth_publish_row(frow, anchor)
            if final_cny_override is not None:
                fc = round(float(final_cny_override), 2)
                disc_eff = (
                    int(discount_override)
                    if discount_override is not None
                    else wcbp.derive_discount_pct_for_size_row(s0)
                )
                disc_eff = max(0, min(99, disc_eff))
                s0["publish_price_cny"] = fc
                s0["publish_discount_pct"] = disc_eff
                sk = wcbp.strike_cny_from_final_and_disc(fc, disc_eff)
                s0["publish_basic_cny"] = fc if math.isnan(sk) else sk
            else:
                ok_patch = wcbp.patch_size_row_publish_price_combo(
                    s0,
                    rate_f,
                    percent=price_percent,
                    fixed_add=price_fixed_add,
                    discount_override=discount_override,
                    discount_price_mode=discount_price_mode,
                )
                if not ok_patch:
                    self._send_json(
                        {"ok": False, "error": f"nm_id={nmid} 价格调整无法计算（锚点无效）"},
                        400,
                    )
                    return
            final_yuan = float(s0["publish_price_cny"])
            disc_use = int(s0.get("publish_discount_pct", 0))
            strike_int, disc_int = api._wb_inline_task_price_discount_from_discounted_cny(
                final_yuan, disc_use
            )
            goods.append({"nmID": int(nmid), "price": strike_int, "discount": disc_int})

    if apply_price and goods:
        chunk_sz = 1000
        for i in range(0, len(goods), chunk_sz):
            chunk = goods[i : i + chunk_sz]
            r = wb_api.discounts_prices_upload_task(token, chunk)
            if not r.get("success"):
                self._send_json(
                    {"ok": False, "error": r.get("error") or "批量提交价格失败"},
                    400,
                )
                return
        nm_price_set = {int(g["nmID"]) for g in goods}
        to_refresh = [n for n in nm_ids if n in nm_price_set]

        # 立即把"本次提交的目标价"写进本地快照，不等 WB 异步队列完成——
        # 否则在 WB 队列处理前（典型 10s~几分钟），读回仍是旧价，会把旧价当成"新状态"写回，
        # 表象就是"提交没反应，得点几次"。后面的 read-back 兜底仍会校验一致性。
        intended_by_nm: dict[int, tuple[int, int, int]] = {}
        intended_snap: list[tuple[int, int, int, int]] = []
        for g in goods:
            try:
                nmid_g = int(g["nmID"])
                price_rub = int(g["price"])  # 折前整数（RUB）
                disc_g = int(g.get("discount", 0) or 0)
            except (TypeError, ValueError, KeyError):
                continue
            if price_rub < 1 or disc_g < 0 or disc_g > 99:
                continue
            basic_k = price_rub * 100  # 折前（戈比）
            final_k = price_rub * (100 - disc_g)  # 折后（戈比）= RUB × (100 - disc)
            if final_k < 1:
                continue
            intended_by_nm[nmid_g] = (final_k, basic_k, disc_g)
            intended_snap.append((nmid_g, final_k, basic_k, disc_g))
        if intended_snap:
            try:
                wb_db.apply_shop_product_price_snapshots(uid, int(shop_id), intended_snap)
            except Exception as _e_pre:
                print(f"[wbweb][batch-edit] 预写意图快照失败: {_e_pre}", flush=True)

        time.sleep(max(1.0, api._WB_PRICES_API_MIN_INTERVAL_SEC))
        # 读回兜底：若 WB 真实价与 intended 一致 → 确认落地；不一致（WB 仍为旧值）→ 本轮 skip，下一轮再探测
        # 最长 ~30s 重试窗口。到时仍未落地，intended 快照保留；列表显示用户期望价。
        snap_rows, price_pull_failed = _wb_batch_edit_fetch_price_snapshots_with_retries(
            token, to_refresh, chunk_sz, intended=intended_by_nm
        )
        if snap_rows:
            wb_db.apply_shop_product_price_snapshots(uid, int(shop_id), snap_rows)

    stocks: list[dict] = []
    if apply_stock:
        wname = api._wb_seller_warehouse_display_name(token, int(warehouse_id))
        if not wname:
            self._send_json(
                {"ok": False, "error": "无法解析仓库名称，请确认 warehouse_id 属于当前店铺"},
                400,
            )
            return
        stock_missing: list[int] = []
        for nmid in nm_ids:
            frow = fields_map[nmid]
            sku = frow.get("sku") if frow.get("sku") is not None else ""
            sku = str(sku).strip()
            chrt_v = frow.get("chrt_id")
            chrt: int | None = None
            if chrt_v is not None and str(chrt_v).strip() != "":
                try:
                    chrt = int(chrt_v)
                except (TypeError, ValueError):
                    chrt = None
            line: dict = {"amount": int(stock_amount)}
            if chrt is not None and chrt >= 1:
                line["chrtId"] = chrt
            elif sku:
                line["sku"] = sku
            else:
                stock_missing.append(nmid)
                continue
            line["nm_id"] = int(nmid)
            stocks.append(line)
        if stock_missing:
            self._send_json(
                {
                    "ok": False,
                    "error": "以下 nm 缺少 chrt_id 与 sku，无法写库存: "
                    + ",".join(str(x) for x in stock_missing[:30]),
                },
                400,
            )
            return
        clean_stocks = []
        for it in stocks:
            d = {k: v for k, v in it.items() if k != "nm_id"}
            clean_stocks.append(d)
        r_st = wb_api.put_marketplace_stocks(token, int(warehouse_id), clean_stocks)
        if not r_st.get("success"):
            self._send_json(
                {"ok": False, "error": r_st.get("error") or "批量提交库存失败"},
                400,
            )
            return
        stock_snap_batch: list[tuple[int, str]] = []
        for it in stocks:
            nmid = int(it["nm_id"])
            prev_cell, _gerr = wb_db.get_shop_product_stock_warehouses_json(
                uid, int(shop_id), nmid
            )
            new_js = api._wb_merge_stock_snapshot_warehouse_line(
                prev_cell, wname, int(stock_amount)
            )
            stock_snap_batch.append((nmid, new_js))
        if stock_snap_batch:
            wb_db.apply_shop_product_stock_snapshots(uid, int(shop_id), stock_snap_batch)

    brand_items: list[tuple[int, str]] = []
    if apply_brand:
        target_brand = "" if brand_mode == "clear" else brand_name_final
        for nmid in nm_ids:
            br = wb_api.content_cards_update_seller_brand_only(
                token, int(nmid), target_brand
            )
            if not br.get("success"):
                self._send_json(
                    {
                        "ok": False,
                        "error": (br.get("error") or "品牌更新失败")
                        + f"（nm_id={nmid}）",
                    },
                    400,
                )
                return
            brand_items.append((int(nmid), target_brand))
        if brand_items:
            wb_db.apply_shop_product_brand_text_batch(uid, int(shop_id), brand_items)

    parts_msg = []
    if apply_price:
        parts_msg.append("价格")
    if apply_stock:
        parts_msg.append("库存")
    if apply_brand:
        parts_msg.append("品牌")
    msg_out = "已提交：" + "、".join(parts_msg)
    if apply_price and goods:
        # WB upload/task 是异步队列：本地列表已按本次目标价展示；WB 卖家后台通常 10 秒~几分钟落地。
        # 无须重复提交——短时间内重复提交会被 WB 判定为相同任务并忽略，反而延长落地时间。
        if price_pull_failed:
            tail = ", ".join(str(x) for x in price_pull_failed[:25])
            if len(price_pull_failed) > 25:
                tail += "…"
            msg_out += (
                "。价格已按目标值入队（本地列表已同步）；以下 nm 在 30s 内未等到 WB 队列落地，"
                "通常几分钟后 WB 后台会自行完成，请勿重复点击：" + tail
            )
        else:
            msg_out += "。价格已落 WB 并同步本地"
    out_body: dict = {"ok": True, "message": msg_out}
    if apply_price and goods and price_pull_failed:
        out_body["price_refresh_failed_nm_ids"] = price_pull_failed[:200]
    self._send_json(out_body)


def handle_wb_all_products_tag_link_post(handler) -> None:
    self = handler
    import wbweb.api_server as api

    """
    POST /api/wb/all-products/tag-link JSON { seller_sid, nm_ids: [], tag_ids: [] }
    tag_ids：要**追加**到所选商品上的标签 id（会与本地快照已有标签合并后调用 WB link，单卡最多 15 个标签）。
    """
    if not self._ensure_login():
        return
    try:
        import wb_api
        import wb_auth_db
        import wb_db
    except ImportError as e:
        self._send_json({"ok": False, "error": str(e)}, 500)
        return
    p = self._read_json_body()
    if not isinstance(p, dict):
        self._send_json({"ok": False, "error": "请求体须为 JSON 对象"}, 400)
        return
    seller_sid = (p.get("seller_sid") or "").strip()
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
    nm_raw = p.get("nm_ids")
    if not isinstance(nm_raw, list):
        nm_raw = []
    nm_ids: list[int] = []
    for x in nm_raw:
        try:
            n = int(x)
        except (TypeError, ValueError):
            continue
        if n > 0:
            nm_ids.append(n)
    nm_ids = list(dict.fromkeys(nm_ids))
    tag_add: list[int] = []
    tr = p.get("tag_ids")
    if isinstance(tr, list):
        for x in tr:
            try:
                tag_add.append(int(x))
            except (TypeError, ValueError):
                continue
    tag_add = [t for t in tag_add if t > 0]
    tag_add = list(dict.fromkeys(tag_add))
    if not nm_ids:
        self._send_json({"ok": False, "error": "请选择商品（nm_ids）"}, 400)
        return
    if not tag_add:
        self._send_json({"ok": False, "error": "请选择要追加的标签（tag_ids）"}, 400)
        return
    cat_r = wb_api.content_api_tags_list(token)
    if not cat_r.get("success"):
        self._send_json({"ok": False, "error": cat_r.get("error") or "无法获取标签目录"}, 400)
        return
    catalog: dict[int, dict] = {}
    for t in cat_r.get("tags") or []:
        if isinstance(t, dict) and t.get("id") is not None:
            try:
                catalog[int(t["id"])] = {
                    "id": int(t["id"]),
                    "name": str(t.get("name") or "")[:128],
                    "color": str(t.get("color") or "")[:32],
                }
            except (TypeError, ValueError):
                continue
    for ta in tag_add:
        if ta not in catalog:
            self._send_json({"ok": False, "error": f"标签 id {ta} 不存在或已被删除"}, 400)
            return
    snap, serr = wb_db.shop_product_tags_snapshot_batch(uid, int(shop_id), nm_ids)
    if serr:
        self._send_json({"ok": False, "error": serr}, 400)
        return
    results: list[dict] = []
    all_ok = True
    for nmid in nm_ids:
        cur_tags = snap.get(nmid) or []
        cur_ids: list[int] = []
        seen_m: set[int] = set()
        for ct in cur_tags:
            if isinstance(ct, dict) and ct.get("id") is not None:
                try:
                    ci = int(ct["id"])
                except (TypeError, ValueError):
                    continue
                if ci > 0 and ci not in seen_m:
                    seen_m.add(ci)
                    cur_ids.append(ci)
        merged: list[int] = list(cur_ids)
        for ta in tag_add:
            if ta not in seen_m:
                merged.append(ta)
                seen_m.add(ta)
        if len(merged) > 15:
            results.append(
                {
                    "nm_id": nmid,
                    "ok": False,
                    "error": f"该商品已有 {len(cur_ids)} 个标签，追加后超过 WB 单卡上限 15",
                }
            )
            all_ok = False
            continue
        lk = wb_api.content_api_tag_nomenclature_link(token, nmid, merged)
        if not lk.get("success"):
            results.append({"nm_id": nmid, "ok": False, "error": lk.get("error") or "WB 关联失败"})
            all_ok = False
            continue
        prior_by_id: dict[int, dict] = {}
        for ct in cur_tags:
            if isinstance(ct, dict) and ct.get("id") is not None:
                try:
                    prior_by_id[int(ct["id"])] = ct
                except (TypeError, ValueError):
                    continue
        tag_objs: list[dict] = []
        for tid in merged:
            if tid in prior_by_id:
                po = prior_by_id[tid]
                tag_objs.append(
                    {
                        "id": tid,
                        "name": str(po.get("name") or "")[:128],
                        "color": str(po.get("color") or "")[:32],
                    }
                )
            elif tid in catalog:
                c = catalog[tid]
                tag_objs.append(
                    {"id": tid, "name": str(c.get("name") or ""), "color": str(c.get("color") or "")}
                )
            else:
                tag_objs.append({"id": tid, "name": "", "color": ""})
        ok_db, dberr = wb_db.shop_product_set_tags_in_raw_json(uid, int(shop_id), nmid, tag_objs)
        if not ok_db:
            results.append(
                {
                    "nm_id": nmid,
                    "ok": False,
                    "error": "WB 已更新但本地 raw_json 未写入：" + (dberr or ""),
                }
            )
            all_ok = False
            continue
        results.append({"nm_id": nmid, "ok": True, "error": ""})
    self._send_json({"ok": all_ok, "results": results})

def handle_wb_all_products_tag_unlink_post(handler) -> None:
    self = handler
    import wbweb.api_server as api

    """
    POST /api/wb/all-products/tag-unlink JSON { seller_sid, nm_ids: [], tag_ids: [] }
    从所选商品上移除指定标签 id（可多个）；调用 WB link 写入「保留后的全部标签 id」。
    """
    if not self._ensure_login():
        return
    try:
        import wb_api
        import wb_auth_db
        import wb_db
    except ImportError as e:
        self._send_json({"ok": False, "error": str(e)}, 500)
        return
    p = self._read_json_body()
    if not isinstance(p, dict):
        self._send_json({"ok": False, "error": "请求体须为 JSON 对象"}, 400)
        return
    seller_sid = (p.get("seller_sid") or "").strip()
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
    nm_raw = p.get("nm_ids")
    if not isinstance(nm_raw, list):
        nm_raw = []
    nm_ids: list[int] = []
    for x in nm_raw:
        try:
            n = int(x)
        except (TypeError, ValueError):
            continue
        if n > 0:
            nm_ids.append(n)
    nm_ids = list(dict.fromkeys(nm_ids))
    tag_rm: list[int] = []
    tr = p.get("tag_ids")
    if isinstance(tr, list):
        for x in tr:
            try:
                tag_rm.append(int(x))
            except (TypeError, ValueError):
                continue
    tag_rm = [t for t in tag_rm if t > 0]
    tag_rm = list(dict.fromkeys(tag_rm))
    remove_set = frozenset(tag_rm)
    if not nm_ids:
        self._send_json({"ok": False, "error": "请选择商品（nm_ids）"}, 400)
        return
    if not tag_rm:
        self._send_json({"ok": False, "error": "请选择要移除的标签（tag_ids）"}, 400)
        return
    cat_r = wb_api.content_api_tags_list(token)
    if not cat_r.get("success"):
        self._send_json({"ok": False, "error": cat_r.get("error") or "无法获取标签目录"}, 400)
        return
    catalog: dict[int, dict] = {}
    for t in cat_r.get("tags") or []:
        if isinstance(t, dict) and t.get("id") is not None:
            try:
                catalog[int(t["id"])] = {
                    "id": int(t["id"]),
                    "name": str(t.get("name") or "")[:128],
                    "color": str(t.get("color") or "")[:32],
                }
            except (TypeError, ValueError):
                continue
    for ta in tag_rm:
        if ta not in catalog:
            self._send_json({"ok": False, "error": f"标签 id {ta} 不存在或已被删除"}, 400)
            return
    snap, serr = wb_db.shop_product_tags_snapshot_batch(uid, int(shop_id), nm_ids)
    if serr:
        self._send_json({"ok": False, "error": serr}, 400)
        return
    results: list[dict] = []
    all_ok = True
    for nmid in nm_ids:
        cur_tags = snap.get(nmid) or []
        cur_ids: list[int] = []
        seen_m: set[int] = set()
        for ct in cur_tags:
            if isinstance(ct, dict) and ct.get("id") is not None:
                try:
                    ci = int(ct["id"])
                except (TypeError, ValueError):
                    continue
                if ci > 0 and ci not in seen_m:
                    seen_m.add(ci)
                    cur_ids.append(ci)
        if not any(x in remove_set for x in cur_ids):
            results.append({"nm_id": nmid, "ok": True, "error": "", "noop": True})
            continue
        merged: list[int] = [x for x in cur_ids if x not in remove_set]
        lk = wb_api.content_api_tag_nomenclature_link(token, nmid, merged)
        if not lk.get("success"):
            results.append({"nm_id": nmid, "ok": False, "error": lk.get("error") or "WB 解除关联失败"})
            all_ok = False
            continue
        prior_by_id: dict[int, dict] = {}
        for ct in cur_tags:
            if isinstance(ct, dict) and ct.get("id") is not None:
                try:
                    prior_by_id[int(ct["id"])] = ct
                except (TypeError, ValueError):
                    continue
        tag_objs: list[dict] = []
        for tid in merged:
            if tid in prior_by_id:
                po = prior_by_id[tid]
                tag_objs.append(
                    {
                        "id": tid,
                        "name": str(po.get("name") or "")[:128],
                        "color": str(po.get("color") or "")[:32],
                    }
                )
            elif tid in catalog:
                c = catalog[tid]
                tag_objs.append(
                    {"id": tid, "name": str(c.get("name") or ""), "color": str(c.get("color") or "")}
                )
            else:
                tag_objs.append({"id": tid, "name": "", "color": ""})
        ok_db, dberr = wb_db.shop_product_set_tags_in_raw_json(uid, int(shop_id), nmid, tag_objs)
        if not ok_db:
            results.append(
                {
                    "nm_id": nmid,
                    "ok": False,
                    "error": "WB 已更新但本地 raw_json 未写入：" + (dberr or ""),
                }
            )
            all_ok = False
            continue
        results.append({"nm_id": nmid, "ok": True, "error": ""})
    self._send_json({"ok": all_ok, "results": results})


def handle_wb_all_products_tag_clear_post(handler) -> None:
    """
    POST /api/wb/all-products/tag-clear JSON { seller_sid, nm_ids: [] }
    权威清空：为每个 nm_id 调用 WB /content/v2/tag/nomenclature/link 传 tagsIDs=[]，
    不依赖本地 raw_json.tags 快照（解决本地快照落后导致 unlink 走 noop 的情况）。
    成功后把本地 raw_json.tags 同步置空。
    """
    self = handler
    if not self._ensure_login():
        return
    try:
        import wb_api
        import wb_auth_db
        import wb_db
    except ImportError as e:
        self._send_json({"ok": False, "error": str(e)}, 500)
        return
    p = self._read_json_body()
    if not isinstance(p, dict):
        self._send_json({"ok": False, "error": "请求体须为 JSON 对象"}, 400)
        return
    seller_sid = (p.get("seller_sid") or "").strip()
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
    nm_raw = p.get("nm_ids")
    if not isinstance(nm_raw, list):
        nm_raw = []
    nm_ids: list[int] = []
    for x in nm_raw:
        try:
            n = int(x)
        except (TypeError, ValueError):
            continue
        if n > 0:
            nm_ids.append(n)
    nm_ids = list(dict.fromkeys(nm_ids))
    if not nm_ids:
        self._send_json({"ok": False, "error": "请选择商品（nm_ids）"}, 400)
        return
    results: list[dict] = []
    all_ok = True
    for nmid in nm_ids:
        lk = wb_api.content_api_tag_nomenclature_link(token, nmid, [])
        if not lk.get("success"):
            results.append({"nm_id": nmid, "ok": False, "error": lk.get("error") or "WB 清除标签失败"})
            all_ok = False
            continue
        ok_db, dberr = wb_db.shop_product_set_tags_in_raw_json(uid, int(shop_id), nmid, [])
        if not ok_db:
            results.append(
                {
                    "nm_id": nmid,
                    "ok": False,
                    "error": "WB 已清空但本地 raw_json 未写入：" + (dberr or ""),
                }
            )
            all_ok = False
            continue
        results.append({"nm_id": nmid, "ok": True, "error": ""})
    try:
        wb_db.shop_products_distinct_tags_invalidate(uid, int(shop_id))
    except Exception:
        pass
    self._send_json({"ok": all_ok, "results": results})



def handle_wb_seller_card_for_edit(handler, parsed: urllib.parse.ParseResult) -> None:
    """GET /api/wb/seller-card-for-edit?seller_sid=&seller_nm_id=&nm_id= — 仅用库校验店铺与 nm；正文为卖家卡 JSON 组装的 item（与 GET collected-product 的 item 结构对齐）。"""
    self = handler
    import wbweb.api_server as api
    if not self._ensure_login():
        return
    try:
        import wb_api
    except ImportError as e:
        self._send_json({"ok": False, "error": str(e)}, 500)
        return
    qs = urllib.parse.parse_qs(parsed.query or "")
    seller_sid = (qs.get("seller_sid") or [""])[0].strip()
    try:
        seller_nm_id = int((qs.get("seller_nm_id") or ["0"])[0] or 0)
    except ValueError:
        seller_nm_id = 0
    try:
        nm_id = int((qs.get("nm_id") or ["0"])[0] or 0)
    except ValueError:
        nm_id = 0
    if not seller_sid or seller_nm_id <= 0:
        self._send_json({"ok": False, "error": "缺少 seller_sid 或 seller_nm_id"}, 400)
        return
    if nm_id <= 0:
        self._send_json({"ok": False, "error": "缺少 nm_id"}, 400)
        return
    u = self._get_auth_user()
    uid = int(u["id"])
    row, err, code = self._get_published_row_for_wb_update(
        uid, nm_id, seller_sid, seller_nm_id
    )
    if not row:
        self._send_json({"ok": False, "error": err}, code)
        return
    tc, terr, token = self._resolve_user_shop_token(seller_sid)
    if tc:
        self._send_json({"ok": False, "error": terr}, tc)
        return
    card, werr = wb_api._find_seller_card_by_nm(token, seller_nm_id)
    if not card:
        self._send_json({"ok": False, "error": werr or "未找到卖家商品"}, 400)
        return
    variants = wb_api._extract_variants_from_card(card)
    sv = None
    for v in variants:
        if not isinstance(v, dict):
            continue
        nid = v.get("nmID") or v.get("nmId")
        try:
            if int(nid) == int(seller_nm_id):
                sv = v
                break
        except (TypeError, ValueError):
            continue
    if sv is None and variants and isinstance(variants[0], dict):
        sv = variants[0]
    if not isinstance(sv, dict):
        self._send_json({"ok": False, "error": "卖家卡中无有效 variant"}, 400)
        return
    try:
        from config import get_cny_rub_rate
    except ImportError:
        from wb.config import get_cny_rub_rate
    
    cny_rub = float(get_cny_rub_rate())
    row_claim = {
        "claimed_seller_sid": row.get("claimed_seller_sid"),
        "claimed_warehouse_id": row.get("claimed_warehouse_id"),
        "claimed_warehouse_name": row.get("claimed_warehouse_name") or "",
        "pending_stock_amount": row.get("pending_stock_amount"),
        "publish_seller_nm_id": row.get("publish_seller_nm_id"),
    }
    item = api.build_published_edit_item_from_wb(
        nm_id,
        card,
        sv,
        row_claim,
        cny_rub,
        content_token=token,
        seller_nm_id=seller_nm_id,
    )
    self._send_json({"ok": True, "item": item, "source": "wb"})


def handle_wb_seller_card_update(handler) -> None:
    """POST /api/wb/seller-card-update — 已发布：请求体携带与 save 相同的商品字段 + seller_sid/seller_nm_id/nm_id；先调 WB，成功后再写本地库。"""
    self = handler
    import copy
    from collected_save_fields import collect_product_delta_fields_from_request

    if not self._ensure_login():
        return
    try:
        import wb_api
        import wb_auth_db
        import wb_db
    except ImportError as e:
        self._send_json({"ok": False, "error": str(e)}, 500)
        return
    p = self._read_json_body()
    if not isinstance(p, dict):
        self._send_json({"ok": False, "error": "请求体须为 JSON 对象"}, 400)
        return
    seller_sid = str(p.get("seller_sid") or "").strip()
    try:
        seller_nm_id = int(p.get("seller_nm_id"))
    except (TypeError, ValueError):
        seller_nm_id = 0
    try:
        nm_id = int(p.get("nm_id"))
    except (TypeError, ValueError):
        nm_id = 0
    if not seller_sid or seller_nm_id <= 0 or nm_id <= 0:
        self._send_json(
            {"ok": False, "error": "缺少 seller_sid、seller_nm_id 或 nm_id"}, 400
        )
        return
    u = self._get_auth_user()
    uid = int(u["id"])
    row, err, code = self._get_published_row_for_wb_update(
        uid, nm_id, seller_sid, seller_nm_id
    )
    if not row:
        self._send_json({"ok": False, "error": err}, code)
        return
    
    fields_delta, cerr = collect_product_delta_fields_from_request(p)
    if cerr:
        self._send_json({"ok": False, "error": cerr}, 400)
        return
    
    if "sizes_json" in fields_delta:
        try:
            import wb_sizes_json_publish_save as wsp_save
        except ImportError:
            from wb import wb_sizes_json_publish_save as wsp_save
        try:
            from config import get_cny_rub_rate
        except ImportError:
            from wb.config import get_cny_rub_rate
        rate_sv = float(get_cny_rub_rate())
        if rate_sv <= 0:
            rate_sv = 11.5
        new_sz, sz_err = wsp_save.normalize_sizes_json_for_collected_save(
            fields_delta["sizes_json"], row.get("sizes_json"), rate_sv
        )
        if sz_err:
            self._send_json({"ok": False, "error": sz_err}, 400)
            return
        fields_delta["sizes_json"] = new_sz
    
    row_wb = copy.deepcopy(row)
    row_wb.update(fields_delta)
    
    touch_vendor_code = (
        "pending_stock_amount" in p
        or "claimed_warehouse_id" in p
        or "claimed_warehouse_name" in p
        or "price_basic" in p
        or "price_product" in p
    )
    if touch_vendor_code:
        csid = str(row_wb.get("claimed_seller_sid") or "").strip()
        body_sid = str(p.get("seller_sid") or "").strip()
        if not csid and body_sid:
            csid = body_sid
        if not csid:
            self._send_json(
                {
                    "ok": False,
                    "error": (
                        "发布时保存价/仓需生成卖家编码，但未找到店铺：请在请求中传入 seller_sid"
                    ),
                },
                400,
            )
            return
        shop_db_id = wb_auth_db.get_shop_db_id_for_user_sid(uid, csid)
        if not shop_db_id:
            self._send_json(
                {
                    "ok": False,
                    "error": "无法解析店铺数据库 id，请确认该 seller_sid 已在全局设置绑定",
                },
                400,
            )
            return
        existing_vc = str(row_wb.get("vendor_code") or "").strip()
        if not (existing_vc and not wb_db.is_platform_vendor_code(existing_vc, nm_id)):
            new_vc = wb_db.vendor_code_for_collect_product_row(
                int(shop_db_id), row_wb, nm_id
            )
            if new_vc:
                row_wb["vendor_code"] = new_vc
    
    vc_final = str(row_wb.get("vendor_code") or "").strip()
    if not vc_final:
        self._send_json(
            {
                "ok": False,
                "error": "无法确定卖家货号 vendor_code，请在表单填写或先保存一次",
            },
            400,
        )
        return
    
    tc, terr, token = self._resolve_user_shop_token(seller_sid)
    if tc:
        self._send_json({"ok": False, "error": terr}, tc)
        return
    
    r = wb_api.content_cards_update_from_collected_row(
        token, seller_nm_id, row_wb, vc_final
    )
    if not r.get("success"):
        self._send_json(
            {
                "ok": False,
                "error": r.get("error") or "Wildberries 更新失败",
                "wb": (r.get("cards_upload") or {}),
                "detail": r.get("detail"),
            },
            400,
        )
        return
    persist: dict = dict(fields_delta)
    vc_rw = str(row_wb.get("vendor_code") or "").strip()
    if vc_rw:
        persist["vendor_code"] = vc_rw
    local_sync_note = ""
    if persist:
        ok_p, msg_p = wb_db.update_collected_product_local(
            nm_id, persist, auth_user_id=uid
        )
        if ok_p:
            local_sync_note = " 已同步写入本地库。"
        else:
            print(
                f"[wbweb][seller-card-update] WB 已接受但本地落库失败 nm={nm_id}: {msg_p}",
                flush=True,
            )
            local_sync_note = f"（注意：本地落库失败：{msg_p[:200]}）"
    
    det = r.get("detail") if isinstance(r.get("detail"), dict) else {}
    tprev = (det.get("title_submitted_preview") or "").strip()
    ep = (det.get("cards_endpoint") or "content/v2/cards/update|upload").strip()
    msg = (
        f"已向 Wildberries 提交商品卡更新（接口：{ep}）。"
        f" 采集 nm_id={nm_id}，卖家 nmID={seller_nm_id}。"
        f"{local_sync_note}"
    )
    if tprev:
        msg += f" 本次提交的标题（前 80 字）：{tprev[:80]}"
        if len(tprev) > 80:
            msg += "…"
        msg += "。"
    else:
        msg += " 本次未携带非空标题（接口仍可能只更新了其它字段）。"
    if det.get("wb_notices"):
        msg += " WB 提示：" + " | ".join(det["wb_notices"][:12])[:800]
    if r.get("prices_discount_log"):
        msg += " " + str(r.get("prices_discount_log"))
    try:
        snip = str(det.get("wb_response_snippet") or "")[:1800]
        print(
            f"[wbweb][seller-card-update] ok user_id={uid} collect_nm={nm_id} "
            f"seller_nm={seller_nm_id} title_len={det.get('title_submitted_len')} "
            f"prices_discount_ok={r.get('prices_discount_ok')} "
            f"prices_log={r.get('prices_discount_log')!r}\n"
            f"  wb_response_snippet={snip}",
            flush=True,
        )
    except Exception as e:
        print(f"[wbweb][seller-card-update] log print failed: {e}", flush=True)
    
    self._send_json(
        {
            "ok": True,
            "message": msg,
            "detail": det,
            "wb_body": (r.get("cards_upload") or {}).get("data"),
            "prices_discount_ok": r.get("prices_discount_ok"),
            "prices_discount_log": r.get("prices_discount_log"),
        }
    )


def handle_collected_products_batch_estimate_package_dims(handler) -> None:
    """
    POST JSON { nm_ids } — 按标题批量 DeepSeek 估算包装，单事务写入 dim_* / weight。
    每批条数：环境变量 WB_PACKAGE_DIMS_BATCH_CHUNK（默认 20）。
    """
    self = handler

    if not self._ensure_login():
        return
    try:
        import wb_auth_db
        import wb_db
        import wb_deepseek_package_dims as epd
    except ImportError as e:
        self._send_json({"ok": False, "error": str(e)}, 500)
        return
    
    u = self._get_auth_user()
    p = self._read_json_body()
    if not isinstance(p, dict):
        self._send_json({"ok": False, "error": "请求体须为 JSON 对象"}, 400)
        return
    nm_ids_raw = p.get("nm_ids")
    if not isinstance(nm_ids_raw, list):
        nm_ids_raw = []
    nm_ids: list[int] = []
    for x in nm_ids_raw:
        try:
            nm_ids.append(int(x))
        except (TypeError, ValueError):
            continue
    nm_ids = list(dict.fromkeys(nm_ids))
    if not nm_ids:
        self._send_json({"ok": False, "error": "请选择商品 nm_ids"}, 400)
        return
    
    shops = wb_auth_db.list_user_shops(int(u["id"]))
    allowed = {str(s.get("seller_sid") or "").strip() for s in shops if s.get("seller_sid")}
    allowed.discard("")
    claim_rows = {
        r["nm_id"]: r for r in wb_db.get_nm_claim_rows(nm_ids, auth_user_id=int(u["id"]))
    }
    for nmid in nm_ids:
        r = claim_rows.get(nmid)
        if not r:
            self._send_json({"ok": False, "error": f"nm_id={nmid} 不存在"}, 400)
            return
        cs = str(r.get("claimed_seller_sid") or "").strip()
        if cs and cs not in allowed:
            self._send_json(
                {"ok": False, "error": f"nm_id={nmid} 关联店铺 seller_sid 未绑定到当前账号"},
                403,
            )
            return
    
    rows_by_id = wb_db.get_collected_products_by_nm_ids(
        nm_ids, auth_user_id=int(u["id"])
    )
    for nmid in nm_ids:
        if nmid not in rows_by_id:
            self._send_json({"ok": False, "error": f"nm_id={nmid} 记录不存在"}, 400)
            return
    
    try:
        chunk = int(os.environ.get("WB_PACKAGE_DIMS_BATCH_CHUNK", "20"))
    except ValueError:
        chunk = 20
    try:
        tmo = float(os.environ.get("WB_PACKAGE_DIMS_BATCH_TIMEOUT", "120"))
    except ValueError:
        tmo = 120.0

    dims_map, err = epd.resolve_package_dims_with_subject_cache(
        nm_ids,
        rows_by_id,
        chunk_size=chunk,
        timeout_per_chunk=tmo,
    )
    if err:
        self._send_json({"ok": False, "error": err}, 400)
        return

    updates: list[tuple[int, dict]] = []
    details: list[dict] = []
    for nmid in nm_ids:
        d = dims_map.get(nmid)
        if not d:
            self._send_json(
                {"ok": False, "error": f"nm_id={nmid} 未在模型结果中（不应发生）"},
                400,
            )
            return
        fld = {
            "dim_length": d["dim_length"],
            "dim_width": d["dim_width"],
            "dim_height": d["dim_height"],
            "weight": d["weight"],
        }
        updates.append((nmid, fld))
        details.append(
            {
                "nm_id": nmid,
                "dim_length": d["dim_length"],
                "dim_width": d["dim_width"],
                "dim_height": d["dim_height"],
                "weight": d["weight"],
                "note": d.get("note"),
            }
        )
    
    ok, msg, n_up = wb_db.batch_update_collected_products_local(
        updates, auth_user_id=int(u["id"])
    )
    if not ok:
        self._send_json({"ok": False, "error": msg}, 400)
        return
    print(
        f"[wbweb][batch-estimate-dims] user_id={u.get('id')} updated={n_up} nm_ids={nm_ids}",
        flush=True,
    )
    self._send_json(
        {
            "ok": True,
            "message": f"已写入 {n_up} 条包装尺寸/重量（单事务）",
            "updated": n_up,
            "items": details[:50],
        }
    )


def handle_wb_all_products_sync(handler) -> None:
    """POST /api/wb/all-products/sync JSON { seller_sid, nm_id?, max_pages? }：后台拉取 cards/list 并入库；立即返回 run_id，进度见 GET sync-status。max_pages 可选，1～2000，限制本次最多翻页数（每页最多 100 条）；省略则与原先一致按单次上限拉取。列表顺序与 WB 默认一致（sort.ascending=false，从新到旧）。"""
    self = handler
    import wbweb.api_server as api
    if not self._ensure_login():
        return
    import wb_auth_db
    import wb_db
    
    p = self._read_json_body()
    if not isinstance(p, dict):
        self._bad_request("请求体须为 JSON 对象")
        return
    seller_sid = (p.get("seller_sid") or "").strip()
    if not seller_sid:
        self._bad_request("缺少 seller_sid")
        return
    nm_filter = p.get("nm_id")
    nm_id_val = None
    if nm_filter not in (None, ""):
        try:
            nm_id_val = int(str(nm_filter).strip())
            if nm_id_val < 1:
                raise ValueError()
        except (TypeError, ValueError):
            self._bad_request("nm_id 必须为正整数")
            return
    u = self._get_auth_user()
    uid = int(u["id"])
    if not wb_auth_db.user_has_shop_sid(uid, seller_sid):
        self._forbidden("该店铺未绑定到当前账号")
        return
    shop_id = wb_auth_db.get_shop_db_id_for_user_sid(uid, seller_sid)
    if shop_id is None:
        self._bad_request("无法定位店铺记录，请先重新绑定店铺")
        return
    token = wb_auth_db.get_wb_api_token_for_shop(uid, seller_sid)
    if not token:
        self._bad_request("该店铺未配置 API Token")
        return

    max_pages_val: int | None = None
    mp_raw = p.get("max_pages")
    if mp_raw is not None and mp_raw != "":
        try:
            max_pages_val = int(mp_raw)
        except (TypeError, ValueError):
            self._bad_request("max_pages 须为整数")
            return
        # 0 表示全部同步（不限制页数）
        if max_pages_val <= 0:
            max_pages_val = None
        elif max_pages_val > 2000:
            self._bad_request("max_pages 不能超过 2000")
            return

    if api._stock_sync_peek_active_run_id(uid, seller_sid) is not None:
        self._bad_request("请先等待「同步仓库库存」完成后再同步商品")
        return
    
    if api._price_sync_peek_active_run_id(uid, seller_sid) is not None:
        self._bad_request("请先等待「同步价格」完成后再同步商品")
        return
    
    existing = api._sync_peek_active_run_id(uid, seller_sid)
    if existing is not None:
        self._json_ok(
            **{
                "async": True,
                "run_id": int(existing),
                "already_running": True,
                "message": "该店铺已有同步正在进行，请查看下方进度",
            }
        )
        return
    
    run_id, run_err = wb_db.create_shop_product_sync_run(uid, int(shop_id), seller_sid, nm_id_val)
    if run_id is None:
        self._server_error("创建同步批次失败: " + (run_err or "未知错误"))
        return
    rid = int(run_id)
    api._sync_progress_init(rid, uid, int(shop_id), seller_sid)
    api._sync_register_shop_run(uid, seller_sid, rid)
    th = threading.Thread(
        target=api._run_wb_shop_products_sync_worker,
        args=(rid, uid, int(shop_id), seller_sid, token, nm_id_val, None, max_pages_val),
        daemon=True,
        name=f"wb_sync_{rid}",
    )
    th.start()
    self._json_ok(**{"async": True, "run_id": rid, "already_running": False, "message": "同步已在后台开始"})


def handle_wb_all_products_sync_search(handler) -> None:
    """POST /api/wb/all-products/sync-search JSON { seller_sid, q }：仅按 textSearch 拉取第 1 页 cards/list 并入库（不做全量对账删除）。"""
    self = handler
    import wbweb.api_server as api
    if not self._ensure_login():
        return
    import wb_auth_db
    import wb_db
    
    p = self._read_json_body()
    if not isinstance(p, dict):
        self._bad_request("请求体须为 JSON 对象")
        return
    seller_sid = (p.get("seller_sid") or "").strip()
    q = (p.get("q") or "").strip()
    if not seller_sid:
        self._bad_request("缺少 seller_sid")
        return
    if not q:
        self._bad_request("缺少 q")
        return
    if len(q) > 120:
        self._bad_request("q 太长")
        return
    
    u = self._get_auth_user()
    uid = int(u["id"])
    if not wb_auth_db.user_has_shop_sid(uid, seller_sid):
        self._forbidden("该店铺未绑定到当前账号")
        return
    shop_id = wb_auth_db.get_shop_db_id_for_user_sid(uid, seller_sid)
    if shop_id is None:
        self._bad_request("无法定位店铺记录，请先重新绑定店铺")
        return
    token = wb_auth_db.get_wb_api_token_for_shop(uid, seller_sid)
    if not token:
        self._bad_request("该店铺未配置 API Token")
        return
    
    if api._stock_sync_peek_active_run_id(uid, seller_sid) is not None:
        self._bad_request("请先等待「同步仓库库存」完成后再同步商品")
        return
    
    if api._price_sync_peek_active_run_id(uid, seller_sid) is not None:
        self._bad_request("请先等待「同步价格」完成后再同步商品")
        return
    
    existing = api._sync_peek_active_run_id(uid, seller_sid)
    if existing is not None:
        self._json_ok(
            **{
                "async": True,
                "run_id": int(existing),
                "already_running": True,
                "message": "该店铺已有同步正在进行，请查看下方进度",
            }
        )
        return
    
    # 复用同步 run：nm_id 为空；搜索同步仅拉 1 页并入库，不会触发对账删除
    run_id, run_err = wb_db.create_shop_product_sync_run(uid, int(shop_id), seller_sid, None)
    if run_id is None:
        self._server_error("创建同步批次失败: " + (run_err or "未知错误"))
        return
    rid = int(run_id)
    api._sync_progress_init(rid, uid, int(shop_id), seller_sid)
    api._sync_register_shop_run(uid, seller_sid, rid)
    api._sync_progress_upsert(rid, note=f"本地未找到，正在从 WB 搜索并同步：{q[:60]}")
    
    th = threading.Thread(
        target=api._run_wb_shop_products_sync_worker,
        args=(rid, uid, int(shop_id), seller_sid, token, None, q, 1),
        daemon=True,
        name=f"wb_sync_{rid}",
    )
    th.start()
    self._json_ok(
        **{
            "async": True,
            "run_id": rid,
            "already_running": False,
            "message": "搜索同步已在后台开始",
        }
    )


def handle_wb_all_products_sync_status(handler, parsed: urllib.parse.ParseResult) -> None:
    """GET /api/wb/all-products/sync-status?run_id= — 查询后台同步进度。"""
    self = handler
    import wbweb.api_server as api
    if not self._ensure_login():
        return
    qs = urllib.parse.parse_qs(parsed.query or "")
    raw = (qs.get("run_id") or [""])[0].strip()
    if not raw:
        self._bad_request("缺少 run_id")
        return
    try:
        run_id = int(raw)
    except ValueError:
        self._bad_request("run_id 无效")
        return
    u = self._get_auth_user()
    uid = int(u["id"])
    with api._SYNC_STATE_LOCK:
        raw_p = api._SYNC_PROGRESS.get(run_id)
        p = dict(raw_p) if raw_p else None
    if not p:
        self._json_err(404, "找不到该同步任务（可能服务器已重启）")
        return
    if int(p.get("user_id", -1)) != uid:
        self._forbidden("无权查看该任务")
        return
    phase = str(p.get("phase") or "unknown")
    running = phase == "running"
    self._json_ok(
        running=running,
        phase=phase,
        run_id=run_id,
        page=int(p.get("page") or 0),
        fetched_count=int(p.get("total_fetched") or 0),
        upsert_count=int(p.get("total_upsert") or 0),
        failed_count=int(p.get("total_failed") or 0),
        note=str(p.get("note") or ""),
        elapsed_sec=float(p.get("elapsed_sec") or 0),
        seller_sid=str(p.get("seller_sid") or ""),
        shop_id=int(p.get("shop_id") or 0),
    )


def handle_wb_all_products_stock_sync(handler) -> None:
    """POST /api/wb/all-products/stock-sync JSON { seller_sid } — 从本地卡片拉 chrt/sku，全店查 Marketplace 库存并写入 stock_warehouses_json。"""
    self = handler
    import wbweb.api_server as api
    if not self._ensure_login():
        return
    import wb_auth_db
    
    p = self._read_json_body()
    if not isinstance(p, dict):
        self._bad_request("请求体须为 JSON 对象")
        return
    seller_sid = (p.get("seller_sid") or "").strip()
    if not seller_sid:
        self._bad_request("缺少 seller_sid")
        return
    u = self._get_auth_user()
    uid = int(u["id"])
    if not wb_auth_db.user_has_shop_sid(uid, seller_sid):
        self._forbidden("该店铺未绑定到当前账号")
        return
    shop_id = wb_auth_db.get_shop_db_id_for_user_sid(uid, seller_sid)
    if shop_id is None:
        self._bad_request("无法定位店铺记录，请先重新绑定店铺")
        return
    token = wb_auth_db.get_wb_api_token_for_shop(uid, seller_sid)
    if not token:
        self._bad_request("该店铺未配置 API Token")
        return
    
    if api._sync_peek_active_run_id(uid, seller_sid) is not None:
        self._bad_request("请先等待「同步商品」完成后再同步仓库库存")
        return
    
    if api._price_sync_peek_active_run_id(uid, seller_sid) is not None:
        self._bad_request("请先等待「同步价格」完成后再同步仓库库存")
        return
    
    existing = api._stock_sync_peek_active_run_id(uid, seller_sid)
    if existing is not None:
        print(f"[wb_stock_sync] POST 返回 接续 run_id={existing} shop_id={shop_id}", flush=True)
        self._json_ok(
            **{
                "async": True,
                "run_id": int(existing),
                "already_running": True,
                "message": "该店铺仓库库存同步正在进行，请查看进度",
            }
        )
        return
    
    rid = api._alloc_stock_sync_run_id()
    api._stock_sync_progress_init(rid, uid, int(shop_id), seller_sid)
    api._stock_sync_register_shop_run(uid, seller_sid, rid)
    th = threading.Thread(
        target=api._run_wb_shop_stock_sync_worker,
        args=(rid, uid, int(shop_id), seller_sid, token),
        daemon=True,
        name=f"wb_stock_sync_{rid}",
    )
    th.start()
    print(f"[wb_stock_sync] POST 返回 已启动 run_id={rid} shop_id={shop_id}", flush=True)
    self._json_ok(
        **{
            "async": True,
            "run_id": rid,
            "already_running": False,
            "message": "仓库库存同步已在后台开始",
        }
    )


def handle_wb_all_products_price_sync(handler) -> None:
    """POST /api/wb/all-products/price-sync JSON { seller_sid, max_pages? } — 全店按 nm 拉「Цены и скидки」并写入 price_api_kopecks / price_synced_at。max_pages=0 表示全量；>0 表示仅同步本地库最新 max_pages 页（每页按 100 条估算）。"""
    self = handler
    import wbweb.api_server as api
    if not self._ensure_login():
        return
    import wb_auth_db
    
    p = self._read_json_body()
    if not isinstance(p, dict):
        self._bad_request("请求体须为 JSON 对象")
        return
    seller_sid = (p.get("seller_sid") or "").strip()
    if not seller_sid:
        self._bad_request("缺少 seller_sid")
        return
    u = self._get_auth_user()
    uid = int(u["id"])
    if not wb_auth_db.user_has_shop_sid(uid, seller_sid):
        self._forbidden("该店铺未绑定到当前账号")
        return
    shop_id = wb_auth_db.get_shop_db_id_for_user_sid(uid, seller_sid)
    if shop_id is None:
        self._bad_request("无法定位店铺记录，请先重新绑定店铺")
        return
    token = wb_auth_db.get_wb_api_token_for_shop(uid, seller_sid)
    if not token:
        self._bad_request("该店铺未配置 API Token")
        return

    max_pages_val: int | None = None
    mp_raw = p.get("max_pages")
    if mp_raw is not None and mp_raw != "":
        try:
            max_pages_val = int(mp_raw)
        except (TypeError, ValueError):
            self._bad_request("max_pages 须为整数")
            return
        if max_pages_val <= 0:
            max_pages_val = None
        elif max_pages_val > 2000:
            self._bad_request("max_pages 不能超过 2000")
            return
    
    if api._sync_peek_active_run_id(uid, seller_sid) is not None:
        self._bad_request("请先等待「同步商品」完成后再同步价格")
        return
    
    if api._stock_sync_peek_active_run_id(uid, seller_sid) is not None:
        self._bad_request("请先等待「同步仓库库存」完成后再同步价格")
        return
    
    existing = api._price_sync_peek_active_run_id(uid, seller_sid)
    if existing is not None:
        print(f"[wb_price_sync] POST 返回 接续 run_id={existing} shop_id={shop_id}", flush=True)
        self._json_ok(
            **{
                "async": True,
                "run_id": int(existing),
                "already_running": True,
                "message": "该店铺价格同步正在进行，请查看进度",
            }
        )
        return
    
    rid = api._alloc_price_sync_run_id()
    api._price_sync_progress_init(rid, uid, int(shop_id), seller_sid)
    api._price_sync_register_shop_run(uid, seller_sid, rid)
    th = threading.Thread(
        target=api._run_wb_shop_price_sync_worker,
        args=(rid, uid, int(shop_id), seller_sid, token, max_pages_val),
        daemon=True,
        name=f"wb_price_sync_{rid}",
    )
    th.start()
    print(f"[wb_price_sync] POST 返回 已启动 run_id={rid} shop_id={shop_id}", flush=True)
    self._json_ok(**{"async": True, "run_id": rid, "already_running": False, "message": "价格同步已在后台开始"})


def handle_wb_all_products_delete_post(handler) -> None:
    """POST /api/wb/all-products/delete JSON { seller_sid, nm_ids } — WB Content 移入回收站后删除本地 wb_shop_products 快照。"""
    self = handler
    if not self._ensure_login():
        return
    try:
        import wb_api
        import wb_auth_db
        import wb_db
    except ImportError as e:
        self._send_json({"ok": False, "error": str(e)}, 500)
        return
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
    nm_raw = p.get("nm_ids")
    if not isinstance(nm_raw, list):
        nm_raw = []
    nm_ids: list[int] = []
    for x in nm_raw:
        try:
            n = int(x)
        except (TypeError, ValueError):
            continue
        if n > 0:
            nm_ids.append(n)
    nm_ids = list(dict.fromkeys(nm_ids))
    if not nm_ids:
        self._send_json({"ok": False, "error": "请选择要删除的商品（nmID）"}, 400)
        return
    r = wb_api.delete_cards_trash(token, nm_ids)
    if not r.get("success"):
        errs = r.get("errors") if isinstance(r.get("errors"), list) else []
        detail = "; ".join(str(x) for x in errs[:5]) if errs else (r.get("error") if isinstance(r.get("error"), str) else "")
        msg = detail or "Wildberries 移入回收站失败"
        self._send_json(
            {
                "ok": False,
                "error": msg,
                "wb_deleted": int(r.get("deleted") or 0),
                "failed": int(r.get("failed") or 0),
                "errors": errs,
            },
            400,
        )
        return
    db_deleted, db_err = wb_db.delete_shop_products_by_nm_ids(uid, int(shop_id), nm_ids)
    if db_err:
        self._send_json(
            {
                "ok": False,
                "error": "WB 已移入回收站，但本地库删除失败：" + db_err,
                "wb_deleted": int(r.get("deleted") or len(nm_ids)),
                "db_deleted": int(db_deleted),
            },
            500,
        )
        return
    self._send_json(
        {
            "ok": True,
            "wb_deleted": int(r.get("deleted") or len(nm_ids)),
            "failed": int(r.get("failed") or 0),
            "db_deleted": int(db_deleted),
            "errors": r.get("errors") if isinstance(r.get("errors"), list) else [],
        }
    )


def handle_wb_all_products_stock_sync_status(handler, parsed: urllib.parse.ParseResult) -> None:
    """GET /api/wb/all-products/stock-sync-status?run_id= — 查询仓库库存同步进度。"""
    self = handler
    import wbweb.api_server as api
    if not self._ensure_login():
        return
    qs = urllib.parse.parse_qs(parsed.query or "")
    raw = (qs.get("run_id") or [""])[0].strip()
    if not raw:
        self._bad_request("缺少 run_id")
        return
    try:
        run_id = int(raw)
    except ValueError:
        self._bad_request("run_id 无效")
        return
    u = self._get_auth_user()
    uid = int(u["id"])
    with api._STOCK_SYNC_LOCK:
        raw_p = api._STOCK_SYNC_PROGRESS.get(run_id)
        p = dict(raw_p) if raw_p else None
    if not p:
        self._json_err(404, "找不到该任务（可能服务器已重启）")
        return
    if int(p.get("user_id", -1)) != uid:
        self._forbidden("无权查看该任务")
        return
    phase = str(p.get("phase") or "unknown")
    running = phase == "running"
    api._wb_stock_sync_log_poll(run_id, running, phase, p)
    self._json_ok(
        running=running,
        phase=phase,
        run_id=run_id,
        note=str(p.get("note") or ""),
        elapsed_sec=float(p.get("elapsed_sec") or 0),
        total_rows=int(p.get("total_rows") or 0),
        updated_rows=int(p.get("updated_rows") or 0),
        seller_sid=str(p.get("seller_sid") or ""),
        shop_id=int(p.get("shop_id") or 0),
    )


def handle_wb_all_products_price_sync_status(handler, parsed: urllib.parse.ParseResult) -> None:
    """GET /api/wb/all-products/price-sync-status?run_id= — 查询价格快照同步进度。"""
    self = handler
    import wbweb.api_server as api
    if not self._ensure_login():
        return
    qs = urllib.parse.parse_qs(parsed.query or "")
    raw = (qs.get("run_id") or [""])[0].strip()
    if not raw:
        self._bad_request("缺少 run_id")
        return
    try:
        run_id = int(raw)
    except ValueError:
        self._bad_request("run_id 无效")
        return
    u = self._get_auth_user()
    uid = int(u["id"])
    with api._PRICE_SYNC_LOCK:
        raw_p = api._PRICE_SYNC_PROGRESS.get(run_id)
        p = dict(raw_p) if raw_p else None
    if not p:
        self._json_err(404, "找不到该任务（可能服务器已重启）")
        return
    if int(p.get("user_id", -1)) != uid:
        self._forbidden("无权查看该任务")
        return
    phase = str(p.get("phase") or "unknown")
    running = phase == "running"
    api._wb_price_sync_log_poll(run_id, running, phase, p)
    self._json_ok(
        running=running,
        phase=phase,
        run_id=run_id,
        note=str(p.get("note") or ""),
        elapsed_sec=float(p.get("elapsed_sec") or 0),
        total_rows=int(p.get("total_rows") or 0),
        updated_rows=int(p.get("updated_rows") or 0),
        processed_rows=int(p.get("processed_rows") or 0),
        seller_sid=str(p.get("seller_sid") or ""),
        shop_id=int(p.get("shop_id") or 0),
    )


def handle_all_products_clone_to_collect(handler) -> None:
    """
    POST /api/wb/all-products/clone-to-collect
    body: { source_seller_sid: string, nm_ids: number[] }

    将 A 店商品快照（wb_shop_products）复制到当前用户的「我的采集」草稿（wb_collected_user_items.collect_stage=0）
    + 按需写入总表（wb_collected_products）。返回 {ok, cloned, skipped_exists, missing_in_shop, invalid}。
    完成后客户端可直接跳到「采集发布」页批量编辑并加入列队；发布目标店铺/仓库在加入列队时另外选择。
    """
    self = handler
    if not self._ensure_login():
        return
    import wb_auth_db
    import wb_db

    p = self._read_json_body()
    sid = (p.get("source_seller_sid") or "").strip()[:128] if isinstance(p, dict) else ""
    if not sid:
        self._bad_request("缺少 source_seller_sid")
        return
    raw_ids = p.get("nm_ids") if isinstance(p, dict) else None
    if not isinstance(raw_ids, list) or not raw_ids:
        self._bad_request("nm_ids 须为非空数组")
        return
    u = self._get_auth_user()
    if not u:
        self._unauthorized()
        return
    uid = int(u["id"])
    if not wb_auth_db.user_has_shop_sid(uid, sid):
        self._forbidden("源店铺不在当前用户店铺列表中")
        return

    ok, msg, stats = wb_db.clone_shop_products_to_collect_draft(uid, sid, raw_ids)
    if not ok:
        self._json_err(400, msg, **stats)
        return
    self._json_ok(message=msg, **stats)
