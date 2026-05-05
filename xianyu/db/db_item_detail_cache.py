# 商品详情缓存：原 item_detail_cache.json 进库
from typing import Dict, Any, List


def _auth_conn(db):
    conn, cursor, ex = db.get_auth_connection()
    return conn, cursor, ex


def get_all_item_detail_cache(db) -> Dict[str, Dict[str, Any]]:
    """返回 { item_id: { browseCnt, soldCnt, wantCnt, collectCnt, quantity, updated_at } }。"""
    with db.lock:
        try:
            conn, cursor, ex = _auth_conn(db)
            ex(cursor, "SELECT item_id, browse_cnt, sold_cnt, want_cnt, collect_cnt, quantity, updated_at FROM item_detail_cache")
            out = {}
            for row in (cursor.fetchall() or []):
                iid = str(row[0] or "").strip()
                if not iid:
                    continue
                entry = {}
                if row[1] is not None:
                    entry["browseCnt"] = row[1]
                if row[2] is not None:
                    entry["soldCnt"] = row[2]
                if row[3] is not None:
                    entry["wantCnt"] = row[3]
                if row[4] is not None:
                    entry["collectCnt"] = row[4]
                if row[5] is not None:
                    entry["quantity"] = row[5]
                if row[6] is not None:
                    entry["updated_at"] = str(row[6])
                out[iid] = entry
            return out
        except Exception:
            return {}


def set_item_detail_cache(db, item_id: str, detail: Dict[str, Any]) -> bool:
    """写入单条商品详情缓存。detail 含 browseCnt, soldCnt, wantCnt, collectCnt, quantity 等。"""
    item_id = str(item_id or "").strip()
    if not item_id or not detail:
        return False
    browse = detail.get("browseCnt")
    sold = detail.get("soldCnt")
    want = detail.get("wantCnt")
    collect = detail.get("collectCnt")
    quantity = detail.get("quantity")
    with db.lock:
        conn = None
        try:
            conn, cursor, ex = _auth_conn(db)
            ex(cursor, """
                INSERT INTO item_detail_cache (item_id, browse_cnt, sold_cnt, want_cnt, collect_cnt, quantity)
                VALUES (?, ?, ?, ?, ?, ?)
                ON DUPLICATE KEY UPDATE
                browse_cnt = VALUES(browse_cnt), sold_cnt = VALUES(sold_cnt), want_cnt = VALUES(want_cnt),
                collect_cnt = VALUES(collect_cnt), quantity = VALUES(quantity)
            """, (item_id, browse, sold, want, collect, quantity))
            conn.commit()
            return True
        except Exception:
            if conn:
                conn.rollback()
            return False
