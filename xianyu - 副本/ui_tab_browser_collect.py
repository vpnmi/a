#!/usr/bin/env python3
"""
浏览器采集标签页：单商品 / 关键字 / 整店采集到数据库。
通过比特浏览器 + Playwright 采集详情，与商品采集功能相同，仅采集方法不同。
单商品：纯浏览器采集；关键字/整店：先用 Cookie 获取 ID 列表，再用浏览器采集详情。
"""

import json
import os
import re
import threading
import time

from loguru import logger

from PyQt6.QtWidgets import (
    QApplication, QWidget, QVBoxLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton, QTextEdit, QMessageBox,
    QCheckBox,
)

# 浏览器采集：挤爆时 bite 自动换 IP+指纹重启，无需暂停防挤爆
# 复用商品采集的 source_json 构建逻辑
from ui_tab_collect import _build_source_json_from_detail


def _browser_collect_log(main_window, msg: str):
    """写入浏览器采集页日志"""
    if getattr(main_window, "browser_collect_result", None):
        main_window.browser_collect_result.append(msg)
        main_window.browser_collect_result.ensureCursorVisible()
    main_window._log(msg)


def _db(main_window):
    """当前用户对应的 DB（多用户数据隔离）。"""
    if getattr(main_window, "get_current_db", None):
        return main_window.get_current_db()
    from db import db_manager
    return db_manager


def _browser_collect_user_id():
    try:
        from ui_tab_settings import _get_current_user_id
        return _get_current_user_id()
    except Exception:
        return None


def _bite_raw_to_fetch_format(raw: dict, item_id: str, ok: bool) -> dict:
    """将 bite 采集的 raw 转为 fetch_item_detail 的 result 格式"""
    if not ok or not raw:
        return {"success": False, "error": "未知", "item_id": item_id}
    try:
        from fetch_item_detail import _parse_detail
        parsed = _parse_detail(raw)
        return {"success": True, "raw": raw, "data": parsed, "item_id": item_id}
    except Exception as e:
        return {"success": False, "error": str(e), "item_id": item_id}


def _bite_result_to_fetch_format(bite_result: dict, item_id: str) -> dict:
    """将 bite 采集结果转为 fetch_item_detail 的 result 格式，供 _build_source_json_from_detail 使用"""
    if not bite_result.get("ok"):
        return {"success": False, "error": bite_result.get("error", "未知"), "item_id": item_id}
    raw = bite_result.get("raw") or {}
    try:
        from fetch_item_detail import _parse_detail
        parsed = _parse_detail(raw)
        return {"success": True, "raw": raw, "data": parsed, "item_id": item_id}
    except Exception as e:
        return {"success": False, "error": str(e), "item_id": item_id}


def _do_browser_collect_single(main_window):
    """单商品采集：纯浏览器（bite）"""
    item_arg = main_window.browser_collect_single_input.text().strip()
    item_id = main_window._extract_item_id(item_arg)
    if not item_id:
        QMessageBox.warning(main_window, "提示", "请输入有效的商品 ID 或 URL")
        return

    _browser_collect_log(main_window, f"[浏览器采集-单商品] 开始 item_id={item_id}")

    off_screen = getattr(main_window, "browser_collect_off_screen_check", None) and main_window.browser_collect_off_screen_check.isChecked()

    def run_in_thread():
        sig = getattr(main_window, "browser_collect_log_msg", None)
        fin = getattr(main_window, "browser_collect_finished", None)
        if not sig or not fin:
            return
        try:
            from bite.collector import collect as bite_collect
            db = _db(main_window)

            bite_result = bite_collect(item_id_or_url=item_id, log_fn=lambda m: sig.emit(m), off_screen=off_screen)
            result = _bite_result_to_fetch_format(bite_result, item_id)

            if not result.get("success"):
                err = result.get("error", "未知")
                logger.warning(f"[浏览器采集-单商品] 详情解析失败 item_id={item_id}: {err}")
                sig.emit(f"[浏览器采集-单商品] 失败: {err}")
                fin.emit({"ok": False, "error": err})
                return

            data = result.get("data", {})
            source_shop_id, source_json_str = _build_source_json_from_detail(result)
            my_shop_id = str(main_window.cookie_dict.get("unb") or "")
            title = (data.get("title") or "")[:256]
            mine_obj = {"collect_time": time.strftime("%Y-%m-%d %H:%M:%S"), "关联转聊": False, "remark": ""}
            mine_json_str = json.dumps(mine_obj, ensure_ascii=False)
            uid = _browser_collect_user_id()

            from auth_local import get_current_username
            row_id = db.insert_collected_item(
                source_shop_id=source_shop_id, source_item_id=item_id, my_shop_id=my_shop_id,
                title=title, source_json=source_json_str, mine_json=mine_json_str, user_id=uid,
                collector_username=get_current_username(),
            )
            db_path = os.path.abspath(getattr(db, 'db_path', '?'))
            logger.info(f"[浏览器采集-单商品] 入库成功 item_id={item_id} id={row_id} db={db_path} 标题={title[:30]}...")
            sig.emit(f"[浏览器采集-单商品] 已入库 id={row_id} db={db_path} 标题={title[:30]}...")
            if row_id:
                try:
                    n = db.sync_collected_rows_to_remote([row_id])
                    if n:
                        sig.emit("[采集同步] 本任务 1 条已同步到远程数据库")
                    unb = str(main_window.cookie_dict.get("unb") or "").strip()
                    if unb:
                        all_cookies = db.get_all_cookies()
                        cookie_id = None
                        for cid, val in (all_cookies or {}).items():
                            if val and unb in str(val):
                                cookie_id = str(cid)
                                break
                        if cookie_id:
                            ni = db.sync_item_info_batch_to_remote(cookie_id, [str(item_id)])
                            if ni:
                                sig.emit("[采集同步] 本任务 1 条商品详情已同步到远程数据库")
                except Exception as e:
                    sig.emit(f"[采集同步] 同步到远程失败: {e}")
            fin.emit({"ok": True, "total_items": 1, "total_saved": 1})
        except Exception as e:
            logger.error(f"[浏览器采集-单商品] 异常 item_id={item_id}: {type(e).__name__}: {e}")
            sig.emit(f"[浏览器采集-单商品] 异常: {type(e).__name__}: {e}")
            fin.emit({"ok": False, "error": str(e)})

    threading.Thread(target=run_in_thread, daemon=True).start()


def _do_browser_collect_by_keyword(main_window):
    """关键字采集：Cookie 获取列表 + 浏览器采集详情"""
    def after():
        if not main_window._need_cookie():
            return
        keyword = main_window.browser_collect_keyword_input.text().strip()
        if not keyword:
            QMessageBox.warning(main_window, "提示", "请输入搜索关键字")
            return
        try:
            pages_raw = (main_window.browser_collect_keyword_pages_input.text() or "1").strip()
            max_pages = max(1, min(100, int(pages_raw)))
        except (TypeError, ValueError):
            max_pages = 1
        pause_input = getattr(main_window, "browser_collect_keyword_pause_input", None)
        try:
            pause_raw = (pause_input.text() or "20").strip() if pause_input else "20"
            pause_sec = max(0, min(600, int(pause_raw)))
        except (TypeError, ValueError):
            pause_sec = 20

        off_screen = getattr(main_window, "browser_collect_off_screen_check", None) and main_window.browser_collect_off_screen_check.isChecked()
        try:
            concurrency = max(1, min(6, int((main_window.browser_collect_concurrency_input.text() or "1").strip())))
        except (TypeError, ValueError):
            concurrency = 1

        def run_in_thread():
            sig = getattr(main_window, "browser_collect_log_msg", None)
            fin = getattr(main_window, "browser_collect_finished", None)
            if not sig or not fin:
                return
            try:
                import asyncio
                from xianyu_browser_helpers import do_fetch_search_results
                from bite.collector import collect_batch as bite_collect_batch
                db = _db(main_window)

                skip_ids = db.get_all_collected_item_ids_to_skip()
                sig.emit(f"[浏览器采集-关键字] 开始 keyword={keyword} 采集 {max_pages} 页，已加载 {len(skip_ids)} 条历史ID")
                my_shop_id = str(main_window.cookie_dict.get("unb") or "")
                mine_obj = {"collect_time": time.strftime("%Y-%m-%d %H:%M:%S"), "关联转聊": False, "remark": ""}
                mine_json_str = json.dumps(mine_obj, ensure_ascii=False)
                uid = _browser_collect_user_id()
                total_saved = 0
                total_items = 0
                total_skipped = 0
                detail_count = 0
                saved_row_ids = []
                cookie_str = main_window.cookie_str

                for page in range(1, max_pages + 1):
                    sig.emit(f"[浏览器采集-关键字] 第 {page}/{max_pages} 页")
                    search_result = asyncio.run(do_fetch_search_results(keyword, page, cookie_str))
                    if not search_result.get("success"):
                        err = search_result.get("error", "未知")
                        logger.warning(f"[浏览器采集-关键字] 第{page}页搜索失败: {err}")
                        sig.emit(f"[浏览器采集-关键字] 第{page}页搜索失败: {err}")
                        continue
                    items = search_result.get("items") or []
                    if not items:
                        sig.emit(f"[浏览器采集-关键字] 第{page}页无结果")
                        continue
                    total_items += len(items)
                    item_ids_to_collect = []
                    item_titles = {}
                    for it in items:
                        item_id = str(it.get("itemId") or "")
                        if not item_id:
                            continue
                        if item_id in skip_ids:
                            total_skipped += 1
                            sig.emit(f"[浏览器采集-关键字] 第{page}页 跳过 item_id={item_id}（已采集）")
                            continue
                        item_ids_to_collect.append(item_id)
                        item_titles[item_id] = it.get("title") or ""

                    if not item_ids_to_collect:
                        continue

                    sig.emit(f"[浏览器采集-关键字] 第{page}页 共用浏览器采集 {len(item_ids_to_collect)} 条")

                    def on_item(item_id, bite_result):
                        nonlocal detail_count, total_saved
                        detail_count += 1
                        try:
                            result = _bite_raw_to_fetch_format(
                                bite_result.get("raw"), item_id, bite_result.get("ok")
                            )
                            if not result.get("success"):
                                err = result.get('error', '未知')
                                logger.warning(f"[浏览器采集-关键字] 详情解析失败 item_id={item_id}: {err}")
                                sig.emit(f"  详情失败 item_id={item_id}: {err}")
                                return
                            data = result.get("data", {})
                            source_shop_id, source_json_str = _build_source_json_from_detail(result)
                            title = (data.get("title") or item_titles.get(item_id, ""))[:256]
                            from auth_local import get_current_username
                            row_id = db.insert_collected_item(
                                source_shop_id=source_shop_id, source_item_id=item_id, my_shop_id=my_shop_id,
                                title=title, source_json=source_json_str, mine_json=mine_json_str, user_id=uid,
                                collector_username=get_current_username(),
                            )
                            if row_id:
                                saved_row_ids.append(row_id)
                            total_saved += 1
                            skip_ids.add(item_id)
                            db_path = os.path.abspath(getattr(db, 'db_path', '?'))
                            logger.info(f"[浏览器采集-关键字] 入库成功 item_id={item_id} id={row_id} db={db_path} 标题={title[:30]}{'...' if len(title)>30 else ''}")
                            sig.emit(f"  入库成功 item_id={item_id} id={row_id} db={db_path} 标题={title[:30]}{'...' if len(title)>30 else ''}")
                        except Exception as e:
                            logger.error(f"[浏览器采集-关键字] 入库失败 item_id={item_id}: {type(e).__name__}: {e}")
                            sig.emit(f"  入库失败 item_id={item_id}: {type(e).__name__}: {e}")
                        time.sleep(0.3)

                    batch_results = bite_collect_batch(
                        item_ids_to_collect,
                        log_fn=lambda m: sig.emit(m),
                        on_item_captured=on_item,
                        off_screen=off_screen,
                        concurrency=concurrency,
                    )

                    # 采集一页后暂停，防止挤爆
                    if page < max_pages and pause_sec > 0:
                        sig.emit(f"[浏览器采集-关键字] 已采集本页共 {len(item_ids_to_collect)} 条，暂停 {pause_sec} 秒 防止挤爆")
                        time.sleep(pause_sec)

                failed = total_items - total_saved - total_skipped
                logger.info(f"[浏览器采集-关键字] 完成 共 {total_items} 条，成功入库 {total_saved} 条，跳过 {total_skipped} 条，失败 {failed} 条")
                sig.emit(f"[浏览器采集-关键字] 完成 共 {total_items} 条，成功入库 {total_saved} 条，跳过 {total_skipped} 条，失败 {failed} 条")
                if saved_row_ids:
                    try:
                        n = db.sync_collected_rows_to_remote(saved_row_ids)
                        if n:
                            sig.emit(f"[采集同步] 本批 {n} 条已同步到远程数据库")
                        rows = db.get_collected_items_by_ids(saved_row_ids)
                        source_item_ids = [str(r.get("source_item_id") or "").strip() for r in rows if r.get("source_item_id")]
                        unb = str(main_window.cookie_dict.get("unb") or "").strip()
                        cookie_id = None
                        if unb:
                            all_cookies = db.get_all_cookies()
                            for cid, val in (all_cookies or {}).items():
                                if val and unb in str(val):
                                    cookie_id = str(cid)
                                    break
                        if cookie_id and source_item_ids:
                            ni = db.sync_item_info_batch_to_remote(cookie_id, source_item_ids)
                            if ni:
                                sig.emit(f"[采集同步] 本批 {ni} 条商品详情已同步到远程数据库")
                    except Exception as e:
                        sig.emit(f"[采集同步] 同步到远程失败: {e}")
                fin.emit({"ok": True, "total_items": total_items, "total_saved": total_saved})
            except Exception as e:
                logger.error(f"[浏览器采集-关键字] 异常: {type(e).__name__}: {e}")
                sig.emit(f"[浏览器采集-关键字] 异常: {type(e).__name__}: {e}")
                fin.emit({"ok": False, "error": str(e)})

        _browser_collect_log(main_window, f"[浏览器采集-关键字] 后台开始 keyword={keyword} 共 {max_pages} 页")
        threading.Thread(target=run_in_thread, daemon=True).start()

    main_window._get_web_cookie_then(after)


def _do_browser_collect_shop_all(main_window):
    """整店采集：Cookie 获取列表 + 浏览器采集详情"""
    def after():
        if not main_window._need_cookie():
            return
        raw = main_window.browser_collect_shop_input.text().strip()
        user_id = raw
        if "userId=" in raw or "user_id=" in raw:
            m = re.search(r"userId=(\d+)", raw, re.I) or re.search(r"user_id=(\d+)", raw, re.I)
            if m:
                user_id = m.group(1)
        if not user_id or not str(user_id).isdigit():
            QMessageBox.warning(main_window, "提示", "请输入有效的店铺链接或 user_id（数字）")
            return

        off_screen = getattr(main_window, "browser_collect_off_screen_check", None) and main_window.browser_collect_off_screen_check.isChecked()
        try:
            concurrency = max(1, min(6, int((main_window.browser_collect_concurrency_input.text() or "1").strip())))
        except (TypeError, ValueError):
            concurrency = 1

        def run_in_thread():
            sig = getattr(main_window, "browser_collect_log_msg", None)
            fin = getattr(main_window, "browser_collect_finished", None)
            if not sig or not fin:
                return
            try:
                import asyncio
                from xianyu_browser_helpers import do_fetch_shop_item_list
                from bite.collector import collect_batch as bite_collect_batch
                db = _db(main_window)

                skip_ids = db.get_all_collected_item_ids_to_skip()
                sig.emit(f"[浏览器采集-整店] 开始 user_id={user_id}，已加载 {len(skip_ids)} 条历史ID")
                cookie_str = main_window.cookie_str
                shop_result = asyncio.run(do_fetch_shop_item_list(user_id, cookie_str, log_callback=lambda m: sig.emit(m), max_count=0))
                if not shop_result.get("success"):
                    err = shop_result.get("error", "未知")
                    sig.emit(f"[浏览器采集-整店] 店铺列表失败: {err}")
                    fin.emit({"ok": False, "error": err})
                    return
                all_items = shop_result.get("items") or shop_result.get("list") or []
                if not all_items:
                    sig.emit("[浏览器采集-整店] 店铺在售商品数为 0")
                    fin.emit({"ok": True, "total_items": 0, "total_saved": 0})
                    return
                my_shop_id = str(main_window.cookie_dict.get("unb") or "")
                mine_obj = {"collect_time": time.strftime("%Y-%m-%d %H:%M:%S"), "关联转聊": False, "remark": ""}
                mine_json_str = json.dumps(mine_obj, ensure_ascii=False)
                uid = _browser_collect_user_id()
                saved = 0
                skipped = 0
                total = len(all_items)
                saved_row_ids = []
                item_ids_to_collect = []
                item_titles = {}
                for i, it in enumerate(all_items):
                    item_id = str(it.get("itemId") or "")
                    if not item_id:
                        continue
                    if item_id in skip_ids:
                        skipped += 1
                        sig.emit(f"[浏览器采集-整店] ({i+1}/{total}) 跳过 item_id={item_id}")
                        continue
                    item_ids_to_collect.append(item_id)
                    item_titles[item_id] = it.get("title") or ""

                if not item_ids_to_collect:
                    sig.emit("[浏览器采集-整店] 无待采集商品（全部已采集）")
                    fin.emit({"ok": True, "total_items": total, "total_saved": 0})
                    return

                sig.emit(f"[浏览器采集-整店] 共用浏览器采集 {len(item_ids_to_collect)} 条")

                def on_item_shop(item_id, bite_result):
                    nonlocal saved
                    try:
                        result = _bite_raw_to_fetch_format(
                            bite_result.get("raw"), item_id, bite_result.get("ok")
                        )
                        if not result.get("success"):
                            err = result.get('error', '未知')
                            logger.warning(f"[浏览器采集-整店] 详情解析失败 item_id={item_id}: {err}")
                            sig.emit(f"  详情失败 item_id={item_id}: {err}")
                            return
                        data = result.get("data", {})
                        source_shop_id, source_json_str = _build_source_json_from_detail(result)
                        if not source_shop_id:
                            source_shop_id = user_id
                        title = (data.get("title") or item_titles.get(item_id, ""))[:256]
                        from auth_local import get_current_username
                        row_id = db.insert_collected_item(
                            source_shop_id=source_shop_id, source_item_id=item_id, my_shop_id=my_shop_id,
                            title=title, source_json=source_json_str, mine_json=mine_json_str, user_id=uid,
                            collector_username=get_current_username(),
                        )
                        if row_id:
                            saved_row_ids.append(row_id)
                        saved += 1
                        skip_ids.add(item_id)
                        db_path = os.path.abspath(getattr(db, 'db_path', '?'))
                        logger.info(f"[浏览器采集-整店] 入库成功 item_id={item_id} id={row_id} db={db_path} 标题={title[:30]}{'...' if len(title)>30 else ''}")
                        sig.emit(f"  入库成功 item_id={item_id} id={row_id} db={db_path} 标题={title[:30]}{'...' if len(title)>30 else ''}")
                    except Exception as e:
                        logger.error(f"[浏览器采集-整店] 入库失败 item_id={item_id}: {type(e).__name__}: {e}")
                        sig.emit(f"  入库失败 item_id={item_id}: {type(e).__name__}: {e}")
                    time.sleep(0.3)

                bite_collect_batch(
                    item_ids_to_collect,
                    log_fn=lambda m: sig.emit(m),
                    on_item_captured=on_item_shop,
                    off_screen=off_screen,
                    concurrency=concurrency,
                )
                failed = total - saved - skipped
                logger.info(f"[浏览器采集-整店] 完成 共 {total} 条，成功入库 {saved} 条，跳过 {skipped} 条，失败 {failed} 条")
                sig.emit(f"[浏览器采集-整店] 完成 共 {total} 条，成功入库 {saved} 条，跳过 {skipped} 条，失败 {failed} 条")
                if saved_row_ids:
                    try:
                        n = db.sync_collected_rows_to_remote(saved_row_ids)
                        if n:
                            sig.emit(f"[采集同步] 本批 {n} 条已同步到远程数据库")
                        rows = db.get_collected_items_by_ids(saved_row_ids)
                        source_item_ids = [str(r.get("source_item_id") or "").strip() for r in rows if r.get("source_item_id")]
                        unb = str(main_window.cookie_dict.get("unb") or "").strip()
                        cookie_id = None
                        if unb:
                            all_cookies = db.get_all_cookies()
                            for cid, val in (all_cookies or {}).items():
                                if val and unb in str(val):
                                    cookie_id = str(cid)
                                    break
                        if cookie_id and source_item_ids:
                            ni = db.sync_item_info_batch_to_remote(cookie_id, source_item_ids)
                            if ni:
                                sig.emit(f"[采集同步] 本批 {ni} 条商品详情已同步到远程数据库")
                    except Exception as e:
                        sig.emit(f"[采集同步] 同步到远程失败: {e}")
                fin.emit({"ok": True, "total_items": total, "total_saved": saved})
            except Exception as e:
                logger.error(f"[浏览器采集-整店] 异常: {type(e).__name__}: {e}")
                sig.emit(f"[浏览器采集-整店] 异常: {type(e).__name__}: {e}")
                fin.emit({"ok": False, "error": str(e)})

        _browser_collect_log(main_window, f"[浏览器采集-整店] 后台开始 user_id={user_id}")
        threading.Thread(target=run_in_thread, daemon=True).start()

    main_window._get_web_cookie_then(after)


def _paste_from_clipboard(main_window):
    """从剪贴板粘贴到输入框"""
    cb = QApplication.clipboard()
    if cb:
        txt = (cb.text() or "").strip()
        if main_window.browser_collect_paste_input:
            main_window.browser_collect_paste_input.setPlainText(txt)
        if txt:
            _browser_collect_log(main_window, f"[粘贴导入] 已从剪贴板粘贴 {len(txt)} 字符")


def _do_import_paste_json(main_window):
    """从粘贴的 JSON（油猴拦截复制）导入到数据库。支持 goofish_detail_intercept 复制的格式。"""
    txt = main_window.browser_collect_paste_input.toPlainText().strip() if getattr(main_window, "browser_collect_paste_input", None) else ""
    if not txt:
        # 尝试从剪贴板读取
        cb = QApplication.clipboard()
        if cb:
            txt = (cb.text() or "").strip()
    if not txt:
        QMessageBox.warning(main_window, "提示", "请粘贴 JSON 或确保剪贴板有内容（油猴采集页点击「复制」后 Ctrl+V 粘贴到上方框）")
        return

    try:
        raw = json.loads(txt)
    except json.JSONDecodeError as e:
        QMessageBox.warning(main_window, "提示", f"JSON 解析失败: {e}")
        return

    if not isinstance(raw, dict):
        QMessageBox.warning(main_window, "提示", "JSON 必须是对象格式")
        return

    data = raw.get("data", {})
    item_do = data.get("itemDO", {})
    if not item_do:
        QMessageBox.warning(main_window, "提示", "JSON 中缺少 data.itemDO，请确保是闲鱼详情 API 的完整返回")
        return

    item_id = str(item_do.get("itemId") or "")
    if not item_id:
        QMessageBox.warning(main_window, "提示", "无法从 JSON 中提取 itemId")
        return

    try:
        from fetch_item_detail import _parse_detail
        db = _db(main_window)

        parsed = _parse_detail(raw)
        if not parsed:
            QMessageBox.warning(main_window, "提示", "解析详情失败，可能缺少必要字段")
            return

        result = {"success": True, "raw": raw, "data": parsed, "item_id": item_id}
        source_shop_id, source_json_str = _build_source_json_from_detail(result)
        if not source_shop_id and data.get("sellerDO"):
            # 油猴 trim 可能去掉 trackParams，从 sellerDO 补全
            seller = data.get("sellerDO") or {}
            source_shop_id = str(seller.get("userId") or seller.get("sellerId") or "")

        title = (parsed.get("title") or "")[:256]
        mine_obj = {"collect_time": time.strftime("%Y-%m-%d %H:%M:%S"), "关联转聊": False, "remark": "粘贴导入"}
        mine_json_str = json.dumps(mine_obj, ensure_ascii=False)
        my_shop_id = str(main_window.cookie_dict.get("unb") or "") if hasattr(main_window, "cookie_dict") else ""

        from auth_local import get_current_username
        row_id = db.insert_collected_item(
            source_shop_id=source_shop_id, source_item_id=item_id, my_shop_id=my_shop_id,
            title=title, source_json=source_json_str, mine_json=mine_json_str, user_id=_browser_collect_user_id(),
            collector_username=get_current_username(),
        )
        db_path = os.path.abspath(getattr(db, 'db_path', '?'))
        msg = f"导入成功 id={row_id} item_id={item_id} db={db_path} 标题={title[:30]}{'...' if len(title) > 30 else ''}"
        _browser_collect_log(main_window, f"[粘贴导入] {msg}")
        QMessageBox.information(main_window, "导入成功", msg)
        # 刷新本店商品管理
        try:
            from ui_tab_collected_mgmt import _refresh_table
            _refresh_table(main_window)
        except Exception:
            pass
    except Exception as e:
        _browser_collect_log(main_window, f"[粘贴导入] 失败: {type(e).__name__}: {e}")
        QMessageBox.warning(main_window, "导入失败", f"{type(e).__name__}: {e}")


def build_browser_collect_tab(main_window):
    """构建浏览器采集标签页，返回 QWidget。布局与商品采集相同，详情采集使用比特浏览器。"""
    widget = QWidget()
    layout = QVBoxLayout(widget)
    layout.addWidget(QLabel("采集到数据库后，可在本店商品管理中查看并发布到自己店铺。单商品无需登录；关键字/整店需先扫码登录获取商品列表。"))

    # 隐藏窗口选项：负坐标将窗口移到屏幕外，保持有头模式不触发闲鱼检测
    hide_row = QHBoxLayout()
    main_window.browser_collect_off_screen_check = QCheckBox("隐藏窗口（负坐标）")
    main_window.browser_collect_off_screen_check.setToolTip(
        "勾选后窗口将移到屏幕外（-2000,-2000），看不到但保持有头模式，不触发闲鱼检测。"
    )
    main_window.browser_collect_off_screen_check.setChecked(False)
    hide_row.addWidget(main_window.browser_collect_off_screen_check)
    hide_row.addWidget(QLabel("  并发页数:"))
    main_window.browser_collect_concurrency_input = QLineEdit()
    main_window.browser_collect_concurrency_input.setPlaceholderText("1")
    main_window.browser_collect_concurrency_input.setText("1")
    main_window.browser_collect_concurrency_input.setMaximumWidth(40)
    main_window.browser_collect_concurrency_input.setToolTip("同一窗口同时打开多个 tab 采集（1=串行，2~6=并发）")
    hide_row.addWidget(main_window.browser_collect_concurrency_input)
    hide_row.addStretch()
    layout.addLayout(hide_row)

    # 单商品采集
    single_row = QHBoxLayout()
    single_row.addWidget(QLabel("单商品采集（商品ID或URL）:"))
    main_window.browser_collect_single_input = QLineEdit()
    main_window.browser_collect_single_input.setPlaceholderText("例如: 847577715204 或 https://www.goofish.com/item?id=xxx")
    single_row.addWidget(main_window.browser_collect_single_input)
    btn_single = QPushButton("采集到数据库")
    btn_single.clicked.connect(lambda: _do_browser_collect_single(main_window))
    btn_single.setStyleSheet("QPushButton { background: #4CAF50; color: white; padding: 6px 12px; }")
    single_row.addWidget(btn_single)
    layout.addLayout(single_row)

    # 关键字采集
    kw_row = QHBoxLayout()
    kw_row.addWidget(QLabel("关键字采集:"))
    main_window.browser_collect_keyword_input = QLineEdit()
    main_window.browser_collect_keyword_input.setPlaceholderText("例如: 螺丝刀")
    kw_row.addWidget(main_window.browser_collect_keyword_input)
    kw_row.addWidget(QLabel("  采集多少页"))
    main_window.browser_collect_keyword_pages_input = QLineEdit()
    main_window.browser_collect_keyword_pages_input.setPlaceholderText("1")
    main_window.browser_collect_keyword_pages_input.setText("1")
    main_window.browser_collect_keyword_pages_input.setMaximumWidth(50)
    kw_row.addWidget(main_window.browser_collect_keyword_pages_input)
    kw_row.addWidget(QLabel("  采集一页暂停"))
    main_window.browser_collect_keyword_pause_input = QLineEdit()
    main_window.browser_collect_keyword_pause_input.setPlaceholderText("20")
    main_window.browser_collect_keyword_pause_input.setText("20")
    main_window.browser_collect_keyword_pause_input.setMaximumWidth(50)
    main_window.browser_collect_keyword_pause_input.setToolTip("每采集完一页后暂停的秒数，0 表示不暂停")
    kw_row.addWidget(main_window.browser_collect_keyword_pause_input)
    kw_row.addWidget(QLabel("秒"))
    btn_kw = QPushButton("按关键字采集")
    btn_kw.clicked.connect(lambda: _do_browser_collect_by_keyword(main_window))
    btn_kw.setStyleSheet("QPushButton { background: #00BCD4; color: white; padding: 6px 12px; }")
    kw_row.addWidget(btn_kw)
    layout.addLayout(kw_row)

    # 整店复制
    shop_row = QHBoxLayout()
    shop_row.addWidget(QLabel("整店复制（店铺链接或 user_id）:"))
    main_window.browser_collect_shop_input = QLineEdit()
    main_window.browser_collect_shop_input.setPlaceholderText("例如: https://www.goofish.com/personal?userId=2218785343347 或 2218785343347")
    shop_row.addWidget(main_window.browser_collect_shop_input)
    btn_shop = QPushButton("整店采集")
    btn_shop.clicked.connect(lambda: _do_browser_collect_shop_all(main_window))
    btn_shop.setStyleSheet("QPushButton { background: #FF9800; color: white; padding: 6px 12px; }")
    shop_row.addWidget(btn_shop)
    layout.addLayout(shop_row)

    # 粘贴导入（油猴 goofish_detail_intercept 复制的 JSON）
    paste_row = QHBoxLayout()
    paste_row.addWidget(QLabel("粘贴导入（油猴采集页点「复制」后粘贴）:"))
    btn_paste = QPushButton("从剪贴板粘贴")
    btn_paste.clicked.connect(lambda: _paste_from_clipboard(main_window))
    btn_import = QPushButton("导入到数据库")
    btn_import.clicked.connect(lambda: _do_import_paste_json(main_window))
    btn_import.setStyleSheet("QPushButton { background: #9C27B0; color: white; padding: 6px 12px; }")
    paste_row.addWidget(btn_paste)
    paste_row.addWidget(btn_import)
    layout.addLayout(paste_row)
    main_window.browser_collect_paste_input = QTextEdit()
    main_window.browser_collect_paste_input.setPlaceholderText("在此粘贴油猴拦截的 JSON，或点击「从剪贴板粘贴」后点击「导入到数据库」")
    main_window.browser_collect_paste_input.setMaximumHeight(120)
    layout.addWidget(main_window.browser_collect_paste_input)

    main_window.browser_collect_result = QTextEdit()
    main_window.browser_collect_result.setReadOnly(True)
    main_window.browser_collect_result.setMaximumHeight(200)
    main_window.browser_collect_result.setPlaceholderText("采集结果与日志将显示在此处（需比特浏览器已启动）")
    layout.addWidget(main_window.browser_collect_result)

    return widget
