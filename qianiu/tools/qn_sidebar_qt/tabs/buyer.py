"""客户画像 Tab — 实时 UIA 抓"客户信息 panel"。
依赖:用户在千牛上选中了某个买家(panel 才会显示)。
"""
from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtWidgets import (
    QFrame, QHBoxLayout, QLabel, QPushButton, QScrollArea,
    QVBoxLayout, QWidget,
)

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from .. import theme as T
from ..widgets import Avatar, Badge


class _ScanWorker(QThread):
    finished_ok = Signal(dict)
    finished_err = Signal(str)

    def run(self):
        try:
            from qn_buyer_panel import parse_buyer_panel_uia
            data = parse_buyer_panel_uia()
            self.finished_ok.emit(data or {})
        except Exception as e:
            self.finished_err.emit(f"{type(e).__name__}: {e}")


class BuyerTab(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._worker: _ScanWorker | None = None

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        # ---- toolbar ----
        bar = QFrame()
        bar.setStyleSheet(f"background: {T.PANEL};")
        bl = QHBoxLayout(bar)
        bl.setContentsMargins(10, 8, 10, 8)
        title = QLabel("👤 当前选中买家")
        f = title.font(); f.setBold(True); f.setPointSize(10)
        title.setFont(f)
        bl.addWidget(title)
        bl.addStretch(1)
        self.scan_btn = QPushButton("📡 抓取")
        self.scan_btn.setProperty("primary", True)
        self.scan_btn.setCursor(Qt.PointingHandCursor)
        self.scan_btn.clicked.connect(self._scan)
        bl.addWidget(self.scan_btn)
        outer.addWidget(bar)

        self.hint = QLabel("点 [抓取] 从千牛 ChatView 实时抓买家画像 + 历史订单")
        self.hint.setAlignment(Qt.AlignCenter)
        self.hint.setStyleSheet(f"color: {T.TEXT_MUTED}; padding: 10px;")
        self.hint.setWordWrap(True)
        outer.addWidget(self.hint)

        # ---- scroll content ----
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroll.setStyleSheet(f"background: {T.BG};")

        self.content = QWidget()
        self.content.setStyleSheet(f"background: {T.BG};")
        self.content_lay = QVBoxLayout(self.content)
        self.content_lay.setContentsMargins(10, 6, 10, 10)
        self.content_lay.setSpacing(8)
        self.content_lay.addStretch(1)
        self.scroll.setWidget(self.content)
        outer.addWidget(self.scroll, 1)

    def _scan(self):
        if self._worker and self._worker.isRunning():
            return
        self.hint.setText("📡 抓取中…")
        self.hint.setStyleSheet(f"color: {T.INFO}; padding: 10px;")
        self.scan_btn.setEnabled(False)
        self._worker = _ScanWorker()
        self._worker.finished_ok.connect(self._on_data)
        self._worker.finished_err.connect(self._on_err)
        self._worker.start()

    def _clear_content(self):
        while self.content_lay.count() > 0:
            it = self.content_lay.takeAt(0)
            w = it.widget()
            if w: w.deleteLater()

    def _on_data(self, data: dict):
        self.scan_btn.setEnabled(True)
        self._clear_content()

        if not data:
            self.hint.setText("⚠ ChatView 没找到 / 没选中买家")
            self.hint.setStyleSheet(f"color: {T.WARN}; padding: 10px;")
            self.content_lay.addStretch(1)
            return
        if data.get("error"):
            self.hint.setText(f"⚠ {data['error']}")
            self.hint.setStyleSheet(f"color: {T.WARN}; padding: 10px;")
            self.content_lay.addStretch(1)
            return

        self.hint.setText("✅ 抓取完成")
        self.hint.setStyleSheet(f"color: {T.SUCCESS}; padding: 10px;")

        # ---- 头像 + 昵称 + 标签 ----
        head = QFrame()
        head.setStyleSheet(f"background: {T.CARD}; border-radius: 8px;")
        hl = QHBoxLayout(head)
        hl.setContentsMargins(10, 10, 10, 10)
        nick = data.get("buyer_nick") or "(未知)"
        hl.addWidget(Avatar(nick, size=44))
        col = QVBoxLayout()
        col.setSpacing(2)
        nick_lbl = QLabel(nick)
        f = nick_lbl.font(); f.setBold(True); f.setPointSize(11)
        nick_lbl.setFont(f)
        col.addWidget(nick_lbl)
        # tag 行
        tags = QHBoxLayout()
        tags.setSpacing(4)
        if data.get("vip_level"):
            b = Badge(f"⭐ {data['vip_level']}"); b.set_kind("warn"); tags.addWidget(b)
        if data.get("is_member"):
            b = Badge("会员"); b.set_kind("info"); tags.addWidget(b)
        if data.get("is_fan"):
            b = Badge("粉丝"); b.set_kind("success"); tags.addWidget(b)
        if data.get("is_new_customer"):
            b = Badge("新客"); b.set_kind("error"); tags.addWidget(b)
        if data.get("credit_score") is not None:
            b = Badge(f"信用 {data['credit_score']}"); b.set_kind("muted"); tags.addWidget(b)
        if data.get("good_rate"):
            b = Badge(f"好评 {data['good_rate']}"); b.set_kind("muted"); tags.addWidget(b)
        tags.addStretch(1)
        col.addLayout(tags)
        hl.addLayout(col, 1)
        self.content_lay.addWidget(head)

        # ---- 咨询数 / 足迹数 ----
        meta = QHBoxLayout()
        ac = data.get("asking_count", 0)
        fp = len(data.get("footprint_items", []))
        meta_lbl = QLabel(f"💬 咨询 {ac} 件   · 👣 足迹 {fp} 件")
        meta_lbl.setStyleSheet(f"color: {T.TEXT_DIM}; padding: 0 4px; font-size: 11px;")
        meta.addWidget(meta_lbl)
        meta.addStretch(1)
        meta_w = QWidget()
        meta_w.setLayout(meta)
        self.content_lay.addWidget(meta_w)

        # ---- 订单列表 ----
        orders = data.get("orders", [])
        title = QLabel(f"📦 订单 ({len(orders)})")
        f = title.font(); f.setBold(True); f.setPointSize(10)
        title.setFont(f)
        title.setStyleSheet(f"padding: 4px 4px 0;")
        self.content_lay.addWidget(title)

        if not orders:
            empty = QLabel("(无订单)")
            empty.setStyleSheet(f"color: {T.TEXT_MUTED}; padding: 8px;")
            self.content_lay.addWidget(empty)
        else:
            for o in orders:
                self.content_lay.addWidget(self._order_card(o))

        self.content_lay.addStretch(1)

    def _order_card(self, o: dict) -> QFrame:
        card = QFrame()
        card.setStyleSheet(f"background: {T.CARD}; border-radius: 8px;")
        v = QVBoxLayout(card)
        v.setContentsMargins(10, 8, 10, 8)
        v.setSpacing(3)

        top = QHBoxLayout()
        oid = QLabel(f"#{o.get('order_id', '?')}")
        oid.setStyleSheet(f"color: {T.TEXT_DIM}; font-family: 'Consolas'; font-size: 11px;")
        top.addWidget(oid)
        top.addStretch(1)
        if o.get("status"):
            b = Badge(o["status"]); b.set_kind("warn")
            top.addWidget(b)
        if o.get("total_price") is not None:
            p = QLabel(f"¥ {o['total_price']}")
            p.setStyleSheet(f"color: {T.PRIMARY}; font-weight: 600;")
            top.addWidget(p)
        v.addLayout(top)

        if o.get("paid_at"):
            t = QLabel(f"⏱ {o['paid_at']} 付款")
            t.setStyleSheet(f"color: {T.TEXT_MUTED}; font-size: 11px;")
            v.addWidget(t)

        for s in o.get("sub_orders", []):
            line = QLabel()
            txt = "  · " + (s.get("item_title") or "")[:30]
            if s.get("sku_text"): txt += f"  [{s['sku_text']}]"
            if s.get("qty"): txt += f"  ×{s['qty']}"
            line.setText(txt)
            line.setStyleSheet(f"color: {T.TEXT_DIM}; font-size: 11px;")
            line.setWordWrap(True)
            v.addWidget(line)

        if o.get("shipping_addr_masked"):
            addr = QLabel(f"📍 {o['shipping_addr_masked']}")
            addr.setStyleSheet(f"color: {T.TEXT_MUTED}; font-size: 11px;")
            addr.setWordWrap(True)
            v.addWidget(addr)
        return card

    def _on_err(self, msg: str):
        self.scan_btn.setEnabled(True)
        self.hint.setText(f"❌ {msg}")
        self.hint.setStyleSheet(f"color: {T.ERROR}; padding: 10px;")
