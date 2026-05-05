# -*- coding: utf-8 -*-
"""WB Cookie 导入/同步与 v4/list 试拉（依赖 PyQt6 + 线程）。"""

from __future__ import annotations

import threading
from dataclasses import dataclass
from functools import partial
from typing import Any, Callable, Optional

from PyQt6.QtCore import QTimer
from PyQt6.QtWidgets import (
    QApplication,
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QTextEdit,
    QVBoxLayout,
)


@dataclass
class WbCookieImportBindings:
    parent: Any
    get_initial_cookie: Callable[[], str]
    normalize_cookie: Callable[[str], str]
    set_cookie_runtime: Callable[[str], None]
    save_cookie_to_config: Callable[[str], bool]
    get_nm_for_v4_probe: Callable[[], str]
    start_v4_list_probe: Callable[[str, str], None]
    status_bar_show: Callable[[str, int], None]
    push_cookie_to_web: Optional[Callable[[str, str], None]] = None  # (cookie, source) -> None


def run_wb_cookie_import_flow(b: WbCookieImportBindings) -> None:
    """对话框粘贴 Cookie → 运行时 + 可选 wb_config.json → 试拉 v4/list。"""
    dlg = QDialog(b.parent)
    dlg.setWindowTitle("导入 WB Cookie")
    dlg.setMinimumWidth(520)
    lay = QVBoxLayout(dlg)
    lay.addWidget(
        QLabel(
            "从浏览器开发者工具（Application → Cookies 或网络请求头）复制整段 Cookie，"
            "粘贴到下方；不要包含「Cookie:」前缀，多个键用英文分号分隔。"
        )
    )
    te = QTextEdit()
    te.setPlaceholderText("_cp=…; other=…")
    te.setMinimumHeight(160)
    cur = (b.get_initial_cookie() or "").strip()
    if cur:
        te.setPlainText(cur)
    lay.addWidget(te)
    cb_save = QCheckBox("同时写入 wb_config.json（持久保存，勿泄露此文件）")
    cb_save.setChecked(True)
    lay.addWidget(cb_save)
    bb = QDialogButtonBox(
        QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
    )
    bb.accepted.connect(dlg.accept)
    bb.rejected.connect(dlg.reject)
    lay.addWidget(bb)
    if dlg.exec() != int(QDialog.DialogCode.Accepted):
        return
    cookie = b.normalize_cookie(te.toPlainText())
    if not cookie:
        QMessageBox.warning(b.parent, "导入 Cookie", "内容为空，未写入。")
        return
    b.set_cookie_runtime(cookie)
    n_pairs = len([x for x in cookie.split(";") if "=" in x.strip()])
    persisted = False
    if cb_save.isChecked():
        persisted = b.save_cookie_to_config(cookie)
        if not persisted:
            QMessageBox.warning(
                b.parent,
                "导入 Cookie",
                "已写入当前进程，但保存 wb_config.json 失败（请检查目录权限）。",
            )
    print(
        f"[WB Cookie] 手动导入已生效，约 {n_pairs} 个键"
        + ("；已写入 wb_config.json" if persisted else ""),
        flush=True,
    )
    b.status_bar_show(
        "Cookie 已导入（运行时）"
        + ("并保存到配置" if persisted else "")
        + "；正在试拉 v4/list…",
        8000,
    )
    if b.push_cookie_to_web is not None:
        try:
            b.push_cookie_to_web(cookie, "manual")
        except Exception as e:
            print(f"[WB Cookie] push_cookie_to_web 异常: {e}", flush=True)
    nm_try = b.get_nm_for_v4_probe() or "681383048"
    b.start_v4_list_probe(nm_try, "已导入")


@dataclass
class WbCookieSyncBindings:
    parent: Any
    get_webengine_profile: Callable[[], Any]
    get_cookie_sync_busy: Callable[[], bool]
    set_cookie_sync_busy: Callable[[bool], None]
    schedule_collect_cookie_header: Callable[..., bool]
    set_cookie_runtime: Callable[[str], None]
    get_nm_for_v4_probe: Callable[[], str]
    start_v4_list_probe: Callable[[str, str], None]
    status_bar_show: Callable[[str, int], None]
    get_webengine_page: Callable[[], Any] | None = None
    get_session_cookie_cache: Callable[[], dict[str, str]] | None = None
    save_cookie_to_config: Optional[Callable[[str], bool]] = None
    push_cookie_to_web: Optional[Callable[[str, str], None]] = None  # (cookie, source) -> None


def show_wb_cookie_sync_review_dialog(
    parent: Any,
    header: str,
    status_bar_show: Callable[[str, int], None] | None = None,
    *,
    n_pairs: int = 0,
    config_saved: bool | None = None,
) -> None:
    """
    同步 Cookie 完成后弹出：展示从内嵌浏览器聚合到的字符串，便于与外部浏览器对比、复制。
    """
    dlg = QDialog(parent)
    dlg.setWindowTitle("同步 Cookie — 已读取内容")
    dlg.setMinimumSize(640, 280)
    lay = QVBoxLayout(dlg)
    raw = (header or "").strip()
    if raw:
        ok_tip = QLabel("Cookie 获取成功，请重新开始采集。")
        ok_tip.setStyleSheet("font-weight: bold; color: #198754; margin-bottom: 6px;")
        lay.addWidget(ok_tip)
        if config_saved is True:
            lay.addWidget(
                QLabel(
                    "已自动将本次同步结果写入 wb_config.json（与「导入 Cookie」勾选保存相同），下次启动仍会使用。"
                )
            )
        elif config_saved is False:
            warn_save = QLabel(
                "未能写入 wb_config.json（例如目录无写权限）；本次仅在内存中生效，关闭程序后需重新同步或导入。"
            )
            warn_save.setWordWrap(True)
            warn_save.setStyleSheet("color: #b45309;")
            lay.addWidget(warn_save)
        lay.addWidget(
            QLabel(
                "以下为内嵌 Qt 聚合的 Cookie：会话 cookieAdded 缓存 + 磁盘 Cookies 库快照 + 同步窗口 loadAllCookies + 当前页 document.cookie（已写入运行时）。"
                "点「复制全部」可复制到剪贴板。"
            )
        )
        if 0 < n_pairs < 5:
            few = QLabel(
                f"提示：当前仅约 {n_pairs} 个 Cookie 键，列表采集仍可能出现 HTTP 498。"
                "请在内嵌页先点击底部 Cookie 横幅「Окей」并等待加载完成后再同步；"
                "或使用「导入 Cookie」粘贴 Chrome / Edge 开发者工具中的完整 Cookie。"
            )
            few.setWordWrap(True)
            few.setStyleSheet("color: #b45309; margin-top: 4px;")
            lay.addWidget(few)
    else:
        lay.addWidget(
            QLabel(
                "未读到任何可用 Cookie。\n"
                "请在内嵌页面打开 wildberries.ru 并等待加载完成；如有 Cookie 横幅请先点「Окей」。"
                "再点一次「同步Cookie」重试。"
            )
        )
    te = QPlainTextEdit()
    te.setReadOnly(True)
    te.setPlainText(raw if raw else "")
    te.setPlaceholderText("（空）" if not raw else "")
    te.setMinimumHeight(180)
    lay.addWidget(te)

    row = QHBoxLayout()
    btn_copy = QPushButton("复制全部")
    btn_copy.setEnabled(bool(raw))

    def do_copy() -> None:
        if not raw:
            return
        QApplication.clipboard().setText(raw)
        if status_bar_show:
            status_bar_show("已复制 Cookie 到剪贴板", 4000)

    btn_copy.clicked.connect(do_copy)
    row.addWidget(btn_copy)
    row.addStretch()
    lay.addLayout(row)

    bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
    bb.rejected.connect(dlg.reject)
    lay.addWidget(bb)

    def _focus_select() -> None:
        te.setFocus()
        te.selectAll()

    QTimer.singleShot(0, _focus_select)
    dlg.exec()


def start_wb_cookie_sync_flow(b: WbCookieSyncBindings) -> None:
    """从内嵌 WebEngine Profile 导出 Cookie → set_wb_cookie_runtime → 试拉 v4/list。"""
    prof = b.get_webengine_profile()
    if prof is None:
        b.status_bar_show("未启用内嵌浏览器，无法同步 Cookie", 6000)
        print("[WB Cookie] 无 QWebEngineProfile，跳过", flush=True)
        return
    if b.get_cookie_sync_busy():
        b.status_bar_show("Cookie 同步进行中…", 3000)
        return
    b.set_cookie_sync_busy(True)
    b.status_bar_show("正在从内嵌浏览器读取 Cookie（约 6 秒，请勿重复点击）…", 8000)
    print(
        "[WB Cookie] 开始 loadAllCookies 聚合 wildberries.ru / wb.ru 域…",
        flush=True,
    )

    def on_done(header: str) -> None:
        b.set_cookie_sync_busy(False)
        n_pairs = len([x for x in header.split(";") if "=" in x.strip()]) if header else 0
        if not header.strip():
            b.set_cookie_runtime("")
            print(
                "[WB Cookie] 未读到 WB 域 Cookie（请在内嵌页打开 www.wildberries.ru 或 wb.ru，"
                "等页面加载完再过几秒点同步；或设环境变量 WB_COOKIE）",
                flush=True,
            )
            b.status_bar_show(
                "未读到 Cookie：内嵌浏览器打开 wildberries.ru / wb.ru 加载后再试",
                10000,
            )
            show_wb_cookie_sync_review_dialog(b.parent, "", b.status_bar_show)
            return
        b.set_cookie_runtime(header)
        config_saved: bool | None = None
        if b.save_cookie_to_config is not None:
            config_saved = bool(b.save_cookie_to_config(header))
            if not config_saved:
                QMessageBox.warning(
                    b.parent,
                    "同步 Cookie",
                    "已写入当前进程，但保存 wb_config.json 失败（请检查程序目录写权限）。"
                    "本次关闭程序后需重新同步或导入。",
                )
        tail = ""
        if config_saved is True:
            tail = "；已写入 wb_config.json"
        elif config_saved is False:
            tail = "；wb_config.json 保存失败"
        print(
            f"[WB Cookie] 已写入 Python 运行时，约 {n_pairs} 个键{tail}",
            flush=True,
        )
        if b.push_cookie_to_web is not None:
            try:
                b.push_cookie_to_web(header, "desktop_push")
            except Exception as e:
                print(f"[WB Cookie] push_cookie_to_web 异常: {e}", flush=True)
        show_wb_cookie_sync_review_dialog(
            b.parent,
            header,
            b.status_bar_show,
            n_pairs=n_pairs,
            config_saved=config_saved,
        )
        nm_try = b.get_nm_for_v4_probe() or "681383048"
        b.start_v4_list_probe(nm_try, "已同步")

    wb_page = None
    if b.get_webengine_page:
        try:
            wb_page = b.get_webengine_page()
        except Exception:
            wb_page = None
    cache_snap: dict[str, str] = {}
    if b.get_session_cookie_cache:
        try:
            cache_snap = dict(b.get_session_cookie_cache())
        except Exception:
            cache_snap = {}
    if not b.schedule_collect_cookie_header(
        prof, on_done, page=wb_page, session_cookie_cache=cache_snap
    ):
        b.set_cookie_sync_busy(False)
        print("[WB Cookie] schedule_collect_wb_cookie_header 失败（缺 PyQt6-Network/WebEngine?）", flush=True)


def start_v4_list_probe_after_cookie(
    *,
    nm_for_fetch: str,
    verb_past: str,
    status_bar_show: Callable[[str, int], None],
) -> None:
    """
    后台试拉 v4/list；verb_past 用于状态栏，如「已同步」「已导入」。
    结果回调在主线程执行（QTimer.singleShot(0, ...)）。
    """
    nm_for_fetch = str(nm_for_fetch).strip() or "681383048"

    def on_fetch_done(data, err, nm: str) -> None:
        if data and isinstance(data.get("products"), list):
            prods = data["products"]
            print(
                f"[WB v4/list] 试拉成功 nm={nm} → products 条数={len(prods)}",
                flush=True,
            )
            status_bar_show(
                f"Cookie {verb_past}；v4/list 试拉成功（{len(prods)} 条商品）",
                12000,
            )
        else:
            print(f"[WB v4/list] 试拉失败 nm={nm}: {err}", flush=True)
            status_bar_show(
                f"Cookie {verb_past}但 v4/list 失败: {(err or '')[:80]}",
                15000,
            )

    def _fetch_thread():
        try:
            from wb_v4_http import fetch_v4_list_json

            data, err = fetch_v4_list_json([nm_for_fetch], timeout=22.0)
            QTimer.singleShot(0, partial(on_fetch_done, data, err, nm_for_fetch))
        except Exception as e:
            QTimer.singleShot(0, partial(on_fetch_done, None, repr(e), nm_for_fetch))

    threading.Thread(target=_fetch_thread, daemon=True).start()
