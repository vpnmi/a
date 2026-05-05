#!/usr/bin/env python3
"""
IM 聊天标签页：内嵌浏览器、扫码登录、Cookie 收集、滑块、油猴脚本。
由主 UI 调用 build_im_tab(main_window) 得到 browser_group QGroupBox。
主窗口需提供 _log, _on_cookie_added, IM_URL；build 后会设置 _main_webview, _browser_profile, _im_tick_timer 等。
"""

import os
import sys
import shutil


def _writable_browser_data_dir():
    """打包 exe 时返回 exe 同目录 .browser_data（可写）；源码运行时返回 script_dir 下。"""
    if getattr(sys, "frozen", False):
        return os.path.join(os.path.dirname(sys.executable), ".browser_data")
    return os.path.join(script_dir, ".browser_data")


import json
import re
import random
import time
import base64
from collections import deque, OrderedDict
import threading

# IP9 解析 IP -> 城市，供顶栏「来自XX城市」展示；缓存避免重复请求（约 60 次/分钟限制）
_ip_to_city_cache = {}
_ip_to_city_lock = threading.Lock()
IP9_URL = "https://ip9.com.cn/get"
IP9_TIMEOUT = 3

from PyQt6.QtCore import Qt, QUrl, QTimer, QBuffer, QByteArray, QIODevice, QSize, QEvent, QObject
from PyQt6.QtWidgets import QGroupBox, QVBoxLayout, QHBoxLayout, QScrollArea, QSizePolicy, QMainWindow, QMenu, QMessageBox, QDialog, QPushButton, QLabel, QTabWidget, QWidget, QTabBar, QStackedWidget, QPlainTextEdit, QInputDialog

from browser_message_handler import _contains_video_url
from PyQt6.QtWebEngineWidgets import QWebEngineView
from PyQt6.QtWebEngineCore import QWebEngineProfile, QWebEnginePage, QWebEngineSettings, QWebEngineScript

script_dir = os.path.dirname(os.path.abspath(__file__))
USERSCRIPT_PATH = os.path.join(script_dir, "goofish-im-fullpage.user.js")


def _db_im(main_window):
    """当前用户对应的 DB（多用户数据隔离）；无 main_window 时回退到全局 db_manager。"""
    if main_window and getattr(main_window, "get_current_db", None):
        return main_window.get_current_db()
    from db import db_manager
    return db_manager
OBSERVER_SCRIPT_PATH = os.path.join(script_dir, "goofish-im-observer.user.js")
CAPTURE_SCRIPT_PATH = os.path.join(script_dir, "static", "browser_im_capture.js")

# 闲鱼系统固定文案，收到或队列中遇到时不做转聊/自动回复，直接忽略
XIANYU_SYSTEM_MSG_IGNORE = "宝贝已是同款低价，卖家已承诺正品，可放心购买"

# 保活消息上次时间（tab_index -> 时间戳），用于打日志「距上次 N 秒」、找推送间隔规律
_last_keepalive_time = {}
# 保活/发送日志节流：同一 tab 至少间隔此秒数才打一条，避免刷屏（0=不节流）
KEEPALIVE_LOG_INTERVAL = int(os.environ.get("XIANYU_KEEPALIVE_LOG_INTERVAL", "30") or "0")
_last_keepalive_log_time = {}

# 掉线判定阈值（秒）：超过该时长未收到保活视为疑似掉线
KEEPALIVE_TIMEOUT_SECONDS = 120


def get_im_online_by_tab_index(tab_index, timeout_seconds=None):
    """根据 tab 索引判断该 IM 是否在线（120 秒内有保活）。供设置页「是否在线」列使用。"""
    if tab_index is None:
        return False
    sec = timeout_seconds if timeout_seconds is not None else KEEPALIVE_TIMEOUT_SECONDS
    t = _last_keepalive_time.get(tab_index)
    if t is None:
        return False
    return (time.time() - t) <= sec

# 重复发消息的原因与内存去重说明：
# - 重复点：同一条对方消息会到我们这里两次：① 实时推送（recv 四元齐备）；② 浏览器 listUserMessages 拉历史/当前会话（process_and_reply）。
#   两路都会调 handler 并注入“发送”，若不拦截第二次就会发两遍。
# - 与内存的关系：用内存里的 _recv_dedup_set 存最近 200 条 (规范化cid, messageId)。第一次来→登记 key、继续处理；第二次来→发现 key 已在 set 里→跳过，不再调 handler，从而不重复发。
# - 若 cid 不统一（如 58435018425 vs 58435018425@goofish），同一条消息会变成两个 key，第二次不会被跳过，就会重复发。故用 _normalize_cid_for_dedup 统一格式。
_RECV_DEDUP_MAX = 200
_recv_dedup_deque = deque(maxlen=_RECV_DEDUP_MAX)
_recv_dedup_set = set()
_recv_dedup_lock = threading.Lock()

# 闲鱼推送/发送日志跨批次去重：同一 (typ, hash(归一化raw)) 在 TTL 秒内只处理一次，避免多 tab/多次轮询导致刷屏
_RAW_LOG_DEDUP_TTL_SEC = 30
_raw_log_dedup_deque = deque(maxlen=5000)
_raw_log_dedup_set = set()
_raw_log_dedup_lock = threading.Lock()

# recv 解析后日志（六项/收到/全文）跨 tab 去重：多 callback 并发时用锁保证只打一次
_recv_log_dedup_lock = threading.Lock()

# 上家反查结果内存缓存：切换回已看过的会话时直接用缓存，不重复查库
_relay_lookup_cache = OrderedDict()  # normalized my_item_id -> info dict
_relay_lookup_cache_max = 500
_relay_lookup_cache_lock = threading.Lock()

# IM 轮询每批处理条数上限，超出只处理前 N 条，减轻单次轮询卡顿
_IM_QUEUE_MAX_ITEMS_PER_POLL = 150
# 单轮轮询刷入主窗口日志上限，避免一次 _log 数百行卡 UI
_IM_UI_LOG_MAX_LINES_PER_FLUSH = 100


def _ip_to_city(ip: str) -> str:
    """用 IP9 接口解析 IP 归属地，返回「省份+城市」或仅城市，失败返回空；结果带缓存。"""
    ip = (ip or "").strip()
    if not ip:
        return ""
    with _ip_to_city_lock:
        if ip in _ip_to_city_cache:
            return _ip_to_city_cache[ip]
    try:
        import requests
        r = requests.get("%s?ip=%s" % (IP9_URL, ip), timeout=IP9_TIMEOUT)
        r.raise_for_status()
        data = r.json()
        if data.get("ret") != 200:
            return ""
        d = data.get("data") or {}
        prov = (d.get("prov") or "").strip()
        city = (d.get("city") or "").strip()
        if city and prov and city != prov:
            out = prov + city
        else:
            out = city or prov or ""
        with _ip_to_city_lock:
            _ip_to_city_cache[ip] = out
        return out
    except Exception:
        with _ip_to_city_lock:
            _ip_to_city_cache[ip] = ""
        return ""


def _normalize_cid_for_dedup(cid: str) -> str:
    """统一 cid 格式用于去重：纯数字则补 @goofish，避免 58435018425 与 58435018425@goofish 被当成两条。"""
    cid = (cid or "").strip()
    if not cid:
        return ""
    if "@goofish" in cid:
        return cid
    if cid.isdigit():
        return cid + "@goofish"
    return cid


def _summarize_370_display_for_log(text: str) -> str:
    """若正文为 370 会话唤起（含 | 370 | eyJ... Base64），返回简短摘要不刷原文；否则返回原 text。"""
    if not text or not isinstance(text, str):
        return text or ""
    if re.search(r"\|\s*370\s*\|\s*eyJ[A-Za-z0-9+/=]", text):
        return "[370 会话唤起/进店，已省略原文]"
    return text


def _normalize_raw_for_log_dedup(raw_str: str) -> str:
    """把 raw 里会变动的字段（如 mid、sid、timestamp）替换掉，使同一逻辑的推送/发送得到相同 key，便于跨 tab 去重。"""
    if not raw_str:
        return raw_str
    s = raw_str
    # 替换 "mid":"xxx" / "mid": "xxx" 为 "mid":""，避免同一请求不同 tab 的 mid 不同导致无法去重
    s = re.sub(r'"mid"\s*:\s*"[^"]*"', '"mid":""', s, flags=re.IGNORECASE)
    # 替换 "sid":"xxx" 为 "sid":""（推送回应里的 session id 可能不同）
    s = re.sub(r'"sid"\s*:\s*"[^"]*"', '"sid":""', s, flags=re.IGNORECASE)
    # body 内数字字段（不同 tab/次可能不同），统一为 0，避免 getByCids 等回应仅 timestamp 不同仍重复打
    s = re.sub(r'"timestamp"\s*:\s*\d+', '"timestamp":0', s)
    s = re.sub(r'"modifyTime"\s*:\s*\d+', '"modifyTime":0', s)
    s = re.sub(r'"createAt"\s*:\s*\d+', '"createAt":0', s)
    s = re.sub(r'"nextCursor"\s*:\s*\d+', '"nextCursor":0', s)
    s = re.sub(r'"joinTime"\s*:\s*\d+', '"joinTime":0', s)
    return s


def _raw_log_dedup_should_skip(typ: str, raw_str: str) -> bool:
    """若该 (typ, hash(归一化raw)) 在 TTL 秒内已处理过则返回 True（应跳过），否则登记并返回 False。用于 recv_raw/send_raw 日志跨批次去重。"""
    normalized = _normalize_raw_for_log_dedup(raw_str)
    key = (typ, hash(normalized))
    now = time.time()
    with _raw_log_dedup_lock:
        while _raw_log_dedup_deque and (now - _raw_log_dedup_deque[0][0]) > _RAW_LOG_DEDUP_TTL_SEC:
            _, old_key = _raw_log_dedup_deque.popleft()
            _raw_log_dedup_set.discard(old_key)
        if key in _raw_log_dedup_set:
            return True
        _raw_log_dedup_deque.append((now, key))
        _raw_log_dedup_set.add(key)
        return False


def _recv_dedup_should_skip(cid: str, message_id: str, source: str = "") -> bool:
    """若该 (cid, messageId) 已在近期处理过则返回 True（应跳过），否则登记并返回 False。
    与内存的关系：用内存里的 _recv_dedup_set 存最近 200 条 (规范化cid, messageId)；同一条消息第二次来时 key 已在 set 里就跳过，避免重复发。
    source 用于日志：填「recv四元」或「process_and_reply」便于看重复点。"""
    raw_cid = (cid or "").strip()
    cid = _normalize_cid_for_dedup(raw_cid)
    message_id = (message_id or "").strip()
    if not cid or not message_id:
        if source:
            _dedup_log("[去重] 来源=%s 原始cid=%s 规范化cid=%s messageId=%s → cid/mid 为空，不参与去重" % (source, raw_cid, cid, message_id))
        return False
    key = (cid, message_id)
    with _recv_dedup_lock:
        if key in _recv_dedup_set:
            if source:
                _dedup_log("[去重] 来源=%s 原始cid=%s 规范化cid=%s messageId=%s 去重key=(%s,%s) → 内存已存在，跳过（避免重复发）" % (source, raw_cid, cid, message_id, cid, message_id))
            return True
        if len(_recv_dedup_deque) >= _RECV_DEDUP_MAX:
            old = _recv_dedup_deque.popleft()
            _recv_dedup_set.discard(old)
        _recv_dedup_deque.append(key)
        _recv_dedup_set.add(key)
    if source:
        _dedup_log("[去重] 来源=%s 原始cid=%s 规范化cid=%s messageId=%s 去重key=(%s,%s) → 内存未存在，登记并处理" % (source, raw_cid, cid, message_id, cid, message_id))
    return False


# 己方发出落库去重：与转聊同模式，内存存 (user_id, customer_uid, my_shop_id, content)，5 秒内同 key 只落库一次
_OUTGOING_DEDUP_TTL = 5
_OUTGOING_DEDUP_MAX = 200
_outgoing_dedup_list = []  # [(key, timestamp), ...]
_outgoing_dedup_lock = threading.Lock()


def _outgoing_dedup_should_skip(user_id, customer_uid: str, my_shop_id: str, content: str) -> bool:
    """若该 (user_id, customer_uid, my_shop_id, content) 已在 TTL 内落库过则返回 True（跳过），否则登记并返回 False。"""
    content = (content or "").strip()[:500]
    customer_uid = (customer_uid or "").strip()
    my_shop_id = (my_shop_id or "").strip()
    if user_id is None or not content:
        return False
    key = (user_id, customer_uid, my_shop_id, content)
    now = time.time()
    with _outgoing_dedup_lock:
        _outgoing_dedup_list[:] = [(k, t) for k, t in _outgoing_dedup_list if now - t < _OUTGOING_DEDUP_TTL]
        for k, _ in _outgoing_dedup_list:
            if k == key:
                return True
        if len(_outgoing_dedup_list) >= _OUTGOING_DEDUP_MAX:
            _outgoing_dedup_list.pop(0)
        _outgoing_dedup_list.append((key, now))
    return False


# 轮询内 DB 查询短 TTL 缓存：同一轮询批次内相同参数只查一次库，减少主线程阻塞
_IM_CACHE_TTL = 5.0
_recent_customer_uid_cache = {}  # (user_id, my_shop_id) -> (value, expiry_ts)
_my_item_id_by_source_cache = {}  # (sender_id, item_id) -> (value, expiry_ts)
_im_cache_lock = threading.Lock()


def _get_recent_customer_uid_cached(db, user_id, my_shop_id: str):
    """带 5 秒 TTL 缓存的 get_recent_customer_uid_for_shop，同一轮询内重复查询不重复打 DB。"""
    if db is None or user_id is None or not getattr(db, "get_recent_customer_uid_for_shop", None):
        return None
    my_shop_id = (my_shop_id or "").strip()
    key = (user_id, my_shop_id)
    now = time.time()
    with _im_cache_lock:
        if key in _recent_customer_uid_cache:
            val, exp = _recent_customer_uid_cache[key]
            if now <= exp:
                return val
        uid = db.get_recent_customer_uid_for_shop(user_id, my_shop_id)
        _recent_customer_uid_cache[key] = (uid, now + _IM_CACHE_TTL)
        return uid


def _get_my_item_id_by_source_cached(db, sender_id: str, item_id: str):
    """带 5 秒 TTL 缓存的 get_my_item_id_by_source，同一轮询内重复查询不重复打 DB。"""
    if db is None or not getattr(db, "get_my_item_id_by_source", None):
        return ""
    sender_id = (sender_id or "").strip()
    item_id = (item_id or "").strip()
    if not sender_id or not item_id:
        return ""
    key = (sender_id, item_id)
    now = time.time()
    with _im_cache_lock:
        if key in _my_item_id_by_source_cache:
            val, exp = _my_item_id_by_source_cache[key]
            if now <= exp:
                return val or ""
        mid = db.get_my_item_id_by_source(sender_id, item_id) or ""
        _my_item_id_by_source_cache[key] = (mid, now + _IM_CACHE_TTL)
        return mid


def _extract_image_url_from_extra(extra: dict) -> str:
    """从 extra 中解析图片 URL。listUserMessages 等来源的图片在 extra["5"] 等键下，格式为：
    {"contentType":2,"image":{"pics":[{"url":"https://..."}]}}"""
    if not extra or not isinstance(extra, dict):
        return ""

    def _try_url(obj):
        if not obj or not isinstance(obj, dict):
            return ""
        u = (obj.get("picUrl") or obj.get("imageUrl") or "").strip()
        if u and u.startswith(("http://", "https://")):
            return u
        if obj.get("contentType") in (2, "2"):
            img = obj.get("image")
            if isinstance(img, dict):
                pics = img.get("pics") or img.get("pic") or []
                if isinstance(pics, list) and pics:
                    p0 = pics[0]
                    if isinstance(p0, dict):
                        u = (p0.get("url") or p0.get("picUrl") or "").strip()
                        if u and u.startswith(("http://", "https://")):
                            return u
        return ""

    for _k, v in extra.items():
        if v is None:
            continue
        if isinstance(v, dict):
            u = _try_url(v)
            if u:
                return u
        if isinstance(v, str) and v.strip().startswith("{"):
            try:
                parsed = json.loads(v)
                if isinstance(parsed, dict):
                    u = _try_url(parsed)
                    if u:
                        return u
            except Exception:
                pass
    return ""


def _extract_audio_url_from_extra(extra: dict) -> str:
    """从 extra 中解析语音 URL。格式：contentType 3，audio.url。"""
    if not extra or not isinstance(extra, dict):
        return ""

    def _try_audio(obj):
        if not obj or not isinstance(obj, dict):
            return ""
        if obj.get("contentType") in (3, "3"):
            aud = obj.get("audio")
            if isinstance(aud, dict):
                u = (aud.get("url") or aud.get("audioUrl") or "").strip()
                if u and u.startswith(("http://", "https://")):
                    return u
        return ""

    for _k, v in extra.items():
        if v is None:
            continue
        if isinstance(v, dict):
            u = _try_audio(v)
            if u:
                return u
        if isinstance(v, str) and v.strip().startswith("{"):
            try:
                parsed = json.loads(v)
                if isinstance(parsed, dict):
                    u = _try_audio(parsed)
                    if u:
                        return u
            except Exception:
                pass
    return ""


def _dedup_log(msg: str) -> None:
    """去重相关日志，便于在终端看到重复点与内存关系。"""
    try:
        from loguru import logger
        logger.info("[闲鱼-去重] %s" % msg)
    except Exception:
        pass


# 上家回复：只登记已处理 (sender_id, item_id, message_id/正文)，供四元路径避免同一条重复注入；上家回复本身不做去重判断，直接落库后转聊
_SUPPLIER_REPLY_DEDUP_TTL = 90
_supplier_reply_dedup_list = []  # [(key, timestamp), ...]，key = (sender_id, item_id, message_id or text_snippet)
_supplier_reply_dedup_lock = threading.Lock()
_SUPPLIER_REPLY_DEDUP_MAX = 500


def _supplier_reply_mark_handled(sender_id: str, item_id: str, text: str, message_id: str = None) -> None:
    """仅登记：本条上家回复已进入落库+转聊流程，供四元路径 _supplier_reply_already_forwarded 检查，避免同一条再被四元注入。不做跳过判断。"""
    sender_id = (sender_id or "").strip()
    item_id = (item_id or "").strip()
    if not sender_id or not item_id:
        return
    text_snippet = ((text or "").strip())[:80]
    msg_id = (message_id or "").strip()
    valid_mid = msg_id and len(msg_id) == 32 and all(c in "0123456789abcdefABCDEF" for c in msg_id)
    key = (sender_id, item_id, msg_id) if valid_mid else (sender_id, item_id, text_snippet)
    now = time.time()
    with _supplier_reply_dedup_lock:
        _supplier_reply_dedup_list[:] = [(k, t) for k, t in _supplier_reply_dedup_list if now - t < _SUPPLIER_REPLY_DEDUP_TTL]
        if len(_supplier_reply_dedup_list) >= _SUPPLIER_REPLY_DEDUP_MAX:
            _supplier_reply_dedup_list.pop(0)
        _supplier_reply_dedup_list.append((key, now))


def _supplier_reply_already_forwarded(sender_id: str, item_id: str, text: str, message_id: str = None) -> bool:
    """只读检查：该条上家回复是否已登记为已处理（上家回复路径已落库+转聊），用于四元路径避免重复注入。不修改列表。"""
    sender_id = (sender_id or "").strip()
    item_id = (item_id or "").strip()
    if not sender_id or not item_id:
        return False
    msg_id = (message_id or "").strip()
    key_by_mid = (sender_id, item_id, msg_id) if (msg_id and len(msg_id) == 32 and all(c in "0123456789abcdefABCDEF" for c in msg_id)) else None
    key_by_text = (sender_id, item_id, ((text or "").strip())[:80])
    now = time.time()
    with _supplier_reply_dedup_lock:
        for k, t in _supplier_reply_dedup_list:
            if now - t >= _SUPPLIER_REPLY_DEDUP_TTL:
                continue
            if k == key_by_mid or k == key_by_text:
                return True
    return False


def _is_likely_user_text_message(extra):
    """仅当像「用户自己发的普通文本」时返回 True；系统卡片/任务推送返回 False。
    依据：用户消息 extJson 无 contentType 或 contentType=1/101，无 MsgCard；bizTag.sourceId 非 IM: 开头。
    """
    if not extra or not isinstance(extra, dict):
        return True
    try:
        ej = extra.get("extJson")
        if isinstance(ej, str) and ej:
            ej = json.loads(ej)
        if isinstance(ej, dict) and ej:
            ct = ej.get("contentType")
            if ct is not None:
                ct = int(ct) if isinstance(ct, (int, float)) else (int(ct) if str(ct).isdigit() else None)
                if ct is not None and ct not in (1, 101):
                    return False  # 26=卡片等，非用户文本
            if (ej.get("msgArg1") or "").strip() == "MsgCard":
                return False
        bt = extra.get("bizTag")
        if isinstance(bt, str) and bt:
            bt = json.loads(bt)
        if isinstance(bt, dict) and bt:
            sid = (bt.get("sourceId") or "").strip()
            if sid and sid.startswith("IM:"):
                return False  # 系统任务（如投缘优惠）
    except Exception:
        pass
    return True


# ---------- 超级鹰滑块 JS ----------
def _js_detect_slider():
    return r"""
    (function(){
        var href = (location.href || '').toLowerCase();
        if (href.indexOf('punish') !== -1 || href.indexOf('_____tmd_____') !== -1 || href.indexOf('/verify/') !== -1) return true;
        var iframes = document.querySelectorAll('iframe');
        for (var i = 0; i < iframes.length; i++) {
            var src = (iframes[i].src || '').toLowerCase();
            if (src.indexOf('punish') !== -1 || src.indexOf('_____tmd_____') !== -1) return true;
        }
        function getPageText(doc) {
            if (!doc || !doc.body) return '';
            return (doc.body.innerText || doc.body.textContent || '').trim();
        }
        var t = getPageText(document);
        for (var i = 0; i < iframes.length; i++) {
            try {
                var doc = iframes[i].contentDocument;
                if (doc) t += '\n' + getPageText(doc);
            } catch (e) {}
        }
        var hasText = t.indexOf('请拖动下方滑块') !== -1 || t.indexOf('拖动到最右边') !== -1 || (t.indexOf('完成验证') !== -1 && t.indexOf('滑块') !== -1);
        if (!hasText) return false;
        var doc = document;
        var modal = doc.querySelector('#nocaptcha') || doc.querySelector('.nc-container') || doc.querySelector('[class*="btn_slide"]') || doc.querySelector('[class*="modal"]') || doc.querySelector('[class*="captcha"]') || doc.querySelector('[class*="verify"]') || doc.querySelector('[class*="slide"]');
        if (modal) return true;
        for (var j = 0; j < iframes.length; j++) {
            try {
                var d = iframes[j].contentDocument;
                if (d && (d.querySelector('#nocaptcha') || d.querySelector('.nc-container') || d.querySelector('[class*="btn_slide"]') || d.querySelector('[class*="captcha"]') || d.querySelector('.nc_1_n1z'))) return true;
            } catch (e) {}
        }
        return true;
    })();
    """

def _js_get_slider_location():
    return r"""
    (function(){
        function findInDoc(doc) {
            if (!doc) return null;
            var sel = ['#nc_1_n1z', '[id^="nc_"][id$="_n1z"]', 'span[aria-label="滑块"]', '.nc_iconfont.btn_slide', '[class*="btn_slide"]'];
            for (var i = 0; i < sel.length; i++) {
                var el = doc.querySelector(sel[i]);
                if (el && el.getBoundingClientRect && (el.getBoundingClientRect().width > 0 || el.getBoundingClientRect().height > 0)) return el;
            }
            return null;
        }
        if (findInDoc(document)) return JSON.stringify({ inMain: true });
        var iframes = document.querySelectorAll('iframe');
        for (var i = 0; i < iframes.length; i++) {
            var src = (iframes[i].src || '').trim();
            if (src.indexOf('punish') !== -1 || src.indexOf('_____tmd_____') !== -1) return JSON.stringify({ inMain: false, iframeSrc: src });
        }
        return JSON.stringify({ inMain: false, iframeSrc: null });
    })();
    """

def _js_do_slider_drag(distance_px):
    dist = max(10, min(400, int(distance_px)))
    steps = 28
    return r"""
    (function(distance, steps){
        function findInDoc(doc) {
            if (!doc) return null;
            var sel = ['#nc_1_n1z', '[id^="nc_"][id$="_n1z"]', 'span[aria-label="滑块"]', '.nc_iconfont.btn_slide', 'span.btn_slide', '[class*="btn_slide"]', '.nc-container .nc_1_n1z', '.nc_wrapper span[role="button"]', '.nc_scale .nc_iconfont', '[class*="slide-bar"]', '.nc-lang-cnt [class*="btn"]', '[class*="captcha"] [class*="slide"]', '[class*="slider"] [class*="thumb"]', '[class*="verify"] button', '.nc_scale span', '[class*="nc_"] span[class*="iconfont"]', '[class*="slide"]', 'span[class*="btn_slide"]', 'div[class*="slide"] span', 'a[class*="slide"]'];
            for (var i = 0; i < sel.length; i++) {
                var el = doc.querySelector(sel[i]);
                if (el && el.getBoundingClientRect) {
                    var r = el.getBoundingClientRect();
                    if (r.width > 0 || r.height > 0) return el;
                }
            }
            if (doc.getElementById && doc.getElementById('nc_1_n1z')) return doc.getElementById('nc_1_n1z');
            return null;
        }
        var el = findInDoc(document);
        if (!el) {
            var iframes = document.querySelectorAll('iframe');
            for (var f = 0; f < iframes.length; f++) {
                try {
                    var doc = iframes[f].contentDocument;
                    el = findInDoc(doc);
                    if (el) break;
                } catch (e) {}
            }
        }
        if (!el) return false;
        var rect = el.getBoundingClientRect();
        var x0 = rect.left + rect.width / 2;
        var y0 = rect.top + rect.height / 2;
        var opts = { bubbles: true, cancelable: true, view: el.ownerDocument.defaultView || window };
        function easeOutQuad(t) { return 1 - (1 - t) * (1 - t); }
        el.dispatchEvent(new MouseEvent('mousedown', { clientX: x0, clientY: y0, buttons: 1, ...opts }));
        for (var k = 1; k <= steps; k++) {
            var t = k / steps;
            var progress = easeOutQuad(t);
            var x = x0 + distance * progress + (Math.random() - 0.5) * 0.8;
            var y = y0 + (Math.random() - 0.5) * 2;
            el.dispatchEvent(new MouseEvent('mousemove', { clientX: x, clientY: y, buttons: 1, ...opts }));
        }
        var xEnd = x0 + distance + (Math.random() - 0.5) * 1.5;
        var yEnd = y0 + (Math.random() - 0.5) * 2;
        el.dispatchEvent(new MouseEvent('mouseup', { clientX: xEnd, clientY: yEnd, buttons: 0, ...opts }));
        return true;
    })(%d, %d);
    """ % (dist, steps)


def _load_userscript():
    if not os.path.isfile(USERSCRIPT_PATH):
        return ""
    with open(USERSCRIPT_PATH, "r", encoding="utf-8") as f:
        content = f.read()
    lines = content.split("\n")
    out = []
    skip = False
    for line in lines:
        if "==UserScript==" in line:
            skip = True
            continue
        if skip and "==/UserScript==" in line:
            skip = False
            continue
        if not skip:
            out.append(line)
    return "\n".join(out).strip()


def _inject_userscript_into_page(page):
    body = _load_userscript()
    if not body:
        return
    try:
        escaped = json.dumps(body)
        js = "var s=document.createElement('script');s.textContent=" + escaped + ";document.documentElement.appendChild(s);"
        page.runJavaScript(js, lambda _: None)
    except Exception as e:
        print("[闲鱼助手] 注入 IM 油猴脚本失败:", e)


def _load_observer_script():
    """加载仅观察收/发消息的脚本（无 AI），用于 DocumentCreation 注入。"""
    if not os.path.isfile(OBSERVER_SCRIPT_PATH):
        return ""
    try:
        with open(OBSERVER_SCRIPT_PATH, "r", encoding="utf-8") as f:
            return f.read().strip()
    except Exception:
        return ""


def _inject_observer_script_into_profile(profile):
    """在 DocumentCreation 阶段注入观察脚本，以便在页面创建 WebSocket 前挂上钩子。"""
    body = _load_observer_script()
    if not body:
        return
    try:
        script = QWebEngineScript()
        script.setName("goofish_im_observer")
        script.setSourceCode(body)
        script.setInjectionPoint(QWebEngineScript.InjectionPoint.DocumentCreation)
        script.setWorldId(QWebEngineScript.ScriptWorldId.MainWorld)
        script.setRunsOnSubFrames(True)  # IM 可能在 iframe 内，子帧也需拦截 WS 才能拿到列表推送等
        profile.scripts().insert(script)
    except Exception as e:
        print("[闲鱼助手] 注入 IM 观察脚本失败:", e)


def _load_capture_script():
    """加载转聊/自动回复脚本：收消息推队列，Python 处理后将结果注入页面，JS 轮询执行发送。"""
    if not os.path.isfile(CAPTURE_SCRIPT_PATH):
        return ""
    try:
        with open(CAPTURE_SCRIPT_PATH, "r", encoding="utf-8") as f:
            return f.read().strip()
    except Exception:
        return ""


def _inject_capture_script_into_profile(profile):
    """在 DocumentCreation 阶段注入 capture 脚本：收消息 -> 推 __xianyu_log_queue -> Python 处理 -> 注入 __xianyu_pending_result -> JS 执行发送（转聊+自动回复）。"""
    body = _load_capture_script()
    if not body:
        try:
            from loguru import logger
            logger.warning(
                "[闲鱼-转聊] 未加载到 browser_im_capture.js（路径=%s），转聊/自动回复的前端执行脚本未注入，"
                "注入页面的 __xianyu_pending_result 将无人轮询执行，转聊会卡在「已注入页面」之后"
                % (CAPTURE_SCRIPT_PATH,)
            )
        except Exception:
            pass
        return
    try:
        script = QWebEngineScript()
        script.setName("goofish_im_capture")
        script.setSourceCode(body)
        script.setInjectionPoint(QWebEngineScript.InjectionPoint.DocumentCreation)
        script.setWorldId(QWebEngineScript.ScriptWorldId.MainWorld)
        script.setRunsOnSubFrames(False)
        profile.scripts().insert(script)
    except Exception as e:
        print("[闲鱼助手] 注入 IM capture 脚本失败:", e)


def _inject_generate_do_capture_script_into_profile(profile):
    """在 DocumentCreation 阶段注入脚本：钩住 fetch/XHR，当 generate.do 的响应返回时写入 window.top.__xianyuGenerateDoBody（同源）或通过 postMessage 传到顶层（iframe 跨源）。主帧与子帧均注入。"""
    body = r"""
(function() {
  var target = 'generate.do';
  function setBody(t) {
    try {
      if (window.top) window.top.__xianyuGenerateDoBody = t;
    } catch(e) {
      try { window.parent.postMessage({ type: 'xianyuGenerateDo', body: t }, '*'); } catch(e2) {}
    }
  }
  if (window === window.top) {
    window.addEventListener('message', function(ev) {
      if (ev.data && ev.data.type === 'xianyuGenerateDo' && typeof ev.data.body === 'string')
        window.__xianyuGenerateDoBody = ev.data.body;
    });
  }
  var origFetch = window.fetch;
  if (origFetch) {
    window.fetch = function(url) {
      var p = origFetch.apply(this, arguments);
      if (typeof url === 'string' && url.indexOf(target) !== -1) {
        p.then(function(r) {
          if (typeof r.clone === 'function') {
            try {
              r.clone().text().then(setBody).catch(function(){});
            } catch(e) {}
          }
          return r;
        });
      }
      return p;
    };
  }
  var OrigXHR = window.XMLHttpRequest;
  if (OrigXHR) {
    window.XMLHttpRequest = function() {
      var xhr = new OrigXHR();
      var origOpen = xhr.open;
      xhr.open = function(method, url) {
        if (typeof url === 'string' && url.indexOf(target) !== -1) {
          xhr.addEventListener('load', function() { setBody(xhr.responseText); });
        }
        return origOpen.apply(this, arguments);
      };
      return xhr;
    };
  }
})();
"""
    try:
        script = QWebEngineScript()
        script.setName("goofish_generate_do_capture")
        script.setSourceCode(body)
        script.setInjectionPoint(QWebEngineScript.InjectionPoint.DocumentCreation)
        script.setWorldId(QWebEngineScript.ScriptWorldId.MainWorld)
        script.setRunsOnSubFrames(True)
        profile.scripts().insert(script)
    except Exception as e:
        print("[闲鱼助手] 注入 generate.do 捕获脚本失败:", e)


def _inject_user_page_head_capture_script_into_profile(profile):
    """与 generate.do 一致：拦截 user.page.head 后写入 window.top.__xianyu_avatar_result__，iframe 内用 postMessage 传到顶层，主页面直接读 window.__xianyu_avatar_result__。"""
    body = r"""
(function(){
  window.__xianyu_page_head_capture_ready__ = true;
  var API = 'mtop.idle.web.user.page.head';
  function isTarget(u){ return typeof u==='string' && u.indexOf(API)>=0; }
  function fromRes(j){
    if(!j||typeof j!=='object') return { success: false, error: 'no json', avatar_url: '', nickname: '', full_data: null };
    var ret = j.ret && j.ret[0];
    if(!ret || String(ret).indexOf('SUCCESS')===-1)
      return { success: false, error: ret || 'unknown', avatar_url: '', nickname: '', full_data: null };
    var data = j.data || {}, module = data.module || {}, base = module.base || {};
    var avatarObj = base.avatar || {};
    var avatarUrl = (avatarObj.avatar || '').trim();
    if(avatarUrl && avatarUrl.indexOf('http')!==0) avatarUrl = (avatarUrl.indexOf('//')===0 ? 'https:' : 'https://') + avatarUrl;
    var nickname = (base.displayName || '').trim();
    return { success: true, avatar_url: avatarUrl, nickname: nickname, error: '', full_data: j };
  }
  function setResult(obj) {
    try {
      if (window.top) window.top.__xianyu_avatar_result__ = obj;
    } catch(e) {
      try { window.parent.postMessage({ type: 'xianyuAvatarResult', body: obj }, '*'); } catch(e2) {}
    }
  }
  if (window === window.top) {
    window.addEventListener('message', function(ev) {
      if (ev.data && ev.data.type === 'xianyuAvatarFrameReady') window.__xianyu_avatar_frame_ready__ = true;
      if (ev.data && ev.data.type === 'xianyuAvatarResult' && ev.data.body != null)
        window.__xianyu_avatar_result__ = ev.data.body;
    });
  }
  var _f = window.fetch;
  if(_f) {
    window.fetch = function(input, init) {
      var u = typeof input==='string' ? input : (input && input.url) || '';
      return _f.apply(this, arguments).then(function(r) {
        if(!window.__xianyu_avatar_result__ && isTarget(u)) {
          var c = r.clone();
          c.json().then(function(j){ var o=fromRes(j); window.__xianyu_avatar_result__=o; setResult(o); }).catch(function(){ var o={ success: false, error: 'fetch parse', avatar_url: '', nickname: '', full_data: null }; window.__xianyu_avatar_result__=o; setResult(o); });
        }
        return r;
      });
    };
  }
  var OrigXHR = window.XMLHttpRequest;
  if(OrigXHR) {
    var _o = OrigXHR.prototype.open, _s = OrigXHR.prototype.send;
    OrigXHR.prototype.open = function(m, u) { this._u = u; return _o.apply(this, arguments); };
    OrigXHR.prototype.send = function() {
      var x = this, u = x._u || '';
      var _r = x.onreadystatechange;
      x.onreadystatechange = function() {
        if(x.readyState===4 && !window.__xianyu_avatar_result__ && isTarget(u)) {
          try {
            var o = x.responseText ? fromRes(JSON.parse(x.responseText)) : { success: false, error: 'empty', avatar_url: '', nickname: '', full_data: null };
            window.__xianyu_avatar_result__ = o;
            setResult(o);
          } catch(e) { var o = { success: false, error: 'xhr parse', avatar_url: '', nickname: '', full_data: null }; window.__xianyu_avatar_result__ = o; setResult(o); }
        }
        if(_r) _r.apply(this, arguments);
      };
      return _s.apply(this, arguments);
    };
  }
})();
"""
    try:
        script = QWebEngineScript()
        script.setName("goofish_user_page_head_capture")
        script.setSourceCode(body)
        script.setInjectionPoint(QWebEngineScript.InjectionPoint.DocumentCreation)
        script.setWorldId(QWebEngineScript.ScriptWorldId.MainWorld)
        script.setRunsOnSubFrames(True)
        profile.scripts().insert(script)
    except Exception as e:
        print("[闲鱼助手] 注入 user.page.head 捕获脚本失败:", e)


# 多账号不同指纹：新用户随机分配预设并持久化，不删账号则一直用同一套
FINGERPRINT_PRESETS = [
    {
        "user_agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/133.0.0.0 Safari/537.36",
        "platform": "Win32",
        "language": "zh-CN",
        "languages": "zh-CN,zh,en",
        "screen_width": 1920,
        "screen_height": 1080,
        "avail_width": 1920,
        "avail_height": 1040,
        "color_depth": 24,
        "pixel_ratio": 1,
        "hardware_concurrency": 8,
    },
    {
        "user_agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/132.0.0.0 Safari/537.36",
        "platform": "MacIntel",
        "language": "zh-CN",
        "languages": "zh-CN,zh,en-US,en",
        "screen_width": 1440,
        "screen_height": 900,
        "avail_width": 1440,
        "avail_height": 900,
        "color_depth": 24,
        "pixel_ratio": 2,
        "hardware_concurrency": 8,
    },
    {
        "user_agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
        "platform": "Win32",
        "language": "zh-CN",
        "languages": "zh-CN,zh,en",
        "screen_width": 2560,
        "screen_height": 1440,
        "avail_width": 2560,
        "avail_height": 1400,
        "color_depth": 24,
        "pixel_ratio": 1.25,
        "hardware_concurrency": 12,
    },
]

FINGERPRINT_PRESET_FILE = "fingerprint_preset.json"


def _get_or_assign_fingerprint_preset_index(user_index):
    """获取该账号的指纹预设索引：若已存在则读文件，否则随机分配并持久化到 .browser_data/user_N/。"""
    browser_data_dir = _writable_browser_data_dir()
    user_dir = os.path.join(browser_data_dir, "user_%d" % user_index)
    path = os.path.join(user_dir, FINGERPRINT_PRESET_FILE)
    try:
        if os.path.isfile(path):
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            idx = int(data.get("preset_index", 0))
            if 0 <= idx < len(FINGERPRINT_PRESETS):
                return idx
    except Exception:
        pass
    idx = random.randint(0, len(FINGERPRINT_PRESETS) - 1)
    try:
        os.makedirs(user_dir, exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"preset_index": idx}, f, ensure_ascii=False)
    except Exception:
        pass
    return idx


def _build_fingerprint_override_script(preset_index):
    """按预设索引生成指纹覆盖脚本（navigator/screen），使该账号对网站呈现对应设备。"""
    preset = FINGERPRINT_PRESETS[preset_index % len(FINGERPRINT_PRESETS)]
    ua = preset["user_agent"].replace("\\", "\\\\").replace("'", "\\'")
    pl = preset["platform"].replace("\\", "\\\\").replace("'", "\\'")
    lang = preset["language"].replace("'", "\\'")
    langs = preset["languages"].replace("'", "\\'")
    sw = preset["screen_width"]
    sh = preset["screen_height"]
    aw = preset["avail_width"]
    ah = preset["avail_height"]
    cd = preset["color_depth"]
    pr = preset["pixel_ratio"]
    hc = preset["hardware_concurrency"]
    return (
        "(function(){"
        "var ua='%s',pl='%s',lang='%s',langs='%s',sw=%d,sh=%d,aw=%d,ah=%d,cd=%d,pr=%s,hc=%d;"
        "try{Object.defineProperty(navigator,'userAgent',{get:function(){return ua;},configurable:true});}catch(e){}"
        "try{Object.defineProperty(navigator,'platform',{get:function(){return pl;},configurable:true});}catch(e){}"
        "try{Object.defineProperty(navigator,'language',{get:function(){return lang;},configurable:true});}catch(e){}"
        "try{Object.defineProperty(navigator,'languages',{get:function(){return langs.split(',');},configurable:true});}catch(e){}"
        "try{Object.defineProperty(navigator,'hardwareConcurrency',{get:function(){return hc;},configurable:true});}catch(e){}"
        "try{Object.defineProperty(screen,'width',{get:function(){return sw;},configurable:true});}catch(e){}"
        "try{Object.defineProperty(screen,'height',{get:function(){return sh;},configurable:true});}catch(e){}"
        "try{Object.defineProperty(screen,'availWidth',{get:function(){return aw;},configurable:true});}catch(e){}"
        "try{Object.defineProperty(screen,'availHeight',{get:function(){return ah;},configurable:true});}catch(e){}"
        "try{Object.defineProperty(screen,'colorDepth',{get:function(){return cd;},configurable:true});}catch(e){}"
        "try{Object.defineProperty(window,'devicePixelRatio',{get:function(){return pr;},configurable:true});}catch(e){}"
        "})();"
    ) % (ua, pl, lang, langs, sw, sh, aw, ah, cd, pr, hc)


def _inject_fingerprint_script_into_profile(profile, user_index, preset_index):
    """为指定账号的 profile 注入指纹覆盖脚本，使该账号在页面中呈现不同设备。"""
    body = _build_fingerprint_override_script(preset_index)
    if not body:
        return
    try:
        script = QWebEngineScript()
        script.setName("goofish_fingerprint_override_%d" % user_index)
        script.setSourceCode(body)
        script.setInjectionPoint(QWebEngineScript.InjectionPoint.DocumentCreation)
        script.setWorldId(QWebEngineScript.ScriptWorldId.MainWorld)
        script.setRunsOnSubFrames(False)
        profile.scripts().insert(script)
    except Exception as e:
        print("[闲鱼助手] 注入指纹覆盖脚本失败:", e)


def _inject_fullpage_userscript_into_profile(profile):
    """将 goofish-im-fullpage 脚本以 DocumentReady + 子帧注入，使顶栏/按钮所在 frame（含 iframe）都有 __xianyu_set_topbar_relay_result，反查结果才能写入。"""
    body = _load_userscript()
    if not body:
        return
    try:
        script = QWebEngineScript()
        script.setName("goofish_im_fullpage")
        script.setSourceCode(body)
        script.setInjectionPoint(QWebEngineScript.InjectionPoint.DocumentReady)
        script.setWorldId(QWebEngineScript.ScriptWorldId.MainWorld)
        script.setRunsOnSubFrames(True)
        profile.scripts().insert(script)
    except Exception as e:
        print("[闲鱼助手] 注入 IM fullpage 脚本到 profile 失败:", e)


def _inject_pending_result(main_window, result):
    """将 process_message_and_get_reply 的返回值注入页面，供前端 JS 轮询执行（转聊/回复发送）。
    result.relay=True：客户消息转上家，前端发 create 再在回包里发正文。
    result.send=True：上家回复转买家或自动回复，前端直接 __xianyu_send_message（须走 LWP 通道，见 上家下家转聊.md）。
    每次注入带唯一 _pending_id，JS 去重。多账号时 result 可为 (dict, view) 元组，注入到指定 view。"""
    view = None
    if isinstance(result, (tuple, list)) and len(result) == 2:
        result, view = result[0], result[1]
    if not result or not isinstance(result, dict):
        return
    if "_pending_id" not in result:
        import time
        import random
        result["_pending_id"] = "%s_%s" % (time.time(), random.random())
    if not view:
        view = getattr(main_window, "_main_webview", None)
    if not view or not view.page():
        if result.get("relay") or result.get("send"):
            try:
                from loguru import logger
                logger.warning(
                    "[闲鱼-转聊] step6 注入失败: 无 view 或无 page，转聊/上家回复转发无法写入页面。view=%s has_page=%s"
                    % (view is not None, view.page() if view else None)
                )
            except Exception:
                pass
        return
    try:
        # 同时写入主窗口与所有子 frame（若 IM 在 iframe 内也能收到）
        payload_js = json.dumps(result, ensure_ascii=False)
        js = (
            "(function(){ var o = %s; "
            "try { window.__xianyu_pending_result = o; } catch(e){} "
            "try { for (var i = 0; i < window.frames.length; i++) { window.frames[i].__xianyu_pending_result = o; } } catch(e){} "
            "})();"
        ) % payload_js
        view.page().runJavaScript(js, lambda _: None)
        if result.get("relay"):
            try:
                from loguru import logger
                logger.info(
                    "[闲鱼-转聊] step6 已注入页面: _pending_id=%s relayPeerUserId=%s relayItemId=%s relayText长度=%s "
                    "(若仍无转聊，请检查前端 JS 是否轮询 __xianyu_pending_result 并执行 create+send)"
                    % (
                        result.get("_pending_id", ""),
                        result.get("relayPeerUserId", ""),
                        result.get("relayItemId", ""),
                        len(result.get("relayText") or ""),
                    )
                )
            except Exception:
                pass
    except Exception as e:
        if result.get("relay"):
            try:
                from loguru import logger
                logger.warning("[闲鱼-转聊] step6 注入异常: %s" % (e,))
            except Exception:
                pass


def _parse_session_arouse_from_full(full):
    """从 recv 的 full 中解析「会话唤起」(contentType=8) 等有用信息。
    返回 dict：session_id, item_id, user_id（可能为空）。用于日志打出「谁来了、打开了哪个商品」。"""
    import base64
    if not full or not isinstance(full, str):
        return {}
    out = {}
    try:
        # full 可能是 "265 | 265 | 时间戳 | 长度 | base64Json"
        parts = (full.strip()).split("|")
        last = (parts[-1].strip() if parts else "").strip()
        if not last or len(last) < 20:
            return {}
        raw = base64.b64decode(last)
        msg = json.loads(raw.decode("utf-8"))
        if not isinstance(msg, dict):
            return {}
        op = msg.get("operation") or {}
        content = op.get("content") or {}
        content_type = content.get("contentType")
        if content_type != 8:
            return out
        # 会话唤起：从 sessionArouseInfo.arouseChatScriptInfo[].argInfo.args 取 session_id / itemId / userId
        sa = content.get("sessionArouse") or {}
        info = sa.get("sessionArouseInfo") or {}
        scripts = info.get("arouseChatScriptInfo") or []
        for s in scripts:
            if not isinstance(s, dict):
                continue
            args = (s.get("argInfo") or {}).get("args") or {}
            if not isinstance(args, dict):
                continue
            if "session_id" in args:
                out["session_id"] = str(args["session_id"])
            if args.get("item_id"):
                out["item_id"] = str(args["item_id"])
            if args.get("itemId"):
                out["item_id"] = str(args["itemId"])
            if args.get("user_id"):
                out["user_id"] = str(args["user_id"])
            if args.get("userId"):
                out["user_id"] = str(args["userId"])
    except Exception:
        pass
    return out


def _extract_item_ids_from_push_body(body):
    """从 listUserMessages 响应的 body.userMessageModels 中提取所有商品 id（去重）。优先用此结果触发反查；无 id 时再走 DOM 收集。"""
    import re
    if not body or not isinstance(body, dict):
        return []
    models = body.get("userMessageModels") or []
    if not isinstance(models, list):
        return []
    seen = set()
    out = []
    for m in models:
        if not m or not isinstance(m, dict):
            continue
        ext = (m.get("message") or {}).get("extension") if isinstance(m.get("message"), dict) else (m.get("extension") or {})
        if not isinstance(ext, dict):
            continue
        item_id = (ext.get("itemId") or "").strip()
        if not item_id:
            ru = (ext.get("reminderUrl") or "").strip()
            if ru:
                mi = re.search(r"itemId=(\d+)", ru)
                if mi:
                    item_id = mi.group(1)
        if item_id and item_id not in seen and not str(item_id).startswith("auto_"):
            seen.add(item_id)
            out.append(item_id)
    return out


# 從當前聊天頁 DOM 收集商品 id：僅從指定區域 div[class*="container--"][data-spm="head"] 內 a 的 href 讀取（聊天主區商品卡片），不掃整頁避免側欄/其他區域的 id 被反查
_JS_COLLECT_ITEM_IDS_FROM_DOM = r"""
(function(){
  var seen = {};
  var out = [];
  function normId(id) {
    if (!id || typeof id !== 'string') return '';
    var s = id.replace(/^0+/, '') || '0';
    return s;
  }
  function addId(id) {
    id = normId(id);
    if (id && !seen[id] && String(id).indexOf('auto_') !== 0) { seen[id] = true; out.push(id); }
  }
  function parseHref(href) {
    if (!href || typeof href !== 'string') return '';
    href = href.replace(/&amp;/g, '&');
    var m = href.match(/itemId=(\d+)/) || href.match(/[?&]id=(\d+)/);
    return m ? m[1] : '';
  }
  function collectFromDoc(doc) {
    if (!doc || !doc.querySelectorAll) return;
    var containers = doc.querySelectorAll('div[class*="container--"][data-spm="head"]');
    for (var c = 0; c < containers.length; c++) {
      var a = containers[c].querySelector('a[href*="goofish.com/item"], a[href*="itemId="], a[href*="item?id="]');
      if (a) {
        var href = (a.href || a.getAttribute('href') || '') + '';
        addId(parseHref(href));
      }
    }
  }
  collectFromDoc(document);
  var iframes = document.querySelectorAll('iframe');
  for (var j = 0; j < iframes.length; j++) {
    try {
      var d = iframes[j].contentDocument;
      if (d) collectFromDoc(d);
    } catch (e) {}
  }
  return JSON.stringify(out);
})();
"""


def _normalize_item_id(s):
    """商品 id 规范化：去前导 0，避免 0953543597566 与 953543597566 导致 relayMap 对不上。"""
    if s is None:
        return ""
    s = str(s).strip()
    s = s.lstrip("0") or "0"
    return s


def _get_my_shop_id_for_relay(main_window):
    """解析本店店铺 id，供反查接口用。"""
    my_shop_id = getattr(main_window, "last_my_shop_id_for_published", None) or ""
    if (my_shop_id and str(my_shop_id).strip()) or not main_window:
        return my_shop_id or ""
    try:
        from ui_tab_collected_mgmt_pkg.common import _resolve_my_shop_id
        return _resolve_my_shop_id(main_window) or ""
    except Exception:
        return ""


def _stdout_log_relay_lookup_result(ids, hit, _infos):
    """统一打印反查结果到 stdout。"""
    try:
        sys.stdout.write("[闲鱼-上家反查] 反查成功 请求 %d 个 id，命中 %d 条\n" % (len(ids), hit))
        if hit > 0 and _infos:
            for _my_id, _info in _infos.items():
                sys.stdout.write("[闲鱼-上家反查] 本店id=%s -> 上家 source_item_id=%s source_shop_id=%s platform=%s\n" % (
                    _my_id, (_info.get("source_item_id") or "").strip(), (_info.get("source_shop_id") or "").strip(), _info.get("platform") or "xianyu"))
        if hit == 0 and len(ids) > 0:
            sys.stdout.write("[闲鱼-上家反查] 命中 0 条：该商品未在采集/转卖库中，页面不显示上家。\n")
        sys.stdout.flush()
    except Exception:
        pass


def _run_relay_lookup(ids, main_window):
    """执行反查：返回 (_infos, hit)，失败返回 (None, 0)。供 sync/async 共用。先查内存缓存，未命中再查库并回填缓存。"""
    _db = _db_im(main_window)
    if not getattr(_db, "get_titles_and_relay_by_item_ids", None):
        return None, 0
    with _relay_lookup_cache_lock:
        cached = {i: _relay_lookup_cache[i] for i in ids if i in _relay_lookup_cache}
        uncached = [i for i in ids if i not in _relay_lookup_cache]
    if not uncached:
        _infos = cached
        hit = len(_infos)
        try:
            sys.stdout.write("[闲鱼-上家反查] 命中缓存，未查库 ids=%s\n" % (ids,))
            sys.stdout.flush()
        except Exception:
            pass
        _stdout_log_relay_lookup_result(ids, hit, _infos)
        return _infos, hit
    my_shop_id = _get_my_shop_id_for_relay(main_window)
    fresh_infos = _db.get_titles_and_relay_by_item_ids(uncached, my_shop_id=my_shop_id or None)
    if fresh_infos:
        new_cache = {_normalize_item_id(k): v for k, v in fresh_infos.items()}
        with _relay_lookup_cache_lock:
            for k, v in new_cache.items():
                _relay_lookup_cache[k] = v
                _relay_lookup_cache.move_to_end(k)
            while len(_relay_lookup_cache) > _relay_lookup_cache_max:
                _relay_lookup_cache.popitem(last=False)
    _infos = dict(cached)
    for k, v in (fresh_infos or {}).items():
        _infos[_normalize_item_id(k)] = v
    hit = len(_infos)
    _stdout_log_relay_lookup_result(ids, hit, _infos)
    return _infos, hit


def _relay_lookup_by_item_ids_and_inject(view, ids, main_window=None):
    """用给定的本店商品 id 列表做上家反查并注入 __xianyu_relay_info。供推送 body 与 DOM 收集共用。"""
    if not view or not view.page() or not ids or not isinstance(ids, list):
        return
    ids = list({_normalize_item_id(i) for i in ids if (i and str(i).strip())})
    if not ids:
        return
    _log = (main_window._log if main_window and getattr(main_window, "_log", None) else None) or (lambda msg: print("[闲鱼-上家反查] %s" % msg))
    _db = _db_im(main_window)
    if not getattr(_db, "get_titles_and_relay_by_item_ids", None):
        for _k in ids:
            _inject_relay_info_for_item_id(view, _k, main_window)
        _log("反查走单条接口，共 %d 个 id" % len(ids))
        return

    def _worker():
        try:
            _infos, hit = _run_relay_lookup(ids, main_window)
            if _infos is None:
                return
            if _infos and any((_info.get("platform") or "") == "1688" for _info in _infos.values()):
                infos_1688 = {k: v for k, v in _infos.items() if (v.get("platform") or "") == "1688"}
                if infos_1688:
                    QTimer.singleShot(0, lambda: _inject_1688_after_lookup_link(view, infos_1688, main_window))
                return
            QTimer.singleShot(0, lambda: _do_inject_and_log(view, _infos, main_window, len(ids), hit, _log))
        except Exception as e:
            try:
                sys.stdout.write("[闲鱼-上家反查] 反查失败: %s\n" % e)
                sys.stdout.flush()
            except Exception:
                pass
            QTimer.singleShot(0, lambda: _log("反查失败: %s" % e))

    threading.Thread(target=_worker, daemon=True).start()


def _relay_lookup_sync_then_show(view, ids, main_window=None):
    """在主线程同步做反查并注入页面（顶栏/自定义区 DOM 显示上家链接），不用子线程和 QTimer。"""
    if not view or not view.page() or not ids or not isinstance(ids, list):
        return
    ids = list({_normalize_item_id(i) for i in ids if (i and str(i).strip())})
    if not ids:
        return
    _log = (main_window._log if main_window and getattr(main_window, "_log", None) else None) or (lambda msg: print("[闲鱼-上家反查] %s" % msg))
    _db = _db_im(main_window)
    if not getattr(_db, "get_titles_and_relay_by_item_ids", None):
        _relay_lookup_by_item_ids_and_inject(view, ids, main_window)
        return
    try:
        _infos, hit = _run_relay_lookup(ids, main_window)
        if _infos is None:
            return
        if _infos and any((_info.get("platform") or "") == "1688" for _info in _infos.values()):
            infos_1688 = {k: v for k, v in _infos.items() if (v.get("platform") or "") == "1688"}
            if infos_1688:
                _inject_1688_after_lookup_link(view, infos_1688, main_window)
            _log("1688 来源已显示在顶栏")
            return
        _do_inject_and_log(view, _infos, main_window, len(ids), hit, _log)
    except Exception as e:
        try:
            sys.stdout.write("[闲鱼-上家反查] 反查失败: %s\n" % e)
            sys.stdout.flush()
        except Exception:
            pass
        _log("反查失败: %s" % e)


_last_relay_collect_run_at = 0.0  # 防抖：2 秒内只执行一次 DOM 收集+反查，避免推送与点击重复触发卡死


def _collect_item_ids_from_chat_dom_and_inject(view, main_window=None):
    """從當前聊天窗口 DOM 收集商品 id，再反查並注入；反查在后台线程执行，注入回主线程。"""
    global _last_relay_collect_run_at
    if not view or not view.page():
        return
    now = time.time()
    if now - _last_relay_collect_run_at < 2.0:
        return  # 2 秒内只执行一次，避免推送+点击等多路触发导致主线程卡死
    _last_relay_collect_run_at = now

    _log = (main_window._log if main_window and getattr(main_window, "_log", None) else None) or (lambda msg: print("[闲鱼-上家反查] %s" % msg))

    try:
        def _on_ids(result):
            try:
                if result is None:
                    raw = ""
                elif isinstance(result, str):
                    raw = result
                elif hasattr(result, "toString"):
                    raw = result.toString()
                else:
                    raw = str(result)
                ids = json.loads(raw) if (raw and isinstance(raw, str) and raw.strip()) else []
                if not ids or not isinstance(ids, list):
                    _log("DOM 未收集到任何商品 id")
                    return
                _log("DOM 收集到 id 数量=%d ids=%s" % (len(ids), ids))
                _relay_lookup_by_item_ids_and_inject(view, ids, main_window)
            except Exception as e:
                _log("解析 DOM 结果失败: %s" % e)
        view.page().runJavaScript(_JS_COLLECT_ITEM_IDS_FROM_DOM, _on_ids)
    except Exception as e:
        _log("执行 DOM 收集失败: %s" % e)


def _do_inject_and_log(view, infos, main_window, requested, hit, _log):
    """主线程：注入 relay_info（DOM 显示上家链接），打日志。不弹窗。"""
    try:
        sys.stdout.write("[上家显示-调试] 即将注入 ids=%s\n" % (list(infos.keys()) if infos else [],))
        sys.stdout.flush()
    except Exception:
        pass
    if infos:
        _log("[上家显示-调试] 即将注入 ids=%s" % (list(infos.keys()),))
        try:
            _inject_relay_info_payloads(view, infos, main_window)
        except Exception as e:
            _log("注入页面失败: %s" % (e,))
    _log("反查成功 请求 %d 个 id，命中 %d 条" % (requested, hit))
    if hit == 0 and requested > 0:
        _log("命中 0 条：该商品未在采集/转卖库中，页面不显示上家。请确认该商品已采集并有关联上家。")


def _clear_1688_display(view):
    """清空顶栏 1688 展示节点，避免切换到闲鱼聊天后仍显示上一窗口的 1688 上家 id。"""
    if not view or not view.page():
        return
    try:
        view.page().runJavaScript(
            "(function(){ var el = document.getElementById('goofish-relay-1688-display'); "
            "if(el){ el.textContent = ''; el.classList.add('empty'); } })();"
        )
    except Exception:
        pass


def _relay_info_to_1688_display_html(infos):
    """从反查结果中提取 1688 信息，生成「1688商品id」可点击链接 HTML，点击打开 detail.1688.com/offer/{id}.html。"""
    if not infos:
        return ""
    parts = []
    for _my_id, info in infos.items():
        if (info.get("platform") or "") != "1688":
            continue
        sid = (info.get("source_item_id") or "").strip()
        if sid and sid.isdigit():
            url = "https://detail.1688.com/offer/%s.html" % sid
            parts.append('<a href="%s" target="_blank" style="color:#1890ff;text-decoration:none;cursor:pointer;">1688商品%s</a>' % (url, sid))
    return " | ".join(parts) if parts else ""


def _inject_1688_after_lookup_link(view, infos, main_window=None):
    """仅更新顶栏 1688 展示节点：写入「1688商品id」链接，点击打开 1688 商品页。不写 __xianyu_relay_info、不触发闲鱼事件。"""
    if not view or not view.page() or not infos:
        return
    html = _relay_info_to_1688_display_html(infos)
    if not html:
        return
    try:
        escaped = json.dumps(html)
        # 只更新第一个 1688 展示节点并移除其余重复节点；有内容时去掉 empty 类以显示
        js = (
            "(function(){ var list = document.querySelectorAll('[id=\"goofish-relay-1688-display\"]'); "
            "if (list.length > 0) { list[0].innerHTML = %s; list[0].classList.remove('empty'); } "
            "for (var i = list.length - 1; i >= 1; i--) { if (list[i].parentNode) list[i].parentNode.removeChild(list[i]); } })();"
        ) % escaped
        view.page().runJavaScript(js)
    except Exception:
        pass


def _inject_relay_info_for_item_id(view, item_key, main_window=None):
    """对单个商品 id 查库并注入 __xianyu_relay_info，供卡片显示标题。在售/下架不再拉详情，以转聊 create 是否拿到 cid 为准。1688 来源只写入顶栏 1688 展示节点。"""
    if not view or not view.page() or not (item_key or "").strip():
        return
    try:
        db = _db_im(main_window)
        info = db.get_title_and_relay_by_item_id(str(item_key).strip())
        if not info:
            return
        if (info.get("platform") or "") == "1688":
            _inject_1688_after_lookup_link(view, {item_key: info}, main_window)
            return
        _inject_relay_info_payloads(view, {item_key: info}, main_window)
    except Exception:
        pass


def _inject_relay_info_payloads(view, item_to_info: dict, main_window=None):
    """将多组 item_id -> info 一次注入 __xianyu_relay_info，只触发一次 dispatchEvent，减少 runJavaScript 次数。"""
    if not view or not view.page() or not item_to_info:
        return
    _log_inject = (main_window._log if main_window and getattr(main_window, "_log", None) else None) or (lambda msg: None)
    try:
        try:
            sys.stdout.write("[上家显示-调试] 注入 runJavaScript 前 keys=%s\n" % (list(item_to_info.keys()),))
            sys.stdout.flush()
        except Exception:
            pass
        _log_inject("[上家显示-调试] 注入 runJavaScript 前 keys=%s" % (list(item_to_info.keys()),))
        parts = ["try{ window.__xianyu_relay_info = window.__xianyu_relay_info || {};"]
        for item_key, info in item_to_info.items():
            if not info:
                continue
            display_name = (info.get("display_name") or "").strip()
            source_item_id = info.get("source_item_id") or ""
            payload = {
                "title_truncated": (info.get("title_truncated") or "").strip(),
                "source_title_truncated": (info.get("source_title_truncated") or "").strip(),
                "source_shop_id": info.get("source_shop_id") or "",
                "source_item_id": source_item_id,
                "display_name": display_name,
                "item_status": "在售",
                "relay_chat": 1 if info.get("relay_chat") else 0,
                "collected_item_id": info.get("collected_item_id"),
                "my_item_id": (info.get("my_item_id") or "").strip(),
                "platform": info.get("platform") or "xianyu",
            }
            parts.append("window.__xianyu_relay_info[%s]=%s;" % (json.dumps(item_key), json.dumps(payload, ensure_ascii=False)))
        if len(parts) <= 1:
            return
        # 主 frame 派发后，再向所有同源 iframe 复制数据并派发，否则 iframe 内监听的脚本收不到事件
        parts.append("window.dispatchEvent(new CustomEvent('xianyu_relay_info_updated'));")
        parts.append("var ifrs=document.querySelectorAll('iframe');for(var i=0;i<ifrs.length;i++){try{var w=ifrs[i].contentWindow;if(w&&w!==window){w.__xianyu_relay_info=w.__xianyu_relay_info||{};for(var k in window.__xianyu_relay_info){if(window.__xianyu_relay_info.hasOwnProperty(k))w.__xianyu_relay_info[k]=window.__xianyu_relay_info[k];}w.dispatchEvent(new CustomEvent('xianyu_relay_info_updated'));}}catch(e){}}")
        parts.append("} catch(e){}")
        view.page().runJavaScript("".join(parts), lambda _: None)
        # 兜底：200ms 后再触发一次事件，避免 DOM 反查路径下首次触发时机不对导致不显示
        def _dispatch_again():
            if view and view.page():
                try:
                    view.page().runJavaScript(
                        "try{window.dispatchEvent(new CustomEvent('xianyu_relay_info_updated'));"
                        "var ifrs=document.querySelectorAll('iframe');for(var i=0;i<ifrs.length;i++){try{var w=ifrs[i].contentWindow;if(w&&w!==window){w.dispatchEvent(new CustomEvent('xianyu_relay_info_updated'));}}catch(e){}}"
                        "}catch(e){}",
                        lambda _: None,
                    )
                except Exception:
                    pass
        QTimer.singleShot(200, _dispatch_again)
    except Exception:
        pass


RELAY_BLOCK_KEYWORDS_KEY = "relay_block_keywords"


def _show_relay_block_keywords_dialog(main_window):
    """弹出「屏蔽转聊关键字」编辑对话框：每行一个关键字，客户消息含任一关键字则不转聊。"""
    db = _db_im(main_window)
    dlg = QDialog(main_window)
    dlg.setWindowTitle("屏蔽转聊关键字")
    dlg.setMinimumSize(400, 280)
    layout = QVBoxLayout(dlg)
    layout.addWidget(QLabel("客户消息内容命中以下任一关键字时，不转聊（每行一个）："))
    te = QPlainTextEdit(dlg)
    te.setPlaceholderText("例如：在吗\n多少钱\n包邮吗")
    try:
        raw = db.get_system_setting(RELAY_BLOCK_KEYWORDS_KEY) or ""
        if raw.strip():
            try:
                kw_list = json.loads(raw)
                if isinstance(kw_list, list):
                    te.setPlainText("\n".join(str(k).strip() for k in kw_list if str(k).strip()))
                else:
                    te.setPlainText(raw)
            except Exception:
                te.setPlainText(raw)
    except Exception:
        pass
    layout.addWidget(te)
    btn_layout = QHBoxLayout()
    btn_layout.addStretch(1)
    save_btn = QPushButton("保存")
    cancel_btn = QPushButton("取消")

    def on_save():
        text = te.toPlainText().strip()
        keywords = [ln.strip() for ln in text.splitlines() if ln.strip()]
        try:
            db.set_system_setting(RELAY_BLOCK_KEYWORDS_KEY, json.dumps(keywords, ensure_ascii=False), "转聊屏蔽关键字列表")
            main_window._log("已保存屏蔽转聊关键字 %d 条" % len(keywords))
            QMessageBox.information(main_window, "保存成功", "已保存 %d 条关键字，命中任一条的客户消息将不转聊。" % len(keywords))
        except Exception as e:
            main_window._log("保存屏蔽转聊关键字失败: %s" % e)
            QMessageBox.warning(main_window, "保存失败", str(e))
        dlg.accept()

    def on_cancel():
        dlg.reject()

    save_btn.clicked.connect(on_save)
    cancel_btn.clicked.connect(on_cancel)
    btn_layout.addWidget(save_btn)
    btn_layout.addWidget(cancel_btn)
    layout.addLayout(btn_layout)
    dlg.exec()


def _show_clear_cache_dialog(main_window):
    """弹出分级清理缓存对话框（正方形），按用户选择执行对应级别清理后提示清理完成。"""
    dlg = QDialog(main_window)
    dlg.setWindowTitle("清理缓存")
    dlg.setFixedSize(420, 420)
    layout = QVBoxLayout(dlg)
    layout.setSpacing(12)
    layout.addWidget(QLabel("请选择清理级别："))
    b1 = QPushButton("仅清 HTTP 缓存")
    b2 = QPushButton("清 HTTP 缓存 + 本地存储")
    b3 = QPushButton("全部清理（需关闭程序后删 .browser_data）")
    b_cancel = QPushButton("取消")
    for btn in (b1, b2, b3, b_cancel):
        btn.setMinimumHeight(44)
        layout.addWidget(btn)
    layout.addStretch(1)
    result = [None]

    def on_b1():
        result[0] = 1
        dlg.accept()

    def on_b2():
        result[0] = 2
        dlg.accept()

    def on_b3():
        result[0] = 3
        dlg.accept()

    def on_cancel():
        result[0] = None
        dlg.reject()

    b1.clicked.connect(on_b1)
    b2.clicked.connect(on_b2)
    b3.clicked.connect(on_b3)
    b_cancel.clicked.connect(on_cancel)
    dlg.exec()
    clicked = result[0]
    profile = getattr(main_window, "_browser_profile", None)
    view = getattr(main_window, "_main_webview", None)
    if clicked == 1:
        if profile and hasattr(profile, "clearHttpCache"):
            profile.clearHttpCache()
        QMessageBox.information(main_window, "清理完成", "已清除 HTTP 缓存。")
    elif clicked == 2:
        if profile and hasattr(profile, "clearHttpCache"):
            profile.clearHttpCache()
        if view and view.page():
            view.page().runJavaScript(
                "try{ localStorage.clear(); sessionStorage.clear(); }catch(e){}",
                lambda _: None
            )
        QMessageBox.information(main_window, "清理完成", "已清除 HTTP 缓存与当前页本地存储。")
    elif clicked == 3:
        # 先弹出确认框，点确定后再启动小工具并退出
        from PyQt6.QtWidgets import QApplication
        confirm = QMessageBox.question(
            main_window,
            "全部清理",
            "即将清理全部缓存并重启主程序。\n\n确定后主程序将关闭，清理完成后会自动重新打开。是否继续？",
            QMessageBox.StandardButton.Ok | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )
        if confirm != QMessageBox.StandardButton.Ok:
            return
        if profile and hasattr(profile, "clearHttpCache"):
            profile.clearHttpCache()
        browser_data_dir = _writable_browser_data_dir()
        helper_script = os.path.join(script_dir, "clear_browser_data_helper.py")
        try:
            import subprocess
            if os.path.isfile(helper_script):
                creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
                subprocess.Popen(
                    [sys.executable, helper_script, str(os.getpid()), browser_data_dir, script_dir],
                    cwd=script_dir,
                    creationflags=creationflags,
                )
                app = QApplication.instance()
                if app:
                    app.quit()
                return
        except Exception:
            pass
        # 回退：小工具未找到或启动失败时，打开目录并提示手动删除
        try:
            if sys.platform == "win32":
                if os.path.isdir(browser_data_dir):
                    os.startfile(os.path.normpath(browser_data_dir))
                else:
                    os.startfile(os.path.normpath(script_dir))
            elif sys.platform == "darwin":
                import subprocess
                subprocess.run(["open", browser_data_dir if os.path.isdir(browser_data_dir) else script_dir], check=False)
            else:
                import subprocess
                subprocess.run(["xdg-open", browser_data_dir if os.path.isdir(browser_data_dir) else script_dir], check=False)
        except Exception:
            pass
        QMessageBox.information(
            main_window, "清理说明",
            "已清除 HTTP 缓存，并已打开 .browser_data 所在目录。\n\n请先关闭本程序，再在该目录中手动删除 .browser_data 文件夹即可彻底清理（含 Cookie、登录状态）；删除后重新打开程序。"
        )


# 从「个人资料」链接块取昵称、头像、userId（只查一次，不轮询）：a[href*="personal"] 内 div[class*="nick--"]、img，href 中 personal?userId= 为店铺 uid
# 返回 JSON 字符串供 Python 回调使用，不推队列
_JS_GET_CURRENT_USER_INFO_RETURN = r"""
(function(){
  try {
    var nickname = '';
    var avatarUrl = '';
    var userId = '';
    var link = document.querySelector('a[href*="personal"]');
    if (link) {
      var nickEl = link.querySelector('[class*="nick--"]');
      if (nickEl) nickname = (nickEl.textContent || '').trim();
      var img = link.querySelector('img');
      if (img && img.src) {
        avatarUrl = (img.src || '').trim();
        if (avatarUrl.indexOf('//') === 0) avatarUrl = 'https:' + avatarUrl;
      }
      var href = (link.href || '');
      var m = href.match(/userId=([^&]+)/);
      if (m) userId = (m[1] || '').trim();
      if (!userId) { var m2 = href.match(/\/(?:personal|user|profile)\/(\d+)/); if (m2) userId = (m2[1] || '').trim(); }
    }
    return JSON.stringify({ nickname: nickname, avatarUrl: avatarUrl, userId: userId });
  } catch (e) { return JSON.stringify({ nickname: '', avatarUrl: '', userId: '' }); }
})();
"""


def _bind_self_uid_to_current_tab(main_window, uid: str):
    """按 uid 区分用户：将己方 uid 绑定到当前选中的 IM 标签；查绑定表，已绑定则用该用户标签 id/昵称，未绑定则创建新用户并写入表。"""
    uid = (uid or "").strip()
    if not uid:
        return
    users = getattr(main_window, "_im_users", None)
    idx = getattr(main_window, "_current_im_index", None)
    if users is None or idx is None or idx < 0 or idx >= len(users):
        return
    u = users[idx]
    u["page_unb"] = uid
    cd = u.get("cookie_dict")
    if cd is not None:
        cd["unb"] = uid

    # 标签显示规则与侧边栏一致：自定义名称 > 昵称 > 绑定 label（避免用绑定「用户1」覆盖已取到的昵称）
    binding = _get_binding_by_uid(main_window, uid)
    u["custom_name"] = (binding.get("custom_name") or "").strip() if binding else (u.get("custom_name") or "").strip()
    if binding:
        label = (binding.get("label") or "").strip() or "用户?"
        tab_nick = u.get("tab_nick")
        if tab_nick is not None:
            try:
                tab_nick.setText(get_display_name_for_user(main_window, idx))
            except Exception:
                pass
    else:
        next_label = _get_next_user_label(main_window)
        _create_uid_binding(main_window, uid, next_label)
        if (u.get("custom_name") or "").strip():
            _update_binding_custom_name(main_window, uid, (u.get("custom_name") or "").strip())
        tab_nick = u.get("tab_nick")
        if tab_nick is not None:
            try:
                tab_nick.setText(get_display_name_for_user(main_window, idx))
            except Exception:
                pass

    if getattr(main_window, "_update_sidebar_user_display", None) and callable(main_window._update_sidebar_user_display):
        try:
            main_window._update_sidebar_user_display()
        except Exception:
            pass


def _im_current_user_id(main_window):
    """当前登录用户 ID，供 IM 绑定/缓存按用户隔离。"""
    try:
        import auth_local
        u = auth_local.get_current_user()
        return u.get("user_id") if u else None
    except Exception:
        return None


def _persist_im_incoming(main_window, tab_index, payload, on_persist_done=None):
    """只落库真正的用户来往消息；心跳、空推送等不落库。落库在子线程执行，完成后信号回主线程决定是否拉头像。
    on_persist_done: 可选，落库成功（sid 有效）后于主线程调用的回调，用于上家回复「落库成功再转聊」同一分支。"""
    try:
        from loguru import logger
        has_text = bool((payload.get("text") or "").strip())
        has_image = bool((payload.get("imageUrl") or "").strip())
        has_audio = bool((payload.get("audioUrl") or "").strip())
        if not has_text and not has_image and not has_audio:
            logger.debug("[IM-落库] 对方消息跳过: 无正文/图片/语音")
            return
        user_id = _im_current_user_id(main_window)
        if user_id is None:
            logger.info("[IM-落库] 对方消息跳过: user_id 为空（未登录或 auth_local 未返回当前用户）")
            return
        db = _db_im(main_window)
        if not getattr(db, "persist_im_incoming_message", None):
            logger.info("[IM-落库] 对方消息跳过: db 无 persist_im_incoming_message")
            return
        users = getattr(main_window, "_im_users", None) or []
        if tab_index < 0 or tab_index >= len(users):
            logger.info("[IM-落库] 对方消息跳过: tab_index=%s len(users)=%s" % (tab_index, len(users)))
            return
        u_tab = users[tab_index] if isinstance(users[tab_index], dict) else {}
        cookie_id = (u_tab.get("cookie_id") or "").strip()
        my_shop_id = (payload.get("myUid") or u_tab.get("page_unb") or (u_tab.get("cookie_dict") or {}).get("unb") or "").strip()
        customer_uid = (payload.get("senderId") or "").strip()
        if not customer_uid:
            logger.info("[IM-落库] 对方消息跳过: senderId(customer_uid) 为空")
            return
        nickname = (payload.get("senderName") or "").strip()
        extra = payload.get("extra") or {}
        if not isinstance(extra, dict):
            extra = {}
        avatar_url = (payload.get("senderAvatar") or payload.get("avatarUrl") or payload.get("senderHeadUrl") or payload.get("headUrl") or extra.get("senderAvatar") or extra.get("avatarUrl") or extra.get("senderHeadUrl") or extra.get("headUrl") or "").strip()
        content = (payload.get("text") or "").strip()
        msg_type = "text"
        if payload.get("imageUrl"):
            msg_type = "image"
            if not content:
                content = "[图片]"
        elif payload.get("audioUrl"):
            msg_type = "audio"
            voice_transcript = ((payload.get("extra") or {}).get("voiceTranscript") or "").strip()
            if voice_transcript:
                content = voice_transcript
            elif not content:
                content = "[语音]"
        remote_msg_id = (payload.get("messageId") or "").strip()
        client_ip = (extra.get("clientIp") or "").strip()
        cid = (payload.get("cid") or "").strip()
        item_id = (payload.get("itemId") or "").strip()
        reminder_url = (payload.get("reminderUrl") or "").strip()
        customer_extra = {"senderName": nickname or "", "senderAvatar": avatar_url or "", "senderId": customer_uid or "", "clientIp": client_ip or ""}
        for k, v in extra.items():
            if k not in customer_extra and v is not None and isinstance(k, str):
                try:
                    if isinstance(v, (str, int, float, bool)):
                        customer_extra[k] = v
                    elif isinstance(v, (list, dict)) and k != "voiceTranscript":
                        customer_extra[k] = str(v)[:200]
                except Exception:
                    pass
        logger.info("[IM-落库] 尝试落库对方消息: user_id=%s customer_uid=%s my_shop_id=%s content_len=%s" % (user_id, customer_uid, my_shop_id or "(空)", len(content or "")))

        def _worker():
            try:
                _res = db.persist_im_incoming_message(user_id, cookie_id, my_shop_id, customer_uid, nickname, content, msg_type, remote_msg_id, client_ip, cid=cid, item_id=item_id, reminder_url=reminder_url, avatar_url=avatar_url or None, customer_extra=customer_extra)
                sid = _res[0] if isinstance(_res, tuple) else _res
                existing_avatar = (_res[1] if isinstance(_res, tuple) and len(_res) > 1 else "") or ""
                logger.info("[IM-落库] 对方消息落库结果: %s" % ("成功 session_id=%s" % sid if sid is not None else "失败"))
                if getattr(main_window, "im_persist_incoming_done", None):
                    main_window.im_persist_incoming_done.emit(tab_index, customer_uid, user_id, nickname or "", sid, existing_avatar or "", avatar_url or "")
                # 落库成功后再执行转聊（上家回复：同一分支）；用 signal 投递主线程，避免子线程 QTimer.singleShot 不触发
                if on_persist_done is not None and sid is not None:
                    logger.info("[IM-落库] 落库成功，emit relay_after_persist_signal 调度转聊（上家回复） session_id=%s" % sid)
                    if getattr(main_window, "relay_after_persist_signal", None) is not None:
                        main_window.relay_after_persist_signal.emit()
                    else:
                        logger.warning("[IM-落库] relay_after_persist_signal 不存在，无法调度转聊，改用 QTimer.singleShot")
                        QTimer.singleShot(0, on_persist_done)
            except Exception as e:
                logger.warning("[IM-落库] 对方消息落库异常: %s" % (e,))

        threading.Thread(target=_worker, daemon=True).start()
    except Exception as e:
        try:
            from loguru import logger
            logger.warning("[IM-落库] 对方消息落库异常: %s" % (e,))
        except Exception:
            pass


def _persist_im_outgoing(main_window, tab_index, payload, reply_text):
    """我们发送的回复落库（im_messages direction=1）。落库在子线程执行，避免阻塞主线程。"""
    try:
        from loguru import logger
        user_id = _im_current_user_id(main_window)
        if user_id is None or not (reply_text or "").strip():
            logger.info("[IM-落库] 发出消息跳过: user_id=%s 或 正文为空" % (user_id,))
            return
        db = _db_im(main_window)
        if not getattr(db, "persist_im_outgoing_message", None):
            logger.info("[IM-落库] 发出消息跳过: db 无 persist_im_outgoing_message")
            return
        users = getattr(main_window, "_im_users", None) or []
        if tab_index < 0 or tab_index >= len(users):
            logger.info("[IM-落库] 发出消息跳过: tab_index=%s len(users)=%s" % (tab_index, len(users)))
            return
        u_tab = users[tab_index] if isinstance(users[tab_index], dict) else {}
        cookie_id = (u_tab.get("cookie_id") or "").strip()
        my_shop_id = (payload.get("myUid") or u_tab.get("page_unb") or (u_tab.get("cookie_dict") or {}).get("unb") or "").strip()
        customer_uid = (payload.get("senderId") or "").strip()
        if not customer_uid:
            logger.info("[IM-落库] 发出消息跳过: customer_uid(senderId) 为空")
            return
        if _outgoing_dedup_should_skip(user_id, customer_uid, my_shop_id or "", (reply_text or "").strip()):
            logger.debug("[IM-落库] 发出消息跳过: 与转聊同模式去重，5秒内同 key 已落库")
            return
        cid = (payload.get("cid") or "").strip()
        item_id = (payload.get("itemId") or "").strip()
        reminder_url = (payload.get("reminderUrl") or "").strip()
        remote_msg_id = (payload.get("messageId") or "").strip() or None
        logger.info("[IM-落库] 尝试落库发出消息: user_id=%s customer_uid=%s my_shop_id=%s text_len=%s messageId=%s" % (user_id, customer_uid, my_shop_id or "(空)", len((reply_text or "").strip()), remote_msg_id or "(空)"))

        def _worker():
            try:
                ok = db.persist_im_outgoing_message(user_id, cookie_id, my_shop_id, customer_uid, (reply_text or "").strip(), "text", cid=cid, item_id=item_id, reminder_url=reminder_url, remote_msg_id=remote_msg_id)
                logger.info("[IM-落库] 发出消息落库结果: %s" % ("成功" if ok else "失败"))
            except Exception as e:
                logger.warning("[IM-落库] 发出消息落库异常: %s" % (e,))

        threading.Thread(target=_worker, daemon=True).start()
    except Exception as e:
        try:
            from loguru import logger
            logger.warning("[IM-落库] 发出消息落库异常: %s" % (e,))
        except Exception:
            pass


def _load_uid_bindings(main_window):
    """从库加载 uid 绑定：{ uid: { "label": "用户1", "custom_name": "xxx" } }。"""
    try:
        user_id = _im_current_user_id(main_window)
        if user_id is None:
            return {}
        db = _db_im(main_window)
        return db.get_uid_bindings(user_id) if getattr(db, "get_uid_bindings", None) else {}
    except Exception:
        return {}


def _save_uid_bindings(main_window, data):
    """将绑定表全量写回库。"""
    try:
        user_id = _im_current_user_id(main_window)
        if user_id is None:
            return
        db = _db_im(main_window)
        if getattr(db, "set_all_uid_bindings", None):
            db.set_all_uid_bindings(user_id, data or {})
    except Exception:
        pass


def _get_binding_by_uid(main_window, uid):
    """查绑定表，返回 { "label": "用户1", "custom_name": "xxx" } 或 None。"""
    uid = (uid or "").strip()
    if not uid:
        return None
    try:
        user_id = _im_current_user_id(main_window)
        if user_id is None:
            return None
        db = _db_im(main_window)
        return db.get_binding_by_uid(user_id, uid) if getattr(db, "get_binding_by_uid", None) else None
    except Exception:
        return None


def _get_next_user_label(main_window):
    """新 uid 时生成下一个 用户N（按绑定表已有编号 +1）。"""
    data = _load_uid_bindings(main_window)
    max_n = 0
    for v in (data or {}).values():
        if not isinstance(v, dict):
            continue
        lbl = (v.get("label") or "").strip()
        if lbl.startswith("用户"):
            try:
                n = int(lbl[2:].strip())
                if n > max_n:
                    max_n = n
            except ValueError:
                pass
    return "用户%d" % (max_n + 1)


def _create_uid_binding(main_window, uid, label):
    """只绑定 uid 与用户标签 id。"""
    uid = (uid or "").strip()
    if not uid or not (label or "").strip():
        return
    try:
        user_id = _im_current_user_id(main_window)
        if user_id is None:
            return
        db = _db_im(main_window)
        if getattr(db, "save_uid_binding", None):
            db.save_uid_binding(user_id, uid, (label or "").strip())
    except Exception:
        pass


def get_display_name_for_user(main_window, user_index):
    """与侧栏一致的显示规则：自定义名称 > 默认昵称 > 绑定 label > 用户N。供标签与侧栏共用。"""
    users = getattr(main_window, "_im_users", None)
    if not users or user_index < 0 or user_index >= len(users):
        return "用户%d" % (user_index + 1) if user_index >= 0 else "用户1"
    u = users[user_index]
    custom = (u.get("custom_name") or "").strip()
    if custom:
        return custom
    nick = (u.get("nickname") or "").strip()
    if nick:
        return nick
    uid = (u.get("page_unb") or "").strip()
    binding = _get_binding_by_uid(main_window, uid) if uid else None
    label = (binding.get("label") or "").strip() if binding else ""
    return label or ("用户%d" % (user_index + 1))


def _update_binding_custom_name(main_window, uid, custom_name):
    """更新绑定表中的自定义名称（空字符串表示清除）。"""
    uid = (uid or "").strip()
    if not uid:
        return
    try:
        user_id = _im_current_user_id(main_window)
        if user_id is None:
            return
        db = _db_im(main_window)
        if getattr(db, "update_uid_binding_custom_name", None):
            db.update_uid_binding_custom_name(user_id, uid, (custom_name or "").strip())
    except Exception:
        pass


TAOBAO_SWITCH_URL = "https://i.taobao.com/my_itaobao"
XIANYU_IM_SWITCH_URL = "https://www.goofish.com/im"


def _do_test_send_to_buyer(main_window, user_index, view):
    """单独测试：向指定买家会话发一条「取数据」，走与上家回复转聊相同的注入+前端 send_message 路径。"""
    try:
        from loguru import logger
        users = getattr(main_window, "_im_users", None) or []
        if user_index < 0 or user_index >= len(users):
            logger.warning("[闲鱼-转聊] 测试发给买家 跳过: user_index 无效")
            return
        u = users[user_index]
        my_uid = (u.get("page_unb") or (u.get("cookie_dict") or {}).get("unb") or "").strip()
        cid, ok1 = QInputDialog.getText(main_window, "测试发给买家", "会话 cid（如 58997479241）：", text="58997479241")
        if not ok1 or not (cid or "").strip():
            return
        sender_id, ok2 = QInputDialog.getText(main_window, "测试发给买家", "买家 uid（如 2676903089）：", text="2676903089")
        if not ok2 or not (sender_id or "").strip():
            return
        my_uid_dlg, ok3 = QInputDialog.getText(main_window, "测试发给买家", "己方 uid（留空用当前店铺）：", text=my_uid or "2214333876220")
        if ok3 and (my_uid_dlg or "").strip():
            my_uid = (my_uid_dlg or "").strip()
        if not my_uid:
            logger.warning("[闲鱼-转聊] 测试发给买家 跳过: 己方 uid 为空")
            return
        result = {
            "send": True,
            "cid": (cid or "").strip(),
            "senderId": (sender_id or "").strip(),
            "text": "取数据",
            "myUid": my_uid,
            "_pending_id": "test_%s_%s" % (time.time(), random.random()),
        }
        main_window.inject_pending_result_signal.emit((result, view))
        logger.info("[闲鱼-转聊] 测试发给买家 已注入 cid=%s senderId=%s 文案=取数据" % (result["cid"], result["senderId"]))
    except Exception as e:
        try:
            from loguru import logger
            logger.warning("[闲鱼-转聊] 测试发给买家 异常: %s" % (e,))
        except Exception:
            pass


def _on_tab_context_menu(main_window, user_index, tab_widget, pos):
    """在标签上右键显示菜单：自定义名称、切换到淘宝、切换到闲鱼。同一标签内切换仅改 URL，沿用同一 profile，登录状态会保留。"""
    users = getattr(main_window, "_im_users", None)
    if not users or user_index < 0 or user_index >= len(users):
        return
    u = users[user_index]
    view = u.get("view")
    current = get_display_name_for_user(main_window, user_index)
    menu = QMenu(tab_widget)
    act_taobao = menu.addAction("切换到淘宝")
    act_xianyu = menu.addAction("切换到闲鱼")
    menu.addSeparator()
    act = menu.addAction("自定义名称...")
    chosen = menu.exec(tab_widget.mapToGlobal(pos))
    if chosen == act_taobao and view is not None:
        view.load(QUrl(TAOBAO_SWITCH_URL))
        if hasattr(main_window, "_log") and callable(main_window._log):
            main_window._log("[切换标签] %s → 淘宝 %s" % (current, TAOBAO_SWITCH_URL))
        return
    if chosen == act_xianyu and view is not None:
        view.load(QUrl(XIANYU_IM_SWITCH_URL))
        if hasattr(main_window, "_log") and callable(main_window._log):
            main_window._log("[切换标签] %s → 闲鱼 %s" % (current, XIANYU_IM_SWITCH_URL))
        return
    if chosen != act:
        return
    text, ok = QInputDialog.getText(main_window, "自定义名称", "显示名称（留空恢复为默认昵称）：", text=current)
    if not ok:
        return
    custom = (text or "").strip()
    u["custom_name"] = custom
    uid = (u.get("page_unb") or "").strip()
    if uid:
        _update_binding_custom_name(main_window, uid, custom)
    tab_nick = u.get("tab_nick")
    if tab_nick is not None:
        try:
            tab_nick.setText(get_display_name_for_user(main_window, user_index))
        except Exception:
            pass
    if getattr(main_window, "_update_sidebar_user_display", None) and callable(main_window._update_sidebar_user_display):
        try:
            main_window._update_sidebar_user_display()
        except Exception:
            pass


def _get_im_tab_count(main_window):
    """从库读取上次关闭时的店铺标签数量，用于启动时恢复多店铺。"""
    try:
        user_id = _im_current_user_id(main_window)
        if user_id is None:
            return 1
        db = _db_im(main_window)
        if not getattr(db, "get_im_tab_state", None):
            return 1
        raw = db.get_im_tab_state(user_id)
        if not raw:
            return 1
        data = json.loads(raw) if isinstance(raw, str) else {}
        n = int(data.get("tab_count", 1))
        return max(0, min(n, 20))  # 允许 0：用户关闭全部店铺后下次启动仅显示「双击添加店铺」
    except Exception:
        pass
    return 1


def _save_im_tab_count(main_window, count):
    """保存当前店铺标签数量到库，下次启动时恢复。若数量为 0 则同时清除该用户的 IM 店铺缓存，避免下次「添加店铺」时恢复旧标签名。"""
    try:
        user_id = _im_current_user_id(main_window)
        if user_id is None:
            return
        db = _db_im(main_window)
        if not getattr(db, "set_im_tab_state", None):
            return
        db.set_im_tab_state(user_id, json.dumps({"tab_count": max(0, min(count, 20))}, ensure_ascii=False))  # 允许保存 0
        if count == 0 and getattr(db, "clear_im_user_cache_for_user", None):
            db.clear_im_user_cache_for_user(user_id)
    except Exception:
        pass


def _im_tab_disk_dir_from_profile(profile):
    """profile 的持久化目录为 .../user_N/storage，返回 user_N 根目录供整目录删除。"""
    if not profile:
        return None
    try:
        p = profile.persistentStoragePath()
        if not p:
            return None
        return os.path.dirname(os.path.normpath(p))
    except Exception:
        return None


def _purge_data_for_im_tab_close(main_window, close_index):
    """关闭标签前调用：删除库中 tab_N 缓存；若该 QWebEngineProfile 仅被此标签使用则清 Cookie/HTTP 缓存并删除磁盘 user_N（共享 profile 的淘宝等标签不删，避免误伤另一标签）。"""
    users = getattr(main_window, "_im_users", None) or []
    if close_index < 0 or close_index >= len(users):
        return
    u = users[close_index]
    prof = u.get("profile")
    refcount = sum(1 for x in users if x.get("profile") is prof)
    try:
        user_id = _im_current_user_id(main_window)
        db = _db_im(main_window) if user_id is not None else None
        if db and getattr(db, "delete_im_user_cache_tab", None):
            db.delete_im_user_cache_tab(user_id, "tab_%d" % close_index)
    except Exception:
        pass
    if refcount != 1 or prof is None:
        return
    user_data_dir = _im_tab_disk_dir_from_profile(prof)
    view = u.get("view")
    try:
        if view is not None:
            try:
                view.stop()
            except Exception:
                pass
        prof.cookieStore().deleteAllCookies()
    except Exception:
        pass
    try:
        prof.clearHttpCache()
    except Exception:
        pass

    def _rm_disk():
        try:
            if user_data_dir and os.path.isdir(user_data_dir):
                shutil.rmtree(user_data_dir, ignore_errors=True)
        except Exception:
            pass

    QTimer.singleShot(600, _rm_disk)


def _shift_im_tab_unread_after_remove(main_window, removed_index):
    """关闭 removed_index 后，未读字典按下标左移。"""
    d = getattr(main_window, "_im_tab_unread", None)
    if not isinstance(d, dict) or not d:
        return
    new_d = {}
    for old_i, n in d.items():
        try:
            oi = int(old_i)
        except (TypeError, ValueError):
            continue
        if oi == removed_index:
            continue
        ni = oi - 1 if oi > removed_index else oi
        new_d[ni] = n
    main_window._im_tab_unread = new_d


def _load_avatar_into_label(main_window, tab_avatar, avatar_url):
    """异步拉取头像 URL 并设置到 tab_avatar 标签。"""
    if not tab_avatar or not avatar_url:
        return
    try:
        from PyQt6.QtGui import QPixmap
        from PyQt6.QtNetwork import QNetworkAccessManager, QNetworkRequest
        from PyQt6.QtCore import QUrl
        def _on_reply():
            reply = main_window.sender()
            if reply is None:
                return
            try:
                data_bytes = reply.readAll().data()
                if data_bytes and tab_avatar is not None:
                    pix = QPixmap()
                    if pix.loadFromData(data_bytes):
                        pix = pix.scaled(32, 32, Qt.AspectRatioMode.KeepAspectRatioByExpanding, Qt.TransformationMode.SmoothTransformation)
                        tab_avatar.setPixmap(pix)
                        tab_avatar.setText("")
            except Exception:
                pass
            reply.deleteLater()
        if not getattr(main_window, "_tab_avatar_network", None):
            main_window._tab_avatar_network = QNetworkAccessManager(main_window)
        req = QNetworkRequest(QUrl(avatar_url))
        reply = main_window._tab_avatar_network.get(req)
        reply.finished.connect(_on_reply)
    except Exception:
        pass


def _load_user_info_cache(main_window, user_index):
    """打开时先读缓存：从库 im_user_cache 读出昵称/头像，更新该用户的 tab 和 _im_users。"""
    users = getattr(main_window, "_im_users", None)
    if not users or user_index < 0 or user_index >= len(users):
        return
    try:
        user_id = _im_current_user_id(main_window)
        if user_id is None:
            return
        db = _db_im(main_window)
        if not getattr(db, "get_im_user_cache", None):
            return
        sync_key = "tab_%d" % user_index
        data = db.get_im_user_cache(user_id, sync_key)
        if not data:
            return
    except Exception:
        return
    nickname = (data.get("nickname") or "").strip()
    avatar_url = (data.get("avatar_url") or "").strip()
    page_unb = (data.get("uid") or "").strip()
    if not nickname and not avatar_url and not page_unb:
        return
    u = users[user_index]
    if nickname:
        u["nickname"] = nickname
    if avatar_url:
        u["avatar_url"] = avatar_url
    if page_unb:
        u["page_unb"] = page_unb
        # 仅缓存加载：不在此处做「同一 uid 关闭本标签」，避免新双击添加的标签因读到 stale 的 tab_N 缓存（与 tab0 同 uid）被立即关掉导致「双击没反应」
        # 重复 uid 的关闭只保留在页面主动上报 uid 时（_save_user_info_from_page）执行
    tab_nick = u.get("tab_nick")
    tab_widget = u.get("tab_widget")
    tab_avatar = u.get("tab_avatar")
    if page_unb:
        binding = _get_binding_by_uid(main_window, page_unb)
        if binding:
            u["custom_name"] = (binding.get("custom_name") or "").strip()
    if tab_nick is not None:
        try:
            display_name = get_display_name_for_user(main_window, user_index)
            tab_nick.setText(display_name)
            if tab_widget is not None:
                bar = getattr(main_window, "_im_tab_bar", None)
                tab_widget.setFixedWidth(getattr(bar, "TAB_WIDTH", 200) if bar else 200)
        except Exception:
            pass
    if tab_avatar is not None and avatar_url:
        _load_avatar_into_label(main_window, tab_avatar, avatar_url)


def _save_user_info_cache(main_window, user_index):
    """将当前用户的昵称/头像/页面 uid 写入库 im_user_cache。"""
    users = getattr(main_window, "_im_users", None)
    if not users or user_index < 0 or user_index >= len(users):
        return
    u = users[user_index]
    nickname = u.get("nickname") or ""
    avatar_url = u.get("avatar_url") or ""
    page_unb = u.get("page_unb") or ""
    if not nickname and not avatar_url and not page_unb:
        return
    try:
        user_id = _im_current_user_id(main_window)
        if user_id is None:
            return
        db = _db_im(main_window)
        if getattr(db, "set_im_user_cache", None):
            db.set_im_user_cache(user_id, "tab_%d" % user_index, uid=page_unb, nickname=nickname, avatar_url=avatar_url)
    except Exception:
        pass


def _fetch_user_info_once(main_window, user_index, view, retry_count=0):
    """IM 页加载后查昵称/头像（来源：页面内 a[href*=\"personal\"] 里的 div[class*=\"nick--\"]），用回调更新该用户的 tab 和 _im_users。昵称为空时会重试一次。"""
    if not view or not view.page():
        return
    try:
        def _cb(result, mw=main_window, ui=user_index, v=view, retry=retry_count):
            _on_user_info_result(mw, ui, result)
            # 若未取到昵称且尚未重试过，约 2.5s 后再查一次（左侧栏个人资料可能晚于 loadFinished 渲染）
            nickname = ""
            try:
                data = json.loads(result) if isinstance(result, str) and result else {}
                nickname = (data.get("nickname") or "").strip()
            except Exception:
                pass
            if not nickname and retry < 1:
                QTimer.singleShot(2500, lambda: _fetch_user_info_once(mw, ui, v, retry_count=retry + 1))
        view.page().runJavaScript(_JS_GET_CURRENT_USER_INFO_RETURN, _cb)
    except Exception:
        pass


def _on_user_info_result(main_window, user_index, result_str):
    """收到一次查到的昵称/头像/页面 userId 后，更新对应用户的 tab 显示和 _im_users。"""
    try:
        data = json.loads(result_str) if isinstance(result_str, str) and result_str else {}
    except Exception:
        data = {}
    nickname = (data.get("nickname") or "").strip()
    avatar_url = (data.get("avatarUrl") or "").strip()
    page_uid = (data.get("userId") or "").strip()
    users = getattr(main_window, "_im_users", None)
    if not users or user_index < 0 or user_index >= len(users):
        return
    u = users[user_index]
    if nickname:
        u["nickname"] = nickname
    if avatar_url:
        u["avatar_url"] = avatar_url
    if page_uid:
        u["page_unb"] = page_uid  # 与昵称同源的店铺 uid，用于无 cookie unb 时解析当前店铺
        # 同一 uid 禁止占两个标签：若已有其他标签是该 uid，关闭本标签并切到该标签
        _pid = _normalize_uid_for_tab_match(page_uid)
        if _pid:
            for _j in range(len(users)):
                if _j != user_index:
                    _ou = _get_uid_for_im_tab(main_window, _j)
                    if _ou and _ou == _pid:
                        _close = getattr(main_window, "_close_im_tab_and_switch_to", None)
                        if callable(_close):
                            QTimer.singleShot(0, lambda ui=user_index, jj=_j: _close(ui, jj))
                        return
        binding = _get_binding_by_uid(main_window, page_uid)
        if binding:
            u["custom_name"] = (binding.get("custom_name") or "").strip()
    tab_avatar = u.get("tab_avatar")
    tab_nick = u.get("tab_nick")
    tab_widget = u.get("tab_widget")
    if tab_nick is not None:
        try:
            display_name = get_display_name_for_user(main_window, user_index)
            tab_nick.setText(display_name)
            if tab_widget is not None:
                bar = getattr(main_window, "_im_tab_bar", None)
                tab_widget.setFixedWidth(getattr(bar, "TAB_WIDTH", 200) if bar else 200)
        except Exception:
            pass
    if tab_avatar is not None and avatar_url:
        _load_avatar_into_label(main_window, tab_avatar, avatar_url)
    _save_user_info_cache(main_window, user_index)
    if hasattr(main_window, "_update_sidebar_user_display") and callable(main_window._update_sidebar_user_display):
        main_window._update_sidebar_user_display()
    # 仅当本次取到 userId 时刷新本店商品管理，避免无 uid 时刷新导致重复触发
    if page_uid and getattr(main_window, "_on_im_user_info_updated", None) and callable(main_window._on_im_user_info_updated):
        try:
            main_window._on_im_user_info_updated()
        except Exception:
            pass


def _poll_observer_queue(main_window, poll_only_tab=None):
    """从页面读取 __xianyu_log_queue 并打印到终端（及主窗口日志）；遇 process_and_reply 时走队列处理并注入结果。
    poll_only_tab: 若为 (view, tab_index) 则本轮只轮询该 tab（错峰）；否则轮询所有 tab。"""
    def do_poll(view, tab_index=0):
        if not view or not view.page():
            return
        try:
            url = view.url().toString()
            if "goofish.com" not in url:
                return
        except Exception:
            return
        # 主帧 + 同源 iframe 的队列合并；同一次 JS 内顺带读角标 DOM，避免 WS 再 setTimeout 触发一套读 DOM
        tab_shop_uid = _get_uid_for_im_tab(main_window, tab_index)
        tab_shop_uid_js = json.dumps(tab_shop_uid or "")
        js = (
            "(function(){ var tabShopUid=%s; var out = (window.__xianyu_log_queue || []).slice(); window.__xianyu_log_queue = []; "
            "var ifrs = document.querySelectorAll('iframe'); for(var i=0;i<ifrs.length;i++){ try { var w=ifrs[i].contentWindow; var q=w&&w.__xianyu_log_queue; if(q&&q.length){ out=out.concat(q); w.__xianyu_log_queue=[]; } } catch(e){} } "
            "if (tabShopUid && typeof window.__xianyu_read_badge_dom === 'function') { var bd = window.__xianyu_read_badge_dom(tabShopUid); if (bd) out.push(bd); } "
            "return JSON.stringify(out); })();"
        ) % tab_shop_uid_js

        def on_result(val):
            if val is None or (isinstance(val, str) and (not val or val == "null" or val == "[]")):
                return
            try:
                items = json.loads(val) if isinstance(val, str) else val
                if not isinstance(items, list):
                    return
                original_len = len(items)
                if original_len > _IM_QUEUE_MAX_ITEMS_PER_POLL:
                    items = items[:_IM_QUEUE_MAX_ITEMS_PER_POLL]
                # 同一批次内 + 跨批次（TTL 内）对 recv_raw/send_raw 去重，避免多 tab/多次轮询导致刷屏
                _seen_raw_key_in_batch = set()
                _already_logged_raw_in_batch = set()  # 本批内同一 (typ, hash(norm)) 只打一次推送/发送主行，兜底防重复
                _relay_lookup_scheduled = False  # 本批内 request_relay_lookup 只触发一次 DOM 收集，避免主帧+iframe 双推导致卡死
                _dom_badge_seen_in_batch = set()  # (tab_index, uid) 本批内只写一次角标，避免主帧+iframe 多条 dom_badge 卡住 UI
                _batch_lines = []  # 整批日志合并后一次刷界面，减轻卡顿
                for item in items:
                    if not isinstance(item, dict):
                        continue
                    typ = item.get("type") or ""
                    if typ in ("recv_raw", "send_raw"):
                        raw = item.get("raw")
                        if raw is None:
                            raw = ""
                        raw_str = raw if isinstance(raw, str) else str(raw)
                        # 批次内用归一化 raw 做 key，与全局去重一致，避免同批仅 mid/sid 不同也重复打
                        _norm = _normalize_raw_for_log_dedup(raw_str)
                        _key = (typ, item.get("tab_index"), hash(_norm))
                        if _key in _seen_raw_key_in_batch:
                            continue
                        if _raw_log_dedup_should_skip(typ, raw_str):
                            continue
                        _seen_raw_key_in_batch.add(_key)
                    lines_to_print = []
                    if typ == "clear_cache_request":
                        _show_clear_cache_dialog(main_window)
                        continue
                    if typ == "open_relay_block_keywords":
                        _show_relay_block_keywords_dialog(main_window)
                        continue
                    if typ == "request_relay_lookup":
                        if not _relay_lookup_scheduled:
                            _relay_lookup_scheduled = True
                            if main_window and getattr(main_window, "_log", None):
                                main_window._log("[闲鱼-上家反查] 切换会话触发 DOM 收集")
                            QTimer.singleShot(300, lambda v=view, mw=main_window: _collect_item_ids_from_chat_dom_and_inject(v, mw))
                        continue
                    if typ == "delete_shop_item":
                        raw_id = (item.get("my_item_id") or "").strip()
                        from_relay = item.get("from_relay") is True
                        if raw_id:
                            if from_relay:
                                my_item_id = raw_id
                            else:
                                db = _db_im(main_window)
                                info = db.get_title_and_relay_by_item_id(raw_id)
                                my_item_id = (info.get("my_item_id") or "").strip()
                            if my_item_id:
                                def _do_delete_one():
                                    from ui_tab_collected_mgmt import _batch_delete_next
                                    if not main_window._need_cookie():
                                        return
                                    cookie_dict = dict(main_window.cookie_dict) if getattr(main_window, "cookie_dict", None) else {}
                                    webview = getattr(main_window, "_main_webview", None)
                                    # 复用本店商品管理删除：在页面内 fetch，用浏览器 session，避免 Session 过期
                                    _batch_delete_next(main_window, [my_item_id], 0, [], [], cookie_dict=cookie_dict, webview=webview, silent=True)
                                main_window._get_web_cookie_then(_do_delete_one)
                            else:
                                main_window._log("删除商品：未查到本店商品 id（链接 id=%s 可能仅采集未发布）" % raw_id)
                        continue
                    if typ == "sidebar_switch":
                        idx = item.get("index", 0)
                        if isinstance(idx, int) and hasattr(main_window, "main_stack"):
                            stack = getattr(main_window, "main_stack", None)
                            if stack is not None and 0 <= idx < stack.count():
                                stack.setCurrentIndex(idx)
                        continue
                    if typ == "toggle_relay":
                        cid = item.get("collected_item_id")
                        item_id_str = (item.get("item_id") or "").strip()
                        current = item.get("relay_chat", 0)
                        if cid is not None and item_id_str:
                            try:
                                n = _db_im(main_window).set_collected_items_relay_chat([int(cid)], not current)
                                if n:
                                    _inject_relay_info_for_item_id(view, item_id_str, main_window)
                                    main_window._log("转聊已%s" % ("开启" if not current else "关闭"))
                            except Exception as e:
                                main_window._log("设置转聊失败: %s" % (e,))
                        continue
                    if typ == "create_session_result":
                        if getattr(main_window, "_waiting_create_test_result", False):
                            main_window._waiting_create_test_result = False
                            ok = item.get("success", False)
                            cid_val = (item.get("cid") or "").strip()
                            peer = (item.get("peerUserId") or "").strip()
                            iid = (item.get("itemId") or "").strip()
                            if ok:
                                main_window._log("检测会话：可创建 peerUserId=%s itemId=%s cid=%s（商品应在售）" % (peer, iid, cid_val))
                                QMessageBox.information(main_window, "检测会话", "能拿到会话 id (cid)，该链接组合可正常回话，商品应在售。\n\npeerUserId=%s\nitemId=%s\ncid=%s" % (peer, iid, cid_val))
                            else:
                                main_window._log("检测会话：未拿到 cid peerUserId=%s itemId=%s（可能下架或不可聊）" % (peer, iid))
                                QMessageBox.information(main_window, "检测会话", "未拿到会话 id (cid)，该链接组合可能不能回话（商品已下架或不可用）。\n\npeerUserId=%s\nitemId=%s" % (peer, iid))
                        continue
                    if typ == "relay_create_failed":
                        my_item_id = (item.get("myItemId") or "").strip()
                        buyer_cid = (item.get("buyerCid") or "").strip()
                        buyer_sender_id = (item.get("buyerSenderId") or "").strip()
                        my_uid = (item.get("myUid") or "").strip()
                        main_window._log("转聊 create 失败（无 cid/超时），通知买家并下架本店商品 my_item_id=%s" % my_item_id)
                        if buyer_cid and buyer_sender_id:
                            reply_result = {"send": True, "cid": buyer_cid, "senderId": buyer_sender_id, "text": "链接已经下架了", "myUid": my_uid}
                            main_window.inject_pending_result_signal.emit((reply_result, view))
                        if my_item_id:
                            try:
                                from xianyu_browser_helpers import build_downshelf_item_request
                                url, body_str = build_downshelf_item_request(getattr(main_window, "cookie_dict", None) or {}, my_item_id)
                                if url and body_str:
                                    main_window._fetch_downshelf_via_page_fetch(url, body_str, my_item_id, lambda r, iid, *_: main_window._log("转聊 create 失败自动下架: item_id=%s %s" % (iid, "成功" if r.get("success") else r.get("error", "失败"))))
                                else:
                                    main_window._log("转聊 create 失败自动下架: 缺少 Cookie/_m_h5_tk，跳过")
                            except Exception as ex:
                                main_window._log("转聊 create 失败自动下架 异常: %s" % ex)
                        continue
                    if typ == "recv":
                        # 推送有用信息摘要：普通消息从 item/extra 取 → 对方uid(senderId)、商品id(extra.itemId 或 reminderUrl 里 itemId=)、己方uid(selfUserId/myUid)、会话id(cid)、对方ip(extra.clientIp)。
                        # 会话唤起(contentType=8)：full 为 "数字|数字|时间|长度|base64"，base64 解码后 operation.content.sessionArouse.sessionArouseInfo.arouseChatScriptInfo[].argInfo.args 含 session_id、可能 itemId/userId。
                        from_self = item.get("fromSelf", False)
                        direction = "己方" if from_self else "对方"
                        text = (item.get("text") or "").strip()
                        full = (item.get("full") or "").strip()
                        display = full if full else text
                        cid = item.get("cid") or ""
                        sender_id = item.get("senderId") or ""
                        sender_name = (item.get("senderName") or "").strip()
                        extra = item.get("extra") or {}
                        if not isinstance(extra, dict):
                            extra = {}
                        image_url = (item.get("imageUrl") or extra.get("picUrl") or extra.get("imageUrl") or "").strip()
                        if not image_url:
                            image_url = _extract_image_url_from_extra(extra)
                        audio_url = (item.get("audioUrl") or extra.get("audioUrl") or "").strip()
                        if not audio_url:
                            audio_url = _extract_audio_url_from_extra(extra)
                        has_video = _contains_video_url(text or full or str(extra))
                        if image_url and "picUrl" not in extra:
                            extra = dict(extra)
                            extra["picUrl"] = image_url
                        # 对方用户id | 商品id | 自己用户id | 对方ip | 消息正文 | 会话id
                        peer_uid = sender_id if not from_self else ""
                        item_id = extra.get("itemId") or ""
                        self_uid = (item.get("selfUserId") or item.get("myUid") or (extra.get("selfUserId") or extra.get("myUid") or "") or "").strip()
                        if self_uid and "@" in str(self_uid):
                            self_uid = str(self_uid).split("@")[0]
                        if self_uid:
                            _bind_self_uid_to_current_tab(main_window, str(self_uid).strip())
                        peer_ip = "" if from_self else (extra.get("clientIp") or "")
                        _disp_summary = _summarize_370_display_for_log(display or "")
                        msg_preview = _disp_summary if (_disp_summary != (display or "")) else ((display[:120] + ("..." if len(display) > 120 else "")) if display else "")
                        # 对方消息：若 cid/itemId 为空但 extra 有 reminderUrl，先解析补全（listUserMessages 等常不带 cid/itemId）
                        if not from_self and (sender_id or "").strip():
                            _ru = (extra.get("reminderUrl") or "").strip()
                            if _ru and (not (cid or "").strip() or not (item_id or "").strip()):
                                import re
                                _mi = re.search(r"itemId=(\d+)", _ru)
                                _ms = re.search(r"sid=(\d+)", _ru)
                                if _mi and (not (item_id or "").strip()):
                                    item_id = _mi.group(1)
                                if _ms and (not (cid or "").strip()):
                                    cid = _ms.group(1) + "@goofish"
                        # 5 秒内相同 (cid, sender_id, 正文) 只打一次六项/收到/全文/详情，避免同一推送被页面多次入队导致刷屏（加锁防多 tab 并发重复打）
                        import time as _time
                        _now = _time.time()
                        _log_key = (cid or "-", sender_id or "-", (display or "")[:80])
                        with _recv_log_dedup_lock:
                            _cache = getattr(main_window, "_recv_log_dedup", [])
                            _cache = [(k, t) for k, t in _cache if _now - t < 5]
                            _skip_recv_log = any(k == _log_key for k, t in _cache)
                            if not _skip_recv_log:
                                _cache.append((_log_key, _now))
                            main_window._recv_log_dedup = _cache[-200:]
                        if not _skip_recv_log:
                            lines_to_print.append("[闲鱼-六项] 对方uid=%s | 商品id=%s | 己方uid=%s | 对方ip=%s | 正文=%s | 会话id=%s" % (peer_uid or "-", item_id or "-", self_uid or "-", peer_ip or "-", msg_preview, cid or "-"))
                        # 对方消息且带 IP：IP9 解析城市并注入页面，供顶栏「来自XX城市」展示
                        if not from_self and (sender_id or "").strip() and (peer_ip or "").strip():
                            city = _ip_to_city(peer_ip)
                            if city:
                                js = "try{ window.__xianyu_peer_city = window.__xianyu_peer_city || {}; window.__xianyu_peer_city[" + json.dumps(sender_id) + "] = " + json.dumps(city) + "; } catch(e){}"
                                view.page().runJavaScript(js, lambda _: None)
                        # 收到 id：查库调取标题并显示（先查自己 id 再查上家 id，一套逻辑）
                        if (item_id or "").strip() and not str(item_id or "").startswith("auto_"):
                            _inject_relay_info_for_item_id(view, str(item_id).strip(), main_window)
                        if not _skip_recv_log:
                            _recv_disp = _summarize_370_display_for_log(display or "")
                            if _recv_disp == (display or ""):
                                _recv_disp = (display[:200] + ("..." if len(display) > 200 else "")) if display else ""
                            line = "[闲鱼-收到] %s | %s | %s | cid=%s | senderId=%s" % (direction, sender_name or "-", _recv_disp, cid, sender_id)
                            lines_to_print.append(line)
                            # 从 full 解析会话唤起(进店)等：打出 session_id / 商品id / 来访者
                            if full and len(full) > 100:
                                arouse = _parse_session_arouse_from_full(full)
                                if arouse.get("session_id") or arouse.get("item_id") or arouse.get("user_id"):
                                    parts_arouse = ["[闲鱼-进店/会话唤起]"]
                                    if arouse.get("session_id"):
                                        parts_arouse.append("session_id=%s" % arouse["session_id"])
                                    if arouse.get("item_id"):
                                        parts_arouse.append("商品id=%s" % arouse["item_id"])
                                    if arouse.get("user_id"):
                                        parts_arouse.append("来访者uid=%s" % arouse["user_id"])
                                    lines_to_print.append(" ".join(parts_arouse))
                            if full and len(full) > 200:
                                _full_summary = _summarize_370_display_for_log(full)
                                lines_to_print.append("[闲鱼-收到-全文] %s" % (_full_summary if _full_summary != full else (full[:1500] + ("..." if len(full) > 1500 else ""))))
                            if isinstance(extra, dict) and extra:
                                parts = []
                                for k, v in extra.items():
                                    if v is None: continue
                                    s = str(v).strip()
                                    if len(s) > 300:
                                        s = s[:300] + "..."
                                    parts.append("%s: %s" % (k, s))
                                if parts:
                                    lines_to_print.append("[闲鱼-收到-详情] %s" % " | ".join(parts))
                        # 解析过的消息入库，并关联到最近一条未关联的原始推送
                        try:
                            db = _db_im(main_window)
                            parsed = {
                                'peer_uid': peer_uid or '', 'item_id': item_id or '', 'self_uid': self_uid or '',
                                'peer_ip': peer_ip or '', 'msg_preview': msg_preview, 'cid': cid or '',
                                'from_self': from_self, 'sender_id': sender_id, 'sender_name': sender_name or '',
                                'text': text, 'full': full, 'extra': extra
                            }
                            raw_id = db.get_latest_unlinked_raw_id('recv_raw')
                            db.insert_push_message(parsed_message=json.dumps(parsed, ensure_ascii=False), biz_type='recv', raw_id=raw_id)
                        except Exception:
                            pass
                        # 对方消息落库与转聊同频：仅在四元齐备且去重通过、准备调 handler 时落库（见下方 _run_then_inject_recv 内），此处不落库，避免重复
                        # 己方发出不在此落库：唯一数据源为 typ=='send'（WS 拦截 sendByReceiverScope 时推的那一次），避免与 recv/process_and_reply/sent_by_me 重复
                        # 己方回显：统一以回显为发出消息落库标准，用 messageId 去重，只落一条
                        if from_self and (self_uid or "").strip():
                            _reply_text = (text or "").strip()
                            if not _reply_text and (image_url or audio_url or has_video):
                                _reply_text = (image_url and "[图片]" or (audio_url and "[语音]" or "[视频]") or "").strip()
                            if _reply_text:
                                try:
                                    _msg_id = (extra.get("messageId") or "").strip()
                                    if not _msg_id and isinstance(extra.get("extJson"), str):
                                        try:
                                            _ej = json.loads(extra.get("extJson") or "{}")
                                            _msg_id = (_ej.get("messageId") or _ej.get("msgId") or "").strip()
                                        except Exception:
                                            pass
                                    if not _msg_id and isinstance(extra.get("bizTag"), str):
                                        try:
                                            _bt = json.loads(extra.get("bizTag") or "{}")
                                            _msg_id = (_bt.get("messageId") or _bt.get("msgId") or "").strip()
                                        except Exception:
                                            pass
                                    _user_id = _im_current_user_id(main_window)
                                    _db = _db_im(main_window)
                                    if _user_id is not None:
                                        _peer_uid = _get_recent_customer_uid_cached(_db, _user_id, (self_uid or "").strip())
                                        if (_peer_uid or "").strip():
                                            _payload_echo = {"senderId": _peer_uid.strip(), "myUid": (self_uid or "").strip(), "cid": (item.get("cid") or "").strip(), "itemId": (item_id or "").strip(), "reminderUrl": ((extra or {}).get("reminderUrl") or "").strip(), "messageId": _msg_id}
                                            _persist_im_outgoing(main_window, tab_index, _payload_echo, _reply_text)
                                except Exception:
                                    pass
                        # ---------- 上家回复单独判断（仅此一条，无备用）----------
                        # 上家消息只要包含 商品 id 和 正文：用 (发送者 id, 商品 id) 查与我们的对应关系 get_my_item_id_by_source，
                        # 查到则查客户会话并把该条正文转发给客户。去重时若有 messageId 则按条去重，避免同文不同条被误判。
                        if not from_self and (sender_id or "").strip() and (item_id or "").strip() and ((text or "").strip() or image_url or audio_url or has_video) and (text or "").strip() != XIANYU_SYSTEM_MSG_IGNORE:
                            try:
                                _my_item_id = _get_my_item_id_by_source_cached(_db_im(main_window), sender_id, item_id)
                            except Exception:
                                _my_item_id = ""
                            _sup_msg_id = (extra.get("messageId") or "").strip()
                            if not _sup_msg_id and isinstance(extra.get("extJson"), str):
                                try:
                                    _ej = json.loads(extra.get("extJson") or "{}")
                                    _sup_msg_id = (_ej.get("messageId") or _ej.get("msgId") or "").strip()
                                except Exception:
                                    pass
                            if not _sup_msg_id and isinstance(extra.get("bizTag"), str):
                                try:
                                    _bt = json.loads(extra.get("bizTag") or "{}")
                                    _sup_msg_id = (_bt.get("messageId") or _bt.get("msgId") or "").strip()
                                except Exception:
                                    pass
                            if _my_item_id:
                                # 沿用落库逻辑：不再做一次去重判断，直接落库后转聊；仅登记已处理供四元路径避免重复注入
                                _supplier_reply_mark_handled(sender_id, item_id, text or "", _sup_msg_id)
                                try:
                                    from loguru import logger
                                    _preview = (text or "").strip()[:120] or "(无正文)"
                                    logger.info("[闲鱼-转聊] 上家回复 识别: 发送者=%s 商品=%s 正文=%s 将落库并转聊给客户" % (sender_id, item_id, _preview + ("..." if len((text or "").strip()) > 120 else "")))
                                    logger.info("[闲鱼-转聊] 上家回复 step6c self_uid 来源: item.selfUserId=%s item.myUid=%s 最终 self_uid=%s" % (item.get("selfUserId"), item.get("myUid"), self_uid or "(空)"))
                                except Exception:
                                    pass
                                _payload_supplier = {
                                    "text": text or (image_url and "[图片]" or (audio_url and "[语音]" or (has_video and "[视频]" or ""))), "full": full, "cid": cid or "", "senderId": sender_id, "itemId": item_id,
                                    "senderName": sender_name or "", "fromSelf": False,
                                    "myUid": self_uid or "", "reminderUrl": (extra.get("reminderUrl") or "").strip(),
                                    "extra": dict(extra) if isinstance(extra, dict) else {}, "imageUrl": image_url, "audioUrl": audio_url,
                                    "messageId": _sup_msg_id or "",
                                }
                                # 多账号时：仅在与消息己方 uid 一致的 tab 内处理上家回复转发，避免用错 view 注入
                                _sup_my = (_payload_supplier.get("myUid") or "").strip()
                                if "@" in _sup_my:
                                    _sup_my = _sup_my.split("@")[0].strip()
                                _users_sup = getattr(main_window, "_im_users", None) or []
                                _tab_uid_sup = ""
                                if _users_sup and 0 <= tab_index < len(_users_sup):
                                    _u_sup = _users_sup[tab_index] if isinstance(_users_sup[tab_index], dict) else {}
                                    _tab_uid_sup = (_u_sup.get("page_unb") or (_u_sup.get("cookie_dict") or {}).get("unb") or "").strip()
                                    if "@" in _tab_uid_sup:
                                        _tab_uid_sup = _tab_uid_sup.split("@")[0].strip()
                                if _sup_my and _tab_uid_sup and _sup_my != _tab_uid_sup:
                                    try:
                                        from loguru import logger
                                        logger.info("[闲鱼-转聊] 上家回复跳过本 tab：消息己方 uid=%s 与当前 tab uid=%s 不一致" % (_sup_my, _tab_uid_sup))
                                    except Exception:
                                        pass
                                    continue
                                else:

                                    def _run_supplier_reply_then_inject():
                                        import asyncio
                                        from browser_message_handler import process_message_and_get_reply

                                        def _do_relay_after_persist():
                                            """落库成功后的同一分支：执行转聊（handler + 注入）"""
                                            try:
                                                from loguru import logger
                                                logger.info("[闲鱼-转聊] 上家回复 落库成功回调 开始 handler senderId=%s itemId=%s" % (_payload_supplier.get("senderId"), _payload_supplier.get("itemId")))
                                            except Exception:
                                                pass
                                            _users_im = getattr(main_window, "_im_users", None) or []
                                            _cookie_dict = (_users_im[tab_index].get("cookie_dict") or {}) if (0 <= tab_index < len(_users_im)) else None
                                            _loop = asyncio.new_event_loop()
                                            asyncio.set_event_loop(_loop)
                                            try:
                                                result = _loop.run_until_complete(process_message_and_get_reply(_payload_supplier, db=_db_im(main_window), im_cookie_dict=_cookie_dict))
                                                try:
                                                    from loguru import logger
                                                    if result and isinstance(result, dict):
                                                        logger.info("[闲鱼-转聊] 上家回复 handler 返回 keys=%s send=%s relay=%s" % (list(result.keys()), result.get("send"), result.get("relay")))
                                                        if result.get("relay"):
                                                            logger.info("[闲鱼-转聊] step5d handler 返回 relay=True，即将 emit 注入页面")
                                                        if result.get("send"):
                                                            _relay_text = (result.get("text") or "").strip()
                                                            logger.info("[闲鱼-转聊] 转聊结果 具体内容: %s | 已注入页面，待前端发送给客户 cid=%s senderId=%s" % (_relay_text[:500] or "(空)", result.get("cid"), result.get("senderId")))
                                                            logger.info("[闲鱼-转聊] step5d handler 返回 send=True cid=%s senderId=%s 即将 emit 注入页面" % (result.get("cid"), result.get("senderId")))
                                                        main_window.inject_pending_result_signal.emit((result, view))
                                                        logger.info("[闲鱼-转聊] 上家回复 inject_pending_result_signal.emit 已调用")
                                                    else:
                                                        logger.warning("[闲鱼-转聊] 上家回复 handler 返回空或非 dict result=%s" % (type(result).__name__,))
                                                except Exception as le:
                                                    from loguru import logger
                                                    logger.warning("[闲鱼-转聊] 上家回复 打日志/emit 异常: %s" % (le,))
                                            except Exception as e:
                                                try:
                                                    import traceback
                                                    from loguru import logger
                                                    logger.warning("[闲鱼-上家回复转发-异常] %s\n%s" % (e, traceback.format_exc()))
                                                except Exception:
                                                    pass
                                            finally:
                                                _loop.close()

                                        # 上家回复：先落库，落库成功后再在同一分支执行转聊。角标只显示服务器推送的未读数，不做本地 +1
                                        try:
                                            main_window._relay_after_persist_callback = _do_relay_after_persist
                                            _persist_im_incoming(main_window, tab_index, _payload_supplier, on_persist_done=_do_relay_after_persist)
                                        except Exception:
                                            pass

                                    # 上家发语音：先用百度 ASR 转文字写入 extra.voiceTranscript，handler 才能转发给客户
                                    _audio_url = (audio_url or "").strip()
                                    _has_transcript = bool(((extra or {}).get("voiceTranscript") or "").strip())
                                    if _audio_url and not _has_transcript:
                                        def _do_baidu_supplier():
                                            try:
                                                from baidu_asr import voice_to_text_baidu
                                                result = voice_to_text_baidu(_audio_url, timeout=15.0)
                                                if result and isinstance(result, str) and result.strip():
                                                    ex = _payload_supplier.get("extra") or {}
                                                    if not isinstance(ex, dict):
                                                        ex = {}
                                                    _payload_supplier["extra"] = dict(ex)
                                                    _payload_supplier["extra"]["voiceTranscript"] = result.strip()
                                            except Exception:
                                                pass
                                            QTimer.singleShot(0, _run_supplier_reply_then_inject)

                                        threading.Thread(target=_do_baidu_supplier, daemon=True).start()
                                    else:
                                        QTimer.singleShot(0, _run_supplier_reply_then_inject)
                                    continue  # 已按上家回复处理，不再走下方四元逻辑
                        # 对方消息且 recv 已带齐四元（cid/senderId/itemId/messageId）时，直接当作转发条件，走与 process_and_reply 相同的处理（客户咨询）
                        if not from_self and (sender_id or "").strip() and (item_id or "").strip() and ((text or "").strip() or image_url or audio_url or has_video):
                            if not (cid or "").strip():
                                try:
                                    from loguru import logger
                                    logger.info("[闲鱼-转聊] 客户消息未转聊，原因：cid 为空，无法调用 handler | 正文=%s senderId=%s itemId=%s" % ((text or "")[:40], sender_id, item_id))
                                except Exception:
                                    pass
                        if not from_self and (cid or "").strip() and (sender_id or "").strip() and (item_id or "").strip():
                            message_id = (extra.get("messageId") or "").strip()
                            if not message_id and isinstance(extra.get("extJson"), str):
                                try:
                                    _ej = json.loads(extra.get("extJson") or "{}")
                                    message_id = (_ej.get("messageId") or _ej.get("msgId") or "").strip()
                                except Exception:
                                    pass
                            if not message_id and isinstance(extra.get("bizTag"), str):
                                try:
                                    _bt = json.loads(extra.get("bizTag") or "{}")
                                    message_id = (_bt.get("messageId") or _bt.get("msgId") or "").strip()
                                except Exception:
                                    pass
                            if not message_id or len(message_id) != 32 or not all(c in "0123456789abcdefABCDEF" for c in message_id):
                                try:
                                    from loguru import logger
                                    logger.info("[闲鱼-转聊] 客户消息未转聊，原因：messageId 不符合32位hex | messageId=%s 正文=%s" % (message_id or "(空)", (text or "")[:40]))
                                except Exception:
                                    pass
                            elif message_id and len(message_id) == 32 and all(c in "0123456789abcdefABCDEF" for c in message_id):
                                # 上家回复可能先走上家回复路径已注入，四元路径不再重复调用 handler，避免同一条转发两次/多次（只读检查，不写去重表）
                                try:
                                    _my_item_sup = _get_my_item_id_by_source_cached(_db_im(main_window), sender_id, item_id)
                                    if _my_item_sup and _supplier_reply_already_forwarded(sender_id, item_id, text or "", message_id):
                                        continue
                                except Exception:
                                    pass
                                if not _is_likely_user_text_message(extra) and not image_url and not audio_url and not has_video:
                                    try:
                                        from loguru import logger
                                        logger.info("[闲鱼-转聊] 客户消息未转聊，原因：非用户普通文本（卡片/系统任务等） | 正文=%s" % ((text or "")[:40],))
                                    except Exception:
                                        pass
                                    continue  # 非用户普通文本且非图片且非语音且非视频（卡片/系统任务等），不转聊
                                if (text or "").strip() == XIANYU_SYSTEM_MSG_IGNORE:
                                    try:
                                        from loguru import logger
                                        logger.info("[闲鱼-转聊] 客户消息未转聊，原因：系统固定文案 | 正文=%s" % ((text or "")[:40],))
                                    except Exception:
                                        pass
                                    continue  # 系统固定文案，不转聊不自动回复
                                # 语音消息但无 audio_url 时跳过，让 process_and_reply（含 audioUrl）处理，避免百度 ASR 无法调用
                                if ((text or "").strip() == "[语音]" or (text or "").strip() == "[ 语音 ]") and not (audio_url or "").strip():
                                    try:
                                        from loguru import logger
                                        logger.info("[闲鱼-转聊] 客户消息未转聊，原因：语音消息无 audioUrl，等待含 audioUrl 推送再处理")
                                    except Exception:
                                        pass
                                    continue  # 语音无 audioUrl 时跳过，让 process_and_reply 含 audioUrl 再处理
                                if _recv_dedup_should_skip(cid, message_id, "recv四元"):
                                    continue  # 同一条消息（推送+listUserMessages）只处理一次，避免重复转聊；日志在去重函数内已打
                                # 对方头像：从 item/extra 提取，供落库与转聊使用（闲鱼推送/列表可能带 senderAvatar、avatarUrl、senderHeadUrl、headUrl 等）
                                _peer_avatar = (item.get("senderAvatar") or item.get("avatarUrl") or item.get("senderHeadUrl") or item.get("headUrl") or item.get("avatar") or extra.get("senderAvatar") or extra.get("avatarUrl") or extra.get("senderHeadUrl") or extra.get("headUrl") or extra.get("avatar") or "").strip()
                                payload = {
                                    "text": text or (image_url and "[图片]" or (has_video and "[视频]" or "")), "full": full, "cid": cid, "senderId": sender_id, "itemId": item_id,
                                    "messageId": message_id, "senderName": sender_name or "", "fromSelf": False,
                                    "myUid": self_uid or "", "reminderUrl": (extra.get("reminderUrl") or "").strip(),
                                    "extra": extra, "imageUrl": image_url, "audioUrl": audio_url,
                                    "senderAvatar": _peer_avatar, "avatarUrl": _peer_avatar,
                                }
                                # 语音消息需 rawMessageId (.PNM) 供 API 转文字；优先从 item 取，否则从 full 解析
                                raw_msg_id = (item.get("rawMessageId") or "").strip()
                                if not raw_msg_id and audio_url and full:
                                    import re
                                    m = re.search(r"(\d+\.PNM)", full, re.I)
                                    if m:
                                        raw_msg_id = m.group(1).strip()
                                if raw_msg_id:
                                    payload["rawMessageId"] = raw_msg_id
                                try:
                                    from loguru import logger
                                    logger.info("[闲鱼-转聊] 收集到四元齐备 cid=%s senderId=%s itemId=%s messageId=%s 正文=%s，准备调用 handler" % (cid, sender_id, item_id, message_id, (text or "")[:60] + ("..." if len(text or "") > 60 else "")))
                                except Exception:
                                    pass
                                # 多账号时：仅在与消息己方 uid 一致的 tab 内处理转聊，避免用 A 账号的 view 注入导致用 A 的 cid 发 B 的转聊（ILLEGAL_ITEM）
                                msg_my_uid = (payload.get("myUid") or (self_uid or "")).strip()
                                if "@" in msg_my_uid:
                                    msg_my_uid = msg_my_uid.split("@")[0].strip()
                                _users = getattr(main_window, "_im_users", None) or []
                                _tab_uid = ""
                                if _users and 0 <= tab_index < len(_users):
                                    _u = _users[tab_index] if isinstance(_users[tab_index], dict) else {}
                                    _tab_uid = (_u.get("page_unb") or (_u.get("cookie_dict") or {}).get("unb") or "").strip()
                                    if "@" in _tab_uid:
                                        _tab_uid = _tab_uid.split("@")[0].strip()
                                if msg_my_uid and _tab_uid and msg_my_uid != _tab_uid:
                                    try:
                                        from loguru import logger
                                        logger.info("[闲鱼-转聊] recv 跳过本 tab：消息己方 uid=%s 与当前 tab uid=%s 不一致，避免用错 view 注入" % (msg_my_uid, _tab_uid))
                                    except Exception:
                                        pass
                                    continue

                                def _run_then_inject_recv():
                                    import asyncio
                                    from browser_message_handler import process_message_and_get_reply
                                    # 落库对方消息；角标只显示服务器推送的未读数，不做本地 +1
                                    try:
                                        _persist_im_incoming(main_window, tab_index, payload)
                                    except Exception as _e:
                                        try:
                                            from loguru import logger
                                            logger.warning("[闲鱼-角标] recv 四元 未读更新前异常: %s" % _e)
                                        except Exception:
                                            pass
                                    _users_im = getattr(main_window, "_im_users", None) or []
                                    _cookie_dict = (_users_im[tab_index].get("cookie_dict") or {}) if (0 <= tab_index < len(_users_im)) else None
                                    _loop = asyncio.new_event_loop()
                                    asyncio.set_event_loop(_loop)
                                    try:
                                        result = _loop.run_until_complete(process_message_and_get_reply(payload, db=_db_im(main_window), im_cookie_dict=_cookie_dict))
                                        if result and isinstance(result, dict):
                                            if result.get("relay"):
                                                try:
                                                    from loguru import logger
                                                    logger.info("[闲鱼-转聊] step5d handler 返回 relay=True，即将 emit 注入页面")
                                                except Exception:
                                                    pass
                                            # 己方发出统一以回显落库，此处不再落库
                                            main_window.inject_pending_result_signal.emit((result, view))
                                    except Exception as e:
                                        try:
                                            import traceback
                                            from loguru import logger
                                            logger.warning("[闲鱼-recv转发-异常] %s\n%s" % (e, traceback.format_exc()))
                                        except Exception:
                                            pass
                                    finally:
                                        _loop.close()

                                # 语音消息：使用百度短语音识别 转文字（直接支持 amr，无需 ffmpeg），再调 handler
                                def _start_handler():
                                    import threading
                                    threading.Thread(target=_run_then_inject_recv, daemon=True).start()

                                def _voice_log(msg):
                                    try:
                                        from loguru import logger
                                        logger.info("[语音转文字] %s" % msg)
                                    except Exception:
                                        pass

                                if audio_url:
                                    def _do_baidu():
                                        try:
                                            _voice_log("步骤1: 检测到语音消息，使用百度转文字")
                                            from baidu_asr import voice_to_text_baidu
                                            result = voice_to_text_baidu(audio_url, timeout=15.0)
                                            if result and isinstance(result, str) and result.strip():
                                                ex = payload.get("extra") or {}
                                                if not isinstance(ex, dict):
                                                    ex = {}
                                                payload["extra"] = dict(ex)
                                                payload["extra"]["voiceTranscript"] = result.strip()
                                                _voice_log("步骤2: 百度转写成功 voiceTranscript=%s" % (result.strip()[:50] + ("..." if len(result.strip()) > 50 else "")))
                                            else:
                                                _voice_log("步骤2: 百度转写失败或无文本")
                                        except Exception as e:
                                            _voice_log("步骤2: 百度转写异常 %s" % str(e))
                                        _start_handler()

                                    import threading
                                    threading.Thread(target=_do_baidu, daemon=True).start()
                                    return
                                _start_handler()
                    elif typ == "send":
                        text = (item.get("text") or "").strip()
                        cid = item.get("cid") or ""
                        line = "[闲鱼-发出] %s | cid=%s" % (text[:80], cid)
                        lines_to_print.append(line)
                        try:
                            db = _db_im(main_window)
                            raw_id = db.get_latest_unlinked_raw_id('send_raw')
                            db.insert_push_message(parsed_message=json.dumps(item, ensure_ascii=False), biz_type='send', raw_id=raw_id)
                        except Exception:
                            pass
                        # 己方发出统一以回显落库，typ=='send' 不再落库
                        if text and item.get("senderId"):
                            pass
                    elif typ == "session_sync":
                        # 角标只由 dom_badge 写入，此处不再写角标
                        pass
                    elif typ == "dom_badge":
                        # dom_badge 来自当前轮询的该 tab 页面，直接用该 tab_index 写角标；不写终端日志，避免轮询刷屏
                        _uid = (item.get("uid") or "").strip()
                        _count = item.get("count")
                        _no_element = item.get("noElement") is True
                        _source = item.get("source") or ""
                        _badge_key = (tab_index, _uid or "")
                        if _badge_key in _dom_badge_seen_in_batch:
                            continue
                        _dom_badge_seen_in_batch.add(_badge_key)
                        if _no_element or (_count is None and not _source) or _count is None:
                            continue
                        _ti = tab_index
                        if _uid:
                            _users = getattr(main_window, "_im_users", None) or []
                            if isinstance(_users, list) and 0 <= _ti < len(_users):
                                _u = _users[_ti]
                                if isinstance(_u, dict):
                                    _u["page_unb"] = _uid
                                    _cd = _u.get("cookie_dict")
                                    if _cd is not None:
                                        _cd["unb"] = _uid
                        try:
                            _set_im_tab_unread(main_window, _ti, int(_count))
                        except Exception as _e:
                            try:
                                from loguru import logger
                                logger.warning("[闲鱼-角标] 写入未读失败 tab_index=%s %s" % (_ti, _e))
                            except Exception:
                                pass
                    elif typ == "recv_raw":
                        raw = item.get("raw") or ""
                        if isinstance(raw, str):
                            if len(raw) < 250 and '"code":200' in raw and (
                                "server-timestamp" in raw or ("headers" in raw and "mid" in raw)
                            ):
                                lines_to_print.append("[闲鱼-推送-监控] recv_raw 按心跳处理并跳过 长度=%d tab=%s" % (len(raw), tab_index))
                                now_ts = time.time()
                                prev_ts = _last_keepalive_time.get(tab_index)
                                delta_s = int(now_ts - prev_ts) if prev_ts is not None else None
                                _last_keepalive_time[tab_index] = now_ts
                                # 节流：同一 tab 保活日志间隔内只打一条，避免刷屏
                                do_log = (KEEPALIVE_LOG_INTERVAL <= 0 or
                                          (now_ts - (_last_keepalive_log_time.get(tab_index) or 0)) >= KEEPALIVE_LOG_INTERVAL)
                                if do_log:
                                    _last_keepalive_log_time[tab_index] = now_ts
                                    lines_to_print.append("[闲鱼-心跳-收到] %s" % (raw[:500] if len(raw) > 500 else raw))
                                    lines_to_print.append("[闲鱼-保活] 时间=%s tab=%s 类型=推送 长度=%d 距上次=%ss" % (
                                        time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now_ts)), tab_index, len(raw),
                                        delta_s if delta_s is not None else "-"))
                                try:
                                    _db_im(main_window).insert_push_message(raw_message=raw, biz_type='recv_raw')
                                except Exception:
                                    pass
                                continue
                            # 列表推送（含未读）不参与去重，确保未读条数一定会被打印
                            _is_list_push = False
                            try:
                                if len(raw) > 100:
                                    _pre = json.loads(raw)
                                    _body = _pre.get("body") if isinstance(_pre, dict) else None
                                    if isinstance(_body, dict) and _body.get("userMessageModels") is not None:
                                        _is_list_push = True
                            except Exception:
                                pass
                            if not _is_list_push:
                                if _raw_log_dedup_should_skip("recv_raw", raw):
                                    lines_to_print.append("[闲鱼-推送-监控] recv_raw 去重跳过 长度=%d tab=%s" % (len(raw), tab_index))
                                    continue
                            _log_key = ("recv_raw", hash(_normalize_raw_for_log_dedup(raw)))
                            if _log_key not in _already_logged_raw_in_batch:
                                _already_logged_raw_in_batch.add(_log_key)
                                lines_to_print.append("[闲鱼-推送] 长度=%d" % len(raw))
                            try:
                                parsed = json.loads(raw)
                                code = parsed.get("code")
                                body = parsed.get("body")
                                # 监控：每条解析后的推送打一行，便于确认是否收到列表/未读
                                try:
                                    _b = body if isinstance(body, dict) else {}
                                    _um = _b.get("userMessageModels")
                                    _um_len = len(_um) if isinstance(_um, list) else ("有" if _um is not None else "无")
                                    _tu = _b.get("totalUnread")
                                    _uc = _b.get("unreadCount")
                                    _u = _b.get("unread")
                                    _keys = ",".join(sorted(_b.keys())[:20]) if _b else "-"
                                    lines_to_print.append("[闲鱼-推送-监控] 解析 code=%s body_keys=%s totalUnread=%s unreadCount=%s unread=%s userMessageModels=%s" % (code, _keys, _tu, _uc, _u, _um_len))
                                except Exception:
                                    pass
                                # 已读单独推送：反写状态到 im_messages（对方已读我们发的消息）
                                if ("MessageStatus" in raw or "readStatus" in raw or '"read"' in raw) and body is not None:
                                    lines_to_print.append("[闲鱼-已读] 收到已读")
                                    _msg_ids = []
                                    def _collect_id(v):
                                        if isinstance(v, str) and (v or "").strip():
                                            _msg_ids.append((v or "").strip())
                                        elif isinstance(v, dict) and (v.get("messageId") or v.get("msgId") or "").strip():
                                            _msg_ids.append((v.get("messageId") or v.get("msgId") or "").strip())
                                        elif isinstance(v, (list, tuple)):
                                            for u in v:
                                                _collect_id(u)
                                    if isinstance(body, list):
                                        for x in body:
                                            _collect_id(x)
                                    elif isinstance(body, dict):
                                        _arr = body.get("messageIds") or body.get("body") or body.get("messageIdList")
                                        if isinstance(_arr, list):
                                            for x in _arr:
                                                _collect_id(x)
                                        elif isinstance(body.get("messageId"), str) and (body.get("messageId") or "").strip():
                                            _msg_ids.append((body.get("messageId") or "").strip())
                                    if _msg_ids:
                                        try:
                                            db_im = _db_im(main_window)
                                            if getattr(db_im, "update_im_message_read_status", None):
                                                n = db_im.update_im_message_read_status(_msg_ids, read_by_peer=True)
                                                if n:
                                                    lines_to_print.append("[闲鱼-已读] 反写 %d 条" % n)
                                                elif n == 0:
                                                    lines_to_print.append("[闲鱼-已读] 反写 0 条")
                                        except Exception:
                                            pass
                                if code is not None and code != 200:
                                    body = body or {}
                                    reason = (body.get("reason") or "") if isinstance(body, dict) else str(body)[:200]
                                    lines_to_print.append("[闲鱼-推送-错误] code=%s reason=%s" % (code, reason))
                                # 点击会话/收到推送：若为 listUserMessages 响应，从 body 提取所有商品 id，查库并注入标题；并从列表里提取对方头像/昵称回写 im_customers
                                elif code == 200:
                                    body = body if body is not None else {}
                                    if isinstance(body, dict) and body.get("userMessageModels"):
                                        _models = body.get("userMessageModels") or []
                                        _n = len(_models) if isinstance(_models, list) else 0
                                        # 未读条数：body 顶层或各会话 message.summary.unread 汇总（与 session.sync 结构一致）
                                        _total_unread = None
                                        if isinstance(body, dict):
                                            _total_unread = body.get("totalUnread")
                                            if _total_unread is None:
                                                _total_unread = body.get("unreadCount")
                                            if _total_unread is None:
                                                _total_unread = body.get("unread")
                                        if _total_unread is None and _models:
                                            _sum = 0
                                            _sum_red = 0
                                            for _m in _models:
                                                if not _m or not isinstance(_m, dict):
                                                    continue
                                                _msg = _m.get("message")
                                                _summary = (_msg.get("summary") or {}) if isinstance(_msg, dict) else {}
                                                _u = _summary.get("unread")
                                                if _u is not None:
                                                    try:
                                                        _sum += int(_u)
                                                    except (TypeError, ValueError):
                                                        pass
                                                rp = _m.get("redPoint")
                                                if rp is None and isinstance(_msg, dict):
                                                    rp = _msg.get("redPoint")
                                                if rp is not None:
                                                    try:
                                                        _sum_red += int(rp)
                                                    except (TypeError, ValueError):
                                                        pass
                                                if _u is None:
                                                    _u = _m.get("unreadCount") if _m.get("unreadCount") is not None else _m.get("unread")
                                                    if _u is not None:
                                                        try:
                                                            _sum += int(_u)
                                                        except (TypeError, ValueError):
                                                            pass
                                            _sum = _sum if _sum > 0 else (_sum_red if _sum_red > 0 else 0)
                                            _total_unread = _sum
                                        # 角标只由 dom_badge 写入，此处只打日志不写角标
                                        if _total_unread is not None:
                                            lines_to_print.append("[闲鱼-列表推送] code=200 条数=%d 未读共=%s（角标由 dom_badge 写）" % (_n, _total_unread))
                                        else:
                                            lines_to_print.append("[闲鱼-列表推送] code=200 条数=%d" % _n)
                                            lines_to_print.append("[闲鱼-推送-监控] 全部未读 a 未解析到(无 totalUnread/unreadCount/unread 或 message.summary.unread 汇总)")
                                        # 反查仅由「切换会话」触发 DOM 收集后再查库，推送不再触发反查
                                        # 列表推送里通常带对方头像/昵称，按 customer_uid 回写 im_customers（跳过己方 uid）
                                        try:
                                            _user_id = _im_current_user_id(main_window)
                                            _db = _db_im(main_window)
                                            _my_uid = ""
                                            if tab_index >= 0 and tab_index < len(getattr(main_window, "_im_users", None) or []):
                                                _u = (main_window._im_users or [])[tab_index]
                                                if isinstance(_u, dict):
                                                    _my_uid = (_u.get("page_unb") or (_u.get("cookie_dict") or {}).get("unb") or "").strip()
                                            if _user_id is not None and getattr(_db, "ensure_im_customer", None):
                                                for _m in (body.get("userMessageModels") or []):
                                                    if not _m or not isinstance(_m, dict):
                                                        continue
                                                    _ext = (_m.get("message") or {}).get("extension") if isinstance(_m.get("message"), dict) else (_m.get("extension") or {})
                                                    if not isinstance(_ext, dict):
                                                        _ext = {}
                                                    _ru = (_ext.get("reminderUrl") or "").strip()
                                                    _uid = (_m.get("senderId") or _m.get("peerUserId") or _ext.get("senderUserId") or "").strip()
                                                    if not _uid and _ru:
                                                        import re
                                                        _mo = re.search(r"peerUserId=(\d+)", _ru)
                                                        if _mo:
                                                            _uid = _mo.group(1)
                                                    if _uid and _uid == _my_uid:
                                                        continue
                                                    _nick = (_m.get("senderName") or _m.get("nickname") or _m.get("peerNickName") or (_m.get("message") or {}).get("senderName") or "").strip()
                                                    _avatar = (_m.get("senderAvatar") or _m.get("avatarUrl") or _m.get("avatar") or _m.get("senderHeadUrl") or _m.get("headUrl") or (_m.get("message") or {}).get("senderAvatar") or (_m.get("message") or {}).get("avatarUrl") or _ext.get("senderAvatar") or _ext.get("avatarUrl") or _ext.get("senderHeadUrl") or _ext.get("headUrl") or "").strip()
                                                    if _uid:
                                                        def _do_ensure(uid=_uid, nick=_nick, av=_avatar, db=_db, uid_val=_user_id):
                                                            try:
                                                                if getattr(db, "ensure_im_customer", None):
                                                                    db.ensure_im_customer(uid_val, uid, nickname=nick or None, avatar_url=av or None)
                                                            except Exception:
                                                                pass
                                                        threading.Thread(target=_do_ensure, daemon=True).start()
                                        except Exception:
                                            pass
                                    elif isinstance(body, list):
                                        # WebSocket 推送有时 body 为数组，如 [{"singleChatUserConversation":{"redPoint":1,"lastMessage":{...}}},...]，汇总未读并更新角标
                                        _total_unread = 0
                                        for _item in body:
                                            if not isinstance(_item, dict):
                                                continue
                                            _conv = _item.get("singleChatUserConversation") or _item
                                            if not isinstance(_conv, dict):
                                                continue
                                            _rp = _conv.get("redPoint")
                                            if _rp is not None:
                                                try:
                                                    _total_unread += int(_rp)
                                                except (TypeError, ValueError):
                                                    pass
                                            else:
                                                _lm = _conv.get("lastMessage") or {}
                                                _msg = _lm.get("message") if isinstance(_lm, dict) else {}
                                                _summary = (_msg.get("summary") or {}) if isinstance(_msg, dict) else {}
                                                _u = _summary.get("unread") if isinstance(_summary, dict) else None
                                                if _u is not None:
                                                    try:
                                                        _total_unread += int(_u)
                                                    except (TypeError, ValueError):
                                                        pass
                                        lines_to_print.append("[闲鱼-列表推送] code=200 body=数组 条数=%d 未读共=%s（角标由 dom_badge 写）" % (len(body), _total_unread))
                                    # 非列表的 200 推送：角标只由 dom_badge 写，此处只打日志
                                    if isinstance(body, dict) and not body.get("userMessageModels"):
                                        _u = body.get("totalUnread") if body.get("totalUnread") is not None else body.get("unreadCount") if body.get("unreadCount") is not None else body.get("unread")
                                        if _u is not None:
                                            lines_to_print.append("[闲鱼-消息提醒] 未读=%s（角标由 dom_badge 写）" % _u)
                                    # 统一监控：每条 code=200 的推送都打一行摘要（会话条数/未读/body 顶层 key），避免遗漏携带未读的推送
                                    if isinstance(body, dict):
                                        _sc = len(body.get("userMessageModels")) if isinstance(body.get("userMessageModels"), list) else "-"
                                        _ur = body.get("totalUnread") if body.get("totalUnread") is not None else body.get("unreadCount") if body.get("unreadCount") is not None else body.get("unread")
                                        if _ur is None and isinstance(body.get("userMessageModels"), list):
                                            _sum = 0
                                            for _m in body.get("userMessageModels") or []:
                                                if not _m or not isinstance(_m, dict):
                                                    continue
                                                _msg = _m.get("message")
                                                _summary = (_msg.get("summary") or {}) if isinstance(_msg, dict) else {}
                                                _u = _summary.get("unread")
                                                if _u is not None:
                                                    try:
                                                        _sum += int(_u)
                                                    except (TypeError, ValueError):
                                                        pass
                                            _ur = _sum if _sum > 0 else None
                                        if _ur is None:

                                            def _find_unread(d, depth=0):
                                                if depth > 5 or not isinstance(d, dict):
                                                    return None
                                                for k in ("totalUnread", "unreadCount", "unread"):
                                                    if k in d and d[k] is not None:
                                                        return d[k]
                                                for v in d.values():
                                                    if isinstance(v, dict):
                                                        r = _find_unread(v, depth + 1)
                                                        if r is not None:
                                                            return r
                                                    elif isinstance(v, list) and v and isinstance(v[0], dict):
                                                        for i in v[:20]:
                                                            r = _find_unread(i, depth + 1)
                                                            if r is not None:
                                                                return r
                                                return None

                                            _ur = _find_unread(body)
                                        _ur_str = str(_ur) if _ur is not None else "无"
                                        _keys = ",".join(sorted(body.keys())[:18]) if body else ""
                                        lines_to_print.append("[闲鱼-推送-200] 会话条数=%s 未读=%s body_keys=%s" % (_sc, _ur_str, (_keys[:120] if _keys else "-")))
                                    if (isinstance(body, dict) and body.get("topic") == "sync") or "reg-uid" in raw:
                                        now_ts = time.time()
                                        prev_ts = _last_keepalive_time.get(tab_index)
                                        delta_s = int(now_ts - prev_ts) if prev_ts is not None else None
                                        _last_keepalive_time[tab_index] = now_ts
                                        do_log = (KEEPALIVE_LOG_INTERVAL <= 0 or
                                                  (now_ts - (_last_keepalive_log_time.get(tab_index) or 0)) >= KEEPALIVE_LOG_INTERVAL)
                                        if do_log:
                                            _last_keepalive_log_time[tab_index] = now_ts
                                            lines_to_print.append("[闲鱼-保活] 时间=%s tab=%s 类型=推送 长度=%d 距上次=%ss" % (
                                                time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now_ts)), tab_index, len(raw),
                                                delta_s if delta_s is not None else "-"))
                            except Exception:
                                pass
                            try:
                                _db_im(main_window).insert_push_message(raw_message=raw, biz_type='recv_raw')
                            except Exception:
                                pass
                    elif typ == "send_raw":
                        raw = item.get("raw") or ""
                        skip_keepalive_send_log = False  # 节流时跳过本条保活+发送，避免刷屏
                        if isinstance(raw, str):
                            if '"lwp":"/!"' in raw or '"/!"' in raw:
                                lines_to_print.append("[闲鱼-心跳-发出-请求] %s" % (raw[:500] if len(raw) > 500 else raw))
                                try:
                                    _db_im(main_window).insert_push_message(raw_message=raw, biz_type='send_raw')
                                except Exception:
                                    pass
                                continue
                            if "HEARTBEAT_ACCS_H5" in raw and '"type":"ACK"' in raw:
                                lines_to_print.append("[闲鱼-心跳-发出-ACK] %s" % (raw[:500] if len(raw) > 500 else raw))
                                try:
                                    _db_im(main_window).insert_push_message(raw_message=raw, biz_type='send_raw')
                                except Exception:
                                    pass
                                continue
                            if len(raw) >= 350 and len(raw) <= 380 and '"code":200' in raw and "headers" in raw:
                                now_ts = time.time()
                                prev_ts = _last_keepalive_time.get(tab_index)
                                delta_s = int(now_ts - prev_ts) if prev_ts is not None else None
                                _last_keepalive_time[tab_index] = now_ts
                                do_log = (KEEPALIVE_LOG_INTERVAL <= 0 or
                                          (now_ts - (_last_keepalive_log_time.get(tab_index) or 0)) >= KEEPALIVE_LOG_INTERVAL)
                                if do_log:
                                    _last_keepalive_log_time[tab_index] = now_ts
                                    lines_to_print.append("[闲鱼-保活] 时间=%s tab=%s 类型=发送 长度=%d 距上次=%ss" % (
                                        time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now_ts)), tab_index, len(raw),
                                        delta_s if delta_s is not None else "-"))
                                else:
                                    skip_keepalive_send_log = True
                            if not skip_keepalive_send_log:
                                _log_key = ("send_raw", hash(_normalize_raw_for_log_dedup(raw)))
                                if _log_key not in _already_logged_raw_in_batch:
                                    _already_logged_raw_in_batch.add(_log_key)
                                    lines_to_print.append("[闲鱼-发送] 长度=%d" % len(raw))
                            try:
                                parsed = json.loads(raw)
                                code = parsed.get("code")
                                if code is not None and code != 200:
                                    preview = raw[:200] + ("..." if len(raw) > 200 else "")
                                    lines_to_print.append("[闲鱼-发送-错误] 长度=%d | 预览: %s" % (len(raw), preview))
                                    if "sendByReceiverScope" in raw and '"type":3' in raw:
                                        body = (parsed.get("body") or [{}])[0] if isinstance(parsed.get("body"), list) else {}
                                        content = (body if isinstance(body, dict) else {}).get("content") or {}
                                        custom = content.get("custom") or {}
                                        lines_to_print.append("[闲鱼-语音发送-错误] sendByReceiverScope 载荷: contentType=%s custom.type=%s dataLen=%s" % (
                                            content.get("contentType"), custom.get("type"),
                                            len(str(custom.get("data", ""))) if custom.get("data") else 0))
                            except Exception:
                                pass
                            try:
                                _db_im(main_window).insert_push_message(raw_message=raw, biz_type='send_raw')
                            except Exception:
                                pass
                    elif typ == "process_and_reply":
                        # 处理 process_and_reply（含 audioUrl 的语音消息，listUserMessages/WS 解析结果），与 recv 共用去重
                        payload = item.get("payload") or {}
                        if not isinstance(payload, dict) or not payload:
                            continue
                        p_text = (payload.get("text") or "").strip()
                        p_cid = (payload.get("cid") or "").strip()
                        p_sender = (payload.get("senderId") or "").strip()
                        p_item = (payload.get("itemId") or "").strip()
                        p_msg_id = (payload.get("messageId") or "").strip()
                        p_audio = (payload.get("audioUrl") or "").strip()
                        p_image = (payload.get("imageUrl") or "").strip()
                        p_has_video = _contains_video_url(p_text or str(payload)) or p_text in ("[视频]", "[ 视频 ]")
                        p_extra = payload.get("extra") or {}
                        if not isinstance(p_extra, dict):
                            p_extra = {}
                        if not p_extra.get("itemId") and p_item:
                            p_extra = dict(p_extra)
                            p_extra["itemId"] = p_item
                        if not p_msg_id and isinstance(p_extra.get("bizTag"), str):
                            try:
                                _bt = json.loads(p_extra.get("bizTag") or "{}")
                                p_msg_id = (_bt.get("messageId") or _bt.get("msgId") or "").strip()
                            except Exception:
                                pass
                        if not p_msg_id and isinstance(p_extra.get("extJson"), str):
                            try:
                                _ej = json.loads(p_extra.get("extJson") or "{}")
                                p_msg_id = (_ej.get("messageId") or _ej.get("msgId") or "").strip()
                            except Exception:
                                pass
                        # 对方消息落库与转聊同频：仅在四元齐备且去重通过、构建 _payload 后落库一次（见下方），此处不早落库，避免重复
                        # 己方发出不在此落库：唯一数据源为 typ=='send'（WS 拦截 sendByReceiverScope 时推的那一次）
                        # 四元齐备 + 32 位 hex messageId（与 recv 一致，并打转聊判断日志）
                        if not (p_cid and p_sender and p_item and p_msg_id and len(p_msg_id) == 32 and all(c in "0123456789abcdefABCDEF" for c in p_msg_id)):
                            try:
                                from loguru import logger
                                logger.info("[闲鱼-转聊] process_and_reply 客户消息未转聊，原因：四元不齐备 cid=%s senderId=%s itemId=%s messageId_len=%s 正文=%s" % (bool(p_cid), bool(p_sender), bool(p_item), len(p_msg_id or ""), (p_text or "")[:40]))
                            except Exception:
                                pass
                            continue
                        if payload.get("fromSelf"):
                            continue  # 己方发出不转聊
                        if not p_text and not p_image and not p_audio and not p_has_video:
                            continue
                        if _recv_dedup_should_skip(p_cid, p_msg_id, "process_and_reply"):
                            try:
                                from loguru import logger
                                logger.info("[闲鱼-转聊] process_and_reply 客户消息未转聊，原因：去重跳过 cid=%s messageId=%s" % (p_cid, p_msg_id))
                            except Exception:
                                pass
                            continue
                        try:
                            from loguru import logger
                            logger.info("[闲鱼-转聊] process_and_reply 收集到四元齐备 cid=%s senderId=%s itemId=%s messageId=%s 正文=%s，准备调用 handler" % (p_cid, p_sender, p_item, p_msg_id, (p_text or "")[:60] + ("..." if len(p_text or "") > 60 else "")))
                        except Exception:
                            pass
                        # 构建与 recv 同构的 payload
                        _peer_avatar = (payload.get("senderAvatar") or payload.get("avatarUrl") or (p_extra or {}).get("senderAvatar") or (p_extra or {}).get("avatarUrl") or "").strip()
                        _payload = {
                            "text": p_text or (p_image and "[图片]" or "") or (p_audio and "[语音]" or "") or (p_has_video and "[视频]" or ""),
                            "full": p_text or (p_image and "[图片]" or "") or (p_audio and "[语音]" or "") or (p_has_video and "[视频]" or ""),
                            "cid": p_cid, "senderId": p_sender, "itemId": p_item, "messageId": p_msg_id,
                            "senderName": (payload.get("senderName") or "").strip(), "fromSelf": False,
                            "myUid": (payload.get("myUid") or "").strip(),
                            "reminderUrl": (payload.get("reminderUrl") or "").strip(),
                            "extra": p_extra, "imageUrl": p_image, "audioUrl": p_audio,
                            "senderAvatar": _peer_avatar, "avatarUrl": _peer_avatar,
                        }
                        if payload.get("rawMessageId") and p_audio:
                            _payload["rawMessageId"] = str(payload.get("rawMessageId", "")).strip()
                        # 多账号时：仅在与消息己方 uid 一致的 tab 内处理转聊，避免用 A 账号的 view 注入导致用 A 的 cid 发 B 的转聊（ILLEGAL_ITEM）
                        _msg_my_uid = (_payload.get("myUid") or "").strip()
                        if "@" in _msg_my_uid:
                            _msg_my_uid = _msg_my_uid.split("@")[0].strip()
                        _users_pp = getattr(main_window, "_im_users", None) or []
                        _tab_uid_pp = ""
                        if _users_pp and 0 <= tab_index < len(_users_pp):
                            _u_pp = _users_pp[tab_index] if isinstance(_users_pp[tab_index], dict) else {}
                            _tab_uid_pp = (_u_pp.get("page_unb") or (_u_pp.get("cookie_dict") or {}).get("unb") or "").strip()
                            if "@" in _tab_uid_pp:
                                _tab_uid_pp = _tab_uid_pp.split("@")[0].strip()
                        if _msg_my_uid and _tab_uid_pp and _msg_my_uid != _tab_uid_pp:
                            try:
                                from loguru import logger
                                logger.info("[闲鱼-转聊] process_and_reply 跳过本 tab：消息己方 uid=%s 与当前 tab uid=%s 不一致，避免用错 view 注入" % (_msg_my_uid, _tab_uid_pp))
                            except Exception:
                                pass
                            continue
                        # 落库对方消息；角标只显示服务器推送的未读数，不做本地 +1
                        if not p_audio:
                            _persist_im_incoming(main_window, tab_index, _payload)
                            _p_display = (_payload.get("text") or "").strip()
                            _p_name = (_payload.get("senderName") or "").strip()
                            _p_show = _summarize_370_display_for_log(_p_display)
                            if _p_show == _p_display:
                                _p_show = _p_display[:200] + ("..." if len(_p_display) > 200 else "")
                            lines_to_print.append("[闲鱼-收到] 对方 | %s | %s | cid=%s | senderId=%s" % (_p_name or "-", _p_show, p_cid, p_sender))
                        def _run_then_inject_preply():
                            # 语音消息落库；角标只显示服务器推送的未读数，不做本地 +1
                            if p_audio:
                                _persist_im_incoming(main_window, tab_index, _payload)
                                _p_display = ((_payload.get("extra") or {}).get("voiceTranscript") or _payload.get("text") or "").strip()
                                _p_name = (_payload.get("senderName") or "").strip()
                                _p_show = _summarize_370_display_for_log(_p_display)
                                if _p_show == _p_display:
                                    _p_show = _p_display[:200] + ("..." if len(_p_display) > 200 else "")
                                lines_to_print.append("[闲鱼-收到] 对方 | %s | %s | cid=%s | senderId=%s" % (_p_name or "-", _p_show, p_cid, p_sender))
                            import asyncio
                            import sys
                            from browser_message_handler import process_message_and_get_reply
                            _users_im = getattr(main_window, "_im_users", None) or []
                            _cookie_dict = (_users_im[tab_index].get("cookie_dict") or {}) if (0 <= tab_index < len(_users_im)) else None
                            _loop = asyncio.new_event_loop()
                            asyncio.set_event_loop(_loop)
                            try:
                                result = _loop.run_until_complete(process_message_and_get_reply(_payload, db=_db_im(main_window), im_cookie_dict=_cookie_dict))
                                if result and isinstance(result, dict):
                                    if result.get("relay"):
                                        try:
                                            from loguru import logger
                                            logger.info("[闲鱼-转聊] step5d handler 返回 relay=True，即将 emit 注入页面")
                                        except Exception:
                                            pass
                                    # 己方发出统一以回显落库，此处不再落库
                                    main_window.inject_pending_result_signal.emit((result, view))
                            except Exception as e:
                                try:
                                    import traceback
                                    from loguru import logger
                                    logger.warning("[闲鱼-process_and_reply-异常] %s\n%s" % (e, traceback.format_exc()))
                                except Exception:
                                    pass
                            finally:
                                _loop.close()

                        def _start_handler_preply():
                            import threading
                            threading.Thread(target=_run_then_inject_preply, daemon=True).start()

                        if p_audio:
                            def _do_baidu_preply():
                                try:
                                    from baidu_asr import voice_to_text_baidu
                                    result = voice_to_text_baidu(p_audio, timeout=15.0)
                                    if result and isinstance(result, str) and result.strip():
                                        ex = _payload.get("extra") or {}
                                        if not isinstance(ex, dict):
                                            ex = {}
                                        _payload["extra"] = dict(ex)
                                        _payload["extra"]["voiceTranscript"] = result.strip()
                                except Exception:
                                    pass
                                _start_handler_preply()

                            import threading
                            threading.Thread(target=_do_baidu_preply, daemon=True).start()
                        else:
                            _start_handler_preply()
                    elif typ == "sent_by_me":
                        payload = item.get("payload") or {}
                        if isinstance(payload, dict) and payload:
                            # 己方发出统一以回显落库，sent_by_me 不再落库
                            _me_text = (payload.get("text") or "").strip()
                            _me_sid = (payload.get("senderId") or "").strip()
                            _me_peer = (_me_sid or ((payload.get("cid") or "").split("@")[0].strip()))
                            _me_cid = (payload.get("cid") or "").strip()
                            # 与 typ=="send" 一致：己方发出也打印一行，避免只走 sent_by_me 时看不到「店铺发出」日志
                            if _me_text:
                                lines_to_print.append("[闲鱼-发出] %s | cid=%s" % (_me_text[:80], _me_cid))
                            def _run_sent_log():
                                import asyncio
                                from browser_message_handler import process_message
                                loop = asyncio.new_event_loop()
                                asyncio.set_event_loop(loop)
                                try:
                                    loop.run_until_complete(process_message(payload))
                                except Exception:
                                    pass
                                finally:
                                    loop.close()
                            import threading
                            threading.Thread(target=_run_sent_log, daemon=True).start()
                        continue
                    elif typ == "relay_log":
                        msg = (item.get("message") or "").strip()
                        if msg:
                            # 连续相同转聊日志只打一次，避免 WS 多次触发导致刷屏
                            _last = getattr(main_window, "_last_relay_log_message", None)
                            if msg != _last:
                                main_window._last_relay_log_message = msg
                                lines_to_print.append("[闲鱼-转聊] " + msg)
                    elif typ == "image_send_capture":
                        payload = item.get("payload") or {}
                        try:
                            import json as _json
                            s = _json.dumps(payload, ensure_ascii=False, indent=2)
                            lines_to_print.append("[闲鱼-图片发送捕获] sendByReceiverScope 非文本 content 结构:")
                            for ln in s.split("\n"):
                                lines_to_print.append("  " + ln)
                        except Exception:
                            lines_to_print.append("[闲鱼-图片发送捕获] %s" % str(payload))
                    else:
                        continue
                    _batch_lines.extend(lines_to_print)
                # 本批队列超限提示
                if original_len > _IM_QUEUE_MAX_ITEMS_PER_POLL:
                    _batch_lines.append("[闲鱼-队列] 本批超过%d条，仅处理前%d条" % (original_len, _IM_QUEUE_MAX_ITEMS_PER_POLL))
                # 整批写 stdout
                for line in _batch_lines:
                    try:
                        import sys
                        if sys.stdout is not None and hasattr(sys.stdout, "buffer"):
                            sys.stdout.buffer.write((line + "\n").encode("utf-8"))
                            sys.stdout.buffer.flush()
                        elif sys.stdout is not None:
                            sys.stdout.write(line + "\n")
                            sys.stdout.flush()
                    except Exception:
                        pass
                # 整批写界面日志（角标/推送监控等可降级，默认不刷减少卡顿）
                def _is_im_verbose_line(ln):
                    if not (ln and ln.startswith("[闲鱼-")):
                        return False
                    for _p in ("[闲鱼-角标]", "[闲鱼-推送-监控]", "[闲鱼-列表推送]", "[闲鱼-推送-200]", "[闲鱼-保活]"):
                        if _p in ln:
                            return True
                    return False
                _verbose = getattr(main_window, "_im_verbose_log", False)
                batch_for_ui = _batch_lines if _verbose else [ln for ln in _batch_lines if not _is_im_verbose_line(ln)]
                if main_window and hasattr(main_window, "_log") and batch_for_ui:
                    _lines_copy = list(batch_for_ui)
                    if len(_lines_copy) > _IM_UI_LOG_MAX_LINES_PER_FLUSH:
                        _tail = len(_lines_copy) - _IM_UI_LOG_MAX_LINES_PER_FLUSH
                        _lines_copy = _lines_copy[:_IM_UI_LOG_MAX_LINES_PER_FLUSH]
                        _lines_copy.append("[闲鱼-队列] 本批界面日志超过%d条，已省略后%d条以减轻卡顿" % (_IM_UI_LOG_MAX_LINES_PER_FLUSH, _tail))
                    def _flush_ui_log():
                        for _ln in _lines_copy:
                            try:
                                main_window._log(_ln)
                            except Exception:
                                pass
                    QTimer.singleShot(0, _flush_ui_log)
            except KeyboardInterrupt:
                import sys
                sys.exit(0)
            except Exception as e:
                pass
        view.page().runJavaScript(js, on_result)

    # 错峰时只轮询指定 tab；否则轮询所有标签
    if poll_only_tab is not None:
        v, idx = poll_only_tab
        if v and v.page():
            do_poll(v, idx)
    else:
        users = getattr(main_window, "_im_users", None) or []
        if users:
            for idx, u in enumerate(users):
                v = u.get("view") if isinstance(u, dict) else None
                if v and v.page():
                    do_poll(v, idx)
        else:
            v = getattr(main_window, "_main_webview", None)
            if v and v.page():
                do_poll(v, 0)
    # 侧栏用户显示节流：最多每 2 秒更新一次
    if getattr(main_window, "_update_sidebar_user_display", None) and callable(main_window._update_sidebar_user_display):
        now_ts = time.time()
        last = getattr(main_window, "_last_sidebar_display_update", 0)
        if now_ts - last >= 2.0:
            main_window._last_sidebar_display_update = now_ts
            main_window._update_sidebar_user_display()


_JS_SET_LINKS_NEW_WINDOW = r"""
(function(){
  function isRealUrl(href) {
    if (!href || typeof href !== 'string') return false;
    var h = href.trim();
    if (h.length < 2 || h.indexOf('javascript:') === 0 || h === '#' || h.indexOf('#') === 0) return false;
    return true;
  }
  function setAll(doc) {
    if (!doc || !doc.querySelectorAll) return;
    var list = doc.querySelectorAll('a[href]');
    for (var i = 0; i < list.length; i++) {
      var a = list[i];
      var href = (a.getAttribute && a.getAttribute('href')) || a.href || '';
      if (isRealUrl(href)) a.setAttribute('target', '_blank');
    }
    var iframes = doc.querySelectorAll('iframe');
    for (var j = 0; j < iframes.length; j++) {
      try { var d = iframes[j].contentDocument; if (d) setAll(d); } catch (e) {}
    }
  }
  setAll(document);
})();
"""

# 切到该聊天/消息页前台时执行一次：链接 target=_blank + 转聊/上家信息（由 fullpage 脚本暴露 __xianyu_run_in_all_frames）
_JS_TRIGGER_RUN_IN_ALL_FRAMES = r"(function(){ if (window.__xianyu_run_in_all_frames) window.__xianyu_run_in_all_frames(); })();"


def _run_im_links_and_relay_once(main_window):
    """对当前 IM 视图执行一次「链接新窗 + 转聊/上家信息」，仅在切到该聊天或消息页前台时调用。"""
    view = getattr(main_window, "_main_webview", None)
    if view is None or not hasattr(view, "page"):
        return
    try:
        view.page().runJavaScript(_JS_TRIGGER_RUN_IN_ALL_FRAMES, lambda _: None)
    except Exception:
        pass


_JS_TRIGGER_COOKIE_SYNC = r"""
(function(){
  var u = location.origin + (location.pathname || '/im') + (location.search || '');
  fetch(u, { method: 'GET', credentials: 'include', cache: 'no-store' }).then(function(){}).catch(function(){});
})();
"""


class ChineseContextMenuWebView(QWebEngineView):
    def contextMenuEvent(self, event):
        event.accept()
        page = self.page()
        if not page:
            return
        menu = QMenu(self)
        back_action = page.action(QWebEnginePage.WebAction.Back)
        if back_action.isEnabled():
            a = menu.addAction("后退")
            a.triggered.connect(self.back)
        fwd_action = page.action(QWebEnginePage.WebAction.Forward)
        if fwd_action.isEnabled():
            a = menu.addAction("前进")
            a.triggered.connect(self.forward)
        a = menu.addAction("重新加载")
        a.triggered.connect(self.reload)
        menu.addSeparator()
        a = menu.addAction("保存页面")
        a.triggered.connect(lambda: page.triggerAction(QWebEnginePage.WebAction.SavePage))
        a = menu.addAction("查看网页源代码")
        a.triggered.connect(lambda: page.triggerAction(QWebEnginePage.WebAction.ViewSource))
        menu.exec(event.globalPos())


class PopupWebPage(QWebEnginePage):
    def __init__(self, profile, parent_window, main_window):
        super().__init__(profile, parent_window)
        self._main_window = main_window

    def createWindow(self, window_type):
        if self._main_window and hasattr(self._main_window, "_create_popup_page"):
            return self._main_window._create_popup_page(None, None)
        return None

    def acceptNavigationRequest(self, url, nav_type, is_main_frame):
        """弹窗内 1688 商品链接用本机默认浏览器打开，并立即关闭本弹窗，避免同时出现 Qt 窗口和默认浏览器。"""
        try:
            host = (url.host() or "").lower()
            path = (url.path() or "").strip() or "/"
            if "detail.1688.com" in host and "/offer/" in path:
                try:
                    from PyQt6.QtGui import QDesktopServices
                    QDesktopServices.openUrl(url)
                except Exception:
                    pass
                # 关闭本弹窗，只保留默认浏览器窗口
                try:
                    w = self.parent()
                    if w and hasattr(w, "close"):
                        QTimer.singleShot(0, w.close)
                except Exception:
                    pass
                return False
        except Exception:
            pass
        return super().acceptNavigationRequest(url, nav_type, is_main_frame)

    def _on_load_finished(self, ok):
        if not ok:
            return
        try:
            self.runJavaScript(_JS_SET_LINKS_NEW_WINDOW, lambda _: None)
        except Exception:
            pass


class TabWebPage(QWebEnginePage):
    def __init__(self, profile, parent_main_window=None):
        super().__init__(profile, parent_main_window)
        self._main_window = parent_main_window
        s = self.settings()
        s.setAttribute(QWebEngineSettings.WebAttribute.JavascriptEnabled, True)
        s.setAttribute(QWebEngineSettings.WebAttribute.LocalStorageEnabled, True)
        s.setAttribute(QWebEngineSettings.WebAttribute.AllowRunningInsecureContent, False)
        s.setAttribute(QWebEngineSettings.WebAttribute.ShowScrollBars, True)
        s.setAttribute(QWebEngineSettings.WebAttribute.PluginsEnabled, False)
        s.setAttribute(QWebEngineSettings.WebAttribute.FullScreenSupportEnabled, True)
        self.loadFinished.connect(self._on_load_finished)

    def _on_load_finished(self, ok):
        """基类占位，子类 IMWebPage 重写后注入油猴等；直接使用 TabWebPage 时无操作。"""
        pass

    def createWindow(self, window_type):
        if self._main_window and hasattr(self._main_window, "_add_browser_tab_and_get_page"):
            return self._main_window._add_browser_tab_and_get_page()
        return self


class IMWebPage(TabWebPage):
    def _on_load_finished(self, ok):
        if not ok:
            return
        try:
            host = self.url().host() or ""
            if "goofish.com" in host:
                _inject_userscript_into_page(self)
                self.runJavaScript(_JS_TRIGGER_COOKIE_SYNC, lambda _: None)
        except Exception:
            pass

    def createWindow(self, window_type):
        if self._main_window and hasattr(self._main_window, "_create_popup_page"):
            return self._main_window._create_popup_page(None, None)
        return super().createWindow(window_type)

    def acceptNavigationRequest(self, url, nav_type, is_main_frame):
        try:
            url_str = url.toString().strip()
            # 1688 商品链接：用本机默认浏览器打开，不在内嵌页内打开
            host = (url.host() or "").lower()
            path = (url.path() or "").strip() or "/"
            if "detail.1688.com" in host and "/offer/" in path:
                try:
                    from PyQt6.QtGui import QDesktopServices
                    QDesktopServices.openUrl(url)
                except Exception:
                    pass
                return False
            # 页面内左侧占位菜单点击：goofish-sidebar://0..4 切换 main_stack（主帧/子帧都处理，因 Qt 可能以子帧请求该协议）
            scheme = (url.scheme() or "").lower()
            if scheme == "goofish-sidebar" and self._main_window and hasattr(self._main_window, "main_stack"):
                try:
                    idx_str = (url.host() or url.path() or "").strip().strip("/")
                    if idx_str.isdigit():
                        idx = int(idx_str)
                        stack = self._main_window.main_stack
                        if 0 <= idx < stack.count():
                            stack.setCurrentIndex(idx)
                except Exception:
                    pass
                return False
            if not is_main_frame:
                return True
            allow_url = getattr(self._main_window, "_slider_loading_verify_url", None) if self._main_window else None
            if allow_url and (url_str == allow_url.strip() or url_str.startswith(allow_url.strip()) or allow_url.startswith(url_str)):
                if self._main_window:
                    self._main_window._slider_loading_verify_url = None
                return True
            if "alimebot.goofish.com" in host and getattr(self._main_window, "_allow_alimebot_for_buy_order", False):
                return True
            if "goofish.com" in host and (path == "/im" or path.startswith("/im/")):
                return True
            return False
        except Exception:
            return True


# ---------- 滑块 / 浏览器 处理（需 main_window）----------
def _check_slider_trigger(main_window):
    if main_window._slider_processing:
        return
    if time.time() < main_window._slider_cooldown_until:
        return
    view = main_window._main_webview
    if not view or not view.page():
        return
    try:
        url = view.url().toString()
        if "goofish.com" not in url:
            return
        if "punish" in url or "_____tmd_____" in url or "/verify/" in url:
            _on_slider_detect_result(main_window, True)
            return
    except Exception:
        return
    page = view.page()
    page.runJavaScript(
        "(function(){ var c=document.cookie; if(c.indexOf('xianyu_slider_seen')===-1) return ''; document.cookie='xianyu_slider_seen=; path=/; max-age=0'; return 'trigger'; })();",
        lambda r: _on_slider_cookie_result(main_window, r),
    )


def _on_slider_cookie_result(main_window, result):
    if result == "trigger":
        _on_slider_detect_result(main_window, True)


def _on_slider_detect_result(main_window, has_slider):
    if not has_slider:
        return
    if main_window._slider_processing:
        return
    main_window._slider_processing = True
    main_window._log("[滑块] 检测到滑块验证弹窗，开始自动处理（截图 → 判断类型 → 模拟拖动）")
    view = main_window._main_webview
    try:
        pix = view.grab()
        if pix.isNull():
            main_window._slider_processing = False
            main_window._log("[滑块] 处理失败：截图为空")
            return
        img = pix.toImage()
        ba = QByteArray()
        buf = QBuffer(ba)
        buf.open(QIODevice.OpenModeFlag.WriteOnly)
        img.save(buf, b"PNG")
        img_b64 = base64.b64encode(bytes(ba)).decode("utf-8")
        main_window._log("[滑块] 截图成功")
    except Exception as e:
        main_window._slider_processing = False
        main_window._log(f"[滑块] 处理失败：截图异常 - {e}")
        return
    pos = None
    main_window._log("[滑块] 正在调用超级鹰识别…")
    try:
        from chaojiying import recognize_slider_gap
        pos = recognize_slider_gap(img_b64)
    except Exception as e:
        main_window._log(f"[滑块] 超级鹰调用异常: {e}")
    if pos:
        main_window._log(f"[滑块] 超级鹰返回结果：缺口坐标 ({pos[0]}, {pos[1]})，将按此距离拖动 {pos[0]} px")
        distance = int(pos[0])
    else:
        main_window._log("[滑块] 超级鹰未返回坐标，用固定 280px 执行拖动")
        distance = 280
    main_window._slider_pending_distance = distance
    page = view.page()
    page.runJavaScript(_js_get_slider_location(), lambda r: _on_slider_location_result(main_window, r))


def _on_slider_location_result(main_window, result):
    distance = getattr(main_window, "_slider_pending_distance", 280)
    view = main_window._main_webview
    page = view.page() if view else None
    if not page:
        _on_slider_drag_done(main_window, False)
        return
    try:
        s = result if isinstance(result, str) else (str(result) if result is not None else "")
        if not s or s == "null":
            page.runJavaScript(_js_do_slider_drag(distance), lambda ok: _on_slider_drag_done(main_window, ok))
            return
        info = json.loads(s)
    except (TypeError, ValueError, KeyError):
        page.runJavaScript(_js_do_slider_drag(distance), lambda ok: _on_slider_drag_done(main_window, ok))
        return
    if info.get("inMain"):
        main_window._log("[滑块] 滑块在主文档，直接模拟拖动")
        page.runJavaScript(_js_do_slider_drag(distance), lambda ok: _on_slider_drag_done(main_window, ok))
        return
    iframe_src = info.get("iframeSrc") or ""
    if not iframe_src:
        page.runJavaScript(_js_do_slider_drag(distance), lambda ok: _on_slider_drag_done(main_window, ok))
        return
    main_window._log("[滑块] 滑块在 iframe 内，先尝试在框架页内直接拖动…")
    def _on_iframe_drag_try(ok):
        if ok:
            main_window._log("[滑块] 已在 iframe 内完成模拟拖动")
            _on_slider_drag_done(main_window, True)
            return
        main_window._log("[滑块] 框架内未找到滑块，单独打开验证页…")
        main_window._slider_loading_verify_url = iframe_src
        view.load(QUrl(iframe_src))

        def _try_disconnect():
            try:
                view.loadFinished.disconnect(_run_drag_after_load)
            except Exception:
                pass
            main_window._slider_loading_verify_url = None
            if main_window._slider_processing:
                _on_slider_drag_done(main_window, False)
                main_window._log("[滑块] 等待验证页加载超时，请手动拖动或重试")

        def _run_drag_after_load(load_ok):
            try:
                view.loadFinished.disconnect(_run_drag_after_load)
            except Exception:
                pass
            main_window._slider_loading_verify_url = None
            if not load_ok:
                _on_slider_drag_done(main_window, False)
                return
            main_window._log("[滑块] 验证页已加载，等待滑块 DOM 就绪…")
            QTimer.singleShot(2000, lambda: _do_drag_on_loaded_page())

        def _do_drag_on_loaded_page():
            if not view or not view.page():
                _on_slider_drag_done(main_window, False)
                return
            view.page().runJavaScript(_js_do_slider_drag(distance), lambda ok: _on_slider_drag_done(main_window, ok))

        view.loadFinished.connect(_run_drag_after_load)
        QTimer.singleShot(10000, _try_disconnect)
    page.runJavaScript(_js_do_slider_drag(distance), _on_iframe_drag_try)


def _on_slider_drag_done(main_window, ok):
    main_window._slider_processing = False
    if ok:
        main_window._slider_cooldown_until = time.time() + 15.0
        main_window._log("[滑块] 模拟拖动已执行，15 秒内不再自动处理")
    else:
        main_window._log("[滑块] 未找到滑块元素或拖动未生效，请手动拖动")
        view = main_window._main_webview
        if view:
            try:
                url = view.url().toString()
                if "punish" in url or "_____tmd_____" in url or "/verify/" in url:
                    main_window._log("[滑块] 当前在验证页，自动返回聊天页面…")
                    view.load(QUrl(main_window.IM_URL))
            except Exception:
                pass


def _create_popup_page(main_window, url=None, title=None):
    """创建弹窗；可选 url 与 title。url 不为空时在弹窗中加载该地址（用于测试如淘宝是否能在内嵌中打开）。"""
    try:
        profile = getattr(main_window, "_browser_profile", None)
        if not profile:
            if hasattr(main_window, "_log") and callable(main_window._log):
                main_window._log("[弹窗] 无当前浏览器 profile，使用默认")
            from PyQt6.QtWebEngineCore import QWebEngineProfile
            profile = QWebEngineProfile.defaultProfile()
        popup = QMainWindow(main_window)
        popup.setWindowTitle(title or "闲鱼助手 - 新窗口")
        popup.setMinimumSize(800, 600)
        popup.resize(1000, 700)
        pop_view = ChineseContextMenuWebView(popup)
        page = PopupWebPage(profile, popup, main_window)
        page.loadFinished.connect(page._on_load_finished)
        pop_view.setPage(page)
        popup.setCentralWidget(pop_view)
        popup.show()
        main_window._popup_windows.append(popup)
        if url:
            page.load(QUrl(url))
            if hasattr(main_window, "_log") and callable(main_window._log):
                main_window._log("[弹窗测试] 已弹窗并加载 %s" % url)
        return page
    except Exception as e:
        print("[闲鱼助手] 创建新窗口失败:", e)
        return None


def _current_webview(main_window):
    if not getattr(main_window, "web_tabs", None):
        return getattr(main_window, "_main_webview", None)
    w = main_window.web_tabs.currentWidget()
    if w and hasattr(w, "widget") and w.widget():
        return w.widget()
    return None


def _add_browser_tab(main_window, url=None):
    if not getattr(main_window, "web_tabs", None):
        v = getattr(main_window, "_main_webview", None)
        if v and url:
            v.load(QUrl(url))
        return
    view = ChineseContextMenuWebView(main_window)
    view.setMinimumSize(1150, 520)
    page = TabWebPage(main_window._browser_profile, main_window)
    view.setPage(page)
    scroll = QScrollArea(main_window)
    scroll.setWidget(view)
    scroll.setWidgetResizable(True)
    scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
    scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
    scroll.setMinimumHeight(500)
    scroll.setSizePolicy(scroll.sizePolicy().horizontalPolicy(), QSizePolicy.Policy.Expanding)
    title = (url[:30] + "…") if url and len(url) > 30 else (url or "新标签")
    idx = main_window.web_tabs.addTab(scroll, title or "新标签")
    page.titleChanged.connect(lambda t, v=view: _on_browser_tab_title(main_window, v, t))
    if url:
        view.load(QUrl(url))
    main_window.web_tabs.setCurrentIndex(idx)


def _add_browser_tab_and_get_page(main_window):
    if not getattr(main_window, "web_tabs", None):
        v = getattr(main_window, "_main_webview", None)
        return v.page() if v else None
    view = ChineseContextMenuWebView(main_window)
    view.setMinimumSize(1150, 520)
    page = TabWebPage(main_window._browser_profile, main_window)
    view.setPage(page)
    scroll = QScrollArea(main_window)
    scroll.setWidget(view)
    scroll.setWidgetResizable(True)
    scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
    scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
    scroll.setMinimumHeight(500)
    scroll.setSizePolicy(scroll.sizePolicy().horizontalPolicy(), QSizePolicy.Policy.Expanding)
    idx = main_window.web_tabs.addTab(scroll, "新标签")
    page.titleChanged.connect(lambda t, v=view: _on_browser_tab_title(main_window, v, t))
    main_window.web_tabs.setCurrentIndex(idx)
    return page


def _on_browser_tab_title(main_window, webview, title):
    if not getattr(main_window, "web_tabs", None):
        return
    for i in range(main_window.web_tabs.count()):
        w = main_window.web_tabs.widget(i)
        if w and hasattr(w, "widget") and w.widget() is webview:
            main_window.web_tabs.setTabText(i, (title or "新标签")[:24])
            return


def _on_user_cookie_added(main_window, user_index, cookie):
    """多用户时：把 cookie 写入对应用户的 cookie_dict，若为当前用户则同步到 main_window.cookie_dict。"""
    try:
        domain = ""
        try:
            d = cookie.domain()
            domain = d.data().decode("utf-8", errors="ignore") if hasattr(d, "data") and d else ""
        except Exception:
            pass
        if domain and "goofish" not in domain.lower() and "taobao" not in domain.lower() and "alicdn" not in domain.lower():
            return
        name_ba = cookie.name()
        value_ba = cookie.value()
        name = name_ba.data().decode("utf-8", errors="ignore") if name_ba else ""
        value = value_ba.data().decode("utf-8", errors="ignore") if value_ba else ""
        if not name:
            return
        users = getattr(main_window, "_im_users", None)
        if users and 0 <= user_index < len(users):
            users[user_index]["cookie_dict"][name] = value
        if getattr(main_window, "_current_im_index", 0) == user_index:
            main_window.cookie_dict[name] = value
    except Exception:
        pass


def build_one_im_user_widget(main_window, user_index, initial_url=None):
    """构建单个用户的 IM 浏览器控件（独立 profile/存储），返回 (scroll_widget, profile, view, cookie_dict)。
    用于多用户标签：每个用户一个 profile、一个 cookie_dict。initial_url 为空时使用 main_window.IM_URL（闲鱼 IM）。"""
    _browser_data_dir = _writable_browser_data_dir()
    try:
        os.makedirs(_browser_data_dir, exist_ok=True)
    except Exception:
        _browser_data_dir = None
    user_storage = os.path.join(_browser_data_dir, "user_%d" % user_index) if _browser_data_dir else None
    profile = QWebEngineProfile("xianyu_profile_%d" % user_index, main_window)
    if user_storage:
        try:
            os.makedirs(user_storage, exist_ok=True)
        except Exception:
            user_storage = None
    if user_storage:
        profile.setPersistentStoragePath(os.path.join(user_storage, "storage"))
        profile.setCachePath(os.path.join(user_storage, "cache"))
    profile.setPersistentCookiesPolicy(QWebEngineProfile.PersistentCookiesPolicy.ForcePersistentCookies)
    profile.setHttpCacheType(QWebEngineProfile.HttpCacheType.DiskHttpCache)
    # 新用户随机分配指纹预设并持久化，不删账号则一直用同一套
    _fp_preset_index = _get_or_assign_fingerprint_preset_index(user_index)
    _fp_preset = FINGERPRINT_PRESETS[_fp_preset_index]
    profile.setHttpUserAgent(_fp_preset["user_agent"])
    cookie_dict = {}
    profile.cookieStore().cookieAdded.connect(lambda c, ui=user_index: _on_user_cookie_added(main_window, ui, c))
    profile.cookieStore().loadAllCookies()

    _inject_observer_script_into_profile(profile)
    _inject_capture_script_into_profile(profile)
    _inject_generate_do_capture_script_into_profile(profile)
    _inject_user_page_head_capture_script_into_profile(profile)
    _inject_fingerprint_script_into_profile(profile, user_index, _fp_preset_index)
    _inject_fullpage_userscript_into_profile(profile)

    view = ChineseContextMenuWebView(main_window)
    view.setMinimumSize(1280, 560)
    page = IMWebPage(profile, main_window)
    view.setPage(page)
    scroll = QScrollArea(main_window)
    scroll.setWidget(view)
    scroll.setWidgetResizable(True)
    scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
    scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
    scroll.setMinimumWidth(1280)
    scroll.setMinimumHeight(600)
    scroll.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

    def _log_fail_return_content(js_result):
        """加载失败时 JS 返回的页面内容（标题+正文前一段），打出「返回消息」。"""
        if not hasattr(main_window, "_log") or not callable(main_window._log):
            return
        if isinstance(js_result, dict):
            title = js_result.get("title", "")
            body = js_result.get("body") or ""
            html_snip = js_result.get("html_snip") or ""
            if isinstance(body, str) and len(body) > 500:
                body = body[:500] + "..."
            main_window._log("[页面加载-失败] 返回消息 title=%s | body=%s" % (repr(title), repr(body)))
            if html_snip and not (title or body):
                main_window._log("[页面加载-失败] 文档片段(无 title/body 时) %s" % repr(html_snip[:400]))
            if not title and not body:
                main_window._log("[页面加载-失败] title/body 均为空: 多为连接阶段即失败(未返回HTML)，如 DNS/SSL/连接被拒/超时，引擎未渲染出可读页")
        else:
            main_window._log("[页面加载-失败] 返回消息(原始) %s" % repr(js_result))

    def _on_loaded(ok, loaded_url=None):
        if hasattr(main_window, "_log") and callable(main_window._log):
            main_window._log("[页面加载] 用户 %d url=%s 结果=%s" % (user_index + 1, loaded_url or "(未知)", "成功" if ok else "失败"))
            if not ok:
                # 失败时：当前地址（可能被重定向到错误页；空则说明未成功导航）
                try:
                    current = view.url().toString() if view.url() else ""
                    if not (current and current.strip()):
                        main_window._log("[页面加载-失败] 当前地址: (空，未成功导航至任何页面)")
                    else:
                        main_window._log("[页面加载-失败] 当前地址(可能被重定向) %s" % current)
                except Exception as e:
                    main_window._log("[页面加载-失败] 取当前地址异常 %s" % e)
                # 延迟稍长再取文档内容，给 Chromium 错误页时间渲染；并尝试 documentElement 以拿到错误页片段
                def run_fail_js():
                    view.page().runJavaScript(
                        "(function(){ try { "
                        "var body = (document.body && document.body.innerText) ? document.body.innerText : ''; "
                        "var docText = document.documentElement ? (document.documentElement.innerText || '') : ''; "
                        "var htmlSnip = document.documentElement ? (document.documentElement.outerHTML || '').substring(0,800) : ''; "
                        "return { title: document.title || '', body: body || docText, html_snip: htmlSnip }; "
                        "} catch(e){ return { title: '', body: String(e), html_snip: '' }; } })();",
                        _log_fail_return_content,
                    )
                QTimer.singleShot(1000, run_fail_js)
            if not ok and loaded_url and "taobao.com" in (loaded_url or ""):
                main_window._log("[页面加载] 淘宝页失败可能原因: 网络/证书问题，或淘宝拒绝内嵌浏览器(反爬)，可尝试用系统浏览器打开同链接对比")
        if ok:
            profile.cookieStore().loadAllCookies()
        if ok:
            QTimer.singleShot(2500, lambda ui=user_index: _fetch_user_info_once(main_window, ui, view))

    _COOKIE_LOAD_DELAY_MS = 800
    url_to_load = initial_url if initial_url else getattr(main_window, "IM_URL", "https://www.goofish.com/im")
    if hasattr(main_window, "_log") and callable(main_window._log):
        main_window._log("[URL传递] 用户 %d initial_url=%s → 将加载 url=%s" % (user_index + 1, repr(initial_url), url_to_load))
        main_window._log("用户 %d：%dms 后打开 %s…" % (user_index + 1, _COOKIE_LOAD_DELAY_MS, "淘宝" if "taobao.com" in (url_to_load or "") else "闲鱼 IM"))

    def _do_load(u):
        if hasattr(main_window, "_log") and callable(main_window._log):
            main_window._log("[执行加载] 用户 %d 正在 load(%s)" % (user_index + 1, u))
        view.load(QUrl(u))

    view.loadFinished.connect(lambda ok, u=url_to_load: _on_loaded(ok, u))
    QTimer.singleShot(_COOKIE_LOAD_DELAY_MS, lambda u=url_to_load: _do_load(u))

    return scroll, profile, view, cookie_dict


def _update_im_tab_visibility(main_window):
    """保证同一窗口内所有 IM 店铺标签始终可见，避免切换标签时因鉴权把前面标签隐藏（看起来像被关闭）。"""
    bar = getattr(main_window, "_im_tab_bar", None)
    users = getattr(main_window, "_im_users", None) or []
    if not bar or bar.count() < 2 or not users:
        return
    plus_index = bar.count() - 1
    try:
        for i in range(min(plus_index, len(users))):
            bar.setTabVisible(i, True)
    except Exception:
        pass


def _normalize_uid_for_tab_match(uid):
    """推送里的 uid 可能带 @goofish，与 tab 的 unb 比较时统一成纯数字。"""
    if not uid or not isinstance(uid, str):
        return ""
    u = uid.strip()
    if "@" in u:
        u = u.split("@")[0].strip()
    return u


def _get_uid_for_im_tab(main_window, tab_index):
    """取指定 tab 对应的己方 uid（page_unb 或 cookie unb）。"""
    users = getattr(main_window, "_im_users", None) or []
    if tab_index < 0 or tab_index >= len(users):
        return ""
    u = users[tab_index]
    if not isinstance(u, dict):
        return ""
    uid = (u.get("page_unb") or (u.get("cookie_dict") or {}).get("unb") or "").strip()
    return _normalize_uid_for_tab_match(uid) or uid.strip()


def _im_tab_index_by_uid(main_window, uid):
    """根据推送里的 uid 查找对应标签下标；找不到返回 None。"""
    uid_n = _normalize_uid_for_tab_match(uid)
    if not uid_n:
        return None
    users = getattr(main_window, "_im_users", None) or []
    for i in range(len(users)):
        t_uid = _get_uid_for_im_tab(main_window, i)
        if t_uid and t_uid == uid_n:
            return i
    return None


def _get_im_tab_unread(main_window, tab_index):
    """取得指定标签的未读条数（推送/列表更新为准）。"""
    d = getattr(main_window, "_im_tab_unread", None)
    if not isinstance(d, dict):
        return 0
    try:
        return max(0, int(d.get(tab_index, 0)))
    except (TypeError, ValueError):
        return 0


def _set_im_tab_unread(main_window, tab_index, count):
    """设定指定标签的未读条数并更新标签 UI（列表推送等 WS 推送更新时调用）。"""
    try:
        count = max(0, int(count))
    except (TypeError, ValueError):
        count = 0
    if not hasattr(main_window, "_im_tab_unread") or not isinstance(main_window._im_tab_unread, dict):
        main_window._im_tab_unread = {}
    prev = main_window._im_tab_unread.get(tab_index)
    try:
        prev_i = int(prev) if prev is not None else None
    except (TypeError, ValueError):
        prev_i = None
    if prev_i is not None and prev_i == count:
        return
    main_window._im_tab_unread[tab_index] = count
    _update_im_tab_unread_ui(main_window, tab_index, count)


def _add_im_tab_unread(main_window, tab_index, delta=1):
    """角标只由 dom_badge 写入，此处不再写角标。"""
    pass


def _refresh_im_tab_unread_from_api(main_window, tab_index):
    """切换到该标签时可拉取会话列表做其他用途；角标只由 dom_badge 写入，此处不再写角标。"""
    # 角标唯一来源为页面 DOM（dom_badge），此处不再调用 _set_im_tab_unread
    pass


def _make_avatar_with_badge(tab_avatar, parent_widget):
    """将头像放入容器，并在头像右上角叠加未读角标（红底白字，与别人软件一致）。返回 (avatar_container, tab_badge)。"""
    avatar_container = QWidget(parent_widget)
    avatar_container.setFixedSize(40, 32)  # 略宽于头像 32，留出角标不裁切
    avatar_container.setStyleSheet("")  # 透明，不遮头像
    tab_avatar.setParent(avatar_container)
    tab_avatar.move(0, 0)
    tab_avatar.show()
    tab_badge = QLabel(avatar_container)
    tab_badge.setFixedSize(18, 15)
    tab_badge.move(26, 0)  # 头像右上角，完全在容器内避免裁切
    tab_badge.setStyleSheet(
        "background-color:#f56c6c;color:#fff;border-radius:8px;font-size:11px;font-weight:bold;"
    )
    tab_badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
    tab_badge.setText("")
    tab_badge.hide()
    tab_badge.raise_()
    return avatar_container, tab_badge


class _ImWindowActivateFilter(QObject):
    """视窗从后台回到前台时，依储存的未读重绘所有标签角标（后台时 Qt 可能不重绘，回来时需强制刷新）。"""
    def __init__(self, main_window):
        super().__init__(main_window)
        self._win = main_window

    def eventFilter(self, obj, event):
        if obj is self._win and event.type() == QEvent.Type.WindowActivate:
            users = getattr(self._win, "_im_users", None) or []
            for i in range(len(users)):
                n = _get_im_tab_unread(self._win, i)
                _update_im_tab_unread_ui(self._win, i, n)
        return super().eventFilter(obj, event)


def _update_im_tab_unread_ui(main_window, tab_index, unread_count):
    """根据未读条数更新标签：头像右上角红底白字角标、昵称旁显示「(N)」；无未读时恢复默认。"""
    users = getattr(main_window, "_im_users", None) or []
    if tab_index < 0 or tab_index >= len(users):
        try:
            from loguru import logger
            logger.debug("[闲鱼-角标] _update_im_tab_unread_ui 跳过: tab_index=%s 越界 len(users)=%s" % (tab_index, len(users)))
        except Exception:
            pass
        return
    u = users[tab_index]
    if not isinstance(u, dict):
        return
    tab_widget = u.get("tab_widget")
    tab_nick = u.get("tab_nick")
    tab_badge = u.get("tab_badge")
    if tab_widget is None and tab_nick is None:
        return
    if tab_badge is None and unread_count > 0:
        try:
            from loguru import logger
            logger.warning("[闲鱼-角标] _update_im_tab_unread_ui tab_index=%s 无 tab_badge，未读=%s 无法显示角标" % (tab_index, unread_count))
        except Exception:
            pass
    try:
        n = max(0, int(unread_count))
        display_name = get_display_name_for_user(main_window, tab_index)
        if n > 0:
            if tab_badge is not None:
                tab_badge.setText(str(n) if n <= 99 else "99+")
                tab_badge.show()
            if tab_nick is not None:
                tab_nick.setText("%s (%d)" % (display_name, n))
                tab_nick.setToolTip("未读 %d 条" % n)
        else:
            if tab_badge is not None:
                tab_badge.setText("")
                tab_badge.hide()
            if tab_nick is not None:
                tab_nick.setText(display_name)
                tab_nick.setToolTip("")
        # 无论该标签在前台还是后台，收到推送后都要刷新 UI 显示；update + repaint 确保后续消息与角标立即重绘
        if tab_widget is not None:
            tab_widget.update()
            tab_widget.repaint()
        if tab_nick is not None:
            tab_nick.update()
            tab_nick.repaint()
        if tab_badge is not None:
            tab_badge.update()
            tab_badge.repaint()
        bar = getattr(main_window, "_im_tab_bar", None)
        if bar is not None and 0 <= tab_index < bar.count():
            bar.update()
            bar.repaint()
    except Exception:
        pass


def build_im_tab(main_window):
    """构建 IM 多用户：账号标签栏 + 内容栈。多用户按 uid 区分：每个标签在收到推送的己方 uid 时绑定到该标签，已发布/待发布等均按当前标签的 uid 识别用户。"""
    main_window._im_users = []
    main_window._current_im_index = 0
    main_window._im_tab_unread = {}
    main_window.web_tabs = None

    class FixedWidthTabBar(QTabBar):
        """每个店铺标签加宽以显示昵称+未读数量（如「昵称 (9)」）；最后一项「添加店铺」较窄；滚轮切换店铺；双击「添加店铺」才添加。"""
        TAB_WIDTH = 200   # 加宽以容纳「昵称 (未读数)」
        ADD_TAB_WIDTH = 90   # 「添加店铺」标签宽度
        EXTRA_WIDTH = 56  # “+” 按钮等

        def tabSizeHint(self, index):
            base = super().tabSizeHint(index)
            if index >= 0 and index == self.count() - 1:
                return QSize(self.ADD_TAB_WIDTH, base.height())
            return QSize(self.TAB_WIDTH, base.height())

        def sizeHint(self):
            base = super().sizeHint()
            n = self.count()
            if n <= 0:
                w = self.EXTRA_WIDTH
            else:
                w = (n - 1) * self.TAB_WIDTH + self.ADD_TAB_WIDTH + self.EXTRA_WIDTH
            return QSize(w, base.height())

        def wheelEvent(self, event):
            """滚轮在标签栏上时切换当前店铺（上一/下一标签）。"""
            try:
                delta = event.angleDelta().y() if hasattr(event, "angleDelta") else 0
            except Exception:
                delta = 0
            if delta == 0:
                super().wheelEvent(event)
                return
            cur = self.currentIndex()
            if delta > 0:
                next_index = max(0, cur - 1)
            else:
                next_index = min(self.count() - 1, cur + 1)
            if next_index != cur:
                self.setCurrentIndex(next_index)
            event.accept()

        def mousePressEvent(self, event):
            """打包版双击「添加店铺」时可能先触发 tabCloseRequested(0)，在按下「添加店铺」时先记时间以便关闭逻辑忽略误触。"""
            try:
                pos = event.position().toPoint() if hasattr(event, "position") else event.pos()
            except Exception:
                pos = event.pos()
            idx = self.tabAt(pos)
            if idx >= 0 and idx == self.count() - 1:
                self._last_add_tab_double_click_time = time.time()
            super().mousePressEvent(event)

        def mouseDoubleClickEvent(self, event):
            """双击「添加店铺」标签时才添加新店铺。"""
            try:
                pos = event.position().toPoint() if hasattr(event, "position") else event.pos()
            except Exception:
                pos = event.pos()
            idx = self.tabAt(pos)
            if idx == self.count() - 1 and callable(getattr(self, "_on_add_tab_double_click", None)):
                # 记录时间，供 _on_im_tab_close_requested 区分「双击添加」与「点关闭钮」；打包版有时会误触发 tabCloseRequested(0)
                self._last_add_tab_double_click_time = time.time()
                self._on_add_tab_double_click()
                self.setCurrentIndex(self.count() - 2)  # 切到新加的店铺
                event.accept()
                return
            super().mouseDoubleClickEvent(event)

    im_tab_bar = FixedWidthTabBar()
    im_tab_bar.setTabsClosable(True)
    im_tab_bar.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Preferred)
    im_content_stack = QStackedWidget()

    def _add_user_tab(label=None, initial_url=None):
        user_index = len(main_window._im_users)
        scroll, profile, view, cookie_dict = build_one_im_user_widget(main_window, user_index, initial_url)
        tab_label = label or ("用户%d" % (user_index + 1))
        tab_avatar = QLabel()
        tab_avatar.setFixedSize(32, 32)
        tab_avatar.setStyleSheet("background:#5ac8fa;border-radius:16px;color:#fff;font-size:14px;font-weight:bold;")
        tab_avatar.setAlignment(Qt.AlignmentFlag.AlignCenter)
        tab_avatar.setText("?")
        tab_nick = QLabel(tab_label)
        tab_nick.setStyleSheet("font-size: 17px;")
        tab_nick.setMinimumWidth(0)
        tab_nick.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        tab_widget = QWidget()
        tab_layout = QHBoxLayout(tab_widget)
        tab_layout.setContentsMargins(4, 2, 4, 2)
        tab_layout.setSpacing(4)
        avatar_container, tab_badge = _make_avatar_with_badge(tab_avatar, tab_widget)
        tab_layout.addWidget(avatar_container)
        tab_layout.addWidget(tab_nick)
        tab_widget.setFixedWidth(FixedWidthTabBar.TAB_WIDTH)
        tab_widget.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        tab_widget.customContextMenuRequested.connect(
            lambda pos, ui=user_index: _on_tab_context_menu(main_window, ui, tab_widget, pos)
        )
        main_window._im_users.append({
            "profile": profile, "view": view, "cookie_dict": cookie_dict,
            "nickname": "", "avatar_url": "", "tab_avatar": tab_avatar, "tab_nick": tab_nick, "tab_widget": tab_widget,
            "tab_badge": tab_badge
        })
        # 插入位置必须与 _im_users 索引一致，否则侧边栏与标签内容错位（A 显示 B、B 显示 A）
        insert_at = user_index
        im_tab_bar.insertTab(insert_at, "")
        plus_index = im_tab_bar.count()
        try:
            im_tab_bar.setTabButton(insert_at, QTabBar.ButtonPosition.LeftSide, tab_widget)
        except Exception:
            im_tab_bar.setTabText(insert_at, tab_label)
        im_content_stack.insertWidget(insert_at, scroll)
        _load_user_info_cache(main_window, user_index)
        if user_index == 0:
            main_window._browser_profile = profile
            main_window._main_webview = view
            main_window.cookie_dict = cookie_dict
        _save_im_tab_count(main_window, len(main_window._im_users))
        return plus_index

    def _add_shared_profile_tab(tab_label, url):
        """用当前标签的 profile 新增一个标签并加载 url（与弹窗同环境，淘宝等可正常加载）。同一 uid 禁止占两个标签。"""
        profile = getattr(main_window, "_browser_profile", None)
        if not profile:
            profile = QWebEngineProfile.defaultProfile()
        cookie_dict = getattr(main_window, "cookie_dict", None) or {}
        uid = (cookie_dict.get("unb") or "").strip()
        if uid:
            existing = _im_tab_index_by_uid(main_window, uid)
            if existing is not None:
                im_tab_bar.setCurrentIndex(existing)
                if hasattr(main_window, "_log") and callable(main_window._log):
                    main_window._log("该账号已在标签中，已切换到对应标签")
                return
        view = ChineseContextMenuWebView(main_window)
        view.setMinimumSize(1280, 560)
        page = TabWebPage(profile, main_window)
        view.setPage(page)
        scroll = QScrollArea(main_window)
        scroll.setWidget(view)
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        scroll.setMinimumWidth(1280)
        scroll.setMinimumHeight(600)
        scroll.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        user_index = len(main_window._im_users)
        tab_avatar = QLabel()
        tab_avatar.setFixedSize(32, 32)
        tab_avatar.setStyleSheet("background:#5ac8fa;border-radius:16px;color:#fff;font-size:14px;font-weight:bold;")
        tab_avatar.setAlignment(Qt.AlignmentFlag.AlignCenter)
        tab_avatar.setText("?")
        tab_nick = QLabel(tab_label)
        tab_nick.setStyleSheet("font-size: 17px;")
        tab_nick.setMinimumWidth(0)
        tab_nick.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        tab_widget = QWidget()
        tab_layout = QHBoxLayout(tab_widget)
        tab_layout.setContentsMargins(4, 2, 4, 2)
        tab_layout.setSpacing(4)
        avatar_container, tab_badge = _make_avatar_with_badge(tab_avatar, tab_widget)
        tab_layout.addWidget(avatar_container)
        tab_layout.addWidget(tab_nick)
        tab_widget.setFixedWidth(im_tab_bar.TAB_WIDTH)
        tab_widget.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        tab_widget.customContextMenuRequested.connect(
            lambda pos, ui=user_index: _on_tab_context_menu(main_window, ui, tab_widget, pos)
        )
        main_window._im_users.append({
            "profile": profile, "view": view, "cookie_dict": cookie_dict,
            "nickname": "", "avatar_url": "", "tab_avatar": tab_avatar, "tab_nick": tab_nick, "tab_widget": tab_widget,
            "tab_badge": tab_badge
        })
        insert_at = user_index
        im_tab_bar.insertTab(insert_at, "")
        try:
            im_tab_bar.setTabButton(insert_at, QTabBar.ButtonPosition.LeftSide, tab_widget)
        except Exception:
            im_tab_bar.setTabText(insert_at, tab_label)
        im_content_stack.insertWidget(insert_at, scroll)
        view.load(QUrl(url))
        _save_im_tab_count(main_window, len(main_window._im_users))
        im_tab_bar.setCurrentIndex(insert_at)
        if hasattr(main_window, "_log") and callable(main_window._log):
            main_window._log("[添加标签] %s 使用当前 profile 加载 %s" % (tab_label, url))

    def _on_im_tab_changed(i):
        if i < 0:
            return
        plus_index = im_tab_bar.count() - 1
        if i == plus_index:
            # 仅单击不添加；添加店铺需双击「添加店铺」标签。若当前已是唯一标签则保持选中，不 setCurrentIndex(-1)
            if plus_index > 0:
                im_tab_bar.setCurrentIndex(plus_index - 1)
            return
        if i >= len(main_window._im_users):
            return
        main_window._current_im_index = i
        im_content_stack.setCurrentIndex(i)
        u = main_window._im_users[i]
        main_window._browser_profile = u["profile"]
        main_window._main_webview = u["view"]
        main_window.cookie_dict = u["cookie_dict"]
        _run_im_links_and_relay_once(main_window)
        # 立即绑定本店商品管理/数据分析与当前标签，避免 _get_web_cookie_then 回调时 _current_im_index 已变导致串店
        try:
            from ui_tab_collected_mgmt import _bind_collected_mgmt_to_current_im_tab
            _bind_collected_mgmt_to_current_im_tab(main_window)
        except Exception:
            pass
        # 若当前正在看采集管理或数据分析，立即按新店铺刷新列表，避免标签已切但数据仍是上一店铺（串流）
        try:
            if getattr(main_window, "main_stack", None) is not None:
                stack_idx = main_window.main_stack.currentIndex()
                if stack_idx == 4 and hasattr(main_window, "collected_mgmt_table"):
                    from ui_tab_collected_mgmt import _refresh_table
                    _refresh_table(main_window)
                elif stack_idx == 6 and hasattr(main_window, "collected_analytics_table"):
                    from ui_tab_collected_mgmt import _refresh_table
                    _refresh_table(main_window, "collected_analytics")
        except Exception:
            pass

        def _after_cookie_and_refresh():
            if hasattr(main_window, "cookie_label") and main_window.cookie_label:
                n = len(main_window.cookie_dict)
                main_window.cookie_label.setText("Cookie: 已获取 (%d 个)" % n if n else "Cookie: 未获取（请先扫码登录）")
            if hasattr(main_window, "_update_sidebar_user_display") and callable(main_window._update_sidebar_user_display):
                main_window._update_sidebar_user_display()
            if hasattr(main_window, "current_user_changed") and main_window.current_user_changed:
                main_window.current_user_changed.emit()

        # 先从当前标签页拉取 Cookie 再刷新本店商品管理，否则 B 账号会沿用 A 的 unb 显示 A 的已发布数量
        if hasattr(main_window, "_get_web_cookie_then") and callable(main_window._get_web_cookie_then):
            main_window._get_web_cookie_then(_after_cookie_and_refresh)
        else:
            _after_cookie_and_refresh()

    def _on_im_tab_close_requested(i):
        plus_index = im_tab_bar.count() - 1
        if i == plus_index or i >= len(main_window._im_users):
            return
        # 打包版点击/双击「添加店铺」时，有时会误触发 tabCloseRequested(0)，导致前面的登录标签被关闭
        if i == 0 and len(main_window._im_users) == 1:
            t = getattr(im_tab_bar, "_last_add_tab_double_click_time", 0)
            if t and (time.time() - t) < 1.0:
                return
            # 若当前选中的是「添加店铺」标签，说明用户正在点添加，误触发的关闭请求忽略
            if im_tab_bar.currentIndex() == plus_index:
                return
        # 允许关闭最后一个店铺标签，关闭后仅剩「双击添加店铺」，双击可再加店铺
        _purge_data_for_im_tab_close(main_window, i)
        _shift_im_tab_unread_after_remove(main_window, i)
        w = im_content_stack.widget(i)
        im_content_stack.removeWidget(w)
        try:
            w.deleteLater()
        except Exception:
            pass
        im_tab_bar.removeTab(i)
        main_window._im_users.pop(i)
        if main_window._current_im_index >= len(main_window._im_users):
            main_window._current_im_index = max(0, len(main_window._im_users) - 1)
        if main_window._im_users and main_window._current_im_index < len(main_window._im_users):
            im_content_stack.setCurrentIndex(main_window._current_im_index)
            u = main_window._im_users[main_window._current_im_index]
            main_window._browser_profile = u["profile"]
            main_window._main_webview = u["view"]
            main_window.cookie_dict = u["cookie_dict"]
            if hasattr(main_window, "cookie_label") and main_window.cookie_label:
                n = len(main_window.cookie_dict)
                main_window.cookie_label.setText("Cookie: 已获取 (%d 个)" % n if n else "Cookie: 未获取（请先扫码登录）")
        else:
            # 已无店铺标签时清空引用，避免沿用已关闭的 webview/cookie
            main_window._browser_profile = None
            main_window._main_webview = None
            main_window.cookie_dict = {}
            if hasattr(main_window, "cookie_label") and main_window.cookie_label:
                main_window.cookie_label.setText("Cookie: 未获取（请先扫码登录）")
        if hasattr(main_window, "_update_sidebar_user_display") and callable(main_window._update_sidebar_user_display):
            main_window._update_sidebar_user_display()
        if hasattr(main_window, "current_user_changed") and main_window.current_user_changed:
            main_window.current_user_changed.emit()
        im_tab_bar.setCurrentIndex(main_window._current_im_index)
        _save_im_tab_count(main_window, len(main_window._im_users))
        for ii in range(len(main_window._im_users)):
            try:
                _update_im_tab_unread_ui(main_window, ii, _get_im_tab_unread(main_window, ii))
            except Exception:
                pass

    # 按上次保存的店铺数量恢复标签。先只建 1 个 tab，其余延迟创建，避免主线程一次性创建多个 WebEngine 导致「未响应」
    _initial_tab_count = _get_im_tab_count(main_window)
    if _initial_tab_count >= 1:
        _add_user_tab("用户1")
    def _add_remaining_im_tabs():
        for i in range(1, _initial_tab_count):
            _add_user_tab(None)
        _save_im_tab_count(main_window, len(main_window._im_users))
    if _initial_tab_count > 1:
        QTimer.singleShot(800, _add_remaining_im_tabs)
    im_tab_bar.addTab("+")
    im_tab_bar.setTabText(im_tab_bar.count() - 1, "双击添加店铺")
    im_tab_bar.setTabToolTip(im_tab_bar.count() - 1, "滚动鼠标可以切换已登录店铺")
    im_tab_bar._on_add_tab_double_click = _add_user_tab

    def _on_add_tab_context_menu(pos):
        """在「双击添加店铺」标签上右键：选择「淘宝」或「闲鱼」则新开对应页面。"""
        idx = im_tab_bar.tabAt(pos)
        if idx != im_tab_bar.count() - 1:
            return
        menu = QMenu(im_tab_bar)
        act_taobao = menu.addAction("淘宝")
        act_xianyu = menu.addAction("闲鱼")
        chosen = menu.exec(im_tab_bar.mapToGlobal(pos))
        if chosen == act_taobao:
            # 用当前 profile 在标签中加载淘宝（与弹窗同环境，可正常显示）
            _add_shared_profile_tab("淘宝", "https://i.taobao.com/my_itaobao")
        elif chosen == act_xianyu:
            _add_user_tab("闲鱼", "https://www.goofish.com/im")
            im_tab_bar.setCurrentIndex(im_tab_bar.count() - 2)

    im_tab_bar.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
    im_tab_bar.customContextMenuRequested.connect(_on_add_tab_context_menu)

    im_tab_bar.currentChanged.connect(_on_im_tab_changed)
    im_tab_bar.tabCloseRequested.connect(_on_im_tab_close_requested)

    tab_bar_container = QWidget()
    tab_bar_container.setMinimumWidth(1280)
    tab_bar_layout = QVBoxLayout(tab_bar_container)
    tab_bar_layout.setContentsMargins(0, 0, 0, 0)
    tab_bar_layout.addWidget(im_tab_bar)

    main_window._im_tab_bar = im_tab_bar
    main_window._im_content_stack = im_content_stack
    main_window._request_close_im_tab = _on_im_tab_close_requested

    def _close_im_tab_and_switch_to(close_index, switch_to_index):
        """关闭指定标签并切换到另一标签（用于重复 uid 时关闭后加的那个）。"""
        if close_index < 0 or close_index >= len(main_window._im_users) or switch_to_index < 0 or switch_to_index >= len(main_window._im_users) or close_index == switch_to_index:
            return
        _purge_data_for_im_tab_close(main_window, close_index)
        _shift_im_tab_unread_after_remove(main_window, close_index)
        w = im_content_stack.widget(close_index)
        im_content_stack.removeWidget(w)
        try:
            w.deleteLater()
        except Exception:
            pass
        im_tab_bar.removeTab(close_index)
        main_window._im_users.pop(close_index)
        if switch_to_index > close_index:
            switch_to_index -= 1
        main_window._current_im_index = switch_to_index
        if main_window._im_users and main_window._current_im_index < len(main_window._im_users):
            im_content_stack.setCurrentIndex(main_window._current_im_index)
            u = main_window._im_users[main_window._current_im_index]
            main_window._browser_profile = u["profile"]
            main_window._main_webview = u["view"]
            main_window.cookie_dict = u.get("cookie_dict") or {}
            if hasattr(main_window, "cookie_label") and main_window.cookie_label:
                n = len(main_window.cookie_dict)
                main_window.cookie_label.setText("Cookie: 已获取 (%d 个)" % n if n else "Cookie: 未获取（请先扫码登录）")
        if hasattr(main_window, "_update_sidebar_user_display") and callable(main_window._update_sidebar_user_display):
            main_window._update_sidebar_user_display()
        if hasattr(main_window, "current_user_changed") and main_window.current_user_changed:
            main_window.current_user_changed.emit()
        im_tab_bar.setCurrentIndex(main_window._current_im_index)
        _save_im_tab_count(main_window, len(main_window._im_users))
        for ii in range(len(main_window._im_users)):
            try:
                _update_im_tab_unread_ui(main_window, ii, _get_im_tab_unread(main_window, ii))
            except Exception:
                pass
        if hasattr(main_window, "_log") and callable(main_window._log):
            main_window._log("该账号已在其他标签中，已关闭重复标签并切换")

    main_window._close_im_tab_and_switch_to = _close_im_tab_and_switch_to
    _update_im_tab_visibility(main_window)
    # 视窗从后台回到前台时重绘所有标签未读角标（后台时可能未重绘）
    main_window._im_activate_filter = _ImWindowActivateFilter(main_window)
    main_window.installEventFilter(main_window._im_activate_filter)

    main_window._slider_processing = False
    main_window._slider_cooldown_until = 0.0
    main_window._slider_check_count = 0
    # 单一周期定时器：消息队列轮询（JS→Qt 必须轮询）；错峰：每 tick 只轮询一个 tab，间隔 400ms，多 tab 时每 tab 约 800ms 轮一次
    main_window._im_tick_timer = QTimer(main_window)
    main_window._im_poll_tab_index = 0
    def _on_im_tick():
        users = getattr(main_window, "_im_users", None) or []
        if users:
            n = len(users)
            idx = main_window._im_poll_tab_index % n
            main_window._im_poll_tab_index += 1
            u = users[idx]
            v = u.get("view") if isinstance(u, dict) else None
            if v and v.page():
                _poll_observer_queue(main_window, poll_only_tab=(v, idx))
        else:
            v = getattr(main_window, "_main_webview", None)
            if v and v.page():
                _poll_observer_queue(main_window, poll_only_tab=(v, 0))
        # _check_slider_trigger(main_window)  # 过滑块已注释，需恢复时取消本行注释
    main_window._im_tick_timer.timeout.connect(_on_im_tick)
    main_window._im_tick_timer.start(400)
    main_window.inject_pending_result_signal.connect(lambda result: _inject_pending_result(main_window, result))

    def _on_relay_after_persist():
        """主线程：上家回复落库成功后执行转聊（handler+注入）。"""
        try:
            from loguru import logger
            cb = getattr(main_window, "_relay_after_persist_callback", None)
            if callable(cb):
                logger.info("[闲鱼-转聊] 上家回复 落库成功回调 开始执行转聊（主线程）")
                main_window._relay_after_persist_callback = None
                cb()
                logger.info("[闲鱼-转聊] 上家回复 落库成功回调 转聊执行完毕")
            else:
                logger.debug("[闲鱼-转聊] relay_after_persist 无待执行回调")
        except Exception as e:
            try:
                from loguru import logger
                import traceback
                logger.warning("[闲鱼-转聊] 上家回复落库成功回调异常: %s\n%s" % (e, traceback.format_exc()))
            except Exception:
                pass
    if hasattr(main_window, "relay_after_persist_signal"):
        main_window.relay_after_persist_signal.connect(_on_relay_after_persist)

    def _on_im_delete_finished(result, my_item_id, my_shop_id_override):
        """主线程：IM 删除后台完成后写库、打日志。"""
        from ui_tab_collected_mgmt import _delete_my_shop_item_from_db
        if result and result.get("success"):
            _delete_my_shop_item_from_db(main_window, my_item_id, my_shop_id_override=my_shop_id_override)
            main_window._log("删除商品 已静默完成 item_id=%s（店铺商品与本地已发布已删除）" % my_item_id)
        else:
            main_window._log("删除商品 失败 item_id=%s %s" % (my_item_id, (result or {}).get("error", "未知")))

    if hasattr(main_window, "im_delete_finished"):
        main_window.im_delete_finished.connect(_on_im_delete_finished)

    main_window._create_popup_page = lambda url=None, title=None: _create_popup_page(main_window, url, title)
    main_window._add_browser_tab_and_get_page = lambda: _add_browser_tab_and_get_page(main_window)
    main_window._add_browser_tab = lambda url=None: _add_browser_tab(main_window, url)
    main_window._current_webview = lambda: _current_webview(main_window)
    main_window._browser_back = lambda: (_current_webview(main_window).back() if _current_webview(main_window) else None)
    main_window._browser_forward = lambda: (_current_webview(main_window).forward() if _current_webview(main_window) else None)
    main_window._browser_refresh = lambda: (_current_webview(main_window).reload() if _current_webview(main_window) else None)
    main_window._current_webview_load = lambda url: (_current_webview(main_window).load(QUrl(url)) if _current_webview(main_window) else None)

    return (tab_bar_container, im_content_stack)
