# -*- coding: utf-8 -*-
"""
批量改价：每行先取锚点最终价（元）——有 publish_price_cny 则用其；否则用采集 price.product（戈比）按汇率换算（与编辑保存一致）。
再按百分比/固定加减调整，落库 publish_price_cny / publish_basic_cny / publish_discount_pct。
卖家折扣：请求里显式传了折扣（含 0）时用该值；字段留空不传则表示跳过，沿用该行原有折扣（字段或由划线/一口价反推）。
"""
from __future__ import annotations

import copy
import math
from typing import Any


def _cny_roundtrip_product_kopecks(cny: float, rate: float) -> tuple[float, int]:
    """与 wb_db._cny_roundtrip_product_kopecks 一致：人民币 → 卢布整数 → 戈比（供 user 表 price_* 列）。"""
    rub_int = max(1, int(round(float(cny) * float(rate))))
    cny_round = round(float(rub_int) / float(rate), 2)
    kopecks = int(rub_int * 100)
    return cny_round, kopecks


def _parse_publish_discount_pct_field(s: dict) -> int | None:
    raw = s.get("publish_discount_pct")
    if raw is None:
        return None
    if isinstance(raw, str) and not str(raw).strip():
        return None
    try:
        d = int(round(float(raw)))
    except (TypeError, ValueError):
        return None
    if 0 <= d <= 99:
        return d
    return None


def _discount_pct_from_publish_pair(s: dict) -> int | None:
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


def derive_discount_pct_for_size_row(s: dict) -> int:
    d = _parse_publish_discount_pct_field(s)
    if d is not None:
        return d
    pair = _discount_pct_from_publish_pair(s)
    if pair is not None:
        return pair
    return 0


def final_cny_from_strike_and_disc(strike_cny: float, discount_pct_int: int) -> float:
    """折前（划线）不变时：折后 = 折前 × (1 − 折扣%/100)，与 strike_cny_from_final_and_disc 互逆（同一套折扣语义）。"""
    try:
        sk = float(strike_cny)
        d = int(discount_pct_int)
    except (TypeError, ValueError):
        return float("nan")
    if not math.isfinite(sk) or sk <= 0:
        return float("nan")
    if d <= 0:
        return round(sk, 4)
    if d > 99:
        d = 99
    factor = 1.0 - d / 100.0
    if factor <= 0:
        return float("nan")
    return round(sk * factor, 4)


def strike_cny_from_final_and_disc(final_cny: float, discount_pct_int: int) -> float:
    try:
        fk = float(final_cny)
        d = int(discount_pct_int)
    except (TypeError, ValueError):
        return float("nan")
    if not math.isfinite(fk) or fk <= 0:
        return float("nan")
    if d <= 0:
        return round(fk, 4)
    if d > 99:
        d = 99
    factor = 1.0 - d / 100.0
    if factor <= 0:
        return round(fk, 4)
    return round(fk / factor, 4)


def _derive_old_final_cny_for_patch(s: dict) -> float | None:
    raw = s.get("publish_price_cny")
    if raw is None or (isinstance(raw, str) and not str(raw).strip()):
        return None
    try:
        c = float(str(raw).replace(",", "."))
    except (TypeError, ValueError):
        return None
    if math.isfinite(c) and c > 0:
        return c
    return None


def _batch_effective_rate(rate: float) -> float:
    r = float(rate)
    if not math.isfinite(r) or r <= 0:
        return 11.5
    return r


def _anchor_final_cny(s: dict, rate: float) -> float | None:
    """锚点最终价（元）：先有发布人民币则用其，否则戈比换算；无则为 None。"""
    r = _batch_effective_rate(rate)
    pub = _derive_old_final_cny_for_patch(s)
    if pub is not None and not math.isnan(pub) and pub > 0:
        return pub
    try:
        from .wb_sizes_json_publish_save import _final_cny_from_collect_product_kopecks
    except ImportError:
        from wb.wb_sizes_json_publish_save import _final_cny_from_collect_product_kopecks

    kb = _final_cny_from_collect_product_kopecks(s, r)
    if kb is not None and math.isfinite(kb) and kb > 0:
        return kb
    return None


def _effective_discount_pct_for_patch(s: dict, discount_override: int | None) -> int:
    """显式传折扣（含 0）时用该值；未传（None）则沿用该行当前折扣逻辑，不强行改为 0%。"""
    if discount_override is not None:
        return max(0, min(99, int(discount_override)))
    return derive_discount_pct_for_size_row(s)


def _apply_publish_trio(s: dict, new_cny: float, pct: int) -> None:
    s["publish_price_cny"] = round(float(new_cny), 2)
    s["publish_discount_pct"] = max(0, min(99, int(pct)))
    sk = strike_cny_from_final_and_disc(s["publish_price_cny"], s["publish_discount_pct"])
    s["publish_basic_cny"] = s["publish_price_cny"] if math.isnan(sk) else sk


def _anchor_basic_cny_for_row(s: dict, anchor_final: float) -> float | None:
    """折前锚点：优先尺码行 publish_basic_cny，否则用折后 + 当前折扣反推。"""
    raw_b = s.get("publish_basic_cny")
    if raw_b is not None and (not isinstance(raw_b, str) or str(raw_b).strip()):
        try:
            bc = float(str(raw_b).replace(",", "."))
        except (TypeError, ValueError):
            bc = float("nan")
        if math.isfinite(bc) and bc > 0:
            return bc
    old_disc = derive_discount_pct_for_size_row(s)
    sk = strike_cny_from_final_and_disc(float(anchor_final), old_disc)
    if math.isnan(sk) or sk <= 0:
        return None
    return sk


def patch_size_row_discount_adjust_final(
    s: dict,
    rate: float,
    discount_override: int,
) -> bool:
    """调整折后价：保持折前（划线）不变，仅按新折扣重算折后。"""
    if not isinstance(s, dict):
        return False
    try:
        d_new = int(discount_override)
    except (TypeError, ValueError):
        return False
    d_new = max(0, min(99, d_new))
    anchor = _anchor_final_cny(s, rate)
    if anchor is None or math.isnan(anchor) or anchor <= 0:
        return False
    basic = _anchor_basic_cny_for_row(s, anchor)
    if basic is None or math.isnan(basic) or basic <= 0:
        return False
    if basic + 1e-6 < float(anchor):
        return False
    nf = final_cny_from_strike_and_disc(basic, d_new)
    if math.isnan(nf) or nf <= 0:
        return False
    s["publish_basic_cny"] = round(float(basic), 4)
    s["publish_discount_pct"] = d_new
    s["publish_price_cny"] = round(float(nf), 2)
    return True


def patch_size_row_publish_price(
    s: dict,
    rate: float,
    mode: str,
    num_val: float,
    *,
    discount_override: int | None = None,
) -> bool:
    old_cny = _anchor_final_cny(s, rate)
    if old_cny is None or math.isnan(old_cny) or old_cny <= 0:
        return False
    if mode == "percent":
        new_cny = old_cny * (1 + num_val / 100.0)
    else:
        new_cny = old_cny + num_val
    if not math.isfinite(new_cny) or new_cny <= 0:
        return False
    new_cny = round(new_cny, 2)
    pct = _effective_discount_pct_for_patch(s, discount_override)
    _apply_publish_trio(s, new_cny, pct)
    return True


def patch_size_row_publish_price_combo(
    s: dict,
    rate: float,
    *,
    percent: float | None = None,
    fixed_add: float | None = None,
    discount_override: int | None = None,
    discount_price_mode: str = "adjust_strike",
) -> bool:
    mode = (discount_price_mode or "adjust_strike").strip().lower()
    if mode not in ("adjust_strike", "adjust_final"):
        mode = "adjust_strike"
    if (
        mode == "adjust_final"
        and discount_override is not None
        and (percent is not None or fixed_add is not None)
    ):
        return False
    if mode == "adjust_final" and discount_override is not None:
        return patch_size_row_discount_adjust_final(s, rate, int(discount_override))

    old_cny = _anchor_final_cny(s, rate)
    if old_cny is None or math.isnan(old_cny) or old_cny <= 0:
        return False
    if percent is None and fixed_add is None:
        if discount_override is None:
            return False
        new_cny = float(old_cny)
    else:
        new_cny = float(old_cny)
        if percent is not None:
            try:
                pv = float(percent)
            except (TypeError, ValueError):
                return False
            if not math.isfinite(pv):
                return False
            new_cny = new_cny * (1 + pv / 100.0)
        if fixed_add is not None:
            try:
                fv = float(fixed_add)
            except (TypeError, ValueError):
                return False
            if not math.isfinite(fv):
                return False
            new_cny = new_cny + fv
    if not math.isfinite(new_cny) or new_cny <= 0:
        return False
    new_cny = round(new_cny, 2)
    pct = _effective_discount_pct_for_patch(s, discount_override)
    _apply_publish_trio(s, new_cny, pct)
    return True


def first_price_from_sizes_json(sizes: list, *, rate: float | None = None) -> dict[str, int] | None:
    """首条含 publish_price_cny 的行 → user 表 price_product / price_basic（戈比），由人民币经汇率圆整。"""
    if rate is None:
        try:
            from .config import get_cny_rub_rate
        except ImportError:
            try:
                from config import get_cny_rub_rate
            except ImportError:
                from wb.config import get_cny_rub_rate
        rate = float(get_cny_rub_rate())
    if rate <= 0:
        rate = 11.5
    for s in sizes:
        if not isinstance(s, dict):
            continue
        raw = s.get("publish_price_cny")
        if raw is None or (isinstance(raw, str) and not str(raw).strip()):
            continue
        try:
            cny = float(str(raw).replace(",", "."))
        except (TypeError, ValueError):
            continue
        if not math.isfinite(cny) or cny <= 0:
            continue
        _, kp = _cny_roundtrip_product_kopecks(cny, rate)
        if kp <= 0:
            continue
        out: dict[str, int] = {"product": kp}
        raw_b = s.get("publish_basic_cny")
        if raw_b is not None and (not isinstance(raw_b, str) or str(raw_b).strip()):
            try:
                bc = float(str(raw_b).replace(",", "."))
            except (TypeError, ValueError):
                bc = float("nan")
            if math.isfinite(bc) and bc > 0:
                _, kb = _cny_roundtrip_product_kopecks(bc, rate)
                if kb > 0:
                    out["basic"] = kb
        return out
    return None


def apply_price_adjust_to_sizes_json(
    sizes_json: Any,
    rate: float,
    mode: str,
    num_val: float,
    *,
    discount_override: int | None = None,
) -> tuple[list | None, int, str]:
    if not isinstance(sizes_json, list):
        return None, 0, "sizes_json 无效"
    sizes = copy.deepcopy(sizes_json)
    patched = 0
    for s in sizes:
        if isinstance(s, dict) and patch_size_row_publish_price(
            s, rate, mode, num_val, discount_override=discount_override
        ):
            patched += 1
    if patched == 0:
        return (
            None,
            0,
            "无有效发布价锚点：尺码行须具备 publish_price_cny，或可换算的采集 price.product（戈比）",
        )
    return sizes, patched, ""


def apply_price_adjust_combo_to_sizes_json(
    sizes_json: Any,
    rate: float,
    *,
    percent: float | None = None,
    fixed_add: float | None = None,
    discount_override: int | None = None,
) -> tuple[list | None, int, str]:
    if not isinstance(sizes_json, list):
        return None, 0, "sizes_json 无效"
    if percent is None and fixed_add is None and discount_override is None:
        return None, 0, "缺少价格调整参数"
    sizes = copy.deepcopy(sizes_json)
    patched = 0
    for s in sizes:
        if isinstance(s, dict) and patch_size_row_publish_price_combo(
            s,
            rate,
            percent=percent,
            fixed_add=fixed_add,
            discount_override=discount_override,
        ):
            patched += 1
    if patched == 0:
        return (
            None,
            0,
            "无有效发布价锚点：尺码行须具备 publish_price_cny，或可换算的采集 price.product（戈比）",
        )
    return sizes, patched, ""


def patch_size_row_set_publish_final_cny(
    s: dict,
    final_cny: float,
    *,
    discount_override: int | None = None,
) -> bool:
    if not isinstance(s, dict):
        return False
    try:
        fk = float(final_cny)
    except (TypeError, ValueError):
        return False
    if not math.isfinite(fk) or fk <= 0:
        return False
    fk = round(fk, 2)
    pct = _effective_discount_pct_for_patch(s, discount_override)
    _apply_publish_trio(s, fk, pct)
    return True


def apply_publish_final_cny_to_sizes_json(
    sizes_json: Any,
    final_cny: float,
    *,
    discount_override: int | None = None,
) -> tuple[list | None, int, str]:
    """将每条尺码行的折后一口价（人民币）统一设为 final_cny，并按 discount_override 重算划线价（未传折扣则沿用各行原折扣）。"""
    if not isinstance(sizes_json, list):
        return None, 0, "sizes_json 无效"
    try:
        fc = float(final_cny)
    except (TypeError, ValueError):
        return None, 0, "publish_final_price_cny 无效"
    if not math.isfinite(fc) or fc <= 0:
        return None, 0, "publish_final_price_cny 须为大于 0 的有限数"
    fc = round(fc, 2)
    sizes = copy.deepcopy(sizes_json)
    patched = 0
    for s in sizes:
        if isinstance(s, dict) and patch_size_row_set_publish_final_cny(
            s, fc, discount_override=discount_override
        ):
            patched += 1
    if patched == 0:
        return None, 0, "sizes_json 中无有效尺码行"
    return sizes, patched, ""
