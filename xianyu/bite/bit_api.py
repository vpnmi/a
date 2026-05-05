# -*- coding: utf-8 -*-
"""
比特浏览器 API 封装
用于闲鱼采集：创建/更新窗口、换 IP、换指纹、打开/关闭
"""
import requests
import json


def _get_headers(api_token: str = None):
    from .config import BIT_API_TOKEN
    token = api_token or BIT_API_TOKEN
    return {
        'Content-Type': 'application/json',
        'X-API-KEY': token
    }


def _get_url():
    from .config import BIT_API_URL
    return BIT_API_URL


def create_browser(name: str, remark: str = "", proxy: dict = None, fingerprint: dict = None, group_id: str = None,
                   abort_image: bool = False, abort_media: bool = False,
                   disable_gpu: bool = False, mute_audio: bool = False,
                   workbench_disable: bool = False, sync_tabs: bool = True,
                   random_fingerprint: bool = True, clear_cache_files_before_launch: bool = True) -> str:
    """
    创建浏览器窗口
    
    Args:
        name: 窗口名称
        remark: 备注
        proxy: 代理字典 {'type','host','port','username','password'}
        fingerprint: 指纹字典，不传则用默认（coreVersion）
        group_id: 分组 ID
        abort_image: 禁止加载图片（减少流量与内存）
        abort_media: 禁止视频自动播放
        disable_gpu: 关闭 GPU 硬件加速（省显存）
        mute_audio: 浏览器静音
        workbench_disable: 不加载工作台页面（加快启动）
        sync_tabs: 是否同步 tabs，采集场景可设为 False 减少 I/O
        random_fingerprint: 使用 BitBrowser 内建「启动时随机指纹」，每次启动自动随机
        clear_cache_files_before_launch: 启动前删除缓存文件（与 BitBrowser 界面选项一致）
    
    Returns:
        窗口 ID，失败返回 None
    """
    url = _get_url()
    headers = _get_headers()
    
    json_data = {
        'name': name,
        'remark': remark,
        'proxyMethod': 2,
        'proxyType': proxy.get('type', 'noproxy') if proxy else 'noproxy',
        'host': proxy.get('host', '') if proxy else '',
        'port': proxy.get('port', '') if proxy else '',
        'proxyUserName': proxy.get('username', '') if proxy else '',
        'proxyPassword': proxy.get('password', '') if proxy else '',
    }
    if group_id:
        json_data['groupId'] = group_id
    if abort_image:
        json_data['abortImage'] = True
    if abort_media:
        json_data['abortMedia'] = True
    if disable_gpu:
        json_data['disableGpu'] = True
    if mute_audio:
        json_data['muteAudio'] = True
    if workbench_disable:
        json_data['workbench'] = 'disable'
    if not sync_tabs:
        json_data['syncTabs'] = False
    if random_fingerprint:
        json_data['randomFingerprint'] = True
    if clear_cache_files_before_launch:
        json_data['clearCacheFilesBeforeLaunch'] = True
    
    json_data['browserFingerPrint'] = fingerprint or {'coreVersion': '124'}
    
    try:
        r = requests.post(f"{url}/browser/update", json=json_data, headers=headers, timeout=10)
        res = r.json()
        if res.get('code') == 0 or res.get('success') == True:
            return res.get('data', {}).get('id')
    except Exception:
        pass
    return None


def update_browser(browser_ids: list, proxy: dict = None, fingerprint: dict = None,
                   name: str = None, remark: str = None,
                   random_fingerprint: bool = None, clear_cache_files_before_launch: bool = None) -> bool:
    """
    更新浏览器窗口（用于换 IP、换指纹）
    
    Args:
        browser_ids: 窗口 ID 列表
        proxy: 新代理
        fingerprint: 新指纹（仅传要改的字段）
        name: 新名称
        remark: 新备注
        random_fingerprint: 是否启用「启动时随机指纹」（None 表示不修改）
        clear_cache_files_before_launch: 是否启动前删除缓存（None 表示不修改）
    
    Returns:
        是否成功
    """
    url = _get_url()
    headers = _get_headers()
    
    json_data = {'ids': browser_ids}
    if proxy:
        json_data['proxyMethod'] = 2
        json_data['proxyType'] = proxy.get('type', 'noproxy')
        json_data['host'] = proxy.get('host', '')
        json_data['port'] = proxy.get('port', '')
        json_data['proxyUserName'] = proxy.get('username', '')
        json_data['proxyPassword'] = proxy.get('password', '')
    if fingerprint:
        json_data['browserFingerPrint'] = fingerprint
    if name is not None:
        json_data['name'] = name
    if remark is not None:
        json_data['remark'] = remark
    if random_fingerprint is not None:
        json_data['randomFingerprint'] = bool(random_fingerprint)
    if clear_cache_files_before_launch is not None:
        json_data['clearCacheFilesBeforeLaunch'] = bool(clear_cache_files_before_launch)
    
    try:
        r = requests.post(f"{url}/browser/update/partial", json=json_data, headers=headers, timeout=10)
        res = r.json()
        return res.get('code') == 0 or res.get('success') == True
    except Exception:
        return False


def get_browser_detail(browser_id: str) -> dict:
    """获取窗口详情"""
    url = _get_url()
    headers = _get_headers()
    try:
        r = requests.post(f"{url}/browser/detail", json={"id": browser_id}, headers=headers, timeout=10)
        res = r.json()
        if res.get('code') == 0 or res.get('success') == True:
            return res.get('data') or {}
    except Exception:
        pass
    return None


def get_browser_list(page: int = 0, page_size: int = 100, group_id: str = None) -> list:
    """获取窗口列表"""
    url = _get_url()
    headers = _get_headers()
    json_data = {"page": page, "pageSize": page_size}
    if group_id:
        json_data["groupId"] = group_id
    try:
        r = requests.post(f"{url}/browser/list", json=json_data, headers=headers, timeout=10)
        res = r.json()
        if res.get('code') == 0 or res.get('success') == True:
            data = res.get('data', {})
            return data.get('list', []) if isinstance(data, dict) else (data if isinstance(data, list) else [])
    except Exception:
        pass
    return []


def open_browser(browser_id: str, clear_urls: bool = True, timeout: int = 90, headless: bool = False,
                 off_screen: bool = False) -> dict:
    """
    打开浏览器窗口（使用代理时较慢，超时默认 90 秒）
    
    Args:
        browser_id: 窗口 ID
        clear_urls: 是否忽略默认 URL
        timeout: 超时秒数
        headless: 无头模式（BitBrowser API args: ["--headless"]）。注意：闲鱼会检测无头浏览器，可能导致采集失败
        off_screen: 负坐标隐藏（args: ["--window-position=-2000,-2000"]），窗口移到屏幕外，保持有头模式不触发闲鱼检测
    
    Returns:
        {'success': bool, 'data': {..., 'ws': 'ws://...'}}
    """
    url = _get_url()
    headers = _get_headers()
    json_data = {"id": browser_id}
    if clear_urls:
        json_data['ignoreDefaultUrls'] = True
    if off_screen:
        json_data['args'] = ['--window-position=-2000,-2000']
    elif headless:
        json_data['args'] = ['--headless']
    try:
        r = requests.post(f"{url}/browser/open", json=json_data, headers=headers, timeout=timeout)
        res = r.json()
        ok = res.get('code') == 0 or res.get('success') == True
        return {"success": ok, "data": res.get('data', {}), "raw": res}
    except Exception as e:
        return {"success": False, "data": {}, "raw": {"error": str(e)}}


def close_browser(browser_id: str) -> bool:
    """关闭浏览器窗口"""
    url = _get_url()
    headers = _get_headers()
    try:
        r = requests.post(f"{url}/browser/close", json={"id": browser_id}, headers=headers, timeout=10)
        res = r.json()
        return res.get('code') == 0 or res.get('success') == True
    except Exception:
        return False


def delete_browser(browser_ids: list) -> bool:
    """删除浏览器窗口"""
    if isinstance(browser_ids, str):
        browser_ids = [browser_ids]
    url = _get_url()
    headers = _get_headers()
    try:
        r = requests.post(f"{url}/browser/delete", json={"ids": browser_ids}, headers=headers, timeout=10)
        res = r.json()
        return res.get('code') == 0 or res.get('success') == True
    except Exception:
        return False
