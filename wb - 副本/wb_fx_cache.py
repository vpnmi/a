# -*- coding: utf-8 -*-
"""
卢布/人民币汇率：从公开 API 拉取「1 CNY = 多少 RUB」，与 config.get_cny_rub_rate 口径一致。
成功结果缓存约 24 小时（本地 JSON），失败时返回 None，由调用方回退到 wb_config / 默认值。
"""
from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request

_WB_DIR = os.path.dirname(os.path.abspath(__file__))
_FX_CACHE_PATH = os.path.join(_WB_DIR, "wb_fx_cny_rub_cache.json")
_CACHE_TTL_SEC = 86400
# 欧洲央行系公开接口，无需密钥；仅取 CNY→RUB
_FRANKFURTER_URL = "https://api.frankfurter.app/latest?from=CNY&to=RUB"


def fetch_cny_rub_rate_from_api(*, timeout: float = 12.0) -> float | None:
    """请求 API，返回 1 CNY 折合多少 RUB；失败返回 None。"""
    try:
        req = urllib.request.Request(
            _FRANKFURTER_URL,
            headers={"User-Agent": "WB-Desktop/1.0"},
            method="GET",
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
        data = json.loads(raw)
        rates = data.get("rates")
        if not isinstance(rates, dict):
            return None
        rub = rates.get("RUB")
        if rub is None:
            return None
        v = float(rub)
        if v <= 0 or v > 1_000_000:
            return None
        return v
    except (urllib.error.URLError, TimeoutError, OSError, ValueError, TypeError, json.JSONDecodeError):
        return None


def peek_fresh_cny_rub_rate_from_cache() -> float | None:
    """
    仅读本地 JSON，在 TTL 内返回 1 CNY=多少 RUB；过期或不存在则返回 None。
    不发起网络请求（供内嵌页汇率叠加「秒出」用）。
    """
    now = time.time()
    try:
        if not os.path.isfile(_FX_CACHE_PATH):
            return None
        with open(_FX_CACHE_PATH, "r", encoding="utf-8") as f:
            blob = json.load(f)
        if not isinstance(blob, dict):
            return None
        at = float(blob.get("fetched_at") or 0)
        v = blob.get("cny_rub_rate")
        if not at or (now - at) >= _CACHE_TTL_SEC or v is None:
            return None
        fv = float(v)
        return fv if fv > 0 else None
    except Exception:
        return None


def get_live_cny_rub_rate_cached() -> tuple[float | None, str]:
    """
    返回 (cny_rub_rate, 说明)。
    缓存有效则不再请求；无效或失败则尝试拉取并写缓存；仍失败返回 (None, reason)。
    """
    now = time.time()
    try:
        if os.path.isfile(_FX_CACHE_PATH):
            with open(_FX_CACHE_PATH, "r", encoding="utf-8") as f:
                blob = json.load(f)
            if isinstance(blob, dict):
                at = float(blob.get("fetched_at") or 0)
                v = blob.get("cny_rub_rate")
                if at and (now - at) < _CACHE_TTL_SEC and v is not None:
                    try:
                        fv = float(v)
                        if fv > 0:
                            return fv, "cache"
                    except (TypeError, ValueError):
                        pass
    except Exception:
        pass

    live = fetch_cny_rub_rate_from_api()
    if live is None:
        return None, "api_fail"
    try:
        tmp = _FX_CACHE_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(
                {"cny_rub_rate": live, "fetched_at": now, "source": "frankfurter.app"},
                f,
                ensure_ascii=False,
                indent=2,
            )
        os.replace(tmp, _FX_CACHE_PATH)
    except Exception:
        pass
    return live, "api"
