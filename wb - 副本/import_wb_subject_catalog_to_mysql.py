# -*- coding: utf-8 -*-
"""
将 wb_subject_catalog.json（含 nodes[]）导入 MySQL 表 wb_subject_nodes。

JSON 结构示例：
  { "nodes": [ { "id", "parent_id", "name_ru", "name_zh", "parent_name_ru", "parent_name_zh" }, ... ] }

用法（在 wb 目录）:
  python import_wb_subject_catalog_to_mysql.py
  python import_wb_subject_catalog_to_mysql.py --json wb_subject_catalog_deepseek_zh/wb_subject_catalog.json
  python import_wb_subject_catalog_to_mysql.py --dry-run

依赖: pymysql；数据库配置见 wb_config.json 的 db。
先执行: mysql ... < sql/wb_subject_nodes.sql  （或由本脚本 --init-table 自动建表）
"""
from __future__ import annotations

import argparse
import json
import os
import sys

_SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)

from wb_db import _get_conn  # noqa: E402


def _load_nodes(path: str) -> list[dict]:
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
    nodes = data.get("nodes")
    if not isinstance(nodes, list):
        raise SystemExit("JSON 中缺少 nodes 数组")
    return nodes


def _ensure_table(conn) -> None:
    sql = """
    CREATE TABLE IF NOT EXISTS `wb_subject_nodes` (
      `id` int NOT NULL COMMENT 'WB subjectId',
      `parent_id` int DEFAULT NULL COMMENT '父类目 id',
      `name_ru` varchar(1024) DEFAULT NULL,
      `name_zh` varchar(512) DEFAULT NULL,
      `parent_name_ru` varchar(1024) DEFAULT NULL,
      `parent_name_zh` varchar(512) DEFAULT NULL,
      `updated_at` timestamp NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
      PRIMARY KEY (`id`),
      KEY `idx_parent_id` (`parent_id`)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """
    with conn.cursor() as cur:
        cur.execute(sql)
    conn.commit()


def _row_from_node(n: dict) -> tuple:
    sid = n.get("id")
    if sid is None:
        raise ValueError("node 缺少 id")
    pid = n.get("parent_id")
    return (
        int(sid),
        int(pid) if pid is not None and pid != "" else None,
        (n.get("name_ru") or None) and str(n.get("name_ru"))[:1024],
        (n.get("name_zh") or None) and str(n.get("name_zh"))[:512],
        (n.get("parent_name_ru") or None) and str(n.get("parent_name_ru"))[:1024],
        (n.get("parent_name_zh") or None) and str(n.get("parent_name_zh"))[:512],
    )


def main() -> None:
    ap = argparse.ArgumentParser(description="wb_subject_catalog.json → MySQL wb_subject_nodes")
    ap.add_argument(
        "--json",
        default=os.path.join(_SCRIPT_DIR, "wb_subject_catalog_deepseek_zh", "wb_subject_catalog.json"),
        help="catalog JSON 路径",
    )
    ap.add_argument("--dry-run", action="store_true", help="只解析并统计，不写库")
    ap.add_argument("--init-table", action="store_true", help="若表不存在则创建（等价于执行 sql/wb_subject_nodes.sql）")
    ap.add_argument("--batch", type=int, default=500, help="每批 executemany 条数")
    args = ap.parse_args()

    path = args.json
    if not os.path.isfile(path):
        raise SystemExit(f"文件不存在: {path}")

    nodes = _load_nodes(path)
    rows = []
    for n in nodes:
        if not isinstance(n, dict):
            continue
        try:
            rows.append(_row_from_node(n))
        except (ValueError, TypeError) as e:
            print(f"[skip] 无效节点: {e}", flush=True)

    print(f"[info] nodes 条数: {len(nodes)}，有效行: {len(rows)}", flush=True)
    if args.dry_run:
        return

    conn = _get_conn()
    if not conn:
        raise SystemExit("MySQL 未配置或连接失败：请检查 wb_config.json 的 db（host/database/user/password）")

    try:
        if args.init_table:
            _ensure_table(conn)
        upsert = """
        INSERT INTO `wb_subject_nodes`
          (`id`, `parent_id`, `name_ru`, `name_zh`, `parent_name_ru`, `parent_name_zh`)
        VALUES (%s, %s, %s, %s, %s, %s)
        ON DUPLICATE KEY UPDATE
          `parent_id` = VALUES(`parent_id`),
          `name_ru` = VALUES(`name_ru`),
          `name_zh` = VALUES(`name_zh`),
          `parent_name_ru` = VALUES(`parent_name_ru`),
          `parent_name_zh` = VALUES(`parent_name_zh`)
        """
        with conn.cursor() as cur:
            for i in range(0, len(rows), args.batch):
                chunk = rows[i : i + args.batch]
                cur.executemany(upsert, chunk)
        conn.commit()
        print("[ok] 已写入 wb_subject_nodes（INSERT … ON DUPLICATE KEY UPDATE）", flush=True)
    finally:
        conn.close()


if __name__ == "__main__":
    main()
