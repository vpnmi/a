# -*- coding: utf-8 -*-
"""
比特浏览器采集配置
"""
import os

# 比特浏览器 API
BIT_API_URL = os.environ.get("BIT_API_URL", "http://127.0.0.1:54345")
BIT_API_TOKEN = os.environ.get("BIT_API_TOKEN", "50892c3021374a7ebb69437ea256ba5e")

# 代理文件路径：优先环境变量，其次 bite/proxies.txt，最后 auto_bitbrowser001/jishiben/proxies.txt
_script_dir = os.path.dirname(os.path.abspath(__file__))
_project_root = os.path.dirname(_script_dir)
_cursor_root = os.path.dirname(os.path.dirname(_project_root))
_default_proxies = os.path.join(_script_dir, "proxies.txt")
_legacy_proxies = os.path.join(_cursor_root, "auto_bitbrowser001", "jishiben", "proxies.txt")


def _resolve_proxies_file():
    if os.environ.get("BITE_PROXIES_FILE"):
        return os.environ.get("BITE_PROXIES_FILE")
    if os.path.exists(_default_proxies):
        return _default_proxies
    if os.path.exists(_legacy_proxies):
        return _legacy_proxies
    return _default_proxies


PROXIES_FILE = _resolve_proxies_file()

# 闲鱼采集窗口名称前缀
BROWSER_NAME_PREFIX = "闲鱼采集"
