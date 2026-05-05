# -*- coding: utf-8 -*-
"""card.json 短时内存缓存：同一 nm 在「主图 URL 解析」与「商详参数 card.json」间复用。"""

_MEMO_MAX = 100
_MEMO: dict[str, tuple[dict, str]] = {}


def memo_get(nm_key: str) -> tuple[dict, str] | None:
    return _MEMO.get(nm_key)


def memo_store(nm_key: str, data: dict, url: str) -> None:
    if len(_MEMO) >= _MEMO_MAX:
        try:
            del _MEMO[next(iter(_MEMO))]
        except StopIteration:
            pass
    _MEMO[nm_key] = (data, url)
