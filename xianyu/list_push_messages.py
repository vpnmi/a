#!/usr/bin/env python3
"""查看 push_messages 表入库数据：条数、按 biz_type 统计、最近几条摘要。"""
import os
import sys
import json

# 确保能导入 db_manager（工作目录为项目根）
script_dir = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, script_dir)
os.chdir(script_dir)

# 与主程序一致：加载 .env，使 DB_PATH 指向主程序使用的库（如 /app/data/xianyu_data.db -> C:\app\data\xianyu_data.db）
try:
    from dotenv import load_dotenv
    load_dotenv(os.path.join(script_dir, ".env"))
except Exception:
    pass

def main():
    from db import db_manager
    # 打印当前使用的数据库路径，便于确认
    print("当前数据库路径: %s" % (getattr(db_manager, "db_path", "?") or "?"))
    limit = 500
    rows = db_manager.get_push_messages(limit=limit)
    total = len(rows)
    if total == 0:
        print("push_messages 表暂无数据。")
        return
    # 按 biz_type 统计
    by_type = {}
    for r in rows:
        t = r.get("biz_type") or "null"
        by_type[t] = by_type.get(t, 0) + 1
    print("=== push_messages 入库统计（最近 %d 条）===" % total)
    print("biz_type 分布:")
    for t, cnt in sorted(by_type.items(), key=lambda x: -x[1]):
        print("  %s: %d" % (t, cnt))
    # 最近几条摘要
    print("\n最近 10 条摘要:")
    for r in rows[:10]:
        raw_len = len((r.get("raw_message") or "") or "")
        parsed = r.get("parsed_message")
        parsed_preview = ""
        if parsed:
            try:
                p = json.loads(parsed) if isinstance(parsed, str) else parsed
                if isinstance(p, dict):
                    parsed_preview = " | ".join("%s=%s" % (k, str(v)[:30]) for k, v in list(p.items())[:5])
                else:
                    parsed_preview = str(p)[:80]
            except Exception:
                parsed_preview = (parsed[:80] + "..." if len(str(parsed)) > 80 else str(parsed))
        print("  id=%s received_at=%s biz_type=%s raw_len=%s raw_id=%s" % (
            r.get("id"), r.get("received_at"), r.get("biz_type"), raw_len, r.get("raw_id")))
        if parsed_preview:
            print("    parsed: %s" % (parsed_preview[:200] + "..." if len(parsed_preview) > 200 else parsed_preview))
    # recv_raw 条数（即「推送原始」入库数，含被心跳过滤前就进队列的需看前端是否全推）
    recv_raw_rows = db_manager.get_push_messages(limit=limit * 2, biz_type="recv_raw")
    print("\n最近 recv_raw 条数: %d（原始推送入库数）" % len(recv_raw_rows))

if __name__ == "__main__":
    main()
