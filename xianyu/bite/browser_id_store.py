# -*- coding: utf-8 -*-
"""持久化已创建的比特浏览器窗口 ID，供下次运行复用"""
import os

_STORE_PATH = os.path.join(os.path.dirname(__file__), ".browser_id")


def load() -> str:
    """读取缓存的窗口 ID，不存在或无效返回空字符串"""
    try:
        if os.path.isfile(_STORE_PATH):
            with open(_STORE_PATH, "r", encoding="utf-8") as f:
                bid = (f.read() or "").strip()
                if bid:
                    return bid
    except Exception:
        pass
    return ""


def save(browser_id: str) -> None:
    """保存窗口 ID"""
    try:
        with open(_STORE_PATH, "w", encoding="utf-8") as f:
            f.write((browser_id or "").strip())
    except Exception:
        pass


def clear() -> None:
    """清除缓存"""
    try:
        if os.path.isfile(_STORE_PATH):
            os.remove(_STORE_PATH)
    except Exception:
        pass
