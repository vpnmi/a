# -*- coding: utf-8 -*-
"""
Wildberries v4/detail 的 HTTP 拉取。

纯 urllib 在国内线路等场景常遇到 498 + antibot HTML（需浏览器执行 JS）。
可选依赖 curl_cffi 使用 Chrome TLS 指纹；若仍被拦，请在浏览器通过校验后把 Cookie
写入环境变量 WB_COOKIE / WB_V4_COOKIE 或 wb_config.json 的 wb_cookie。
"""
from __future__ import annotations

import json
import re
import urllib.error
import urllib.request
from typing import Any, Callable, Optional, Tuple
from urllib.parse import parse_qs, parse_qsl, quote, unquote, unquote_plus, urlparse, urlencode, urlunparse

from config import get_wb_cookie_for_www


def _referer_header_ascii(page_url: str) -> str:
    """
    urllib / curl_cffi 发请求时会把头按 latin-1 编码；Referer 里若含俄文等会触发
    UnicodeEncodeError。将路径与 query 做 UTF-8 百分号编码，与浏览器行为一致。
    """
    u = (page_url or "").strip()
    if not u:
        return "https://www.wildberries.ru/"
    try:
        p = urlparse(u)
        if not p.scheme or not p.netloc:
            return "https://www.wildberries.ru/"
        path = quote(p.path or "/", safe="/%")
        qsl = parse_qsl(p.query, keep_blank_values=True, encoding="utf-8", errors="replace")
        query = urlencode(qsl, encoding="utf-8", errors="strict", quote_via=quote)
        return urlunparse((p.scheme.lower(), p.netloc, path, "", query, ""))
    except Exception:
        return "https://www.wildberries.ru/"


def build_v4_detail_url(nm_id: str | int) -> str:
    n = str(nm_id).strip()
    return (
        "https://www.wildberries.ru/__internal/u-card/cards/v4/detail"
        "?appType=1&curr=rub&dest=-1257786&spp=30&hide_vflags=4294967296"
        "&ab_testing=false&lang=ru&nm=" + n
    )


def build_v4_list_url(nm_ids: str | list[str] | list[int]) -> str:
    """多 nm 用分号拼接，与站点 __internal v4/list 一致。"""
    if isinstance(nm_ids, str):
        raw = nm_ids.strip()
    else:
        raw = ";".join(str(x).strip() for x in nm_ids if str(x).strip())
    return (
        "https://www.wildberries.ru/__internal/u-card/cards/v4/list"
        "?appType=1&curr=rub&dest=-1257786&spp=30&hide_vflags=4294967296"
        "&ab_testing=false&lang=ru&nm=" + raw
    )


def _default_v4_headers() -> dict[str, str]:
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
        "Sec-Fetch-Site": "same-origin",
        "Sec-Fetch-Mode": "cors",
        "Sec-Fetch-Dest": "empty",
    }


def _fetch_internal_wb_get(
    url: str,
    *,
    timeout: float = 15.0,
    referer: Optional[str] = None,
) -> Tuple[Optional[str], str]:
    """
    带 Cookie/UA 拉取 www.wildberries.ru __internal 类 URL。
    返回 (body, err_hint)。
    """
    headers = _default_v4_headers()
    if referer and referer.strip():
        headers["Referer"] = _referer_header_ascii(referer.strip())
    cookie = get_wb_cookie_for_www()
    if cookie:
        headers["Cookie"] = cookie

    try:
        from curl_cffi import requests as curl_requests  # type: ignore
    except ImportError:
        curl_requests = None  # type: ignore

    last_err = ""
    if curl_requests:
        for imp in ("chrome120", "chrome116", "chrome110"):
            try:
                r = curl_requests.get(
                    url,
                    headers=headers,
                    impersonate=imp,
                    timeout=timeout,
                    allow_redirects=True,
                )
                if 200 <= r.status_code < 300:
                    text = r.text or ""
                    return (text if text else None), ""
                last_err = f"curl_cffi http={r.status_code} impersonate={imp}"
            except Exception as e:
                last_err = f"curl_cffi impersonate={imp}: {e}"
                continue

    try:
        req = urllib.request.Request(url, headers=headers, method="GET")
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            code = getattr(resp, "status", None) or resp.getcode()
            raw = resp.read().decode("utf-8", errors="replace")
        if 200 <= int(code) < 300:
            return (raw if raw else None), (last_err or "")
        return None, f"urllib http={code}; {last_err}".strip("; ")
    except urllib.error.HTTPError as e:
        try:
            raw = e.read().decode("utf-8", errors="replace") if e.fp else ""
        except Exception:
            raw = ""
        hint = f"HTTPError {e.code}; {last_err}".strip("; ")
        if raw and (e.code == 498 or raw.lstrip().startswith("<!DOCTYPE")):
            return None, hint + " (antibot/498，可点「同步Cookie」或设 WB_COOKIE 或安装 curl_cffi)"
        return None, hint
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as e:
        return None, f"{e}; {last_err}".strip("; ")


def fetch_v4_detail_body(
    nm_id: str | int,
    *,
    timeout: float = 15.0,
) -> Tuple[Optional[str], str]:
    """
    拉取 v4/detail 响应正文。
    返回 (body, err_hint)。body 仅在 HTTP 2xx 且非空时返回；是否 JSON 由调用方判断。
    err_hint 为空表示拿到了正文（仍可能是 antibot HTML）。
    """
    return _fetch_internal_wb_get(build_v4_detail_url(nm_id), timeout=timeout)


def fetch_v4_detail_json(
    nm_id: str | int,
    *,
    timeout: float = 15.0,
) -> Tuple[Optional[dict[str, Any]], str]:
    """
    拉取并解析为 JSON。成功返回 (dict, "")；失败 (None, 原因)。
    """
    raw, err = fetch_v4_detail_body(nm_id, timeout=timeout)
    if raw is None:
        return None, err or "empty body"
    s = raw.strip()
    if s.startswith("<!DOCTYPE") or s.startswith("<html"):
        hint = err or ""
        if "antibot" not in hint.lower():
            hint = (hint + " antibot HTML").strip()
        return None, hint
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as e:
        return None, f"JSONDecodeError: {e}"
    if not isinstance(data, dict):
        return None, "root is not object"
    return data, ""


def fetch_v4_list_json(
    nm_ids: str | list[str] | list[int],
    *,
    timeout: float = 20.0,
) -> Tuple[Optional[dict[str, Any]], str]:
    """拉取 v4/list 并解析 JSON。成功 (dict, '')。"""
    url = build_v4_list_url(nm_ids)
    raw, err = _fetch_internal_wb_get(url, timeout=timeout)
    if raw is None:
        return None, err or "empty body"
    s = raw.strip()
    if s.startswith("<!DOCTYPE") or s.startswith("<html"):
        hint = err or ""
        if "antibot" not in hint.lower():
            hint = (hint + " antibot HTML").strip()
        return None, hint
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as e:
        return None, f"JSONDecodeError: {e}"
    if not isinstance(data, dict):
        return None, "root is not object"
    return data, ""


def v4_products_root(nm_id: str | int, *, timeout: float = 15.0) -> Optional[Any]:
    """兼容旧逻辑：返回 products[0].root；失败返回 None。"""
    data, err = fetch_v4_detail_json(nm_id, timeout=timeout)
    if not data:
        return None
    prods = data.get("products") or []
    if not prods:
        return None
    first = prods[0] if isinstance(prods[0], dict) else None
    if not first:
        return None
    return first.get("root")


def _is_path_catalog_url_path(path: str) -> bool:
    """
    无 search 关键词、靠路径浏览的类目 URL，例如：
    /catalog/ekspress-dostavka/produkty/bakaleya/med-dzhem-varene
    排除 search.aspx（关键词搜索走 search=）。
    """
    low = (path or "").split("?")[0].rstrip("/").lower()
    if not low.startswith("/catalog"):
        return False
    if "search.aspx" in low:
        return False
    segs = [x for x in low.split("/") if x]
    return len(segs) >= 2


# 路径里无实际含义、仅作导航的段名；从末尾向前选 slug 时跳过，避免 query 过宽
_GENERIC_CATALOG_SLUGS = frozenset(
    {"produkty", "tovary", "tovary-i-aksessuary", "goods", "catalog"}
)


def _path_slug_query_for_v18(path: str) -> str:
    """
    纯类目路径无 search= 时，v18 要求 query 非空（空字符串会 500：query 无效）。
    取路径中最后一层有意义的 slug，连字符换空格，作为与前台路径一致的检索提示。
    """
    raw = (path or "").split("?")[0].rstrip("/")
    segs = [x for x in raw.split("/") if x]
    if len(segs) < 2 or segs[0].lower() != "catalog":
        return ""
    body = segs[1:]
    picked = ""
    for seg in reversed(body):
        sl = seg.lower()
        if sl.endswith(".aspx"):
            continue
        if sl in _GENERIC_CATALOG_SLUGS:
            continue
        picked = seg
        break
    if not picked and body:
        picked = body[-1]
    if not picked:
        return ""
    q = picked.replace("-", " ").strip()
    return q if q else picked.strip()


def wb_url_collect_kind(page_url: str) -> str:
    """返回 search | path | 空（无效）。"""
    u = (page_url or "").strip()
    if not u:
        return ""
    try:
        p = urlparse(u)
    except Exception:
        return ""
    if "wildberries.ru" not in (p.netloc or "").lower():
        return ""
    qs = parse_qs(p.query, keep_blank_values=True)
    sv = qs.get("search")
    if sv and str(sv[0]).strip():
        return "search"
    if _is_path_catalog_url_path(p.path or ""):
        return "path"
    return ""


def parse_wb_collect_page_url(page_url: str) -> Tuple[bool, str]:
    """
    采集入队校验：允许
    - 带 search= 的搜索页；
    - 或 /catalog/…/… 类目路径（无 search）。
    """
    k = wb_url_collect_kind(page_url)
    if k == "search":
        kw, err = parse_wb_search_url_keyword(page_url)
        if not kw:
            return False, err or "搜索词无效"
        return True, ""
    if k == "path":
        return True, ""
    return False, "请使用带 search= 的搜索链接，或类目路径 https://www.wildberries.ru/catalog/…/…（非 search.aspx）"


def display_keyword_for_collect_url(page_url: str) -> str:
    """表格「搜索词」列：有关键词用关键词，否则用路径末段。"""
    kw, _ = parse_wb_search_url_keyword(page_url)
    if kw:
        return kw
    try:
        p = urlparse((page_url or "").strip())
        segs = [x for x in (p.path or "").split("/") if x]
        if not segs:
            return "类目"
        tail = "/".join(segs[-3:]) if len(segs) > 3 else "/".join(segs)
        return tail or "类目"
    except Exception:
        return "类目"


def parse_wb_search_url_keyword(page_url: str) -> Tuple[Optional[str], str]:
    """
    从 WB 前台搜索页 URL 解析 search= 关键词（解码后供 v18/search 使用）。
    成功 (keyword, "")；失败 (None, 原因)。
    """
    u = (page_url or "").strip()
    if not u:
        return None, "地址为空"
    try:
        p = urlparse(u)
    except Exception as e:
        return None, f"URL 无法解析: {e}"
    host = (p.netloc or "").lower()
    if "wildberries.ru" not in host:
        return None, "请使用 wildberries.ru 域名的链接"
    qs = parse_qs(p.query, keep_blank_values=True)
    raw_vals = qs.get("search")
    if not raw_vals or not str(raw_vals[0]).strip():
        return None, "未找到参数 search=：请使用搜索页链接，例如 …/search.aspx?search=关键词"
    kw = unquote(str(raw_vals[0]).strip()).replace("+", " ")
    if not kw:
        return None, "搜索关键词为空"
    return kw, ""


def _v18_merged_has_filter_params(merged: dict[str, str]) -> bool:
    """地址栏常见筛选：f 开头数字参数、fdlvr 等。"""
    if "fdlvr" in merged:
        return True
    return any(re.match(r"^f\d", k) is not None for k in merged)


# 与 build_v18 默认 spp 一致，用于根据 total 判断是否还有下一页
_V18_DEFAULT_SPP_INT = 30


def _v18_catalog_total(data: dict[str, Any]) -> Optional[int]:
    """v18 catalog 根字段 total（商品总数，可能少于 spp×页码）。"""
    t = data.get("total")
    if isinstance(t, int):
        return t
    if isinstance(t, str) and t.strip().isdigit():
        return int(t.strip())
    return None


def build_v18_catalog_search_url_from_page_url(page_url: str, catalog_page: int) -> str:
    """
    用浏览器里「筛选后的」search.aspx 完整 query 构造 v18/search（catalog）。
    - search= 会改为 API 的 query=；地址里其它条件（如 f…、fdlvr、sort、meta_charcs）原样并入。
    - 纯类目 /catalog/… 路径：无 search= 时用路径 slug 生成非空 query（v18 不接受空 query，会直接报错）。
    - 地址里的 page= 忽略，翻页仅用本函数的 catalog_page（与多页采集一致）。
    - 第 1 页：无 inheritFilters 时，若存在筛选参数则 inheritFilters=true，否则 false（与无筛选抓包一致）。
    - 第 2 页起：带 page=N，去掉 inheritFilters（与抓包 44.saz 一致）。
    """
    u = (page_url or "").strip()
    p = urlparse(u)
    raw_pairs = parse_qsl(p.query, keep_blank_values=True)
    user_keys = {k for k, _ in raw_pairs}
    merged: dict[str, str] = {}
    for k, v in raw_pairs:
        merged[k] = v
    if "search" in merged:
        merged["query"] = unquote_plus(merged.pop("search")).strip()
    qv = (merged.get("query") or "").strip()
    path_cat = _is_path_catalog_url_path(p.path or "")
    if not qv:
        if path_cat:
            hint = _path_slug_query_for_v18(p.path or "")
            if not hint:
                raise ValueError("类目路径过短，无法构造 v18 的 query")
            merged["query"] = hint
        else:
            raise ValueError("缺少 search=：无法构造 v18 的 query（或非类目路径 /catalog/…）")
    merged.pop("page", None)
    merged.pop("targeturl", None)
    defaults = {
        "ab_testid": "dis_cb",
        "appType": "1",
        "curr": "rub",
        "dest": "-1257786",
        "hide_vflags": "4294967296",
        "lang": "ru",
        "resultset": "catalog",
        "spp": "30",
        "suppressSpellcheck": "false",
        "sort": "popular",
    }
    for dk, dv in defaults.items():
        merged.setdefault(dk, dv)
    merged["resultset"] = "catalog"
    cp = max(1, int(catalog_page))
    if cp <= 1:
        merged.pop("page", None)
        if "inheritFilters" in user_keys:
            pass
        elif _v18_merged_has_filter_params(merged):
            merged["inheritFilters"] = "true"
        else:
            merged["inheritFilters"] = "false"
    else:
        merged["page"] = str(cp)
        merged.pop("inheritFilters", None)
    base = "https://www.wildberries.ru/__internal/u-search/exactmatch/ru/common/v18/search"
    enc = urlencode(sorted(merged.items()), encoding="utf-8", quote_via=quote)
    return base + "?" + enc


def build_v18_catalog_search_url(search_keyword: str, page: int) -> str:
    """
    仅关键词、无地址栏筛选时：合成最短 search.aspx URL 再走 build_v18_catalog_search_url_from_page_url。
    """
    kw = (search_keyword or "").strip()
    synthetic = "https://www.wildberries.ru/catalog/0/search.aspx?" + urlencode(
        [("search", kw)], encoding="utf-8", quote_via=quote
    )
    return build_v18_catalog_search_url_from_page_url(synthetic, page)


def _path_url_extra_query_pairs(page_url: str) -> dict[str, str]:
    """类目页 URL 上附带的 query（如 sort=）合并进 v18 模板时用。"""
    p = urlparse((page_url or "").strip())
    d = dict(parse_qsl(p.query, keep_blank_values=True))
    for k in ("page", "search", "targeturl"):
        d.pop(k, None)
    return d


def _v18_template_query_looks_valid(cand: str) -> bool:
    low = cand.lower()
    markers = (
        "resultset=",
        "query=",
        "preset=",
        "shard=",
        "ab_testid=",
        "apptype=",
        "filters=",
        "subject=",
        "targeturl=",
        "inheritfilters=",
    )
    return any(m in low for m in markers)


def _extract_v18_search_template_from_html(html: str) -> Optional[str]:
    """
    从已渲染页面 HTML/内嵌脚本中抓取 v18/search 的 query 片段（站点为类目生成的请求）。
    若遇反爬页或 SPA 未内嵌则返回 None。
    """
    if not html or len(html) < 400:
        return None
    norm = (
        html.replace("\\u0026", "&")
        .replace("&amp;", "&")
        .replace("\\/", "/")
        .replace("\\u003a", ":")
    )
    best: Optional[str] = None
    best_len = 0
    for pat in (
        r"https://www\.wildberries\.ru/__internal/u-search/exactmatch/ru/common/v18/search\?([^\"'\s<>\\]+)",
        r"https://wildberries\.ru/__internal/u-search/exactmatch/ru/common/v18/search\?([^\"'\s<>\\]+)",
        r"/__internal/u-search/exactmatch/ru/common/v18/search\?([^\"'\s<>\\]+)",
        r"https://u-search\.wb\.ru/exactmatch/ru/common/v18/search\?([^\"'\s<>\\]+)",
        r"https://search\.wb\.ru/exactmatch/ru/common/v18/search\?([^\"'\s<>\\]+)",
    ):
        for m in re.finditer(pat, norm, re.I):
            cand = m.group(1)
            for stop in ('"', "'", "\\", "<", "\n", " "):
                if stop in cand:
                    cand = cand.split(stop)[0]
            cand = cand.rstrip("\\")
            if len(cand) < 24:
                continue
            if not _v18_template_query_looks_valid(cand):
                continue
            if len(cand) > best_len:
                best, best_len = cand, len(cand)
    if best:
        return best
    nd = re.search(
        r'<script[^>]*id=["\']__NEXT_DATA__["\'][^>]*>(.+?)</script>',
        html,
        re.I | re.S,
    )
    if nd:
        chunk = (
            nd.group(1)
            .replace("\\/", "/")
            .replace("\\u0026", "&")
            .replace("\\u003a", ":")
        )
        for m in re.finditer(
            r"/exactmatch/ru/common/v18/search\?([^\"'\\s<>{}]+)",
            chunk,
            re.I,
        ):
            cand = m.group(1)
            if len(cand) < 24 or not _v18_template_query_looks_valid(cand):
                continue
            if len(cand) > best_len:
                best, best_len = cand, len(cand)
    return best


def _v18_url_from_extracted_template(
    template_qs: str,
    catalog_page: int,
    extra_merged: Optional[dict[str, str]] = None,
) -> str:
    merged = dict(parse_qsl(template_qs, keep_blank_values=True))
    if extra_merged:
        for k, v in extra_merged.items():
            merged[k] = v
    merged["resultset"] = merged.get("resultset") or "catalog"
    cp = max(1, int(catalog_page))
    if cp <= 1:
        merged.pop("page", None)
    else:
        merged["page"] = str(cp)
        merged.pop("inheritFilters", None)
    base = "https://www.wildberries.ru/__internal/u-search/exactmatch/ru/common/v18/search"
    return base + "?" + urlencode(sorted(merged.items()), encoding="utf-8", quote_via=quote)


def _fetch_v18_search_json_by_absolute_url(
    full_url: str,
    *,
    referer_url: str,
    timeout: float,
) -> Tuple[Optional[dict[str, Any]], str]:
    raw, err = _fetch_internal_wb_get(full_url, timeout=timeout, referer=referer_url)
    if raw is None:
        return None, err or "empty body"
    s = raw.strip()
    if s.startswith("<!DOCTYPE") or s.startswith("<html"):
        hint = err or ""
        if "antibot" not in hint.lower():
            hint = (hint + " antibot HTML").strip()
        return None, hint
    try:
        data = json.loads(s)
    except json.JSONDecodeError as e:
        return None, f"JSONDecodeError: {e}"
    if not isinstance(data, dict):
        return None, "root is not object"
    if data.get("error"):
        return None, str(data.get("error"))
    return data, ""


def nm_ids_from_v18_catalog_json(data: dict[str, Any]) -> list[int]:
    """从 v18 search catalog 响应中取商品 nmID（products[].id）。"""
    prods = data.get("products")
    if not isinstance(prods, list):
        return []
    out: list[int] = []
    for it in prods:
        if not isinstance(it, dict):
            continue
        try:
            out.append(int(it["id"]))
        except (KeyError, TypeError, ValueError):
            continue
    return out


def fetch_v18_catalog_search_json(
    page_url: str,
    page: int,
    *,
    referer_url: str,
    timeout: float = 20.0,
) -> Tuple[Optional[dict[str, Any]], str]:
    """拉取 v18 catalog 搜索页 JSON（page_url 为带筛选条件的 search.aspx 完整 URL）。"""
    try:
        url = build_v18_catalog_search_url_from_page_url(page_url, page)
    except ValueError as e:
        return None, str(e)
    return _fetch_v18_search_json_by_absolute_url(
        url, referer_url=referer_url, timeout=timeout
    )


def _collect_nm_ids_path_catalog(
    ref: str,
    max_pages: int,
    timeout_per_page: float,
    log: Optional[Callable[[str], None]] = None,
) -> Tuple[list[int], str]:
    def _L(msg: str) -> None:
        print(msg, flush=True)
        if log:
            try:
                log(msg)
            except Exception:
                pass

    merged: list[int] = []
    seen: set[int] = set()
    errs: list[str] = []
    extra = _path_url_extra_query_pairs(ref)
    prefetch_timeout = min(35.0, max(timeout_per_page + 8.0, 20.0))
    html_raw, _ = _fetch_internal_wb_get(ref, timeout=prefetch_timeout, referer=ref)
    tpl = _extract_v18_search_template_from_html(html_raw or "")
    if tpl:
        _L("[wb_v18_search] 类目路径：已从页面解析 v18 请求模板")
    else:
        _L(
            "[wb_v18_search] 类目路径：未解析到模板，使用路径 slug 构造 v18 query（与关键词搜索同源接口）"
        )
    for pg in range(1, max(1, int(max_pages)) + 1):
        _L(f"[wb_v18_search] 拉取 catalog 第 {pg} 页 …")
        try:
            if tpl:
                url = _v18_url_from_extracted_template(
                    tpl, pg, extra if extra else None
                )
            else:
                url = build_v18_catalog_search_url_from_page_url(ref, pg)
        except ValueError as e:
            errs.append(f"第{pg}页: {e}")
            _L(f"[wb_v18_search] 第 {pg} 页失败: {e}")
            continue
        data, err = _fetch_v18_search_json_by_absolute_url(
            url, referer_url=ref, timeout=timeout_per_page
        )
        if data is None:
            errs.append(f"第{pg}页: {err}")
            _L(f"[wb_v18_search] 第 {pg} 页失败: {err}")
            continue
        chunk = nm_ids_from_v18_catalog_json(data)
        if not chunk:
            tot = _v18_catalog_total(data)
            if tot is not None and tot > 0 and len(seen) >= tot:
                _L(
                    f"[wb_v18_search] 第 {pg} 页: 无新商品（接口 total={tot}，已全部收录）"
                )
                break
            if (
                tot is not None
                and tot > 0
                and pg > 1
                and (pg - 1) * _V18_DEFAULT_SPP_INT >= tot
            ):
                _L(
                    f"[wb_v18_search] 第 {pg} 页: 无更多商品（total={tot}，spp={_V18_DEFAULT_SPP_INT}）"
                )
                break
            errs.append(f"第{pg}页: 无 products 或 id")
            _L(f"[wb_v18_search] 第 {pg} 页: 无 products/id")
            continue
        _L(f"[wb_v18_search] 第 {pg} 页: 得到 {len(chunk)} 个 nmID")
        for x in chunk:
            if x not in seen:
                seen.add(x)
                merged.append(x)
        _L(f"[wb_v18_search] 第 {pg} 页后累计去重 nm: {len(merged)}")
        tot = _v18_catalog_total(data)
        if tot is not None and tot > 0 and len(seen) >= tot:
            _L(f"[wb_v18_search] 已收齐 total={tot} 条，不再请求后续页")
            break
    if not merged:
        return [], "；".join(errs) if errs else "未取到任何 nmID"
    tail = f"（{'; '.join(errs)}）" if errs else ""
    return merged, tail.strip()


def collect_search_nm_ids_pages(
    page_url: str,
    *,
    max_pages: int = 2,
    timeout_per_page: float = 20.0,
    log: Optional[Callable[[str], None]] = None,
) -> Tuple[list[int], str]:
    """
    按地址栏 URL 请求 v18/search（catalog）拉取多页，合并去重 nmID。
    - 搜索页：保留 query 中筛选条件（见 build_v18_catalog_search_url_from_page_url）。
    - 类目路径（无 search=）：先 GET 页面尝试从 HTML 提取站点生成的 v18 模板；失败则 query 为空回退。
    """
    def _L(msg: str) -> None:
        print(msg, flush=True)
        if log:
            try:
                log(msg)
            except Exception:
                pass

    ref = (page_url or "").strip() or "https://www.wildberries.ru/"
    kind = wb_url_collect_kind(ref)
    if not kind:
        return [], "不是有效的 wildberries.ru 搜索页或 /catalog/… 类目路径"
    if kind == "path":
        return _collect_nm_ids_path_catalog(ref, max_pages, timeout_per_page, log=log)
    kw, e0 = parse_wb_search_url_keyword(ref)
    if not kw:
        return [], e0 or "无法解析搜索词"
    merged: list[int] = []
    seen: set[int] = set()
    errs: list[str] = []
    for pg in range(1, max(1, int(max_pages)) + 1):
        _L(f"[wb_v18_search] 拉取 catalog 第 {pg} 页 …")
        data, err = fetch_v18_catalog_search_json(
            ref, pg, referer_url=ref, timeout=timeout_per_page
        )
        if data is None:
            errs.append(f"第{pg}页: {err}")
            _L(f"[wb_v18_search] 第 {pg} 页失败: {err}")
            continue
        chunk = nm_ids_from_v18_catalog_json(data)
        if not chunk:
            tot = _v18_catalog_total(data)
            if tot is not None and tot > 0 and len(seen) >= tot:
                _L(
                    f"[wb_v18_search] 第 {pg} 页: 无新商品（接口 total={tot}，已全部收录）"
                )
                break
            if (
                tot is not None
                and tot > 0
                and pg > 1
                and (pg - 1) * _V18_DEFAULT_SPP_INT >= tot
            ):
                _L(
                    f"[wb_v18_search] 第 {pg} 页: 无更多商品（total={tot}，spp={_V18_DEFAULT_SPP_INT}）"
                )
                break
            errs.append(f"第{pg}页: 无 products 或 id")
            _L(f"[wb_v18_search] 第 {pg} 页: 无 products/id")
            continue
        _L(f"[wb_v18_search] 第 {pg} 页: 得到 {len(chunk)} 个 nmID")
        for x in chunk:
            if x not in seen:
                seen.add(x)
                merged.append(x)
        _L(f"[wb_v18_search] 第 {pg} 页后累计去重 nm: {len(merged)}")
        tot = _v18_catalog_total(data)
        if tot is not None and tot > 0 and len(seen) >= tot:
            _L(f"[wb_v18_search] 已收齐 total={tot} 条，不再请求后续页")
            break
    if not merged:
        return [], "；".join(errs) if errs else "未取到任何 nmID"
    tail = f"（{'; '.join(errs)}）" if errs else ""
    return merged, tail.strip()


# 买家站卖家页 __internal/u-catalog/sellers/v4/catalog（与前台 /seller/<id> 同源）
_SELLER_CATALOG_SPP_DEFAULT = 30
_SELLER_CATALOG_MAX_PAGES_DEFAULT = 500


def parse_wb_seller_supplier_url(text_or_url: str) -> Tuple[Optional[int], str]:
    """
    从 https://www.wildberries.ru/seller/<supplierId> 解析卖家 supplier 数字 ID。
    成功返回 (supplier_id, referer_url)；失败 (None, "")。
    纯数字不解析为卖家（与 nmID 歧义），须带 /seller/ 路径。
    """
    s = (text_or_url or "").strip()
    if not s:
        return None, ""
    try:
        p = urlparse(s if "://" in s else "https://" + s)
    except Exception:
        return None, ""
    host = (p.netloc or "").lower()
    if host and "wildberries.ru" not in host:
        return None, ""
    path = p.path or ""
    m = re.search(r"/seller/(\d+)", path, re.I)
    if not m:
        return None, ""
    try:
        sid = int(m.group(1))
    except (TypeError, ValueError):
        return None, ""
    if sid <= 0:
        return None, ""
    scheme = (p.scheme or "https").lower()
    netloc = p.netloc or "www.wildberries.ru"
    referer = f"{scheme}://{netloc}/seller/{sid}"
    return sid, referer


def build_wb_seller_catalog_internal_url(supplier_id: int, catalog_page: int) -> str:
    q = {
        "ab_testing": "false",
        "appType": "1",
        "curr": "rub",
        "dest": "-1257786",
        "hide_vflags": "4294967296",
        "lang": "ru",
        "page": str(max(1, int(catalog_page))),
        "sort": "popular",
        "spp": str(_SELLER_CATALOG_SPP_DEFAULT),
        "supplier": str(int(supplier_id)),
    }
    return (
        "https://www.wildberries.ru/__internal/u-catalog/sellers/v4/catalog?"
        + urlencode(sorted(q.items()), encoding="utf-8", quote_via=quote)
    )


def _seller_catalog_total(data: dict[str, Any]) -> Optional[int]:
    for k in ("total", "totalCount", "count"):
        t = data.get(k)
        if isinstance(t, int) and t >= 0:
            return t
        if isinstance(t, str) and t.strip().isdigit():
            return int(t.strip())
    nested = data.get("data")
    if isinstance(nested, dict):
        for k in ("total", "totalCount", "count"):
            t = nested.get(k)
            if isinstance(t, int) and t >= 0:
                return t
            if isinstance(t, str) and t.strip().isdigit():
                return int(t.strip())
    return None


def nm_ids_from_seller_catalog_json(data: dict[str, Any]) -> list[int]:
    """从卖家目录 JSON 中取 nmID（结构随站点变更，做多路径兜底）。"""
    out: list[int] = []

    def from_list(lst: Any) -> None:
        if not isinstance(lst, list):
            return
        for it in lst:
            if not isinstance(it, dict):
                continue
            for key in ("id", "nmId", "nmID", "nm_id"):
                if key not in it:
                    continue
                try:
                    out.append(int(it[key]))
                    break
                except (TypeError, ValueError):
                    continue

    from_list(data.get("products"))
    from_list(data.get("models"))
    from_list(data.get("items"))
    nested = data.get("data")
    if isinstance(nested, dict):
        from_list(nested.get("products"))
        from_list(nested.get("models"))
        from_list(nested.get("items"))
    return out


def collect_seller_catalog_nm_ids_all_pages(
    seller_page_url: str,
    *,
    timeout_per_page: float = 25.0,
    max_pages: int = _SELLER_CATALOG_MAX_PAGES_DEFAULT,
    log: Optional[Callable[[str], None]] = None,
) -> Tuple[list[int], str, int]:
    """
    拉取卖家公开店铺目录全部页，合并去重 nmID。
    返回 (nm_ids, note_tail, pages_fetched)。
    需有效 WB Cookie（与 v18 采集相同）。
    log：可选，每条进度同时写入采集日志（如 UI 回调）。
    """
    def _L(msg: str) -> None:
        print(msg, flush=True)
        if log:
            try:
                log(msg)
            except Exception:
                pass

    sid, referer = parse_wb_seller_supplier_url(seller_page_url)
    if sid is None or not referer:
        return [], "不是有效的 wildberries.ru 卖家链接（需含 /seller/数字）", 0
    merged: list[int] = []
    seen: set[int] = set()
    errs: list[str] = []
    spp = _SELLER_CATALOG_SPP_DEFAULT
    pages_fetched = 0
    for pg in range(1, max(1, int(max_pages)) + 1):
        api_url = build_wb_seller_catalog_internal_url(sid, pg)
        _L(f"[wb_seller_catalog] supplier={sid} 拉取目录第 {pg} 页 …")
        raw, err = _fetch_internal_wb_get(api_url, timeout=timeout_per_page, referer=referer)
        if raw is None:
            errs.append(f"第{pg}页: {err or 'empty'}")
            _L(f"[wb_seller_catalog] 第 {pg} 页失败: {err}")
            if pg == 1:
                return [], "；".join(errs), 0
            break
        s = raw.strip()
        if s.startswith("<!DOCTYPE") or s.startswith("<html"):
            msg = "第{}页: antibot HTML（请同步 Cookie 或 curl_cffi）".format(pg)
            errs.append(msg)
            _L(f"[wb_seller_catalog] {msg}")
            if pg == 1:
                return [], "；".join(errs), 0
            break
        try:
            data = json.loads(s)
        except json.JSONDecodeError as e:
            errs.append(f"第{pg}页: JSON {e}")
            if pg == 1:
                return [], "；".join(errs), 0
            break
        if not isinstance(data, dict):
            errs.append(f"第{pg}页: 根非对象")
            break
        chunk = nm_ids_from_seller_catalog_json(data)
        pages_fetched = pg
        if not chunk:
            tot = _seller_catalog_total(data)
            if tot is not None and tot > 0 and len(seen) >= tot:
                _L(f"[wb_seller_catalog] 第 {pg} 页: 无新 nm（total={tot} 已收齐）")
                break
            if tot is not None and tot > 0 and pg > 1 and (pg - 1) * spp >= tot:
                _L(f"[wb_seller_catalog] 第 {pg} 页: 无更多（total={tot} spp={spp}）")
                break
            if pg == 1:
                keys = list(data.keys())[:12]
                errs.append(f"第{pg}页: 无商品 id（响应 keys≈{keys}）")
            _L(f"[wb_seller_catalog] 第 {pg} 页: 无 products/id，结束翻页")
            break
        _L(f"[wb_seller_catalog] 第 {pg} 页: 得到 {len(chunk)} 个 nmID")
        for x in chunk:
            if x not in seen:
                seen.add(x)
                merged.append(x)
        _L(f"[wb_seller_catalog] 第 {pg} 页后累计去重 nm: {len(merged)}")
        tot = _seller_catalog_total(data)
        if tot is not None and tot > 0 and len(seen) >= tot:
            _L(f"[wb_seller_catalog] 已收齐 total={tot} 条，不再请求后续页")
            break
    if not merged:
        return [], "；".join(errs) if errs else "未取到任何 nmID", pages_fetched
    tail = "；".join(errs) if errs else ""
    return merged, tail, pages_fetched
