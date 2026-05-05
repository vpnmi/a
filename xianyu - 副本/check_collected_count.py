#!/usr/bin/env python3
"""直接查库：采集表 collected_items 条数，用于核对「全部采集」显示是否正确。"""
import os
import sys

_ROOT = os.path.dirname(os.path.abspath(__file__))
os.chdir(_ROOT)
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

# 加载 .env（与主程序一致）
try:
    from dotenv import load_dotenv
    load_dotenv(os.path.join(_ROOT, ".env"))
    load_dotenv(os.path.join(_ROOT, ".env.local"))
except Exception:
    pass

def main():
    host = (os.getenv("DB_HOST") or "127.0.0.1").strip()
    port = int(os.getenv("DB_PORT", "3306"))
    user = (os.getenv("DB_USER") or "").strip()
    password = os.getenv("DB_PASSWORD", "")
    database = (os.getenv("DB_NAME") or "xianyu").strip()
    if not user:
        print("未配置 DB_USER，请在 .env 中设置 DB_HOST、DB_USER、DB_PASSWORD、DB_NAME")
        sys.exit(1)
    try:
        import pymysql
        conn = pymysql.connect(
            host=host, port=port, user=user, password=password, database=database,
            charset="utf8mb4",
        )
    except Exception as e:
        print(f"连接数据库失败: {e}")
        sys.exit(1)
    cur = conn.cursor()
    try:
        # 1) 全表条数（含已删除）
        cur.execute("SELECT COUNT(*) FROM collected_items")
        total = cur.fetchone()[0]
        # 2) 未删除条数（界面「全部采集」应等于此数）
        cur.execute("SELECT COUNT(*) FROM collected_items WHERE is_deleted = 0")
        not_deleted = cur.fetchone()[0]
        print("========== 采集表 collected_items 直接查库结果 ==========")
        print(f"  全表条数（含 is_deleted=1）: {total}")
        print(f"  未删除条数（is_deleted=0）:   {not_deleted}")
        print(f"  → 界面「全部采集」应显示全表: {total}（与删除无关）")
        print("==========================================================")
    finally:
        cur.close()
        conn.close()

if __name__ == "__main__":
    main()
