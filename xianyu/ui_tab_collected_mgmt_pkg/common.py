# 商品管理/数据分析页共用：DB、日志、分页、时间、店铺解析、失败列表解析、样式常量
from __future__ import annotations

import os
import re
import sys
from datetime import datetime, timezone, timedelta

from PyQt6.QtGui import QTextCursor

# 闲鱼商品详情页 / 个人页 URL 模板
GOOFISH_ITEM_URL = "https://www.goofish.com/item?&id={item_id}"
GOOFISH_PERSONAL_URL = "https://www.goofish.com/personal?&userId={user_id}"
# 1688 商品详情页（源商品ID 为 offer_id 时用）
ALIBABA_1688_OFFER_URL = "https://detail.1688.com/offer/{offer_id}.html"

_SCRIPT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_DEBUG_LOG_DIR = os.path.dirname(sys.executable) if getattr(sys, "frozen", False) else _SCRIPT_DIR
_BEIJING_OFFSET = timedelta(hours=8)

# 按钮样式常量（去重复）
BTN_STYLE_NORMAL = "QPushButton { padding: 6px 12px; }"
BTN_STYLE_ACTIVE = "QPushButton { background: #E91E63; color: white; padding: 6px 12px; }"
BTN_STYLE_PENDING = "QPushButton { background: #4CAF50; color: white; padding: 6px 12px; }"
BTN_STYLE_SYNC = "QPushButton { background: #9C27B0; color: white; padding: 6px 12px; }"
BTN_STYLE_DOWNSHELF = "QPushButton { background: #ff9800; color: white; padding: 6px 12px; }"
BTN_STYLE_DELETE = "QPushButton { background: #f44336; color: white; padding: 6px 12px; }"
BTN_STYLE_FETCH = "QPushButton { background: #2196F3; color: white; padding: 6px 12px; }"


def _publish_debug_log(msg: str) -> None:
    try:
        path = os.path.join(_DEBUG_LOG_DIR, "publish_debug.log")
        with open(path, "a", encoding="utf-8") as f:
            f.write("[%s] %s\n" % (datetime.now().strftime("%H:%M:%S.%f")[:-3], msg))
            f.flush()
    except Exception:
        pass
    print("[发布调试] " + msg, flush=True)


def _db(main_window):
    if getattr(main_window, "get_current_db", None):
        return main_window.get_current_db()
    from db import db_manager
    return db_manager


def _mgmt_log(main_window, msg: str, tab_prefix: str | None = None) -> None:
    if tab_prefix is None:
        tab_prefix = getattr(main_window, "_refresh_tab_prefix", "collected_mgmt")
    # 商品管理：按店铺标签隔离日志，当前标签的日志只追加到该标签缓冲区，切换标签时只显示该标签的日志
    if tab_prefix == "collected_mgmt":
        im_index = getattr(main_window, "_current_im_index", 0)
        if not hasattr(main_window, "collected_mgmt_log_buffers"):
            main_window.collected_mgmt_log_buffers = {}
        buf = main_window.collected_mgmt_log_buffers.setdefault(im_index, [])
        buf.append(msg)
        te = getattr(main_window, "collected_mgmt_log", None)
        current = getattr(main_window, "_current_im_index", 0)
        if te and current == im_index:
            te.append(msg)
            c = te.textCursor()
            c.movePosition(QTextCursor.MoveOperation.End)
            te.setTextCursor(c)
            te.ensureCursorVisible()
        main_window._log(msg)
        return
    # 数据分析：按店铺标签隔离日志，与商品管理一致，切换店铺标签只显示当前标签的日志
    if tab_prefix == "collected_analytics":
        im_index = getattr(main_window, "_current_im_index", 0)
        if not hasattr(main_window, "collected_analytics_log_buffers"):
            main_window.collected_analytics_log_buffers = {}
        buf = main_window.collected_analytics_log_buffers.setdefault(im_index, [])
        buf.append(msg)
        te = getattr(main_window, "collected_analytics_log", None)
        current = getattr(main_window, "_current_im_index", 0)
        if te and current == im_index:
            te.append(msg)
            c = te.textCursor()
            c.movePosition(QTextCursor.MoveOperation.End)
            te.setTextCursor(c)
            te.ensureCursorVisible()
        main_window._log(msg)
        return
    log_attr = f"{tab_prefix}_log"
    if getattr(main_window, log_attr, None):
        te = getattr(main_window, log_attr)
        te.append(msg)
        c = te.textCursor()
        c.movePosition(QTextCursor.MoveOperation.End)
        te.setTextCursor(c)
        te.ensureCursorVisible()
    main_window._log(msg)


def _refresh_collected_mgmt_log_for_im_index(main_window) -> None:
    """切换店铺标签后调用：只显示当前标签对应的操作日志。"""
    te = getattr(main_window, "collected_mgmt_log", None)
    if not te:
        return
    im_index = getattr(main_window, "_current_im_index", 0)
    buffers = getattr(main_window, "collected_mgmt_log_buffers", None) or {}
    lines = buffers.get(im_index, [])
    te.setPlainText("\n".join(lines))
    c = te.textCursor()
    c.movePosition(QTextCursor.MoveOperation.End)
    te.setTextCursor(c)
    te.ensureCursorVisible()


def _refresh_collected_analytics_log_for_im_index(main_window) -> None:
    """切换店铺标签后调用：数据分析页操作日志只显示当前标签对应的日志。"""
    te = getattr(main_window, "collected_analytics_log", None)
    if not te:
        return
    im_index = getattr(main_window, "_current_im_index", 0)
    buffers = getattr(main_window, "collected_analytics_log_buffers", None) or {}
    lines = buffers.get(im_index, [])
    te.setPlainText("\n".join(lines))
    c = te.textCursor()
    c.movePosition(QTextCursor.MoveOperation.End)
    te.setTextCursor(c)
    te.ensureCursorVisible()


def _clear_collected_mgmt_log_current_tag(main_window) -> None:
    """清空当前店铺标签的操作日志（仅当前标签，不影响其他标签）。"""
    if not hasattr(main_window, "collected_mgmt_log_buffers"):
        main_window.collected_mgmt_log_buffers = {}
    im_index = getattr(main_window, "_current_im_index", 0)
    main_window.collected_mgmt_log_buffers[im_index] = []
    _refresh_collected_mgmt_log_for_im_index(main_window)


def _clear_collected_analytics_log_current_tag(main_window) -> None:
    """清空当前店铺标签在数据分析页的操作日志。"""
    if not hasattr(main_window, "collected_analytics_log_buffers"):
        main_window.collected_analytics_log_buffers = {}
    im_index = getattr(main_window, "_current_im_index", 0)
    main_window.collected_analytics_log_buffers[im_index] = []
    _refresh_collected_analytics_log_for_im_index(main_window)


def _get_publish_filter(main_window, tab_prefix: str | None = None) -> str:
    if tab_prefix is None:
        tab_prefix = getattr(main_window, "_refresh_tab_prefix", "collected_mgmt")
    return getattr(main_window, f"{tab_prefix}_publish_filter", "pending")


def _get_page_size(main_window, tab_prefix: str | None = None) -> int:
    if tab_prefix is None:
        tab_prefix = getattr(main_window, "_refresh_tab_prefix", "collected_mgmt")
    return int(getattr(main_window, f"{tab_prefix}_page_size", 500))


def _get_search_keyword(main_window, tab_prefix: str | None = None) -> str:
    if tab_prefix is None:
        tab_prefix = getattr(main_window, "_refresh_tab_prefix", "collected_mgmt")
    inp = getattr(main_window, f"{tab_prefix}_item_input", None)
    if inp is None:
        return ""
    return (inp.text() or "").strip()


def _format_ts_to_beijing(ts_str, from_db=False):
    """将时间转为北京时间（UTC+8）后按 MM-DD HH:MM 显示。
    支持 datetime 对象（naive 视为 UTC）、YYYY-MM-DD HH:MM[:SS] 等字符串（视为 UTC）。
    from_db=True：该值来自本程序数据库（如 my_shop_items.updated_at、collected_items.created_at）。
    MySQL 的 NOW() 常为服务器本地时间（北京时间），不再 +8，仅按原值格式化显示。"""
    _ts_fmt = "%m-%d %H:%M"

    def _utc_to_beijing_str(dt_utc):
        if getattr(dt_utc, "tzinfo", None) is None:
            dt_utc = dt_utc.replace(tzinfo=timezone.utc)
        dt_beijing = dt_utc + _BEIJING_OFFSET
        return dt_beijing.strftime(_ts_fmt)

    def _local_fmt(dt_naive):
        """仅格式化，不转换时区（假定已是本地/北京时间）。"""
        if getattr(dt_naive, "tzinfo", None) is not None:
            dt_naive = dt_naive.replace(tzinfo=None)
        return dt_naive.strftime(_ts_fmt)

    if ts_str is None:
        return "-"
    # 数字时间戳（秒或毫秒）：闲鱼 API 的 createTime/publishTime，按 UTC 转北京时间
    try:
        if isinstance(ts_str, (int, float)) and ts_str > 0:
            t = float(ts_str) / 1000.0 if ts_str > 1e12 else float(ts_str)
            dt_utc = datetime.fromtimestamp(t, tz=timezone.utc)
            return _utc_to_beijing_str(dt_utc)
    except (ValueError, TypeError, OSError):
        pass
    if hasattr(ts_str, "strftime"):
        try:
            return _local_fmt(ts_str) if from_db else _utc_to_beijing_str(ts_str)
        except Exception:
            s = str(ts_str) if ts_str else "-"
            if not s or s == "-":
                return "-"
            ts_str = s
    if not isinstance(ts_str, str):
        ts_str = str(ts_str) if ts_str else "-"
    s = (ts_str or "").strip()
    if not s or s == "-":
        return "-"
    # 先尝试 strptime 常见格式
    for fmt, take in (("%Y-%m-%d %H:%M:%S", 19), ("%Y-%m-%dT%H:%M:%S", 19), ("%Y-%m-%d %H:%M", 16)):
        try:
            part = s[:take].replace("T", " ")
            dt = datetime.strptime(part, fmt.replace("T", " "))
            return _local_fmt(dt) if from_db else _utc_to_beijing_str(dt.replace(tzinfo=timezone.utc))
        except (ValueError, TypeError):
            continue
    if re.match(r"\d{4}-\d{2}-\d{2}.+\d{2}:\d{2}:\d{2}\.\d", s):
        try:
            dt = datetime.strptime(s[:26].replace("T", " "), "%Y-%m-%d %H:%M:%S.%f")
            return _local_fmt(dt) if from_db else _utc_to_beijing_str(dt.replace(tzinfo=timezone.utc))
        except (ValueError, TypeError):
            pass
    m = re.match(r"(\d{4})-(\d{2})-(\d{2})\s+(\d{2}):(\d{2})(?::(\d{2}))?(?:\.\d+)?", s)
    if m:
        try:
            y, mo, d, h, mi = int(m.group(1)), int(m.group(2)), int(m.group(3)), int(m.group(4)), int(m.group(5))
            sec = int(m.group(6)) if m.group(6) else 0
            dt = datetime(y, mo, d, h, mi, sec)
            return _local_fmt(dt) if from_db else _utc_to_beijing_str(dt.replace(tzinfo=timezone.utc))
        except (ValueError, TypeError):
            pass
    m2 = re.match(r"(\d{2})-(\d{2})\s+(\d{2}):(\d{2})(?::(\d{2}))?", s)
    if m2:
        try:
            y = datetime.now().year
            mo, d = int(m2.group(1)), int(m2.group(2))
            h, mi = int(m2.group(3)), int(m2.group(4))
            sec = int(m2.group(5)) if m2.group(5) else 0
            dt = datetime(y, mo, d, h, mi, sec)
            return _local_fmt(dt) if from_db else _utc_to_beijing_str(dt.replace(tzinfo=timezone.utc))
        except (ValueError, TypeError):
            pass
    return s


def _shop_item_sort_key(x):
    db_id = x.get("_db_id")
    n = int(db_id) if db_id is not None and str(db_id).strip().isdigit() else 0
    return (-n, x.get("itemId") or "")


def _format_batch_result_msg(success_list, fail_list, action_name: str = "完成"):
    succ, fail = len(success_list), len(fail_list)
    msg = f"{action_name}  成功: {succ} 个  失败: {fail} 个"
    if fail_list:
        msg += f"\n失败 ID: {', '.join(str(x) for x in fail_list[:10])}"
        if fail > 10:
            msg += f" 等{fail}个"
    return (msg, msg)


def _item_matches_search(item, keyword, mode: str) -> bool:
    if not keyword:
        return True
    k = keyword.lower()
    if mode == "shop":
        return (
            k in (item.get("title") or "").lower()
            or k in (item.get("_keyword_category") or "").lower()
            or k in str(item.get("itemId") or "").lower()
            or k in str(item.get("_source_item_id") or "").lower()
            or k in str(item.get("_source_shop_id") or "").lower()
        )
    return (
        k in (item.get("title") or "").lower()
        or k in (item.get("keyword_category") or "").lower()
        or k in str(item.get("my_item_id") or "").lower()
        or k in str(item.get("source_item_id") or "").lower()
        or k in str(item.get("source_shop_id") or "").lower()
        or k in str(item.get("id") or "").lower()
    )


def parse_fail_ids(fail_ids) -> tuple[list[int], list[str]]:
    """将 collected_mgmt_last_publish_fail_ids 解析为 (exclude_collect_ids, exclude_source_item_ids)。"""
    exclude_collect_ids = []
    exclude_source_item_ids = []
    for s in (fail_ids or set()):
        s = str(s).strip()
        if s.startswith("id="):
            try:
                exclude_collect_ids.append(int(s[3:].strip()))
            except ValueError:
                pass
        elif s:
            exclude_source_item_ids.append(s)
    return (exclude_collect_ids, exclude_source_item_ids)


def _load_detail_pull_records(main_window):
    try:
        return _db(main_window).get_detail_pull_records()
    except Exception:
        return {}


def _save_detail_pull_record(main_window, item_id: str) -> None:
    item_id = str(item_id or "").strip()
    if not item_id:
        return
    try:
        _db(main_window).add_detail_pull_record(item_id)
    except Exception:
        pass


def _load_item_detail_cache(main_window):
    try:
        return _db(main_window).get_all_item_detail_cache()
    except Exception:
        return {}


def _save_item_detail_cache(main_window, item_id: str, detail: dict) -> None:
    item_id = str(item_id or "").strip()
    if not item_id or not detail:
        return
    try:
        _db(main_window).set_item_detail_cache(item_id, detail)
    except Exception:
        pass


def _merge_item_detail_cache_into_items(main_window, items: list) -> None:
    cache = _load_item_detail_cache(main_window)
    for it in items:
        mid = str(it.get("itemId") or "")
        if not mid:
            continue
        entry = cache.get(mid)
        if not entry or not isinstance(entry, dict):
            continue
        for key in ("browseCnt", "soldCnt", "wantCnt", "collectCnt", "quantity"):
            if key in entry:
                it[key] = entry[key]


# 本进程内已尝试写入过的 (unb, nickname)，避免表格每行渲染都重复调用远端库导致刷屏
_persist_shop_nickname_done: set = set()


def _persist_shop_nickname_once(main_window, shop_id, nickname) -> None:
    shop_id = (shop_id or "").strip()
    nickname = (nickname or "").strip()
    if not shop_id or not nickname or nickname == shop_id:
        return
    key = (shop_id, nickname)
    if key in _persist_shop_nickname_done:
        return
    try:
        from ui_tab_settings import _get_current_user_id
        user_id = _get_current_user_id()
        if user_id is None:
            return
        db = _db(main_window)
        if getattr(db, "update_shop_nickname_by_unb", None):
            ok = db.update_shop_nickname_by_unb(user_id, shop_id, nickname)
            if ok:
                _persist_shop_nickname_done.add(key)
    except Exception:
        pass


def _get_shop_id_to_nickname(main_window):
    try:
        from ui_tab_settings import _get_current_user_id
        user_id = _get_current_user_id()
        if user_id is not None:
            db = _db(main_window)
            if getattr(db, "get_shops_unb_to_nickname", None):
                return dict(db.get_shops_unb_to_nickname(user_id) or {})
    except Exception:
        pass
    return {}


def _resolve_my_shop_id_by_index(main_window, im_index: int) -> str:
    users = getattr(main_window, "_im_users", None) or []
    if not users or im_index < 0 or im_index >= len(users):
        return ""
    u = users[im_index]
    unb = str((u.get("cookie_dict") or {}).get("unb") or u.get("page_unb") or "").strip()
    return unb or ""


def get_pending_allowed_collector_usernames(db) -> list | None:
    """待发/失败角标：仅当前登录软件账号的 username（与入库时「采集人」一致）。谁登录只看谁采的数据，不按 user_id、不按代理子账号合并。
    未登录返回 []。用于 pending_collector_usernames；1688 待发仅按采集人过滤（不再 OR user_id）。"""
    try:
        from auth_local import get_current_user, get_current_username
        cur = get_current_user()
        username = ""
        if cur and cur.get("user_id") is not None:
            username = (str(cur.get("username") or "")).strip()
        if not username:
            username = (get_current_username() or "").strip()
        return [username] if username else []
    except Exception:
        return []


def get_collected_scope_user_ids(db) -> list:
    """闲鱼 collected_items 列表按软件登录账号隔离：返回当前会话可见的 user_id 列表。
    普通用户仅本人；代理含名下子账号；未登录返回 []（列表为空）。"""
    try:
        from auth_local import get_current_user
        cur = get_current_user()
        if not cur or cur.get("user_id") is None:
            return []
        uid = int(cur["user_id"])
        role = (str(cur.get("role") or "").strip().lower() or "user")
        if role == "agent":
            out = [uid]
            if getattr(db, "list_users_by_parent", None):
                for u in db.list_users_by_parent(uid) or []:
                    cid = u.get("user_id")
                    if cid is None:
                        continue
                    try:
                        cid = int(cid)
                    except (TypeError, ValueError):
                        continue
                    if cid not in out:
                        out.append(cid)
            return out
        return [uid]
    except Exception:
        return []


def _bind_collected_mgmt_to_current_im_tab(main_window) -> None:
    """以标签栏 currentIndex() 为唯一来源确定当前店铺，避免依赖可能被异步改写的 _current_im_index。"""
    users = getattr(main_window, "_im_users", None) or []
    idx = None
    bar = getattr(main_window, "_im_tab_bar", None)
    if bar is not None and hasattr(bar, "currentIndex") and users:
        cur = bar.currentIndex()
        plus_index = bar.count() - 1 if hasattr(bar, "count") else -1
        if 0 <= cur < len(users) and cur != plus_index:
            idx = cur
    if idx is None:
        idx = getattr(main_window, "_current_im_index", 0)
    if idx is None or idx < 0 or idx >= len(users):
        idx = 0
    main_window._collected_mgmt_bound_im_index = idx
    main_window._collected_mgmt_bound_my_shop_id = _resolve_my_shop_id_by_index(main_window, idx)
    # 数据分析页按店铺隔离：切换标签后清空在售/已下架缓存，避免串店铺
    setattr(main_window, "collected_analytics_onsale_cache", None)
    setattr(main_window, "collected_analytics_pulloff_cache", None)
    _refresh_collected_mgmt_log_for_im_index(main_window)
    _refresh_collected_analytics_log_for_im_index(main_window)


def _resolve_my_shop_id(main_window) -> str:
    """解析当前店铺 ID（用于已发布等按店铺维度的数据）。优先用界面标签栏的 currentIndex，避免与 _current_im_index 不同步导致已发串流。"""
    users = getattr(main_window, "_im_users", None) or []
    if len(users) > 0:
        # 优先与界面一致：用 tab 栏当前选中下标（排除末尾「双击添加店铺」）
        idx = None
        bar = getattr(main_window, "_im_tab_bar", None)
        if bar is not None and hasattr(bar, "currentIndex"):
            cur = bar.currentIndex()
            plus_index = bar.count() - 1 if hasattr(bar, "count") else -1
            if 0 <= cur < len(users) and cur != plus_index:
                idx = cur
        if idx is None:
            idx = getattr(main_window, "_current_im_index", None)
        if idx is None:
            idx = 0
        if idx < 0 or idx >= len(users):
            idx = 0
        unb = _resolve_my_shop_id_by_index(main_window, idx)
        if unb:
            return unb
    my_shop_id = ""
    if getattr(main_window, "cookie_dict", None):
        my_shop_id = str((main_window.cookie_dict.get("unb") or "")).strip()
    return my_shop_id or ""


def parse_page_size_from_combo_text(text: str) -> int:
    """从每页条数下拉框文本解析 20/100/300/500，默认 20。"""
    text = (text or "").strip()
    try:
        n = int(text)
        if n in (20, 100, 300, 500):
            return n
        return 20
    except ValueError:
        if "500" in text:
            return 500
        if "300" in text:
            return 300
        if "100" in text:
            return 100
        return 20
