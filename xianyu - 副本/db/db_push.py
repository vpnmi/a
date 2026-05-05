# 推送消息：仅内存缓存，用于判断消息结果与转聊数据组合，不写数据库（临时一次性数据）
from typing import List, Dict, Optional
import time
import threading

_MAX_PUSH_CACHE = 10000
_push_cache: List[Dict] = []
_push_next_id = 1
_push_lock = threading.Lock()


def insert_push_message(db, raw_message: Optional[str] = None, parsed_message: Optional[str] = None,
                        biz_type: str = 'recv_raw', cookie_id: Optional[str] = None,
                        raw_id: Optional[int] = None) -> Optional[int]:
    """插入一条推送消息到内存缓存。返回 id。"""
    global _push_next_id
    with _push_lock:
        id_ = _push_next_id
        _push_next_id += 1
        received_at = time.time()
        _push_cache.append({
            'id': id_,
            'raw_message': raw_message,
            'parsed_message': parsed_message,
            'biz_type': biz_type,
            'cookie_id': cookie_id,
            'raw_id': raw_id,
            'received_at': received_at,
        })
        while len(_push_cache) > _MAX_PUSH_CACHE:
            _push_cache.pop(0)
        return id_


def get_latest_unlinked_raw_id(db, biz_type: str = 'recv_raw') -> Optional[int]:
    """获取最近一条尚未被解析行关联的原始消息的 id。"""
    with _push_lock:
        linked = {r['raw_id'] for r in _push_cache if r.get('raw_id') is not None}
        candidates = [r['id'] for r in _push_cache if r['biz_type'] == biz_type and r['id'] not in linked]
        return max(candidates) if candidates else None


def _format_received_at(ts: float) -> str:
    try:
        from datetime import datetime
        return datetime.fromtimestamp(ts).strftime('%Y-%m-%d %H:%M:%S')
    except Exception:
        return str(ts)


def get_push_messages(db, limit: int = 100, biz_type: Optional[str] = None,
                      since_id: Optional[int] = None) -> List[Dict]:
    """从内存缓存返回推送消息列表；按 biz_type、since_id 过滤，按 id 倒序。"""
    with _push_lock:
        # 从新到旧（缓存末尾最新）
        rows = list(reversed(_push_cache))
        if since_id is not None:
            rows = [r for r in rows if r['id'] > since_id]
        if biz_type:
            rows = [r for r in rows if r['biz_type'] == biz_type]
        rows = rows[:limit]
        return [
            {
                'id': r['id'],
                'received_at': _format_received_at(r['received_at']),
                'raw_message': r.get('raw_message'),
                'parsed_message': r.get('parsed_message'),
                'biz_type': r['biz_type'],
                'raw_id': r.get('raw_id'),
                'cookie_id': r.get('cookie_id'),
            }
            for r in rows
        ]
