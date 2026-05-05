# -*- coding: utf-8 -*-
"""清空 wb_office_catalog 后从 JSON/txt 重新导入（顶层 offices 或 data.offices）。"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(
        description="TRUNCATE wb_office_catalog，再执行与 import_office_catalog_json 相同的导入"
    )
    p.add_argument("json_path", type=Path, help="含 offices 数组的 JSON 文件路径")
    p.add_argument(
        "--yes",
        action="store_true",
        help="确认清空表并导入",
    )
    args = p.parse_args(argv if argv is not None else sys.argv[1:])
    if not args.yes:
        print("将 TRUNCATE wb_office_catalog 后导入文件。请加 --yes 执行。", flush=True)
        return 2
    path = args.json_path
    if not path.is_file():
        print(f"文件不存在: {path}", flush=True)
        return 1
    from wb import wb_db

    ok, err = wb_db.truncate_office_catalog()
    if not ok:
        print(f"清空失败: {err}", flush=True)
        return 1
    from wb.import_office_catalog_json import main as import_main

    return import_main([str(path.resolve())])


if __name__ == "__main__":
    raise SystemExit(main())
