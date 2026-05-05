#!/usr/bin/env python3
"""
AI客服管理页：创建产品分类（2 级）、关联知识库（分类提示词 + 知识条目）、知识库设计（整体/商品提示词）。
知识库与 DB 已接入，支持加载/保存；后续再接入模型与客户对话。
"""

from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QGroupBox,
    QScrollArea, QFrame, QTreeWidget, QTreeWidgetItem, QHeaderView,
    QMessageBox, QPlainTextEdit, QInputDialog, QAbstractItemView,
    QDialog, QTableWidget, QTableWidgetItem, QLineEdit,
)
from PyQt6.QtCore import Qt

try:
    from loguru import logger
except Exception:
    logger = None

try:
    from ui_tab_collected_mgmt_pkg import common
except Exception:
    common = None


def _db(main_window):
    """当前用户对应的 DB。"""
    if common and getattr(common, "_db", None):
        return common._db(main_window)
    if getattr(main_window, "get_current_db", None):
        return main_window.get_current_db()
    from db import db_manager
    return db_manager


def _get_user_id(main_window):
    """当前登录用户 user_id，未登录返回 None。"""
    try:
        from auth_local import get_current_user
        cur = get_current_user()
        return cur.get("user_id") if cur else None
    except Exception:
        return None


def _get_cookie_id(main_window):
    """当前选中的 IM 店铺 cookie_id（如 shop_xxx），无则返回 ''。"""
    try:
        users = getattr(main_window, "_im_users", None) or []
        idx = getattr(main_window, "_current_im_index", 0)
        if 0 <= idx < len(users):
            u = users[idx]
            unb = (u.get("page_unb") or (u.get("cookie_dict") or {}).get("unb") or "").strip()
            if unb and not unb.startswith("im_tab_"):
                return "shop_%s" % unb
    except Exception:
        pass
    return ""


def _load_ai_category_tree(main_window, tree: QTreeWidget):
    """从数据库加载分类树并填充 tree，二级项带「关联知识库」「添加商品」按钮。"""
    tree.clear()
    db = _db(main_window)
    if not getattr(db, "get_custom_category_tree", None):
        return
    rows = db.get_custom_category_tree()
    by_parent = {}
    for r in rows:
        pid = r.get("parent_id") or 0
        if pid not in by_parent:
            by_parent[pid] = []
        by_parent[pid].append(r)

    def _on_link_kb(item):
        category_id = item.data(0, Qt.ItemDataRole.UserRole) if item else None
        category_name = (item.text(0) or "").strip() if item else ""
        if not category_id:
            return
        _show_link_kb_dialog(main_window, category_id, category_name)

    def _on_add_product(item):
        category_id = item.data(0, Qt.ItemDataRole.UserRole) if item else None
        category_name = (item.text(0) or "").strip() if item else ""
        if not category_id:
            return
        _show_add_product_dialog(main_window, category_id, category_name)

    for r in sorted(by_parent.get(0, []), key=lambda x: (x.get("sort_order", 0), x.get("id", 0))):
        pid = r.get("id")
        name = (r.get("name") or "").strip()
        parent_item = QTreeWidgetItem(tree, [name, "", ""])
        parent_item.setData(0, Qt.ItemDataRole.UserRole, pid)
        parent_item.setData(0, Qt.ItemDataRole.UserRole + 1, 0)
        for c in sorted(by_parent.get(pid, []), key=lambda x: (x.get("sort_order", 0), x.get("id", 0))):
            cid = c.get("id")
            cname = (c.get("name") or "").strip()
            child_item = QTreeWidgetItem(parent_item, [cname, "", ""])
            child_item.setData(0, Qt.ItemDataRole.UserRole, cid)
            child_item.setData(0, Qt.ItemDataRole.UserRole + 1, 1)
            btn_kb = QPushButton("关联知识库")
            btn_kb.setStyleSheet("QPushButton { padding: 4px 10px; font-size: 11px; }")
            btn_product = QPushButton("添加商品")
            btn_product.setStyleSheet("QPushButton { padding: 4px 10px; font-size: 11px; }")
            tree.setItemWidget(child_item, 1, btn_kb)
            tree.setItemWidget(child_item, 2, btn_product)
            btn_kb.clicked.connect(lambda _: _on_link_kb(child_item))
            btn_product.clicked.connect(lambda _: _on_add_product(child_item))
    tree.expandAll()


def _show_link_kb_dialog(main_window, category_id: int, category_name: str):
    """关联知识库弹窗：分类提示词 + 该分类下知识条目列表（增删改）。"""
    user_id = _get_user_id(main_window)
    if user_id is None:
        QMessageBox.warning(main_window, "提示", "请先登录。")
        return
    db = _db(main_window)
    if not getattr(db, "ai_kb_get_category_prompt", None):
        QMessageBox.warning(main_window, "提示", "当前数据库不支持知识库。")
        return

    dlg = QDialog(main_window)
    dlg.setWindowTitle("关联知识库 — %s" % category_name)
    dlg.setMinimumSize(560, 420)
    layout = QVBoxLayout(dlg)

    layout.addWidget(QLabel("分类提示词（该分类下 AI 回复的通用说明）："))
    cat_prompt_edit = QPlainTextEdit()
    cat_prompt_edit.setPlaceholderText("在此填写该分类的总体提示词…")
    cat_prompt_edit.setMinimumHeight(80)
    rec = db.ai_kb_get_category_prompt(user_id, category_id)
    if rec and rec.get("prompt_text"):
        cat_prompt_edit.setPlainText(rec["prompt_text"])
    layout.addWidget(cat_prompt_edit)

    layout.addWidget(QLabel("知识条目（FAQ/卖点/售后等，按顺序拼进回复参考）："))
    tbl = QTableWidget()
    tbl.setColumnCount(4)
    tbl.setHorizontalHeaderLabels(["标题", "正文摘要", "排序", "操作"])
    tbl.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
    tbl.setMaximumHeight(200)

    def refresh_entries():
        tbl.setRowCount(0)
        rows = db.ai_kb_list_entries(user_id, category_id)
        for r in rows:
            row = tbl.rowCount()
            tbl.insertRow(row)
            tbl.setItem(row, 0, QTableWidgetItem((r.get("title") or "")[:80]))
            tbl.setItem(row, 1, QTableWidgetItem((r.get("content") or "")[:100].replace("\n", " ")))
            tbl.setItem(row, 2, QTableWidgetItem(str(r.get("sort_order", 0))))
            btn_del = QPushButton("删除")
            eid = r.get("id")
            btn_del.clicked.connect(lambda _: _del_entry(eid))
            tbl.setCellWidget(row, 3, btn_del)
            tbl.item(row, 0).setData(Qt.ItemDataRole.UserRole, r)

    def _del_entry(entry_id):
        if QMessageBox.question(dlg, "确认", "确定删除该条知识？", QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
            return
        if db.ai_kb_delete_entry(entry_id, user_id):
            refresh_entries()
        else:
            QMessageBox.warning(dlg, "提示", "删除失败。")

    btn_add_entry = QPushButton("新增条目")
    btn_add_entry.clicked.connect(lambda: _add_entry())
    layout.addWidget(btn_add_entry)
    layout.addWidget(tbl)
    refresh_entries()

    def _add_entry():
        title, ok = QInputDialog.getText(dlg, "新增知识条目", "标题：", text="")
        if not ok or not (title or "").strip():
            return
        content, ok2 = QInputDialog.getText(dlg, "新增知识条目", "正文（可多行，此处单行）：", text="")
        if not ok2:
            content = ""
        eid = db.ai_kb_create_entry(user_id, category_id, (title or "").strip(), (content or "").strip(), "", 0)
        if eid:
            refresh_entries()
            QMessageBox.information(dlg, "提示", "已添加。可在列表中删除或后续在「编辑」中修改正文。")
        else:
            QMessageBox.warning(dlg, "提示", "添加失败。")

    btn_save = QPushButton("保存分类提示词")
    btn_save.clicked.connect(lambda: _save_cat_prompt())
    layout.addWidget(btn_save)

    def _save_cat_prompt():
        text = cat_prompt_edit.toPlainText().strip()
        if db.ai_kb_set_category_prompt(user_id, category_id, text):
            QMessageBox.information(dlg, "提示", "已保存。")
        else:
            QMessageBox.warning(dlg, "提示", "保存失败。")

    close_btn = QPushButton("关闭")
    close_btn.clicked.connect(dlg.close)
    layout.addWidget(close_btn)
    dlg.exec()


def _show_add_product_dialog(main_window, category_id: int, category_name: str):
    """添加商品弹窗：从当前店铺已发布商品拉列表，按 ID/关键字筛选，勾选后写入 ai_category_item。"""
    user_id = _get_user_id(main_window)
    if user_id is None:
        QMessageBox.warning(main_window, "提示", "请先登录。")
        return
    my_shop_id = (common._resolve_my_shop_id(main_window) or "").strip() if common else ""
    cookie_id = _get_cookie_id(main_window)
    if not my_shop_id or not cookie_id:
        QMessageBox.warning(main_window, "提示", "请先选择店铺（IM 标签页）。")
        return
    db = _db(main_window)
    if not getattr(db, "get_collected_items", None) or not getattr(db, "ai_kb_add_category_items", None):
        QMessageBox.warning(main_window, "提示", "当前环境不支持添加商品。")
        return

    dlg = QDialog(main_window)
    dlg.setWindowTitle("添加商品 — %s" % category_name)
    dlg.setMinimumSize(620, 420)
    layout = QVBoxLayout(dlg)

    filter_row = QHBoxLayout()
    filter_row.addWidget(QLabel("商品 ID："))
    edit_id = QLineEdit()
    edit_id.setPlaceholderText("按商品 ID 筛选")
    edit_id.setMaximumWidth(180)
    filter_row.addWidget(edit_id)
    filter_row.addWidget(QLabel("关键字："))
    edit_kw = QLineEdit()
    edit_kw.setPlaceholderText("按标题关键字筛选")
    edit_kw.setMaximumWidth(200)
    filter_row.addWidget(edit_kw)
    filter_row.addStretch()
    layout.addLayout(filter_row)

    tbl = QTableWidget()
    tbl.setColumnCount(3)
    tbl.setHorizontalHeaderLabels(["勾选", "商品 ID", "标题"])
    tbl.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
    tbl.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    layout.addWidget(tbl)

    full_list = []
    try:
        full_list = db.get_collected_items(
            user_id=user_id,
            my_shop_id=my_shop_id,
            publish_status="published",
            limit=1000,
            list_only=True,
        )
    except Exception as e:
        if logger:
            logger.debug("get_collected_items 失败: %s", e)
        QMessageBox.warning(dlg, "提示", "拉取已发布商品失败。")
        full_list = []

    def apply_filter():
        id_str = (edit_id.text() or "").strip().lower()
        kw_str = (edit_kw.text() or "").strip()
        filtered = full_list
        if id_str:
            filtered = [r for r in filtered if id_str in (str(r.get("my_item_id") or "")).lower()]
        if kw_str:
            filtered = [r for r in filtered if kw_str in (str(r.get("title") or "")).strip()]
        tbl.setRowCount(0)
        for r in filtered:
            row = tbl.rowCount()
            tbl.insertRow(row)
            chk = QTableWidgetItem()
            chk.setCheckState(Qt.CheckState.Unchecked)
            chk.setData(Qt.ItemDataRole.UserRole, r.get("my_item_id"))
            tbl.setItem(row, 0, chk)
            tbl.setItem(row, 1, QTableWidgetItem((r.get("my_item_id") or "").strip()[:64]))
            tbl.setItem(row, 2, QTableWidgetItem((r.get("title") or "").strip()[:200]))

    edit_id.textChanged.connect(lambda: apply_filter())
    edit_kw.textChanged.connect(lambda: apply_filter())
    apply_filter()

    btn_row = QHBoxLayout()
    def _on_confirm():
        item_ids = []
        for row in range(tbl.rowCount()):
            it = tbl.item(row, 0)
            if it and it.checkState() == Qt.CheckState.Checked:
                iid = it.data(Qt.ItemDataRole.UserRole)
                if iid:
                    item_ids.append(str(iid).strip())
        if not item_ids:
            QMessageBox.information(dlg, "提示", "请先勾选要添加的商品。")
            return
        added, skipped = db.ai_kb_add_category_items(user_id, category_id, cookie_id, item_ids)
        if skipped:
            QMessageBox.information(dlg, "提示", "已添加 %d 个，跳过重复 %d 个。" % (added, skipped))
        else:
            QMessageBox.information(dlg, "提示", "已添加 %d 个。" % added)
        dlg.accept()

    btn_ok = QPushButton("确定")
    btn_cancel = QPushButton("取消")
    btn_ok.clicked.connect(_on_confirm)
    btn_cancel.clicked.connect(dlg.reject)
    btn_row.addWidget(btn_ok)
    btn_row.addWidget(btn_cancel)
    btn_row.addStretch()
    layout.addLayout(btn_row)
    dlg.exec()


def build_ai_customer_tab(main_window):
    """构建 AI 客服管理页，返回 widget。"""
    scroll = QScrollArea()
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(QFrame.Shape.NoFrame)
    scroll.setStyleSheet("QScrollArea { background: transparent; border: none; }")
    content = QWidget()
    layout = QVBoxLayout(content)
    layout.setSpacing(16)

    title = QLabel("AI客服管理")
    title.setStyleSheet("font-size: 18px; font-weight: bold; color: #333;")
    layout.addWidget(title)

    # ---------- 创建产品分类 ----------
    grp_cat = QGroupBox("创建产品分类")
    grp_cat.setStyleSheet("QGroupBox { font-weight: bold; }")
    cat_layout = QVBoxLayout(grp_cat)
    hint = QLabel("点击「创建分类」可创建分类，支持 2 级分类（一级 → 二级）。分类可修改、删除。")
    hint.setStyleSheet("color: #666; font-size: 12px;")
    cat_layout.addWidget(hint)

    btn_row = QHBoxLayout()
    btn_create_cat = QPushButton("创建分类")
    btn_rename = QPushButton("修改")
    btn_delete = QPushButton("删除")
    for b in (btn_create_cat, btn_rename, btn_delete):
        b.setStyleSheet("QPushButton { padding: 6px 14px; }")
    btn_row.addWidget(btn_create_cat)
    btn_row.addWidget(btn_rename)
    btn_row.addWidget(btn_delete)
    btn_row.addStretch()
    cat_layout.addLayout(btn_row)

    tree = QTreeWidget()
    tree.setColumnCount(3)
    tree.setHeaderLabels(["分类名称", "关联知识库", "添加商品"])
    tree.setAlternatingRowColors(True)
    tree.setMinimumHeight(180)
    tree.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    tree.setRootIsDecorated(True)
    tree.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
    tree.header().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
    tree.header().setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
    main_window.ai_customer_category_tree = tree
    _load_ai_category_tree(main_window, tree)
    cat_layout.addWidget(tree)

    explain = QLabel(
        "• 关联知识库：点击可添加该分类的总体提示词与知识条目（FAQ/卖点等）。\n"
        "• 添加商品：点击弹出商品列表勾选提交（后续接入）。"
    )
    explain.setStyleSheet("color: #666; font-size: 11px; margin-top: 6px;")
    explain.setWordWrap(True)
    cat_layout.addWidget(explain)

    def refresh_tree():
        _load_ai_category_tree(main_window, tree)

    def _on_create_category():
        db = _db(main_window)
        if not getattr(db, "create_custom_category", None):
            QMessageBox.warning(main_window, "提示", "当前数据库不支持创建分类。")
            return
        cur = tree.currentItem()
        parent_id = 0
        if cur is not None:
            level = cur.data(0, Qt.ItemDataRole.UserRole + 1)
            if level == 0:
                parent_id = cur.data(0, Qt.ItemDataRole.UserRole) or 0
        if parent_id == 0:
            name, ok = QInputDialog.getText(main_window, "创建一级分类", "输入一级分类名称：", text="")
        else:
            name, ok = QInputDialog.getText(main_window, "创建二级分类", "输入二级分类名称：", text="")
        if not ok or not (name or "").strip():
            return
        nid = db.create_custom_category(parent_id, (name or "").strip())
        if nid:
            refresh_tree()
            QMessageBox.information(main_window, "提示", "已创建分类。")
        else:
            QMessageBox.warning(main_window, "提示", "创建失败。")

    def _on_rename():
        cur = tree.currentItem()
        if not cur:
            QMessageBox.information(main_window, "提示", "请先选中要修改的分类。")
            return
        cid = cur.data(0, Qt.ItemDataRole.UserRole)
        if not cid:
            QMessageBox.information(main_window, "提示", "请选中一个分类节点。")
            return
        old_name = (cur.text(0) or "").strip()
        name, ok = QInputDialog.getText(main_window, "修改分类", "新名称：", text=old_name)
        if not ok or not (name or "").strip():
            return
        db = _db(main_window)
        if not getattr(db, "rename_custom_category", None):
            QMessageBox.warning(main_window, "提示", "当前数据库不支持修改分类。")
            return
        if db.rename_custom_category(cid, (name or "").strip()):
            refresh_tree()
            QMessageBox.information(main_window, "提示", "已修改。")
        else:
            QMessageBox.warning(main_window, "提示", "修改失败。")

    def _on_delete():
        cur = tree.currentItem()
        if not cur:
            QMessageBox.information(main_window, "提示", "请先选中要删除的分类。")
            return
        cid = cur.data(0, Qt.ItemDataRole.UserRole)
        if not cid:
            QMessageBox.information(main_window, "提示", "请选中一个分类节点。")
            return
        name = (cur.text(0) or "").strip()
        level = cur.data(0, Qt.ItemDataRole.UserRole + 1)
        msg = "确定删除分类「%s」吗？" % name
        if level == 0:
            msg += "其下二级分类也会一并删除。"
        if QMessageBox.question(main_window, "确认删除", msg, QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
            return
        db = _db(main_window)
        if not getattr(db, "delete_custom_category", None):
            QMessageBox.warning(main_window, "提示", "当前数据库不支持删除分类。")
            return
        if db.delete_custom_category(cid):
            refresh_tree()
            QMessageBox.information(main_window, "提示", "已删除。")
        else:
            QMessageBox.warning(main_window, "提示", "删除失败。")

    btn_create_cat.clicked.connect(_on_create_category)
    btn_rename.clicked.connect(_on_rename)
    btn_delete.clicked.connect(_on_delete)

    main_window._refresh_ai_customer_tree = refresh_tree
    layout.addWidget(grp_cat)

    # ---------- 知识库设计 ----------
    grp_kb = QGroupBox("知识库设计")
    grp_kb.setStyleSheet("QGroupBox { font-weight: bold; }")
    kb_layout = QVBoxLayout(grp_kb)

    kb_layout.addWidget(QLabel("整体提示词（账号级，用于所有 AI 回复的整体约束与风格）："))
    overall_prompt = QPlainTextEdit()
    overall_prompt.setPlaceholderText("在此填写知识库总体提示词…")
    overall_prompt.setMinimumHeight(100)
    main_window.ai_customer_overall_prompt = overall_prompt
    kb_layout.addWidget(overall_prompt)
    row_global = QHBoxLayout()
    btn_load_global = QPushButton("加载")
    btn_save_global = QPushButton("保存")
    row_global.addWidget(btn_load_global)
    row_global.addWidget(btn_save_global)
    row_global.addStretch()
    kb_layout.addLayout(row_global)

    def load_global_prompt():
        user_id = _get_user_id(main_window)
        if user_id is None:
            QMessageBox.warning(main_window, "提示", "请先登录。")
            return
        db = _db(main_window)
        if not getattr(db, "ai_kb_get_global_prompt", None):
            return
        rec = db.ai_kb_get_global_prompt(user_id, "")
        if rec and rec.get("prompt_text"):
            overall_prompt.setPlainText(rec["prompt_text"])
        else:
            overall_prompt.clear()

    def save_global_prompt():
        user_id = _get_user_id(main_window)
        if user_id is None:
            QMessageBox.warning(main_window, "提示", "请先登录。")
            return
        db = _db(main_window)
        if not getattr(db, "ai_kb_set_global_prompt", None):
            QMessageBox.warning(main_window, "提示", "当前数据库不支持知识库。")
            return
        if db.ai_kb_set_global_prompt(user_id, overall_prompt.toPlainText().strip(), ""):
            QMessageBox.information(main_window, "提示", "已保存整体提示词。")
        else:
            QMessageBox.warning(main_window, "提示", "保存失败。")

    btn_load_global.clicked.connect(load_global_prompt)
    btn_save_global.clicked.connect(save_global_prompt)
    main_window._load_ai_kb_global_on_show = load_global_prompt

    kb_layout.addWidget(QLabel("自定义商品提示词（按商品 ID 绑定，接入对话后生效）："))
    item_id_edit = QLineEdit()
    item_id_edit.setPlaceholderText("商品 ID（可选，留空仅编辑下方内容后需在接入对话时指定 item_id 保存）")
    kb_layout.addWidget(item_id_edit)
    product_prompt = QPlainTextEdit()
    product_prompt.setPlaceholderText("在此填写该商品的专属提示词…")
    product_prompt.setMinimumHeight(80)
    main_window.ai_customer_product_prompt = product_prompt
    kb_layout.addWidget(product_prompt)
    row_item = QHBoxLayout()
    btn_load_item = QPushButton("加载")
    btn_save_item = QPushButton("保存")
    row_item.addWidget(btn_load_item)
    row_item.addWidget(btn_save_item)
    row_item.addStretch()
    kb_layout.addLayout(row_item)

    def load_item_prompt():
        user_id = _get_user_id(main_window)
        item_id = (item_id_edit.text() or "").strip()
        if not item_id:
            QMessageBox.information(main_window, "提示", "请先输入商品 ID 再加载。")
            return
        if user_id is None:
            QMessageBox.warning(main_window, "提示", "请先登录。")
            return
        db = _db(main_window)
        if not getattr(db, "ai_kb_get_item_prompt", None):
            return
        cookie_id = _get_cookie_id(main_window)
        rec = db.ai_kb_get_item_prompt(user_id, cookie_id, item_id)
        if rec and rec.get("prompt_text"):
            product_prompt.setPlainText(rec["prompt_text"])
        else:
            product_prompt.clear()

    def save_item_prompt():
        user_id = _get_user_id(main_window)
        item_id = (item_id_edit.text() or "").strip()
        if not item_id:
            QMessageBox.information(main_window, "提示", "请先输入商品 ID 再保存。")
            return
        if user_id is None:
            QMessageBox.warning(main_window, "提示", "请先登录。")
            return
        db = _db(main_window)
        if not getattr(db, "ai_kb_set_item_prompt", None):
            QMessageBox.warning(main_window, "提示", "当前数据库不支持知识库。")
            return
        cookie_id = _get_cookie_id(main_window)
        if db.ai_kb_set_item_prompt(user_id, cookie_id, item_id, product_prompt.toPlainText().strip()):
            QMessageBox.information(main_window, "提示", "已保存该商品提示词。")
        else:
            QMessageBox.warning(main_window, "提示", "保存失败。")

    btn_load_item.clicked.connect(load_item_prompt)
    btn_save_item.clicked.connect(save_item_prompt)

    layout.addWidget(grp_kb)
    layout.addStretch()

    scroll.setWidget(content)
    return scroll
