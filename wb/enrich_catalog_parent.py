# -*- coding: utf-8 -*-
"""
把「父类目 id」写回 wb_subject_catalog.json 的 parent_id。

数据来源（可组合）:
1) --probe-object-all
   拉一页根级 object/all，打印首条原始 JSON 的键，便于确认 WB 是否返回父类目字段。
2) --from-mysql（默认与 --catalog 同用）
   从 wb_collected_products 读取已出现的 subject_id -> subject_parent_id（来自 v4 商详 subjectParentId），
   合并进 catalog 中对应节点（仅填充 parent_id 为 null 的项，除非加 --force）。

用法（在 wb 目录）:
  python enrich_catalog_parent.py --catalog wb_subject_catalog_out3/wb_subject_catalog.json --from-mysql
  python enrich_catalog_parent.py --catalog wb_subject_catalog_out3/wb_subject_catalog.json --out wb_subject_catalog_out3_enriched
  python enrich_catalog_parent.py --probe-object-all

Token: 同 fetch 脚本（WB_API_TOKEN 或 wb_config.json）。
"""
from __future__ import annotations

import argparse
import json
import os
import sys

_SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)

import wb_api  # noqa: E402
from fetch_wb_subject_catalog import (  # noqa: E402
    _dict_from_catalog_json,
    _get_token,
    write_catalog_outputs,
)


def _probe_object_all() -> None:
    token = _get_token()
    if not token:
        raise SystemExit("未找到 Token：WB_API_TOKEN 或 wb_config.json")
    r = wb_api.content_object_all(token, parent_id=None, limit=5, offset=0)
    if not r.get("success"):
        raise SystemExit(r.get("error") or "object/all 失败")
    items = r.get("data") or []
    if not items:
        raise SystemExit("object/all 返回空列表")
    first = items[0]
    print("[probe] 首条类目原始键名:", sorted(first.keys()) if isinstance(first, dict) else type(first))
    par = wb_api._object_item_parent_id(first) if isinstance(first, dict) else None
    print("[probe] _object_item_parent_id 解析结果:", par)
    print("[probe] 首条 JSON 示例:\n", json.dumps(first, ensure_ascii=False, indent=2)[:4000])


def _parent_map_from_mysql() -> dict[int, int]:
    from wb_db import TABLE_NAME, _get_conn, init_table

    conn = _get_conn()
    if not conn:
        raise SystemExit("MySQL 未配置或连接失败（wb_config.json 的 db）")
    init_table(conn)
    out: dict[int, int] = {}
    try:
        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT subject_id, MIN(subject_parent_id) AS pid
                FROM `{TABLE_NAME}`
                WHERE subject_id IS NOT NULL AND subject_parent_id IS NOT NULL
                GROUP BY subject_id
                """
            )
            for row in cur.fetchall():
                sid, pid = int(row[0]), int(row[1])
                out[sid] = pid
    finally:
        conn.close()
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description="将父类目 id 合并进 wb_subject_catalog.json")
    ap.add_argument(
        "--catalog",
        default=None,
        help="输入 wb_subject_catalog.json 路径",
    )
    ap.add_argument(
        "--out",
        default=None,
        help="输出目录（默认与 catalog 同目录，覆盖写 catalog 等）",
    )
    ap.add_argument(
        "--from-mysql",
        action="store_true",
        help="从 wb_collected_products 合并 subject_parent_id",
    )
    ap.add_argument(
        "--force",
        action="store_true",
        help="即使已有 parent_id 也用 MySQL 值覆盖",
    )
    ap.add_argument(
        "--probe-object-all",
        action="store_true",
        help="仅探测 object/all 首条是否含父字段",
    )
    args = ap.parse_args()

    if args.probe_object_all:
        _probe_object_all()
        return

    if not args.catalog:
        raise SystemExit("请指定 --catalog，或使用 --probe-object-all")
    cat_path = os.path.abspath(args.catalog)
    if not os.path.isfile(cat_path):
        raise SystemExit(f"找不到文件: {cat_path}")

    out_dir = os.path.abspath(args.out) if args.out else os.path.dirname(cat_path)

    with open(cat_path, "r", encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, dict):
        raise SystemExit("catalog 格式错误")
    nodes = _dict_from_catalog_json(data)
    fetch_mode = str(data.get("fetch_mode") or "root_only")
    translated = bool(data.get("translated"))

    merged = 0
    skipped = 0
    if args.from_mysql:
        pmap = _parent_map_from_mysql()
        print(f"[mysql]  distinct subject_id→parent 条数: {len(pmap)}", flush=True)
        for sid, pid in pmap.items():
            n = nodes.get(sid)
            if not n:
                skipped += 1
                continue
            cur = n.get("parent_id")
            if cur is not None and not args.force:
                skipped += 1
                continue
            n["parent_id"] = pid
            merged += 1
        print(f"[mysql] 已写入 parent_id: {merged}，跳过（无节点或已有父）: {skipped}", flush=True)
    else:
        raise SystemExit("请至少指定 --from-mysql，或使用 --probe-object-all")

    write_catalog_outputs(
        out_dir, nodes, fetch_mode=fetch_mode, translated=translated
    )
    print(f"[done] 输出目录: {out_dir}", flush=True)


if __name__ == "__main__":
    main()
