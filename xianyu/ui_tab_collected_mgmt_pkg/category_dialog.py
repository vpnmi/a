# 管理分类对话框：一级/二级分类的创建、删除、改名
from __future__ import annotations

from PyQt6.QtWidgets import (
    QDialog,
    QVBoxLayout,
    QHBoxLayout,
    QTreeWidget,
    QTreeWidgetItem,
    QPushButton,
    QInputDialog,
    QMessageBox,
    QLabel,
)
from PyQt6.QtCore import Qt

from . import common


def _load_tree(dialog, tree_widget: QTreeWidget, db):
    """从数据库加载分类树并填充 QTreeWidget。"""
    tree_widget.clear()
    rows = db.get_custom_category_tree() if getattr(db, "get_custom_category_tree", None) else []
    by_parent = {}
    for r in rows:
        pid = r.get("parent_id") or 0
        if pid not in by_parent:
            by_parent[pid] = []
        by_parent[pid].append(r)
    for r in sorted(by_parent.get(0, []), key=lambda x: (x.get("sort_order", 0), x.get("id", 0))):
        item = QTreeWidgetItem([r.get("name", "")])
        item.setData(0, Qt.ItemDataRole.UserRole, r.get("id"))
        item.setData(0, Qt.ItemDataRole.UserRole + 1, 0)  # 一级
        tree_widget.addTopLevelItem(item)
        for c in sorted(by_parent.get(r.get("id"), []), key=lambda x: (x.get("sort_order", 0), x.get("id", 0))):
            child = QTreeWidgetItem([c.get("name", "")])
            child.setData(0, Qt.ItemDataRole.UserRole, c.get("id"))
            child.setData(0, Qt.ItemDataRole.UserRole + 1, 1)  # 二级
            item.addChild(child)


def show_manage_category_dialog(main_window) -> None:
    """打开「管理分类」对话框：一级/二级分类的创建、删除、改名，创建完显示在列表中。"""
    db = common._db(main_window)
    if not getattr(db, "get_custom_category_tree", None):
        common._mgmt_log(main_window, "当前数据库不支持分类树。", "collected_mgmt")
        return
    dlg = QDialog(main_window)
    dlg.setWindowTitle("管理分类")
    dlg.setMinimumSize(420, 360)
    layout = QVBoxLayout(dlg)
    layout.addWidget(QLabel("一级分类与二级分类：创建、删除、改名后显示在下方列表。"))
    tree = QTreeWidget()
    tree.setHeaderLabels(["分类名称"])
    tree.setColumnCount(1)
    layout.addWidget(tree)
    btn_row = QHBoxLayout()
    btn_row.addStretch(1)
    btn_create1 = QPushButton("创建一级分类")
    btn_create2 = QPushButton("创建二级分类")
    btn_create2.setToolTip("请先选中上方列表中的一级分类，再点击此按钮创建其下的二级分类。")
    btn_rename = QPushButton("改名")
    btn_delete = QPushButton("删除")
    btn_row.addWidget(btn_create1)
    btn_row.addWidget(btn_create2)
    btn_row.addWidget(btn_rename)
    btn_row.addWidget(btn_delete)
    layout.addLayout(btn_row)

    def refresh():
        _load_tree(dlg, tree, db)

    def update_create2_enabled():
        """仅当选中一级分类时启用「创建二级分类」。"""
        cur = tree.currentItem()
        if not cur:
            btn_create2.setEnabled(False)
            return
        level = cur.data(0, Qt.ItemDataRole.UserRole + 1)
        btn_create2.setEnabled(level == 0)

    refresh()
    btn_create2.setEnabled(False)
    tree.currentItemChanged.connect(lambda *a: update_create2_enabled())

    def on_create1():
        name, ok = QInputDialog.getText(dlg, "创建一级分类", "输入一级分类名称：", text="")
        if not ok or not (name or "").strip():
            return
        nid = db.create_custom_category(0, (name or "").strip())
        if nid:
            refresh()
            update_create2_enabled()
            common._mgmt_log(main_window, "已创建一级分类：%s" % (name or "").strip(), "collected_mgmt")
        else:
            QMessageBox.warning(dlg, "提示", "创建失败。")

    def on_create2():
        cur = tree.currentItem()
        if not cur:
            QMessageBox.information(dlg, "提示", "请先选中一个一级分类，再点击「创建二级分类」。")
            return
        level = cur.data(0, Qt.ItemDataRole.UserRole + 1)
        if level != 0:
            QMessageBox.information(dlg, "提示", "请选中一级分类（顶层节点）再创建二级分类。")
            return
        parent_id = cur.data(0, Qt.ItemDataRole.UserRole) or 0
        name, ok = QInputDialog.getText(dlg, "创建二级分类", "输入二级分类名称：", text="")
        if not ok or not (name or "").strip():
            return
        nid = db.create_custom_category(parent_id, (name or "").strip())
        if nid:
            refresh()
            update_create2_enabled()
            common._mgmt_log(main_window, "已创建二级分类：%s" % (name or "").strip(), "collected_mgmt")
        else:
            QMessageBox.warning(dlg, "提示", "创建失败。")

    def on_rename():
        cur = tree.currentItem()
        if not cur:
            QMessageBox.information(dlg, "提示", "请先选中要改名的分类。")
            return
        cid = cur.data(0, Qt.ItemDataRole.UserRole)
        old_name = cur.text(0) if cur else ""
        name, ok = QInputDialog.getText(dlg, "改名", "新名称：", text=old_name)
        if not ok or not (name or "").strip():
            return
        if db.rename_custom_category(cid, (name or "").strip()):
            refresh()
            update_create2_enabled()
            common._mgmt_log(main_window, "已改名：%s" % (name or "").strip(), "collected_mgmt")
        else:
            QMessageBox.warning(dlg, "提示", "改名失败。")

    def on_delete():
        cur = tree.currentItem()
        if not cur:
            QMessageBox.information(dlg, "提示", "请先选中要删除的分类。")
            return
        cid = cur.data(0, Qt.ItemDataRole.UserRole)
        name = cur.text(0) if cur else ""
        if QMessageBox.question(dlg, "确认删除", "确定删除分类「%s」吗？其下二级分类也会一并删除。" % name, QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
            return
        if db.delete_custom_category(cid):
            refresh()
            update_create2_enabled()
            common._mgmt_log(main_window, "已删除分类：%s" % name, "collected_mgmt")
        else:
            QMessageBox.warning(dlg, "提示", "删除失败。")

    btn_create1.clicked.connect(on_create1)
    btn_create2.clicked.connect(on_create2)
    btn_rename.clicked.connect(on_rename)
    btn_delete.clicked.connect(on_delete)
    dlg.exec()
