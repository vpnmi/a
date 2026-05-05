"""配色 + QSS 全局样式。**浅色主题**,对齐千牛白底配色。"""
from __future__ import annotations

# ---- palette (light) ----
PRIMARY        = "#FF6600"   # 千牛橙
PRIMARY_HOVER  = "#FF8533"
PRIMARY_PRESS  = "#E55C00"

BG             = "#ffffff"   # 整窗背景(纯白,跟千牛侧栏一致)
PANEL          = "#f7f8fa"   # 一级面板(很浅的灰,header 下面的 status bar)
CARD           = "#ffffff"   # 二级卡(白底 + 边框)
CARD_HOVER     = "#fff7eb"   # hover 时浅橙
CARD_SELECTED  = "#fff0e0"   # 选中浅橙
BORDER         = "#e6e8eb"   # 浅灰边
SEPARATOR      = "#eef0f3"

TEXT           = "#1f2329"   # 深灰几乎黑
TEXT_DIM       = "#4e5969"
TEXT_MUTED     = "#8a93a6"

SUCCESS        = "#00B42A"
WARN           = "#FF9F1C"
ERROR          = "#F53F3F"
INFO           = "#1677FF"

USER_BUBBLE_BG = "#e8f3ff"   # 买家(浅蓝底)
USER_BUBBLE_FG = "#1565c0"
AI_BUBBLE_BG   = "#e7f7ed"   # AI(浅绿底)
AI_BUBBLE_FG   = "#1f7a3f"
SYS_BUBBLE_BG  = "#f0f1f4"
SYS_BUBBLE_FG  = TEXT_MUTED

WIDTH          = 400
HEADER_H       = 46
TAB_H          = 38
ACTION_H       = 44
REPLY_H_MIN    = 64

# ---- QSS ----

QSS = f"""
* {{
  font-family: "Microsoft YaHei UI", "Segoe UI", "Microsoft YaHei", sans-serif;
  font-size: 13px;
  color: {TEXT};
}}
QWidget#Root {{
  background: {BG};
  border: 1px solid {BORDER};
}}

/* ===== Header ===== */
QFrame#Header {{
  background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
              stop:0 #FF6600, stop:1 #FF8C42);
}}
QLabel#HeaderTitle {{
  color: white;
  font-size: 14px;
  font-weight: 600;
}}
QPushButton#WinBtn {{
  background: transparent;
  color: white;
  border: none;
  font-size: 14px;
  padding: 0 10px;
}}
QPushButton#WinBtn:hover {{
  background: rgba(255, 255, 255, 60);
}}

/* ===== Status bar (under header) ===== */
QFrame#StatusBar {{
  background: {PANEL};
  border-bottom: 1px solid {BORDER};
}}
QLabel#StatusDot[state="off"]   {{ color: {TEXT_MUTED}; }}
QLabel#StatusDot[state="on"]    {{ color: {SUCCESS}; }}
QLabel#StatusDot[state="warn"]  {{ color: {WARN}; }}
QLabel#StatusDot[state="error"] {{ color: {ERROR}; }}
QLabel#SellerChip {{
  background: {CARD};
  color: {TEXT_DIM};
  border: 1px solid {BORDER};
  border-radius: 10px;
  padding: 2px 9px;
  font-size: 11px;
}}

/* ===== Segmented tab bar ===== */
QTabBar::tab {{
  background: {BG};
  color: {TEXT_DIM};
  padding: 8px 14px;
  border: none;
  border-bottom: 2px solid transparent;
  font-size: 12px;
  min-width: 60px;
}}
QTabBar::tab:hover {{
  background: {CARD_HOVER};
  color: {TEXT};
}}
QTabBar::tab:selected {{
  color: {PRIMARY};
  border-bottom: 2px solid {PRIMARY};
  background: {BG};
  font-weight: 600;
}}
QTabWidget::pane {{
  border: none;
  background: {BG};
  border-top: 1px solid {BORDER};
}}
QTabWidget::tab-bar {{
  alignment: left;
}}

/* ===== Buttons ===== */
QPushButton {{
  background: {CARD};
  color: {TEXT};
  border: 1px solid {BORDER};
  border-radius: 6px;
  padding: 6px 12px;
}}
QPushButton:hover {{
  background: {CARD_HOVER};
  border-color: {PRIMARY};
}}
QPushButton:pressed {{
  background: {SEPARATOR};
}}
QPushButton:disabled {{
  background: {SEPARATOR};
  color: {TEXT_MUTED};
  border-color: {BORDER};
}}
QPushButton[primary="true"] {{
  background: {PRIMARY};
  color: white;
  border: none;
  font-weight: 600;
}}
QPushButton[primary="true"]:hover {{ background: {PRIMARY_HOVER}; }}
QPushButton[primary="true"]:pressed {{ background: {PRIMARY_PRESS}; }}
QPushButton[primary="true"]:disabled {{
  background: #ffd3b3;
  color: white;
}}
QPushButton[secondary="true"] {{
  background: transparent;
  border: 1px solid {PRIMARY};
  color: {PRIMARY};
}}
QPushButton[secondary="true"]:hover {{
  background: {CARD_HOVER};
}}
QPushButton[danger="true"] {{
  background: transparent;
  border: 1px solid {ERROR};
  color: {ERROR};
}}
QPushButton[danger="true"]:hover {{
  background: #ffeaea;
}}

/* ===== Inputs ===== */
QLineEdit, QPlainTextEdit, QTextEdit, QComboBox, QSpinBox {{
  background: {CARD};
  color: {TEXT};
  border: 1px solid {BORDER};
  border-radius: 6px;
  padding: 6px 8px;
  selection-background-color: {PRIMARY};
  selection-color: white;
}}
QLineEdit:focus, QPlainTextEdit:focus, QTextEdit:focus, QComboBox:focus, QSpinBox:focus {{
  border: 1px solid {PRIMARY};
}}
QLineEdit:disabled, QPlainTextEdit:disabled, QTextEdit:disabled,
QComboBox:disabled, QSpinBox:disabled {{
  background: {SEPARATOR};
  color: {TEXT_MUTED};
}}
QComboBox::drop-down {{ border: none; }}
QComboBox QAbstractItemView {{
  background: {CARD};
  color: {TEXT};
  border: 1px solid {BORDER};
  selection-background-color: {CARD_HOVER};
  selection-color: {TEXT};
  outline: 0;
}}
QCheckBox {{
  color: {TEXT};
  spacing: 6px;
}}
QCheckBox::indicator {{
  width: 16px; height: 16px;
  border: 1px solid {BORDER};
  border-radius: 4px;
  background: {CARD};
}}
QCheckBox::indicator:checked {{
  background: {PRIMARY};
  border-color: {PRIMARY};
  image: none;
}}
QCheckBox::indicator:hover {{
  border-color: {PRIMARY};
}}

/* ===== Lists ===== */
QListWidget, QTreeWidget {{
  background: {BG};
  color: {TEXT};
  border: none;
  outline: 0;
}}
QListWidget::item {{
  padding: 0;
  border: none;
}}
QListWidget::item:hover {{ background: {CARD_HOVER}; }}
QListWidget::item:selected {{ background: {CARD_SELECTED}; }}

/* ===== Scrollbars ===== */
QScrollBar:vertical {{
  background: transparent;
  width: 8px;
  margin: 4px 2px;
}}
QScrollBar::handle:vertical {{
  background: #d0d3d8;
  border-radius: 4px;
  min-height: 30px;
}}
QScrollBar::handle:vertical:hover {{ background: #b8bcc4; }}
QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
QScrollBar:horizontal {{
  background: transparent;
  height: 8px;
  margin: 2px 4px;
}}
QScrollBar::handle:horizontal {{
  background: #d0d3d8;
  border-radius: 4px;
  min-width: 30px;
}}

/* ===== Misc ===== */
QLabel#SectionTitle {{
  color: {TEXT};
  font-size: 12px;
  font-weight: 600;
}}
QLabel#Muted {{
  color: {TEXT_MUTED};
  font-size: 11px;
}}
QFrame#Sep {{
  background: {SEPARATOR};
  max-height: 1px;
  min-height: 1px;
}}

/* ===== Provider card (settings tab) ===== */
QFrame#ProviderCard {{
  background: {CARD};
  border: 1px solid {BORDER};
  border-radius: 8px;
}}
QFrame#ProviderCard[active="true"] {{
  border-color: {PRIMARY};
  background: {CARD_HOVER};
}}

/* ===== QDialog (popup) ===== */
QDialog {{
  background: {BG};
}}
QMessageBox {{
  background: {BG};
}}
"""


def badge_qss(bg: str, fg: str = "white") -> str:
    """生成一个圆角徽章 inline QSS 片段(给 QLabel 用)。"""
    return (f"background: {bg}; color: {fg}; "
            f"border-radius: 9px; padding: 1px 8px; font-size: 11px;")
