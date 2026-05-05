# -*- coding: utf-8 -*-
"""
编辑保存时统一 sizes_json 发布价逻辑：
- 采集价 price.* 只读：若库中旧行有 price，始终以旧库为准写回，禁止请求体改写采集戈比。
- 基准：请求体带有效 publish_price_cny → 采用（二次及以后编辑在人民币上改）。
- 否则：库中该行已有有效 publish_price_cny → 沿用库中 publish 三联。
- 否则：仅此时用该行采集 price.product（戈比）换算人民币并写入 publish_*（首次生成发布价）。
"""
from __future__ import annotations

import copy
import math
from typing import Any


def _parse_positive_cny(v: Any) -> float | None:
    if v is None:
        return None
    if isinstance(v, str) and not str(v).strip():
        return None
    try:
        x = float(str(v).replace(",", "."))
    except (TypeError, ValueError):
        return None
    if not math.isfinite(x) or x <= 0 or x >= 1_000_000_000:
        return None
    return x


def _parse_disc_0_99(v: Any) -> int | None:
    if v is None:
        return None
    if isinstance(v, str) and not str(v).strip():
        return None
    try:
        d = int(round(float(v)))
    except (TypeError, ValueError):
        return None
    if 0 <= d <= 99:
        return d
    return None


def _discount_pct_from_publish_basic_final(s: dict) -> int | None:
    raw_b = s.get("publish_basic_cny")
    raw_f = s.get("publish_price_cny")
    if raw_b is None or raw_f is None:
        return None
    try:
        b = float(str(raw_b).replace(",", "."))
        f = float(str(raw_f).replace(",", "."))
    except (TypeError, ValueError):
        return None
    if b <= 0 or f <= 0 or f > b * 1.000001:
        return None
    return max(0, min(99, int(round((1.0 - f / b) * 100.0))))


def _discount_int_from_collect_kopecks(s: dict) -> int:
    pr = s.get("price") if isinstance(s.get("price"), dict) else {}
    pk = pr.get("product")
    bk = pr.get("basic")
    if pk is None or (isinstance(pk, str) and not str(pk).strip()):
        return 0
    try:
        pkn = int(float(pk))
    except (TypeError, ValueError):
        return 0
    if pkn <= 0:
        return 0
    final_rub = float(max(1, pkn // 100))
    if bk is None or (isinstance(bk, str) and not str(bk).strip()):
        return 0
    try:
        bkn = int(float(bk))
    except (TypeError, ValueError):
        return 0
    if bkn <= 0:
        return 0
    strike_rub = float(bkn // 100)
    if strike_rub <= 0:
        return 0
    pct = int(round((1.0 - final_rub / strike_rub) * 100.0))
    return max(0, min(99, pct))


def _final_cny_from_collect_product_kopecks(s: dict, rate: float) -> float | None:
    pr = s.get("price") if isinstance(s.get("price"), dict) else {}
    pk = pr.get("product")
    if pk is None or (isinstance(pk, str) and not str(pk).strip()):
        return None
    try:
        pkn = int(float(pk))
    except (TypeError, ValueError):
        return None
    if pkn <= 0:
        return None
    r = float(rate)
    if not math.isfinite(r) or r <= 0:
        return None
    rub = max(1, int(pkn // 100))
    cny = float(rub) / r
    if not math.isfinite(cny) or cny <= 0:
        return None
    return cny


def strike_cny_from_final_and_disc(final_cny: float, discount_pct_int: int) -> float:
    fk = float(final_cny)
    d = int(discount_pct_int)
    if not math.isfinite(fk) or fk <= 0:
        return round(fk, 4)
    if d <= 0:
        return round(fk, 4)
    if d > 99:
        d = 99
    factor = 1.0 - d / 100.0
    if factor <= 0:
        return round(fk, 4)
    return round(fk / factor, 4)


def _resolve_discount_for_save(inc: dict, old_row: dict | None, final_cny: float) -> int:
    d = _parse_disc_0_99(inc.get("publish_discount_pct"))
    if d is not None:
        return d
    pair = _discount_pct_from_publish_basic_final(inc)
    if pair is not None:
        return pair
    if old_row:
        d2 = _parse_disc_0_99(old_row.get("publish_discount_pct"))
        if d2 is not None:
            return d2
        pair2 = _discount_pct_from_publish_basic_final(old_row)
        if pair2 is not None:
            return pair2
    return 0


def _apply_publish_trio(merged: dict, final_cny: float, disc: int) -> None:
    merged["publish_price_cny"] = round(float(final_cny), 2)
    merged["publish_discount_pct"] = max(0, min(99, int(disc)))
    merged["publish_basic_cny"] = strike_cny_from_final_and_disc(
        merged["publish_price_cny"], merged["publish_discount_pct"]
    )


def _row_match_key(d: dict) -> tuple[str, str | int]:
    ch = d.get("chrt_id")
    if ch is not None and str(ch).strip() != "":
        try:
            return ("c", int(ch))
        except (TypeError, ValueError):
            pass
    ts = d.get("tech_size") or d.get("wbSize")
    return ("t", str(ts).strip() if ts is not None else "")


def normalize_sizes_json_for_collected_save(
    incoming: list[Any],
    old_sizes_json: Any,
    rate: float,
) -> tuple[list[Any] | None, str | None]:
    if not isinstance(incoming, list):
        return None, "sizes_json 须为数组"
    r = float(rate)
    if not math.isfinite(r) or r <= 0:
        r = 11.5

    old_list: list[Any] = []
    if isinstance(old_sizes_json, list):
        old_list = old_sizes_json
    old_by_key: dict[tuple[str, str | int], dict] = {}
    for ox in old_list:
        if isinstance(ox, dict):
            old_by_key[_row_match_key(ox)] = ox

    out: list[Any] = []
    for idx, inc in enumerate(incoming):
        if not isinstance(inc, dict):
            out.append(inc)
            continue
        merged = copy.deepcopy(inc)
        key = _row_match_key(merged)
        old_row = old_by_key.get(key)
        if old_row is None and idx < len(old_list) and isinstance(old_list[idx], dict):
            old_row = old_list[idx]

        if old_row and isinstance(old_row.get("price"), dict) and old_row["price"]:
            merged["price"] = copy.deepcopy(old_row["price"])
        elif isinstance(inc.get("price"), dict):
            merged["price"] = copy.deepcopy(inc["price"])

        inc_pub = _parse_positive_cny(merged.get("publish_price_cny"))
        old_pub = _parse_positive_cny(old_row.get("publish_price_cny")) if old_row else None

        if inc_pub is not None:
            disc = _resolve_discount_for_save(merged, old_row, inc_pub)
            _apply_publish_trio(merged, inc_pub, disc)
        elif old_pub is not None:
            merged["publish_price_cny"] = old_row["publish_price_cny"]
            if old_row.get("publish_basic_cny") is not None:
                merged["publish_basic_cny"] = old_row["publish_basic_cny"]
            if old_row.get("publish_discount_pct") is not None:
                merged["publish_discount_pct"] = old_row["publish_discount_pct"]
        else:
            base = _final_cny_from_collect_product_kopecks(merged, r)
            if base is None:
                return None, "存在尺码行尚未生成发布价，且缺少可换算的采集 price.product，请检查规格数据"
            disc = _discount_int_from_collect_kopecks(merged)
            _apply_publish_trio(merged, base, disc)

        out.append(merged)

    return out, None
