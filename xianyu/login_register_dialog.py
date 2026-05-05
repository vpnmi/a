#!/usr/bin/env python3
"""
本地注册 / 登录对话框：未登录时启动程序先弹出此框，支持注册与登录，成功后写入当前用户并关闭。
"""

from PyQt6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton,
    QTabWidget, QWidget, QMessageBox, QFormLayout,
)
from PyQt6.QtGui import QFont

from auth_local import set_current_user, get_current_user


def _get_db():
    from db import db_manager
    return db_manager


class LoginRegisterDialog(QDialog):
    """登录 / 注册对话框，成功后 accept() 并写入当前用户。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("闲鱼助手 - 用户登录")
        self.setMinimumSize(380, 320)
        layout = QVBoxLayout(self)

        self.tabs = QTabWidget()
        self.tabs.addTab(self._build_login_tab(), "登录")
        self.tabs.addTab(self._build_register_tab(), "注册")
        layout.addWidget(self.tabs)

        tip = QLabel("本地账号，仅用于本机；后续可切换为服务器鉴权。")
        tip.setStyleSheet("color: #666; font-size: 11px;")
        layout.addWidget(tip)

    def _build_login_tab(self):
        w = QWidget()
        form = QFormLayout(w)
        self.login_username = QLineEdit()
        self.login_username.setPlaceholderText("请输入用户名")
        self.login_username.setMinimumWidth(220)
        form.addRow("用户名:", self.login_username)
        self.login_password = QLineEdit()
        self.login_password.setPlaceholderText("请输入密码")
        self.login_password.setEchoMode(QLineEdit.EchoMode.Password)
        form.addRow("密码:", self.login_password)
        btn = QPushButton("登录")
        btn.setStyleSheet("QPushButton { background: #5ac8fa; color: #fff; padding: 8px 24px; border: none; }")
        btn.clicked.connect(self._on_login)
        form.addRow("", btn)
        return w

    def _build_register_tab(self):
        w = QWidget()
        form = QFormLayout(w)
        self.reg_username = QLineEdit()
        self.reg_username.setPlaceholderText("用户名，唯一")
        self.reg_username.setMinimumWidth(220)
        form.addRow("用户名:", self.reg_username)
        self.reg_email = QLineEdit()
        self.reg_email.setPlaceholderText("邮箱，唯一")
        form.addRow("邮箱:", self.reg_email)
        self.reg_real_name = QLineEdit()
        self.reg_real_name.setPlaceholderText("姓名，必填")
        form.addRow("姓名:", self.reg_real_name)
        self.reg_phone = QLineEdit()
        self.reg_phone.setPlaceholderText("手机号，必填")
        form.addRow("手机号:", self.reg_phone)
        self.reg_password = QLineEdit()
        self.reg_password.setPlaceholderText("密码")
        self.reg_password.setEchoMode(QLineEdit.EchoMode.Password)
        form.addRow("密码:", self.reg_password)
        self.reg_confirm = QLineEdit()
        self.reg_confirm.setPlaceholderText("再次输入密码")
        self.reg_confirm.setEchoMode(QLineEdit.EchoMode.Password)
        form.addRow("确认密码:", self.reg_confirm)
        btn = QPushButton("注册")
        btn.setStyleSheet("QPushButton { background: #34c759; color: #fff; padding: 8px 24px; border: none; }")
        btn.clicked.connect(self._on_register)
        form.addRow("", btn)
        return w

    def _user_val(self, d, key, default=None):
        """从用户字典按 key 取值，忽略大小写。"""
        if not d:
            return default
        for k, v in d.items():
            if (k or "").lower() == key.lower():
                return v
        return default

    def _on_login(self):
        username = (self.login_username.text() or "").strip()
        password = self.login_password.text() or ""
        if not username:
            QMessageBox.warning(self, "提示", "请输入用户名")
            return
        if not password:
            QMessageBox.warning(self, "提示", "请输入密码")
            return
        try:
            db = _get_db()
            user = db.get_user_by_username(username)
            if user is None:
                QMessageBox.warning(self, "登录失败", "用户名或密码错误")
                return
            if not db.verify_user_password(username, password):
                QMessageBox.warning(self, "登录失败", "用户名或密码错误")
                return
            set_current_user(
                self._user_val(user, "id"),
                self._user_val(user, "username") or username,
                role=self._user_val(user, "role"),
                parent_user_id=self._user_val(user, "parent_user_id"),
            )
            self.accept()
        except Exception as e:
            QMessageBox.critical(self, "错误", "登录异常: %s" % str(e))

    def _on_register(self):
        username = (self.reg_username.text() or "").strip()
        email = (self.reg_email.text() or "").strip()
        real_name = (self.reg_real_name.text() or "").strip()
        phone = (self.reg_phone.text() or "").strip()
        password = self.reg_password.text() or ""
        confirm = self.reg_confirm.text() or ""
        if not username:
            QMessageBox.warning(self, "提示", "请输入用户名")
            return
        if not email:
            QMessageBox.warning(self, "提示", "请输入邮箱")
            return
        if not real_name:
            QMessageBox.warning(self, "提示", "请输入姓名")
            return
        if not phone:
            QMessageBox.warning(self, "提示", "请输入手机号")
            return
        if not password:
            QMessageBox.warning(self, "提示", "请输入密码")
            return
        if password != confirm:
            QMessageBox.warning(self, "提示", "两次密码不一致")
            return
        try:
            db = _get_db()
            if not db.create_user(username, email, password, real_name=real_name, phone=phone):
                QMessageBox.warning(self, "注册失败", "用户名或邮箱已存在，请更换")
                return
            user = db.get_user_by_username(username)
            if user:
                set_current_user(
                    user["id"], user["username"],
                    role=user.get("role"), parent_user_id=user.get("parent_user_id")
                )
                uid_display = "%03d" % user["id"]
                QMessageBox.information(self, "注册成功", "您的用户 ID：%s\n用户名：%s" % (uid_display, user["username"]))
            self.accept()
        except Exception as e:
            QMessageBox.critical(self, "错误", "注册异常: %s" % str(e))


def ensure_logged_in():
    """
    若本地无当前用户则弹出登录/注册框；用户取消则返回 False，成功则返回 True。
    调用方在返回 False 时可退出程序。
    """
    if get_current_user() is not None:
        return True
    dialog = LoginRegisterDialog()
    return dialog.exec() == QDialog.DialogCode.Accepted
