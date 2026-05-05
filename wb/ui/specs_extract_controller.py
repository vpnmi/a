# -*- coding: utf-8 -*-
"""商详「特征/参数」采集队列：仅通过 HTTP card.json 写入 product_specs_kv。"""

from __future__ import annotations

from PyQt6.QtCore import QObject, QTimer

try:
    from ..services.card_map import fetch_specs_kv_via_card_json_http
except ImportError:
    from services.card_map import fetch_specs_kv_via_card_json_http


def _import_update_product_specs_kv():
    try:
        from wb_db import update_product_specs_kv
        return update_product_specs_kv
    except ImportError:
        try:
            from ..wb_db import update_product_specs_kv
            return update_product_specs_kv
        except ImportError:
            from wb.wb_db import update_product_specs_kv  # type: ignore
            return update_product_specs_kv


class WbSpecsExtractController(QObject):
    """每 nm 排队：HTTP card.json → update_product_specs_kv。"""

    def __init__(self, parent: QObject | None = None):
        super().__init__(parent)
        self._queue: list[str] = []
        self._busy = False
        self._seen_batch: set[str] = set()

    def reset_session(self) -> None:
        """新一次「拉详情」任务开始时清空队列。"""
        self._queue.clear()
        self._seen_batch.clear()

    def enqueue(self, nm_id: str) -> None:
        s = str(nm_id).strip()
        if not s.isdigit():
            return
        if s in self._seen_batch:
            return
        self._seen_batch.add(s)
        self._queue.append(s)
        self._process_next()

    def _process_next(self) -> None:
        if self._busy:
            return
        if not self._queue:
            return
        nm = self._queue.pop(0)
        self._busy = True
        update_product_specs_kv = _import_update_product_specs_kv()
        try:
            kv, src, c_raw, u_raw = fetch_specs_kv_via_card_json_http(nm)
            if kv or c_raw or u_raw:
                if update_product_specs_kv(
                    int(nm),
                    kv,
                    card_create_date_raw=c_raw,
                    card_update_date_raw=u_raw,
                ):
                    extra = ""
                    if c_raw or u_raw:
                        extra = f" | card 时间 create={c_raw or '-'} update={u_raw or '-'}"
                    print(
                        f"[WB 商详参数] nm_id={nm} 已由 card.json 写入 {len(kv)} 条（{src}）{extra}",
                        flush=True,
                    )
                else:
                    print(
                        f"[WB 商详参数] nm_id={nm} card.json 已解析 {len(kv)} 条，但数据库未更新",
                        flush=True,
                    )
                self._finish_one()
                return
            print(
                f"[WB 商详参数] nm_id={nm} card.json 未取到属性，已跳过",
                flush=True,
            )
        except Exception as e:
            print(f"[WB 商详参数] nm_id={nm} card.json 解析失败，已跳过: {e}", flush=True)
        self._finish_one()

    def _finish_one(self) -> None:
        self._busy = False
        QTimer.singleShot(80, self._process_next)
