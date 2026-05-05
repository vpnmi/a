# -*- coding: utf-8 -*-
"""从 JSON 文件导入 offices 到 MySQL wb_office_catalog（portal data.offices 或顶层 offices 数组）。"""
from __future__ import annotations

import json
import sys
from pathlib import Path


def _load_offices_from_parsed(data: object) -> list | None:
    if isinstance(data, dict):
        d = data.get("data")
        if isinstance(d, dict):
            o = d.get("offices")
            if isinstance(o, list):
                return o
        o2 = data.get("offices")
        if isinstance(o2, list):
            return o2
    return None


def main(argv: list[str] | None = None) -> int:
    args = argv if argv is not None else sys.argv[1:]
    if not args:
        print("用法: python -m wb.import_office_catalog_json <json文件路径>", flush=True)
        return 2
    path = Path(args[0])
    if not path.is_file():
        print(f"文件不存在: {path}", flush=True)
        return 1
    try:
        print(f"正在读取: {path.resolve()}", flush=True)
        raw = path.read_text(encoding="utf-8-sig")
        print(f"已读入 {len(raw)} 字符，正在 json 解析（大文件可能要几十秒）…", flush=True)
        data = json.loads(raw)
        print("解析完成。", flush=True)
    except Exception as e:
        print(f"读取或解析 JSON 失败: {e}", flush=True)
        return 1
    offices = _load_offices_from_parsed(data)
    if not offices:
        print("JSON 中未找到 data.offices 或 offices 数组", flush=True)
        return 1
    print(f"共 {len(offices)} 条 office，正在写入 MySQL（逐条 upsert，可能要几分钟）…", flush=True)
    from wb import wb_db
    from wb.wb_office_region_map import invalidate_office_maps

    n, err = wb_db.upsert_office_catalog_from_api_items(offices)
    if err:
        print(err, flush=True)
        return 1
    invalidate_office_maps()
    print(f"已写入 wb_office_catalog: {n} 条，已刷新内存映射缓存", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
