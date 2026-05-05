#!/usr/bin/env python3
"""
本店商品管理：展示已采集到数据库的商品列表，支持勾选后批量发布到店铺。
发布时直接从数据库 source_json 读取数据，不再请求商品详情接口，避免限流。
由主 UI 调用 build_collected_mgmt_tab(main_window) 得到 QWidget。
主窗口需提供：_log, _get_web_cookie_then, _need_cookie, cookie_str, cookie_dict,
_fetch_publish_via_page_fetch。
"""

import asyncio
import json
import os
import sys
import re
import threading
import time
import webbrowser
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone, timedelta

from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QTableWidget, QTableWidgetItem,
    QHeaderView, QCheckBox, QMessageBox, QAbstractItemView, QGroupBox, QTextEdit,
    QMenu, QApplication, QLineEdit, QDialog, QFormLayout, QSpinBox, QDoubleSpinBox, QDialogButtonBox,
    QRadioButton, QButtonGroup, QComboBox, QInputDialog, QSizePolicy,
)
from PyQt6.QtCore import Qt, QTimer, QObject, pyqtSignal, QThread
from PyQt6.QtGui import QAction, QShortcut, QKeySequence, QBrush, QColor, QTextCursor, QFont

# 从内部包复用：常量、DB/日志/分页/时间/店铺解析、失败列表解析、样式、详情缓存
from ui_tab_collected_mgmt_pkg.common import (
    GOOFISH_ITEM_URL as _GOOFISH_ITEM_URL,
    ALIBABA_1688_OFFER_URL as _ALIBABA_1688_OFFER_URL,
    GOOFISH_PERSONAL_URL as _GOOFISH_PERSONAL_URL,
    _SCRIPT_DIR,
    _publish_debug_log,
    _db,
    _mgmt_log,
    _get_publish_filter,
    _get_page_size,
    _get_search_keyword,
    _format_ts_to_beijing,
    _shop_item_sort_key,
    _format_batch_result_msg,
    _item_matches_search,
    parse_fail_ids,
    parse_page_size_from_combo_text,
    get_pending_allowed_collector_usernames,
    _load_detail_pull_records,
    _save_detail_pull_record,
    _load_item_detail_cache,
    _save_item_detail_cache,
    _merge_item_detail_cache_into_items,
    _persist_shop_nickname_once,
    _get_shop_id_to_nickname,
    _resolve_my_shop_id_by_index,
    _bind_collected_mgmt_to_current_im_tab,
    _clear_collected_mgmt_log_current_tag,
    _clear_collected_analytics_log_current_tag,
    _resolve_my_shop_id,
    BTN_STYLE_ACTIVE,
    BTN_STYLE_NORMAL,
    BTN_STYLE_PENDING,
    BTN_STYLE_SYNC,
    BTN_STYLE_DOWNSHELF,
    BTN_STYLE_DELETE,
    BTN_STYLE_FETCH,
)
from ui_tab_collected_mgmt_pkg.filters import _update_publish_filter_counts, _recalc_count_stats_then_update_filter_counts
from ui_tab_collected_mgmt_pkg.refresh import (
    _apply_shop_items_to_table,
    _invalidate_collected_mgmt_cache,
    _apply_db_list_result,
    _refresh_table,
    _do_pull_api_update,
    _refresh_table_from_shop_api,
    _load_shop_page,
    _load_db_page,
    _db_prev_page,
    _db_next_page,
    _shop_prev_page,
    _shop_next_page,
    _load_published_list_with_shop_id,
)
from ui_tab_collected_mgmt_pkg.analytics import (
    _analytics_sort_key,
    _on_analytics_header_clicked,
    _apply_analytics_list_result,
    _do_analytics_fetch_list_api,
)
from ui_tab_collected_mgmt_pkg.batch_actions import (
    _merge_publish_fail_ids_after_batch,
    _delete_my_shop_item_from_db,
    _do_set_relay,
    _batch_downshelf_next,
    _get_batch_concurrency,
    _batch_delete_concurrent,
    _batch_delete_next,
    _batch_delete_shop_items_only,
    _do_upshelf_from_mgmt,
    _do_downshelf_from_mgmt,
    _do_delete_from_mgmt,
    _do_mark_shop_items_deleted,
)
from ui_tab_collected_mgmt_pkg.table_render import (
    _render_shop_page,
    _apply_db_items_to_table,
    _render_db_page,
    _checkbox_from_cell0,
    _make_id_checkbox_widget,
    _get_selected_rows,
    _get_all_selected_my_item_ids,
    _get_selected_db_ids,
    _show_table_context_menu,
    _on_custom_category_selected,
    _copy_selected_cells,
    _select_all,
    _on_select_header_double_clicked,
)
from ui_tab_collected_mgmt_pkg.category_dialog import show_manage_category_dialog


def _on_mgmt_header_clicked(main_window, col: int):
    """商品管理表头单击：点击「创建分类」列(3)时打开管理分类对话框。"""
    if col == 3:
        show_manage_category_dialog(main_window)


def _on_polish_clicked(main_window):
    """一键擦亮：在 IM 页同源请求 mtop.taobao.idle.item.polish，擦亮全店在售商品。"""
    _mgmt_log(main_window, "【一键擦亮】正在请求…（请保持 IM 闲鱼页）")
    if not hasattr(main_window, "do_polish_via_page_fetch") or not callable(main_window.do_polish_via_page_fetch):
        _mgmt_log(main_window, "【一键擦亮】功能不可用。")
        return
    def on_result(success, message):
        if success:
            _mgmt_log(main_window, "【一键擦亮】成功。")
        else:
            _mgmt_log(main_window, "【一键擦亮】失败: %s" % (message or "未知"))
    main_window.do_polish_via_page_fetch(on_result)


def _publish_batch_json_dir():
    """发布批次本地 JSON 所在目录。打包 exe 时用 exe 同目录，避免写 _MEIPASS 只读导致卡死/退出。"""
    if getattr(sys, "frozen", False):
        base = os.path.dirname(sys.executable)
    else:
        base = _SCRIPT_DIR
    return os.path.join(base, ".browser_data")


def _start_publish_batch_json(main_window):
    """批次开始时创建本批 JSON 文件并写入 []，将路径存到 main_window._publish_batch_json_path。返回路径或 None。"""
    try:
        _publish_debug_log("步骤: 开始创建批次 JSON")
        d = _publish_batch_json_dir()
        _mgmt_log(main_window, "[发布调试] 步骤: 创建批次 JSON，目录 " + str(d))
        os.makedirs(d, exist_ok=True)
        ts = int(datetime.now(timezone.utc).timestamp() * 1000)
        path = os.path.join(d, f"publish_batch_{ts}.json")
        _publish_debug_log("步骤: 即将写入文件 " + path)
        with open(path, "w", encoding="utf-8") as f:
            json.dump([], f, ensure_ascii=False)
        setattr(main_window, "_publish_batch_json_path", path)
        _publish_debug_log("步骤: 批次 JSON 创建完成")
        return path
    except Exception as e:
        _publish_debug_log("步骤: 创建批次 JSON 异常 " + str(e))
        _mgmt_log(main_window, f"[发布批次] 创建 JSON 备份文件失败: {e}")
        setattr(main_window, "_publish_batch_json_path", None)
        return None


def _append_publish_success_to_json(path, record, main_window=None):
    """将单条发布成功记录追加写入 JSON 文件。返回 True 表示写入成功，False 表示未写或失败。main_window 可选，失败时用于打界面日志。"""
    if not path or not record:
        _publish_debug_log("步骤: 追加 JSON 跳过(无 path 或 record)")
        return False
    try:
        _publish_debug_log("步骤: 追加 JSON 开始读 " + path)
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, list):
            data = []
        data.append(record)
        _publish_debug_log("步骤: 追加 JSON 开始写回")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
        _publish_debug_log("步骤: 追加 JSON 完成")
        return True
    except Exception as e:
        _publish_debug_log("步骤: 追加 JSON 异常 " + str(e))
        msg = f"发布批次 JSON 写入失败: {type(e).__name__}: {e}"
        if main_window:
            _mgmt_log(main_window, f"    {msg}")
        return False


def _persist_publish_fail_reasons(main_window):
    """将发布失败原因写入库（publish_fail_reasons 表），与 fail_ids 配套。只写入当前批次的失败原因，不合并历史记录。"""
    reasons = getattr(main_window, "collected_mgmt_last_publish_fail_reasons", None) or {}
    if not isinstance(reasons, dict) or not reasons:
        return
    try:
        db = _db(main_window)
        # 只写入当前批次的失败原因，不再合并历史记录（避免记录无限累积）
        db.set_publish_fail_reasons(reasons)
    except Exception as e:
        _mgmt_log(main_window, f"写入发布失败原因到库失败: {e}")


def _load_publish_fail_reasons(main_window):
    """从库加载发布失败原因（只加载当前 fail_ids 对应的记录），进入商品管理或刷新失败列表时调用。"""
    try:
        db = _db(main_window)
        # 只加载与当前 fail_ids 相关的失败原因，避免加载所有历史记录
        fail_ids = getattr(main_window, "collected_mgmt_last_publish_fail_ids", None) or set()
        if not fail_ids:
            return
        # 构造查询 keys（支持 id=xxx 和 source_item_id 两种形式）
        keys = []
        for fid in fail_ids:
            keys.append(str(fid))
        loaded = db.get_publish_fail_reasons_by_keys(keys)
        if loaded:
            existing = getattr(main_window, "collected_mgmt_last_publish_fail_reasons", None) or {}
            if isinstance(existing, dict):
                existing = dict(existing)
                for k, v in loaded.items():
                    if k and v:
                        existing[k] = v
                setattr(main_window, "collected_mgmt_last_publish_fail_reasons", existing)
            else:
                setattr(main_window, "collected_mgmt_last_publish_fail_reasons", loaded)
    except Exception:
        pass


def _persist_publish_fail_ids(main_window, fail_list, item1688_fail_ids=None):
    """将本次发布失败列表写入数据库（last_publish_fail_at），重启后仍可见。
    item1688_fail_ids: 1688 商品的失败 id 列表，这些 id 只写入 item1688 表，不写入 collected_items。
    若 item1688_fail_ids 未传或为空，会用 fail_list 中的非 id= 项作为 offer_id 查 item1688 并写入，确保 1688 失败能进失败列表。
    """
    if not fail_list:
        return
    item1688_set = set(item1688_fail_ids) if item1688_fail_ids else set()
    collect_ids = []
    source_item_ids = []
    item1688_ids = []
    for x in fail_list:
        s = str(x).strip()
        if s.startswith("id="):
            try:
                cid = int(s[3:].strip())
                if cid in item1688_set:
                    item1688_ids.append(cid)
                else:
                    collect_ids.append(cid)
            except ValueError:
                pass
        elif s:
            source_item_ids.append(s)
    try:
        if collect_ids or source_item_ids:
            _db(main_window).mark_collected_items_publish_failed(collect_ids, source_item_ids)
    except Exception as e:
        _mgmt_log(main_window, f"写入闲鱼发布失败列表到数据库失败: {e}")
    # 1688：用参数传入的 id 优先；若无则用 fail_list 中的 offer_id（source_item_ids）反查 item1688 id 再写入
    if not item1688_ids and source_item_ids:
        try:
            resolved = _db(main_window).get_item1688_ids_by_offer_ids(source_item_ids)
            item1688_ids = list(resolved) if resolved else []
        except Exception as e:
            _mgmt_log(main_window, f"根据 offer_id 解析 1688 失败 id 失败: {e}")
    elif item1688_ids and source_item_ids:
        try:
            resolved = _db(main_window).get_item1688_ids_by_offer_ids(source_item_ids)
            if resolved:
                seen = set(item1688_ids)
                for rid in resolved:
                    if rid not in seen:
                        seen.add(rid)
                        item1688_ids.append(rid)
        except Exception as e:
            pass
    if item1688_ids:
        try:
            db = _db(main_window)
            now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            with db.lock:
                conn = db.get_connection()
                cursor = conn.cursor()
                for cid in item1688_ids:
                    try:
                        db._execute_sql(cursor, "UPDATE item1688 SET last_publish_fail_at = ? WHERE id = ?", (now_str, cid))
                    except Exception as e:
                        _mgmt_log(main_window, f"写入1688发布失败时间失败 id={cid}: {e}")
                conn.commit()
        except Exception as e:
            _mgmt_log(main_window, f"写入1688发布失败列表到数据库失败: {e}")


class _FlushBatchWorker(QThread):
    """子线程中执行整批写库，避免主线程卡死。MySQL 下为一次性 JSON 提交、库内解包。"""
    def __init__(self, db, records):
        super().__init__()
        self.db = db
        self.records = records
        self.written = 0

    def run(self):
        try:
            _publish_debug_log("步骤: 写库子线程 开始 flush_publish_batch_to_db")
            self.written = self.db.flush_publish_batch_to_db(self.records)
            _publish_debug_log("步骤: 写库子线程 完成, 写入 " + str(self.written) + " 条")
        except Exception as e:
            _publish_debug_log("步骤: 写库子线程 异常 " + str(e))
            self.written = 0


def _flush_publish_batch_and_refresh(main_window, publish_success_records):
    """发一条插一条：每条发布成功时已立即写库，此处仅刷新界面。若从「未同步的发布记录」弹窗点同步，则读取该 JSON 一次性写库后刷新（兼容旧文件）。"""
    json_path = getattr(main_window, "_publish_batch_json_path", None)
    records_to_flush = None
    if json_path and os.path.isfile(json_path):
        try:
            with open(json_path, "r", encoding="utf-8") as f:
                records_to_flush = json.load(f)
            if not isinstance(records_to_flush, list) or not records_to_flush:
                records_to_flush = None
        except Exception as e:
            _mgmt_log(main_window, f"[发布批次] 读取 JSON 失败: {e}")
    if records_to_flush:
        _mgmt_log(main_window, f"[发布批次] 正在将未同步的 JSON 写入数据库，共 {len(records_to_flush)} 条…")
        db = _db(main_window)
        worker = _FlushBatchWorker(db, records_to_flush)
        def _on_flush_done():
            n = worker.written
            _mgmt_log(main_window, f"[发布批次] 已写入 {n} 条" if n else "[发布批次] 写库未成功")
            try:
                if json_path and os.path.isfile(json_path):
                    os.remove(json_path)
            except Exception:
                pass
            setattr(main_window, "_publish_batch_json_path", None)
            if getattr(db, "invalidate_connection_ro", None):
                db.invalidate_connection_ro()
            setattr(main_window, "collected_mgmt_use_main_on_next_refresh", True)
            _invalidate_collected_mgmt_cache(main_window)
            _recalc_count_stats_then_update_filter_counts(main_window, async_run=False)
            _refresh_table(main_window)
            if getattr(main_window, "collected_mgmt_publish_filter", None) == "published":
                my_shop_id = getattr(main_window, "last_my_shop_id_for_published", None) or _resolve_my_shop_id(main_window)
                if my_shop_id:
                    _load_published_list_with_shop_id(main_window, my_shop_id, "collected_mgmt")
        worker.finished.connect(_on_flush_done)
        worker.start()
        return
    _publish_debug_log("步骤: 发布批次结束，刷新界面")
    n = len(publish_success_records) if isinstance(publish_success_records, list) else 0
    if n:
        _mgmt_log(main_window, f"[发布批次] 本批 {n} 条已逐条写入数据库，正在刷新列表")
    if getattr(_db(main_window), "invalidate_connection_ro", None):
        _db(main_window).invalidate_connection_ro()
    setattr(main_window, "collected_mgmt_use_main_on_next_refresh", True)
    _invalidate_collected_mgmt_cache(main_window)
    setattr(main_window, "_publish_batch_json_path", None)
    _recalc_count_stats_then_update_filter_counts(main_window, async_run=False)
    _refresh_table(main_window)
    # 若當前在「已發」篩選，立即從 DB 重載已發列表並渲染，無需用戶點同步即可看到剛發布的記錄
    if getattr(main_window, "collected_mgmt_publish_filter", None) == "published":
        my_shop_id = getattr(main_window, "last_my_shop_id_for_published", None) or _resolve_my_shop_id(main_window)
        if not my_shop_id and isinstance(publish_success_records, list) and publish_success_records:
            my_shop_id = (publish_success_records[0].get("my_shop_id") or "").strip()
        if my_shop_id:
            _load_published_list_with_shop_id(main_window, my_shop_id, "collected_mgmt")
    _publish_debug_log("步骤: 刷新完成")


def _check_unsynced_publish_batch_and_prompt(main_window):
    """进入商品管理页时调用：若存在未同步的发布批次 JSON，弹窗提示。当前正在发布的批次（_publish_batch_json_path）不提示，避免用户切标签时误报「中途中断」。"""
    d = _publish_batch_json_dir()
    if not os.path.isdir(d):
        return
    import glob
    pattern = os.path.join(d, "publish_batch_*.json")
    files = glob.glob(pattern)
    if not files:
        return
    # 按修改时间取最新一个
    files.sort(key=lambda p: os.path.getmtime(p), reverse=True)
    current_batch_path = getattr(main_window, "_publish_batch_json_path", None)
    for path in files:
        try:
            # 若是当前正在发布的批次（用户只是切到别的标签，发布仍在后台进行），不弹窗
            if path == current_batch_path:
                continue
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, list) and len(data) > 0:
                n = len(data)
                # 按店铺统计，说清楚是哪个店铺未同步
                shop_counts = {}
                for rec in data:
                    if not isinstance(rec, dict):
                        continue
                    sid = (rec.get("my_shop_id") or "").strip()
                    nick = (rec.get("shop_nick") or "").strip()
                    key = (sid or "未识别店铺", nick or "")
                    shop_counts[key] = shop_counts.get(key, 0) + 1
                parts = []
                for (sid, nick), cnt in sorted(shop_counts.items(), key=lambda x: -x[1]):
                    if sid == "未识别店铺":
                        parts.append(f"未识别店铺 {cnt} 条")
                    else:
                        label = f"{nick} (uid={sid})" if nick else f"uid={sid}"
                        parts.append(f"店铺 {label} 共 {cnt} 条")
                shop_desc = "；".join(parts) if parts else f"共 {n} 条"
                box = QMessageBox(main_window)
                box.setWindowTitle("未同步的发布记录")
                box.setText(f"检测到未同步到数据库的发布记录（可能为上次未完成同步或程序异常退出）：\n\n{shop_desc}\n\n是否现在同步到数据库？")
                btn_sync = box.addButton("提交同步", QMessageBox.ButtonRole.AcceptRole)
                btn_delete = box.addButton("删除json", QMessageBox.ButtonRole.DestructiveRole)
                btn_cancel = box.addButton("取消", QMessageBox.ButtonRole.RejectRole)
                box.exec()
                if box.clickedButton() == btn_sync:
                    setattr(main_window, "_publish_batch_json_path", path)
                    _flush_publish_batch_and_refresh(main_window, None)
                elif box.clickedButton() == btn_delete:
                    try:
                        os.remove(path)
                        _mgmt_log(main_window, "已删除未同步的发布批次 JSON，后续不再提醒。")
                    except Exception as e:
                        _mgmt_log(main_window, "删除 JSON 失败: %s" % e)
                return
        except Exception:
            continue


def _on_search_changed(main_window, tab_prefix: str = None):
    """搜索框内容变化：回到第 1 页并重新渲染当前列表。tab_prefix 非空时用于数据分析页。"""
    if tab_prefix is not None:
        main_window._refresh_tab_prefix = tab_prefix
    prefix = getattr(main_window, "_refresh_tab_prefix", "collected_mgmt")
    setattr(main_window, f"{prefix}_shop_page", 1)
    setattr(main_window, f"{prefix}_db_page", 1)
    if _get_publish_filter(main_window) == "published":
        _render_shop_page(main_window)
    else:
        _render_db_page(main_window)


def _source_platform_from_row_data(rd):
    if not isinstance(rd, dict):
        return "xianyu"
    p = (rd.get("platform") or "").strip().lower()
    if p == "1688":
        return "1688"
    if rd.get("_is_1688"):
        return "1688"
    return "xianyu"


def _open_mgmt_table_id_in_browser(main_window, row, column):
    """商品管理表：列5=源商品ID、列6=本店商品ID，用本机默认浏览器打开对应链接。复用供单击/双击。"""
    if column not in (5, 6):
        return
    tbl = getattr(main_window, "collected_mgmt_table", None)
    if not tbl or row < 0 or row >= tbl.rowCount():
        return
    it = tbl.item(row, column)
    raw = (it.text() or "").strip() if it else ""
    if not raw or raw == "-":
        return
    w0 = tbl.cellWidget(row, 0)
    platform = _source_platform_from_row_data(w0.property("row_data") if w0 is not None else None)
    if column == 6:
        url = _GOOFISH_ITEM_URL.format(item_id=raw)
    else:
        url = _ALIBABA_1688_OFFER_URL.format(offer_id=raw) if platform == "1688" else _GOOFISH_ITEM_URL.format(item_id=raw)
    try:
        webbrowser.open(url)
    except Exception as e:
        _mgmt_log(main_window, f"打开链接失败: {e}")


def _on_table_cell_double_clicked(main_window, row, column):
    """双击「标题」(列1) 时用源商品ID 打开源商品详情页。双击列5/列6 也用默认浏览器打开。此槽只连接了 collected_mgmt_table。"""
    tbl = getattr(main_window, "collected_mgmt_table", None)
    if not tbl or row < 0 or row >= tbl.rowCount():
        return

    # 列5=源商品ID、列6=本店商品ID：单击/双击均复用默认浏览器打开
    if column in (5, 6):
        _open_mgmt_table_id_in_browser(main_window, row, column)
        return

    # 双击标题：用 row_data 中的 source_item_id 打开源商品链接
    if column == 1:
        w = tbl.cellWidget(row, 0)
        if w is not None:
            row_data = w.property("row_data")
            if isinstance(row_data, dict):
                raw = str(row_data.get("source_item_id") or "").strip()
                if raw and raw != "-":
                    platform = _source_platform_from_row_data(row_data)
                    url = _ALIBABA_1688_OFFER_URL.format(offer_id=raw) if platform == "1688" else _GOOFISH_ITEM_URL.format(item_id=raw)
                    try:
                        webbrowser.open(url)
                    except Exception as e:
                        _mgmt_log(main_window, f"打开链接失败: {e}")
        return
    if column != 4:
        return
    from ui_tab_collected_mgmt_pkg.common import _get_publish_filter
    pf = _get_publish_filter(main_window)
    if pf in ("all", "failed"):
        return
    it = tbl.item(row, column)
    raw = (it.text() or "").strip() if it else ""
    if not raw or raw == "-":
        return
    w0 = tbl.cellWidget(row, 0)
    platform = _source_platform_from_row_data(w0.property("row_data") if w0 is not None else None)
    url = _ALIBABA_1688_OFFER_URL.format(offer_id=raw) if platform == "1688" else _GOOFISH_ITEM_URL.format(item_id=raw)
    try:
        webbrowser.open(url)
    except Exception as e:
        _mgmt_log(main_window, f"打开链接失败: {e}")


def _do_delete_and_republish(main_window):
    """删旧发新：仅已发布模式下可用。用本店要删除的商品数据发布，先发布后删除；转聊默认继承原商品。"""
    if _get_publish_filter(main_window) != "published":
        QMessageBox.warning(main_window, "提示", "请切换到「已发布」并勾选要操作的商品后再点击「删旧发新」。")
        return
    selected = _get_selected_rows(main_window)
    if not selected:
        QMessageBox.warning(main_window, "提示", "请先勾选要操作的商品")
        return
    default_set_relay = any((r.get("relay_chat") for _, r in selected))
    opts = _show_publish_confirm_dialog(main_window, selected, default_set_relay=default_set_relay)
    if opts is None:
        return
    if not any(r.get("my_item_id") for _, r in selected):
        QMessageBox.warning(main_window, "提示", "选中的商品没有本店商品ID，无法执行删旧发新。")
        return

    def after():
        if not main_window._need_cookie():
            return
        captured_cookie = dict(main_window.cookie_dict) if getattr(main_window, "cookie_dict", None) else {}
        captured_webview = getattr(main_window, "_main_webview", None)
        if callable(getattr(main_window, "_current_webview", None)):
            captured_webview = main_window._current_webview() or captured_webview
        captured_my_shop_id = _resolve_my_shop_id(main_window)
        _mgmt_log(main_window, "删旧发新：优先从数据库快照发布（标题/描述/价格/图片已存库），无快照再调闲鱼详情 API。")
        selected_full = []
        old_my_item_ids = []
        db_ids = [r["id"] for _, r in selected]
        try:
            full_rows = _db(main_window).get_collected_items_by_ids(db_ids)
        except Exception as e:
            _mgmt_log(main_window, f"读取采集记录失败: {e}")
            QMessageBox.warning(main_window, "错误", f"读取采集记录失败：{e}")
            return
        id_to_full = {row["id"]: row for row in full_rows}

        def _get_publish_snapshot_from_mine_json(mine_json_str):
            if not mine_json_str:
                return None
            try:
                obj = json.loads(mine_json_str) if isinstance(mine_json_str, str) else mine_json_str
                snap = obj.get("publish_snapshot") if isinstance(obj, dict) else None
                if not snap or not isinstance(snap, dict):
                    return None
                if snap.get("image_urls") or snap.get("main_pic"):
                    return snap
                return None
            except (json.JSONDecodeError, TypeError):
                return None

        def run():
            from fetch_item_detail import fetch_item_detail_with_fallback
            from ui_tab_collect import _build_source_json_from_detail
            need_api_count = 0
            for i, (_, r) in enumerate(selected):
                my_item_id = r.get("my_item_id")
                if not my_item_id:
                    continue
                full = id_to_full.get(r["id"]) or {}
                snapshot = _get_publish_snapshot_from_mine_json(full.get("mine_json"))
                if snapshot:
                    source_json_str = json.dumps(snapshot, ensure_ascii=False)
                    title = (snapshot.get("title") or snapshot.get("desc") or full.get("title") or r.get("title") or "")[:256]
                    row_data = {
                        "id": r["id"],
                        "source_item_id": r.get("source_item_id") or my_item_id,
                        "title": title,
                        "source_json": source_json_str,
                        "relay_chat": r.get("relay_chat", 0),
                    }
                    selected_full.append((len(selected_full), row_data))
                    old_my_item_ids.append(my_item_id)
                    continue
                need_api_count += 1
                _mgmt_log(main_window, f"无库内快照，拉取本店商品详情 item_id={my_item_id}…")
                try:
                    result = fetch_item_detail_with_fallback(
                        my_item_id,
                        getattr(main_window, "cookie_str", "") or "",
                        main_window,
                        lambda m: _mgmt_log(main_window, m),
                    )
                except Exception as e:
                    _mgmt_log(main_window, f"拉取本店商品详情失败 {my_item_id}: {e}")
                    continue
                if not result.get("success"):
                    _mgmt_log(main_window, f"拉取本店商品详情失败 {my_item_id}: {result.get('error', '')}")
                    continue
                try:
                    _, source_json_str = _build_source_json_from_detail(result)
                except Exception as e:
                    _mgmt_log(main_window, f"构建发布数据失败 {my_item_id}: {e}")
                    continue
                data = result.get("data") or {}
                row_data = {
                    "id": r["id"],
                    "source_item_id": r.get("source_item_id") or my_item_id,
                    "title": (data.get("title") or "")[:256],
                    "source_json": source_json_str,
                    "relay_chat": r.get("relay_chat", 0),
                }
                selected_full.append((len(selected_full), row_data))
                old_my_item_ids.append(my_item_id)
            if need_api_count:
                _mgmt_log(main_window, f"删旧发新：{len(selected_full) - need_api_count} 条从数据库快照发布，{need_api_count} 条从闲鱼 API 拉取。")
            else:
                _mgmt_log(main_window, "删旧发新：全部从数据库快照发布，未调闲鱼详情 API。")

            def on_main():
                if not selected_full:
                    QMessageBox.warning(main_window, "提示", "未能拉取到本店商品详情，请检查网络或 Cookie 后重试。")
                    return
                use_source_addr, swap_main_image, premium_pct, fixed_markup, set_relay_after, use_ai_rewrite, inventory_override = opts
                rewritten_list = None
                if use_ai_rewrite:
                    cfg = _get_deepseek_config()
                    api_key = (cfg.get("api_key") or os.environ.get("DEEPSEEK_API_KEY") or "").strip()
                    base_url = str(cfg.get("base_url") or "https://api.deepseek.com").strip()
                    model = str(cfg.get("model") or "deepseek-chat").strip()
                    prompt = str(cfg.get("prompt") or "").strip()
                    weigui = str(cfg.get("weigui") or "").strip()
                    if api_key:
                        _mgmt_log(main_window, "【删旧发新】正在用 AI 改写标题与描述…")
                        rewritten_list = _batch_rewrite_with_deepseek(main_window, selected_full, api_key, base_url, model, prompt, weigui)
                _mgmt_log(main_window, f"本店商品详情已拉取，共 {len(selected_full)} 条，开始发布（发布成功后再删除旧商品）。")
                _publish_next(
                    main_window, 0, selected_full, use_source_addr, [], [],
                    premium_pct=premium_pct, fixed_markup=fixed_markup, set_relay_after=set_relay_after,
                    rewritten_list=rewritten_list, swap_main_image=swap_main_image, inventory_override=inventory_override,
                    my_shop_id_override=captured_my_shop_id,
                    cookie_dict_override=captured_cookie,
                    webview_override=captured_webview,
                    on_publish_batch_done=lambda: _batch_delete_shop_items_only(
                        main_window, old_my_item_ids,
                        on_all_done=lambda: (_mgmt_log(main_window, "旧商品已删除，已刷新列表。") or _refresh_table(main_window)),
                        cookie_dict=captured_cookie,
                        webview=captured_webview,
                    ),
                )

            QTimer.singleShot(0, on_main)

        threading.Thread(target=run, daemon=True).start()

    main_window._get_web_cookie_then(after)


def _get_db():
    """获取全局 DB 实例（用于 system_settings 等），不依赖 main_window。"""
    from db import db_manager
    return db_manager


def _get_deepseek_config():
    """获取 AI 发布改文案配置：优先本地（global_config.yml），本地无值再用数据库 system_settings 做备份。返回 dict：api_key, base_url, model, prompt, weigui。"""
    defaults = {"api_key": "", "base_url": "https://api.deepseek.com", "model": "deepseek-chat", "prompt": "", "weigui": ""}
    out = dict(defaults)
    try:
        from config import Config
        cfg = Config()
    except Exception:
        cfg = None
    db = None
    try:
        db = _get_db()
    except Exception:
        pass
    for key, attr in [
        ("DEEPSEEK.api_key", "api_key"),
        ("DEEPSEEK.base_url", "base_url"),
        ("DEEPSEEK.model", "model"),
        ("DEEPSEEK.prompt", "prompt"),
        ("DEEPSEEK.weigui", "weigui"),
    ]:
        # 1) 本地优先
        local_val = ""
        if cfg is not None:
            local_val = (cfg.get(key) or "").strip()
        if attr == "base_url" and not local_val:
            local_val = defaults["base_url"]
        if attr == "model" and not local_val:
            local_val = defaults["model"]
        if local_val:
            out[attr] = local_val
        else:
            # 2) 本地没有则用数据库备份
            if db:
                try:
                    v = db.get_system_setting(key)
                    if v is not None and (v or "").strip():
                        out[attr] = (v or "").strip()
                    else:
                        out[attr] = defaults.get(attr, "")
                except Exception:
                    out[attr] = defaults.get(attr, "")
            else:
                out[attr] = defaults.get(attr, "")
    return out


def _save_deepseek_config(api_key: str, base_url: str, model: str, prompt: str, weigui: str):
    """保存 AI 发布改文案配置到数据库（system_settings）并同步到 global_config.yml，迁移数据库时配置会一起带走。"""
    try:
        db = _get_db()
        if db:
            db.set_system_setting("DEEPSEEK.api_key", api_key or "", "AI改文案 API Key")
            db.set_system_setting("DEEPSEEK.base_url", base_url or "https://api.deepseek.com", "AI改文案 API 地址")
            db.set_system_setting("DEEPSEEK.model", model or "deepseek-chat", "AI改文案 模型")
            db.set_system_setting("DEEPSEEK.prompt", prompt or "", "AI改文案 提示词")
            db.set_system_setting("DEEPSEEK.weigui", weigui or "", "AI改文案 补充违禁词")
    except Exception:
        pass
    try:
        from config import Config
        cfg = Config()
        cfg.set("DEEPSEEK.api_key", api_key or "")
        cfg.set("DEEPSEEK.base_url", base_url or "https://api.deepseek.com")
        cfg.set("DEEPSEEK.model", model or "deepseek-chat")
        cfg.set("DEEPSEEK.prompt", prompt or "")
        cfg.set("DEEPSEEK.weigui", weigui or "")
        cfg.save()
    except Exception:
        pass


def _show_ai_config_dialog(main_window):
    """打开 AI 配置对话框：选择模型、配置 Key、设置提示词。保存到数据库 + global_config.yml。"""
    cfg = _get_deepseek_config()
    api_key = cfg.get("api_key") or ""
    base_url = cfg.get("base_url") or "https://api.deepseek.com"
    model = cfg.get("model") or "deepseek-chat"
    prompt = cfg.get("prompt") or ""
    weigui = cfg.get("weigui") or ""
    dlg = QDialog(main_window)
    dlg.setWindowTitle("AI 配置（发布前改文案）")
    dlg.setMinimumWidth(520)
    layout = QVBoxLayout(dlg)
    form = QFormLayout()
    model_combo = QComboBox()
    model_combo.setEditable(True)
    model_combo.addItems(["deepseek-chat", "deepseek-reasoner"])
    model_combo.setCurrentText(model)
    form.addRow("AI 模型：", model_combo)
    key_edit = QLineEdit()
    key_edit.setPlaceholderText("如 sk-xxx，勿提交到版本库")
    key_edit.setEchoMode(QLineEdit.EchoMode.Password)
    key_edit.setText(api_key)
    form.addRow("API Key：", key_edit)
    base_edit = QLineEdit()
    base_edit.setPlaceholderText("默认 https://api.deepseek.com")
    base_edit.setText(base_url)
    form.addRow("API 地址：", base_edit)
    layout.addLayout(form)
    layout.addWidget(QLabel("提示词（留空则使用内置默认）："))
    prompt_edit = QTextEdit()
    prompt_edit.setPlaceholderText("用于生成商品标题与描述的提示词，可包含 {product_text}、{weigui} 等占位符。留空则使用默认提示词。")
    prompt_edit.setPlainText(prompt)
    prompt_edit.setMinimumHeight(120)
    layout.addWidget(prompt_edit)
    layout.addWidget(QLabel("补充违禁词/规则（对应 {weigui}，留空则 AI 自行判断）："))
    weigui_edit = QLineEdit()
    weigui_edit.setPlaceholderText("如：禁止出现：假货、仿品、正品保证…")
    weigui_edit.setText(weigui)
    layout.addWidget(weigui_edit)
    btns = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel | QDialogButtonBox.StandardButton.Save)
    btns.button(QDialogButtonBox.StandardButton.Save).setText("保存")
    btns.rejected.connect(dlg.reject)

    def _save():
        try:
            api_key = key_edit.text().strip()
            base_url = (base_edit.text() or "").strip() or "https://api.deepseek.com"
            model = (model_combo.currentText() or "").strip() or "deepseek-chat"
            prompt = prompt_edit.toPlainText().strip()
            weigui = weigui_edit.text().strip()
            _save_deepseek_config(api_key, base_url, model, prompt, weigui)
            QMessageBox.information(main_window, "提示", "AI 配置已保存（已写入数据库与本地配置，迁移库时会一并带走）。")
            dlg.accept()
        except Exception as e:
            QMessageBox.warning(main_window, "错误", f"保存失败：{e}")

    btns.accepted.connect(_save)
    layout.addWidget(btns)
    dlg.exec()


def _show_publish_confirm_dialog(main_window, selected, default_set_relay=None):
    """发布前二次确认对话框。返回 (use_source_addr, swap_main_image, premium_pct, fixed_markup, set_relay_after, use_ai_rewrite, inventory_override) 或 None（取消）。inventory_override：0 表示使用采集数量，>0 表示全部/每 SKU 使用该数量。"""
    try:
        from config import Config
        cfg = Config()
        last_use_percent = cfg.get("PUBLISH.last_use_percent", True)
        last_premium_pct = max(80, min(200, int(cfg.get("PUBLISH.last_premium_pct", 100))))
        last_fixed_markup = max(0, min(9999, float(cfg.get("PUBLISH.last_fixed_markup", 0))))
    except Exception:
        last_use_percent = True
        last_premium_pct = 100
        last_fixed_markup = 0.0

    dlg = QDialog(main_window)
    dlg.setWindowTitle("发布确认")
    layout = QVBoxLayout(dlg)
    layout.addWidget(QLabel(f"已选中 {len(selected)} 件商品，请确认以下选项后点击「发布」。"))
    form = QFormLayout()
    use_addr_cb = QCheckBox("使用上家地址")
    use_addr_cb.setChecked(True)
    form.addRow("地址：", use_addr_cb)
    swap_main_cb = QCheckBox("调换主图")
    swap_main_cb.setChecked(True)
    swap_main_cb.setToolTip("若原商品有多张图，将第二张作为主图、第一张放到第二张位置")
    form.addRow("", swap_main_cb)
    # 溢价方式：按百分比 / 固定加价 二选一，默认使用上次设置
    rb_percent = QRadioButton("按百分比溢价")
    rb_fixed = QRadioButton("固定加价")
    rb_percent.setChecked(last_use_percent)
    rb_fixed.setChecked(not last_use_percent)
    price_group = QButtonGroup(dlg)
    price_group.addButton(rb_percent)
    price_group.addButton(rb_fixed)
    price_row = QHBoxLayout()
    price_row.addWidget(rb_percent)
    price_row.addWidget(rb_fixed)
    price_row.addStretch(1)
    form.addRow("加价方式：", price_row)
    premium_spin = QSpinBox()
    premium_spin.setRange(80, 200)
    premium_spin.setValue(last_premium_pct)
    premium_spin.setSuffix(" %")
    form.addRow("溢价百分比：", premium_spin)
    fixed_spin = QDoubleSpinBox()
    fixed_spin.setRange(0, 9999)
    fixed_spin.setValue(last_fixed_markup)
    fixed_spin.setDecimals(2)
    fixed_spin.setSuffix(" 元")
    fixed_spin.setEnabled(not last_use_percent)
    premium_spin.setEnabled(last_use_percent)
    form.addRow("固定加价：", fixed_spin)

    def _on_price_mode_changed():
        use_percent = rb_percent.isChecked()
        premium_spin.setEnabled(use_percent)
        fixed_spin.setEnabled(not use_percent)
        if use_percent:
            fixed_spin.setValue(0)
        else:
            premium_spin.setValue(100)

    rb_percent.toggled.connect(_on_price_mode_changed)
    rb_fixed.toggled.connect(_on_price_mode_changed)

    set_relay_cb = QCheckBox("发布成功后为本次选中商品开启转聊")
    set_relay_cb.setChecked(bool(default_set_relay) if default_set_relay is not None else True)
    form.addRow("转聊：", set_relay_cb)
    inventory_spin = QSpinBox()
    inventory_spin.setRange(0, 9999)
    inventory_spin.setValue(0)
    inventory_spin.setSpecialValueText("使用采集数量")
    inventory_spin.setToolTip("0 表示使用采集时的库存；大于 0 时本次发布全部商品（含多 SKU 的每个规格）均使用该数量")
    form.addRow("设置库存：", inventory_spin)
    use_ai_rewrite_cb = QCheckBox("发布前用 AI 改写标题与描述（伪原创）")
    use_ai_rewrite_cb.setChecked(True)
    use_ai_rewrite_cb.setToolTip("使用 DeepSeek 生成符合产品属性与关键字的伪原创标题与描述，需在 global_config.yml 配置 DEEPSEEK.api_key")
    form.addRow("AI改文案：", use_ai_rewrite_cb)
    layout.addLayout(form)
    btns = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel | QDialogButtonBox.StandardButton.Ok)
    btns.setCenterButtons(True)
    btns.button(QDialogButtonBox.StandardButton.Ok).setText("发布")
    btns.rejected.connect(dlg.reject)
    btns.accepted.connect(dlg.accept)
    layout.addWidget(btns)
    if dlg.exec() != QDialog.DialogCode.Accepted:
        return None
    use_ai_rewrite = use_ai_rewrite_cb.isChecked()
    swap_main = swap_main_cb.isChecked()
    use_percent = rb_percent.isChecked()
    try:
        from config import Config
        cfg = Config()
        cfg.set("PUBLISH.last_use_percent", use_percent)
        cfg.set("PUBLISH.last_premium_pct", premium_spin.value())
        cfg.set("PUBLISH.last_fixed_markup", fixed_spin.value())
        cfg.save()
    except Exception:
        pass
    inv_val = inventory_spin.value()
    inventory_override = inv_val if (inv_val and inv_val > 0) else None
    if use_percent:
        return (use_addr_cb.isChecked(), swap_main, premium_spin.value(), 0.0, set_relay_cb.isChecked(), use_ai_rewrite, inventory_override)
    return (use_addr_cb.isChecked(), swap_main, 100, fixed_spin.value(), set_relay_cb.isChecked(), use_ai_rewrite, inventory_override)


def _show_collect_and_publish_confirm_dialog(main_window):
    """边采边发二次确认：与发布确认相同的选项 + 选择发布店铺（仅当前在线的店铺）。返回 (opts_tuple, im_index) 或 None。"""
    try:
        from config import Config
        cfg = Config()
        last_use_percent = cfg.get("PUBLISH.last_use_percent", True)
        last_premium_pct = max(80, min(200, int(cfg.get("PUBLISH.last_premium_pct", 100))))
        last_fixed_markup = max(0, min(9999, float(cfg.get("PUBLISH.last_fixed_markup", 0))))
    except Exception:
        last_use_percent = True
        last_premium_pct = 100
        last_fixed_markup = 0.0

    try:
        from ui_tab_im import get_im_online_by_tab_index, get_display_name_for_user
    except ImportError:
        get_im_online_by_tab_index = lambda idx: False
        get_display_name_for_user = lambda mw, idx: "店铺%d" % (idx + 1)

    users = getattr(main_window, "_im_users", None) or []
    online_shops = [(i, get_display_name_for_user(main_window, i)) for i in range(len(users)) if get_im_online_by_tab_index(i)]
    if not online_shops:
        QMessageBox.warning(main_window, "边采边发", "当前没有在线的店铺，请先在 IM 中登录至少一个店铺（全局设置中该店铺「是否在线」为「是」）后再试。")
        return None

    dlg = QDialog(main_window)
    dlg.setWindowTitle("边采边发确认")
    layout = QVBoxLayout(dlg)
    layout.addWidget(QLabel("边采边发：采集队列执行时将在延时空隙按以下设置发布待发商品，请选择发布店铺并确认选项。"))
    form = QFormLayout()
    shop_combo = QComboBox()
    for idx, label in online_shops:
        shop_combo.addItem(label, idx)
    shop_combo.setCurrentIndex(0)
    form.addRow("选择发布店铺：", shop_combo)
    use_addr_cb = QCheckBox("使用上家地址")
    use_addr_cb.setChecked(True)
    form.addRow("地址：", use_addr_cb)
    swap_main_cb = QCheckBox("调换主图")
    swap_main_cb.setChecked(True)
    swap_main_cb.setToolTip("若原商品有多张图，将第二张作为主图、第一张放到第二张位置")
    form.addRow("", swap_main_cb)
    rb_percent = QRadioButton("按百分比溢价")
    rb_fixed = QRadioButton("固定加价")
    rb_percent.setChecked(last_use_percent)
    rb_fixed.setChecked(not last_use_percent)
    price_group = QButtonGroup(dlg)
    price_group.addButton(rb_percent)
    price_group.addButton(rb_fixed)
    price_row = QHBoxLayout()
    price_row.addWidget(rb_percent)
    price_row.addWidget(rb_fixed)
    price_row.addStretch(1)
    form.addRow("加价方式：", price_row)
    premium_spin = QSpinBox()
    premium_spin.setRange(80, 200)
    premium_spin.setValue(last_premium_pct)
    premium_spin.setSuffix(" %")
    form.addRow("溢价百分比：", premium_spin)
    fixed_spin = QDoubleSpinBox()
    fixed_spin.setRange(0, 9999)
    fixed_spin.setValue(last_fixed_markup)
    fixed_spin.setDecimals(2)
    fixed_spin.setSuffix(" 元")
    fixed_spin.setEnabled(not last_use_percent)
    premium_spin.setEnabled(last_use_percent)
    form.addRow("固定加价：", fixed_spin)

    def _on_price_mode_changed():
        use_percent = rb_percent.isChecked()
        premium_spin.setEnabled(use_percent)
        fixed_spin.setEnabled(not use_percent)
        if use_percent:
            fixed_spin.setValue(0)
        else:
            premium_spin.setValue(100)

    rb_percent.toggled.connect(_on_price_mode_changed)
    rb_fixed.toggled.connect(_on_price_mode_changed)

    set_relay_cb = QCheckBox("发布成功后为本次选中商品开启转聊")
    set_relay_cb.setChecked(True)
    form.addRow("转聊：", set_relay_cb)
    inventory_spin = QSpinBox()
    inventory_spin.setRange(0, 9999)
    inventory_spin.setValue(0)
    inventory_spin.setSpecialValueText("使用采集数量")
    inventory_spin.setToolTip("0 表示使用采集时的库存；大于 0 时本次发布全部商品（含多 SKU 的每个规格）均使用该数量")
    form.addRow("设置库存：", inventory_spin)
    use_ai_rewrite_cb = QCheckBox("发布前用 AI 改写标题与描述（伪原创）")
    use_ai_rewrite_cb.setChecked(True)
    form.addRow("AI改文案：", use_ai_rewrite_cb)
    layout.addLayout(form)
    btns = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel | QDialogButtonBox.StandardButton.Ok)
    btns.setCenterButtons(True)
    btns.button(QDialogButtonBox.StandardButton.Ok).setText("开始边采边发")
    btns.rejected.connect(dlg.reject)
    btns.accepted.connect(dlg.accept)
    layout.addWidget(btns)
    if dlg.exec() != QDialog.DialogCode.Accepted:
        return None
    im_index = shop_combo.currentData()
    if im_index is None:
        im_index = online_shops[0][0]
    use_ai_rewrite = use_ai_rewrite_cb.isChecked()
    swap_main = swap_main_cb.isChecked()
    use_percent = rb_percent.isChecked()
    try:
        from config import Config
        cfg = Config()
        cfg.set("PUBLISH.last_use_percent", use_percent)
        cfg.set("PUBLISH.last_premium_pct", premium_spin.value())
        cfg.set("PUBLISH.last_fixed_markup", fixed_spin.value())
        cfg.save()
    except Exception:
        pass
    inv_val = inventory_spin.value()
    inventory_override = inv_val if (inv_val and inv_val > 0) else None
    if use_percent:
        opts = (use_addr_cb.isChecked(), swap_main, premium_spin.value(), 0.0, set_relay_cb.isChecked(), use_ai_rewrite, inventory_override)
    else:
        opts = (use_addr_cb.isChecked(), swap_main, 100, fixed_spin.value(), set_relay_cb.isChecked(), use_ai_rewrite, inventory_override)
    return (opts, im_index)


def _collect_log_edge(main_window, msg: str):
    """边采边发时同步到采集页日志，便于在采集结果区看到发布进度。"""
    sig = getattr(main_window, "collect_log_msg", None)
    if sig:
        sig.emit(msg)


def _edge_ts():
    """边采边发日志用时间戳，格式 HH:mm:ss。"""
    return datetime.now().strftime("%H:%M:%S")


def _edge_publish_start_with_rewritten(main_window, rewritten_list):
    """主线程：边采边发 AI 改写完成后，用与商品管理一致的完整发布流程执行发布（整批）。"""
    ctx = getattr(main_window, "_edge_publish_context", None)
    if not ctx:
        return
    if ctx.get("chunked") and ctx.get("_current_chunk_slice"):
        _edge_publish_chunk_then_next(main_window, rewritten_list)
        return
    setattr(main_window, "_edge_publish_context", None)
    n = len(ctx.get("selected") or [])
    _collect_log_edge(main_window, f"[边采边发] AI 改写返回，开始发布 {n} 条 @ {_edge_ts()}")
    _publish_next(
        main_window, 0, ctx["selected"], ctx["use_source_addr"], [], [],
        premium_pct=ctx["premium_pct"], fixed_markup=ctx["fixed_markup"], set_relay_after=ctx["set_relay_after"],
        rewritten_list=rewritten_list, swap_main_image=ctx["swap_main_image"], inventory_override=ctx.get("inventory_override"),
        my_shop_id_override=ctx["my_shop_id"], shop_nick_override=ctx["captured_shop_nick"],
        cookie_dict_override=ctx["captured_cookie_dict"], webview_override=ctx["captured_webview"],
        on_publish_batch_done=ctx["_batch_done"],
    )


_EDGE_REWRITE_CHUNK_SIZE = 10


def _submit_next_edge_rewrite_chunk(main_window):
    """边采边发：提交下一批（2条）给 AI 改写，改完后由 slot 发布该 2 条再调本函数直到发完。"""
    ctx = getattr(main_window, "_edge_publish_context", None)
    if not ctx or not ctx.get("chunked"):
        return
    selected = ctx["selected"]
    chunk_start = ctx.get("chunk_start", 0)
    chunk_end = min(chunk_start + _EDGE_REWRITE_CHUNK_SIZE, len(selected))
    slice_selected = selected[chunk_start:chunk_end]
    if not slice_selected:
        return
    ctx["_current_chunk_slice"] = slice_selected
    api_key = ctx.get("api_key", "")
    base_url = ctx.get("base_url", "https://api.deepseek.com")
    model = ctx.get("model", "deepseek-chat")
    prompt = ctx.get("prompt", "")
    weigui = ctx.get("weigui", "")
    bridge = getattr(main_window, "_edge_publish_bridge", None)
    if not bridge or not hasattr(bridge, "rewrite_done"):
        ctx["_batch_done"]()
        setattr(main_window, "_edge_publish_context", None)
        return

    n = len(slice_selected)
    _collect_log_edge(main_window, f"[边采边发] 发送 AI 改写 {n} 条 @ {_edge_ts()}")
    def _thread_rewrite():
        try:
            result = _batch_rewrite_with_deepseek(main_window, slice_selected, api_key, base_url, model, prompt, weigui)
            bridge.rewrite_done.emit(result)
        except Exception as e:
            _mgmt_log(main_window, f"[边采边发] AI 改写异常: {e}")
            bridge.rewrite_done.emit(None)

    threading.Thread(target=_thread_rewrite, daemon=True).start()


def _edge_publish_chunk_then_next(main_window, rewritten_list):
    """主线程：收到 AI 结果后先提交下一批给 AI，再发布本批（流水线，不等发布完成再提交下一批）。"""
    ctx = getattr(main_window, "_edge_publish_context", None)
    if not ctx or not ctx.get("_current_chunk_slice"):
        return
    slice_selected = ctx["_current_chunk_slice"]
    ctx["chunk_start"] = ctx.get("chunk_start", 0) + len(slice_selected)
    if "_current_chunk_slice" in ctx:
        del ctx["_current_chunk_slice"]
    _submit_next_edge_rewrite_chunk(main_window)
    _collect_log_edge(main_window, f"[边采边发] AI 改写返回，开始发布本批 {len(slice_selected)} 条 @ {_edge_ts()}")

    def _chunk_done():
        if ctx.get("chunk_start", 0) >= len(ctx["selected"]):
            ctx["_batch_done"]()
            setattr(main_window, "_edge_publish_context", None)

    _publish_next(
        main_window, 0, slice_selected, ctx["use_source_addr"], [], [],
        premium_pct=ctx["premium_pct"], fixed_markup=ctx["fixed_markup"], set_relay_after=ctx["set_relay_after"],
        rewritten_list=rewritten_list, swap_main_image=ctx["swap_main_image"], inventory_override=ctx.get("inventory_override"),
        my_shop_id_override=ctx["my_shop_id"], shop_nick_override=ctx["captured_shop_nick"],
        cookie_dict_override=ctx["captured_cookie_dict"], webview_override=ctx["captured_webview"],
        on_publish_batch_done=_chunk_done,
    )


def run_edge_publish_round(main_window, im_index, opts, on_done, edge_publish_limit=None):
    """边采边发时由主线程执行的一轮发布：优先用本批刚采集的 id 列表（_edge_publish_ids）取条数发布，保证发的是前面刚采集的；无则取待发前 N 条。"""
    use_source_addr, swap_main_image, premium_pct, fixed_markup, set_relay_after, use_ai_rewrite, inventory_override = opts
    edge_ids = getattr(main_window, "_edge_publish_ids", None)
    if (edge_publish_limit is not None and edge_publish_limit <= 0) and (not edge_ids or not isinstance(edge_ids, list) or len(edge_ids) == 0):
        if on_done:
            on_done()
        return
    try:
        from ui_tab_settings import _get_current_user_id
        user_id = _get_current_user_id()
    except Exception:
        user_id = None
    db = _db(main_window)
    _allowed_edge = get_pending_allowed_collector_usernames(db) if get_pending_allowed_collector_usernames else []
    _un_edge = (_allowed_edge[0] or "").strip() if _allowed_edge else ""
    if edge_ids and isinstance(edge_ids, list) and len(edge_ids) > 0:
        try:
            items = db.get_collected_items_by_ids(edge_ids)
            if _un_edge:
                items = [
                    r for r in (items or [])
                    if (r.get("collector_username") or "").strip() == _un_edge
                ]
            else:
                items = []
            setattr(main_window, "_edge_publish_ids", None)
        except Exception as e:
            _mgmt_log(main_window, f"[边采边发] 按本批 id 取待发失败: {e}")
            setattr(main_window, "_edge_publish_ids", None)
            if on_done:
                on_done()
            return
    else:
        setattr(main_window, "_edge_publish_ids", None)
        allowed = get_pending_allowed_collector_usernames(db) if get_pending_allowed_collector_usernames else None
        limit = 20
        if edge_publish_limit is not None and edge_publish_limit > 0:
            limit = min(max(1, int(edge_publish_limit)), 500)
        try:
            items = db.get_collected_items(
                limit=limit,
                offset=0,
                publish_status="pending",
                list_only=False,
                pending_collector_usernames=allowed,
                scope_user_ids=None,
            )
        except Exception as e:
            _mgmt_log(main_window, f"[边采边发] 获取待发列表失败: {e}")
            if on_done:
                on_done()
            return
    if not items:
        if on_done:
            on_done()
        return
    selected = [(i, row) for i, row in enumerate(items)]
    my_shop_id = _resolve_my_shop_id_by_index(main_window, im_index)
    captured_shop_nick = ""
    try:
        if user_id and my_shop_id and getattr(db, "get_shop_nickname_by_unb", None):
            captured_shop_nick = (db.get_shop_nickname_by_unb(user_id, my_shop_id) or "").strip()
    except Exception:
        pass
    users = getattr(main_window, "_im_users", None) or []
    captured_cookie_dict = dict(users[im_index].get("cookie_dict") or {}) if im_index < len(users) else {}
    captured_webview = main_window._webview_at_index(im_index) if getattr(main_window, "_webview_at_index", None) else getattr(main_window, "_main_webview", None)
    if not captured_cookie_dict and not captured_webview:
        _mgmt_log(main_window, "[边采边发] 该店铺无 Cookie/页面，跳过本轮回发")
        if on_done:
            on_done()
        return
    _mgmt_log(main_window, f"[边采边发] 本轮回发 {len(selected)} 条 店铺={captured_shop_nick or my_shop_id or '?'}")
    _collect_log_edge(main_window, f"[边采边发] 即将发布 {len(selected)} 条 店铺={captured_shop_nick or my_shop_id or '?'}")
    setattr(main_window, "_edge_publish_log_to_collect", True)
    setattr(main_window, "_collected_mgmt_batch_in_progress", True)
    setattr(main_window, "_publish_batch_success_records", [])
    setattr(main_window, "collected_mgmt_last_publish_fail_reasons", {})

    def _batch_done():
        setattr(main_window, "_collected_mgmt_batch_in_progress", False)
        setattr(main_window, "_edge_publish_log_to_collect", False)
        _recalc_count_stats_then_update_filter_counts(main_window, async_run=False)
        _refresh_table(main_window)
        if on_done:
            on_done()

    def _start_publish(rewritten_list=None):
        _publish_next(
            main_window, 0, selected, use_source_addr, [], [],
            premium_pct=premium_pct, fixed_markup=fixed_markup, set_relay_after=set_relay_after,
            rewritten_list=rewritten_list, swap_main_image=swap_main_image, inventory_override=inventory_override,
            my_shop_id_override=my_shop_id, shop_nick_override=captured_shop_nick,
            cookie_dict_override=captured_cookie_dict, webview_override=captured_webview,
            on_publish_batch_done=_batch_done,
        )

    if use_ai_rewrite:
        cfg = _get_deepseek_config()
        api_key = (cfg.get("api_key") or os.environ.get("DEEPSEEK_API_KEY") or "").strip()
        base_url = str(cfg.get("base_url") or "https://api.deepseek.com").strip()
        model = str(cfg.get("model") or "deepseek-chat").strip()
        prompt = str(cfg.get("prompt") or "").strip()
        weigui = str(cfg.get("weigui") or "").strip()
        if api_key:
            # 单独包（无控制台）下子线程首次 HTTP/SSL 易卡死，主线程先发一次请求做预热
            if getattr(sys, "frozen", False) and selected:
                try:
                    _mgmt_log(main_window, "[边采边发] 单独包初始化网络…")
                    from deepseek_rewrite import deepseek_rewrite_title_desc
                    deepseek_rewrite_title_desc("测", "测", api_key, base_url, model or None, prompt or None, weigui or None, timeout=8)
                except Exception:
                    pass
            # 单独包下在主线程同步调用 _batch_rewrite_with_deepseek 会卡死，一律放到子线程
            def _on_rewrite_done(rewritten_list):
                QTimer.singleShot(0, lambda: _start_publish(rewritten_list))

            bridge = getattr(main_window, "_edge_publish_bridge", None)
            if bridge and hasattr(bridge, "rewrite_done"):
                setattr(main_window, "_edge_publish_context", {
                    "selected": selected, "use_source_addr": use_source_addr, "swap_main_image": swap_main_image,
                    "premium_pct": premium_pct, "fixed_markup": fixed_markup, "set_relay_after": set_relay_after,
                    "my_shop_id": my_shop_id, "captured_shop_nick": captured_shop_nick,
                    "captured_cookie_dict": captured_cookie_dict, "captured_webview": captured_webview,
                    "inventory_override": inventory_override, "_batch_done": _batch_done,
                })
                n = len(selected)
                _collect_log_edge(main_window, f"[边采边发] 发送 AI 改写 {n} 条（本批采集数） @ {_edge_ts()}")
                def _thread_rewrite():
                    try:
                        result = _batch_rewrite_with_deepseek(main_window, selected, api_key, base_url, model, prompt, weigui)
                        bridge.rewrite_done.emit(result)
                    except Exception as e:
                        _mgmt_log(main_window, f"[边采边发] AI 改写异常: {e}")
                        bridge.rewrite_done.emit(None)
                threading.Thread(target=_thread_rewrite, daemon=True).start()
                return
            # 无 bridge 时也在子线程改写，避免单独包主线程卡死
            def _thread_rewrite_then_start():
                try:
                    import openai  # noqa: F401
                    from deepseek_rewrite import deepseek_rewrite_title_desc  # noqa: F401
                except Exception:
                    pass
                try:
                    result = _batch_rewrite_with_deepseek(main_window, selected, api_key, base_url, model, prompt, weigui)
                    _on_rewrite_done(result)
                except Exception as e:
                    _mgmt_log(main_window, f"[边采边发] AI 改写异常: {e}")
                    _on_rewrite_done(None)
            threading.Thread(target=_thread_rewrite_then_start, daemon=True).start()
            return
        else:
            rewritten_list = None
    else:
        rewritten_list = None
    _start_publish(rewritten_list)


def _get_title_desc_from_row(row_data: dict) -> tuple:
    """从 row_data 与 source_json 提取标题与描述。1688 用标题+属性+detailDesc 拼接后提交给 AI，与发布 fallback 一致。"""
    sj_str = row_data.get("source_json") or "{}"
    try:
        sj = json.loads(sj_str)
    except (json.JSONDecodeError, TypeError):
        sj = {}
    if row_data.get("_is_1688", False):
        tit = row_data.get("title") or "采集商品"
        attrs = sj.get("productAttributes", [])
        attrs_str = _format_1688_attrs_readable(attrs)
        desc_parts = [row_data.get("title"), attrs_str, sj.get("detailDesc", "")]
        desc = "\n".join(p for p in desc_parts if p) or tit or "采集商品"
        return (tit, desc)
    tit = row_data.get("title") or (sj.get("desc") or "")[:80] or "采集商品"
    desc = sj.get("desc") or tit
    return (tit, desc)


def _batch_rewrite_with_deepseek(main_window, selected, api_key: str, base_url: str, model: str = "", prompt: str = "", weigui: str = "", max_workers: int = 5) -> list:
    """并发调用 DeepSeek 改写本批选中商品的标题与描述。返回与 selected 同序的 [(title, desc, violation_info), ...]，失败项为 (None, None, None)。"""
    from deepseek_rewrite import deepseek_rewrite_title_desc
    tasks = []
    for _, row_data in selected:
        tit, desc = _get_title_desc_from_row(row_data)
        tasks.append((tit, desc))
    results = [None] * len(tasks)
    model = (model or "").strip() or "deepseek-chat"
    prompt = (prompt or "").strip()
    workers = min(max_workers, len(tasks)) if tasks else 1
    with ThreadPoolExecutor(max_workers=workers) as ex:
        future_to_i = {
            ex.submit(deepseek_rewrite_title_desc, tit, desc, api_key, base_url, model or None, prompt or None, weigui or None): i
            for i, (tit, desc) in enumerate(tasks)
        }
        for future in as_completed(future_to_i):
            i = future_to_i[future]
            try:
                r = future.result()
                results[i] = r if r else (None, None, None)
            except Exception:
                results[i] = (None, None, None)
    for idx, res in enumerate(results):
        if res:
            _log_rewrite_result_content(main_window, idx + 1, res)
    return results


def _log_rewrite_result_content(main_window, one_indexed: int, res):
    """把 AI 改文案单条返回的具体内容打印到日志（标题、描述、违规信息或无效时的 API 原始返回）。"""
    if not res or len(res) < 3:
        return
    title, desc, violation_info = (res[0], res[1], res[2] if len(res) > 2 else None)
    raw_text = res[3] if len(res) > 3 else None
    log = getattr(main_window, "rewrite_log_signal", None)
    if not log:
        return
    if isinstance(violation_info, dict) and violation_info.get("violation_detected"):
        reason = (violation_info.get("violation_reason") or "").strip() or "未返回原因"
        words = violation_info.get("violation_words") or []
        log.emit(f"【AI改文案】第 {one_indexed} 条 违规 → 原因: {reason}  违禁词: {', '.join(str(w) for w in words) if words else '无'}")
        return
    if title is not None or desc is not None:
        title_str = (title or "").strip()
        desc_str = (desc or "").strip()
        if title_str:
            log.emit(f"【AI改文案】第 {one_indexed} 条 标题: {title_str[:100]}{'…' if len(title_str) > 100 else ''}")
        if desc_str:
            preview = desc_str[:300].replace("\n", " ").strip()
            log.emit(f"【AI改文案】第 {one_indexed} 条 描述(前300字): {preview}{'…' if len(desc_str) > 300 else ''}")
        return
    log.emit(f"【AI改文案】第 {one_indexed} 条 返回无效（接口/解析失败或格式不符）")
    if raw_text is not None and (raw_text or "").strip():
        preview = (raw_text or "").strip()[:500].replace("\n", " ")
        log.emit(f"【AI改文案】第 {one_indexed} 条 API 原始返回（前500字）: {preview}{'…' if len((raw_text or '').strip()) > 500 else ''}")
    else:
        log.emit(f"【AI改文案】第 {one_indexed} 条 可能为请求异常或 API 返回为空，详见终端/日志")


def _batch_rewrite_with_deepseek_async(main_window, selected, api_key: str, base_url: str, model: str, prompt: str, weigui: str = "", max_workers: int = 10, on_result_callback=None, on_backend_error=None):
    """并发调用 DeepSeek 改写；每收到一条返回通过主窗口信号在主线程调用 on_result_callback(i, (title, desc, violation_info))。单条失败会重试一次。"""
    from deepseek_rewrite import deepseek_rewrite_title_desc
    tasks = []
    for _, row_data in selected:
        tit, desc = _get_title_desc_from_row(row_data)
        tasks.append((tit, desc))
    n_tasks = len(tasks)
    if n_tasks == 0:
        return
    model = (model or "").strip() or "deepseek-chat"
    prompt = (prompt or "").strip()
    workers = min(max_workers, n_tasks)

    def _is_valid_result(res):
        if not res or len(res) < 2:
            return False
        if res[0] is not None and res[1] is not None:
            return True
        if isinstance(res[2], dict) and res[2].get("violation_detected"):
            return True
        return False

    def _rewrite_once(i, tit, desc):
        if getattr(main_window, "rewrite_task_started_signal", None):
            main_window.rewrite_task_started_signal.emit(i)
        try:
            res = deepseek_rewrite_title_desc(tit, desc, api_key, base_url, model or None, prompt or None, weigui or None)
            res = res if res else (None, None, None)
            if _is_valid_result(res):
                return res
            res2 = deepseek_rewrite_title_desc(tit, desc, api_key, base_url, model or None, prompt or None, weigui or None)
            return res2 if res2 else (None, None, None)
        except Exception as e:
            try:
                res = deepseek_rewrite_title_desc(tit, desc, api_key, base_url, model or None, prompt or None, weigui or None) or (None, None, None)
                return res
            except Exception as e2:
                main_window.rewrite_log_signal.emit(f"【AI改文案】第 {i + 1} 条请求异常，重试后仍失败: {e2}")
                return (None, None, None)

    def run():
        try:
            main_window.rewrite_log_signal.emit(f"【AI改文案】后台已启动，共 {n_tasks} 条，最多 {workers} 路并发，失败重试一次")
            with ThreadPoolExecutor(max_workers=workers) as ex:
                future_to_i = {
                    ex.submit(_rewrite_once, i, tit, desc): i
                    for i, (tit, desc) in enumerate(tasks)
                }
                for future in as_completed(future_to_i):
                    i = future_to_i[future]
                    try:
                        res = future.result()
                        res = res if res else (None, None, None)
                    except Exception as e:
                        res = (None, None, None)
                        main_window.rewrite_log_signal.emit(f"【AI改文案】第 {i + 1} 条请求异常: {e}")
                    if res and len(res) >= 2 and (res[0] is None or res[1] is None) and not (isinstance(res[2], dict) and res[2].get("violation_detected")):
                        main_window.rewrite_log_signal.emit(f"【AI改文案】第 {i + 1} 条返回无效（接口/解析失败或格式不符），该条将用原文发布")
                    main_window.rewrite_log_signal.emit(f"【AI改文案】第 {i + 1}/{n_tasks} 条已返回")
                    _log_rewrite_result_content(main_window, i + 1, res)
                    main_window.rewrite_result_signal.emit(i, res)
        except Exception as e:
            main_window.rewrite_log_signal.emit(f"【AI改文案】后台异常: {e}，将用原文发布。")
            main_window.rewrite_backend_error_signal.emit()

    threading.Thread(target=run, daemon=True).start()


def _do_publish_selected(main_window):
    """发布选中的采集记录：先弹二次确认对话框，确认后开始发布；若勾选 AI改文案 则先并发改写再发布。"""
    _publish_debug_log("点击发布选中，即将 _get_web_cookie_then")
    def after():
        _publish_debug_log("cookie 回调 after() 已进入")
        if not main_window._need_cookie():
            _publish_debug_log("_need_cookie 未通过，退出")
            return
        # 防止发布批次进行中再次点击「发布选中」，避免同一条被两批各发一次
        if getattr(main_window, "_collected_mgmt_batch_in_progress", False):
            QMessageBox.warning(main_window, "提示", "当前有发布任务进行中，请等本次完成后再操作。")
            return
        # 每次发布前清空失败记录，避免历史记录累积
        setattr(main_window, "collected_mgmt_last_publish_fail_reasons", {})
        # 发布前检查当前店铺是否在线（与全局设置「是否在線」一致：有保活才可发布）
        try:
            from ui_tab_im import get_im_online_by_tab_index
            idx = getattr(main_window, "_current_im_index", 0)
            if not get_im_online_by_tab_index(idx):
                QMessageBox.warning(
                    main_window, "提示",
                    "当前店铺不在线，无法发布。请先在「全局设置」中确认该账号已登录（是否在線为「是」）后再发布。"
                )
                return
        except Exception:
            pass
        selected = _get_selected_rows(main_window)
        if not selected:
            QMessageBox.warning(main_window, "提示", "请先勾选要发布的商品")
            return
        # 按采集记录 id 去重（统一转为 int 比较）：同一条只发布一次，避免 int/str 混用导致去重失效、重复发布
        def _norm_row_id(rid):
            if rid is None:
                return None
            try:
                return int(rid)
            except (TypeError, ValueError):
                return rid
        seen_ids = set()
        selected_dedup = []
        for (_, row_data) in selected:
            rid = _norm_row_id(row_data.get("id"))
            if rid is not None and rid not in seen_ids:
                seen_ids.add(rid)
                selected_dedup.append((len(selected_dedup), row_data))
        if len(selected_dedup) < len(selected):
            _mgmt_log(main_window, f"已去除重复勾选的采集记录，发布 {len(selected_dedup)} 条（原勾选 {len(selected)} 条）")
        selected = selected_dedup
        # 列表为「显示多少拉取多少」时不含 source_json，发布前按 id 二次查库拉取完整行
        publish_filter = _get_publish_filter(main_window)
        if publish_filter in ("all", "pending", "failed"):
            ids = [row_data.get("id") for (_, row_data) in selected if row_data.get("id") is not None]
            if ids:
                # 判断当前平台（闲鱼/1688），选择正确的数据查询方式
                platform = getattr(main_window, "collected_mgmt_platform", "xianyu")
                is_1688 = (platform == "1688")
                if is_1688:
                    full_rows = _db(main_window).get_item1688_by_ids(ids)
                else:
                    full_rows = _db(main_window).get_collected_items_by_ids(ids)
                full_by_id = {r["id"]: r for r in full_rows}
                selected = [(idx, full_by_id[row_data["id"]]) for (idx, row_data) in selected if row_data.get("id") in full_by_id]
                if len(selected) < len(selected_dedup):
                    _mgmt_log(main_window, f"有 {len(selected_dedup) - len(selected)} 条未能拉取到完整数据，已跳过")
            if not selected:
                QMessageBox.warning(main_window, "提示", "未获取到可发布的完整数据，请刷新列表后重试。")
                return
        # 在弹确认框之前就固定「当前标签」的店铺 uid 与昵称，避免用户点确定前切到 B 标签导致整批被记成 B 发布
        captured_im_index = getattr(main_window, "_current_im_index", None)
        if captured_im_index is None or captured_im_index < 0:
            captured_im_index = 0
        # uid 唯一来源：当前选中标签的 cookie 里的 unb（_resolve_my_shop_id_by_index 从 _im_users[该标签] 取）
        captured_my_shop_id = _resolve_my_shop_id_by_index(main_window, captured_im_index)
        captured_shop_nick = ""
        try:
            from ui_tab_settings import _get_current_user_id
            user_id = _get_current_user_id()
            if user_id and captured_my_shop_id:
                db = _db(main_window)
                if getattr(db, "get_shop_nickname_by_unb", None):
                    captured_shop_nick = (db.get_shop_nickname_by_unb(user_id, captured_my_shop_id) or "").strip()
        except Exception:
            pass
        captured_cookie_dict = dict(main_window.cookie_dict) if getattr(main_window, "cookie_dict", None) else {}
        captured_webview = main_window._current_webview() if callable(getattr(main_window, "_current_webview", None)) else getattr(main_window, "_main_webview", None)
        opts = _show_publish_confirm_dialog(main_window, selected)
        if opts is None:
            return
        use_source_addr, swap_main_image, premium_pct, fixed_markup, set_relay_after, use_ai_rewrite, inventory_override = opts
        # 整批使用上面已固定的店铺 ID/昵称/cookie/webview，切标签不影响本批
        rewritten_list = None
        if use_ai_rewrite:
            cfg = _get_deepseek_config()
            api_key = (cfg.get("api_key") or os.environ.get("DEEPSEEK_API_KEY") or "").strip()
            base_url = str(cfg.get("base_url") or "https://api.deepseek.com").strip()
            model = str(cfg.get("model") or "deepseek-chat").strip()
            prompt = str(cfg.get("prompt") or "").strip()
            weigui = str(cfg.get("weigui") or "").strip()
            if not api_key:
                QMessageBox.warning(main_window, "提示", "请先点击「AI配置」配置 API Key 后再使用 AI 改文案。")
                return
            # 单独包下在子线程首次 import openai 可能卡死，在主线程先预导入
            try:
                import openai  # noqa: F401
                from deepseek_rewrite import deepseek_rewrite_title_desc  # noqa: F401
            except Exception:
                pass
            setattr(main_window, "_collected_mgmt_batch_in_progress", True)
            n = len(selected)
            # 已改过文案的采集记录不再调用 AI，直接用现有标题/描述
            need_ai_indices = [i for i in range(n) if not selected[i][1].get("ai_rewritten")]
            results = [None] * n
            for i in range(n):
                if i not in need_ai_indices:
                    row_data = selected[i][1]
                    try:
                        sj = json.loads(row_data.get("source_json") or "{}")
                    except (json.JSONDecodeError, TypeError):
                        sj = {}
                    tit = (row_data.get("title") or sj.get("desc") or "")[:512]
                    desc = (sj.get("desc") or tit or "")[:5000]
                    results[i] = (tit, desc, None)
            setattr(main_window, "_publish_ai_rewritten_indices", set(need_ai_indices))
            _mgmt_log(main_window, "【AI改文案】并发改写，有结果即发，最多 5 路并发发布。" + (f" 其中 {n - len(need_ai_indices)} 条已改过文案，跳过 AI。" if len(need_ai_indices) < n else ""))
            def _task_code(row_data):
                return str(row_data.get("source_item_id") or "").strip() or str(row_data.get("id") or "").strip()
            ordered_task_codes = [_task_code(row_data) for (_, row_data) in selected]
            success_ids = []
            fail_list = []
            received_ai_for_key = set()
            done_indices = set()  # 已结束（成功或失败）的下标
            in_flight_set = set()  # 正在发布中的下标
            batch_start_time = time.time()
            _PUBLISH_CONCURRENT = 5  # 最多 5 路并发发布
            _PER_ITEM_WAIT_SEC = 15  # 每条「等 AI 结果」单独计时，从该条真正被 AI 线程开始处理时起算；超时后重试一次再等 15 秒，仍无结果才丢弃
            index_wait_start = {}  # 每条开始等待的时间：仅在该条被 AI 线程开始处理时（rewrite_task_started_signal）才写入，重试时会重置
            index_retried = set()  # 已做过「超时重试」的下标，避免重复给机会
            setattr(main_window, "_publish_index_wait_start", index_wait_start)
            setattr(main_window, "_publish_need_ai_indices", need_ai_indices)  # 供 task_started 把局部下标映射为全局下标
            _batch_completion_done = [False]  # 用 list 以便闭包内可写，防止重复执行完成逻辑
            _batch_completion_lock = threading.Lock()  # 防止多线程/多回调同时进入完成块导致重复打「发布完成」

            def on_result(i, res):
                if i < 0 or i >= n:
                    return
                task_code = ordered_task_codes[i]
                if task_code and task_code in received_ai_for_key:
                    _mgmt_log(main_window, f"【AI改文案】任务编码(原商品id) {task_code} 已收到过返回，跳过重复")
                    results[i] = res if res else (None, None, None)
                    try_continue_publish()
                    return
                if task_code:
                    received_ai_for_key.add(task_code)
                results[i] = res if res else (None, None, None)
                try_continue_publish()

            def on_backend_error():
                for i in range(n):
                    results[i] = (None, None)
                try_continue_publish()

            def _mark_idx_failed(idx, timeout_sec=None):
                timeout_sec = timeout_sec if timeout_sec is not None else _PER_ITEM_WAIT_SEC
                _, row_data = selected[idx]
                sid = str(row_data.get("source_item_id") or "").strip() or ("id=" + str(row_data.get("id") or ""))
                fail_list.append(sid)
                reasons = getattr(main_window, "collected_mgmt_last_publish_fail_reasons", None) or {}
                reasons[sid] = f"等待改写结果超时({timeout_sec}秒)"
                if row_data.get("id") is not None:
                    reasons["id=" + str(row_data.get("id"))] = f"等待改写结果超时({timeout_sec}秒)"
                setattr(main_window, "collected_mgmt_last_publish_fail_reasons", reasons)
                _mgmt_log(main_window, f"【AI改文案】第{idx + 1}/{n}条等待改写结果超时({timeout_sec}秒)，按失败跳过")
                done_indices.add(idx)

            def _do_ai_batch_final_completion():
                """真正收尾：写统计、持久化、刷新。供「无待重试」直接调用，或类目重试全部完成后再调用。"""
                setattr(main_window, "_collected_mgmt_batch_in_progress", False)
                succ = len(success_ids)
                fail = len(fail_list)
                msg = f"发布完成\n成功: {succ} 个\n失败: {fail} 个"
                if fail_list:
                    msg += "\n失败/违规: " + ", ".join(str(x) for x in fail_list[:10])
                    if fail > 10:
                        msg += f" 等{fail}个"
                _mgmt_log(main_window, msg)
                vio_info = getattr(main_window, "collected_mgmt_violation_info", None) or {}
                for fid in fail_list[:20]:
                    key = str(fid)
                    vio = vio_info.get(key) or vio_info.get("id=" + key) or (vio_info.get(key.replace("id=", "", 1)) if key.startswith("id=") else None)
                    if vio and isinstance(vio, dict) and vio.get("violation_detected"):
                        reason = (vio.get("violation_reason") or "").strip() or "未返回原因"
                        words = vio.get("violation_words") or []
                        _mgmt_log(main_window, f"  → {fid} 违规原因: {reason}  违禁词: {', '.join(str(w) for w in words) if words else '无'}")
                publish_success_records = getattr(main_window, "_publish_batch_success_records", None)
                merged_fail = _merge_publish_fail_ids_after_batch(main_window, publish_success_records, fail_list)
                setattr(main_window, "collected_mgmt_last_publish_fail_ids", merged_fail)
                _persist_publish_fail_ids(main_window, list(merged_fail), getattr(main_window, "_item1688_fail_ids_batch", []))
                _persist_publish_fail_reasons(main_window)
                _recalc_count_stats_then_update_filter_counts(main_window, async_run=False)  # 先重算并更新失败数，再异步写库
                _flush_publish_batch_and_refresh(main_window, publish_success_records)

            def try_continue_publish():
                if len(done_indices) >= n:
                    with _batch_completion_lock:
                        if _batch_completion_done[0]:
                            return
                        _batch_completion_done[0] = True
                    retry_list = getattr(main_window, "collected_mgmt_category_timeout_retry_list", None) or []
                    if retry_list:
                        _mgmt_log(main_window, f"  [1688] 本批有 {len(retry_list)} 条类目超时待重试，统一重试后再统计结果")
                        _process_category_retry_list(
                            main_window, list(retry_list), success_ids, fail_list,
                            getattr(main_window, "_item1688_fail_ids_batch", []),
                            getattr(main_window, "_publish_batch_success_records", None),
                            None, captured_my_shop_id, _do_ai_batch_final_completion,
                        )
                        return
                    _do_ai_batch_final_completion()
                    return
                # 每条单独计时：仅对「已被 AI 线程开始处理」的条计时，从该条开始处理起算 _PER_ITEM_WAIT_SEC 秒
                now = time.time()
                for idx in range(n):
                    if idx in done_indices or idx in in_flight_set:
                        continue
                    if results[idx] is not None:
                        continue
                    if idx not in index_wait_start:
                        continue  # 该条尚未被 AI 线程开始处理，不参与超时判定
                    wait_start = index_wait_start[idx]
                    if (now - wait_start) < _PER_ITEM_WAIT_SEC:
                        continue
                    if idx not in index_retried:
                        index_retried.add(idx)
                        index_wait_start[idx] = now
                        _mgmt_log(main_window, f"【AI改文案】第{idx + 1}/{n}条等待{_PER_ITEM_WAIT_SEC}秒无结果，重试再等{_PER_ITEM_WAIT_SEC}秒")
                    else:
                        _mgmt_log(main_window, f"【AI改文案】第{idx + 1}/{n}条重试后仍无结果，按失败跳过")
                        _mark_idx_failed(idx, _PER_ITEM_WAIT_SEC)
                # 有空位则从「有结果且未发」中按下标顺序选一条发布
                while len(in_flight_set) < _PUBLISH_CONCURRENT:
                    idx = None
                    for i in range(n):
                        if i in done_indices or i in in_flight_set:
                            continue
                        if results[i] is not None:
                            idx = i
                            break
                    if idx is None:
                        break
                    in_flight_set.add(idx)
                    task_code = ordered_task_codes[idx] if idx < len(ordered_task_codes) else ""
                    _mgmt_log(main_window, f"【AI改文案】按任务编码发布 原商品id={task_code} 第{idx + 1}/{n}条")

                    def _on_idx_done(i):
                        in_flight_set.discard(i)
                        done_indices.add(i)
                        try_continue_publish()

                    _publish_next(
                        main_window, idx, selected, use_source_addr, success_ids, fail_list,
                        premium_pct=premium_pct, fixed_markup=fixed_markup, set_relay_after=set_relay_after,
                        rewritten_list=results, swap_main_image=swap_main_image, inventory_override=inventory_override,
                        on_after_single=try_continue_publish,
                        on_before_continue=lambda i=idx: _on_idx_done(i),
                        my_shop_id_override=captured_my_shop_id,
                        shop_nick_override=captured_shop_nick,
                        cookie_dict_override=captured_cookie_dict,
                        webview_override=captured_webview,
                        item1688_fail_ids=getattr(main_window, "_item1688_fail_ids_batch", []),
                    )

            selected_for_ai = [selected[i] for i in need_ai_indices]
            def on_result_mapped(ai_idx, res):
                if 0 <= ai_idx < len(need_ai_indices):
                    on_result(need_ai_indices[ai_idx], res)
            main_window._rewrite_result_callback = on_result_mapped
            main_window._rewrite_backend_error_callback = on_backend_error
            setattr(main_window, "_publish_batch_success_records", [])
            setattr(main_window, "collected_mgmt_last_publish_fail_reasons", {})
            setattr(main_window, "_item1688_fail_ids_batch", [])
            # 单独包（无控制台）下子线程首次发 HTTP/SSL 易卡死，在主线程先发一次请求做「预热」，再启动并发
            if getattr(sys, "frozen", False) and need_ai_indices:
                try:
                    _mgmt_log(main_window, "【AI改文案】单独包初始化网络…")
                    from deepseek_rewrite import deepseek_rewrite_title_desc
                    deepseek_rewrite_title_desc("测", "测", api_key, base_url, model or None, prompt or None, weigui or None, timeout=8)
                except Exception:
                    pass
            _batch_rewrite_with_deepseek_async(main_window, selected_for_ai, api_key, base_url, model, prompt, weigui, 10, on_result_mapped, on_backend_error=on_backend_error)
            return
        setattr(main_window, "_collected_mgmt_batch_in_progress", True)
        setattr(main_window, "_publish_batch_success_records", [])
        setattr(main_window, "collected_mgmt_last_publish_fail_reasons", {})
        setattr(main_window, "_item1688_fail_ids_batch", [])
        _publish_debug_log("步骤: 用户已确认，开始发布批次 共 %s 条（发一条插一条，无 JSON 缓存）" % len(selected))
        _publish_debug_log("步骤: 开始逐条发布 _publish_next(0)")
        _publish_next(main_window, 0, selected, use_source_addr, [], [], premium_pct=premium_pct, fixed_markup=fixed_markup, set_relay_after=set_relay_after, rewritten_list=rewritten_list, swap_main_image=swap_main_image, inventory_override=inventory_override, my_shop_id_override=captured_my_shop_id, shop_nick_override=captured_shop_nick, cookie_dict_override=captured_cookie_dict, webview_override=captured_webview, item1688_fail_ids=getattr(main_window, "_item1688_fail_ids_batch", []))

    main_window._get_web_cookie_then(after)


def _publish_next(main_window, index, selected, use_source_addr, success_ids, fail_list, premium_pct=100, fixed_markup=0, set_relay_after=False, rewritten_list=None, swap_main_image=False, inventory_override=None, on_publish_batch_done=None, on_after_single=None, on_before_continue=None, my_shop_id_override=None, shop_nick_override=None, cookie_dict_override=None, webview_override=None, publish_success_records=None, item1688_fail_ids=None):
    """逐个发布选中的商品。inventory_override：大于 0 时本次发布该条商品的全部/每 SKU 库存均使用该数量；None 或 0 表示使用采集数量。item1688_fail_ids：本批1688失败id列表，用于写入正确表。"""
    if item1688_fail_ids is None:
        item1688_fail_ids = []
    _publish_debug_log("步骤: _publish_next index=%s total=%s" % (index, len(selected)))
    if publish_success_records is None:
        publish_success_records = getattr(main_window, "_publish_batch_success_records", None)
    if not isinstance(publish_success_records, list):
        publish_success_records = []
        setattr(main_window, "_publish_batch_success_records", publish_success_records)
    if index >= len(selected):
        retry_list = getattr(main_window, "collected_mgmt_category_timeout_retry_list", None) or []
        if retry_list:
            def _batch_done_after_retry():
                _publish_debug_log("步骤: 本批全部发完（含类目重试），即将同步数据库并刷新")
                setattr(main_window, "_collected_mgmt_batch_in_progress", False)
                succ = len(success_ids)
                fail = len(fail_list)
                msg = f"发布完成\n成功: {succ} 个\n失败: {fail} 个"
                reasons = getattr(main_window, "collected_mgmt_last_publish_fail_reasons", None) or {}
                if fail_list:
                    msg += "\n失败: " + ", ".join(str(x) for x in fail_list[:10])
                    if fail > 10:
                        msg += f" 等{fail}个"
                    for fid in fail_list[:5]:
                        r = reasons.get(str(fid)) or reasons.get(f"id={fid}" if not str(fid).startswith("id=") else str(fid))
                        if r:
                            msg += f"\n  → {fid}: {r[:80]}{'…' if len(r) > 80 else ''}"
                _mgmt_log(main_window, msg)
                if fail_list and reasons:
                    first_reason = None
                    for fid in fail_list[:3]:
                        r = reasons.get(str(fid)) or reasons.get(fid)
                        if r:
                            first_reason = r
                            break
                    if first_reason:
                        QMessageBox.warning(main_window, "发布失败", f"本批失败 {fail} 个，原因示例：\n\n{first_reason[:200]}{'…' if len(first_reason) > 200 else ''}\n\n完整失败原因已写入上方操作日志。")
                if getattr(main_window, "_edge_publish_log_to_collect", False):
                    _collect_log_edge(main_window, f"[边采边发] {msg.strip().replace(chr(10), ' ')} @ {_edge_ts()}")
                merged_fail = _merge_publish_fail_ids_after_batch(main_window, publish_success_records, fail_list)
                setattr(main_window, "collected_mgmt_last_publish_fail_ids", merged_fail)
                _persist_publish_fail_ids(main_window, list(merged_fail), getattr(main_window, "_item1688_fail_ids_batch", None) or item1688_fail_ids)
                _persist_publish_fail_reasons(main_window)
                _recalc_count_stats_then_update_filter_counts(main_window, async_run=False)
                _flush_publish_batch_and_refresh(main_window, publish_success_records)
                if on_publish_batch_done:
                    QTimer.singleShot(0, on_publish_batch_done)
                else:
                    _refresh_table(main_window)
            _process_category_retry_list(main_window, list(retry_list), success_ids, fail_list, item1688_fail_ids,
                                         publish_success_records, on_before_continue, my_shop_id_override, _batch_done_after_retry)
            return
        _publish_debug_log("步骤: 本批全部发完，即将同步数据库并刷新")
        setattr(main_window, "_collected_mgmt_batch_in_progress", False)
        succ = len(success_ids)
        fail = len(fail_list)
        msg = f"发布完成\n成功: {succ} 个\n失败: {fail} 个"
        reasons = getattr(main_window, "collected_mgmt_last_publish_fail_reasons", None) or {}
        if fail_list:
            msg += "\n失败: " + ", ".join(str(x) for x in fail_list[:10])
            if fail > 10:
                msg += f" 等{fail}个"
            for fid in fail_list[:5]:
                r = reasons.get(str(fid)) or reasons.get(f"id={fid}" if not str(fid).startswith("id=") else str(fid))
                if r:
                    msg += f"\n  → {fid}: {r[:80]}{'…' if len(r) > 80 else ''}"
        _mgmt_log(main_window, msg)
        if fail_list and reasons:
            first_reason = None
            for fid in fail_list[:3]:
                r = reasons.get(str(fid)) or reasons.get(fid)
                if r:
                    first_reason = r
                    break
            if first_reason:
                QMessageBox.warning(main_window, "发布失败", f"本批失败 {fail} 个，原因示例：\n\n{first_reason[:200]}{'…' if len(first_reason) > 200 else ''}\n\n完整失败原因已写入上方操作日志。")
        if getattr(main_window, "_edge_publish_log_to_collect", False):
            _collect_log_edge(main_window, f"[边采边发] {msg.strip().replace(chr(10), ' ')} @ {_edge_ts()}")
        merged_fail = _merge_publish_fail_ids_after_batch(main_window, publish_success_records, fail_list)
        setattr(main_window, "collected_mgmt_last_publish_fail_ids", merged_fail)
        _persist_publish_fail_ids(main_window, list(merged_fail), getattr(main_window, "_item1688_fail_ids_batch", None) or item1688_fail_ids)
        _persist_publish_fail_reasons(main_window)
        _recalc_count_stats_then_update_filter_counts(main_window, async_run=False)  # 先重算并更新失败数，再异步写库
        _flush_publish_batch_and_refresh(main_window, publish_success_records)
        if on_publish_batch_done:
            QTimer.singleShot(0, on_publish_batch_done)
        else:
            _refresh_table(main_window)
        return

    # 写库时用批次开始时固定的店铺 ID，不随当前选中标签变化
    _my_shop_id = (my_shop_id_override or "").strip() or _resolve_my_shop_id(main_window)
    if index == 0:
        setattr(main_window, "collected_mgmt_category_timeout_retry_list", [])
    _, row_data = selected[index]
    row_id = row_data.get("id")
    # 判断是否是1688数据
    is_1688 = row_data.get("_is_1688", False)
    if is_1688:
        source_item_id = str(row_data.get("offer_id") or "").strip()
    else:
        source_item_id = str(row_data.get("source_item_id") or "").strip()
    task_code = source_item_id or str(row_id or "")
    title = (row_data.get("title") or "")[:30]

    def _next():
        if on_after_single:
            QTimer.singleShot(50, on_after_single)
        else:
            QTimer.singleShot(50, lambda: _publish_next(main_window, index + 1, selected, use_source_addr, success_ids, fail_list, premium_pct, fixed_markup, set_relay_after, rewritten_list, swap_main_image, inventory_override, on_publish_batch_done, on_after_single, my_shop_id_override=my_shop_id_override, shop_nick_override=shop_nick_override, cookie_dict_override=cookie_dict_override, webview_override=webview_override, publish_success_records=publish_success_records, item1688_fail_ids=item1688_fail_ids))

    if not source_item_id:
        reason = "1688缺少offer_id" if is_1688 else "闲鱼缺少source_item_id"
        _mgmt_log(main_window, f"[{index + 1}/{len(selected)}] 发布跳过：{reason} id={row_id} row_data键={list(row_data.keys())[:15]}")
        fail_list.append(f"id={row_id}")
        reasons = getattr(main_window, "collected_mgmt_last_publish_fail_reasons", None) or {}
        reasons[f"id={row_id}"] = reason
        setattr(main_window, "collected_mgmt_last_publish_fail_reasons", reasons)
        if is_1688 and row_id is not None:
            item1688_fail_ids.append(row_id)
        if on_before_continue:
            on_before_continue()
        _next()
        return

    _mgmt_log(main_window, f"[{index + 1}/{len(selected)}] 发布 任务编码(原商品id)={task_code} id={row_id} {title}")
    if getattr(main_window, "_edge_publish_log_to_collect", False):
        _collect_log_edge(main_window, f"[边采边发] [{index + 1}/{len(selected)}] 发布 {title or task_code} @ {_edge_ts()}")

    # 1688 数据发布：调用专门的1688发布逻辑（勾选 AI 改文案时传入改写结果，发布使用 AI 返回的标题与描述）
    if is_1688:
        _mgmt_log(main_window, f"[{index + 1}/{len(selected)}] 识别为1688商品，调用1688发布逻辑 offer_id={source_item_id} id={row_id}")
        try:
            _publish_1688_item(main_window, index, selected, row_data, row_id, source_item_id, title,
                             success_ids, fail_list, premium_pct, fixed_markup, use_source_addr,
                             _next, on_before_continue, my_shop_id_override, cookie_dict_override,
                             webview_override, publish_success_records, item1688_fail_ids,
                             rewritten_list=rewritten_list)
        except Exception as e:
            _mgmt_log(main_window, f"  [1688] 发布函数异常: {type(e).__name__}: {e}")
            import traceback
            _mgmt_log(main_window, f"  [1688] 异常详情: {traceback.format_exc()}")
            fail_list.append(source_item_id or f"id={row_id}")
            reasons = getattr(main_window, "collected_mgmt_last_publish_fail_reasons", None) or {}
            reasons[source_item_id or f"id={row_id}"] = f"发布函数异常: {e}"
            setattr(main_window, "collected_mgmt_last_publish_fail_reasons", reasons)
            if row_id is not None:
                item1688_fail_ids.append(row_id)
            if on_before_continue:
                on_before_continue()
            QTimer.singleShot(100, _next)
        return

    try:
        from publish_1688item import build_publish_data, build_publish_request

        # 直接从数据库 source_json 读取，不再请求商品详情接口
        source_json_str = row_data.get("source_json") or "{}"
        try:
            sj = json.loads(source_json_str)
        except (json.JSONDecodeError, TypeError):
            _mgmt_log(main_window, f"  source_json 解析失败，跳过")
            fail_list.append(source_item_id)
            if on_before_continue:
                on_before_continue()
            QTimer.singleShot(100, _next)
            return

        image_urls = sj.get("image_urls") or []
        if not image_urls and sj.get("main_pic"):
            image_urls = [sj["main_pic"]]
        if swap_main_image and len(image_urls) >= 2:
            image_urls = [image_urls[1], image_urls[0]] + list(image_urls[2:])
        if not image_urls:
            _mgmt_log(main_window, f"  无可用图片，跳过")
            fail_list.append(source_item_id)
            if on_before_continue:
                on_before_continue()
            QTimer.singleShot(100, _next)
            return

        tit = row_data.get("title") or sj.get("desc", "")[:80] or "采集商品"
        desc = sj.get("desc") or tit
        if rewritten_list and index < len(rewritten_list):
            rw = rewritten_list[index]
            if rw is None:
                _mgmt_log(main_window, f"  【AI改文案】本条尚未收到改写结果（rewritten_list[{index}] 为空），使用原文发布")
            # 检查 AI 返回的违规标记：violation_detected 为 true 时跳过发布
            vio = rw[2] if (rw is not None and isinstance(rw, (list, tuple)) and len(rw) >= 3) else None
            if vio and isinstance(vio, dict) and vio.get("violation_detected"):
                reason = (vio.get("violation_reason") or "").strip() or "（未返回原因）"
                words = vio.get("violation_words") or []
                words_str = "、".join(str(w) for w in words) if words else "无"
                # 违规详情打印到本店商品管理「操作日志」面板，便于查看
                _mgmt_log(main_window, f"  【违规跳过】原商品id={task_code} 采集id={row_id}")
                _mgmt_log(main_window, f"      违规原因: {reason}")
                _mgmt_log(main_window, f"      违禁词: {words_str}")
                fail_list.append(source_item_id)
                # 写入失败原因，使「失败」列表的「失败原因」列能显示 AI 违规原因（与闲鱼官方返回的失败原因同一列）
                fail_reason_text = "【AI违规】原因: %s 违禁词: %s" % (reason, words_str)
                reasons = getattr(main_window, "collected_mgmt_last_publish_fail_reasons", None) or {}
                reasons[source_item_id] = fail_reason_text
                reasons["id=" + str(row_id)] = fail_reason_text
                setattr(main_window, "collected_mgmt_last_publish_fail_reasons", reasons)
                vio_ids = set(getattr(main_window, "collected_mgmt_violation_skipped_ids", None) or [])
                vio_ids.add(str(source_item_id))
                vio_ids.add("id=" + str(row_id))
                setattr(main_window, "collected_mgmt_violation_skipped_ids", vio_ids)
                vio_info = dict(getattr(main_window, "collected_mgmt_violation_info", None) or {})
                vio_info[task_code] = vio
                setattr(main_window, "collected_mgmt_violation_info", vio_info)
                if on_before_continue:
                    on_before_continue()
                QTimer.singleShot(100, _next)
                return
            if rw and rw[0] is not None and rw[1] is not None:
                tit, desc = rw[0], rw[1]
                _mgmt_log(main_window, f"  使用 AI 改写标题与描述")
            elif rw is not None:
                # AI 返回了但 title/desc 为空（接口失败、解析失败或模型输出格式不符），用原文发布并提示
                _mgmt_log(main_window, f"  【AI 未返回有效改写】本条将用原文发布（原因：接口/解析失败或模型未按约定输出 title/description，请检查 API Key、网络与 AI 配置提示词）")
        try:
            price = float(sj.get("price") or 1)
        except (TypeError, ValueError):
            price = 1.0
        try:
            orig = float(sj.get("max_price") or sj.get("price") or price)
        except (TypeError, ValueError):
            orig = None
        price = price * (premium_pct / 100.0) + fixed_markup
        if orig is not None:
            orig = orig * (premium_pct / 100.0) + fixed_markup

        addr_for_publish = None
        if use_source_addr:
            addr_for_publish = sj.get("item_addr_dto")
            if addr_for_publish and isinstance(addr_for_publish, dict):
                try:
                    from fetch_item_detail import fill_item_addr_if_incomplete
                    addr_for_publish = fill_item_addr_if_incomplete(
                        addr_for_publish,
                        getattr(main_window, "cookie_str", "") or "",
                    )
                except Exception as e:
                    _mgmt_log(main_window, f"  使用上家地址补全失败: {e}，将用原地址尝试发布")
        raw_sku = sj.get("raw_idle_item_sku_for_publish")
        props = sj.get("publish_item_properties")
        sku_list = sj.get("publish_item_sku_list")

        def _apply_premium_to_sku_price(price_cent, premium_pct_val, fixed_markup_val):
            """按与单价格相同的溢价公式计算 SKU 价格（分 -> 元 * 溢价 + 固定加价 -> 分）。"""
            try:
                old_yuan = int(price_cent) / 100.0
            except (TypeError, ValueError):
                old_yuan = 0.0
            new_yuan = old_yuan * (premium_pct_val / 100.0) + fixed_markup_val
            return str(max(1, int(round(new_yuan * 100))))

        def _apply_premium_to_sku_list(sku_list_or_raw, premium_pct_val, fixed_markup_val):
            """对多 SKU 列表中每条的 priceInCent 应用溢价，返回新列表（不修改原列表）。"""
            if not sku_list_or_raw:
                return sku_list_or_raw
            out = []
            for s in sku_list_or_raw:
                d = dict(s) if isinstance(s, dict) else s
                d["priceInCent"] = _apply_premium_to_sku_price(d.get("priceInCent", 0), premium_pct_val, fixed_markup_val)
                out.append(d)
            return out

        if raw_sku:
            raw_sku = _apply_premium_to_sku_list(raw_sku, premium_pct, fixed_markup)
        if sku_list:
            sku_list = _apply_premium_to_sku_list(sku_list, premium_pct, fixed_markup)
        # 设置库存：大于 0 时全部/每 SKU 均使用该数量；否则使用采集数量
        if inventory_override is not None and inventory_override > 0:
            qty = max(1, min(int(inventory_override), 9999))
            if raw_sku:
                for s in raw_sku:
                    if isinstance(s, dict):
                        s["quantity"] = qty
            if sku_list:
                for s in sku_list:
                    if isinstance(s, dict):
                        s["quantity"] = qty

        # 闲鱼标题不能超过 30 个字，提交前截断避免 FAIL_BIZ_TITLE_LENGTH_TOO_LONG
        tit = (tit or "")[:30]

        build_kw = dict(
            title=tit,
            desc=desc,
            price_yuan=price,
            image_urls=image_urls,
            orig_price_yuan=orig,
            cat=sj.get("item_cat_dto"),
            addr=addr_for_publish,
            idle_item_sku_list=raw_sku,
            item_properties=props,
            item_sku_list=sku_list,
            source_item_label_ext_list=sj.get("item_label_ext_list"),
            item_post_fee_dto=sj.get("item_post_fee_dto"),
        )
        if inventory_override is not None and inventory_override > 0:
            build_kw["quantity"] = max(1, min(int(inventory_override), 9999))
        data_obj = build_publish_data(**build_kw)
        # 日志：确认提交的 itemLabelExtList 是否含成色等
        ext_list = data_obj.get("itemLabelExtList") or []
        ext_names = [str(x.get("propertyName") or "") for x in ext_list if isinstance(x, dict)]
        has_chengse = any("成色" in n for n in ext_names)
        _mgmt_log(main_window, f"  提交商品属性 itemLabelExtList 共 {len(ext_list)} 条" + ("（含成色）" if has_chengse else ""))
        cookie_for_request = cookie_dict_override if cookie_dict_override is not None else main_window.cookie_dict
        url, body_str = build_publish_request(cookie_for_request, data_obj)
        if not url or body_str is None:
            _mgmt_log(main_window, f"  缺少 _m_h5_tk，跳过")
            fail_list.append(source_item_id)
            if on_before_continue:
                on_before_continue()
            QTimer.singleShot(100, _next)
            return

        # 本店商品快照：发布成功后写入 mine_json.publish_snapshot，供「删旧发新」从库发布，避免频繁调闲鱼 API
        publish_snapshot = {
            "title": tit,
            "desc": desc,
            "image_urls": image_urls,
            "main_pic": (image_urls[0] if image_urls else "") or "",
            "price": price,
            "max_price": (orig if orig is not None else price),
            "item_addr_dto": addr_for_publish,
            "item_cat_dto": sj.get("item_cat_dto"),
            "raw_idle_item_sku_for_publish": raw_sku,
            "publish_item_properties": props,
            "publish_item_sku_list": sku_list,
        }

        _publish_timeout_fired = [False]
        _publish_handled = [False]  # 防止同一筆發布被回調兩次導致 success/fail 重複計數

        def _on_publish_timeout():
            if _publish_timeout_fired[0] or _publish_handled[0]:
                return
            _publish_timeout_fired[0] = True
            _publish_handled[0] = True
            t = getattr(main_window, "_publish_single_timeout_timer", None)
            if t and getattr(t, "isActive", lambda: False)():
                t.stop()
            setattr(main_window, "_publish_single_timeout_timer", None)
            c = getattr(main_window, "_collected_mgmt_publish_in_flight", 0)
            setattr(main_window, "_collected_mgmt_publish_in_flight", max(0, (c - 1) if isinstance(c, int) else 0))
            fail_list.append(source_item_id)
            _mgmt_log(main_window, f"  发布超时(单条)，已跳过并继续下一项")
            reasons = getattr(main_window, "collected_mgmt_last_publish_fail_reasons", None) or {}
            reasons[source_item_id] = "发布超时"
            reasons["id=" + str(row_id)] = "发布超时"
            setattr(main_window, "collected_mgmt_last_publish_fail_reasons", reasons)
            if on_before_continue:
                on_before_continue()
            QTimer.singleShot(50, _next)

        def _on_publish_done(pub_result):
            _publish_debug_log("步骤: 页面 fetch 发布回调已返回")
            t = getattr(main_window, "_publish_single_timeout_timer", None)
            if t and getattr(t, "isActive", lambda: False)():
                t.stop()
            setattr(main_window, "_publish_single_timeout_timer", None)
            if _publish_timeout_fired[0] or _publish_handled[0]:
                return
            _publish_handled[0] = True
            c = getattr(main_window, "_collected_mgmt_publish_in_flight", 0)
            setattr(main_window, "_collected_mgmt_publish_in_flight", max(0, (c - 1) if isinstance(c, int) else 0))
            if pub_result.get("success"):
                new_id = pub_result.get("item_id") or ""
                # 去重：本批已有相同 row_id 视为重复回调；本批已有相同 new_id 视为接口重复返回同一商品ID，只记一条，避免待发-100 已发+69 对不上
                has_same_row = any((r.get("row_id") == row_id) for r in publish_success_records)
                existing_with_new_id = next((r for r in publish_success_records if r.get("new_id") == new_id), None)
                has_same_new_id = new_id and (existing_with_new_id is not None)
                if has_same_row:
                    _mgmt_log(main_window, f"  发布成功(重复回调已忽略) -> {new_id} row_id={row_id}")
                elif has_same_new_id:
                    first_row = existing_with_new_id.get("row_id") if existing_with_new_id else "?"
                    _mgmt_log(main_window, f"  发布成功(重复new_id已忽略) -> {new_id} row_id={row_id}，本批 row_id={first_row} 已先占用该新商品ID")
                    # 记入失败列表并写失败原因，使「选100条」时 成功+失败=100、待发减100，那10条不会「不见了」
                    fail_list.append(source_item_id)
                    reason = "重复商品ID已忽略(本批已有相同新商品ID)"
                    reasons = getattr(main_window, "collected_mgmt_last_publish_fail_reasons", None) or {}
                    reasons[source_item_id] = reason
                    reasons["id=" + str(row_id)] = reason
                    setattr(main_window, "collected_mgmt_last_publish_fail_reasons", reasons)
                else:
                    success_ids.append(new_id)
                    _mgmt_log(main_window, f"  发布成功 -> {new_id}")
                    # 只用批次开始时固定的昵称，与 my_shop_id 同源，不查当前主窗口避免切标签导致错
                    shop_nick = (shop_nick_override or "").strip()
                    source_shop_id = str(row_data.get("source_shop_id") or "").strip()
                    rec = {
                        "row_id": row_id,
                        "my_shop_id": _my_shop_id or "",
                        "new_id": new_id,
                        "shop_nick": shop_nick,
                        "tit": tit,
                        "source_item_id": source_item_id,
                        "source_shop_id": source_shop_id,
                        "publish_snapshot": publish_snapshot,
                        "price": price,
                        "ai_rewritten": index in getattr(main_window, "_publish_ai_rewritten_indices", set()),
                        "set_relay_after": set_relay_after,
                    }
                    _publish_debug_log("步骤: 单条发布成功回调，立即写库")
                    publish_success_records.append(rec)
                    db_ok, db_err = _db(main_window).insert_publish_success_single(rec)
                    if db_ok:
                        _mgmt_log(main_window, f"    已写入数据库，本批当前共 {len(publish_success_records)} 条")
                    else:
                        _mgmt_log(main_window, f"    写库失败: {db_err or '未知'}，本批当前共 {len(publish_success_records)} 条")
                if _my_shop_id:
                    main_window.last_my_shop_id_for_published = _my_shop_id
            else:
                fail_list.append(source_item_id)
                err_msg = pub_result.get("error", "未知")
                _mgmt_log(main_window, f"  发布失败: {err_msg}")
                reasons = getattr(main_window, "collected_mgmt_last_publish_fail_reasons", None) or {}
                reasons[source_item_id] = err_msg
                reasons["id=" + str(row_id)] = err_msg
                setattr(main_window, "collected_mgmt_last_publish_fail_reasons", reasons)

            # 先更新 success_ids/fail_list 再通知完成，否则「发布完成」统计会得到 0
            if on_before_continue:
                on_before_continue()
            delay_ms = 50  # 条间间隔，过小可能触发闲鱼限流
            QTimer.singleShot(delay_ms, _next)

        c = getattr(main_window, "_collected_mgmt_publish_in_flight", 0)
        setattr(main_window, "_collected_mgmt_publish_in_flight", (c + 1) if isinstance(c, int) else 1)
        timeout_timer = QTimer(main_window)
        timeout_timer.setSingleShot(True)
        timeout_timer.setInterval(5000)  # 单条发布 5 秒无回调按超时
        timeout_timer.timeout.connect(_on_publish_timeout)
        timeout_timer.start()
        setattr(main_window, "_publish_single_timeout_timer", timeout_timer)
        import uuid
        _slot_id = f"p_{row_id}_{uuid.uuid4().hex[:12]}"
        _publish_debug_log("步骤: 即将调用页面 fetch 发布 第 %s/%s 条" % (index + 1, len(selected)))
        main_window._fetch_publish_via_page_fetch(url, body_str, _on_publish_done, webview=webview_override, slot_id=_slot_id)

    except Exception as e:
        _mgmt_log(main_window, f"  异常: {type(e).__name__}: {e}")
        fail_list.append(source_item_id)
        err_msg = f"{type(e).__name__}: {e}"
        reasons = getattr(main_window, "collected_mgmt_last_publish_fail_reasons", None) or {}
        reasons[source_item_id] = err_msg
        reasons["id=" + str(row_id)] = err_msg
        setattr(main_window, "collected_mgmt_last_publish_fail_reasons", reasons)
        if on_before_continue:
            on_before_continue()
        QTimer.singleShot(100, _next)


# 数据分析页可排序列：浏览量(2)、已售(3)、想要(4)、收藏(5)、价格(7)；数量(6)不参与排序
def _set_publish_filter(main_window, status: str, btn_all, btn_pending, btn_published, btn_failed, btn_publish, btn_prev, btn_next, tab_prefix: str = "collected_mgmt", btn_onsale=None, btn_pulloff=None):
    """切换发布状态筛选并刷新。tab_prefix：collected_mgmt 或 collected_analytics。各 btn 可为 None（数据分析页仅保留在售/已下架）。btn_onsale/btn_pulloff 仅数据分析页使用。"""
    setattr(main_window, f"{tab_prefix}_publish_filter", status)
    if btn_all is not None:
        btn_all.setStyleSheet(BTN_STYLE_ACTIVE if status == "all" else BTN_STYLE_NORMAL)
    if btn_pending is not None:
        btn_pending.setStyleSheet(BTN_STYLE_PENDING if status == "pending" else BTN_STYLE_NORMAL)
    if btn_published is not None:
        btn_published.setStyleSheet(BTN_STYLE_ACTIVE if status == "published" else BTN_STYLE_NORMAL)
    if btn_failed is not None:
        btn_failed.setStyleSheet(BTN_STYLE_ACTIVE if status == "failed" else BTN_STYLE_NORMAL)
    if btn_onsale is not None:
        btn_onsale.setStyleSheet(BTN_STYLE_ACTIVE if status == "onsale" else BTN_STYLE_NORMAL)
    if btn_pulloff is not None:
        btn_pulloff.setStyleSheet(BTN_STYLE_ACTIVE if status == "pulloff" else BTN_STYLE_NORMAL)
    if btn_publish is not None:
        btn_publish.setEnabled(status not in ("published", "pulloff"))
        btn_publish.setToolTip(
            "已发布模式下列表来自数据库，点击「同步商品」可拉取闲鱼本店接口合并；无需发布" if status == "published"
            else "已下架模式下列表来自快照，无需发布；可在此查看或到小店数据页更新" if status == "pulloff"
            else "将选中的采集商品发布到本店"
        )
    # 平台选择下拉框：仅在待发/全部采集时显示，已发布/失败时隐藏（已发布是跨平台共享的）
    combo_platform = getattr(main_window, "collected_mgmt_combo_platform", None)
    if combo_platform is not None and tab_prefix == "collected_mgmt":
        if status in ("all", "pending"):
            combo_platform.setVisible(True)
        else:
            combo_platform.setVisible(False)
    lbl_page = getattr(main_window, f"{tab_prefix}_lbl_page", None)
    if btn_prev is not None:
        btn_prev.setVisible(True)
        btn_prev.setEnabled(False)
    if btn_next is not None:
        btn_next.setVisible(True)
        btn_next.setEnabled(False)
    if lbl_page is not None:
        lbl_page.setVisible(True)
    # 数据分析页：在售/已下架显示「执行」+ 上一页/下一页/每页条数（与商品管理一致）
    if tab_prefix == "collected_analytics":
        btn_exec = getattr(main_window, "collected_analytics_btn_execute", None)
        combo_ps = getattr(main_window, "collected_analytics_combo_page_size", None)
        btn_fd = getattr(main_window, "collected_analytics_btn_fetch_detail", None)
        if status in ("onsale", "pulloff"):
            if btn_prev is not None:
                btn_prev.setVisible(True)
            if btn_next is not None:
                btn_next.setVisible(True)
            if lbl_page is not None:
                lbl_page.setVisible(True)
            if combo_ps is not None:
                combo_ps.setVisible(True)
            if btn_fd is not None:
                btn_fd.setVisible(False)
            if btn_exec is not None:
                btn_exec.setVisible(True)
        else:
            if btn_prev is not None:
                btn_prev.setVisible(True)
            if btn_next is not None:
                btn_next.setVisible(True)
            if lbl_page is not None:
                lbl_page.setVisible(True)
            if combo_ps is not None:
                combo_ps.setVisible(True)
            if btn_fd is not None:
                btn_fd.setVisible(True)
            if btn_exec is not None:
                btn_exec.setVisible(False)
    # 首次切换到「发布失败」时再从数据库加载，避免启动时查询
    if status == "failed" and tab_prefix == "collected_mgmt" and not getattr(main_window, "_publish_fail_data_loaded", False):
        try:
            _dbi = _db(main_window)
            _pnames = get_pending_allowed_collector_usernames(_dbi)
            main_window.collected_mgmt_last_publish_fail_ids = _dbi.get_publish_fail_ids_from_db(
                pending_collector_usernames=_pnames
            )
        except Exception:
            main_window.collected_mgmt_last_publish_fail_ids = set()
        _load_publish_fail_reasons(main_window)
        main_window._publish_fail_data_loaded = True
    # 商品管理：点击全部/待发/已发/失败时均主动从数据库加载，无需再点「刷新页面」
    use_cache_only = tab_prefix != "collected_mgmt"
    _refresh_table(main_window, tab_prefix, from_cache_only=use_cache_only)


def _run_get_recommend_category(webview, cookie_for_request, image_url_first, main_window, on_success, on_fail, inner_retry=True):
    """通过页面 fetch 获取推荐类目，成功调用 on_success(rec_cat)，超时/失败调用 on_fail()。inner_retry=True 时超时会在内部重试一次。"""
    import json
    from PyQt6.QtCore import QTimer
    from publish_1688item import build_recommend_category_request, parse_recommend_category_response
    rec_url, rec_body = build_recommend_category_request(cookie_for_request, [image_url_first] if image_url_first else [])
    if not rec_url or not rec_body:
        on_fail()
        return
    url_esc = json.dumps(rec_url)
    body_esc = json.dumps(rec_body)
    script = (
        "window.__xianyuRecommendCategoryJson = null;"
        "fetch(" + url_esc + ", { method: 'POST', body: " + body_esc + ", credentials: 'include', headers: { 'Content-Type': 'application/x-www-form-urlencoded' } })"
        ".then(function(r){ return r.text(); })"
        ".then(function(t){ window.__xianyuRecommendCategoryJson = t; })"
        ".catch(function(){ window.__xianyuRecommendCategoryJson = '__ERROR__'; });"
    )
    if not webview or not webview.page():
        on_fail()
        return
    webview.page().runJavaScript(script, lambda _: None)
    poll_interval_ms = 500
    max_attempts = 60
    retry_done = [False]

    def _poll_cat(attempt=0):
        if attempt >= max_attempts:
            if inner_retry and not retry_done[0]:
                retry_done[0] = True
                _mgmt_log(main_window, "  [1688] 获取推荐类目超时，重试一次…")
                webview.page().runJavaScript(script, lambda _: None)
                QTimer.singleShot(poll_interval_ms, lambda: _poll_cat(0))
            else:
                on_fail()
            return
        def on_val(val):
            if val is None or (isinstance(val, str) and val == ""):
                QTimer.singleShot(poll_interval_ms, lambda: _poll_cat(attempt + 1))
                return
            if val == "__ERROR__":
                on_fail()
                return
            rec_cat, _ = parse_recommend_category_response(val)
            if rec_cat:
                on_success(rec_cat)
            else:
                on_fail()
        if webview and webview.page():
            webview.page().runJavaScript(
                "(function(){ var v = window.__xianyuRecommendCategoryJson; window.__xianyuRecommendCategoryJson = null; return v; })()",
                on_val
            )
    QTimer.singleShot(poll_interval_ms, lambda: _poll_cat(0))


def _process_category_retry_list(main_window, retry_list, success_ids, fail_list, item1688_fail_ids,
                                  publish_success_records, on_before_continue, my_shop_id_override, continuation):
    """统一重试「获取推荐类目」失败/超时的条目：每条再请求一次类目，成功则发布，仍失败则记失败并继续下一条。全部完成后调用 continuation()。"""
    from PyQt6.QtCore import QTimer
    setattr(main_window, "collected_mgmt_category_timeout_retry_list", [])
    if not retry_list:
        continuation()
        return
    n = len(retry_list)
    _mgmt_log(main_window, f"  [1688] 开始统一重试获取类目失败的 {n} 条")

    def _record_fail(ctx):
        sid = ctx["source_item_id"] or f"id={ctx['row_id']}"
        fail_list.append(sid)
        reasons = getattr(main_window, "collected_mgmt_last_publish_fail_reasons", None) or {}
        reasons[sid] = "获取推荐类目失败/超时（重试后仍失败）"
        setattr(main_window, "collected_mgmt_last_publish_fail_reasons", reasons)
        if ctx["row_id"] is not None:
            ctx["item1688_fail_ids"].append(ctx["row_id"])
        if ctx.get("on_before_continue"):
            ctx["on_before_continue"]()

    def process_one(i):
        if i >= n:
            continuation()
            return
        ctx = retry_list[i]
        webview = ctx["webview"]
        tit = ctx["tit"]

        def _on_publish_done_retry(pub_result):
            if pub_result.get("success"):
                item_id_new = pub_result.get("item_id", "")
                _mgmt_log(main_window, f"  [1688] 重试发布成功 闲鱼商品ID={item_id_new}")
                success_ids.append(ctx["source_item_id"] or str(ctx["row_id"]))
                try:
                    db = _db(main_window)
                    db.update_item1688_publish_status(ctx["row_id"], item_id_new, 1)
                    _sid = (my_shop_id_override or "").strip() or _resolve_my_shop_id(main_window)
                    if _sid and item_id_new:
                        db.insert_one_my_shop_item(_sid, item_id_new, tit, str(ctx["price"]))
                        main_window.last_my_shop_id_for_published = _sid
                    if isinstance(publish_success_records, list):
                        publish_success_records.append({"row_id": ctx["row_id"], "source_item_id": ctx["source_item_id"], "my_item_id": item_id_new})
                except Exception as e:
                    _mgmt_log(main_window, f"  [1688] 更新数据库状态失败: {e}")
            else:
                err = pub_result.get("error", "未知错误")
                _mgmt_log(main_window, f"  [1688] 重试发布失败: {err}")
                fail_list.append(ctx["source_item_id"] or f"id={ctx['row_id']}")
                reasons = getattr(main_window, "collected_mgmt_last_publish_fail_reasons", None) or {}
                reasons[ctx["source_item_id"] or f"id={ctx['row_id']}"] = str(err)
                setattr(main_window, "collected_mgmt_last_publish_fail_reasons", reasons)
                if ctx["row_id"] is not None:
                    ctx["item1688_fail_ids"].append(ctx["row_id"])
            if ctx.get("on_before_continue"):
                ctx["on_before_continue"]()
            QTimer.singleShot(100, lambda: process_one(i + 1))

        def _do_build_and_publish_retry(cat):
            try:
                from publish_1688item import build_publish_data, build_publish_request
                from detail_publish_flow import fetch_publish_via_page_fetch
                data_obj = build_publish_data(
                    title=ctx["tit"], desc=ctx["desc"], price_yuan=ctx["price"], image_urls=ctx["image_urls"],
                    orig_price_yuan=ctx["price"], cat=cat, addr=ctx["addr"], idle_item_sku_list=None,
                    item_properties=ctx["item_properties"], item_sku_list=ctx["item_sku_list"],
                )
                url, body_str = build_publish_request(ctx["cookie_for_request"], data_obj)
                if not url or body_str is None:
                    _mgmt_log(main_window, "  [1688] 缺少_m_h5_tk，跳过")
                    fail_list.append(ctx["source_item_id"] or f"id={ctx['row_id']}")
                    reasons = getattr(main_window, "collected_mgmt_last_publish_fail_reasons", None) or {}
                    reasons[ctx["source_item_id"] or f"id={ctx['row_id']}"] = "缺少_m_h5_tk"
                    setattr(main_window, "collected_mgmt_last_publish_fail_reasons", reasons)
                    if ctx["row_id"] is not None:
                        ctx["item1688_fail_ids"].append(ctx["row_id"])
                    if ctx.get("on_before_continue"):
                        ctx["on_before_continue"]()
                    QTimer.singleShot(100, lambda: process_one(i + 1))
                    return
                fetch_publish_via_page_fetch(main_window, url, body_str, _on_publish_done_retry, webview=webview)
            except Exception as e:
                _mgmt_log(main_window, f"  [1688] 重试发布异常: {e}")
                _record_fail(ctx)
                fail_list.append(ctx["source_item_id"] or f"id={ctx['row_id']}")
                if ctx["row_id"] is not None:
                    ctx["item1688_fail_ids"].append(ctx["row_id"])
                if ctx.get("on_before_continue"):
                    ctx["on_before_continue"]()
                QTimer.singleShot(100, lambda: process_one(i + 1))

        def _on_retry_category_fail():
            _mgmt_log(main_window, f"  [1688] 重试获取类目仍失败 id={ctx['row_id']}")
            _record_fail(ctx)
            QTimer.singleShot(100, lambda: process_one(i + 1))

        _run_get_recommend_category(
            webview, ctx["cookie_for_request"],
            ctx["image_urls"][0] if ctx.get("image_urls") else None,
            main_window,
            on_success=lambda rec_cat: (_mgmt_log(main_window, f"  [1688] 重试获取类目成功 catId={rec_cat.get('catId') or ''}"), _do_build_and_publish_retry(rec_cat)),
            on_fail=_on_retry_category_fail,
            inner_retry=False,
        )

    process_one(0)


def _publish_1688_item(main_window, index, selected, row_data, row_id, source_item_id, title,
                        success_ids, fail_list, premium_pct, fixed_markup, use_source_addr,
                        _next, on_before_continue, my_shop_id_override, cookie_dict_override,
                        webview_override, publish_success_records, item1688_fail_ids=None,
                        rewritten_list=None):
    """发布1688采集的商品。勾选 AI 改文案时使用 rewritten_list 中对应下标的 AI 标题与描述，否则用拼接的原文。"""
    if item1688_fail_ids is None:
        item1688_fail_ids = []
    import json
    import threading
    from PyQt6.QtCore import QTimer
    
    _mgmt_log(main_window, f"[{index + 1}/{len(selected)}] 发布1688商品 任务编码(offer_id)={source_item_id} id={row_id} {title}")
    
    # 解析1688数据
    source_json_str = row_data.get("source_json") or "{}"
    try:
        source_data = json.loads(source_json_str) if isinstance(source_json_str, str) else {}
    except:
        source_data = {}
    
    # 解析价格
    price_str = row_data.get("price") or "0"
    try:
        price = float(price_str) if price_str else 1.0
    except:
        price = 1.0
    
    # 应用溢价
    price = price * (premium_pct / 100.0) + fixed_markup
    
    # 标题与描述：勾选 AI 改文案且本条有改写结果时使用 AI 返回的，否则用拼接原文
    tit = None
    desc = None
    if rewritten_list is not None and index < len(rewritten_list):
        rw = rewritten_list[index]
        if rw is not None and isinstance(rw, (list, tuple)) and len(rw) >= 3:
            vio = rw[2]
            if isinstance(vio, dict) and vio.get("violation_detected"):
                reason = (vio.get("violation_reason") or "").strip() or "（未返回原因）"
                words = vio.get("violation_words") or []
                words_str = "、".join(str(w) for w in words) if words else "无"
                _mgmt_log(main_window, f"  [1688] 【违规跳过】offer_id={source_item_id} 采集id={row_id}")
                _mgmt_log(main_window, f"      违规原因: {reason}")
                _mgmt_log(main_window, f"      违禁词: {words_str}")
                fail_list.append(source_item_id or f"id={row_id}")
                fail_reason_text = "【AI违规】原因: %s 违禁词: %s" % (reason, words_str)
                reasons = getattr(main_window, "collected_mgmt_last_publish_fail_reasons", None) or {}
                reasons[source_item_id or f"id={row_id}"] = fail_reason_text
                if row_id is not None:
                    reasons["id=" + str(row_id)] = fail_reason_text
                setattr(main_window, "collected_mgmt_last_publish_fail_reasons", reasons)
                vio_ids = set(getattr(main_window, "collected_mgmt_violation_skipped_ids", None) or [])
                vio_ids.add(str(source_item_id or f"id={row_id}"))
                vio_ids.add("id=" + str(row_id))
                setattr(main_window, "collected_mgmt_violation_skipped_ids", vio_ids)
                vio_info = dict(getattr(main_window, "collected_mgmt_violation_info", None) or {})
                vio_info[str(source_item_id or row_id)] = vio
                setattr(main_window, "collected_mgmt_violation_info", vio_info)
                if on_before_continue:
                    on_before_continue()
                QTimer.singleShot(100, _next)
                return
            if rw[0] is not None and rw[1] is not None:
                tit, desc = rw[0], rw[1]
                _mgmt_log(main_window, "  [1688] 使用 AI 改写标题与描述")
        elif rw is None:
            _mgmt_log(main_window, "  [1688] 【AI改文案】本条尚未收到改写结果，使用原文发布")
    if tit is None or desc is None:
        tit = (row_data.get("title") or "采集商品")[:30]
        attrs = source_data.get("productAttributes", [])
        attrs_str = _format_1688_attrs_readable(attrs)
        desc_parts = [row_data.get("title"), attrs_str, source_data.get("detailDesc", "")]
        desc = "\n".join(p for p in desc_parts if p) or tit or "采集商品"
    
    # 解析SKU
    sku_map_str = row_data.get("sku_map_json") or ""
    item_properties, item_sku_list = None, None
    if sku_map_str:
        try:
            item_properties, item_sku_list = _1688_sku_to_xianyu_for_publish("", sku_map_str, main_price_yuan=price)
            if item_properties and item_sku_list:
                _mgmt_log(main_window, f"  [1688] SKU解析成功: {len(item_sku_list)} 条SKU")
        except Exception as e:
            _mgmt_log(main_window, f"  [1688] SKU解析异常: {e}")
    
    # 单规格处理
    if item_properties is None or item_sku_list is None:
        item_properties = None
        item_sku_list = None
        _mgmt_log(main_window, "  [1688] 无SKU，按单规格发布")
    else:
        # 对SKU价格应用溢价
        item_sku_list = _apply_premium_to_sku_list(item_sku_list, premium_pct, fixed_markup)
    
    # 处理发货地址
    addr = None
    location_str = (row_data.get("location") or "").strip()
    if location_str and use_source_addr:
        addr = {"city": location_str, "area": location_str}
        try:
            from fetch_item_detail import fill_item_addr_if_incomplete
            cookie_str = getattr(main_window, "cookie_str", "") or ""
            addr = fill_item_addr_if_incomplete(addr, cookie_str)
            if addr and addr.get("poiId"):
                _mgmt_log(main_window, f"  [1688] 发货地「{location_str}」POI补全成功")
            else:
                _mgmt_log(main_window, f"  [1688] 发货地「{location_str}」POI补全失败，使用默认地址")
                addr = None
        except Exception as e:
            _mgmt_log(main_window, f"  [1688] 发货地POI补全异常: {e}")
            addr = None
    
    # 获取图片URL列表
    try:
        image_urls = json.loads(row_data.get("image_urls_json") or "[]")
        if not isinstance(image_urls, list):
            image_urls = []
    except:
        image_urls = []
    image_urls = [u.strip() for u in image_urls if u.strip()][:9]
    
    if not image_urls:
        _mgmt_log(main_window, "  [1688] 无可用图片，跳过")
        fail_list.append(source_item_id or f"id={row_id}")
        reasons = getattr(main_window, "collected_mgmt_last_publish_fail_reasons", None) or {}
        reasons[source_item_id or f"id={row_id}"] = "无可用图片"
        setattr(main_window, "collected_mgmt_last_publish_fail_reasons", reasons)
        if row_id is not None:
            item1688_fail_ids.append(row_id)
        if on_before_continue:
            on_before_continue()
        QTimer.singleShot(100, _next)
        return
    
    _mgmt_log(main_window, f"  [1688] 使用 {len(image_urls)} 张图片")
    
    webview = webview_override if webview_override is not None else main_window._main_webview
    if not webview or not webview.page():
        _mgmt_log(main_window, "  [1688] 无可用webview，跳过")
        fail_list.append(source_item_id or f"id={row_id}")
        reasons = getattr(main_window, "collected_mgmt_last_publish_fail_reasons", None) or {}
        reasons[source_item_id or f"id={row_id}"] = "无可用webview"
        setattr(main_window, "collected_mgmt_last_publish_fail_reasons", reasons)
        if row_id is not None:
            item1688_fail_ids.append(row_id)
        if on_before_continue:
            on_before_continue()
        QTimer.singleShot(100, _next)
        return

    cookie_for_request = cookie_dict_override if cookie_dict_override is not None else main_window.cookie_dict

    def _on_publish_done(pub_result):
        """fetch_publish_via_page_fetch 回调，pub_result 为已解析的 dict。"""
        if pub_result.get("success"):
            item_id_new = pub_result.get("item_id", "")
            _mgmt_log(main_window, f"  [1688] 发布成功 闲鱼商品ID={item_id_new}")
            success_ids.append(source_item_id or str(row_id))
            try:
                db = _db(main_window)
                db.update_item1688_publish_status(row_id, item_id_new, 1)
                # 写入 my_shop_items 并记录发布时间（published_at），已发列表才能显示发布时间
                _sid = (my_shop_id_override or "").strip() or _resolve_my_shop_id(main_window)
                if _sid and item_id_new:
                    db.insert_one_my_shop_item(_sid, item_id_new, tit, str(price))
                    main_window.last_my_shop_id_for_published = _sid  # 供發布批次結束後立即刷新已發列表
            except Exception as e:
                _mgmt_log(main_window, f"  [1688] 更新数据库状态失败: {e}")
            if isinstance(publish_success_records, list):
                publish_success_records.append({"row_id": row_id, "source_item_id": source_item_id, "my_item_id": item_id_new})
        else:
            err = pub_result.get("error", "未知错误")
            _mgmt_log(main_window, f"  [1688] 发布失败: {err}")
            fail_list.append(source_item_id or f"id={row_id}")
            reasons = getattr(main_window, "collected_mgmt_last_publish_fail_reasons", None) or {}
            reasons[source_item_id or f"id={row_id}"] = str(err)
            setattr(main_window, "collected_mgmt_last_publish_fail_reasons", reasons)
            if row_id is not None:
                item1688_fail_ids.append(row_id)
        if on_before_continue:
            on_before_continue()
        QTimer.singleShot(100, _next)

    def _do_build_and_publish(cat):
        """根据类目 cat 组包并调用页面 fetch 发布（与1688发布测试一致）。"""
        try:
            from publish_1688item import build_publish_data, build_publish_request
            from detail_publish_flow import fetch_publish_via_page_fetch
            data_obj = build_publish_data(
                title=tit,
                desc=desc,
                price_yuan=price,
                image_urls=image_urls,
                orig_price_yuan=price,
                cat=cat,
                addr=addr,
                idle_item_sku_list=None,
                item_properties=item_properties,
                item_sku_list=item_sku_list,
            )
            url, body_str = build_publish_request(cookie_for_request, data_obj)
            if not url or body_str is None:
                _mgmt_log(main_window, "  [1688] 缺少_m_h5_tk，跳过")
                fail_list.append(source_item_id or f"id={row_id}")
                reasons = getattr(main_window, "collected_mgmt_last_publish_fail_reasons", None) or {}
                reasons[source_item_id or f"id={row_id}"] = "缺少_m_h5_tk（请刷新闲鱼页或重新登录）"
                setattr(main_window, "collected_mgmt_last_publish_fail_reasons", reasons)
                if row_id is not None:
                    item1688_fail_ids.append(row_id)
                if on_before_continue:
                    on_before_continue()
                QTimer.singleShot(100, _next)
                return
            _mgmt_log(main_window, "  [1688] 已组包，使用 IM 页面 fetch 发布（同1688发布测试）")
            fetch_publish_via_page_fetch(main_window, url, body_str, _on_publish_done, webview=webview)
        except Exception as e:
            _mgmt_log(main_window, f"  [1688] 发布异常: {e}")
            fail_list.append(source_item_id or f"id={row_id}")
            reasons = getattr(main_window, "collected_mgmt_last_publish_fail_reasons", None) or {}
            reasons[source_item_id or f"id={row_id}"] = str(e)
            setattr(main_window, "collected_mgmt_last_publish_fail_reasons", reasons)
            if row_id is not None:
                item1688_fail_ids.append(row_id)
            if on_before_continue:
                on_before_continue()
            QTimer.singleShot(100, _next)

    # 必须先获取推荐类目再发布，无类目不发布；获取失败/超时的本条加入待重试，本批发完后统一重试一次
    try:
        if not image_urls or not cookie_for_request:
            _mgmt_log(main_window, "  [1688] 无主图或 Cookie，无法获取类目，跳过")
            fail_list.append(source_item_id or f"id={row_id}")
            reasons = getattr(main_window, "collected_mgmt_last_publish_fail_reasons", None) or {}
            reasons[source_item_id or f"id={row_id}"] = "无主图或Cookie，无法获取类目"
            setattr(main_window, "collected_mgmt_last_publish_fail_reasons", reasons)
            if row_id is not None:
                item1688_fail_ids.append(row_id)
            if on_before_continue:
                on_before_continue()
            QTimer.singleShot(100, _next)
            return
        ctx = {
            "main_window": main_window, "webview": webview, "row_id": row_id, "source_item_id": source_item_id,
            "tit": tit, "desc": desc, "price": price, "image_urls": image_urls,
            "item_properties": item_properties, "item_sku_list": item_sku_list, "addr": addr,
            "cookie_for_request": cookie_for_request, "success_ids": success_ids, "fail_list": fail_list,
            "item1688_fail_ids": item1688_fail_ids, "on_before_continue": on_before_continue,
            "publish_success_records": publish_success_records, "my_shop_id_override": my_shop_id_override,
        }

        def _on_category_fail():
            retry_list = getattr(main_window, "collected_mgmt_category_timeout_retry_list", None) or []
            retry_list.append(ctx)
            setattr(main_window, "collected_mgmt_category_timeout_retry_list", retry_list)
            _mgmt_log(main_window, "  [1688] 获取推荐类目失败/超时，已加入待重试列表")
            if on_before_continue:
                on_before_continue()
            QTimer.singleShot(100, _next)

        _mgmt_log(main_window, "  [1688] 正在根据主图获取推荐类目（IM 页面 fetch）…")
        _run_get_recommend_category(
            webview, cookie_for_request, image_urls[0], main_window,
            on_success=lambda rec_cat: (_mgmt_log(main_window, f"  [1688] 推荐类目获取成功 catId={rec_cat.get('catId') or ''}"), _do_build_and_publish(rec_cat)),
            on_fail=_on_category_fail,
            inner_retry=True,
        )
    except Exception as e:
        _mgmt_log(main_window, f"  [1688] 发布异常: {e}")
        fail_list.append(source_item_id or f"id={row_id}")
        if on_before_continue:
            on_before_continue()
        QTimer.singleShot(100, _next)


def _format_1688_attrs_readable(attrs):
    """格式化1688商品属性为可读字符串。"""
    if not attrs:
        return ""
    parts = []
    for a in attrs:
        if isinstance(a, dict):
            name = a.get("name") or ""
            value = a.get("value") or ""
            if name and value:
                parts.append(f"{name}: {value}")
    return "\n".join(parts)


def _1688_sku_to_xianyu_for_publish(sku_props_str, sku_map_str, main_price_yuan=None):
    """将1688 SKU JSON转为闲鱼 item_properties + item_sku_list。"""
    from ui_tab_1688_collect import _1688_excel_sku_to_xianyu as _1688_sku_converter
    return _1688_sku_converter(sku_props_str, sku_map_str, main_price_yuan)


def _apply_premium_to_sku_list(sku_list, premium_pct, fixed_markup):
    """对SKU列表中的价格应用溢价。"""
    if not sku_list:
        return sku_list
    out = []
    for s in sku_list:
        d = dict(s) if isinstance(s, dict) else s
        try:
            old_cent = int(d.get("priceInCent", 0))
            old_yuan = old_cent / 100.0
            new_yuan = old_yuan * (premium_pct / 100.0) + fixed_markup
            d["priceInCent"] = str(max(1, int(round(new_yuan * 100))))
        except:
            pass
        out.append(d)
    return out


def build_collected_mgmt_tab(main_window):
    """构建本店商品管理标签页，返回 QWidget。"""
    widget = QWidget()
    layout = QVBoxLayout(widget)
    # IM 页取到昵称/userId 后刷新本表；防抖合并短时间多次回调，减轻主线程卡顿
    _im_shop_refresh_debounce = QTimer(main_window)
    _im_shop_refresh_debounce.setSingleShot(True)
    _im_shop_refresh_debounce.setInterval(450)
    _im_shop_refresh_debounce.timeout.connect(lambda: _refresh_table(main_window))

    def _on_im_user_info_updated():
        _im_shop_refresh_debounce.stop()
        _im_shop_refresh_debounce.start()

    main_window._on_im_user_info_updated = _on_im_user_info_updated
    # 发布失败不在启动时查库，等用户首次点击「发布失败」再加载
    main_window.collected_mgmt_last_publish_fail_ids = set()
    main_window.collected_mgmt_last_publish_fail_reasons = {}
    main_window._publish_fail_data_loaded = False

    lbl_tip = QLabel(
        "如果发现a店铺已发布的商品显示在b店铺，请来回点击切换上面的店铺标签↖↑↗"
    )
    font = lbl_tip.font()
    font.setPointSize(font.pointSize() + 1)
    font.setWeight(QFont.Weight.Bold)
    lbl_tip.setFont(font)
    lbl_tip.setWordWrap(True)
    lbl_tip.setMaximumHeight(56)
    layout.addWidget(lbl_tip)

    # 工具栏（使用上家地址已移至发布二次确认对话框）
    tool_row = QHBoxLayout()
    # 全部 / 待发布 / 已发布 / 发布失败 筛选（条数在刷新时更新）
    main_window.collected_mgmt_publish_filter = "pending"
    btn_all = QPushButton("全部采集(0)")
    btn_all.setToolTip("采集表总行数近似值（MySQL 统计信息，略快于精确 COUNT；含已删行时与「未删除」列表可能不一致）。已发=本店在售同步条数。")
    btn_pending = QPushButton("待发(0)")
    btn_published = QPushButton("已发(0)")
    btn_published.setToolTip("本店商品表 my_shop_items 条数（全表分页）。源商品ID 仅对通过本工具发布的商品有值。")
    btn_failed = QPushButton("失败(0)")
    btn_failed.setToolTip("显示最近一次「发布选中」中失败或违规跳过的商品，便于重试或修改")
    btn_pulloff = QPushButton("已下架")
    btn_pulloff.setToolTip("本店已下架商品（来自快照）。请先到「小店数据」页切到「已下架」并点「更新数据」拉取，或点「刷新页面」从数据库快照加载。")
    main_window.collected_mgmt_btn_all = btn_all
    main_window.collected_mgmt_btn_pending = btn_pending
    main_window.collected_mgmt_btn_published = btn_published
    main_window.collected_mgmt_btn_failed = btn_failed
    main_window.collected_mgmt_btn_pulloff = btn_pulloff
    btn_prev = QPushButton("上一页")
    btn_next = QPushButton("下一页")
    btn_pending.setStyleSheet(BTN_STYLE_PENDING)
    btn_publish = QPushButton("发布")
    btn_publish.clicked.connect(lambda: _do_publish_selected(main_window))
    btn_publish.setStyleSheet(BTN_STYLE_PENDING)
    btn_prev.setStyleSheet(BTN_STYLE_ACTIVE)
    btn_next.setStyleSheet(BTN_STYLE_ACTIVE)
    btn_all.clicked.connect(lambda: _set_publish_filter(main_window, "all", btn_all, btn_pending, btn_published, btn_failed, btn_publish, btn_prev, btn_next, "collected_mgmt", None, btn_pulloff))
    btn_pending.clicked.connect(lambda: _set_publish_filter(main_window, "pending", btn_all, btn_pending, btn_published, btn_failed, btn_publish, btn_prev, btn_next, "collected_mgmt", None, btn_pulloff))
    btn_published.clicked.connect(lambda: _set_publish_filter(main_window, "published", btn_all, btn_pending, btn_published, btn_failed, btn_publish, btn_prev, btn_next, "collected_mgmt", None, btn_pulloff))
    btn_failed.clicked.connect(lambda: _set_publish_filter(main_window, "failed", btn_all, btn_pending, btn_published, btn_failed, btn_publish, btn_prev, btn_next, "collected_mgmt", None, btn_pulloff))
    btn_pulloff.clicked.connect(lambda: _set_publish_filter(main_window, "pulloff", btn_all, btn_pending, btn_published, btn_failed, btn_publish, btn_prev, btn_next, "collected_mgmt", None, btn_pulloff))
    # 平台选择下拉框：闲鱼/1688（待发/全部采集时可用，已发布共享）
    main_window.collected_mgmt_platform = "xianyu"  # 默认闲鱼
    combo_platform = QComboBox()
    combo_platform.setMinimumWidth(80)
    combo_platform.addItems(["闲鱼", "1688"])
    combo_platform.setCurrentIndex(0)
    combo_platform.setToolTip("选择采集平台：闲鱼=collected_items 表，1688=item1688 表（仅待发/全部采集）")
    main_window.collected_mgmt_combo_platform = combo_platform
    def _on_platform_changed():
        platform = "xianyu" if combo_platform.currentIndex() == 0 else "1688"
        main_window.collected_mgmt_platform = platform
        _invalidate_collected_mgmt_cache(main_window)
        _update_publish_filter_counts(main_window)  # 切換平台後立刻更新按鈕數量（全部/待發等顯示當前平台）
        _refresh_table(main_window)
    combo_platform.currentIndexChanged.connect(lambda _: _on_platform_changed())
    btn_pull_api = QPushButton("同步商品")
    btn_pull_api.setToolTip("从闲鱼 API 同步本店在售商品并合并到已发布列表，需要时手动点击")
    btn_pull_api.clicked.connect(lambda: _do_pull_api_update(main_window))
    btn_pull_api.setStyleSheet(BTN_STYLE_SYNC)
    btn_refresh_page = QPushButton("刷新页面")
    btn_refresh_page.setToolTip("从数据库重新加载当前列表；切换全部/待发/已发时仅用缓存，点此才更新")
    btn_refresh_page.clicked.connect(lambda: _refresh_table(main_window))
    btn_refresh_page.setStyleSheet(BTN_STYLE_ACTIVE)
    def _do_prev_page():
        if _get_publish_filter(main_window) == "published":
            _shop_prev_page(main_window)
        else:
            _db_prev_page(main_window)
    def _do_next_page():
        if _get_publish_filter(main_window) == "published":
            _shop_next_page(main_window)
        else:
            _db_next_page(main_window)
    btn_prev.clicked.connect(_do_prev_page)
    btn_next.clicked.connect(_do_next_page)
    tool_row.addWidget(btn_all)
    tool_row.addWidget(btn_pending)
    tool_row.addWidget(btn_published)
    tool_row.addWidget(btn_pulloff)
    tool_row.addWidget(btn_failed)
    tool_row.addWidget(combo_platform)
    tool_row.addSpacing(8)
    tool_row.addWidget(btn_publish)
    tool_row.addWidget(btn_pull_api)
    tool_row.addWidget(btn_refresh_page)
    main_window.collected_mgmt_btn_prev = btn_prev
    main_window.collected_mgmt_btn_next = btn_next
    lbl_page = QLabel("")
    main_window.collected_mgmt_lbl_page = lbl_page
    tool_row.addWidget(btn_prev)
    tool_row.addWidget(btn_next)
    tool_row.addWidget(lbl_page)
    # 每页条数筛选：20 / 100 / 300 / 500，默认 20
    main_window.collected_mgmt_page_size = 20
    combo_page_size = QComboBox()
    combo_page_size.setMinimumWidth(58)
    combo_page_size.addItems(["20", "100", "300", "500"])
    combo_page_size.setCurrentIndex(0)
    main_window.collected_mgmt_combo_page_size = combo_page_size

    def _on_page_size_changed():
        main_window.collected_mgmt_page_size = parse_page_size_from_combo_text(combo_page_size.currentText())
        main_window.collected_mgmt_db_page = 1
        main_window.collected_mgmt_shop_page = 1
        _invalidate_collected_mgmt_cache(main_window)  # 清缓存，否则仍用旧每页条数建的缓存，表格不会立即变成新条数
        _refresh_table(main_window)

    combo_page_size.currentIndexChanged.connect(lambda _: _on_page_size_changed())
    tool_row.addWidget(combo_page_size)
    tool_row.addSpacing(6)  # 与搜索框紧挨分页
    # 关键字搜索框：紧贴分页显示框，宽度加大
    main_window.collected_mgmt_item_input = QLineEdit()
    main_window.collected_mgmt_item_input.setPlaceholderText("搜索：关键字/关键字分类/本店商品ID/源商品ID")
    main_window.collected_mgmt_item_input.setMinimumWidth(200)
    main_window.collected_mgmt_item_input.setMaximumWidth(380)
    main_window.collected_mgmt_item_input.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
    main_window.collected_mgmt_item_input.setClearButtonEnabled(True)
    main_window.collected_mgmt_item_input.textChanged.connect(lambda: _on_search_changed(main_window))
    tool_row.addWidget(main_window.collected_mgmt_item_input)
    tool_row.addStretch()  # 分页、每页条数、搜索框整体往左靠紧
    layout.addLayout(tool_row)
    # 以搜索框为界：缩小窗口时左侧可缩，右侧（搜索+下架等）不低于 520px，整页最小宽度保证不覆盖搜索框
    # 计算表格最小宽度：130+80+150(标题最小)+80+80+110+110+100+100+130+60 = 1130，留出滚动条空间
    widget.setMinimumWidth(1180)

    # 表格：允许选中单元格并复制
    main_window.collected_mgmt_table = QTableWidget()
    main_window.collected_mgmt_table.setColumnCount(11)
    main_window.collected_mgmt_table.setHorizontalHeaderLabels(["双击全选id", "来源", "标题", "关键字分类", "创建分类", "源商品ID", "本店商品ID", "关联店铺", "采集人", "采集时间", "转聊"])
    # 设置列宽策略：双击全选id 固定 70px，来源固定 40px，标题自适应拉伸，其余列根据内容调整
    main_window.collected_mgmt_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
    main_window.collected_mgmt_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed)
    main_window.collected_mgmt_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
    # 其他列使用 Interactive 模式，用户可手动调整，默认根据内容调整
    for col in range(3, 11):
        main_window.collected_mgmt_table.horizontalHeader().setSectionResizeMode(col, QHeaderView.ResizeMode.Interactive)
    main_window.collected_mgmt_table.setColumnWidth(0, 70)
    main_window.collected_mgmt_table.setColumnWidth(1, 40)
    # 设置其他列的默认宽度
    main_window.collected_mgmt_table.setColumnWidth(3, 80)   # 关键字分类
    main_window.collected_mgmt_table.setColumnWidth(4, 80)   # 创建分类
    main_window.collected_mgmt_table.setColumnWidth(5, 110)  # 源商品ID
    main_window.collected_mgmt_table.setColumnWidth(6, 110)  # 本店商品ID
    main_window.collected_mgmt_table.setColumnWidth(7, 100)  # 关联店铺
    main_window.collected_mgmt_table.setColumnWidth(8, 100)  # 采集人
    main_window.collected_mgmt_table.setColumnWidth(9, 130)  # 采集时间
    main_window.collected_mgmt_table.setColumnWidth(10, 60)  # 转聊
    main_window.collected_mgmt_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectItems)
    main_window.collected_mgmt_table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
    main_window.collected_mgmt_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    # 右键菜单 + Ctrl+C 复制
    main_window.collected_mgmt_table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
    main_window.collected_mgmt_table.customContextMenuRequested.connect(
        lambda pos: _show_table_context_menu(main_window, pos)
    )
    shortcut = QShortcut(QKeySequence.StandardKey.Copy, main_window.collected_mgmt_table)
    shortcut.activated.connect(lambda: _copy_selected_cells(main_window))
    # 单击/双击 源商品ID、本店商品ID：用本机默认浏览器打开
    main_window.collected_mgmt_table.cellClicked.connect(
        lambda row, col: _open_mgmt_table_id_in_browser(main_window, row, col)
    )
    main_window.collected_mgmt_table.cellDoubleClicked.connect(
        lambda row, col: _on_table_cell_double_clicked(main_window, row, col)
    )
    # 单击「创建分类」列表头：打开管理分类对话框；双击「双击全选id」列表头：全选/取消全选
    main_window.collected_mgmt_table.horizontalHeader().sectionClicked.connect(
        lambda idx: _on_mgmt_header_clicked(main_window, idx)
    )
    main_window.collected_mgmt_table.horizontalHeader().sectionDoubleClicked.connect(
        lambda idx: _on_select_header_double_clicked(main_window, idx)
    )
    layout.addWidget(main_window.collected_mgmt_table, 1)

    # 日志：操作日志与功能按钮同一行（下架、删除等移到底部）
    log_group = QGroupBox()
    log_layout = QVBoxLayout(log_group)
    log_header = QHBoxLayout()
    log_header.addWidget(QLabel("操作日志"))
    log_header.addSpacing(12)
    btn_upshelf = QPushButton("上架")
    btn_upshelf.setToolTip("仅已发/已下架：勾选商品后点击，用编辑接口拉数据并设置 itemStatus=1 提交，顺序执行")
    btn_upshelf.clicked.connect(lambda: _do_upshelf_from_mgmt(main_window))
    btn_upshelf.setStyleSheet(BTN_STYLE_PENDING)
    log_header.addWidget(btn_upshelf)
    btn_downshelf = QPushButton("下架")
    btn_downshelf.setToolTip("复用功能区 API，优先用选中行")
    btn_downshelf.clicked.connect(lambda: _do_downshelf_from_mgmt(main_window))
    btn_downshelf.setStyleSheet(BTN_STYLE_DOWNSHELF)
    log_header.addWidget(btn_downshelf)
    btn_delete = QPushButton("删除")
    btn_delete.setToolTip("待发布：从数据库删除选中记录；已发布：调闲鱼接口删除")
    btn_delete.clicked.connect(lambda: _do_delete_from_mgmt(main_window))
    btn_delete.setStyleSheet(BTN_STYLE_DELETE)
    log_header.addWidget(btn_delete)
    btn_delete_republish = QPushButton("删旧发新")
    btn_delete_republish.setToolTip("仅已发布：用本店商品数据先发布再删除旧商品；转聊默认继承原商品")
    btn_delete_republish.clicked.connect(lambda: _do_delete_and_republish(main_window))
    btn_delete_republish.setStyleSheet(BTN_STYLE_ACTIVE)
    log_header.addWidget(btn_delete_republish)
    btn_set_relay = QPushButton("设置转聊")
    btn_set_relay.setToolTip("勾选商品后点击，开启转聊（客户咨询自动转发给源店铺）")
    btn_set_relay.clicked.connect(lambda: _do_set_relay(main_window, True))
    btn_set_relay.setStyleSheet(BTN_STYLE_FETCH)
    log_header.addWidget(btn_set_relay)
    btn_unset_relay = QPushButton("取消转聊")
    btn_unset_relay.setToolTip("勾选商品后点击，取消转聊")
    btn_unset_relay.clicked.connect(lambda: _do_set_relay(main_window, False))
    btn_unset_relay.setStyleSheet(BTN_STYLE_NORMAL)
    log_header.addWidget(btn_unset_relay)
    btn_ai_config = QPushButton("AI配置")
    btn_ai_config.setToolTip("配置 AI 模型、API Key 与提示词（发布前改文案用）")
    btn_ai_config.clicked.connect(lambda: _show_ai_config_dialog(main_window))
    btn_ai_config.setStyleSheet("QPushButton { background: #607D8B; color: white; padding: 6px 12px; }")
    log_header.addWidget(btn_ai_config)
    btn_mark_deleted = QPushButton("一键标记删除")
    btn_mark_deleted.setToolTip("仅已发：将当前店铺本地已发记录全部从数据库删除（不调闲鱼）。用于测试：标记后再点「同步商品」可验证对应关系是否恢复。")
    btn_mark_deleted.clicked.connect(lambda: _do_mark_shop_items_deleted(main_window))
    btn_mark_deleted.setStyleSheet(BTN_STYLE_DOWNSHELF)
    log_header.addWidget(btn_mark_deleted)
    btn_polish = QPushButton("一键擦亮")
    btn_polish.setToolTip("在 IM 页同源请求擦亮全店在售商品，需保持闲鱼 IM 页登录")
    btn_polish.setStyleSheet("QPushButton { background: #E91E63; color: white; padding: 6px 12px; border-radius: 4px; }")
    btn_polish.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
    btn_polish.clicked.connect(lambda: _on_polish_clicked(main_window))
    log_header.addWidget(btn_polish)
    log_header.addStretch(1)
    btn_clear_log = QPushButton("清空日志")
    btn_clear_log.clicked.connect(lambda: _clear_collected_mgmt_log_current_tag(main_window))
    log_header.addWidget(btn_clear_log)
    log_layout.addLayout(log_header)
    main_window.collected_mgmt_log_buffers = {}
    main_window.collected_mgmt_log = QTextEdit()
    main_window.collected_mgmt_log.setReadOnly(True)
    main_window.collected_mgmt_log.setMaximumHeight(120)
    log_layout.addWidget(main_window.collected_mgmt_log)
    layout.addWidget(log_group)

    # 不在构建时刷新，仅当用户点击侧栏「本店商品管理」切到该页时由 main_stack.currentChanged(4) 触发 _refresh_table

    return widget


def build_analytics_tab(main_window):
    """数据分析页：在售/已下架，按当前店铺拉取并写入快照（可与次日对比）。"""
    widget = QWidget()
    layout = QVBoxLayout(widget)

    lbl_tip = QLabel("本店数据页：在售/已下架。点「更新数据」从闲鱼拉回当前店铺数据并写入快照，可与次日对比；切换 IM 标签即切换店铺，不串数据。")
    lbl_tip.setWordWrap(True)
    lbl_tip.setMaximumHeight(40)
    layout.addWidget(lbl_tip)

    tool_row = QHBoxLayout()
    main_window.collected_analytics_publish_filter = "onsale"
    main_window.collected_analytics_btn_all = None
    main_window.collected_analytics_btn_pending = None
    main_window.collected_analytics_btn_published = None
    btn_onsale = QPushButton("在售")
    btn_onsale.setToolTip("在售列表。点「更新数据」从闲鱼拉回当前店铺全部在售数据并写入快照（可与次日对比）。")
    btn_pulloff = QPushButton("已下架")
    btn_pulloff.setToolTip("已下架列表。点「更新数据」从闲鱼拉回当前店铺全部已下架数据并写入快照（可与次日对比）。")
    main_window.collected_analytics_btn_onsale = btn_onsale
    main_window.collected_analytics_btn_pulloff = btn_pulloff
    btn_onsale.setStyleSheet(BTN_STYLE_ACTIVE)
    btn_onsale.clicked.connect(lambda: _set_publish_filter(main_window, "onsale", None, None, None, None, None, None, None, "collected_analytics", btn_onsale, btn_pulloff))
    btn_pulloff.clicked.connect(lambda: _set_publish_filter(main_window, "pulloff", None, None, None, None, None, None, None, "collected_analytics", btn_onsale, btn_pulloff))
    btn_prev = QPushButton("上一页")
    btn_next = QPushButton("下一页")
    btn_prev.setStyleSheet(BTN_STYLE_ACTIVE)
    btn_next.setStyleSheet(BTN_STYLE_ACTIVE)
    def _analytics_prev():
        main_window._refresh_tab_prefix = "collected_analytics"
        _shop_prev_page(main_window)
    def _analytics_next():
        main_window._refresh_tab_prefix = "collected_analytics"
        _shop_next_page(main_window)
    btn_prev.clicked.connect(_analytics_prev)
    btn_next.clicked.connect(_analytics_next)
    tool_row.addWidget(btn_onsale)
    tool_row.addWidget(btn_pulloff)
    main_window.collected_analytics_btn_prev = btn_prev
    main_window.collected_analytics_btn_next = btn_next
    lbl_page = QLabel("")
    main_window.collected_analytics_lbl_page = lbl_page
    tool_row.addWidget(btn_prev)
    tool_row.addWidget(btn_next)
    tool_row.addWidget(lbl_page)
    main_window.collected_analytics_page_size = 100
    combo_page_size = QComboBox()
    combo_page_size.setMinimumWidth(58)
    combo_page_size.addItems(["20", "100", "300", "500"])
    main_window.collected_analytics_combo_page_size = combo_page_size
    def _on_analytics_page_size_changed():
        main_window.collected_analytics_page_size = parse_page_size_from_combo_text(combo_page_size.currentText())
        main_window.collected_analytics_shop_page = 1
        _refresh_table(main_window, "collected_analytics")
    combo_page_size.currentIndexChanged.connect(lambda _: _on_analytics_page_size_changed())
    tool_row.addWidget(combo_page_size)
    tool_row.addStretch(1)
    # 搜索框与下架等按钮放在同一容器内，整体不被压缩
    right_group = QWidget()
    right_group.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
    right_row = QHBoxLayout(right_group)
    right_row.setContentsMargins(0, 0, 0, 0)
    right_row.setSpacing(8)
    main_window.collected_analytics_item_input = QLineEdit()
    main_window.collected_analytics_item_input.setPlaceholderText("搜索：关键字/关键字分类/本店商品ID/源商品ID")
    main_window.collected_analytics_item_input.setMinimumWidth(75)
    main_window.collected_analytics_item_input.setMaximumWidth(75)
    main_window.collected_analytics_item_input.setClearButtonEnabled(True)
    main_window.collected_analytics_item_input.textChanged.connect(lambda: _on_search_changed(main_window, "collected_analytics"))
    right_row.addWidget(main_window.collected_analytics_item_input)
    lbl_concurrency = QLabel("并发数:")
    lbl_concurrency.setToolTip("拉取详情、批量删除等操作的并发数，拉自己可设大(如5)，易限流可设小(如2)")
    spin_concurrency = QSpinBox()
    spin_concurrency.setMinimum(1)
    spin_concurrency.setMaximum(20)
    spin_concurrency.setValue(5)
    spin_concurrency.setMinimumWidth(52)
    main_window.collected_analytics_detail_concurrency = spin_concurrency
    right_row.addWidget(lbl_concurrency)
    right_row.addWidget(spin_concurrency)
    main_window.collected_analytics_btn_fetch_detail = None
    btn_execute = QPushButton("更新数据")
    btn_execute.setToolTip("在售/已下架时显示。点击后从闲鱼拉回全部数据并展示，不分页，与已发无关。")
    btn_execute.setStyleSheet(BTN_STYLE_PENDING)
    btn_execute.setVisible(True)
    def _on_analytics_execute():
        main_window._refresh_tab_prefix = "collected_analytics"
        pf = _get_publish_filter(main_window, "collected_analytics")
        if pf in ("onsale", "pulloff"):
            _do_analytics_fetch_list_api(main_window, pf)
    btn_execute.clicked.connect(_on_analytics_execute)
    main_window.collected_analytics_btn_execute = btn_execute
    right_row.addWidget(btn_execute)
    btn_downshelf = QPushButton("下架")
    btn_downshelf.clicked.connect(lambda: _do_downshelf_from_mgmt(main_window))
    btn_downshelf.setStyleSheet(BTN_STYLE_DOWNSHELF)
    right_row.addWidget(btn_downshelf)
    btn_delete = QPushButton("删除")
    btn_delete.clicked.connect(lambda: _do_delete_from_mgmt(main_window))
    btn_delete.setStyleSheet(BTN_STYLE_DELETE)
    right_row.addWidget(btn_delete)
    btn_delete_republish = QPushButton("删旧发新")
    btn_delete_republish.clicked.connect(lambda: _do_delete_and_republish(main_window))
    btn_delete_republish.setStyleSheet(BTN_STYLE_ACTIVE)
    right_row.addWidget(btn_delete_republish)
    tool_row.addWidget(right_group)
    layout.addLayout(tool_row)

    main_window.collected_analytics_empty_hint = QLabel(
        "请点击「更新数据」从闲鱼拉回当前店铺的在售/已下架数据（与当前选中的 IM 标签对应，不串店铺）。"
    )
    main_window.collected_analytics_empty_hint.setWordWrap(True)
    main_window.collected_analytics_empty_hint.setStyleSheet("color: #666; padding: 8px;")
    main_window.collected_analytics_empty_hint.hide()
    layout.addWidget(main_window.collected_analytics_empty_hint)

    main_window.collected_analytics_table = QTableWidget()
    main_window.collected_analytics_table.setColumnCount(12)
    main_window.collected_analytics_table.setHorizontalHeaderLabels(["双击全选id", "标题", "价格", "城市", "类目", "浏览量", "收藏", "想要", "评论", "销售件数", "销售金额", "发布时间"])
    main_window.collected_analytics_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
    main_window.collected_analytics_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectItems)
    main_window.collected_analytics_table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
    main_window.collected_analytics_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    main_window.collected_analytics_table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
    def _analytics_context_menu(pos):
        main_window._refresh_tab_prefix = "collected_analytics"
        _show_table_context_menu(main_window, pos)
    main_window.collected_analytics_table.customContextMenuRequested.connect(_analytics_context_menu)
    shortcut = QShortcut(QKeySequence.StandardKey.Copy, main_window.collected_analytics_table)
    def _analytics_copy():
        main_window._refresh_tab_prefix = "collected_analytics"
        _copy_selected_cells(main_window)
    shortcut.activated.connect(_analytics_copy)
    def _analytics_cell_double_clicked(row, col):
        main_window._refresh_tab_prefix = "collected_analytics"
        tbl = main_window.collected_analytics_table
        if col == 0 and row >= 0 and row < tbl.rowCount():
            w = tbl.cellWidget(row, 0)
            if w is not None:
                row_data = w.property("row_data")
                if isinstance(row_data, dict):
                    item_id = (row_data.get("my_item_id") or row_data.get("itemId") or "").strip()
                    if item_id and item_id != "-":
                        try:
                            webbrowser.open(_GOOFISH_ITEM_URL.format(item_id=item_id))
                        except Exception as e:
                            _mgmt_log(main_window, f"打开闲鱼详情失败: {e}")
                        return
        _on_table_cell_double_clicked(main_window, row, col)

    main_window.collected_analytics_table.cellDoubleClicked.connect(_analytics_cell_double_clicked)
    def _analytics_header_double_clicked(idx):
        main_window._refresh_tab_prefix = "collected_analytics"
        _on_select_header_double_clicked(main_window, idx)

    def _analytics_header_clicked(col):
        _on_analytics_header_clicked(main_window, col)

    main_window.collected_analytics_table.horizontalHeader().sectionClicked.connect(_analytics_header_clicked)
    main_window.collected_analytics_table.horizontalHeader().sectionDoubleClicked.connect(_analytics_header_double_clicked)
    layout.addWidget(main_window.collected_analytics_table, 1)

    log_group = QGroupBox()
    log_layout = QVBoxLayout(log_group)
    log_header = QHBoxLayout()
    log_header.addWidget(QLabel("操作日志"))
    log_header.addStretch(1)
    btn_clear_log = QPushButton("清空日志")
    btn_clear_log.clicked.connect(lambda: _clear_collected_analytics_log_current_tag(main_window) if getattr(main_window, "collected_analytics_log", None) else None)
    log_header.addWidget(btn_clear_log)
    log_layout.addLayout(log_header)
    main_window.collected_analytics_log = QTextEdit()
    main_window.collected_analytics_log.setReadOnly(True)
    main_window.collected_analytics_log.setMaximumHeight(120)
    log_layout.addWidget(main_window.collected_analytics_log)
    layout.addWidget(log_group)

    # 构建完成后延迟刷新一次，从数据库加载最近快照并显示（若有）
    QTimer.singleShot(300, lambda: _refresh_table(main_window, "collected_analytics"))

    return widget
