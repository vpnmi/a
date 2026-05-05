# -*- coding: utf-8 -*-
"""WB CDN 官方路由：按 vol 选 mediabasket 主机（cdn.wbbasket.ru/api/v3/upstreams）。"""

import json
import os
import threading
import time
import urllib.request

_UPSTREAMS_LOCK = threading.Lock()
_UPSTREAMS_CACHE: dict = {"t": 0.0, "ranges": None}  # list[tuple[vol_from, vol_to, host]]


def _upstreams_ttl_sec() -> float:
    try:
        return max(60.0, float(os.environ.get("WB_UPSTREAMS_TTL", "3600")))
    except ValueError:
        return 3600.0


def _parse_mediabasket_ranges_from_upstreams(data: dict) -> list[tuple[int, int, str]]:
    out: list[tuple[int, int, str]] = []
    if not isinstance(data, dict):
        return out
    for branch in ("recommend", "origin"):
        block = data.get(branch)
        if not isinstance(block, dict):
            continue
        mm = block.get("mediabasket_route_map")
        if not isinstance(mm, list):
            continue
        for entry in mm:
            if not isinstance(entry, dict) or str(entry.get("method") or "").lower() != "range":
                continue
            for h in entry.get("hosts") or []:
                if not isinstance(h, dict):
                    continue
                host = str(h.get("host") or "").strip()
                try:
                    vf = int(h["vol_range_from"])
                    vt = int(h["vol_range_to"])
                except (KeyError, TypeError, ValueError):
                    continue
                if host:
                    out.append((vf, vt, host))
        if out:
            break
    out.sort(key=lambda x: x[0])
    return out


def mediabasket_host_for_vol(vol: int, ranges: list[tuple[int, int, str]]) -> str | None:
    for vf, vt, host in ranges:
        if vf <= vol <= vt:
            return host
    return None


def get_mediabasket_ranges() -> list[tuple[int, int, str]] | None:
    """拉取并短时缓存 mediabasket_route_map；失败时返回上次缓存或 None。"""
    if os.environ.get("WB_SKIP_UPSTREAMS", "").strip().lower() in ("1", "true", "yes"):
        return None
    now = time.monotonic()
    with _UPSTREAMS_LOCK:
        cached = _UPSTREAMS_CACHE.get("ranges")
        t0 = float(_UPSTREAMS_CACHE.get("t") or 0.0)
        if cached is not None and (now - t0) < _upstreams_ttl_sec():
            return cached
    url = f"https://cdn.wbbasket.ru/api/v3/upstreams?t={int(now * 1000)}"
    headers = {
        "Accept": "application/json, text/plain, */*",
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 Chrome/120.0.0.0 Safari/537.36"
        ),
    }
    ranges: list[tuple[int, int, str]] | None = None
    try:
        t_net = time.monotonic()
        req = urllib.request.Request(url, headers=headers, method="GET")
        with urllib.request.urlopen(req, timeout=15) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
        net_ms = (time.monotonic() - t_net) * 1000
        data = json.loads(raw)
        ranges = _parse_mediabasket_ranges_from_upstreams(data)
        if ranges:
            with _UPSTREAMS_LOCK:
                _UPSTREAMS_CACHE["t"] = now
                _UPSTREAMS_CACHE["ranges"] = ranges
            print(
                f"[WB upstreams] mediabasket 路由表已更新: {len(ranges)} 段 vol→host, "
                f"HTTP 耗时 {net_ms:.0f}ms",
                flush=True,
            )
            return ranges
    except Exception:
        pass
    with _UPSTREAMS_LOCK:
        stale = _UPSTREAMS_CACHE.get("ranges")
        if stale:
            return stale
    return None
