# -*- coding: utf-8 -*-
"""商详 card.json 入库：后台线程用纯 HTTP 构造 product_dict、解析主图、写库。"""

import json
import os
import sys
import time

_WB_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _WB_ROOT not in sys.path:
    sys.path.insert(0, _WB_ROOT)

from .card_fetch import card_json_fetch_once, resolve_product_image_urls
from .card_map import extract_nm_ids_from_card_json, product_dict_from_card
from .variant_filter import filter_nm_ids_by_primary_root


def detail_card_worker_result(
    nm_id: str,
    all_skus_first_json_discover: bool,
    *,
    detail_primary_root: object = None,
    source_platform: str = "wb",
    collect_entry_type: str | None = None,
    collect_entry_value: str | None = None,
    auth_user_id: int | None = None,
) -> dict:
    """
    后台线程：仅 HTTP 拉 basket card.json，构造与 v4 兼容的 product_dict、解析主图、写库。
    不再请求 __internal v4/detail。

    auth_user_id: 写入 wb_collected_user_items 的归属；有值则优先使用，否则回退 resolve_wb_sync_user_id()
    （避免多账号共用库时采集串到 wb_sync_user_id / 单用户启发式指定的账号）。
    """
    t0 = time.monotonic()
    timing: dict = {
        "card_json_ms": 0.0,
        "card_attempts": 0,
        "card_cached": False,
        "map_product_ms": 0.0,
        "resolve_images_ms": 0.0,
        "variant_extract_ms": 0.0,
        "save_db_ms": 0.0,
        "total_ms": 0.0,
    }
    try:
        card_data, _card_url, cst = card_json_fetch_once(nm_id)
        timing["card_json_ms"] = float(cst.get("elapsed_ms") or 0)
        timing["card_attempts"] = int(cst.get("attempts") or 0)
        timing["card_cached"] = bool(cst.get("cached"))
        if not card_data:
            timing["total_ms"] = (time.monotonic() - t0) * 1000
            return {
                "action": "no_products",
                "nm_id": nm_id,
                "snippet": f"card.json 拉取失败或为空 nm={nm_id}",
                "timing_ms": timing,
            }
        t_map0 = time.monotonic()
        p = product_dict_from_card(card_data, nm_id)
        timing["map_product_ms"] = (time.monotonic() - t_map0) * 1000
        if not p:
            timing["total_ms"] = (time.monotonic() - t0) * 1000
            return {
                "action": "parse_error",
                "nm_id": nm_id,
                "err": "card 与 nm 不匹配或无法映射为 product",
                "snippet": "",
                "timing_ms": timing,
            }
        primary_root = None
        if all_skus_first_json_discover:
            primary_root = p.get("root")
        pid = p.get("id") or nm_id
        sizes_list = p.get("sizes") or []
        from wb_db import _product_dict_has_collect_price
        if not _product_dict_has_collect_price(p):
            t_var0 = time.monotonic()
            discover_variant = None
            if all_skus_first_json_discover:
                variant_nms = extract_nm_ids_from_card_json(
                    card_data if isinstance(card_data, dict) else None,
                    nm_id,
                )
                variant_nms = filter_nm_ids_by_primary_root(
                    nm_id,
                    variant_nms,
                    detail_primary_root=detail_primary_root,
                )
                if len(variant_nms) > 1:
                    rest = [x for x in variant_nms if str(x) != str(nm_id)]
                    discover_variant = {"variant_nms": variant_nms, "rest": rest}
            timing["variant_extract_ms"] = (time.monotonic() - t_var0) * 1000
            timing["resolve_images_ms"] = 0.0
            timing["save_db_ms"] = 0.0
            timing["total_ms"] = (time.monotonic() - t0) * 1000
            return {
                "action": "skip_no_price",
                "nm_id": nm_id,
                "pid": pid,
                "title": (p.get("name") or "")[:300],
                "primary_root": primary_root,
                "discover_variant": discover_variant,
                "timing_ms": timing,
            }
        pics = p.get("pics") or 0
        t_img0 = time.monotonic()
        all_images = resolve_product_image_urls(pid, pics)
        timing["resolve_images_ms"] = (time.monotonic() - t_img0) * 1000
        main_image = all_images[0] if all_images else ""
        price_info = (sizes_list[0].get("price") if sizes_list else {}) or {}
        if not isinstance(price_info, dict):
            price_info = {}
        basic = price_info.get("basic")
        product_price = price_info.get("product")
        specs = []
        for s in sizes_list:
            name = (s.get("name") or s.get("origName") or "").strip()
            if name:
                specs.append(name)
            qty = s.get("totalQuantity")
            if qty is not None:
                specs.append(f"库存:{qty}")
            sp = (s.get("price") or {}).get("product")
            if sp is not None:
                specs.append(f"价:{sp}")
        if not specs:
            specs = [str(s) for s in sizes_list[:5]]
        raw_str = json.dumps(card_data, ensure_ascii=False)
        log_lines = {
            "title": p.get("name") or "",
            "main_image": main_image,
            "all_images": all_images,
            "basic": basic,
            "product_price": product_price,
            "subjectId": p.get("subjectId"),
            "subjectParentId": p.get("subjectParentId"),
            "entity": p.get("entity"),
            "specs": specs,
            "brand": p.get("brand"),
            "brandId": p.get("brandId"),
            "volume": p.get("volume"),
            "weight": p.get("weight"),
            "raw_len": len(raw_str),
        }
        db_err = None
        skipped_incomplete = False
        t_db0 = time.monotonic()
        try:
            from wb_db import save_product

            _auid = auth_user_id
            if _auid is None:
                try:
                    from wb_auth_db import resolve_wb_sync_user_id

                    _auid = resolve_wb_sync_user_id()
                except Exception:
                    pass
            _save_res = save_product(
                pid,
                p,
                all_images,
                sizes_list,
                raw_str,
                root_id=p.get("root"),
                card_dict=card_data if isinstance(card_data, dict) else None,
                auth_user_id=_auid,
                source_platform=source_platform,
                collect_entry_type=collect_entry_type,
                collect_entry_value=collect_entry_value,
            )
            if _save_res == "skip_no_price":
                skipped_incomplete = True
        except Exception as e:
            db_err = str(e) or repr(e)
        timing["save_db_ms"] = (time.monotonic() - t_db0) * 1000

        t_var0 = time.monotonic()
        discover_variant = None
        if all_skus_first_json_discover:
            variant_nms = extract_nm_ids_from_card_json(
                card_data if isinstance(card_data, dict) else None,
                nm_id,
            )
            variant_nms = filter_nm_ids_by_primary_root(
                nm_id,
                variant_nms,
                detail_primary_root=detail_primary_root,
            )
            if len(variant_nms) > 1:
                rest = [x for x in variant_nms if str(x) != str(nm_id)]
                discover_variant = {"variant_nms": variant_nms, "rest": rest}
        timing["variant_extract_ms"] = (time.monotonic() - t_var0) * 1000
        timing["total_ms"] = (time.monotonic() - t0) * 1000

        return {
            "action": "saved",
            "nm_id": nm_id,
            "pid": pid,
            "p": p,
            "primary_root": primary_root,
            "all_images": all_images,
            "sizes_list": sizes_list,
            "log_lines": log_lines,
            "db_err": db_err,
            "skipped_incomplete": skipped_incomplete,
            "discover_variant": discover_variant,
            "timing_ms": timing,
        }
    except (TypeError, KeyError) as e:
        timing["total_ms"] = (time.monotonic() - t0) * 1000
        return {
            "action": "parse_error",
            "nm_id": nm_id,
            "err": str(e),
            "snippet": "",
            "timing_ms": timing,
        }
