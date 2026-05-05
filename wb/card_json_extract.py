# -*- coding: utf-8 -*-
"""
从 Wildberries basket card.json 的 options / grouped_options 提取重量、体积（展示与发布用）。
"""
from __future__ import annotations

import re
from typing import Any, Iterator


def _iter_card_option_dicts(card: dict) -> Iterator[dict]:
    opts = card.get("options")
    if isinstance(opts, list):
        for o in opts:
            if isinstance(o, dict):
                yield o
    gr = card.get("grouped_options") or card.get("groupedOptions")
    if isinstance(gr, list):
        for g in gr:
            if not isinstance(g, dict):
                continue
            arr = g.get("options")
            if isinstance(arr, list):
                for o in arr:
                    if isinstance(o, dict):
                        yield o


def _opt_name_value(o: dict) -> tuple[str, str]:
    n = str(o.get("name") or "").strip()
    v = o.get("value")
    vs = str(v).strip() if v is not None else ""
    return n, vs


def _parse_weight_kg(text: str) -> float | None:
    """解析俄/英常见写法，返回千克（包装毛重字段与 WB weightBrutto 一致）。"""
    if not text or not str(text).strip():
        return None
    t = str(text).strip().replace(",", ".")
    # 300 г、300g、0.3 кг
    m = re.search(r"([\d.]+)\s*(г|g)(?:\b|рамм|рам|gram)", t, re.I)
    if m:
        g = float(m.group(1))
        if g > 0:
            return round(g / 1000.0, 6)
    m = re.search(r"([\d.]+)\s*(кг|kg|kilogram)", t, re.I)
    if m:
        kg = float(m.group(1))
        if kg > 0:
            return round(kg, 6)
    # 纯数字：大于 50 按克理解（如 300）
    if re.fullmatch(r"[\d.]+\s*", t):
        v = float(t)
        if v <= 0:
            return None
        if v >= 50:
            return round(v / 1000.0, 6)
        return round(v, 6)
    return None


def _parse_volume_cm3(text: str) -> int | None:
    """解析体积，统一为整数立方厘米（与库列 volume int 兼容）。"""
    if not text or not str(text).strip():
        return None
    t = str(text).strip().replace(",", ".")
    m = re.search(r"([\d.]+)\s*(см³|см\^3|cm3|cm³)", t, re.I)
    if m:
        v = float(m.group(1))
        if v > 0:
            return int(round(v))
    m = re.search(r"([\d.]+)\s*(л|l)(?:\b|итр)", t, re.I)
    if m:
        liters = float(m.group(1))
        if liters > 0:
            return int(round(liters * 1000))
    m = re.search(r"([\d.]+)\s*(м³|m3|m³)", t, re.I)
    if m:
        v = float(m.group(1))
        if v > 0:
            return int(round(v * 1_000_000))
    m = re.search(r"([\d.]+)\s*(мл|ml)\b", t, re.I)
    if m:
        v = float(m.group(1))
        if v > 0:
            return int(round(v))
    return None


def _name_is_weight(name: str) -> bool:
    n = name.casefold().strip()
    if not n:
        return False
    if "вес" in n:
        return True
    if n in ("weight", "mass", "净重", "毛重", "重量"):
        return True
    if name.strip().lower().startswith("weight"):
        return True
    return False


def _name_is_volume(name: str) -> bool:
    n = name.casefold().strip()
    if not n:
        return False
    if "объем" in n or "объём" in n:
        return True
    if "volume" in n or "体积" in name:
        return True
    return False


def extract_weight_volume_from_wildberries_card_json(card: Any) -> dict[str, Any]:
    """
    从 card.json 提取 weight_kg（float）、volume_cm3（int）。
    无则对应键为 None。
    """
    out: dict[str, Any] = {"weight_kg": None, "volume_cm3": None}
    if not isinstance(card, dict):
        return out
    w_done = False
    v_done = False
    for o in _iter_card_option_dicts(card):
        name, val = _opt_name_value(o)
        if not val:
            continue
        if not w_done and _name_is_weight(name):
            w = _parse_weight_kg(val)
            if w is not None and w >= 0.001:
                out["weight_kg"] = w
                w_done = True
        if not v_done and _name_is_volume(name):
            v = _parse_volume_cm3(val)
            if v is not None and v > 0:
                out["volume_cm3"] = v
                v_done = True
        if w_done and v_done:
            break
    return out
