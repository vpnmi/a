# 批量下架、删除、数据库软删、转聊；不含删旧发新（在 publish_flow）
from __future__ import annotations

from PyQt6.QtCore import QTimer
from PyQt6.QtWidgets import QMessageBox

from . import common
from .filters import _update_publish_filter_counts, _recalc_count_stats_then_update_filter_counts
from .refresh import _invalidate_collected_mgmt_cache, _refresh_table
from .table_render import _get_all_selected_my_item_ids, _get_selected_db_ids, _get_selected_rows

_db = common._db
_mgmt_log = common._mgmt_log
_get_publish_filter = common._get_publish_filter
_resolve_my_shop_id = common._resolve_my_shop_id
_format_batch_result_msg = common._format_batch_result_msg


def _merge_publish_fail_ids_after_batch(main_window, publish_success_records, fail_list):
    """发布批次结束后合并失败列表：保留之前的失败项，去掉本批已成功发布的，再并入本批新失败项。避免本批 0 失败时清空历史失败导致待发布条数变多。"""
    old_fail = getattr(main_window, "collected_mgmt_last_publish_fail_ids", None) or set()
    success_row_ids = set()
    success_source_ids = set()
    for r in (publish_success_records or []):
        if not isinstance(r, dict):
            continue
        rid = r.get("row_id")
        if rid is not None:
            success_row_ids.add(rid)
        src = (r.get("source_item_id") or "").strip()
        if src:
            success_source_ids.add(src)
    merged = set()
    for x in old_fail:
        s = str(x).strip()
        if s.startswith("id="):
            try:
                rid = int(s[3:].strip())
                if rid in success_row_ids:
                    continue
            except ValueError:
                pass
        elif s in success_source_ids:
            continue
        merged.add(x)
    merged |= set(str(x) for x in fail_list)
    return merged


def _delete_my_shop_item_from_db(main_window, item_id, my_shop_id_override=None):
    """删除闲鱼本店商品后联动删除数据库 my_shop_items 中对应记录。my_shop_id_override 用于批量操作时固定账号，避免切账号后删错库。"""
    my_shop_id = (my_shop_id_override or "").strip() or _resolve_my_shop_id(main_window)
    if not my_shop_id:
        return
    try:
        n = _db(main_window).delete_my_shop_items_by_item_ids(my_shop_id, [item_id])
        if n:
            _mgmt_log(main_window, f"  已联动删除本店记录 1 条（item_id={item_id}）")
    except Exception as e:
        _mgmt_log(main_window, f"  联动删除本店记录失败: {e}")


def _do_set_relay(main_window, enabled: bool):
    """批量设置/取消转聊。开启转聊时同步回写 collected_items.my_item_id = 本店商品ID，保证「收到本店 id 反查上家」能命中。"""
    selected = _get_selected_rows(main_window)
    if not selected:
        QMessageBox.warning(main_window, "提示", "请先勾选要设置的商品")
        return
    db_ids = []
    for _, row in selected:
        rid = row.get("id")
        if rid is not None and rid not in db_ids:
            try:
                db_ids.append(int(rid))
            except (TypeError, ValueError):
                pass
    if not db_ids:
        QMessageBox.warning(main_window, "提示", "请先勾选要设置的商品")
        return
    try:
        db = _db(main_window)
        n = db.set_collected_items_relay_chat(db_ids, enabled)
        # 开启转聊时：把每条选中行的本店商品 id 回写到 collected_items.my_item_id，修正对应关系
        if enabled:
            for _, row in selected:
                rid = row.get("id")
                my_id = str(row.get("my_item_id") or "").strip()
                if rid is not None and my_id and my_id != "-":
                    try:
                        db.update_collected_item_my_item_id(int(rid), my_id)
                        _mgmt_log(main_window, f"  采集 id={rid} 已回写 my_item_id={my_id}（客户咨询时用此 id 反查上家）")
                    except Exception:
                        pass
        action = "开启" if enabled else "取消"
        _mgmt_log(main_window, f"已{action} {n} 条记录的转聊")
        QMessageBox.information(main_window, "完成", f"已{action} {n} 条记录的转聊")
        _refresh_table(main_window)
    except Exception as e:
        _mgmt_log(main_window, f"设置转聊失败: {e}")
        QMessageBox.warning(main_window, "错误", str(e))


_DELETE_CONCURRENCY = 10  # 本店商品管理页批量删除默认并发（数据分析页用「并发数」控件）


def _get_batch_concurrency(main_window):
    """共享并发数：数据分析页的「并发数」控件；若无则用默认。用于拉取详情、批量删除等。"""
    spin = getattr(main_window, "collected_analytics_detail_concurrency", None)
    if spin is not None:
        try:
            return max(1, min(20, int(spin.value())))
        except (ValueError, TypeError):
            pass
    return _DELETE_CONCURRENCY


def _batch_downshelf_next(main_window, item_ids, index, success_list, fail_list, cookie_dict=None, webview=None):
    """逐个下架。cookie_dict、webview 为开始时固定，整轮都在 A 的浏览器里发请求，切到 B 也不改用 B 的页面。"""
    if index >= len(item_ids):
        log_msg, box_msg = _format_batch_result_msg(success_list, fail_list, "下架完成")
        _mgmt_log(main_window, log_msg)
        QMessageBox.information(main_window, "完成", box_msg)
        _refresh_table(main_window)
        return
    ck = cookie_dict if cookie_dict is not None else (getattr(main_window, "cookie_dict", None) or {})
    item_id = item_ids[index]
    _mgmt_log(main_window, f"[{index + 1}/{len(item_ids)}] 下架 item_id={item_id}")
    from xianyu_browser_helpers import build_downshelf_item_request
    url, body_str = build_downshelf_item_request(ck, item_id)
    if not url or not body_str:
        _mgmt_log(main_window, "  缺少 _m_h5_tk，请先登录后点「获取 Cookie」")
        fail_list.append(item_id)
        QTimer.singleShot(100, lambda: _batch_downshelf_next(main_window, item_ids, index + 1, success_list, fail_list, cookie_dict, webview))
        return

    def on_result(result, rid):
        if result.get("success"):
            success_list.append(rid)
            _mgmt_log(main_window, f"  下架成功 item_id={rid}")
        else:
            fail_list.append(rid)
            _mgmt_log(main_window, f"  下架失败 item_id={rid} {result.get('error', '未知')}")
        delay_ms = 200 if index + 1 < len(item_ids) else 100
        QTimer.singleShot(delay_ms, lambda: _batch_downshelf_next(main_window, item_ids, index + 1, success_list, fail_list, cookie_dict, webview))

    main_window._fetch_downshelf_via_page_fetch(url, body_str, item_id, lambda r, iid, *_: on_result(r, iid), webview=webview)


def _batch_delete_concurrent(main_window, item_ids, success_list, fail_list, cookie_dict=None, webview=None, silent=False, concurrency=None):
    """按并发数限制同时发起的删除请求。concurrency 为空时从共享「并发数」或默认值取。"""
    if not item_ids:
        log_msg, box_msg = _format_batch_result_msg(success_list, fail_list, "删除完成")
        _mgmt_log(main_window, log_msg)
        if not silent:
            QMessageBox.information(main_window, "完成", box_msg)
            _refresh_table(main_window)
        else:
            box = QMessageBox(main_window)
            box.setWindowTitle("删除")
            box.setText(_format_batch_result_msg(success_list, fail_list, "删除完成")[1])
            box.setModal(False)
            box.setStandardButtons(QMessageBox.StandardButton.Ok)
            box.show()
            QTimer.singleShot(1000, box.close)
        return
    ck = cookie_dict if cookie_dict is not None else (getattr(main_window, "cookie_dict", None) or {})
    my_shop_id_override = str((ck.get("unb") or "")).strip() or None
    state = {"next_index": 0, "in_flight": 0}

    def _done():
        log_msg, box_msg = _format_batch_result_msg(success_list, fail_list, "删除完成")
        _mgmt_log(main_window, log_msg)
        _recalc_count_stats_then_update_filter_counts(main_window, async_run=False)
        if not silent:
            QMessageBox.information(main_window, "完成", box_msg)
            _refresh_table(main_window)
        else:
            box = QMessageBox(main_window)
            box.setWindowTitle("删除")
            box.setText(box_msg)
            box.setModal(False)
            box.setStandardButtons(QMessageBox.StandardButton.Ok)
            box.show()
            QTimer.singleShot(1000, box.close)

    def _start_one():
        if state["next_index"] >= len(item_ids):
            return
        my_index = state["next_index"]
        state["next_index"] += 1
        state["in_flight"] += 1
        item_id = item_ids[my_index]
        _mgmt_log(main_window, f"[{my_index + 1}/{len(item_ids)}] 删除 item_id={item_id}")
        from xianyu_browser_helpers import build_delete_item_request
        url, body_str = build_delete_item_request(ck, item_id)
        if not url or not body_str:
            _mgmt_log(main_window, "  缺少 _m_h5_tk，请先登录后点「获取 Cookie」")
            fail_list.append(item_id)
            state["in_flight"] -= 1
            _start_one()
            if state["in_flight"] == 0 and state["next_index"] >= len(item_ids):
                _done()
            return

        def on_result(result, rid):
            if result.get("success"):
                success_list.append(rid)
                _mgmt_log(main_window, f"  删除成功 item_id={rid}")
                _delete_my_shop_item_from_db(main_window, rid, my_shop_id_override=my_shop_id_override)
            else:
                fail_list.append(rid)
                _mgmt_log(main_window, f"  删除失败 item_id={rid} {result.get('error', '未知')}")
            state["in_flight"] -= 1
            _start_one()
            if state["in_flight"] == 0 and state["next_index"] >= len(item_ids):
                _done()

        main_window._fetch_delete_via_page_fetch(url, body_str, item_id, lambda r, iid: on_result(r, iid), webview=webview)

    n = concurrency if concurrency is not None else _get_batch_concurrency(main_window)
    for _ in range(min(n, len(item_ids))):
        _start_one()


def _batch_delete_next(main_window, item_ids, index, success_list, fail_list, cookie_dict=None, webview=None, silent=False):
    """批量删除入口：多条时用共享并发数；单条或兼容旧调用走逐条。silent=True 时完成后不刷新表格，仅弹窗 1 秒关闭。"""
    if index == 0 and len(item_ids) > 1:
        concurrency = _get_batch_concurrency(main_window)
        _batch_delete_concurrent(main_window, item_ids, success_list, fail_list, cookie_dict=cookie_dict, webview=webview, silent=silent, concurrency=concurrency)
        return
    if index >= len(item_ids):
        log_msg, box_msg = _format_batch_result_msg(success_list, fail_list, "删除完成")
        _mgmt_log(main_window, log_msg)
        _recalc_count_stats_then_update_filter_counts(main_window, async_run=False)
        if not silent:
            QMessageBox.information(main_window, "完成", box_msg)
            _refresh_table(main_window)
        else:
            box = QMessageBox(main_window)
            box.setWindowTitle("删除")
            box.setText(box_msg)
            box.setModal(False)
            box.setStandardButtons(QMessageBox.StandardButton.Ok)
            box.show()
            QTimer.singleShot(1000, box.close)
        return
    ck = cookie_dict if cookie_dict is not None else (getattr(main_window, "cookie_dict", None) or {})
    my_shop_id_override = str((ck.get("unb") or "")).strip() or None
    item_id = item_ids[index]
    _mgmt_log(main_window, f"[{index + 1}/{len(item_ids)}] 删除 item_id={item_id}")
    from xianyu_browser_helpers import build_delete_item_request
    url, body_str = build_delete_item_request(ck, item_id)
    if not url or not body_str:
        _mgmt_log(main_window, "  缺少 _m_h5_tk，请先登录后点「获取 Cookie」")
        fail_list.append(item_id)
        QTimer.singleShot(100, lambda: _batch_delete_next(main_window, item_ids, index + 1, success_list, fail_list, cookie_dict, webview, silent))
        return

    def on_result(result, rid):
        if result.get("success"):
            success_list.append(rid)
            _mgmt_log(main_window, f"  删除成功 item_id={rid}")
            _delete_my_shop_item_from_db(main_window, rid, my_shop_id_override=my_shop_id_override)
        else:
            fail_list.append(rid)
            _mgmt_log(main_window, f"  删除失败 item_id={rid} {result.get('error', '未知')}")
        QTimer.singleShot(100, lambda: _batch_delete_next(main_window, item_ids, index + 1, success_list, fail_list, cookie_dict, webview, silent))

    main_window._fetch_delete_via_page_fetch(url, body_str, item_id, lambda r, iid: on_result(r, iid), webview=webview)


def _batch_delete_shop_items_only(main_window, item_ids, on_all_done=None, cookie_dict=None, webview=None):
    """仅删除闲鱼商品并联动删除 my_shop_items，并发数使用共享「并发数」。"""
    if not item_ids:
        if on_all_done:
            on_all_done()
        return
    ck = cookie_dict if cookie_dict is not None else (getattr(main_window, "cookie_dict", None) or {})
    my_shop_id_override = str((ck.get("unb") or "")).strip() or None
    success_list = []
    fail_list = []
    state = {"next_index": 0, "in_flight": 0}

    def _done():
        log_msg, _ = _format_batch_result_msg(success_list, fail_list, "旧商品删除完成")
        _mgmt_log(main_window, log_msg)
        if on_all_done:
            on_all_done()

    def _start_one():
        if state["next_index"] >= len(item_ids):
            return
        my_index = state["next_index"]
        state["next_index"] += 1
        state["in_flight"] += 1
        item_id = item_ids[my_index]
        _mgmt_log(main_window, f"[{my_index + 1}/{len(item_ids)}] 删除旧商品 item_id={item_id}")
        from xianyu_browser_helpers import build_delete_item_request
        url, body_str = build_delete_item_request(ck, item_id)
        if not url or not body_str:
            _mgmt_log(main_window, "  缺少 _m_h5_tk")
            fail_list.append(item_id)
            state["in_flight"] -= 1
            _start_one()
            if state["in_flight"] == 0 and state["next_index"] >= len(item_ids):
                _done()
            return

        def on_result(result, rid):
            if result.get("success"):
                success_list.append(rid)
                _mgmt_log(main_window, f"  删除成功 item_id={rid}")
                _delete_my_shop_item_from_db(main_window, rid, my_shop_id_override=my_shop_id_override)
            else:
                fail_list.append(rid)
                _mgmt_log(main_window, f"  删除失败 item_id={rid} {result.get('error', '未知')}")
            state["in_flight"] -= 1
            _start_one()
            if state["in_flight"] == 0 and state["next_index"] >= len(item_ids):
                _done()

        main_window._fetch_delete_via_page_fetch(url, body_str, item_id, lambda r, iid: on_result(r, iid), webview=webview)

    n = _get_batch_concurrency(main_window)
    for _ in range(min(n, len(item_ids))):
        _start_one()


def _do_upshelf_from_mgmt(main_window):
    """上架：用编辑 API 拉取数据后直接提交并设置 itemStatus=1，后台顺序执行。仅已发/已下架模式下可用。"""
    if _get_publish_filter(main_window) not in ("published", "pulloff"):
        QMessageBox.warning(main_window, "提示", "请先切换到「已发」或「已下架」再使用上架。")
        return
    item_ids = _get_all_selected_my_item_ids(main_window)
    if not item_ids:
        QMessageBox.warning(main_window, "提示", "请先勾选要上架的商品")
        return
    fetch_fn = getattr(main_window, "_edit_test_fetch_detail_for_dialog", None)
    submit_fn = getattr(main_window, "_edit_test_submit_with_data", None)
    if not fetch_fn or not submit_fn:
        QMessageBox.warning(main_window, "提示", "当前版本不支持编辑接口，无法执行上架。")
        return
    queue = list(item_ids)
    success_list = []
    fail_list = []

    def do_next():
        if not queue:
            log_msg, box_msg = _format_batch_result_msg(success_list, fail_list, "上架完成")
            _mgmt_log(main_window, log_msg)
            QMessageBox.information(main_window, "上架", box_msg)
            _invalidate_collected_mgmt_cache(main_window)
            _refresh_table(main_window)
            _recalc_count_stats_then_update_filter_counts(main_window, async_run=False)
            return
        item_id = queue.pop(0)
        _mgmt_log(main_window, "[上架] 正在处理 item_id=%s（剩余 %d 条）" % (item_id, len(queue)))

        def on_fetch_done(success, data_or_error):
            if not success:
                fail_list.append((item_id, str(data_or_error or "获取编辑数据失败")))
                _mgmt_log(main_window, "  上架失败 item_id=%s %s" % (item_id, data_or_error))
                QTimer.singleShot(100, do_next)
                return
            data = data_or_error
            if not isinstance(data, dict):
                fail_list.append((item_id, "编辑数据格式异常"))
                QTimer.singleShot(100, do_next)
                return
            data["itemStatus"] = 1
            submit_fn(data, lambda submit_ok, msg: _on_upshelf_submit(main_window, item_id, submit_ok, msg, success_list, fail_list, do_next))

        fetch_fn(item_id, on_fetch_done)

    def after():
        if not main_window._need_cookie():
            return
        do_next()

    main_window._get_web_cookie_then(after)


def _on_upshelf_submit(main_window, item_id, submit_ok, msg, success_list, fail_list, do_next):
    """上架单条提交回调：记录结果并触发下一条。"""
    from PyQt6.QtCore import QTimer
    if submit_ok:
        success_list.append(item_id)
        _mgmt_log(main_window, "  上架成功 item_id=%s" % item_id)
    else:
        fail_list.append((item_id, msg or "提交失败"))
        _mgmt_log(main_window, "  上架失败 item_id=%s %s" % (item_id, msg))
    QTimer.singleShot(100, do_next)


def _do_downshelf_from_mgmt(main_window):
    """下架：支持批量。开始时固定当前账号的 Cookie 与浏览器，整轮都在 A 的页面发请求，切到 B 也不改用 B 的浏览器。"""
    def after():
        if not main_window._need_cookie():
            return
        item_ids = _get_all_selected_my_item_ids(main_window)
        if not item_ids:
            QMessageBox.warning(main_window, "提示", "请先勾选要操作的商品")
            return
        main_window.delete_item_input.setText(item_ids[0])  # 功能区输入框同步第一个，便于查看
        cookie_dict = dict(main_window.cookie_dict) if getattr(main_window, "cookie_dict", None) else {}
        webview = getattr(main_window, "_main_webview", None)
        _batch_downshelf_next(main_window, item_ids, 0, [], [], cookie_dict=cookie_dict, webview=webview)

    main_window._get_web_cookie_then(after)


def _do_mark_shop_items_deleted(main_window):
    """一键标记本店商品已删除：仅已发布模式下，将当前店铺在 my_shop_items 中的记录全部从本地删除（不调闲鱼接口）。
    用于测试：标记后再点「同步商品」，若闲鱼仍在售会重新拉回并显示对应关系（publish_record 未删）。"""
    if _get_publish_filter(main_window) != "published":
        QMessageBox.warning(main_window, "提示", "请先切换到「已发」再使用一键标记删除。")
        return
    my_shop_id = _resolve_my_shop_id(main_window)
    if not my_shop_id:
        QMessageBox.warning(main_window, "提示", "未解析到当前店铺，请先登录或选择店铺标签。")
        return
    try:
        db = _db(main_window)
        total = db.get_my_shop_items_count(my_shop_id)
        if total <= 0:
            QMessageBox.information(main_window, "提示", "当前店铺本地已发列表为空，无需标记。")
            return
        if QMessageBox.question(
            main_window, "确认",
            f"将把当前店铺（unb={my_shop_id}）在本地已发列表中的 {total} 条记录全部从数据库删除（仅删 my_shop_items，不删发布对应关系）。\n\n标记后可点「同步商品」从闲鱼拉回，对应关系会重新显示。\n\n确定继续？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No
        ) != QMessageBox.StandardButton.Yes:
            return
        rows = db.get_my_shop_items(my_shop_id, limit=min(total, 50000), offset=0)
        item_ids = [str(r.get("itemId") or "").strip() for r in rows if str(r.get("itemId") or "").strip()]
        if not item_ids:
            QMessageBox.information(main_window, "提示", "未获取到有效本店商品ID。")
            return
        chunk = 500
        deleted = 0
        for i in range(0, len(item_ids), chunk):
            batch = item_ids[i : i + chunk]
            n = db.delete_my_shop_items_by_item_ids(my_shop_id, batch)
            deleted += n
        _mgmt_log(main_window, f"【一键标记删除】已从本地删除当前店铺已发记录 {deleted} 条；可点「同步商品」从闲鱼拉回测试对应关系。")
        from ui_tab_collected_mgmt_pkg.refresh import _invalidate_collected_mgmt_cache, _refresh_table
        _recalc_count_stats_then_update_filter_counts(main_window, async_run=False)
        _invalidate_collected_mgmt_cache(main_window)
        _refresh_table(main_window)
        QMessageBox.information(main_window, "完成", f"已标记删除 {deleted} 条本地记录。请点「同步商品」从闲鱼拉回，验证对应关系是否恢复。")
    except Exception as e:
        _mgmt_log(main_window, f"一键标记删除失败: {e}")
        QMessageBox.warning(main_window, "错误", str(e))


def _do_delete_from_mgmt(main_window):
    """删除：全部/待发布/发布失败=从数据库软删除选中记录；已发布=调闲鱼接口删除本店商品"""
    publish_filter = _get_publish_filter(main_window)
    if publish_filter in ("all", "pending", "failed"):
        # 待发布/发布失败：从数据库软删除选中记录（发布失败项多数无本店商品ID，只能做库内软删）
        db_ids = _get_selected_db_ids(main_window)
        if not db_ids:
            QMessageBox.warning(main_window, "提示", "请先勾选要删除的商品")
            return
        # 判断当前平台（闲鱼/1688）
        platform = getattr(main_window, "collected_mgmt_platform", "xianyu")
        is_1688 = (platform == "1688")
        if QMessageBox.question(main_window, "确认", f"确定要删除选中的 {len(db_ids)} 条采集记录吗？", QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
            return
        try:
            if is_1688:
                # 1688 数据删除
                n = _db(main_window).soft_delete_item1688(db_ids)
                _mgmt_log(main_window, f"已从数据库删除 {n} 条 1688 采集记录")
            else:
                # 闲鱼数据删除
                # 删前先查出 source_item_id，用于从失败列表内存中一并移除（失败项可能以 id= 或 source_item_id 两种形式存在）
                source_ids_to_remove = set()
                if db_ids:
                    for r in (_db(main_window).get_collected_items_by_ids(db_ids) or []):
                        sid = str(r.get("source_item_id") or "").strip()
                        if sid:
                            source_ids_to_remove.add(sid)
                n = _db(main_window).soft_delete_collected_items(db_ids)
                _mgmt_log(main_window, f"已从数据库删除 {n} 条采集记录")
                fail_ids = getattr(main_window, "collected_mgmt_last_publish_fail_ids", None) or set()
                fail_ids = fail_ids - {f"id={i}" for i in db_ids} - source_ids_to_remove
                setattr(main_window, "collected_mgmt_last_publish_fail_ids", fail_ids)
            _recalc_count_stats_then_update_filter_counts(main_window, async_run=False)
            QMessageBox.information(main_window, "完成", f"已删除 {n} 条记录")
            setattr(main_window, "collected_mgmt_use_main_on_next_refresh", True)
            _invalidate_collected_mgmt_cache(main_window)
            _refresh_table(main_window)
        except Exception as e:
            _mgmt_log(main_window, f"删除失败: {e}")
            QMessageBox.warning(main_window, "错误", str(e))
        return
    # 已发布：调闲鱼接口删除。开始时固定当前账号的 Cookie 与浏览器，整轮都在 A 的页面发请求，切到 B 也不改用 B 的浏览器
    def after():
        if not main_window._need_cookie():
            return
        item_ids = _get_all_selected_my_item_ids(main_window)
        if not item_ids:
            QMessageBox.warning(main_window, "提示", "请先勾选要操作的商品")
            return
        main_window.delete_item_input.setText(item_ids[0])
        cookie_dict = dict(main_window.cookie_dict) if getattr(main_window, "cookie_dict", None) else {}
        webview = getattr(main_window, "_main_webview", None)
        _batch_delete_next(main_window, item_ids, 0, [], [], cookie_dict=cookie_dict, webview=webview)

    main_window._get_web_cookie_then(after)
