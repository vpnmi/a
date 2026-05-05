# -*- coding: utf-8 -*-
"""
WB 商品 JSON（sizes_json / v4 raw）中的库房/网点 wh（office 类 id）→ 选品市场「地区」展示。

网点与仓库：**MySQL `wb_office_catalog`**（GET /api/v3/offices）+ **`wb_warehouse_catalog`**（GET /api/v3/warehouses）。
商品 JSON 里的 ``wh`` 多数是 **卖家仓库 id**（warehouses），不是 offices 里的网点 id，故仅在 offices 里搜不到。
拉取「备选 office」时会 **顺带拉 warehouses 并写库**；也可单独点「拉取已绑定仓库」或做仓库同步。
offices 的 ``name`` 仍会提取数字 **别名**（开头码、分段≥5 位纯数字），不与主 id 冲突。
**地区列优先显示 address**（过长截断）；地区筛选用推断 region，并与
``wb_office_id_regions.json``、本文件 ``OFFICE_ID_TO_REGION`` 合并。
"""
from __future__ import annotations

import json
import os
import re
from typing import Any

# offices 条目中 name 常为「项目码-承运/城市-…」，商品 sizes 里 wh 有时是项目码而非 API 的 id
_NAME_LEADING_CODE = re.compile(r"^(\d+)[\-_]")

# 展示用标签（与前端下拉一致）
REGION_CN = "中国内地"
REGION_HK = "香港"
REGION_RU = "俄罗斯"

# 选品市场按 wh 筛 JSON：LIKE 分支过多会拖垮大表；与 _wh_numeric_ids_merge 截断一致
_MAX_WH_IDS_JSON_LIKE = 120

# office / 网点 id → 地区标签（请按实际 offices 接口数据维护）
OFFICE_ID_TO_REGION: dict[int, str] = {}

_PKG_DIR = os.path.dirname(os.path.abspath(__file__))
_REGION_JSON = os.path.join(_PKG_DIR, "wb_office_id_regions.json")


def _load_json_file_map() -> dict[int, str]:
    out: dict[int, str] = {}
    if not os.path.isfile(_REGION_JSON):
        return out
    try:
        with open(_REGION_JSON, "r", encoding="utf-8") as f:
            raw = json.load(f)
        if not isinstance(raw, dict):
            return out
        for k, v in raw.items():
            try:
                oid = int(k)
            except (TypeError, ValueError):
                continue
            lab = str(v).strip() if v is not None else ""
            if lab:
                out[oid] = lab
    except Exception:
        pass
    return out


def _clean_address_text(addr: str) -> str:
    s = str(addr or "").strip().strip('"').strip()
    s = " ".join(s.split())
    return s


def _truncate_ui_text(s: str, max_len: int = 100) -> str:
    s = _clean_address_text(s)
    if len(s) <= max_len:
        return s
    if max_len <= 1:
        return "…"
    return s[: max_len - 1] + "…"


def _collect_name_code_aliases(name: str, *, primary_id: int) -> list[int]:
    """
    从 offices 的 name 提取可能与商品 wh 一致的数字码（非主 id 才作为别名输出）。
    """
    nm = (name or "").strip()
    if not nm:
        return []
    seen: set[int] = set()
    out: list[int] = []

    def add(a: int) -> None:
        if a <= 0 or a == primary_id or a in seen:
            return
        seen.add(a)
        out.append(a)

    m0 = _NAME_LEADING_CODE.match(nm)
    if m0:
        try:
            add(int(m0.group(1)))
        except ValueError:
            pass
    for part in re.split(r"[-_]", nm):
        tok = (part.strip().split() or [""])[0]
        if tok.isdigit() and len(tok) >= 5:
            try:
                add(int(tok))
            except ValueError:
                pass
    return out


def _infer_region_from_office_row(row: dict) -> str:
    fd = row.get("federalDistrict")
    if fd is not None and str(fd).strip():
        return REGION_RU
    name = str(row.get("name") or "")
    addr = str(row.get("address") or "")
    low = (name + " " + addr).lower()
    if "hong kong" in low or "hkg-" in name.lower():
        return REGION_HK
    if "香港" in addr or "新界" in addr or "香港" in name:
        return REGION_HK
    return REGION_CN


def _office_row_to_meta(row: dict) -> tuple[int, dict] | None:
    oid = row.get("id")
    try:
        i = int(oid)
    except (TypeError, ValueError):
        return None
    if i <= 0:
        return None
    addr = _clean_address_text(str(row.get("address") or ""))
    meta = {
        "address": addr,
        "name": str(row.get("name") or "").strip(),
        "region": _infer_region_from_office_row(row),
    }
    return i, meta


def _build_catalog_by_id_from_rows(rows: list[dict]) -> dict[int, dict]:
    """
    先只登记 API 主键 id → meta，再为 name 中的项目码加别名；
    别名键不得覆盖任何已存在的主 id（避免误绑），也不覆盖已占用的别名（先到先得）。
    """
    primaries: dict[int, dict] = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        got = _office_row_to_meta(row)
        if got is None:
            continue
        i, meta = got
        primaries[i] = meta
    out: dict[int, dict] = dict(primaries)
    for i, meta in primaries.items():
        for alias in _collect_name_code_aliases(meta.get("name") or "", primary_id=i):
            if alias in primaries:
                continue
            if alias in out:
                continue
            out[alias] = meta
    return out


def _load_office_catalog_from_db() -> dict[int, dict]:
    try:
        import wb_db
    except ImportError:
        try:
            from wb import wb_db
        except ImportError:
            wb_db = None  # type: ignore[assignment]
    if wb_db is None:
        return {}
    rows = [
        r
        for r in wb_db.fetch_all_office_catalog_items_for_region_map()
        if isinstance(r, dict)
    ]
    return _build_catalog_by_id_from_rows(rows)


_CATALOG_BY_ID: dict[int, dict] | None = None
_MERGED: dict[int, str] | None = None


def invalidate_office_maps() -> None:
    """下次访问时重新从数据库读 wb_office_catalog、wb_warehouse_catalog，并重载 wb_office_id_regions.json。"""
    global _MERGED, _CATALOG_BY_ID
    _MERGED = None
    _CATALOG_BY_ID = None


def _ensure_catalog() -> dict[int, dict]:
    global _CATALOG_BY_ID
    if _CATALOG_BY_ID is None:
        _CATALOG_BY_ID = _load_office_catalog_from_db()
    return _CATALOG_BY_ID


def _ensure_merged() -> dict[int, str]:
    global _MERGED
    if _MERGED is None:
        cat = _ensure_catalog()
        _MERGED = dict(OFFICE_ID_TO_REGION)
        _MERGED.update(_load_json_file_map())
        for oid, meta in cat.items():
            reg = str(meta.get("region") or "").strip()
            if reg:
                _MERGED[oid] = reg
        try:
            import wb_db
        except ImportError:
            try:
                from wb import wb_db
            except ImportError:
                wb_db = None  # type: ignore[assignment]
        if wb_db is not None:
            for wr in wb_db.fetch_all_warehouse_catalog_rows():
                wwid = int(wr["warehouse_id"])
                off_i = wr.get("office_id")
                reg: str | None = None
                if off_i is not None:
                    try:
                        oi = int(off_i)
                    except (TypeError, ValueError):
                        oi = None
                    if oi is not None and oi > 0:
                        om = cat.get(oi)
                        if om:
                            reg = str(om.get("region") or "").strip()
                if not reg:
                    reg = REGION_CN
                _MERGED[wwid] = reg
    return _MERGED


def _office_address_raw_for_wh_id(
    wid: int,
    wh_by: dict[int, dict],
    cat: dict[int, dict],
) -> str:
    """
    与选品市场发货仓同源：返回清洗后的完整 address（不截断），供翻译表 key 与展示。
    """
    wr = wh_by.get(wid)
    if wr:
        off_raw = wr.get("office_id")
        if off_raw is not None and str(off_raw).strip() != "":
            try:
                oi = int(off_raw)
            except (TypeError, ValueError):
                oi = None
            if oi is not None and oi > 0:
                row = cat.get(oi)
                if row:
                    addr = str(row.get("address") or "").strip()
                    if addr:
                        return _clean_address_text(addr)
    row = cat.get(wid)
    if row:
        addr = str(row.get("address") or "").strip()
        if addr:
            return _clean_address_text(addr)
    return ""


def _resolved_office_id_for_wid(
    wid: int,
    wh_by: dict[int, dict],
    cat: dict[int, dict],
    cat_full: dict[int, dict] | None,
) -> int | None:
    """解析 wh_id 对应的 office_id（与取 address 同源），供 __wb_office_id__ 翻译键。"""
    for c in (cat, cat_full):
        if not c:
            continue
        wr = wh_by.get(wid)
        if wr:
            off_raw = wr.get("office_id")
            if off_raw is not None and str(off_raw).strip() != "":
                try:
                    oi = int(off_raw)
                except (TypeError, ValueError):
                    oi = None
                if oi is not None and oi > 0 and c.get(oi):
                    return oi
        if c.get(wid):
            return wid
    return None


def _charc_zh_for_address(
    zh_map: dict[str, str],
    raw: str,
    *,
    office_id: int | None = None,
    wb_db_mod: object | None = None,
) -> str | None:
    """wb_charc_label_zh：优先 office_id 固定键，再 flatten 地址/截断/省略号变体。"""
    if wb_db_mod is not None and office_id is not None:
        try:
            oi = int(office_id)
        except (TypeError, ValueError):
            oi = 0
        if oi > 0:
            z = zh_map.get(wb_db_mod.charc_office_source_key(oi))
            if z:
                return z
    if not raw:
        return None
    if wb_db_mod is not None:
        tr = _truncate_ui_text(raw, 100)
        extras: tuple[str, ...] = (tr,) if tr != raw else ()
        for k in wb_db_mod._charc_flatten_lookup_keys(raw, *extras):
            z = zh_map.get(k)
            if z:
                return z
        return None
    return None


def batch_office_id_display_strings(wh_ids: list[int]) -> dict[int, str]:
    """
    选品市场发货仓列：与弹层一致，基于 wb_office_catalog.address；
    翻译：wb_charc_label_zh 命中优先；未命中且配置 DeepSeek、未设 WB_SKIP_CHARC_DEEPSEEK 时批量请求 API 写入缓存。
    """
    uniq: list[int] = []
    seen: set[int] = set()
    for w in wh_ids:
        try:
            wi = int(w)
        except (TypeError, ValueError):
            continue
        if wi <= 0 or wi in seen:
            continue
        seen.add(wi)
        uniq.append(wi)
    if not uniq:
        return {}
    try:
        import wb_db
    except ImportError:
        try:
            from wb import wb_db
        except ImportError:
            wb_db = None  # type: ignore[assignment]
    wh_by: dict[int, dict] = {}
    if wb_db is not None:
        wh_by = wb_db.fetch_warehouse_catalog_rows_by_ids(uniq)
    cand: set[int] = set(uniq)
    for wid in uniq:
        wr = wh_by.get(wid)
        if not wr:
            continue
        off_raw = wr.get("office_id")
        if off_raw is None or str(off_raw).strip() == "":
            continue
        try:
            oi = int(off_raw)
        except (TypeError, ValueError):
            continue
        if oi > 0:
            cand.add(oi)
    addr_map: dict[int, str] = {}
    if wb_db is not None and cand:
        addr_map = wb_db.fetch_office_catalog_address_map(sorted(cand))
    cat: dict[int, dict] = {oid: {"address": a} for oid, a in addr_map.items()}
    out_raw: dict[int, str] = {}
    for wid in uniq:
        out_raw[wid] = _office_address_raw_for_wh_id(wid, wh_by, cat)
    cat_full: dict[int, dict] | None = None
    if any(not v for v in out_raw.values()):
        cat_full = _ensure_catalog()
        for wid in uniq:
            if not out_raw.get(wid):
                out_raw[wid] = _office_address_raw_for_wh_id(wid, wh_by, cat_full)

    zh_map: dict[str, str] = {}
    if wb_db is not None:
        label_keys: set[str] = set()
        for wid in uniq:
            oid = _resolved_office_id_for_wid(wid, wh_by, cat, cat_full)
            if oid is not None and oid > 0:
                label_keys.add(wb_db.charc_office_source_key(oid))
            r = out_raw.get(wid) or ""
            if r:
                tr = _truncate_ui_text(r, 100)
                ex: tuple[str, ...] = (tr,) if tr != r else ()
                for k in wb_db._charc_flatten_lookup_keys(r, *ex):
                    label_keys.add(k)
        if label_keys:
            zh_map = wb_db.charc_label_zh_batch_get(sorted(label_keys))

        need_raw: list[str] = []
        for wid in uniq:
            raw = out_raw.get(wid) or ""
            if not raw:
                continue
            oid = _resolved_office_id_for_wid(wid, wh_by, cat, cat_full)
            if (
                _charc_zh_for_address(
                    zh_map, raw, office_id=oid, wb_db_mod=wb_db
                )
                is None
            ):
                need_raw.append(raw)
        if need_raw:
            try:
                import wb_charc_translate as _ct_wh_map
            except ImportError:
                try:
                    from wb import wb_charc_translate as _ct_wh_map
                except ImportError:
                    _ct_wh_map = None  # type: ignore[assignment]
            if _ct_wh_map is not None:
                zh_map.update(
                    _ct_wh_map.resolve_warehouse_address_zh_batch(need_raw)
                )

    out: dict[int, str] = {}
    for wid in uniq:
        raw = out_raw.get(wid) or ""
        if not raw:
            out[wid] = ""
            continue
        oid = _resolved_office_id_for_wid(wid, wh_by, cat, cat_full)
        zh = _charc_zh_for_address(zh_map, raw, office_id=oid, wb_db_mod=wb_db)
        out[wid] = _truncate_ui_text(zh if zh else raw, 100)
    return out


def first_wh_id_for_collected_row(
    sizes_json: Any,
    raw_json: str | None,
    *,
    nm_id: int | None = None,
) -> int | None:
    """总表一行：与 warehouse_region_display_for_collected_row 取同一首个 wh id。"""
    ids = collect_wh_ids_from_sizes_json(sizes_json)
    if not ids and raw_json:
        ids = collect_wh_ids_from_raw_json_str(raw_json, nm_id=nm_id)
    if not ids:
        return None
    try:
        n = int(ids[0])
    except (TypeError, ValueError):
        return None
    return n if n > 0 else None


def merged_wh_ids_for_collected_row(
    sizes_json: Any,
    raw_json: str | None,
    *,
    nm_id: int | None = None,
) -> list[int]:
    """
    sizes_json 与 raw_json 中出现的全部 wh（去重保序）。
    与选品市场按仓筛选语义一致：任一侧 JSON 中出现该 wh 即命中（对应原 sizes OR raw 的 LIKE 组）。
    """
    seen: set[int] = set()
    out: list[int] = []
    for w in collect_wh_ids_from_sizes_json(sizes_json):
        if w not in seen:
            seen.add(w)
            out.append(w)
    for w in collect_wh_ids_from_raw_json_str(raw_json, nm_id=nm_id):
        if w not in seen:
            seen.add(w)
            out.append(w)
    return out


def office_id_display_for_ui(office_id: int) -> str:
    """选品市场发货仓展示：仅 wb_office_catalog.address（截断）；无则空。"""
    wid = int(office_id)
    m = batch_office_id_display_strings([wid])
    return m.get(wid, "") or ""


def office_ids_for_region_filter(region_label: str) -> list[int]:
    """某地区标签对应的全部 office id（用于 SQL 筛选）。"""
    m = _ensure_merged()
    rl = str(region_label or "").strip()
    if not rl or rl == "全部":
        return []
    return sorted(oid for oid, lab in m.items() if lab == rl)


def _coerce_int_wh(v: Any) -> int | None:
    if v is None or v is False:
        return None
    if isinstance(v, bool):
        return None
    try:
        n = int(v)
    except (TypeError, ValueError):
        return None
    if n <= 0:
        return None
    return n


def _wh_ids_from_size_row(row: dict) -> list[int]:
    found: list[int] = []
    if not isinstance(row, dict):
        return found
    top = _coerce_int_wh(row.get("wh"))
    if top is not None:
        found.append(top)
    stocks = row.get("stocks")
    if isinstance(stocks, list):
        for st in stocks:
            if not isinstance(st, dict):
                continue
            w = _coerce_int_wh(st.get("wh"))
            if w is not None:
                found.append(w)
    return found


def collect_wh_ids_from_sizes_json(sizes_json: Any) -> list[int]:
    """从已解析的 sizes 数组或 JSON 字符串中收集 wh（保序去重）。"""
    data = sizes_json
    if isinstance(data, str) and data.strip():
        try:
            data = json.loads(data)
        except json.JSONDecodeError:
            data = []
    if not isinstance(data, list):
        return []
    seen: set[int] = set()
    out: list[int] = []
    for row in data:
        for w in _wh_ids_from_size_row(row if isinstance(row, dict) else {}):
            if w not in seen:
                seen.add(w)
                out.append(w)
    return out


def _wh_ids_from_v4_product_dict(p: dict) -> list[int]:
    sizes = p.get("sizes")
    if isinstance(sizes, list):
        return collect_wh_ids_from_sizes_json(sizes)
    return []


def _v4_product_dict_nm_id(p: dict) -> int | None:
    """v4 detail 里单条 product 的 nmID（常见键 id / nmID / nmId）。"""
    if not isinstance(p, dict):
        return None
    for key in ("id", "nmID", "nmId"):
        if key not in p:
            continue
        v = p.get(key)
        try:
            n = int(v)
        except (TypeError, ValueError):
            continue
        if n > 0:
            return n
    return None


def _v4_products_list_from_root(root: dict) -> list[dict]:
    out: list[dict] = []
    prods = root.get("products")
    if isinstance(prods, list):
        for x in prods:
            if isinstance(x, dict):
                out.append(x)
    data = root.get("data")
    if isinstance(data, dict):
        prods2 = data.get("products")
        if isinstance(prods2, list):
            for x in prods2:
                if isinstance(x, dict):
                    out.append(x)
    return out


def collect_wh_ids_from_raw_json_str(
    raw_json_str: str | None,
    *,
    nm_id: int | None = None,
) -> list[int]:
    """
    从 v4 detail 原始 JSON 字符串中收集 sizes[].wh / stocks[].wh。
    若 raw 为一次请求多个 nm 的合并包（products 多条），须传 nm_id 以匹配对应 product；
    匹配不到时回退 products[0]（与旧逻辑一致）。
    """
    if not raw_json_str or not str(raw_json_str).strip():
        return []
    try:
        root = json.loads(raw_json_str)
    except json.JSONDecodeError:
        return []
    if not isinstance(root, dict):
        return []
    prods = _v4_products_list_from_root(root)
    if not prods:
        return []
    target_nm: int | None = None
    if nm_id is not None:
        try:
            target_nm = int(nm_id)
        except (TypeError, ValueError):
            target_nm = None
        if target_nm is not None and target_nm <= 0:
            target_nm = None
    if target_nm is not None:
        for p in prods:
            if _v4_product_dict_nm_id(p) == target_nm:
                got = _wh_ids_from_v4_product_dict(p)
                if got:
                    return got
    first = prods[0]
    return _wh_ids_from_v4_product_dict(first)


def _wh_numeric_ids_merge_for_offices(office_ids: list[int], name_for_aliases: str) -> list[int]:
    """
    选品市场按网点筛 wh：office 主键 + name 内项目码别名（与 JSON 中 wh 常见写法一致）
    + wb_warehouse_catalog 里绑定到这些 office 的 warehouse_id。
    """
    oids = [i for i in office_ids if isinstance(i, int) and i > 0]
    if not oids:
        return []
    nm = (name_for_aliases or "").strip()
    ids: set[int] = set(oids)
    for oid in oids:
        if nm:
            for a in _collect_name_code_aliases(nm, primary_id=oid):
                ids.add(a)
    try:
        import wb_db
    except ImportError:
        try:
            from wb import wb_db
        except ImportError:
            wb_db = None  # type: ignore[assignment]
    if wb_db is not None:
        for w in wb_db.warehouse_ids_for_office_ids(oids):
            try:
                wi = int(w)
            except (TypeError, ValueError):
                continue
            if wi > 0:
                ids.add(wi)
    # 选品市场 JSON LIKE 筛选：id 过多会拖垮大表扫描；截断上限与 sql_fragment 一致
    return sorted(ids)[:_MAX_WH_IDS_JSON_LIKE]


def wh_numeric_ids_for_office_catalog_name(name: str) -> list[int]:
    """按 wb_office_catalog.name 精确匹配到的所有 office 行，展开为 JSON wh 可能取的数值 id 集。"""
    nm = (name or "").strip()
    if not nm:
        return []
    try:
        import wb_db
    except ImportError:
        from wb import wb_db
    oids = wb_db.office_ids_for_office_catalog_name_exact(nm)
    if not oids:
        return []
    return _wh_numeric_ids_merge_for_offices(oids, nm)


def wh_numeric_ids_for_office_catalog_row(office_id: int) -> list[int]:
    """按单个 office_id 展开（弹层点选一行时传 office_id，避免同名歧义）。"""
    try:
        oid = int(office_id)
    except (TypeError, ValueError):
        return []
    if oid <= 0:
        return []
    try:
        import wb_db
    except ImportError:
        from wb import wb_db
    row = wb_db.fetch_office_catalog_row_by_id(oid)
    if not row:
        return []
    nm = str(row.get("name") or "").strip()
    return _wh_numeric_ids_merge_for_offices([oid], nm)


def warehouse_region_display_for_collected_row(
    sizes_json: Any,
    raw_json: str | None,
    *,
    nm_id: int | None = None,
) -> str:
    """
    总表一行：优先 sizes_json，若无 wh 再扫 raw_json。
    raw 为多 nm 合并包时按 nm_id 匹配 products 中对应项再取 wh。
    取第一个 wh：仅显示 wb_office_catalog.address（与弹层筛选同源）；无地址则空（前端显示 —）。
    """
    wid = first_wh_id_for_collected_row(sizes_json, raw_json, nm_id=nm_id)
    if wid is None:
        return ""
    return batch_office_id_display_strings([wid]).get(wid, "")


def sql_fragment_sizes_or_raw_contains_wh_ids(
    sizes_expr: str,
    raw_expr: str,
    wh_ids: list[int],
) -> tuple[str, list[Any]]:
    """
    生成 AND (...)：sizes_json 或 raw_json 文本中出现任一 wh（宽松 LIKE，与 JSON 内 \"wh\":id 对齐）。
    sizes_expr / raw_expr 须为 SQL 表达式，如 c.`sizes_json`。
    """
    if not wh_ids:
        return "", []
    parts: list[str] = []
    args: list[Any] = []
    for wid in wh_ids[:_MAX_WH_IDS_JSON_LIKE]:
        s = str(int(wid))
        pat1 = '%"wh":' + s + "%"
        pat2 = '%"wh": ' + s + "%"
        parts.append(
            f"({sizes_expr} LIKE %s OR {sizes_expr} LIKE %s OR "
            f"{raw_expr} LIKE %s OR {raw_expr} LIKE %s)"
        )
        args.extend([pat1, pat2, pat1, pat2])
    return "(" + " OR ".join(parts) + ")", args
