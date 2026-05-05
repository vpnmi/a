# -*- coding: utf-8 -*-
"""从 JSON 请求体解析与 collected-product/save 相同的可更新字段（不含 touch_vendor_code）。"""
from __future__ import annotations

import json
from typing import Any


def collect_product_delta_fields_from_request(p: dict) -> tuple[dict[str, Any], str | None]:
    """
    返回 (fields, error)。error 非空表示校验失败。
    """
    fields: dict[str, Any] = {}

    if "title" in p:
        t = p.get("title")
        if not isinstance(t, str):
            return {}, "标题格式错误"
        fields["title"] = t.strip()[:500]

    if "description" in p:
        d = p.get("description")
        fields["description"] = d if isinstance(d, str) else (d if d is None else str(d))

    if "brand" in p:
        b = p.get("brand")
        if isinstance(b, str):
            fields["brand"] = b.strip()[:200]
        elif b is not None:
            fields["brand"] = str(b)[:200]

    if "volume" in p:
        fields["volume"] = p.get("volume")
    if "weight" in p:
        fields["weight"] = p.get("weight")

    def _f_or_none(x):
        if x is None:
            return None
        if isinstance(x, str) and not str(x).strip():
            return None
        try:
            return float(x)
        except (TypeError, ValueError):
            return None

    for dk in ("dim_length", "dim_width", "dim_height"):
        if dk in p:
            fields[dk] = _f_or_none(p.get(dk))

    if "publish_seller_nm_id" in p:
        v = p.get("publish_seller_nm_id")
        if v is None or (isinstance(v, str) and not str(v).strip()):
            fields["publish_seller_nm_id"] = None
        else:
            try:
                fields["publish_seller_nm_id"] = int(v)
            except (TypeError, ValueError):
                return {}, "publish_seller_nm_id 须为整数"

    if "price_basic" in p:
        fields["price_basic"] = p.get("price_basic")
    if "price_product" in p:
        fields["price_product"] = p.get("price_product")

    if "pending_stock_amount" in p:
        v = p.get("pending_stock_amount")
        if v is None or (isinstance(v, str) and not str(v).strip()):
            fields["pending_stock_amount"] = None
        else:
            try:
                pi = int(v)
            except (TypeError, ValueError):
                return {}, "pending_stock_amount 须为整数或 null"
            if pi < 1:
                fields["pending_stock_amount"] = None
            else:
                fields["pending_stock_amount"] = pi

    if "claimed_warehouse_id" in p:
        v = p.get("claimed_warehouse_id")
        if v is None or (isinstance(v, str) and not str(v).strip()):
            fields["claimed_warehouse_id"] = None
        else:
            try:
                fields["claimed_warehouse_id"] = int(v)
            except (TypeError, ValueError):
                return {}, "claimed_warehouse_id 无效"

    if "claimed_warehouse_name" in p:
        wn = p.get("claimed_warehouse_name")
        if wn is None:
            fields["claimed_warehouse_name"] = None
        elif isinstance(wn, str):
            fields["claimed_warehouse_name"] = wn.strip()[:512] or None
        else:
            fields["claimed_warehouse_name"] = str(wn).strip()[:512] or None

    if "sizes_json" in p:
        v = p.get("sizes_json")
        if isinstance(v, str) and v.strip():
            try:
                v = json.loads(v)
            except json.JSONDecodeError:
                return {}, "sizes_json 不是合法 JSON"
        if v is not None and not isinstance(v, list):
            return {}, "sizes_json 须为数组"
        if isinstance(v, list):
            fields["sizes_json"] = v

    if "images_json" in p:
        v = p.get("images_json")
        if isinstance(v, str) and v.strip():
            try:
                v = json.loads(v)
            except json.JSONDecodeError:
                return {}, "images_json 不是合法 JSON"
        if v is not None and not isinstance(v, list):
            return {}, "images_json 须为数组"
        if isinstance(v, list):
            fields["images_json"] = v
            if v:
                fields["main_image"] = str(v[0])[:600]

    if "catalog_attrs_json" in p:
        v = p.get("catalog_attrs_json")
        if isinstance(v, str) and v.strip():
            try:
                v = json.loads(v)
            except json.JSONDecodeError:
                return {}, "catalog_attrs_json 不是合法 JSON"
        if v is not None:
            fields["catalog_attrs_json"] = v

    if "product_video_json" in p:
        v = p.get("product_video_json")
        if isinstance(v, str) and v.strip():
            try:
                v = json.loads(v)
            except json.JSONDecodeError:
                return {}, "product_video_json 不是合法 JSON"
        if v is not None:
            fields["product_video_json"] = v

    if "subject_id" in p:
        v = p.get("subject_id")
        if v is None or (isinstance(v, str) and not str(v).strip()):
            fields["subject_id"] = None
        else:
            try:
                fields["subject_id"] = int(v)
            except (TypeError, ValueError):
                return {}, "subject_id 无效"

    if "subject_parent_id" in p:
        v = p.get("subject_parent_id")
        if v is None or (isinstance(v, str) and not str(v).strip()):
            fields["subject_parent_id"] = None
        else:
            try:
                fields["subject_parent_id"] = int(v)
            except (TypeError, ValueError):
                return {}, "subject_parent_id 无效"

    if "entity" in p:
        e = p.get("entity")
        if e is None:
            fields["entity"] = None
        elif isinstance(e, str):
            fields["entity"] = e.strip()[:200]
        else:
            fields["entity"] = str(e)[:200]

    if "vendor_code" in p:
        vc = p.get("vendor_code")
        if vc is None or (isinstance(vc, str) and not str(vc).strip()):
            fields["vendor_code"] = None
        elif isinstance(vc, str):
            fields["vendor_code"] = vc.strip()[:256] or None
        else:
            fields["vendor_code"] = str(vc).strip()[:256] or None

    return fields, None
