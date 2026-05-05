# -*- coding: utf-8 -*-
"""card.json 拉取、CDN 候选 URL、主图/多图 URL 解析（无 Qt）。"""

import json
import os
import re
import time
import urllib.error
import urllib.request

from .card_json_memo import memo_get, memo_store
from .mediabasket_upstreams import get_mediabasket_ranges, mediabasket_host_for_vol


def nm_vol_part(nm_id: int | str) -> tuple[int, int, int] | None:
    try:
        n = int(nm_id)
    except (TypeError, ValueError):
        return None
    return n, n // 100_000, n // 1_000


def card_json_headers() -> dict:
    return {
        "Accept": "application/json, text/plain, */*",
        "Accept-Language": "ru-RU,ru;q=0.9,en;q=0.5",
        "Referer": "https://www.wildberries.ru/",
        "Origin": "https://www.wildberries.ru",
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
        ),
        "X-Requested-With": "XMLHttpRequest",
    }


def origin_from_card_request_url(card_url: str) -> str:
    m = re.match(r"(https?://[^/]+)", (card_url or "").strip())
    return m.group(1) if m else ""


def card_json_candidate_urls(nm_id: int | str) -> list[str]:
    """
    生成 card.json 候选 URL。
    1) 优先用 cdn.wbbasket.ru/api/v3/upstreams 的 mediabasket_route_map（按 vol 定主机）。
    2) 再按旧逻辑扫 basket 兜底（wbcontent / wbbasket）。
    """
    try:
        n = int(nm_id)
    except (TypeError, ValueError):
        return []
    vol = n // 100_000
    part = n // 1_000
    path = f"/vol{vol}/part{part}/{n}/info/ru/card.json"
    urls: list[str] = []
    seen: set[str] = set()

    def push(u: str):
        if u and u not in seen:
            seen.add(u)
            urls.append(u)

    ranges = get_mediabasket_ranges()
    if ranges:
        host = mediabasket_host_for_vol(vol, ranges)
        if host:
            h = host.rstrip("/")
            if not h.lower().startswith("http"):
                h = "https://" + h
            push(f"{h}{path}")
            m = re.search(r"basket-(\d+)\.", host, re.I)
            if m:
                bnum = int(m.group(1))
                push(f"https://basket-{bnum:02d}.wbcontent.net{path}")
                push(f"https://basket-{bnum:02d}.wbbasket.ru{path}")

    img_basket = min(18, (vol // 144) + 1)
    max_b = 48
    est_basket = min(max_b, max(1, (vol // 170) + 1))
    order: list[int] = []
    seen_b: set[int] = set()

    def add(b: int):
        b = int(b)
        if b < 1 or b > max_b or b in seen_b:
            return
        seen_b.add(b)
        order.append(b)

    for b in (
        est_basket,
        est_basket + 1,
        est_basket - 1,
        est_basket + 2,
        est_basket - 2,
        img_basket + 3,
        img_basket + 2,
        img_basket + 1,
        img_basket,
    ):
        add(b)
    for b in range(1, max_b + 1):
        add(b)
    for b in order:
        push(f"https://basket-{b:02d}.wbcontent.net{path}")
        push(f"https://basket-{b:02d}.wbbasket.ru{path}")
    return urls


def basket_probe_order(nm_id: int | str) -> list[int]:
    out: list[int] = []
    seen: set[int] = set()
    for u in card_json_candidate_urls(nm_id):
        m = re.search(r"basket-(\d+)\.(?:wbcontent\.net|wbbasket\.ru)", u, re.I)
        if m:
            b = int(m.group(1))
            if b not in seen and 1 <= b <= 48:
                seen.add(b)
                out.append(b)
    return out


def http_image_reachable(url: str, headers: dict) -> bool:
    try:
        req = urllib.request.Request(url, headers=headers, method="HEAD")
        with urllib.request.urlopen(req, timeout=3.0) as resp:
            code = int(getattr(resp, "status", resp.getcode()))
            return 200 <= code < 400
    except urllib.error.HTTPError as e:
        if int(e.code) == 404:
            return False
    except Exception:
        pass
    try:
        req = urllib.request.Request(url, headers=headers, method="GET")
        with urllib.request.urlopen(req, timeout=3.0) as resp:
            chunk = resp.read(8192)
        if len(chunk) >= 12 and chunk[:4] == b"RIFF" and chunk[8:12] == b"WEBP":
            return True
        if len(chunk) >= 2 and chunk[:2] == b"\xff\xd8":
            return True
        return False
    except urllib.error.HTTPError:
        return False
    except Exception:
        return False


def probe_basket_image_urls(nm_id: int | str, count: int) -> list[str]:
    parsed = nm_vol_part(nm_id)
    if not parsed:
        return []
    n, vol, part = parsed
    try:
        cnt = max(1, min(30, int(count)))
    except (TypeError, ValueError):
        cnt = 1
    headers = card_json_headers()
    for b in basket_probe_order(nm_id):
        u1 = (
            f"https://basket-{b:02d}.wbbasket.ru/vol{vol}/part{part}/"
            f"{n}/images/big/1.webp"
        )
        if http_image_reachable(u1, headers):
            return [
                f"https://basket-{b:02d}.wbbasket.ru/vol{vol}/part{part}/"
                f"{n}/images/big/{i}.webp"
                for i in range(1, cnt + 1)
            ]
    return []


def all_image_urls_legacy(nm_id: int | str, count: int) -> list[str]:
    """旧公式拼 basket（易错）；仅作 card 与探测均失败时的兜底。"""
    parsed = nm_vol_part(nm_id)
    if not parsed:
        return []
    n, vol, part = parsed
    basket = min(18, (vol // 144) + 1)
    try:
        cnt = max(1, min(30, int(count)))
    except (TypeError, ValueError):
        cnt = 1
    return [
        f"https://basket-{basket:02d}.wbbasket.ru/vol{vol}/part{part}/"
        f"{n}/images/big/{i}.webp"
        for i in range(1, cnt + 1)
    ]


def image_urls_from_card(
    card: dict,
    *,
    max_count: int,
    card_source_url: str = "",
) -> list[str]:
    """从 card.json 的 photos 等字段提取大图完整 URL。"""
    out: list[str] = []
    seen: set[str] = set()
    origin = origin_from_card_request_url(card_source_url)
    keys_priority = (
        "big",
        "hq",
        "c516x688",
        "c246x328",
        "square",
        "tm",
        "webp",
        "url",
    )
    lim = max_count if max_count > 0 else 60
    photos = card.get("photos") or card.get("Photos") or []
    for ph in photos:
        u = ""
        if isinstance(ph, str):
            u = ph.strip()
        elif isinstance(ph, dict):
            for k in keys_priority:
                v = ph.get(k)
                if isinstance(v, str) and v.strip():
                    u = v.strip()
                    break
        if not u:
            continue
        if u.startswith("//"):
            u = "https:" + u
        elif u.startswith("/vol") and origin:
            u = origin + u.split("?")[0]
        elif not u.startswith("http"):
            continue
        else:
            u = u.split("?")[0]
        low = u.lower()
        if "video" in low and not any(
            x in low for x in (".webp", ".jpg", ".jpeg", ".png", ".gif")
        ):
            continue
        if u not in seen:
            seen.add(u)
            out.append(u)
        if len(out) >= lim:
            break
    return out


def card_json_fetch_once(nm_id: int | str) -> tuple[dict | None, str, dict]:
    """
    拉取并短时缓存 card.json。
    返回 (dict, 实际请求 URL, stats)；stats 含 elapsed_ms、attempts、cached。
    """
    empty_stats = {"elapsed_ms": 0.0, "attempts": 0, "cached": False}
    try:
        n = int(nm_id)
    except (TypeError, ValueError):
        return None, "", empty_stats
    key = str(n)
    hit = memo_get(key)
    if hit is not None:
        return hit[0], hit[1], {**empty_stats, "cached": True}
    headers = card_json_headers()
    t0 = time.monotonic()
    attempts = 0
    for url in card_json_candidate_urls(nm_id):
        attempts += 1
        try:
            req = urllib.request.Request(url, headers=headers, method="GET")
            with urllib.request.urlopen(req, timeout=8.0) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
            if not raw or raw.lstrip().startswith("<!DOCTYPE"):
                continue
            data = json.loads(raw)
            if not isinstance(data, dict):
                continue
            nm_in = data.get("nm_id") or data.get("nmId")
            if nm_in is None and isinstance(data.get("data"), dict):
                inner = data["data"]
                nm_in = inner.get("nm_id") or inner.get("nmId")
            try:
                nm_in_i = int(nm_in) if nm_in is not None else None
            except (TypeError, ValueError):
                nm_in_i = None
            if nm_in_i is not None and nm_in_i != n:
                continue
            memo_store(key, data, url)
            return data, url, {
                "elapsed_ms": (time.monotonic() - t0) * 1000,
                "attempts": attempts,
                "cached": False,
            }
        except (urllib.error.URLError, TimeoutError, OSError, ValueError, json.JSONDecodeError):
            continue
    return None, "", {
        "elapsed_ms": (time.monotonic() - t0) * 1000,
        "attempts": attempts,
        "cached": False,
    }


def resolve_product_image_urls(nm_id: int | str, pics: int) -> list[str]:
    """
    主图/多图 URL：优先 card.json 的 photos（完整链接），否则按 basket 顺序探测 big/1.webp，
    最后才用旧 vol 公式（易错）。
    """
    try:
        pcount = int(pics)
    except (TypeError, ValueError):
        pcount = 0
    card_lim = pcount if pcount > 0 else 60
    card, src, _st = card_json_fetch_once(nm_id)
    if card:
        got = image_urls_from_card(card, max_count=card_lim, card_source_url=src)
        if got:
            if pcount > 0 and len(got) > pcount:
                got = got[:pcount]
            return got
    n_need = pcount if pcount > 0 else 1
    probed = probe_basket_image_urls(nm_id, n_need)
    if probed:
        return probed
    legacy = all_image_urls_legacy(nm_id, n_need)
    if legacy:
        print(
            f"[WB 主图] nm={nm_id} 未命中 card.json/探测，已用旧公式兜底（可能 basket 不准）",
            flush=True,
        )
    return legacy


def main_image_url(nm_id: int | str, index: int = 1) -> str:
    """第 index 张大图 URL（1 起算）；内部走 card / 探测 / 兜底。"""
    try:
        idx = max(1, int(index))
    except (TypeError, ValueError):
        idx = 1
    urls = resolve_product_image_urls(nm_id, idx)
    if not urls:
        return ""
    if idx <= len(urls):
        return urls[idx - 1]
    return urls[-1]


def v4_parallel_max_workers(n_tasks: int) -> int:
    """同款并行 HTTP 线程数：环境变量 WB_V4_PARALLEL，默认 6，上限 16。"""
    try:
        w = int(os.environ.get("WB_V4_PARALLEL", "6"))
    except ValueError:
        w = 6
    w = max(1, min(16, w))
    return max(1, min(w, max(1, int(n_tasks))))
