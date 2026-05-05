# -*- coding: utf-8 -*-
"""basket card.json → product_dict、价格补齐、同款 nm 解析（无 Qt）。"""

import copy
import json
import os
import re
import sys
import threading
import urllib.request

_WB_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _WB_ROOT not in sys.path:
    sys.path.insert(0, _WB_ROOT)

from config import get_wb_cookie_for_www

from .card_fetch import card_json_fetch_once


def card_layer_merged(card: dict) -> dict:
    """
    公开 card.json 常把类目/尺码等放在 `data` 里；合并为单层（顶层字段覆盖 data）。
    """
    out: dict = {}
    if not isinstance(card, dict):
        return out
    nest = card.get("data")
    if isinstance(nest, dict):
        out.update(nest)
    out.update(card)
    return out


def kv_from_card_json(card: dict) -> dict:
    """
    从 card.json 提取可直接落库的 WB 参数键值（同 UI 特征表语义）。
    """
    out = {}

    def clean(s):
        return re.sub(r"\s+", " ", str(s or "")).strip()

    def add(k, v):
        k = clean(k)
        v = clean(v)
        if not k or not v:
            return
        if len(k) > 400:
            return
        if len(v) > 30000:
            v = v[:30000]
        if k not in out:
            out[k] = v

    if not isinstance(card, dict):
        return out
    layer = card_layer_merged(card)
    nm = layer.get("nm_id") or layer.get("nmId") or layer.get("id")
    if nm:
        add("Артикул", nm)
    imt_name = layer.get("imt_name") or layer.get("imtName")
    if imt_name:
        add("Полное наименование товара", imt_name)
    for x in layer.get("options") or []:
        if isinstance(x, dict):
            add(x.get("name"), x.get("value"))
    for grp in layer.get("grouped_options") or layer.get("groupedOptions") or []:
        if not isinstance(grp, dict):
            continue
        for x in grp.get("options") or []:
            if isinstance(x, dict):
                add(x.get("name"), x.get("value"))
    if layer.get("contents"):
        add("Комплектация", layer.get("contents"))
    return out


def fetch_specs_kv_via_card_json_http(nm_id: int | str):
    """
    通过 card.json HTTP 拉取 WB 属性键值与 create_date/update_date。
    返回 (kv: dict, source_url: str, create_date_raw, update_date_raw)；失败返回四元组空值。
    与主图解析共用 card_json_fetch_once（带短时缓存）。
    """
    try:
        int(nm_id)
    except (TypeError, ValueError):
        return {}, "", None, None
    data, url, _st = card_json_fetch_once(nm_id)
    if not data:
        return {}, "", None, None
    kv = kv_from_card_json(data)
    c_raw = data.get("create_date") or data.get("createDate")
    u_raw = data.get("update_date") or data.get("updateDate")
    return kv, url, c_raw, u_raw


def extract_nm_ids_from_card_json(card, primary_nm: str) -> list[str]:
    """
    仅从 basket card.json 解析「同款」nmID：full_colors[].nm_id、colors（整型列表或含 nm 的字典）。
    不做 v4/DOM/HTML 兜底；card 缺失或仅一条时只保留当前 nm。
    """
    primary = str(primary_nm).strip()
    ordered: list[str] = []
    seen: set[str] = set()

    def add(mid, *, is_primary: bool = False):
        if mid is None:
            return
        if isinstance(mid, bool):
            return
        s = str(mid).strip()
        if not s.isdigit():
            return
        if not is_primary:
            try:
                n = int(s)
                if n < 100_000:
                    return
            except ValueError:
                return
        if s not in seen:
            seen.add(s)
            ordered.append(s)

    add(primary, is_primary=True)
    if not isinstance(card, dict):
        return ordered

    for fc in card.get("full_colors") or card.get("fullColors") or []:
        if isinstance(fc, dict):
            mid = (
                fc.get("nm_id")
                or fc.get("nmId")
                or fc.get("nmID")
                or fc.get("nm")
            )
            add(mid, is_primary=False)
    for c in card.get("colors") or []:
        if isinstance(c, dict):
            mid = (
                c.get("nmId")
                or c.get("nmID")
                or c.get("nm")
                or c.get("nm_id")
            )
            add(mid, is_primary=False)
        elif isinstance(c, (int, float)) and int(c) == c:
            add(int(c), is_primary=False)
        elif isinstance(c, str) and c.strip().isdigit():
            add(c.strip(), is_primary=False)

    if primary in ordered:
        ordered = [primary] + [x for x in ordered if x != primary]
    return ordered


def coerce_kopecks_int(val):
    """WB 常见为整数戈比；无法解析则 None。"""
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, float):
        if val != val or val == float("inf"):
            return None
        val = int(round(val))
    try:
        i = int(val)
    except (TypeError, ValueError):
        return None
    return i if i >= 0 else None


def price_dict_from_size_row(s: dict) -> dict:
    """从 card 单条尺码行解析 price.basic / price.product（戈比）。"""
    price = s.get("price")
    if isinstance(price, dict):
        b = coerce_kopecks_int(price.get("basic"))
        pr = coerce_kopecks_int(price.get("product"))
        if b is not None or pr is not None:
            return {"basic": b, "product": pr}
    if isinstance(price, (int, float)) and not isinstance(price, bool):
        pr = coerce_kopecks_int(price)
        if pr is not None:
            return {"basic": None, "product": pr}
    pr = (
        s.get("salePriceU")
        or s.get("productPriceU")
        or s.get("priceU")
        or s.get("sale_price_u")
        or s.get("product_price_u")
    )
    bas = s.get("basicPriceU") or s.get("basicPrice") or s.get("basic_price_u")
    b = coerce_kopecks_int(bas)
    pr_i = coerce_kopecks_int(pr)
    if b is not None or pr_i is not None:
        return {"basic": b, "product": pr_i}
    return {"basic": None, "product": None}


def selling_price_kopecks(sell: dict) -> tuple:
    """card.json selling 块的全局售价/原价（戈比）。"""
    if not isinstance(sell, dict):
        return None, None
    pr = (
        sell.get("salePriceU")
        or sell.get("productPriceU")
        or sell.get("priceU")
    )
    bas = sell.get("basicPriceU") or sell.get("basicPrice")
    if pr is None and bas is None:
        nested = sell.get("price")
        if isinstance(nested, dict):
            pr = nested.get("product")
            bas = nested.get("basic")
    if pr is None and not isinstance(sell.get("price"), dict):
        pr = sell.get("price")
    return coerce_kopecks_int(bas), coerce_kopecks_int(pr)


def apply_global_price_to_sizes(sizes_norm: list, bas, pr) -> None:
    """尺码行缺少价格时，用商品级价格填充（多尺码通常同价）。"""
    if not sizes_norm or (bas is None and pr is None):
        return
    for row in sizes_norm:
        if not isinstance(row, dict):
            continue
        pd = row.get("price")
        if not isinstance(pd, dict):
            pd = {}
            row["price"] = pd
        if pd.get("product") is None and pr is not None:
            pd["product"] = pr
        if pd.get("basic") is None and bas is not None:
            pd["basic"] = bas


def fetch_prices_card_wbru(nm_id: str) -> tuple:
    """
    card.json 匿名拉取时常无 selling 价格；尝试 card.wb.ru 公开 detail（仍无则需登录/别源）。
    返回 (basic_k, product_k) 戈比。
    """
    try:
        n = int(str(nm_id).strip())
    except (TypeError, ValueError):
        return None, None
    urls = (
        f"https://card.wb.ru/cards/v2/detail?appType=1&curr=rub&dest=-1257786&nm={n}",
        f"https://card.wb.ru/cards/detail?appType=1&curr=rub&dest=-1257786&nm={n}",
    )
    ua = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 WBCollect/1.0"
    for url in urls:
        try:
            req = urllib.request.Request(url, headers={"User-Agent": ua})
            with urllib.request.urlopen(req, timeout=12) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
            data = json.loads(raw)
        except Exception:
            continue
        products = None
        if isinstance(data, dict):
            nest = data.get("data")
            if isinstance(nest, dict):
                products = nest.get("products")
            if not isinstance(products, list):
                products = data.get("products")
        if not isinstance(products, list) or not products:
            continue

        def pick_pair(pobj: dict) -> tuple:
            if not isinstance(pobj, dict):
                return None, None
            pr = (
                pobj.get("salePriceU")
                or pobj.get("priceU")
                or pobj.get("salePrice")
            )
            bas = pobj.get("basicPriceU") or pobj.get("basicPrice")
            if pr is None and bas is None:
                szl = pobj.get("sizes")
                if isinstance(szl, list) and szl:
                    s0 = szl[0]
                    if isinstance(s0, dict):
                        pd0 = price_dict_from_size_row(s0)
                        pr = pd0.get("product")
                        if bas is None:
                            bas = pd0.get("basic")
            return coerce_kopecks_int(bas), coerce_kopecks_int(pr)

        chosen = None
        for p in products:
            if not isinstance(p, dict):
                continue
            pid = p.get("id") or p.get("nmId") or p.get("nmID")
            try:
                if pid is not None and int(pid) == n:
                    chosen = p
                    break
            except (TypeError, ValueError):
                pass
        if chosen is None and len(products) == 1:
            chosen = products[0]
        if isinstance(chosen, dict):
            bk, pk = pick_pair(chosen)
            if bk is not None or pk is not None:
                return bk, pk
    return None, None


def sizes_v4_shape_from_card(sizes_raw) -> list:
    """
    将 basket card.json 的 sizes 转为可入库结构。
    保留每条尺码在 JSON 中的**全部字段**（深拷贝），仅规范覆盖 price；
    不同类目字段名不同，不再压成固定的 name/origName 两列。
    """
    out: list = []
    if not isinstance(sizes_raw, list):
        return out
    for s in sizes_raw:
        if not isinstance(s, dict):
            continue
        try:
            row = copy.deepcopy(s)
        except Exception:
            row = dict(s)
        pd = price_dict_from_size_row(s)
        row["price"] = {
            "basic": pd.get("basic"),
            "product": pd.get("product"),
        }
        out.append(row)
    return out


def sizes_have_effective_price(sizes_norm) -> bool:
    """任一尺码行有 basic 或 product（戈比）即视为有价。"""
    if not isinstance(sizes_norm, list):
        return False
    for row in sizes_norm:
        if not isinstance(row, dict):
            continue
        pr = row.get("price")
        if not isinstance(pr, dict):
            continue
        if (
            coerce_kopecks_int(pr.get("product")) is not None
            or coerce_kopecks_int(pr.get("basic")) is not None
        ):
            return True
    return False


_v4_prefetch_lock = threading.Lock()
_v4_prefetch_product_by_nm: dict[str, dict] = {}


def index_v4_list_products_by_nm(data: dict) -> dict[str, dict]:
    """
    将 v4/list 根 JSON 的 products 按 nm（id / nmId）建索引；仅用于多 nm 同请求的响应拆分。
    """
    out: dict[str, dict] = {}
    if not isinstance(data, dict):
        return out
    prods = data.get("products")
    if not isinstance(prods, list):
        return out
    for p in prods:
        if not isinstance(p, dict):
            continue
        pid = p.get("id") or p.get("nmId") or p.get("nmID")
        if pid is None:
            continue
        try:
            key = str(int(pid))
        except (TypeError, ValueError):
            continue
        out[key] = p
    return out


def prefetch_v4_list_cache_for_nm_ids(
    nm_ids,
    *,
    timeout: float = 22.0,
    batch_size: int = 35,
    log=None,
) -> None:
    """
    按批请求 v4/list（nm 分号拼接），把响应里各段商品写入进程内缓存；
    随后 try_v4_list_fill_prices 命中缓存则不再单独请求。

    batch_size 过大可能触发 URL/网关限制，默认 35。
    log：可选 callable(str)，同步写入采集 UI（与 print 一致）；整店大批量时便于看到「未卡死」。
    已在本进程缓存中的 nm 会跳过请求，避免同款多轮并行时重复打 v4/list。
    """
    if os.environ.get("WB_SKIP_V4_PRICE", "").strip().lower() in (
        "1",
        "true",
        "yes",
    ):
        return
    try:
        bs = int(batch_size)
    except (TypeError, ValueError):
        bs = 35
    if bs < 1:
        bs = 1
    if bs > 80:
        bs = 80

    ordered: list[str] = []
    seen: set[str] = set()
    for x in nm_ids or []:
        s = str(x).strip()
        if not s.isdigit():
            continue
        if s not in seen:
            seen.add(s)
            ordered.append(s)
    if not ordered:
        return

    from wb_v4_http import fetch_v4_list_json

    def _emit(msg: str) -> None:
        print(msg, flush=True)
        if log is not None:
            try:
                log(msg)
            except Exception:
                pass

    total_n = len(ordered)
    n_chunks = (total_n + bs - 1) // bs
    ck = (get_wb_cookie_for_www() or "").strip()
    _emit(
        f"[WB v4预取] 开始：共 {total_n} 个 nm，至多 {n_chunks} 批 v4/list（已缓存的 nm 会跳过）…"
    )
    for i in range(0, len(ordered), bs):
        chunk = ordered[i : i + bs]
        ci = i // bs + 1
        with _v4_prefetch_lock:
            need = [n for n in chunk if n not in _v4_prefetch_product_by_nm]
        if not need:
            continue
        if len(need) < len(chunk):
            _emit(
                f"[WB v4预取] 批次 {ci}/{n_chunks}：仅请求 {len(need)}/{len(chunk)} 个 nm（其余已缓存）"
            )
        data, err = fetch_v4_list_json(need, timeout=timeout)
        if not data:
            _emit(
                f"[WB v4预取] 批次 {ci}/{n_chunks} v4/list 失败: {err or '未知'} "
                f"（Cookie={'有' if ck else '无'}）"
            )
            continue
        by_nm = index_v4_list_products_by_nm(data)
        if not by_nm:
            prods = data.get("products")
            n = len(prods) if isinstance(prods, list) else 0
            _emit(
                f"[WB v4预取] 批次 {ci}/{n_chunks} 响应无可用 products（条数={n}）"
            )
            continue
        with _v4_prefetch_lock:
            for k, prod in by_nm.items():
                if isinstance(prod, dict):
                    _v4_prefetch_product_by_nm[k] = prod
        hit = sum(1 for nmid in need if nmid in by_nm)
        _emit(
            f"[WB v4预取] 批次 {ci}/{n_chunks} 写入缓存 {len(by_nm)} 条 "
            f"（本批请求 nm 命中 {hit}/{len(need)}）"
        )
    _emit("[WB v4预取] 完成，进入详情 card.json 拉取阶段…")


def v4_product_matching_nm(data: dict, n_expect: int) -> dict | None:
    """v4 list/detail 根对象中选取 id 与 nm 一致的商品。"""
    if not isinstance(data, dict):
        return None
    prods = data.get("products")
    if not isinstance(prods, list):
        return None
    chosen = None
    for p in prods:
        if not isinstance(p, dict):
            continue
        pid = p.get("id") or p.get("nmId") or p.get("nmID")
        try:
            if pid is not None and int(pid) == n_expect:
                chosen = p
                break
        except (TypeError, ValueError):
            continue
    if chosen is None and len(prods) == 1 and isinstance(prods[0], dict):
        chosen = prods[0]
    return chosen if isinstance(chosen, dict) else None


def sizes_norm_from_v4_product(v4_product: dict) -> list:
    """将 v4 API 商品的 sizes 转为与 card 映射一致的 sizes_norm。"""
    out: list = []
    sizes_raw = v4_product.get("sizes")
    if not isinstance(sizes_raw, list):
        return out
    for s in sizes_raw:
        if not isinstance(s, dict):
            continue
        try:
            row = copy.deepcopy(s)
        except Exception:
            row = dict(s)
        pd = price_dict_from_size_row(s)
        row["price"] = {
            "basic": pd.get("basic"),
            "product": pd.get("product"),
        }
        out.append(row)
    return out


def merge_v4_prices_into_sizes_norm(sizes_norm: list, v4_product: dict) -> bool:
    """按尺码名或索引把 v4 价格填入已有 sizes_norm（只填 None 字段）。返回是否写过至少一个字段。"""
    changed = False
    v4_sizes = v4_product.get("sizes")
    if not isinstance(sizes_norm, list) or not isinstance(v4_sizes, list):
        return False
    v4_map: dict[str, dict] = {}
    for vs in v4_sizes:
        if not isinstance(vs, dict):
            continue
        k = str(vs.get("origName") or vs.get("name") or "").strip().lower()
        if not k:
            continue
        pd = price_dict_from_size_row(vs)
        if pd.get("basic") is not None or pd.get("product") is not None:
            v4_map[k] = pd
    for row in sizes_norm:
        if not isinstance(row, dict):
            continue
        pr = row.get("price")
        if not isinstance(pr, dict):
            pr = {}
            row["price"] = pr
        k = str(row.get("origName") or row.get("name") or "").strip().lower()
        src = v4_map.get(k) if k else None
        if isinstance(src, dict):
            if pr.get("product") is None and src.get("product") is not None:
                pr["product"] = src["product"]
                changed = True
            if pr.get("basic") is None and src.get("basic") is not None:
                pr["basic"] = src["basic"]
                changed = True
    if len(sizes_norm) == len(v4_sizes):
        for i, row in enumerate(sizes_norm):
            if not isinstance(row, dict):
                continue
            vs = v4_sizes[i]
            if not isinstance(vs, dict):
                continue
            pd = price_dict_from_size_row(vs)
            pr = row.get("price")
            if not isinstance(pr, dict):
                pr = {}
                row["price"] = pr
            if pr.get("product") is None and pd.get("product") is not None:
                pr["product"] = pd["product"]
                changed = True
            if pr.get("basic") is None and pd.get("basic") is not None:
                pr["basic"] = pd["basic"]
                changed = True
    return changed


def _wh_int_positive(v: object) -> int | None:
    if v is None or v is False:
        return None
    if isinstance(v, bool):
        return None
    try:
        n = int(v)
    except (TypeError, ValueError):
        return None
    return n if n > 0 else None


def _size_row_has_wh(row: dict) -> bool:
    if not isinstance(row, dict):
        return False
    if _wh_int_positive(row.get("wh")) is not None:
        return True
    stocks = row.get("stocks")
    if isinstance(stocks, list):
        for st in stocks:
            if isinstance(st, dict) and _wh_int_positive(st.get("wh")) is not None:
                return True
    return False


def merge_v4_wh_stocks_into_sizes_norm(sizes_norm: list, v4_product: dict) -> bool:
    """
    将 v4/list（或 detail）商品 sizes 行上的 wh、stocks 合入 sizes_norm。
    仅补本地缺失（与 merge_v4_prices_into_sizes_norm 对齐：先按尺码名，再按下标）。
    """
    changed = False
    v4_sizes = v4_product.get("sizes")
    if not isinstance(sizes_norm, list) or not isinstance(v4_sizes, list):
        return False
    v4_by_name: dict[str, dict] = {}
    for vs in v4_sizes:
        if not isinstance(vs, dict):
            continue
        k = str(vs.get("origName") or vs.get("name") or "").strip().lower()
        if k:
            v4_by_name[k] = vs
    for row in sizes_norm:
        if not isinstance(row, dict):
            continue
        if _size_row_has_wh(row):
            continue
        k = str(row.get("origName") or row.get("name") or "").strip().lower()
        vs = v4_by_name.get(k) if k else None
        if isinstance(vs, dict):
            w = _wh_int_positive(vs.get("wh"))
            if w is not None:
                row["wh"] = w
                changed = True
            elif isinstance(vs.get("stocks"), list) and vs["stocks"]:
                row["stocks"] = copy.deepcopy(vs["stocks"])
                changed = True
    if len(sizes_norm) == len(v4_sizes):
        for i, row in enumerate(sizes_norm):
            if not isinstance(row, dict) or _size_row_has_wh(row):
                continue
            vs = v4_sizes[i]
            if not isinstance(vs, dict):
                continue
            w = _wh_int_positive(vs.get("wh"))
            if w is not None:
                row["wh"] = w
                changed = True
            elif isinstance(vs.get("stocks"), list) and vs["stocks"]:
                row["stocks"] = copy.deepcopy(vs["stocks"])
                changed = True
    return changed


def sizes_norm_has_extractable_wh(sizes_norm: list) -> bool:
    """是否与选品市场解析规则一致：任一条尺码行可解析出 wh。"""
    try:
        from wb import wb_office_region_map as wom
    except ImportError:
        try:
            from wb.wb_office_region_map import collect_wh_ids_from_sizes_json
        except ImportError:
            return False
        return len(collect_wh_ids_from_sizes_json(sizes_norm or [])) > 0
    return len(wom.collect_wh_ids_from_sizes_json(sizes_norm or [])) > 0


def try_v4_list_merge_warehouse(nm_id: str, n_expect: int, sizes_norm: list) -> list:
    """
    card 已有价时也会跳过 v4/list 补价；此处单独为「缺 wh」请求 v4/list 并合并仓库字段。
    可用 WB_SKIP_V4_WAREHOUSE=1 关闭（与 WB_SKIP_V4_PRICE 独立）。
    """
    sn = list(sizes_norm) if isinstance(sizes_norm, list) else []
    if not sn or sizes_norm_has_extractable_wh(sn):
        return sn
    if os.environ.get("WB_SKIP_V4_WAREHOUSE", "").strip().lower() in (
        "1",
        "true",
        "yes",
    ):
        return sn
    from wb_v4_http import fetch_v4_list_json

    key = str(nm_id).strip()
    v4p = None
    with _v4_prefetch_lock:
        v4p = _v4_prefetch_product_by_nm.get(key)
    if isinstance(v4p, dict):
        merge_v4_wh_stocks_into_sizes_norm(sn, v4p)
        return sn
    ck = (get_wb_cookie_for_www() or "").strip()
    print(
        f"[WB v4补仓] nm={nm_id} 请求 v4/list 合并 wh…（Cookie={'有' if ck else '无'}）",
        flush=True,
    )
    data, err = fetch_v4_list_json([nm_id], timeout=22.0)
    if not data:
        print(f"[WB v4补仓] nm={nm_id} v4/list 失败: {err or '未知'}", flush=True)
        return sn
    v4p2 = v4_product_matching_nm(data, n_expect)
    if not isinstance(v4p2, dict):
        print(f"[WB v4补仓] nm={nm_id} 响应中无匹配商品", flush=True)
        return sn
    merge_v4_wh_stocks_into_sizes_norm(sn, v4p2)
    return sn


def try_v4_list_fill_prices(nm_id: str, n_expect: int, sizes_norm: list) -> list:
    """
    card / card.wb.ru 仍无售价时，请求 __internal v4/list 补尺码价。
    环境变量 WB_SKIP_V4_PRICE=1 可关闭。建议先「同步Cookie」或设 WB_COOKIE。
    可先调用 prefetch_v4_list_cache_for_nm_ids，同批 nm 只打一次 v4/list。
    """
    sn = list(sizes_norm) if isinstance(sizes_norm, list) else []
    if sizes_have_effective_price(sn):
        return sn
    if os.environ.get("WB_SKIP_V4_PRICE", "").strip().lower() in (
        "1",
        "true",
        "yes",
    ):
        print(f"[WB v4补价] nm={nm_id} 跳过：WB_SKIP_V4_PRICE=1", flush=True)
        return sn
    from wb_v4_http import fetch_v4_list_json

    key = str(nm_id).strip()
    with _v4_prefetch_lock:
        v4p_cached = _v4_prefetch_product_by_nm.pop(key, None)
    if isinstance(v4p_cached, dict):
        print(f"[WB v4补价] nm={nm_id} 使用预取缓存（跳过单次 v4/list）", flush=True)
        merge_v4_wh_stocks_into_sizes_norm(sn, v4p_cached)
        merged = merge_v4_prices_into_sizes_norm(sn, v4p_cached) if sn else False
        if sizes_have_effective_price(sn):
            print(
                f"[WB v4补价] nm={nm_id} 成功（合并进原尺码表 merged={merged}）",
                flush=True,
            )
            return sn
        new_sn = sizes_norm_from_v4_product(v4p_cached)
        if sizes_have_effective_price(new_sn):
            print(
                f"[WB v4补价] nm={nm_id} 成功（改用 v4 尺码表 {len(new_sn)} 条）",
                flush=True,
            )
            return new_sn
        print(f"[WB v4补价] nm={nm_id} 预取条目仍无有效价", flush=True)
        return sn

    ck = (get_wb_cookie_for_www() or "").strip()
    print(
        f"[WB v4补价] nm={nm_id} 仍无价，请求 v4/list…（Cookie={'有' if ck else '无'}，无 Cookie 易 498）",
        flush=True,
    )
    data, err = fetch_v4_list_json([nm_id], timeout=22.0)
    if not data:
        print(f"[WB v4补价] nm={nm_id} v4/list 失败: {err or '未知'}", flush=True)
        return sn
    v4p = v4_product_matching_nm(data, n_expect)
    if not v4p:
        prods = data.get("products")
        n = len(prods) if isinstance(prods, list) else 0
        print(
            f"[WB v4补价] nm={nm_id} JSON 中无匹配商品（products 条数={n}）",
            flush=True,
        )
        return sn
    merge_v4_wh_stocks_into_sizes_norm(sn, v4p)
    merged = merge_v4_prices_into_sizes_norm(sn, v4p) if sn else False
    if sizes_have_effective_price(sn):
        print(
            f"[WB v4补价] nm={nm_id} 成功（合并进原尺码表 merged={merged}）",
            flush=True,
        )
        return sn
    new_sn = sizes_norm_from_v4_product(v4p)
    if sizes_have_effective_price(new_sn):
        print(
            f"[WB v4补价] nm={nm_id} 成功（改用 v4 尺码表 {len(new_sn)} 条）",
            flush=True,
        )
        return new_sn
    print(f"[WB v4补价] nm={nm_id} v4 商品仍无有效价", flush=True)
    return sn


def product_dict_from_card(card: dict, nm_id: str):
    """
    用 basket card.json 构造 save_product 所需的 product_dict（原 v4 products[0] 形态）。
    root 使用 imt_id（与同款归组一致）；无 imt 时用 nm 占位。
    """
    if not isinstance(card, dict):
        return None
    try:
        n_expect = int(str(nm_id).strip())
    except (TypeError, ValueError):
        return None
    layer = card_layer_merged(card)
    nm_in = (
        layer.get("nm_id")
        or layer.get("nmId")
        or layer.get("nmID")
    )
    try:
        if nm_in is not None and int(nm_in) != n_expect:
            return None
    except (TypeError, ValueError):
        pass

    title = (
        layer.get("imt_name")
        or layer.get("imtName")
        or layer.get("title")
        or layer.get("name")
        or ""
    )
    title = str(title).strip()
    sid = (
        layer.get("subjectID")
        or layer.get("subjectId")
        or layer.get("subject_id")
        or layer.get("objectID")
        or layer.get("objectId")
    )
    spid = (
        layer.get("subjectParentID")
        or layer.get("subjectParentId")
        or layer.get("subject_parent_id")
        or layer.get("parentID")
        or layer.get("parentId")
    )
    try:
        subject_id = int(sid) if sid is not None and str(sid).strip() != "" else None
    except (TypeError, ValueError):
        subject_id = None
    try:
        subject_parent_id = (
            int(spid) if spid is not None and str(spid).strip() != "" else None
        )
    except (TypeError, ValueError):
        subject_parent_id = None
    if subject_parent_id is None:
        sroot = layer.get("subject_root_id") or layer.get("subjectRootId")
        try:
            subject_parent_id = (
                int(sroot) if sroot is not None and str(sroot).strip() != "" else None
            )
        except (TypeError, ValueError):
            pass

    sell = layer.get("selling") if isinstance(layer.get("selling"), dict) else {}
    brand = (
        layer.get("brandName")
        or layer.get("brand")
        or layer.get("brand_name")
        or layer.get("supplierBrandName")
        or layer.get("supplierName")
        or sell.get("brand_name")
        or sell.get("brandName")
        or ""
    )
    brand = str(brand).strip() if brand else ""
    brand_id = layer.get("brandId") or layer.get("brand_id") or sell.get("brand_hash")

    sizes_raw = layer.get("sizes") or []
    if not sizes_raw or not isinstance(sizes_raw, list):
        st = layer.get("sizes_table")
        if isinstance(st, dict):
            vals = st.get("values")
            if isinstance(vals, list):
                sizes_raw = vals
        elif isinstance(st, list):
            sizes_raw = st
    sizes_norm = sizes_v4_shape_from_card(
        sizes_raw if isinstance(sizes_raw, list) else []
    )

    bas_k, pr_k = selling_price_kopecks(sell)
    if bas_k is None and pr_k is None:
        skip_wbru = os.environ.get("WB_SKIP_CARD_WBRU_PRICE", "").strip().lower() in (
            "1",
            "true",
            "yes",
        )
        if not skip_wbru:
            bk, pk = fetch_prices_card_wbru(nm_id)
            if bas_k is None:
                bas_k = bk
            if pr_k is None:
                pr_k = pk

    if sizes_norm:
        apply_global_price_to_sizes(sizes_norm, bas_k, pr_k)
    elif isinstance(sell, dict) and (pr_k is not None or bas_k is not None):
        sizes_norm = [{"price": {"basic": bas_k, "product": pr_k}}]

    if not sizes_have_effective_price(sizes_norm):
        sizes_norm = try_v4_list_fill_prices(str(nm_id).strip(), n_expect, sizes_norm)
    sizes_norm = try_v4_list_merge_warehouse(str(nm_id).strip(), n_expect, sizes_norm)

    photos = layer.get("photos") or layer.get("Photos") or []
    pics = len(photos) if isinstance(photos, list) else 0
    media = layer.get("media") if isinstance(layer.get("media"), dict) else {}
    if pics <= 0:
        pc = media.get("photo_count") or media.get("photoCount")
        try:
            if pc is not None:
                pics = max(0, min(60, int(pc)))
        except (TypeError, ValueError):
            pass
    if pics <= 0 and isinstance(layer.get("pics"), int):
        pics = max(0, int(layer["pics"]))

    imt = layer.get("imt_id") or layer.get("imtId")
    try:
        root_val = int(imt) if imt is not None else n_expect
    except (TypeError, ValueError):
        root_val = n_expect

    volume = layer.get("volume")
    weight = layer.get("weight")
    dims = layer.get("dimensions")
    if isinstance(dims, dict):
        if weight is None:
            w = dims.get("weightBrutto") or dims.get("weight") or dims.get("weight_brutto")
            try:
                weight = float(w) if w is not None else None
            except (TypeError, ValueError):
                pass
        if volume is None:
            try:
                L = float(dims.get("length") or 0)
                W = float(dims.get("width") or 0)
                H = float(dims.get("height") or 0)
                if L > 0 and W > 0 and H > 0:
                    volume = int(L * W * H)
            except (TypeError, ValueError):
                pass

    entity = (
        layer.get("entity")
        or layer.get("entityName")
        or layer.get("subj_name")
        or layer.get("subjName")
        or ""
    )
    entity = str(entity).strip() if entity else ""

    p = {
        "id": n_expect,
        "root": root_val,
        "name": title,
        "brand": brand or None,
        "brandId": brand_id,
        "subjectId": subject_id,
        "subjectParentId": subject_parent_id,
        "entity": entity or None,
        "sizes": sizes_norm,
        "pics": pics,
        "volume": volume,
        "weight": weight,
        "description": layer.get("description"),
        "compositions": layer.get("compositions"),
        "options": layer.get("options"),
        "groupedOptions": layer.get("grouped_options") or layer.get("groupedOptions"),
        "grouped_options": layer.get("grouped_options"),
        "colors": layer.get("colors"),
        "skus": layer.get("skus"),
        "price": None,
    }
    return p


def card_imt_group_id(nm_id: str):
    """HTTP 拉取 card.json，返回 imt_id（用于同款归组）；失败返回 None。"""
    data, _, _st = card_json_fetch_once(nm_id)
    if not isinstance(data, dict):
        return None
    imt = data.get("imt_id") or data.get("imtId")
    try:
        return int(imt) if imt is not None else None
    except (TypeError, ValueError):
        return None
