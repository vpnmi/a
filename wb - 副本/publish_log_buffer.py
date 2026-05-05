# -*- coding: utf-8 -*-
"""
发布过程 [wb_publish] 日志的内存环形缓冲，供 Web 端低频轮询（无 WebSocket、不写库）。
单进程、固定条数，超出丢弃最旧。
"""
from __future__ import annotations

import threading
from collections import deque

_MAX_LINES = 400
_lock = threading.Lock()
_buffer: deque[tuple[int, str]] = deque(maxlen=_MAX_LINES)
_seq = 0


def clear() -> None:
    global _seq
    with _lock:
        _buffer.clear()
        _seq = 0


def append(message: str) -> None:
    """每条 _publish_log 记一行（过长截断）。"""
    global _seq
    one = " ".join((message or "").split())
    if len(one) > 2000:
        one = one[:1997] + "…"
    if not one:
        return
    with _lock:
        _seq += 1
        _buffer.append((_seq, one))


def fetch_after(after_seq: int) -> tuple[list[dict], int]:
    """返回 (新行列表 [{seq, line}, ...], 当前最大 seq)。"""
    try:
        lo = int(after_seq)
    except (TypeError, ValueError):
        lo = 0
    with _lock:
        items = [{"seq": int(s), "line": t} for s, t in _buffer if s > lo]
        mx = int(_seq)
    return items, mx
