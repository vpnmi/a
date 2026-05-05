# 详情拉取记录：原 detail_pull_records.json 进库
from typing import List
from datetime import datetime, timezone, timedelta


def _auth_conn(db):
    conn, cursor, ex = db.get_auth_connection()
    return conn, cursor, ex


def get_detail_pull_records(db) -> dict:
    """返回 { item_id: [ "YYYY-MM-DD HH:MM:SS", ... ] }。"""
    with db.lock:
        try:
            conn, cursor, ex = _auth_conn(db)
            ex(cursor, "SELECT item_id, pulled_at FROM detail_pull_records ORDER BY item_id, pulled_at")
            out = {}
            for row in (cursor.fetchall() or []):
                iid = str(row[0] or "").strip()
                if not iid:
                    continue
                ts = row[1]
                if ts is None:
                    continue
                if isinstance(ts, datetime):
                    ts = ts.strftime("%Y-%m-%d %H:%M:%S")
                else:
                    ts = str(ts)
                if iid not in out:
                    out[iid] = []
                out[iid].append(ts)
            return out
        except Exception:
            return {}


def add_detail_pull_record(db, item_id: str, pulled_at: str = None) -> bool:
    """记录一次拉取。pulled_at 默认当前北京时间。"""
    item_id = str(item_id or "").strip()
    if not item_id:
        return False
    if not pulled_at:
        beijing = timedelta(hours=8)
        pulled_at = (datetime.now(timezone.utc) + beijing).strftime("%Y-%m-%d %H:%M:%S")
    with db.lock:
        conn = None
        try:
            conn, cursor, ex = _auth_conn(db)
            ex(cursor, "INSERT INTO detail_pull_records (item_id, pulled_at) VALUES (?, ?)", (item_id, pulled_at))
            conn.commit()
            return True
        except Exception:
            if conn:
                conn.rollback()
            return False
