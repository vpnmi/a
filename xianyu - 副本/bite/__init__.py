# -*- coding: utf-8 -*-
"""
bite - 比特浏览器配合闲鱼采集
"""
from .collector import collect, collect_with_bit, is_jibao
from .bit_api import (
    create_browser,
    update_browser,
    open_browser,
    close_browser,
    get_browser_detail,
    get_browser_list,
)
from .proxy_manager import read_proxies, get_next_proxy, proxy_count

__all__ = [
    "collect",
    "collect_with_bit",
    "is_jibao",
    "create_browser",
    "update_browser",
    "open_browser",
    "close_browser",
    "get_browser_detail",
    "get_browser_list",
    "read_proxies",
    "get_next_proxy",
    "proxy_count",
]
