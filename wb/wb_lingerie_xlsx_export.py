# -*- coding: utf-8 -*-
"""
内衣类目 WB 批量表导出：在官方母版 xlsx（含下拉、合并格等）上只写数据区，不自建空表。

母版路径：环境变量 WB_LINGERIE_TEMPLATE_XLSX；未设置则使用「用户桌面/内衣.xlsx」。
openpyxl 无法解析母版里整列 dataValidation（如 sqref=\"X:X\"），加载前在内存中展开为 X1:X1048576。

列名与母版「项目」表第 3 行一致；特征列按 product_specs_kv_json / catalog_attrs_json 的键与表头精确匹配填充。
数据从第 5 行写入（与母版校验区域一致），第 4 行为说明行保留。
"""
from __future__ import annotations

import io
import os
import re
import zipfile
from typing import Any

# 母版「项目」表数据起始行（第 3 行表头、第 4 行字段说明）
_LINGERIE_DATA_START_ROW = 5


def _header_key(name: str) -> str:
    return str(name).replace("\n", "").strip()


def _fix_column_only_sqref_in_sheet_xml(xml: str) -> str:
    """将 sqref=\"COL:COL\" 改为带行号，否则 openpyxl 解析 MultiCellRange 会失败。"""

    def repl(m: re.Match[str]) -> str:
        col = m.group(1)
        return 'sqref="%s1:%s1048576"' % (col, col)

    return re.sub(r'sqref="([A-Z]+):\1"', repl, xml)


def _load_lingerie_template_workbook(path: str):
    from openpyxl import load_workbook

    with zipfile.ZipFile(path, "r") as zf:
        names = zf.namelist()
        parts = {n: zf.read(n) for n in names}
    key = "xl/worksheets/sheet1.xml"
    if key not in parts:
        raise ValueError("母版 xlsx 缺少 xl/worksheets/sheet1.xml")
    xml = parts[key].decode("utf-8")
    parts[key] = _fix_column_only_sqref_in_sheet_xml(xml).encode("utf-8")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zout:
        for n, b in parts.items():
            zout.writestr(n, b)
    buf.seek(0)
    return load_workbook(buf, data_only=False)


def _resolve_lingerie_template_path() -> str:
    p = (os.environ.get("WB_LINGERIE_TEMPLATE_XLSX") or "").strip()
    if not p:
        p = os.path.join(os.path.expanduser("~"), "Desktop", "内衣.xlsx")
    if not os.path.isfile(p):
        raise FileNotFoundError(
            "未找到内衣母版 xlsx。请将官方「内衣」模板保存为 内衣.xlsx 放在桌面，"
            "或设置环境变量 WB_LINGERIE_TEMPLATE_XLSX 为母版完整路径。尝试路径: "
            + p
        )
    return p


def _build_header_col_map(ws, header_row: int = 3) -> dict[str, int]:
    """表头规范化名 -> 列号（1-based），同名列取第一次出现。"""
    out: dict[str, int] = {}
    max_c = ws.max_column or 0
    for c in range(1, max_c + 1):
        v = ws.cell(header_row, c).value
        if v is None:
            continue
        k = _header_key(str(v))
        if k and k not in out:
            out[k] = c
    return out

# 与 c:\Users\li\Desktop\内衣.xlsx 第 3 行表头一致（顺序即列 A..）
LINGERIE_HEADERS: list[str] = [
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
    "我确认商品已贴标\n",
    "商品全称",
    "性别",
    "组成",
    "颜色",
    "产品最小的出库单位",
    "俄罗斯尺寸",
    "尺寸",
    "价格",
    "增值税率",
    "包装中的件数（个）",
    "包装宽度",
    "包装长度",
    "包装高度",
    "带包装重量(g)(克)/产品毛重(g)",
    "无包装重量(g)(克)/产品净重(g)",
    "物体厚度",
    "物体宽度",
    "物体直径",
    "物体长度",
    "物体高度",
    "胸罩带长度",
    "钩子间距",
    "FEACN",
    "ICPU",
    "OZON 商品编号",
    "上部结构",
    "亚麻材料构成",
    "内衣/泳装用途",
    "内衣套装类型",
    "内衣特点",
    "包装",
    "包装代码",
    "口袋类型",
    "吊带用途",
    "图画",
    "夹子材料",
    "套筒类型",
    "季节",
    "最喜欢的主角",
    "模型尺寸",
    "模型特点",
    "每包对数",
    "泳装款式",
    "泳装类型",
    "照片上的模型参数（OG-OT-OB）",
    "照片中模型的高度",
    "物品保养",
    "生产国",
    "用途",
    "睡裙/吊带裙长度",
    "短裤款式",
    "碗",
    "礼物用途",
    "系列",
    "紧身胸衣模型",
    "纽扣类型",
    "编织密度",
    "缰绳",
    "胸罩类型",
    "胸罩钢圈类型",
    "表带宽度",
    "衬里材料",
    "袜子用途",
    "袜子高度",
    "装饰元素",
    "裙子\\连衣裙长度",
    "运动目的",
    "连裤袜/长筒袜类型",
    "造林类型",
    "配套",
    "配送方式",
    "鞋子尺码类型",
    "领口",
    "鲜明的特色",
    "产品材料",
]


def _str_cell(v: Any) -> str:
    if v is None:
        return ""
    if isinstance(v, bool):
        return "是" if v else "否"
    if isinstance(v, (int, float)):
        return str(v)
    s = str(v).strip()
    return s


def _merged_spec_kv(row: dict) -> dict[str, str]:
    out: dict[str, str] = {}

    def ingest(d: Any) -> None:
        if not isinstance(d, dict):
            return
        for k, v in d.items():
            sk = str(k).strip()
            if not sk:
                continue
            if v is None:
                continue
            if isinstance(v, (dict, list)):
                out[sk] = _str_cell(v)
            else:
                out[sk] = _str_cell(v)

    ingest(row.get("catalog_attrs_json"))
    ingest(row.get("product_specs_kv_json"))
    return out


def _collect_image_urls(row: dict, limit: int = 30) -> list[str]:
    urls: list[str] = []
    v = row.get("images_json")
    if isinstance(v, list):
        for it in v:
            if isinstance(it, str) and it.strip():
                urls.append(it.strip())
            elif isinstance(it, dict):
                u = it.get("url") or it.get("big") or it.get("preview") or it.get("image")
                if u and str(u).strip():
                    urls.append(str(u).strip())
    mi = row.get("main_image")
    if isinstance(mi, str) and mi.strip():
        if mi.strip() not in urls:
            urls.insert(0, mi.strip())
    return urls[:limit]


def _first_video_url(row: dict) -> str:
    v = row.get("product_video_json")
    if isinstance(v, list) and v:
        x = v[0]
        if isinstance(x, dict):
            return _str_cell(x.get("url") or x.get("link"))
        if isinstance(x, str):
            return x.strip()
    if isinstance(v, dict):
        return _str_cell(v.get("url") or v.get("link"))
    return ""


def _size_price_rub(s: dict, cny_rub_rate: float) -> str:
    pr = s.get("price") if isinstance(s.get("price"), dict) else {}
    prod = pr.get("product")
    try:
        if prod is not None and float(prod) > 0:
            return str(round(float(prod) / 100.0, 2))
    except (TypeError, ValueError):
        pass
    raw = s.get("publish_price_cny")
    try:
        if raw is not None and cny_rub_rate > 0:
            cny = float(raw)
            if cny > 0:
                return str(round(cny * cny_rub_rate, 2))
    except (TypeError, ValueError):
        pass
    return ""


def _size_tech_ru(s: dict) -> str:
    for k in ("techSize", "tech_size", "wbSize", "wbsize"):
        v = s.get(k)
        if v is not None and str(v).strip():
            return str(v).strip()
    return ""


def _size_label(s: dict) -> str:
    for k in ("name", "origName", "orig_name", "sizeName"):
        v = s.get(k)
        if v is not None and str(v).strip():
            return str(v).strip()
    return _size_tech_ru(s)


def _fill_base_columns(row: dict, cells: list[Any], cny_rub_rate: float) -> None:
    """cells 长度 len(LINGERIE_HEADERS)，按表头顺序。"""
    n = len(LINGERIE_HEADERS)
    for i in range(n):
        cells[i] = ""

    def set_by_header(name: str, value: Any) -> None:
        key = name.replace("\n", "").strip()
        for idx, h in enumerate(LINGERIE_HEADERS):
            if h.replace("\n", "").strip() == key:
                cells[idx] = value
                return

    set_by_header("卖家的文章", _str_cell(row.get("vendor_code")))
    psn = row.get("publish_seller_nm_id")
    if psn is not None and str(psn).strip():
        set_by_header("WB 商品编号", _str_cell(psn))
    set_by_header("名称", _str_cell(row.get("title")))
    set_by_header("物品", _str_cell(row.get("entity")))
    set_by_header("品牌", _str_cell(row.get("brand")))
    set_by_header("说明书", _str_cell(row.get("description")))
    imgs = _collect_image_urls(row)
    if imgs:
        set_by_header("相片", ";".join(imgs))
    set_by_header("视频", _first_video_url(row))
    set_by_header("商品全称", _str_cell(row.get("title")))

    w = row.get("weight")
    try:
        if w is not None and str(w).strip():
            kg = float(w)
            set_by_header("包装重量(公斤)", kg)
            set_by_header("带包装重量(g)(克)/产品毛重(g)", int(round(kg * 1000)))
    except (TypeError, ValueError):
        pass

    for dim_key, header in (
        ("dim_width", "包装宽度"),
        ("dim_length", "包装长度"),
        ("dim_height", "包装高度"),
    ):
        v = row.get(dim_key)
        try:
            if v is not None and str(v).strip():
                set_by_header(header, float(v))
        except (TypeError, ValueError):
            set_by_header(header, _str_cell(v))

    spec = _merged_spec_kv(row)
    for idx, h in enumerate(LINGERIE_HEADERS):
        if cells[idx] not in ("", None):
            continue
        hn = h.replace("\n", "").strip()
        if hn in spec:
            cells[idx] = spec[hn]


def _append_size_columns(
    cells: list[Any], sz: dict | None, cny_rub_rate: float
) -> None:
    if not sz:
        return

    def set_by_header(name: str, value: Any) -> None:
        key = name.replace("\n", "").strip()
        for idx, h in enumerate(LINGERIE_HEADERS):
            if h.replace("\n", "").strip() == key:
                cells[idx] = value
                return

    tr = _size_tech_ru(sz)
    if tr:
        set_by_header("俄罗斯尺寸", tr)
    lab = _size_label(sz)
    if lab:
        set_by_header("尺寸", lab)
    pr = _size_price_rub(sz, cny_rub_rate)
    if pr:
        set_by_header("价格", pr)


def collected_row_to_excel_rows(row: dict, cny_rub_rate: float) -> list[list[Any]]:
    """一条采集记录可能对应多行（每尺码一行），与常见批量表一致。"""
    sizes = row.get("sizes_json")
    rows_out: list[list[Any]] = []
    if isinstance(sizes, list) and sizes:
        for s in sizes:
            if not isinstance(s, dict):
                continue
            cells = [""] * len(LINGERIE_HEADERS)
            _fill_base_columns(row, cells, cny_rub_rate)
            _append_size_columns(cells, s, cny_rub_rate)
            rows_out.append(cells)
    if not rows_out:
        cells = [""] * len(LINGERIE_HEADERS)
        _fill_base_columns(row, cells, cny_rub_rate)
        rows_out.append(cells)
    return rows_out


def build_lingerie_xlsx_bytes(rows: list[dict], cny_rub_rate: float) -> bytes:
    try:
        import openpyxl
    except ImportError as e:
        raise RuntimeError("导出 Excel 需要安装 openpyxl：pip install openpyxl") from e

    _ = openpyxl  # 仅用于确认依赖存在

    path = _resolve_lingerie_template_path()
    wb = _load_lingerie_template_workbook(path)
    if "项目" not in wb.sheetnames:
        raise ValueError("母版中未找到名为「项目」的工作表")
    ws = wb["项目"]
    col_map = _build_header_col_map(ws, header_row=3)

    if ws.max_row >= _LINGERIE_DATA_START_ROW:
        n_del = ws.max_row - (_LINGERIE_DATA_START_ROW - 1)
        if n_del > 0:
            ws.delete_rows(_LINGERIE_DATA_START_ROW, n_del)

    out_lines: list[list[Any]] = []
    for r in rows:
        if not isinstance(r, dict):
            continue
        for line in collected_row_to_excel_rows(r, cny_rub_rate):
            out_lines.append(line)

    for i, cells in enumerate(out_lines):
        row_idx = _LINGERIE_DATA_START_ROW + i
        for j, h in enumerate(LINGERIE_HEADERS):
            col = col_map.get(_header_key(h))
            if col is None:
                continue
            v = cells[j] if j < len(cells) else ""
            if v in ("", None):
                continue
            ws.cell(row_idx, col, v)

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
