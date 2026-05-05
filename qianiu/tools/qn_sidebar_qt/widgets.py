"""共用小部件:Badge / IconButton / Avatar / SectionTitle 等。"""
from __future__ import annotations

import hashlib
from PySide6.QtCore import Qt, QSize, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPixmap
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QSizePolicy, QWidget

from . import theme as T


# ---------------- Badge ----------------

class Badge(QLabel):
    """圆角小徽章。"""

    def __init__(self, text: str = "", bg: str = T.PRIMARY, fg: str = "white", parent=None):
        super().__init__(text, parent)
        self._bg = bg
        self._fg = fg
        self.setStyleSheet(T.badge_qss(bg, fg))
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setFixedHeight(18)

    def set_color(self, bg: str, fg: str = "white"):
        self._bg, self._fg = bg, fg
        self.setStyleSheet(T.badge_qss(bg, fg))

    def set_kind(self, kind: str):
        """kind: idle_low / idle_mid / idle_high / success / info / warn / error。"""
        m = {
            "idle_low":  T.SUCCESS,
            "idle_mid":  T.WARN,
            "idle_high": T.ERROR,
            "success":   T.SUCCESS,
            "info":      T.INFO,
            "warn":      T.WARN,
            "error":     T.ERROR,
            "muted":     "#3a3a3a",
        }.get(kind, T.PRIMARY)
        self.set_color(m, "white" if kind != "muted" else T.TEXT_DIM)


# ---------------- Avatar ----------------

class Avatar(QLabel):
    """根据 nick 生成的纯色圆形头像(取首字符)。无网络。"""

    PALETTE = ["#FF6B6B", "#FFA94D", "#FFD93D", "#6BCB77", "#4D96FF",
               "#9D4EDD", "#FF6B9D", "#00B4D8", "#F77F00", "#06A77D"]

    def __init__(self, nick: str = "?", size: int = 32, parent=None):
        super().__init__(parent)
        self.setFixedSize(size, size)
        self._size = size
        self.set_nick(nick)

    def set_nick(self, nick: str):
        nick = (nick or "?").strip() or "?"
        h = int(hashlib.md5(nick.encode("utf-8")).hexdigest()[:8], 16)
        color = self.PALETTE[h % len(self.PALETTE)]
        ch = nick[0].upper()
        s = self._size
        pix = QPixmap(s, s)
        pix.fill(Qt.transparent)
        painter = QPainter(pix)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setBrush(QColor(color))
        painter.setPen(Qt.NoPen)
        painter.drawEllipse(0, 0, s, s)
        painter.setPen(QColor("white"))
        f = QFont("Microsoft YaHei UI", int(s * 0.42), QFont.DemiBold)
        painter.setFont(f)
        painter.drawText(pix.rect(), Qt.AlignmentFlag.AlignCenter, ch)
        painter.end()
        self.setPixmap(pix)


# ---------------- IconButton ----------------

class IconButton(QPushButton):
    """带 emoji icon 的小按钮(用于 Header / Action Bar)。"""

    def __init__(self, icon: str, label: str = "", *, primary: bool = False,
                 secondary: bool = False, parent=None):
        text = f"{icon}  {label}" if label else icon
        super().__init__(text, parent)
        self.setCursor(Qt.PointingHandCursor)
        if primary:
            self.setProperty("primary", True)
        if secondary:
            self.setProperty("secondary", True)


# ---------------- Section Title ----------------

class SectionTitle(QLabel):
    def __init__(self, text: str, parent=None):
        super().__init__(text, parent)
        self.setObjectName("SectionTitle")


class HSep(QFrame):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("Sep")
        self.setFrameShape(QFrame.NoFrame)
        self.setFixedHeight(1)


# ---------------- Status Dot ----------------

class StatusDot(QLabel):
    """● 状态指示。state: off / on / warn / error"""

    def __init__(self, text: str = "未启动", state: str = "off", parent=None):
        super().__init__(parent)
        self.setObjectName("StatusDot")
        self._state = state
        self.set_state(state, text)

    def set_state(self, state: str, text: str | None = None):
        self._state = state
        self.setProperty("state", state)
        if text is not None:
            symbol = {"off": "○", "on": "●", "warn": "▲", "error": "■"}.get(state, "●")
            self.setText(f"{symbol} {text}")
        # 触发样式重算
        self.style().unpolish(self)
        self.style().polish(self)


# ---------------- Buyer card row (used in PendingTab) ----------------

class BuyerCard(QFrame):
    """单条待回复买家卡。
       click → 发出 selected(buyer_nick) 信号(交父级 list 处理选中态)。"""

    selected = Signal(str)  # buyer_nick

    def __init__(self, buyer: str, idle_human: str, idle_seconds: int,
                 last_text: str, unread: int = 0, parent=None):
        super().__init__(parent)
        self.buyer = buyer
        self.setCursor(Qt.PointingHandCursor)
        self.setStyleSheet(f"""
            QFrame#BuyerCardRoot {{
                background: {T.CARD};
                border-radius: 8px;
                border: 1px solid transparent;
            }}
            QFrame#BuyerCardRoot:hover {{
                border-color: {T.PRIMARY};
            }}
            QFrame[selected="true"]#BuyerCardRoot {{
                background: {T.CARD_SELECTED};
                border-color: {T.PRIMARY};
            }}
        """)
        self.setObjectName("BuyerCardRoot")

        lay = QHBoxLayout(self)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.setSpacing(10)

        self.avatar = Avatar(buyer, size=36)
        lay.addWidget(self.avatar)

        # 中间:nick + 末条预览
        mid = QWidget()
        mid_lay = QHBoxLayout(mid)
        mid_lay.setContentsMargins(0, 0, 0, 0)
        mid_lay.setSpacing(4)
        col = QWidget()
        col_l = QHBoxLayout(col)
        col_l.setContentsMargins(0, 0, 0, 0)
        # 用 QLabel 堆两行
        from PySide6.QtWidgets import QVBoxLayout
        v = QVBoxLayout()
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(2)
        self.nick_lbl = QLabel(buyer if len(buyer) <= 22 else buyer[:21] + "…")
        f = self.nick_lbl.font(); f.setPointSize(10); f.setBold(True)
        self.nick_lbl.setFont(f)
        v.addWidget(self.nick_lbl)
        preview = (last_text or "(无内容)").replace("\n", " ").strip()
        if len(preview) > 32: preview = preview[:31] + "…"
        self.preview_lbl = QLabel(preview)
        self.preview_lbl.setStyleSheet(f"color: {T.TEXT_MUTED}; font-size: 11px;")
        v.addWidget(self.preview_lbl)
        lay.addLayout(v, 1)

        # 右:idle 徽章 + 未读数
        right = QWidget()
        rv = QHBoxLayout(right)
        rv.setContentsMargins(0, 0, 0, 0)
        rv.setSpacing(4)
        from PySide6.QtWidgets import QVBoxLayout
        rcol = QVBoxLayout()
        rcol.setContentsMargins(0, 0, 0, 0)
        rcol.setSpacing(2)
        rcol.setAlignment(Qt.AlignRight)
        self.idle_badge = Badge(idle_human)
        # idle 颜色等级
        if idle_seconds < 5 * 60:        kind = "idle_low"
        elif idle_seconds < 30 * 60:     kind = "idle_mid"
        else:                            kind = "idle_high"
        self.idle_badge.set_kind(kind)
        rcol.addWidget(self.idle_badge, alignment=Qt.AlignRight)
        if unread > 1:
            uc = Badge(f"{unread}", bg=T.ERROR)
            rcol.addWidget(uc, alignment=Qt.AlignRight)
        else:
            rcol.addStretch(1)
        rv.addLayout(rcol)
        lay.addWidget(right)

    def set_selected(self, sel: bool):
        self.setProperty("selected", sel)
        self.style().unpolish(self)
        self.style().polish(self)

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self.selected.emit(self.buyer)
        super().mousePressEvent(e)
