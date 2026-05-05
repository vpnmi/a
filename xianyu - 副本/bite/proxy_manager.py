# -*- coding: utf-8 -*-
"""
代理管理：读取代理文件、获取下一个代理、消耗代理
"""
import os
import re
from typing import List, Optional


def read_proxies(file_path: str = None) -> List[dict]:
    """
    读取代理文件
    
    支持格式：
    - socks5://username:password@host:port
    - socks5h://username:password@host:port
    - http://username:password@host:port
    
    Returns:
        [{'type':'http'|'socks5','host','port','username','password'}, ...]
    """
    from .config import PROXIES_FILE
    path = file_path or PROXIES_FILE
    proxies = []
    
    if not os.path.exists(path):
        return proxies
    
    try:
        with open(path, 'r', encoding='utf-8') as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith('#'):
                    continue
                
                m = re.match(r'^socks5h?://([^:]+):([^@]+)@([^:]+):(\d+)$', line)
                if m:
                    proxies.append({
                        'type': 'socks5',
                        'host': m.group(3),
                        'port': m.group(4),
                        'username': m.group(1),
                        'password': m.group(2)
                    })
                    continue
                
                m = re.match(r'^https?://([^:]+):([^@]+)@([^:]+):(\d+)$', line)
                if m:
                    proxies.append({
                        'type': 'http',
                        'host': m.group(3),
                        'port': m.group(4),
                        'username': m.group(1),
                        'password': m.group(2)
                    })
    except Exception:
        pass
    return proxies


def get_next_proxy(file_path: str = None) -> Optional[dict]:
    """
    获取第一个可用代理（不删除文件）
    """
    proxies = read_proxies(file_path)
    return proxies[0] if proxies else None


def consume_proxy(file_path: str = None) -> Optional[dict]:
    """
    获取并消耗第一个代理（从文件中删除）
    Returns:
        被消耗的代理，无代理时返回 None
    """
    from .config import PROXIES_FILE
    path = file_path or PROXIES_FILE
    proxies = read_proxies(path)
    if not proxies:
        return None
    
    proxy = proxies[0]
    # 从文件中删除该行
    try:
        with open(path, 'r', encoding='utf-8') as f:
            lines = f.readlines()
        new_lines = []
        found = False
        for line in lines:
            stripped = line.strip()
            if not found and stripped and not stripped.startswith('#'):
                if 'socks5' in stripped or 'http' in stripped:
                    found = True
                    continue
            new_lines.append(line)
        with open(path, 'w', encoding='utf-8') as f:
            f.writelines(new_lines)
    except Exception:
        pass
    return proxy


def proxy_count(file_path: str = None) -> int:
    """返回代理文件中有效代理数量"""
    return len(read_proxies(file_path))
