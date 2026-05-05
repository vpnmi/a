"""设置 Tab。
- 卖家信息(只读)
- AI 总开关 (per-shop) + AI provider 管理(全局)
- FastGPT 后台快捷入口(浏览器跳)
- 速率参数 + buyer_map
"""
from __future__ import annotations

import sys
import urllib.error
import urllib.request
import webbrowser
from pathlib import Path

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QButtonGroup, QCheckBox, QComboBox, QFileDialog, QFrame, QHBoxLayout, QInputDialog,
    QLabel, QLineEdit, QMessageBox, QPushButton, QRadioButton, QScrollArea, QSpinBox,
    QVBoxLayout, QWidget,
)

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from .. import config as cfg
from .. import theme as T
from ..dialogs.provider import ProviderDialog


FASTGPT_BASE = "https://kf.tejiaapi.com"


class _FastGPTPingWorker(QThread):
    done = Signal(bool, str)

    def run(self):
        try:
            req = urllib.request.Request(
                f"{FASTGPT_BASE}/api/common/system/getInitData",
                headers={"User-Agent": "qn-sidebar/1.0"},
            )
            with urllib.request.urlopen(req, timeout=5) as r:
                self.done.emit(r.status == 200, "运行中" if r.status == 200 else f"HTTP {r.status}")
        except urllib.error.URLError as e:
            self.done.emit(False, f"未运行 ({e.reason})" if hasattr(e, 'reason') else "未运行")
        except Exception as e:
            self.done.emit(False, f"{type(e).__name__}: {e}")


class SettingsTab(QWidget):
    ai_toggled = Signal(bool)        # 兼容 — emit (mode != "off")
    ai_mode_changed = Signal(str)    # 新:emit "auto"/"semi"/"smart"/"off"
    cookie_changed = Signal()
    provider_changed = Signal()

    def __init__(self, store, shop: str, tb_id: str, parent=None):
        super().__init__(parent)
        self.store = store
        self.shop = shop
        self.tb_id = tb_id

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setStyleSheet(f"background: {T.BG};")

        host = QWidget()
        host.setStyleSheet(f"background: {T.BG};")
        h = QVBoxLayout(host)
        h.setContentsMargins(12, 12, 12, 12)
        h.setSpacing(12)
        self._host_layout = h
        self._host = host

        # ---- 卖家信息 ----
        h.addWidget(self._section_title("当前卖家"))
        info = QFrame()
        info.setStyleSheet(f"background: {T.CARD}; border: 1px solid {T.BORDER}; border-radius: 8px;")
        il = QVBoxLayout(info)
        il.setContentsMargins(10, 8, 10, 8)
        self.shop_lbl = QLabel(f"🏪 {self.shop}")
        f = self.shop_lbl.font(); f.setBold(True); f.setPointSize(11)
        self.shop_lbl.setFont(f)
        il.addWidget(self.shop_lbl)
        self.tb_lbl = QLabel(f"tb_id: {self.tb_id or '(未检测到)'}")
        self.tb_lbl.setStyleSheet(f"color: {T.TEXT_MUTED}; font-size: 11px; font-family: 'Consolas';")
        il.addWidget(self.tb_lbl)
        h.addWidget(info)

        # ---- AI 模式 (per-shop, 4 选 1) ----
        h.addWidget(self._section_title("AI 控制"))
        sc = cfg.shop_config(self.shop)
        cur_mode = cfg.get_ai_mode(self.shop)
        self.ai_mode_group = QButtonGroup(self)
        self.ai_mode_btns: dict[str, QRadioButton] = {}
        modes_meta = [
            ("auto",  "🚀 全自动",     "AI 直接发,人不参与"),
            ("semi",  "✍ 半自动",     "AI 生成 → 写到千牛输入框,等你点发送"),
            ("smart", "🧠 AI 智能判断", "简单 → 直发;模糊/敏感 → 写输入框 / 转人工"),
            ("off",   "⏹ 关闭 AI",     "完全不调 AI,纯人工"),
        ]
        mode_box = QFrame()
        mode_box.setStyleSheet(f"background: {T.CARD}; border: 1px solid {T.BORDER}; "
                                f"border-radius: 8px;")
        mb = QVBoxLayout(mode_box)
        mb.setContentsMargins(10, 8, 10, 8)
        mb.setSpacing(4)
        for code, label, hint in modes_meta:
            row = QHBoxLayout()
            row.setSpacing(8)
            rb = QRadioButton(label)
            rb.setChecked(code == cur_mode)
            self.ai_mode_btns[code] = rb
            self.ai_mode_group.addButton(rb)
            rb.toggled.connect(lambda chk, c=code: chk and self._on_ai_mode_chosen(c))
            row.addWidget(rb)
            tip = QLabel(hint)
            tip.setStyleSheet(f"color: {T.TEXT_MUTED}; font-size: 11px;")
            tip.setWordWrap(True)
            row.addWidget(tip, 1)
            rw = QWidget(); rw.setLayout(row)
            mb.addWidget(rw)
        h.addWidget(mode_box)

        # ---- 本店使用的 Provider (per-shop 绑定) ----
        bind_row = QHBoxLayout()
        bind_lbl = QLabel("本店使用 ▾")
        bind_lbl.setStyleSheet(f"color: {T.TEXT}; font-size: 12px;")
        bind_row.addWidget(bind_lbl)
        self.bind_combo = QComboBox()
        self.bind_combo.setMinimumWidth(200)
        self.bind_combo.currentIndexChanged.connect(self._on_bind_changed)
        bind_row.addWidget(self.bind_combo, 1)
        bw = QWidget(); bw.setLayout(bind_row)
        h.addWidget(bw)
        bind_hint = QLabel(
            "绑定本店专用 FastGPT App(独立 KB + prompt)。"
            "选「(默认 = 全局 active)」= 跟随下面 ● 当前那个。"
        )
        bind_hint.setStyleSheet(f"color: {T.TEXT_MUTED}; font-size: 11px;")
        bind_hint.setWordWrap(True)
        h.addWidget(bind_hint)
        self._refresh_bind_combo()

        # ---- AI Provider 列表(全局,跨店共享)----
        h.addWidget(self._section_title("AI Provider(模型 + Key)"))
        self.provider_host = QFrame()
        self.provider_host.setStyleSheet("background: transparent;")
        ph = QVBoxLayout(self.provider_host)
        ph.setContentsMargins(0, 0, 0, 0)
        ph.setSpacing(6)
        self.provider_layout = ph
        h.addWidget(self.provider_host)

        add_row = QHBoxLayout()
        add_btn = QPushButton("➕ 添加 Provider")
        add_btn.setProperty("primary", True)
        add_btn.setCursor(Qt.PointingHandCursor)
        add_btn.clicked.connect(self._add_provider)
        add_row.addWidget(add_btn)
        add_row.addStretch(1)
        aw = QWidget(); aw.setLayout(add_row)
        h.addWidget(aw)

        self._render_providers()

        # ---- 知识库同步 ----
        h.addWidget(self._section_title("人工答案 → 知识库"))
        kb_row = QHBoxLayout()
        self.kb_sync_btn = QPushButton("📚 同步人工答案到 KB")
        self.kb_sync_btn.setProperty("primary", True)
        self.kb_sync_btn.setCursor(Qt.PointingHandCursor)
        self.kb_sync_btn.setToolTip(
            "扫 SessionStore 找 [买家提问→人工回答] 对,推到 FastGPT 知识库。\n"
            "AI 下次回买家时会优先参考这些人工答案。\n"
            "只收 manual* / bridge_native* 来源(确定人工),AI 自答自动跳过。"
        )
        self.kb_sync_btn.clicked.connect(self._on_kb_sync)
        kb_row.addWidget(self.kb_sync_btn)
        self.kb_dryrun_btn = QPushButton("🔍 预览(不写)")
        self.kb_dryrun_btn.setCursor(Qt.PointingHandCursor)
        self.kb_dryrun_btn.setToolTip("dry-run:只显示候选数量与样本,不真推 FastGPT")
        self.kb_dryrun_btn.clicked.connect(lambda: self._on_kb_sync(dry=True))
        kb_row.addWidget(self.kb_dryrun_btn)
        kb_row.addStretch(1)
        kw = QWidget(); kw.setLayout(kb_row)
        h.addWidget(kw)
        kb_hint = QLabel(
            "人工答(sidebar 输入框 / 千牛原生 UI 直接打)被 SessionStore 打标后,"
            "点这个按钮一次性推到 FastGPT 知识库。重复推会自动去重(本地 hash)。"
        )
        kb_hint.setStyleSheet(f"color: {T.TEXT_MUTED}; font-size: 11px;")
        kb_hint.setWordWrap(True)
        h.addWidget(kb_hint)

        # Cookie 设置已挪到「订单」Tab(那边的 [📋 粘 Cookie] 按钮直接粘贴,
        # 比从文件加载方便。设置 Tab 这块去掉,避免重复)

        # ---- FastGPT 后台快捷入口 ----
        fg_title_row = QHBoxLayout()
        fg_title_row.addWidget(self._section_title("FastGPT 后台"))
        self.fastgpt_status_lbl = QLabel("⏳ 检测中…")
        self.fastgpt_status_lbl.setStyleSheet(f"color: {T.TEXT_MUTED}; font-size: 11px;")
        fg_title_row.addStretch(1)
        fg_title_row.addWidget(self.fastgpt_status_lbl)
        fgw = QWidget(); fgw.setLayout(fg_title_row)
        h.addWidget(fgw)

        fg_main = QPushButton("🚀  打开 FastGPT 后台首页")
        fg_main.setProperty("primary", True)
        fg_main.setCursor(Qt.PointingHandCursor)
        fg_main.setMinimumHeight(40)
        fg_main.clicked.connect(lambda: webbrowser.open(FASTGPT_BASE))
        h.addWidget(fg_main)

        fg_quick_row = QHBoxLayout()
        for label, url, tip in [
            ("📱 应用",  "/app/list",      "改 prompt / 关联知识库 / 切模型"),
            ("📚 知识库", "/dataset/list",  "上传 FAQ / Q&A / 文档"),
            ("🧠 模型",  "/account/model", "管 deepseek / qwen / 加 embedding"),
            ("📊 日志",  "/account/usage", "看用量 / 排错"),
        ]:
            btn = QPushButton(label)
            btn.setCursor(Qt.PointingHandCursor)
            btn.setToolTip(tip)
            btn.clicked.connect(lambda _, u=url: webbrowser.open(f"{FASTGPT_BASE}{u}"))
            fg_quick_row.addWidget(btn)
        fqw = QWidget(); fqw.setLayout(fg_quick_row)
        h.addWidget(fqw)

        # 起一次 ping 看 FastGPT 是否运行
        self._fastgpt_ping()

        # ---- 速率参数 ----
        h.addWidget(self._section_title("出站速率"))
        rate_row = QHBoxLayout()
        rate_row.addWidget(QLabel("每买家最小间隔(秒)"))
        self.rate_spin = QSpinBox()
        self.rate_spin.setRange(0, 600)
        self.rate_spin.setValue(int(sc.get("rate_per_buyer_min_s", 10)))
        self.rate_spin.valueChanged.connect(self._on_rate_change)
        rate_row.addWidget(self.rate_spin)
        rate_row.addStretch(1)
        rw = QWidget(); rw.setLayout(rate_row)
        h.addWidget(rw)
        rate_hint = QLabel("默认 10s(改 qn_outbound_uia.py 顶部 RATE_LIMIT_PER_BUYER 全局生效)")
        rate_hint.setStyleSheet(f"color: {T.TEXT_MUTED}; font-size: 11px;")
        rate_hint.setWordWrap(True)
        h.addWidget(rate_hint)

        # ---- buyer_map ----
        h.addWidget(self._section_title("买家 ID 映射"))
        bm_row = QHBoxLayout()
        self.bm_count_lbl = QLabel("加载中…")
        self.bm_count_lbl.setStyleSheet(f"color: {T.TEXT_DIM}; font-size: 11px;")
        bm_row.addWidget(self.bm_count_lbl)
        bm_row.addStretch(1)
        view_btn = QPushButton("查看")
        view_btn.clicked.connect(self._view_buyer_map)
        bm_row.addWidget(view_btn)
        add_bm = QPushButton("➕ 加")
        add_bm.clicked.connect(self._add_buyer_map)
        bm_row.addWidget(add_bm)
        bw = QWidget(); bw.setLayout(bm_row)
        h.addWidget(bw)
        self._refresh_bm_count()

        # ---- 项目状态 ----
        h.addWidget(self._section_title("项目状态"))
        stats = self.store.stats()
        st_lbl = QLabel(
            f"💬 总消息 {stats['total_messages']:,}\n"
            f"👥 会话数 {stats['sessions']:,}\n"
            f"⚡ 24h 内 {stats['messages_24h']:,}"
        )
        st_lbl.setStyleSheet(
            f"color: {T.TEXT_DIM}; font-size: 11px; "
            f"background: {T.CARD}; border: 1px solid {T.BORDER}; "
            f"padding: 8px; border-radius: 6px;"
        )
        h.addWidget(st_lbl)

        h.addStretch(1)
        scroll.setWidget(host)
        outer.addWidget(scroll)

    # ---- helpers ----
    def _section_title(self, txt: str) -> QLabel:
        l = QLabel(txt)
        l.setObjectName("SectionTitle")
        f = l.font(); f.setBold(True); f.setPointSize(10)
        l.setFont(f)
        l.setStyleSheet(f"color: {T.PRIMARY}; padding: 4px 0 2px;")
        return l

    def set_seller(self, shop: str, tb_id: str):
        self.shop, self.tb_id = shop, tb_id
        self.shop_lbl.setText(f"🏪 {shop}")
        self.tb_lbl.setText(f"tb_id: {tb_id or '(未检测到)'}")
        sc = cfg.shop_config(shop)
        cur_mode = cfg.get_ai_mode(shop)
        for code, rb in self.ai_mode_btns.items():
            rb.blockSignals(True)
            rb.setChecked(code == cur_mode)
            rb.blockSignals(False)
        self.rate_spin.setValue(int(sc.get("rate_per_buyer_min_s", 10)))
        self._refresh_bind_combo()

    def _on_ai_mode_chosen(self, mode: str):
        cfg.set_ai_mode(self.shop, mode)
        self.ai_mode_changed.emit(mode)
        self.ai_toggled.emit(mode != "off")     # 兼容 status_dot 老接口


    # ---- per-shop provider 绑定 ----
    def _refresh_bind_combo(self):
        """重建"本店使用"下拉:第 1 项是"默认 = fallback 全局",其余是各 provider name。"""
        if not hasattr(self, "bind_combo"):
            return
        self.bind_combo.blockSignals(True)
        self.bind_combo.clear()
        # 第 1 项:跟随全局 ai_active
        active = cfg.load().get("ai_active", "")
        self.bind_combo.addItem(
            f"(默认 = 全局 {active or '未设'})",
            userData="",
        )
        for p in cfg.list_providers():
            name = p.get("name", "")
            if not name: continue
            self.bind_combo.addItem(name, userData=name)
        # 选中当前 shop 的绑定
        sc = cfg.shop_config(self.shop)
        bound = sc.get("ai_provider", "") or ""
        idx = self.bind_combo.findData(bound)
        self.bind_combo.setCurrentIndex(idx if idx >= 0 else 0)
        self.bind_combo.blockSignals(False)

    def _on_bind_changed(self, _idx: int):
        bound = self.bind_combo.currentData() or ""
        cfg.set_shop_provider(self.shop, bound)
        self.provider_changed.emit()

    # Cookie 设置已挪到「订单」Tab,[📋 粘 Cookie] 按钮直接粘贴

    # ============== FastGPT ping(检测后台是否运行)==============

    def _fastgpt_ping(self):
        self._fg_worker = _FastGPTPingWorker()
        self._fg_worker.done.connect(self._on_fastgpt_ping)
        self._fg_worker.start()

    def _on_fastgpt_ping(self, alive: bool, msg: str):
        if alive:
            self.fastgpt_status_lbl.setText("● 运行中")
            self.fastgpt_status_lbl.setStyleSheet(f"color: {T.SUCCESS}; font-size: 11px;")
        else:
            self.fastgpt_status_lbl.setText(f"○ {msg}")
            self.fastgpt_status_lbl.setStyleSheet(f"color: {T.ERROR}; font-size: 11px;")

    def _on_rate_change(self, v: int):
        cfg.update_shop(self.shop, {"rate_per_buyer_min_s": v})

    def _refresh_bm_count(self):
        try:
            from qn_buyer_map import list_all
            rows = list_all()
            self.bm_count_lbl.setText(f"已记录 {len(rows)} 个 tb_id ↔ internal_id")
        except Exception as e:
            self.bm_count_lbl.setText(f"(加载失败: {e})")

    def _view_buyer_map(self):
        from PySide6.QtWidgets import QDialog, QPlainTextEdit, QVBoxLayout
        try:
            from qn_buyer_map import list_all
            rows = list_all()
        except Exception as e:
            rows = [(f"err: {e}", "", "", "")]
        dlg = QDialog(self)
        dlg.setWindowTitle("买家 ID 映射")
        dlg.resize(560, 380)
        v = QVBoxLayout(dlg)
        te = QPlainTextEdit()
        te.setReadOnly(True)
        te.setStyleSheet(f"background: {T.CARD}; color: {T.TEXT}; "
                         f"border: 1px solid {T.BORDER}; font-family: Consolas;")
        lines = [f"{tb:25}  ↔  {ii:18}  {nick}  ({src})"
                 for tb, ii, nick, src in rows]
        te.setPlainText("\n".join(lines) if lines else "(空)")
        v.addWidget(te)
        dlg.exec()

    def _add_buyer_map(self):
        tb, ok = QInputDialog.getText(self, "添加 buyer_map [1/2]",
                                       "tb_id (例: tb423108116229):")
        if not ok or not tb.strip():
            return
        ii, ok = QInputDialog.getText(self, "添加 buyer_map [2/2]",
                                       "internal_id (例: 2217037013544):")
        if not ok or not ii.strip():
            return
        try:
            from qn_buyer_map import add
            add(tb.strip(), ii.strip(), source="sidebar")
            self._refresh_bm_count()
        except Exception as e:
            QMessageBox.critical(self, "失败", str(e))

    # ============== AI providers ==============

    def _render_providers(self):
        # 清空旧
        while self.provider_layout.count() > 0:
            it = self.provider_layout.takeAt(0)
            w = it.widget()
            if w: w.deleteLater()
        providers = cfg.list_providers()
        active = cfg.load().get("ai_active", "")
        if not providers:
            empty = QLabel("(未添加 AI provider)\n点下方 ➕ 添加 第一个")
            empty.setAlignment(Qt.AlignCenter)
            empty.setStyleSheet(f"color: {T.TEXT_MUTED}; padding: 16px; font-size: 11px;")
            empty.setWordWrap(True)
            self.provider_layout.addWidget(empty)
            return
        for p in providers:
            self.provider_layout.addWidget(self._make_provider_card(p, active))

    def _make_provider_card(self, p: dict, active_name: str) -> QFrame:
        card = QFrame()
        card.setObjectName("ProviderCard")
        is_active = (p.get("name") == active_name)
        card.setProperty("active", is_active)
        # 重新算 style(基于 active 属性)
        card.style().unpolish(card); card.style().polish(card)

        v = QVBoxLayout(card)
        v.setContentsMargins(10, 8, 10, 8)
        v.setSpacing(4)

        # 顶行:名称 + ACTIVE 标记 + 操作按钮
        top = QHBoxLayout()
        name_lbl = QLabel(p.get("name", "?"))
        f = name_lbl.font(); f.setBold(True); f.setPointSize(10)
        name_lbl.setFont(f)
        top.addWidget(name_lbl)
        if is_active:
            badge = QLabel("● 当前")
            badge.setStyleSheet(f"color: {T.SUCCESS}; font-size: 11px;")
            top.addWidget(badge)
        top.addStretch(1)
        if not is_active:
            use_btn = QPushButton("使用")
            use_btn.setFixedHeight(24)
            use_btn.setCursor(Qt.PointingHandCursor)
            use_btn.clicked.connect(lambda: self._set_active(p["name"]))
            top.addWidget(use_btn)
        edit_btn = QPushButton("✏")
        edit_btn.setFixedSize(28, 24)
        edit_btn.setCursor(Qt.PointingHandCursor)
        edit_btn.clicked.connect(lambda: self._edit_provider(p))
        top.addWidget(edit_btn)
        del_btn = QPushButton("🗑")
        del_btn.setFixedSize(28, 24)
        del_btn.setProperty("danger", True)
        del_btn.setCursor(Qt.PointingHandCursor)
        del_btn.clicked.connect(lambda: self._delete_provider(p["name"]))
        top.addWidget(del_btn)
        v.addLayout(top)

        # 详情:base_url / model / key (mask)
        url = p.get("base_url", "")
        model = p.get("model", "")
        key = p.get("api_key", "")
        masked = self._mask_key(key)
        detail = QLabel(f"🌐 {url}\n🧠 {model}\n🔑 {masked}")
        detail.setStyleSheet(f"color: {T.TEXT_DIM}; font-size: 11px; font-family: Consolas;")
        v.addWidget(detail)
        return card

    @staticmethod
    def _mask_key(key: str) -> str:
        if not key:
            return "(未填)"
        if len(key) <= 10:
            return key[0] + "***" + key[-1]
        return key[:6] + "..." + key[-4:]

    def _add_provider(self):
        dlg = ProviderDialog(self)
        if dlg.exec() == ProviderDialog.DialogCode.Accepted:
            v = dlg.value()
            if not all((v["name"], v["base_url"], v["api_key"], v["model"])):
                QMessageBox.warning(self, "字段不全", "name/base_url/key/model 都得填")
                return
            cfg.upsert_provider(v)
            self._render_providers()
            self._refresh_bind_combo()
            self.provider_changed.emit()

    def _edit_provider(self, p: dict):
        dlg = ProviderDialog(self, existing=p)
        if dlg.exec() == ProviderDialog.DialogCode.Accepted:
            old_name = p.get("name", "")
            new_v = dlg.value()
            if not all((new_v["name"], new_v["base_url"], new_v["api_key"], new_v["model"])):
                QMessageBox.warning(self, "字段不全", "name/base_url/key/model 都得填")
                return
            # 改名了 → 先删旧
            if old_name and old_name != new_v["name"]:
                cfg.delete_provider(old_name)
            cfg.upsert_provider(new_v)
            # 改名时同步 active
            if cfg.load().get("ai_active") == old_name and old_name != new_v["name"]:
                cfg.set_active_provider(new_v["name"])
            self._render_providers()
            self._refresh_bind_combo()
            self.provider_changed.emit()

    def _delete_provider(self, name: str):
        if QMessageBox.question(self, "删除 provider",
                                  f"确认删除 {name}?",
                                  QMessageBox.Yes | QMessageBox.No) == QMessageBox.Yes:
            cfg.delete_provider(name)
            self._render_providers()
            self._refresh_bind_combo()
            self.provider_changed.emit()

    def _set_active(self, name: str):
        cfg.set_active_provider(name)
        self._render_providers()
        self._refresh_bind_combo()
        self.provider_changed.emit()

    # ============== KB 同步 ==============

    def _on_kb_sync(self, *, dry: bool = False):
        """同步人工 Q&A → FastGPT KB。
        dry=True → 只算候选数,不推。dry=False → 真推。"""
        from PySide6.QtWidgets import QApplication
        try:
            import qn_kb_sync
        except Exception as e:
            QMessageBox.critical(self, "同步失败", f"加载 qn_kb_sync 失败: {e}")
            return

        # 简单同步执行(数据量小,通常 < 5s)
        old_text = self.kb_sync_btn.text()
        self.kb_sync_btn.setText("⏳ 同步中…")
        self.kb_sync_btn.setEnabled(False)
        self.kb_dryrun_btn.setEnabled(False)
        QApplication.processEvents()
        try:
            r = qn_kb_sync.run_sync(commit=not dry, verbose=True)
        except Exception as e:
            QMessageBox.critical(self, "同步异常", f"{type(e).__name__}: {e}")
            return
        finally:
            self.kb_sync_btn.setText(old_text)
            self.kb_sync_btn.setEnabled(True)
            self.kb_dryrun_btn.setEnabled(True)

        # 结果摘要
        cand   = r.get("candidates", 0)
        pushed = r.get("pushed", 0)
        skip   = r.get("skipped", {})
        skip_text = "  ".join(f"{k}={v}" for k, v in skip.items() if v)
        if dry:
            QMessageBox.information(self, "📚 KB 同步预览(未推送)",
                f"候选 Q&A 对: {cand} 条\n"
                f"过滤明细: {skip_text or '无'}\n\n"
                f"点 [📚 同步人工答案到 KB] 真推。详情看 sidebar 控制台 stderr。"
            )
        else:
            errs = r.get("errors", [])
            err_text = ("\n失败原因(前 3):\n  " + "\n  ".join(errs[:3])) if errs else ""
            QMessageBox.information(self, "📚 KB 同步完成",
                f"候选: {cand}  ✅ 推送成功: {pushed}\n"
                f"过滤明细: {skip_text or '无'}{err_text}\n\n"
                f"FastGPT 已收到,稍等 embedding 训练完成后 AI 即可检索。"
            )
