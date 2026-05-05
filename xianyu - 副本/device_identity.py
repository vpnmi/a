#!/usr/bin/env python3
"""
本机设备标识：自动读取计算机名、用户名，供远程区分「软件在哪台电脑登录」。
无需用户绑定或设置，启动时自动获取。
"""

import os
import socket


def get_device_display_name():
    """
    返回当前电脑的可读标识，如 "DESKTOP-ABC (张三)"。
    用于远程展示「哪台电脑 / 谁在这台电脑」。
    """
    try:
        host = socket.gethostname() or os.environ.get("COMPUTERNAME", "")
    except Exception:
        host = os.environ.get("COMPUTERNAME", "")
    try:
        user = os.environ.get("USERNAME", "") or os.environ.get("USER", "")
    except Exception:
        user = ""
    host = (host or "").strip()
    user = (user or "").strip()
    if host and user:
        return f"{host} ({user})"
    return host or user or "未知设备"
