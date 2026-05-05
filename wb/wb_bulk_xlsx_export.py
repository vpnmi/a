# -*- coding: utf-8 -*-
"""
WB 批量建卡 Excel 通用导出(跨类目)。

核心思路：不依赖任何预下载的 WB 官方模板。
- 固定 17 列标准表头(所有类目共用)
- 每个产品的 subject 对应的特征列,靠 charcs_schema_json(locale=zh 官方中文名)动态合并为表头并集
- 取值沿用现有 wb_publish_service.build_characteristics_for_upload 的权威链路：
    ① catalog.options.charcID
    ② charcID → 官方俄文名 → product_specs_kv_json
    ③ charcID → 英文名兜底
  DeepSeek 中文展示名 不参与业务路径。

输出 xlsx 格式和 WB 官方 bulk 模板一致：
  Sheet 名 = "项目"
  Row 1 = 分组(可选,这里用 "一般信息" 占位)
  Row 2 = 空
  Row 3 = 中文列名(表头)
  Row 4 = 提示行(留空)
  Row 5+ = 数据
"""
from __future__ import annotations

import io
import json
import os
import re
import zipfile
from typing import Any


# 固定标准列(row 3 表头前 17 列),顺序与 WB 官方模板一致
_STANDARD_HEADERS: list[str] = [
    "团体",
    "卖家的文章",
    "WB 商品编号",
    "名称",
    "物品",
    "品牌",
    "说明书",
    "相片",
    "视频",
    "KIZ",
    "包装重量(公斤)",
    "18+",
    "仅限个体工商户和法人使用",
    "每包装数量",
    "买家下单的最小数量",
    "我确认商品已贴标",
    "商品全称",
]

_DATA_START_ROW = 5  # 第 5 行起写数据(与 WB 官方模板一致)
_HEADER_ROW = 3
_GROUP_ROW = 1


def _parse_json(v: Any) -> Any:
    if isinstance(v, (dict, list)):
        return v
    if isinstance(v, str) and v.strip():
        try:
            return json.loads(v)
        except json.JSONDecodeError:
            return None
    return None


def _schema_to_list(schema: Any) -> list[dict]:
    s = _parse_json(schema)
    if isinstance(s, dict):
        for k in ("data", "characteristics", "charcs", "items", "result"):
            if isinstance(s.get(k), list):
                s = s[k]
                break
    return [x for x in s if isinstance(x, dict)] if isinstance(s, list) else []


def _charc_id(it: dict) -> int | None:
    for k in ("charcID", "charcId", "charc_id", "id", "ID"):
        if k in it and it[k] is not None:
            try:
                n = int(it[k])
                if n > 0:
                    return n
            except (TypeError, ValueError):
                continue
    return None


def _charc_name_zh(it: dict) -> str:
    return str(it.get("name") or it.get("charcName") or it.get("title") or "").strip()


def _id_to_zh_map(row: dict) -> dict[int, str]:
    """本条商品自己的 charcID -> 中文名 映射(charcs_schema_json 已经是 locale=zh)。"""
    out: dict[int, str] = {}
    for it in _schema_to_list(row.get("charcs_schema_json")):
        cid = _charc_id(it)
        nm = _charc_name_zh(it)
        if cid and nm:
            out[cid] = nm
    return out


def _str_cell(v: Any) -> str:
    if v is None:
        return ""
    if isinstance(v, bool):
        return "是" if v else "否"
    if isinstance(v, (int, float)):
        return str(v)
    if isinstance(v, (list, tuple)):
        # 多值特征：WB 批量表惯例用 ";" 分隔
        return "; ".join(_str_cell(x) for x in v if x is not None and str(x).strip())
    if isinstance(v, dict):
        try:
            return json.dumps(v, ensure_ascii=False)
        except (TypeError, ValueError):
            return str(v)
    return str(v).strip()


def _collect_image_urls(row: dict, limit: int = 30) -> list[str]:
    urls: list[str] = []
    v = _parse_json(row.get("images_json"))
    if isinstance(v, list):
        for it in v:
            if isinstance(it, str) and it.strip():
                urls.append(it.strip())
            elif isinstance(it, dict):
                u = it.get("url") or it.get("big") or it.get("preview") or it.get("image")
                if u and str(u).strip():
                    urls.append(str(u).strip())
    mi = row.get("main_image")
    if isinstance(mi, str) and mi.strip() and mi.strip() not in urls:
        urls.insert(0, mi.strip())
    # 去重保序
    seen: set[str] = set()
    out: list[str] = []
    for u in urls:
        if u in seen:
            continue
        seen.add(u)
        out.append(u)
        if len(out) >= limit:
            break
    return out


def _first_video_url(row: dict) -> str:
    v = _parse_json(row.get("product_video_json"))
    if isinstance(v, list) and v:
        x = v[0]
        if isinstance(x, dict):
            return _str_cell(x.get("url") or x.get("link"))
        if isinstance(x, str):
            return x.strip()
    if isinstance(v, dict):
        return _str_cell(v.get("url") or v.get("link"))
    return ""


def _size_price_cny(s: dict, cny_rub_rate: float) -> str:
    """单尺码 人民币基础价(发布价/划线价,折前)。
    WB 中国卖家批量表的"价格"列语义是人民币,不走卢布。折扣在上架后由"价格与折扣"单独设。
    取值优先级:
      ① publish_basic_cny —— 用户在批量编辑里改过折前价时取这里(直接 CNY)
      ② price.basic / 100 / rate —— 原采集俄币基础价 → CNY
      ③ publish_price_cny —— 仅有折后 CNY 时兜底(基础 ≈ 折后)
      ④ price.product / 100 / rate —— 原俄币实售价 → CNY
    """
    # ① 用户改价后的折前 CNY(权威)
    basic_cny = s.get("publish_basic_cny")
    try:
        if basic_cny is not None:
            bc = float(basic_cny)
            if bc > 0:
                return str(round(bc, 2))
    except (TypeError, ValueError):
        pass
    # ② 原采集俄币基础价 → CNY
    pr = s.get("price") if isinstance(s.get("price"), dict) else {}
    basic = pr.get("basic")
    try:
        if basic is not None and cny_rub_rate > 0:
            rub = float(basic) / 100.0
            if rub > 0:
                return str(round(rub / cny_rub_rate, 2))
    except (TypeError, ValueError):
        pass
    # ③ 仅有 publish_price_cny(折后 ≈ 折前)
    raw = s.get("publish_price_cny")
    try:
        if raw is not None:
            cny = float(raw)
            if cny > 0:
                return str(round(cny, 2))
    except (TypeError, ValueError):
        pass
    # ④ 原俄币实售价 → CNY
    prod = pr.get("product")
    try:
        if prod is not None and cny_rub_rate > 0:
            rub = float(prod) / 100.0
            if rub > 0:
                return str(round(rub / cny_rub_rate, 2))
    except (TypeError, ValueError):
        pass
    return ""


def _size_discount_pct(s: dict) -> str:
    """单尺码 折扣率(仅用于 xlsx 第二 Sheet 备忘,Excel 建卡后单独设折扣用)。"""
    v = s.get("publish_discount_pct")
    try:
        if v is not None:
            n = int(float(v))
            if 0 <= n <= 99:
                return str(n)
    except (TypeError, ValueError):
        pass
    return ""


def _size_barcode(s: dict) -> str:
    """产品最小的出库单位(barcode/条码)。"""
    for k in ("skus", "barcodes", "skus_list"):
        arr = s.get(k)
        if isinstance(arr, list) and arr:
            v = arr[0]
            if isinstance(v, str) and v.strip():
                return v.strip()
            if isinstance(v, dict):
                for kk in ("sku", "barcode", "code"):
                    vv = v.get(kk)
                    if vv is not None and str(vv).strip():
                        return str(vv).strip()
    for k in ("sku", "barcode"):
        v = s.get(k)
        if v is not None and str(v).strip():
            return str(v).strip()
    return ""


def _size_label_ru(s: dict) -> str:
    for k in ("name", "origName", "orig_name", "sizeName"):
        v = s.get(k)
        if v is not None and str(v).strip():
            return str(v).strip()
    for k in ("techSize", "tech_size", "wbSize", "wbsize"):
        v = s.get(k)
        if v is not None and str(v).strip():
            return str(v).strip()
    return ""


def _iter_sizes(row: dict) -> list[dict]:
    sizes = _parse_json(row.get("sizes_json"))
    if isinstance(sizes, list) and sizes:
        return [s for s in sizes if isinstance(s, dict)]
    return []


def _build_name_value_map(row: dict) -> dict[str, str]:
    """合并 catalog_attrs_json.options + product_specs_kv_json 的 {name: value}。
    name 可能是俄文(card.json 原值)、或中文(DeepSeek 翻译过)。先写先赢。"""
    out: dict[str, str] = {}

    def _norm(v: Any) -> str:
        if v is None:
            return ""
        if isinstance(v, bool):
            return "是" if v else "否"
        if isinstance(v, (int, float)):
            return str(v)
        if isinstance(v, list):
            parts = [_norm(x) for x in v]
            return "; ".join(x for x in parts if x)
        if isinstance(v, dict):
            try:
                return json.dumps(v, ensure_ascii=False)
            except (TypeError, ValueError):
                return str(v)
        return str(v).strip()

    ca = _parse_json(row.get("catalog_attrs_json"))
    if isinstance(ca, dict):
        for o in ca.get("options") or []:
            if isinstance(o, dict):
                n = str(o.get("name") or "").strip()
                v = _norm(o.get("value"))
                if n and v and n not in out:
                    out[n] = v
        for g in ca.get("groupedOptions") or ca.get("grouped_options") or []:
            if isinstance(g, dict):
                for o in g.get("options") or []:
                    if isinstance(o, dict):
                        n = str(o.get("name") or "").strip()
                        v = _norm(o.get("value"))
                        if n and v and n not in out:
                            out[n] = v

    kv = _parse_json(row.get("product_specs_kv_json"))
    if isinstance(kv, dict):
        for k, v in kv.items():
            ks = str(k).strip()
            if not ks or ks in out:
                continue
            vs = _norm(v)
            if vs:
                out[ks] = vs
    return out


def _get_characteristic_values_by_cid(row: dict) -> dict[int, str]:
    """
    把商品特征值聚到 {charcID: value}。优先用权威链 build_characteristics_for_upload,
    catalog.options 有 charcID 也直接纳入;其余回落由 _get_characteristic_values_zh 输出后再反查。
    """
    out: dict[int, str] = {}
    schema = _schema_to_list(row.get("charcs_schema_json"))
    id2zh: dict[int, str] = {}
    for it in schema:
        cid = _charc_id(it)
        nm = _charc_name_zh(it)
        if cid and nm:
            id2zh[cid] = nm

    # ① 权威链
    try:
        try:
            from wb_publish_service import build_characteristics_for_upload
        except ImportError:
            from wb.wb_publish_service import build_characteristics_for_upload  # type: ignore
        entries, _missing = build_characteristics_for_upload(row)
        for ent in entries or []:
            if not isinstance(ent, dict):
                continue
            try:
                cid = int(ent.get("id"))
            except (TypeError, ValueError):
                continue
            s = _str_cell(ent.get("value"))
            if cid > 0 and s and cid not in out:
                out[cid] = s
    except Exception:
        pass

    # ② catalog.options[].charcID 直接取
    ca = _parse_json(row.get("catalog_attrs_json"))
    if isinstance(ca, dict):
        def _ingest(lst):
            for o in lst or []:
                if not isinstance(o, dict):
                    continue
                cid = None
                for k in ("charcID", "charcId", "charc_id"):
                    if o.get(k) is not None:
                        try:
                            n = int(o[k])
                            if n > 0:
                                cid = n
                                break
                        except (TypeError, ValueError):
                            continue
                if cid is None or cid in out:
                    continue
                v = o.get("value")
                if isinstance(v, list):
                    s = "; ".join(_str_cell(x) for x in v if x)
                else:
                    s = _str_cell(v)
                if s:
                    out[cid] = s
        _ingest(ca.get("options"))
        for g in ca.get("groupedOptions") or ca.get("grouped_options") or []:
            if isinstance(g, dict):
                _ingest(g.get("options"))

    # ③/④/⑤ 通过 zh 名匹配回落:调 _get_characteristic_values_zh 拿 {zh: val},
    # 再按 id2zh 反查 {cid: val}
    try:
        by_zh = _get_characteristic_values_zh(row)
    except Exception:
        by_zh = {}
    zh2id = {zh: cid for cid, zh in id2zh.items()}
    for zh, val in by_zh.items():
        cid = zh2id.get(zh)
        if cid and cid not in out:
            out[cid] = val

    return out


def _get_characteristic_values_zh(row: dict) -> dict[str, str]:
    """
    把一条商品的所有特征值映射到 {中文列名: 值} 返回。多路径兜底,最大化覆盖:
      ① build_characteristics_for_upload 权威链(charcID → WB 官方名)
      ② catalog.options[].charcID 直接 → schema 中文名
      ③ schema 中文名去 name_value_map 查(DeepSeek 翻译过的 kv 走这条)
      ④ 松弛匹配(去掉空白/括号/标点)的 fuzzy key 匹配
    """
    out: dict[str, str] = {}
    schema = _schema_to_list(row.get("charcs_schema_json"))
    if not schema:
        return out
    id2zh: dict[int, str] = {}
    for it in schema:
        cid = _charc_id(it)
        nm = _charc_name_zh(it)
        if cid and nm:
            id2zh[cid] = nm
    if not id2zh:
        return out

    name_value = _build_name_value_map(row)

    # ① 权威链(需要 WB API 或 options 带 charcID)
    try:
        try:
            from wb_publish_service import build_characteristics_for_upload
        except ImportError:
            from wb.wb_publish_service import build_characteristics_for_upload  # type: ignore
        entries, _missing = build_characteristics_for_upload(row)
        for ent in entries or []:
            if not isinstance(ent, dict):
                continue
            try:
                cid = int(ent.get("id"))
            except (TypeError, ValueError):
                continue
            zh = id2zh.get(cid)
            if not zh:
                continue
            s = _str_cell(ent.get("value"))
            if s and zh not in out:
                out[zh] = s
    except Exception:
        pass

    # ② catalog.options 有 charcID 的项 → schema 中文名
    ca = _parse_json(row.get("catalog_attrs_json"))
    if isinstance(ca, dict):
        def _ingest(lst):
            for o in lst or []:
                if not isinstance(o, dict):
                    continue
                cid = None
                for k in ("charcID", "charcId", "charc_id"):
                    if o.get(k) is not None:
                        try:
                            n = int(o[k])
                            if n > 0:
                                cid = n
                                break
                        except (TypeError, ValueError):
                            continue
                if cid is None:
                    continue
                zh = id2zh.get(cid)
                if not zh or zh in out:
                    continue
                v = o.get("value")
                s = _str_cell(v) if not isinstance(v, list) else "; ".join(_str_cell(x) for x in v if x)
                if s:
                    out[zh] = s
        _ingest(ca.get("options"))
        for g in ca.get("groupedOptions") or ca.get("grouped_options") or []:
            if isinstance(g, dict):
                _ingest(g.get("options"))

    # ③ 直接按 schema 中文名查 name_value(DeepSeek 翻译过 kv 走这条)
    for cid, zh in id2zh.items():
        if zh in out:
            continue
        v = name_value.get(zh)
        if v:
            out[zh] = _str_cell(v)

    # ④ 松弛匹配(去空白/括号/标点)
    def _loose(s: str) -> str:
        return re.sub(r"[\s()()\[\]【】\.\,\-/、，。;;:]+", "", str(s or ""))

    if len(out) < len(id2zh):
        loose_kv: list[tuple[str, str]] = []
        for k, v in name_value.items():
            lk = _loose(k)
            if lk:
                loose_kv.append((lk, v))
        for cid, zh in id2zh.items():
            if zh in out:
                continue
            lz = _loose(zh)
            if not lz or len(lz) < 2:
                continue
            picked: str | None = None
            # 精确
            for lk, v in loose_kv:
                if lk == lz:
                    picked = v
                    break
            # 后缀("物体高度(cm)" endswith "物体高度")
            if picked is None:
                for lk, v in loose_kv:
                    if lk.endswith(lz) and len(lk) - len(lz) <= 8:
                        picked = v
                        break
            # 前缀
            if picked is None:
                for lk, v in loose_kv:
                    if lk.startswith(lz) and len(lk) - len(lz) <= 8:
                        picked = v
                        break
            if picked is not None:
                s = _str_cell(picked)
                if s:
                    out[zh] = s

    # ⑤ 走 DeepSeek 翻译表 wb_charc_label_zh(俄文 → 中文)最终兜底。
    # 仅用于 Excel 显示,不参与 WB API 发布,与 wb_charc_translate.py 业务隔离约束不冲突。
    if len(out) < len(id2zh):
        try:
            try:
                import wb_charc_translate as _tr
            except ImportError:
                from wb import wb_charc_translate as _tr  # type: ignore
            fn = getattr(_tr, "get_charc_label_zh_map_by_names", None)
            if callable(fn):
                ru_candidates = list(name_value.keys())
                ru2zh = fn(ru_candidates) or {}
                zh2ru: dict[str, str] = {}
                for ru, zh_tr in ru2zh.items():
                    if ru and zh_tr:
                        zh2ru[str(zh_tr)] = str(ru)
                for cid, zh in id2zh.items():
                    if zh in out:
                        continue
                    ru = zh2ru.get(zh)
                    if ru and ru in name_value:
                        s = _str_cell(name_value[ru])
                        if s:
                            out[zh] = s
        except Exception:
            pass

    return out


def _fill_standard(row: dict, group_id: int, vendor_code_override: str | None = None) -> dict[str, Any]:
    """生成标准 17 列的 {header: value}。
    vendor_code_override:优先使用此值作为卖家编码(用于按任务号重新生成,避免用俄卖家原 vendor_code)。
    """
    title = _str_cell(row.get("title"))
    entity = _str_cell(row.get("entity"))
    brand = _str_cell(row.get("brand"))
    desc = _str_cell(row.get("description"))
    imgs = _collect_image_urls(row)
    video = _first_video_url(row)
    psn = row.get("publish_seller_nm_id") or row.get("wb_nm_id") or 0
    try:
        psn_i = int(psn)
    except (TypeError, ValueError):
        psn_i = 0

    pack_weight_kg: Any = ""
    w = row.get("weight")
    try:
        if w is not None and str(w).strip():
            wv = float(w)
            pack_weight_kg = wv / 1000.0 if wv >= 100 else wv
            pack_weight_kg = round(float(pack_weight_kg), 3)
    except (TypeError, ValueError):
        pass

    vendor = vendor_code_override if vendor_code_override else _str_cell(row.get("vendor_code"))

    return {
        "团体": group_id,
        "卖家的文章": vendor,
        "WB 商品编号": psn_i,
        "名称": title,
        "物品": entity,
        "品牌": brand,
        "说明书": desc,
        "相片": ";".join(imgs) if imgs else "",
        "视频": video,
        "KIZ": "不需要",
        "包装重量(公斤)": pack_weight_kg,
        "18+": "不",
        "仅限个体工商户和法人使用": "",
        "每包装数量": "",
        "买家下单的最小数量": "",
        "我确认商品已贴标": "否",
        "商品全称": title,
    }


def _row_header_value_map(
    row: dict, group_id: int, size: dict | None, cny_rub_rate: float,
    vendor_code_override: str | None = None,
) -> dict[str, Any]:
    """一条 (product × size) 对应一行 {中文列名: 值}。"""
    out = _fill_standard(row, group_id, vendor_code_override=vendor_code_override)
    # 特征列(权威链路)
    out.update(_get_characteristic_values_zh(row))
    # 包装/物体尺寸和重量：从 DB 独立列兜底(如果特征里已经有就不覆盖)
    dim_map = {
        "包装宽度": row.get("dim_width"),
        "包装长度": row.get("dim_length"),
        "包装高度": row.get("dim_height"),
    }
    for h, v in dim_map.items():
        if out.get(h) in (None, ""):
            if v is not None and str(v).strip():
                try:
                    out[h] = float(v)
                except (TypeError, ValueError):
                    out[h] = _str_cell(v)
    # 单尺码特有字段：条码、价格、俄罗斯尺寸/尺寸
    if size is not None:
        bc = _size_barcode(size)
        if bc:
            out.setdefault("产品最小的出库单位", bc)
        pr = _size_price_cny(size, cny_rub_rate)
        if pr:
            out.setdefault("价格", pr)
        lab = _size_label_ru(size)
        if lab:
            out.setdefault("尺寸", lab)
            out.setdefault("俄罗斯尺寸", lab)
        # 折扣备忘(不写进主表,只在第二 Sheet 提示用户上架后单独设折扣)
        disc = _size_discount_pct(size)
        if disc:
            out["__discount_pct_memo"] = disc
            # 折后价备忘:publish_price_cny(CNY,用户改价时这里是最终意图)
            fp_cny = size.get("publish_price_cny")
            try:
                if fp_cny is not None:
                    out["__final_price_cny_memo"] = str(round(float(fp_cny), 2))
            except (TypeError, ValueError):
                pass
    return out


def _product_rows(
    row: dict, group_id: int, cny_rub_rate: float,
    vendor_code_fn=None,
) -> list[dict[str, Any]]:
    """展开:sizes_json 每个尺码(SKU)一行。同一 nm_id 的不同尺码共用 group_id,WB 导入后合并为同一张卡。
    vendor_code_fn(size_index, size_dict) -> str:每行调用得到该行的 vendor_code(必须唯一)。
    """
    sizes = _iter_sizes(row)
    if not sizes:
        vc = vendor_code_fn(0, None) if vendor_code_fn else None
        return [_row_header_value_map(row, group_id, None, cny_rub_rate, vendor_code_override=vc)]
    out: list[dict[str, Any]] = []
    for i, s in enumerate(sizes):
        vc = vendor_code_fn(i, s) if vendor_code_fn else None
        out.append(_row_header_value_map(row, group_id, s, cny_rub_rate, vendor_code_override=vc))
    return out


# WB definedName 的 static 字段名映射到我们用于填值的"逻辑字段名",
# key 是 WB definedName 的 static_<key>_N 里的 <key>
_STATIC_VALUE_BUILDERS = {
    # 无需特殊处理,直接取即可的简单 static 字段在 _build_row_by_col 里按名字匹配
}


def _build_row_by_col(
    row: dict,
    group_id: int,
    size: dict | None,
    cny_rub_rate: float,
    static_map: dict[str, int],
    charc_map: dict[int, int],
    vendor_code_override: str | None = None,
) -> tuple[dict[int, Any], dict[str, Any]]:
    """
    按 WB definedName 权威绑定,生成 {col_idx: value} 要填入的单元格表。
    第二返回值是 __memo 备忘字典(折扣备忘页用)。
    """
    cells: dict[int, Any] = {}
    memo: dict[str, Any] = {}

    # ── 标准字段(static_xxx 在 definedName 里已有绑定的列号)
    def put_static(key: str, val: Any) -> None:
        if val in (None, ""):
            return
        c = static_map.get(key)
        if c:
            cells[c] = val

    # groupID / 团体
    put_static("groupID", group_id)
    # vendorCode / 卖家货号
    vendor = vendor_code_override if vendor_code_override else _str_cell(row.get("vendor_code"))
    put_static("vendorCode", vendor)
    # nmID / WB 商品编号(新建卡填 0)
    psn = row.get("publish_seller_nm_id") or row.get("wb_nm_id") or 0
    try:
        psn_i = int(psn)
    except (TypeError, ValueError):
        psn_i = 0
    put_static("nmID", psn_i)
    # subject / 物品
    put_static("subject", _str_cell(row.get("entity")))
    # photo / 相片(以 ";" 分隔)
    imgs = _collect_image_urls(row)
    if imgs:
        put_static("photo", ";".join(imgs))
    # video / 视频
    vid = _first_video_url(row)
    if vid:
        put_static("video", vid)
    # needKiz / KIZ
    put_static("needKiz", "不需要")
    # weightBrutto / 包装重量(公斤)
    w = row.get("weight")
    try:
        if w is not None and str(w).strip():
            wv = float(w)
            kg = wv / 1000.0 if wv >= 100 else wv
            put_static("weightBrutto", round(float(kg), 3))
    except (TypeError, ValueError):
        pass
    # isAdult / 18+
    put_static("isAdult", "不")
    # kizMarked / 我确认商品已贴标
    put_static("kizMarked", "否")
    # isWholesaleEnabled / 仅限个体工商户和法人使用 —— 默认空

    # ── 单尺码特有:价格(static_price)
    if size is not None:
        pr = _size_price_cny(size, cny_rub_rate)
        if pr:
            try:
                put_static("price", float(pr))
            except (TypeError, ValueError):
                put_static("price", pr)
        # 折扣备忘
        disc = _size_discount_pct(size)
        if disc:
            memo["__discount_pct_memo"] = disc
            fp_cny = size.get("publish_price_cny")
            try:
                if fp_cny is not None:
                    memo["__final_price_cny_memo"] = str(round(float(fp_cny), 2))
            except (TypeError, ValueError):
                pass

    # ── 特征字段(characteristic_<cid>_N 在 definedName 里绑定的列号)
    by_cid = _get_characteristic_values_by_cid(row)

    # WB 全局固定 charcID 的字段——直接从 row 字段填入,不依赖 schema 有没有挂载
    # (这些 charc 在每个类目的模板里都存在)
    title = _str_cell(row.get("title"))
    if title:
        by_cid.setdefault(15000000, title)   # 名称
        by_cid.setdefault(14177451, title)   # 商品全称(fallback)
    brand = _str_cell(row.get("brand"))
    if brand:
        by_cid.setdefault(14177446, brand)   # 品牌
    desc = _str_cell(row.get("description"))
    if desc:
        by_cid.setdefault(14177452, desc)    # 说明书

    if size is not None:
        # 常见 WB 全局 charcID:14177450=产品最小的出库单位(条码), 14177449=俄罗斯尺寸, 14177453=尺寸
        bc = _size_barcode(size)
        if bc:
            by_cid.setdefault(14177450, bc)
        lab = _size_label_ru(size)
        if lab:
            by_cid.setdefault(14177449, lab)
            by_cid.setdefault(14177453, lab)

    # DB 里独立尺寸列兜底(charcID 14177472=包装宽度 等——按需扩,这里用通用 id 检测)
    # 包装宽/长/高 在 schema 里应该有,如果 by_cid 里没有,我们不强塞;WB 模板里这些都是 characteristic_XXX

    for cid, val in by_cid.items():
        col = charc_map.get(cid)
        if not col:
            continue
        if val in (None, ""):
            continue
        cells[col] = val

    return cells, memo


def _fix_column_only_sqref_in_sheet_xml(xml: str) -> str:
    """WB 模板里的 dataValidation sqref 常带整列简写(如 X:X),openpyxl MultiCellRange 解析报错。
    展开为 X1:X1048576 供 openpyxl 吃下,保存时写回 xlsx 还会恢复 WB 认得的格式。"""
    def repl(m: re.Match[str]) -> str:
        col = m.group(1)
        return 'sqref="%s1:%s1048576"' % (col, col)
    return re.sub(r'sqref="([A-Z]+):\1"', repl, xml)


def _load_template_workbook(path: str):
    """按 zipfile 预处理后 load,避免 openpyxl 在 WB 模板 dataValidation 上炸。"""
    from openpyxl import load_workbook
    with zipfile.ZipFile(path, "r") as zf:
        names = zf.namelist()
        parts = {n: zf.read(n) for n in names}
    # 处理所有 worksheet*.xml
    for n in list(parts.keys()):
        if n.startswith("xl/worksheets/sheet") and n.endswith(".xml"):
            try:
                xml = parts[n].decode("utf-8")
            except UnicodeDecodeError:
                continue
            parts[n] = _fix_column_only_sqref_in_sheet_xml(xml).encode("utf-8")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zout:
        for n, b in parts.items():
            zout.writestr(n, b)
    buf.seek(0)
    return load_workbook(buf, data_only=False)


def _resolve_bulk_template_path() -> str | None:
    """兼容旧单模板流程:解析 WB bulk master 单模板路径(只用于无分类目匹配时兜底)。"""
    p = (os.environ.get("WB_BULK_TEMPLATE_XLSX") or "").strip()
    if p and os.path.isfile(p):
        return p
    desktop = os.path.join(os.path.expanduser("~"), "Desktop")
    for name in ("wb_bulk_template.xlsx", "3355.xlsx"):
        cand = os.path.join(desktop, name)
        if os.path.isfile(cand):
            return cand
    return None


def _resolve_bulk_templates_dir() -> str | None:
    """模板库目录路径。每个类目一份 xlsx,文件名是类目中文名(如「汽车配件.xlsx」「专业乐器.xlsx」)。
    - 环境变量 WB_BULK_TEMPLATES_DIR 优先
    - 否则 ~/Desktop/wb_templates/
    """
    d = (os.environ.get("WB_BULK_TEMPLATES_DIR") or "").strip()
    if d and os.path.isdir(d):
        return d
    default = os.path.join(os.path.expanduser("~"), "Desktop", "wb_templates")
    if os.path.isdir(default):
        return default
    return None


def _list_templates_in_dir(dir_path: str) -> dict[str, str]:
    """扫描目录,返回 {类目关键词(文件名去扩展名): 文件全路径}。大小写不敏感。"""
    out: dict[str, str] = {}
    try:
        for f in os.listdir(dir_path):
            if not f.lower().endswith(".xlsx"):
                continue
            if f.startswith("~$"):  # Excel 临时文件
                continue
            base = os.path.splitext(f)[0].strip()
            if not base:
                continue
            full = os.path.join(dir_path, f)
            if os.path.isfile(full):
                out[base] = full
    except OSError:
        pass
    return out


def _match_template_for_subject(entity: str, tpl_by_name: dict[str, str]) -> str | None:
    """根据商品 entity(类目中文名)匹配模板文件。精确优先,否则子串包含。"""
    if not entity:
        return None
    e = str(entity).strip()
    if not e:
        return None
    # 精确匹配
    if e in tpl_by_name:
        return tpl_by_name[e]
    # 去空白
    ek = e.replace(" ", "")
    for k, v in tpl_by_name.items():
        if k.replace(" ", "") == ek:
            return v
    # 子串包含(双向)
    for k, v in tpl_by_name.items():
        kk = k.replace(" ", "")
        if not kk:
            continue
        if kk in ek or ek in kk:
            return v
    return None


def _build_header_col_map(ws, header_row: int = _HEADER_ROW) -> dict[str, int]:
    """row 3 → {中文列名(去空白/换行): 1-based 列号},同名列取首次。"""
    out: dict[str, int] = {}
    max_c = ws.max_column or 0
    for c in range(1, max_c + 1):
        v = ws.cell(header_row, c).value
        if v is None:
            continue
        k = str(v).replace("\n", "").strip()
        if k and k not in out:
            out[k] = c
    return out


def _col_letter_to_index(letter: str) -> int:
    """'A' → 1, 'Z' → 26, 'AA' → 27, 'AK' → 37."""
    s = (letter or "").strip().upper()
    n = 0
    for ch in s:
        if not ("A" <= ch <= "Z"):
            return 0
        n = n * 26 + (ord(ch) - ord("A") + 1)
    return n


def _parse_defined_names_from_template(tpl_path: str) -> tuple[dict[str, int], dict[int, int]]:
    """
    从模板 xl/workbook.xml 解析 WB 官方的 definedName 绑定,返回:
      static_map: {"vendorCode": col_idx, "nmID": col_idx, "subject": col_idx, ...}
      charc_map:  {charcID_int: col_idx}
    WB 后台上传 xlsx 时按 definedName 找列,不看第 3 行的中文列名。
    """
    static_map: dict[str, int] = {}
    charc_map: dict[int, int] = {}
    try:
        with zipfile.ZipFile(tpl_path, "r") as zf:
            xml = zf.read("xl/workbook.xml").decode("utf-8", errors="replace")
    except Exception as e:
        print(f"[wb_bulk_xlsx_export] 读 workbook.xml 失败: {e}", flush=True)
        return static_map, charc_map

    # <definedName name="static_vendorCode_0">项目!$B$3</definedName>
    # <definedName name="characteristic_14177446_1">项目!$F$3</definedName>
    pat = re.compile(
        r'<definedName\s+name="(static_[^"]+|characteristic_\d+_\d+)"\s*>'
        r'[^<]*?\$([A-Z]+)\$\d+'
        r'\s*</definedName>',
        re.IGNORECASE,
    )
    for m in pat.finditer(xml):
        dn_name = m.group(1)
        col_letter = m.group(2)
        col_idx = _col_letter_to_index(col_letter)
        if col_idx <= 0:
            continue
        if dn_name.startswith("static_"):
            # static_vendorCode_0 → key = "vendorCode"
            parts = dn_name.split("_")
            if len(parts) >= 2:
                key = parts[1]
                if key and key not in static_map:
                    static_map[key] = col_idx
        elif dn_name.startswith("characteristic_"):
            parts = dn_name.split("_")
            if len(parts) >= 2:
                try:
                    cid = int(parts[1])
                    if cid > 0 and cid not in charc_map:
                        charc_map[cid] = col_idx
                except ValueError:
                    continue
    return static_map, charc_map


def _wipe_existing_data_rows(ws, start_row: int = _DATA_START_ROW) -> None:
    """清空模板里已有的样例数据(第 5 行起),保留表头/合并格/dataValidation。"""
    max_r = ws.max_row or 0
    max_c = ws.max_column or 0
    if max_r < start_row or max_c <= 0:
        return
    for r in range(start_row, max_r + 1):
        for c in range(1, max_c + 1):
            cell = ws.cell(r, c)
            if cell.value is not None:
                cell.value = None


def build_bulk_xlsx_bytes(rows: list[dict], cny_rub_rate: float = 11.5) -> bytes:
    """
    rows: [ { vendor_code, title, entity, brand, description, images_json,
              charcs_schema_json, catalog_attrs_json, product_specs_kv_json,
              sizes_json, dim_*, weight, subject_id, ... }, ... ]
    返回 xlsx 文件字节。
    必须有 WB bulk master 模板,路径见 _resolve_bulk_template_path;找不到则抛错(WB 只认官方模板)。
    """
    try:
        import openpyxl  # noqa: F401
    except ImportError as e:
        raise RuntimeError("导出 Excel 需要安装 openpyxl:pip install openpyxl") from e

    tpl_path = _resolve_bulk_template_path()
    if not tpl_path:
        raise RuntimeError(
            "未找到 WB bulk 母版模板。请从 WB 卖家后台 /new-goods/bulk/table 下载一份空模板,"
            "保存到桌面命名 wb_bulk_template.xlsx(或 3355.xlsx),或设环境变量 WB_BULK_TEMPLATE_XLSX 指向文件路径"
        )

    # 解析模板 definedName,拿到 WB 权威的 列 ID↔列号 映射
    static_map, charc_map = _parse_defined_names_from_template(tpl_path)
    print(
        f"[wb_bulk_xlsx_export] 使用模板: {tpl_path}  "
        f"(static 字段 {len(static_map)} 个,characteristic 字段 {len(charc_map)} 个)",
        flush=True,
    )
    if not static_map and not charc_map:
        print(
            f"[wb_bulk_xlsx_export] 警告: 未从模板解析到 definedName,回退到列名匹配。模板可能不是 WB 官方格式。",
            flush=True,
        )

    wb = _load_template_workbook(tpl_path)
    if "项目" not in wb.sheetnames:
        raise RuntimeError(
            f"模板 {tpl_path} 格式异常:没有名为「项目」的工作表。请重新从 WB 后台下载模板。"
        )
    ws = wb["项目"]

    # 清掉模板里自带的样例行(如果有)
    _wipe_existing_data_rows(ws, _DATA_START_ROW)

    # 为商品分组: 每个 imt/root 一个 group_id
    group_seq = 0
    imt_to_group: dict[Any, int] = {}

    # 为这一批生成唯一的 vendor_code 前缀(避免使用俄卖家原 vendor_code 造成冲突)
    vendor_prefix: str = ""
    try:
        import wb_db as _wb_db  # type: ignore
        uid_hint = None
        for r in rows or []:
            if isinstance(r, dict) and r.get("_export_user_id"):
                try:
                    uid_hint = int(r["_export_user_id"])
                    break
                except (TypeError, ValueError):
                    pass
        if uid_hint is not None:
            tid, err = _wb_db.excel_task_allocate_id(uid_hint)
            if not err and tid:
                vendor_prefix = str(tid)
    except Exception:
        vendor_prefix = ""
    if not vendor_prefix:
        import datetime as _dt
        vendor_prefix = _dt.datetime.now().strftime("%Y%m%d%H%M%S")

    _seq_box = [0]
    def _next_vendor_code() -> str:
        _seq_box[0] += 1
        return f"{vendor_prefix}_{_seq_box[0]}"

    # 组装:展开多尺码,每行用权威 definedName 映射填列
    ridx = _DATA_START_ROW
    memo_rows: list[dict[str, Any]] = []
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        key = row.get("imt_id") or row.get("root_id") or row.get("nm_id")
        if key not in imt_to_group:
            group_seq += 1
            imt_to_group[key] = group_seq
        gid = imt_to_group[key]

        sizes = _iter_sizes(row)
        size_list: list[dict | None] = sizes if sizes else [None]
        for size in size_list:
            vc = _next_vendor_code()
            cells, memo = _build_row_by_col(
                row, gid, size, cny_rub_rate, static_map, charc_map, vendor_code_override=vc,
            )
            for cidx, val in cells.items():
                if val in (None, ""):
                    continue
                ws.cell(ridx, cidx, val)
            memo_rows.append({
                "vendor_code": vc,
                "title": _str_cell(row.get("title")),
                "size_label": _size_label_ru(size) if size else "",
                "basic_cny": cells.get(static_map.get("price")) if static_map.get("price") else "",
                "discount_pct": memo.get("__discount_pct_memo", ""),
                "final_cny": memo.get("__final_price_cny_memo", ""),
            })
            ridx += 1

    # 注意:不添加额外 Sheet——WB 上传校验 workbook 结构完整性,多加 Sheet 可能被拒。
    # 折扣备忘以日志方式打印(服务端控制台可查),或后续需要时单独导出 CSV。
    if any(r.get("discount_pct") for r in memo_rows):
        print("[wb_bulk_xlsx_export] 折扣备忘(上架后到 WB 后台「价格与折扣」单独设):", flush=True)
        for mr in memo_rows:
            if mr.get("discount_pct"):
                print(
                    f"  vendor={mr['vendor_code']}  size={mr['size_label']}  "
                    f"基础价=¥{mr['basic_cny']}  折扣={mr['discount_pct']}%  折后=¥{mr['final_cny']}",
                    flush=True,
                )

    buf = io.BytesIO()
    wb.save(buf)

    # ── 关键后处理:openpyxl 保存时会重写 workbook.xml 丢失 WB 的 664 条 definedName 绑定。
    # 把原模板的 workbook.xml 覆盖回来(definedName 是 WB 认列用的权威绑定)。
    # sharedStrings / styles 保留 openpyxl 版本以和 sheet1.xml 索引一致。
    try:
        with zipfile.ZipFile(tpl_path, "r") as zf_orig:
            original_workbook_xml = zf_orig.read("xl/workbook.xml")
    except Exception as e:
        print(f"[wb_bulk_xlsx_export] 读原模板 workbook.xml 失败,降级输出: {e}", flush=True)
        return buf.getvalue()

    buf.seek(0)
    with zipfile.ZipFile(buf, "r") as zf_new:
        new_parts = {n: zf_new.read(n) for n in zf_new.namelist()}

    new_parts["xl/workbook.xml"] = original_workbook_xml

    final = io.BytesIO()
    with zipfile.ZipFile(final, "w", zipfile.ZIP_DEFLATED) as zout:
        for n, b in new_parts.items():
            zout.writestr(n, b)
    return final.getvalue()


def build_bulk_xlsx_multi_category(
    rows: list[dict],
    cny_rub_rate: float = 11.5,
) -> tuple[bytes, str, list[dict]]:
    """
    按类目(entity)分组,每组用对应的 WB 模板生成一个 xlsx,打包成 zip 返回。
    返回 (bytes, filename, summary_list)。summary_list 每项 {subject, n_rows, template_path, warning}。
    如果找不到 templates 目录,降级到单模板路径(和 build_bulk_xlsx_bytes 一致)。
    """
    templates_dir = _resolve_bulk_templates_dir()
    summary: list[dict] = []

    if not templates_dir:
        # 降级:单模板
        single = _resolve_bulk_template_path()
        if not single:
            raise RuntimeError(
                "未找到 WB bulk 模板库。请在桌面建一个 wb_templates 文件夹,把各类目的 xlsx 模板放进去"
                "(文件名用类目中文名,如「汽车配件.xlsx」「专业乐器.xlsx」);或设环境变量 "
                "WB_BULK_TEMPLATES_DIR 指向该目录。"
            )
        blob = build_bulk_xlsx_bytes(rows, cny_rub_rate=cny_rub_rate)
        summary.append({
            "subject": "(all)",
            "n_rows": len(rows),
            "template_path": single,
            "warning": "使用单模板(未找到 wb_templates 目录),可能不覆盖全部类目。",
        })
        import time as _t
        fn = f"wb_bulk_{len(rows)}nm_{_t.strftime('%Y%m%d_%H%M%S')}.xlsx"
        return blob, fn, summary

    tpl_by_name = _list_templates_in_dir(templates_dir)
    if not tpl_by_name:
        raise RuntimeError(
            f"模板库目录 {templates_dir} 没有 .xlsx 文件。请把各类目的 WB 模板放进去,文件名用类目中文名。"
        )

    # 按 entity 分组
    groups: dict[str, list[dict]] = {}
    for r in rows or []:
        if not isinstance(r, dict):
            continue
        entity = str(r.get("entity") or "").strip() or "(未知类目)"
        groups.setdefault(entity, []).append(r)

    # 每组找模板 → 生成 xlsx → 写入 zip
    zip_buf = io.BytesIO()
    with zipfile.ZipFile(zip_buf, "w", zipfile.ZIP_DEFLATED) as zout:
        for subject, rs in groups.items():
            tpl = _match_template_for_subject(subject, tpl_by_name)
            if not tpl:
                summary.append({
                    "subject": subject,
                    "n_rows": len(rs),
                    "template_path": "",
                    "warning": (
                        f"找不到匹配的模板文件。请到 WB 后台下载「{subject}」类目空模板,"
                        f"保存到 {templates_dir} 并命名为「{subject}.xlsx」。"
                    ),
                })
                continue
            try:
                blob = _build_bulk_xlsx_with_template(rs, tpl, cny_rub_rate)
            except Exception as e:
                summary.append({
                    "subject": subject, "n_rows": len(rs),
                    "template_path": tpl, "warning": f"生成失败: {e}",
                })
                continue
            # 文件名安全化
            safe = re.sub(r"[\\/:*?\"<>|]+", "_", subject)[:60] or "subject"
            fname = f"wb_bulk_{safe}_{len(rs)}nm.xlsx"
            zout.writestr(fname, blob)
            summary.append({
                "subject": subject, "n_rows": len(rs),
                "template_path": tpl, "warning": "",
            })

    import time as _t
    out_name = f"wb_bulk_{_t.strftime('%Y%m%d_%H%M%S')}.zip"
    return zip_buf.getvalue(), out_name, summary


def _build_bulk_xlsx_with_template(
    rows: list[dict], tpl_path: str, cny_rub_rate: float = 11.5
) -> bytes:
    """给定模板路径,直接用该模板生成 xlsx(共享 build_bulk_xlsx_bytes 主流程,覆盖 tpl_path 解析)。"""
    original_resolver = globals().get("_resolve_bulk_template_path")
    try:
        globals()["_resolve_bulk_template_path"] = lambda: tpl_path
        return build_bulk_xlsx_bytes(rows, cny_rub_rate=cny_rub_rate)
    finally:
        globals()["_resolve_bulk_template_path"] = original_resolver


def build_bulk_xlsx_for_nm_ids(
    nm_ids: list[int], user_id: int, cny_rub_rate: float | None = None
) -> tuple[bytes, int]:
    """
    按登录用户 + nm_ids 拉 user_items + 总表合并数据,生成 xlsx。
    返回 (xlsx_bytes, n_rows_written)。
    """
    import wb_db

    if cny_rub_rate is None:
        try:
            from config import get_cny_rub_rate
            cny_rub_rate = float(get_cny_rub_rate() or 11.5)
        except Exception:
            cny_rub_rate = 11.5

    clean: list[int] = []
    seen_nm: set[int] = set()
    for x in nm_ids or []:
        try:
            n = int(x)
        except (TypeError, ValueError):
            continue
        if n > 0 and n not in seen_nm:
            seen_nm.add(n)
            clean.append(n)
    if not clean:
        return b"", 0

    # 逐条取(数量可控,直接用现成 get_collected_product)
    rows: list[dict] = []
    for nm in clean:
        try:
            r = wb_db.get_collected_product(nm, auth_user_id=int(user_id))
        except Exception:
            r = None
        if isinstance(r, dict):
            rows.append(r)

    if not rows:
        return b"", 0

    return build_bulk_xlsx_bytes(rows, cny_rub_rate=float(cny_rub_rate or 11.5)), len(rows)
