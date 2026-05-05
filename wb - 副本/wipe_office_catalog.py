# -*- coding: utf-8 -*-
"""清空 MySQL wb_office_catalog（去掉误导入的 pp 自提点等），并刷新内存 office 映射。

重新写入「仓库/分拣」类网点请二选一：
  - 设置里「拉取备选 office」（会写 offices + warehouses）；
  - 或仅导入分拣 JSON：python -m wb.import_office_catalog_json <fenjian.json>
    再 python -m wb.import_office_catalog_json <ck.json>

不清空 wb_warehouse_catalog；卖家 wh 映射请用「拉取已绑定仓库」。
"""
from __future__ import annotations

import argparse
import sys


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="TRUNCATE wb_office_catalog 并 invalidate 映射缓存")
    p.add_argument(
        "--yes",
        action="store_true",
        help="跳过确认，直接执行",
    )
    args = p.parse_args(argv if argv is not None else sys.argv[1:])
    if not args.yes:
        print("将 TRUNCATE 表 wb_office_catalog（不可恢复）。加 --yes 执行。", flush=True)
        return 2
    from wb import wb_db

    ok, err = wb_db.truncate_office_catalog()
    if not ok:
        print(f"失败: {err}", flush=True)
        return 1
    print("完成。请重新导入分拣/仓库类 JSON 或在设置里拉取备选 office。", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
