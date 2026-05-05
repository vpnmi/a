#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
IM 观察者队列：从页面 __xianyu_log_queue 取消息、打日志、落库、转聊注入。
由 ui_tab_im 定时器调用 run_poll_observer_queue(main_window)。
保活状态与 get_im_online_by_tab_index 在此模块。
"""

import json
import re
import time
import os
import threading

from im_utils import (
    XIANYU_SYSTEM_MSG_IGNORE,
    TYPE_CLEAR_CACHE_REQUEST,
    TYPE_OPEN_RELAY_BLOCK_KEYWORDS,
    TYPE_DELETE_SHOP_ITEM,
    TYPE_SIDEBAR_SWITCH,
    TYPE_TOGGLE_RELAY,
    TYPE_CREATE_SESSION_RESULT,
    TYPE_RELAY_CREATE_FAILED,
    TYPE_RECV,
    TYPE_SEND,
    TYPE_SESSION_SYNC,
    TYPE_DOM_BADGE,
    TYPE_RECV_RAW,
    TYPE_SEND_RAW,
    TYPE_PROCESS_AND_REPLY,
    TYPE_SENT_BY_ME,
    TYPE_RELAY_LOG,
    TYPE_IMAGE_SEND_CAPTURE,
    _item_str,
    _ip_to_city,
    _normalize_raw_for_log_dedup,
    _raw_log_dedup_should_skip,
    _recv_dedup_should_skip,
    _get_recent_customer_uid_cached,
    _get_my_item_id_by_source_cached,
    _extract_image_url_from_extra,
    _extract_audio_url_from_extra,
    _summarize_370_display_for_log,
    _parse_session_arouse_from_full,
    _extract_item_ids_from_push_body,
    _supplier_reply_mark_handled,
    _supplier_reply_already_forwarded,
    _is_likely_user_text_message,
    _log_optional,
    _recv_log_dedup_lock,
)

# 保活消息上次时间（tab_index -> 时间戳）
_last_keepalive_time = {}
KEEPALIVE_LOG_INTERVAL = int(os.environ.get("XIANYU_KEEPALIVE_LOG_INTERVAL", "30") or "0")
_last_keepalive_log_time = {}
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


def run_poll_observer_queue(main_window):
    """从页面读取 __xianyu_log_queue 并打印到终端（及主窗口日志）；遇 process_and_reply 时走队列处理并注入结果。多账号时轮询每个标签页的队列并按 view 注入。"""
    from ui_tab_im import (
        _db_im,
        _persist_im_incoming,
        _persist_im_outgoing,
        _bind_self_uid_to_current_tab,
        _set_im_tab_unread,
        _add_im_tab_unread,
        _update_im_tab_unread_ui,
        _inject_relay_info_for_item_id,
        _inject_relay_info_payloads,
        _show_clear_cache_dialog,
        _show_relay_block_keywords_dialog,
        _im_current_user_id,
        get_display_name_for_user,
    )
    from PyQt6.QtCore import QTimer
    from PyQt6.QtWidgets import QMessageBox
    from browser_message_handler import _contains_video_url

    def do_poll(view, tab_index=0):
        if not view or not view.page():
            return
        try:
            url = view.url().toString()
            if "goofish.com" not in url:
                return
        except Exception:
            return
        js = "(function(){ var q = window.__xianyu_log_queue || []; window.__xianyu_log_queue = []; return JSON.stringify(q); })();"

        def on_result(val):
            if val is None or (isinstance(val, str) and (not val or val == "null" or val == "[]")):
                return
            try:
                items = json.loads(val) if isinstance(val, str) else val
                if not isinstance(items, list):
                    return
                bar = getattr(main_window, "_im_tab_bar", None)
                users = getattr(main_window, "_im_users", None) or []
                # 同一批次内 + 跨批次（TTL 内）对 recv_raw/send_raw 去重，避免多 tab/多次轮询导致刷屏
                _seen_raw_key_in_batch = set()
                _already_logged_raw_in_batch = set()  # 本批内同一 (typ, hash(norm)) 只打一次推送/发送主行，兜底防重复
                for item in items:
                    if not isinstance(item, dict):
                        continue
                    typ = item.get("type") or ""
                    if typ in (TYPE_RECV_RAW, TYPE_SEND_RAW):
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
                    if typ == TYPE_CLEAR_CACHE_REQUEST:
                        _show_clear_cache_dialog(main_window)
                        continue
                    if typ == TYPE_OPEN_RELAY_BLOCK_KEYWORDS:
                        _show_relay_block_keywords_dialog(main_window)
                        continue
                    if typ == TYPE_DELETE_SHOP_ITEM:
                        raw_id = _item_str(item, "my_item_id")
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
                    if typ == TYPE_SIDEBAR_SWITCH:
                        idx = item.get("index", 0)
                        if isinstance(idx, int) and hasattr(main_window, "main_stack"):
                            stack = getattr(main_window, "main_stack", None)
                            if stack is not None and 0 <= idx < stack.count():
                                stack.setCurrentIndex(idx)
                        continue
                    if typ == TYPE_TOGGLE_RELAY:
                        cid = item.get("collected_item_id")
                        item_id_str = _item_str(item, "item_id")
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
                    if typ == "request_relay_lookup":
                        # 由 ui_tab_im 轮询统一处理（合并主帧+iframe 队列且本批只执行一次），此处不再重复触发，避免卡死
                        continue
                    if typ == TYPE_CREATE_SESSION_RESULT:
                        if getattr(main_window, "_waiting_create_test_result", False):
                            main_window._waiting_create_test_result = False
                            ok = item.get("success", False)
                            cid_val = _item_str(item, "cid")
                            peer = _item_str(item, "peerUserId")
                            iid = _item_str(item, "itemId")
                            if ok:
                                main_window._log("检测会话：可创建 peerUserId=%s itemId=%s cid=%s（商品应在售）" % (peer, iid, cid_val))
                                QMessageBox.information(main_window, "检测会话", "能拿到会话 id (cid)，该链接组合可正常回话，商品应在售。\n\npeerUserId=%s\nitemId=%s\ncid=%s" % (peer, iid, cid_val))
                            else:
                                main_window._log("检测会话：未拿到 cid peerUserId=%s itemId=%s（可能下架或不可聊）" % (peer, iid))
                                QMessageBox.information(main_window, "检测会话", "未拿到会话 id (cid)，该链接组合可能不能回话（商品已下架或不可用）。\n\npeerUserId=%s\nitemId=%s" % (peer, iid))
                        continue
                    if typ == TYPE_RELAY_CREATE_FAILED:
                        my_item_id = _item_str(item, "myItemId")
                        buyer_cid = _item_str(item, "buyerCid")
                        buyer_sender_id = _item_str(item, "buyerSenderId")
                        my_uid = _item_str(item, "myUid")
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
                    if typ == TYPE_RECV:
                        # 推送有用信息摘要：普通消息从 item/extra 取 → 对方uid(senderId)、商品id(extra.itemId 或 reminderUrl 里 itemId=)、己方uid(selfUserId/myUid)、会话id(cid)、对方ip(extra.clientIp)。
                        # 会话唤起(contentType=8)：full 为 "数字|数字|时间|长度|base64"，base64 解码后 operation.content.sessionArouse.sessionArouseInfo.arouseChatScriptInfo[].argInfo.args 含 session_id、可能 itemId/userId。
                        from_self = item.get("fromSelf", False)
                        direction = "己方" if from_self else "对方"
                        text = _item_str(item, "text")
                        full = _item_str(item, "full")
                        display = full if full else text
                        cid = item.get("cid") or ""
                        sender_id = item.get("senderId") or ""
                        sender_name = _item_str(item, "senderName")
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
                                _preview = (text or "").strip()[:120] or "(无正文)"
                                _log_optional("[闲鱼-转聊] 上家回复 识别: 发送者=%s 商品=%s 正文=%s 将落库并转聊给客户" % (sender_id, item_id, _preview + ("..." if len((text or "").strip()) > 120 else "")), level="info")
                                _log_optional("[闲鱼-转聊] 上家回复 step6c self_uid 来源: item.selfUserId=%s item.myUid=%s 最终 self_uid=%s" % (item.get("selfUserId"), item.get("myUid"), self_uid or "(空)"), level="info")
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
                                _users_sup = users
                                _tab_uid_sup = ""
                                if _users_sup and 0 <= tab_index < len(_users_sup):
                                    _u_sup = _users_sup[tab_index] if isinstance(_users_sup[tab_index], dict) else {}
                                    _tab_uid_sup = (_u_sup.get("page_unb") or (_u_sup.get("cookie_dict") or {}).get("unb") or "").strip()
                                    if "@" in _tab_uid_sup:
                                        _tab_uid_sup = _tab_uid_sup.split("@")[0].strip()
                                if _sup_my and _tab_uid_sup and _sup_my != _tab_uid_sup:
                                    _log_optional("[闲鱼-转聊] 上家回复跳过本 tab：消息己方 uid=%s 与当前 tab uid=%s 不一致" % (_sup_my, _tab_uid_sup), level="info")
                                    continue
                                else:

                                    def _run_supplier_reply_then_inject():
                                        import asyncio
                                        from browser_message_handler import process_message_and_get_reply

                                        def _do_relay_after_persist():
                                            """落库成功后的同一分支：执行转聊（handler + 注入）"""
                                            _log_optional("[闲鱼-转聊] 上家回复 落库成功回调 开始 handler senderId=%s itemId=%s" % (_payload_supplier.get("senderId"), _payload_supplier.get("itemId")), level="info")
                                            _users_im = users
                                            _cookie_dict = (_users_im[tab_index].get("cookie_dict") or {}) if (0 <= tab_index < len(_users_im)) else None
                                            _loop = asyncio.new_event_loop()
                                            asyncio.set_event_loop(_loop)
                                            try:
                                                result = _loop.run_until_complete(process_message_and_get_reply(_payload_supplier, db=_db_im(main_window), im_cookie_dict=_cookie_dict))
                                                try:
                                                    if result and isinstance(result, dict):
                                                        _log_optional("[闲鱼-转聊] 上家回复 handler 返回 keys=%s send=%s relay=%s" % (list(result.keys()), result.get("send"), result.get("relay")), level="info")
                                                        if result.get("relay"):
                                                            _log_optional("[闲鱼-转聊] step5d handler 返回 relay=True，即将 emit 注入页面", level="info")
                                                        if result.get("send"):
                                                            _relay_text = (result.get("text") or "").strip()
                                                            _log_optional("[闲鱼-转聊] 转聊结果 具体内容: %s | 已注入页面，待前端发送给客户 cid=%s senderId=%s" % (_relay_text[:500] or "(空)", result.get("cid"), result.get("senderId")), level="info")
                                                            _log_optional("[闲鱼-转聊] step5d handler 返回 send=True cid=%s senderId=%s 即将 emit 注入页面" % (result.get("cid"), result.get("senderId")), level="info")
                                                        main_window.inject_pending_result_signal.emit((result, view))
                                                        _log_optional("[闲鱼-转聊] 上家回复 inject_pending_result_signal.emit 已调用", level="info")
                                                    else:
                                                        _log_optional("[闲鱼-转聊] 上家回复 handler 返回空或非 dict result=%s" % (type(result).__name__,), level="warning")
                                                except Exception as le:
                                                    _log_optional("[闲鱼-转聊] 上家回复 打日志/emit 异常: %s" % (le,), level="warning")
                                            except Exception as e:
                                                import traceback
                                                _log_optional("[闲鱼-上家回复转发-异常] %s\n%s" % (e, traceback.format_exc()), level="warning")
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
                                _log_optional("[闲鱼-转聊] 客户消息未转聊，原因：cid 为空，无法调用 handler | 正文=%s senderId=%s itemId=%s" % ((text or "")[:40], sender_id, item_id), level="info")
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
                                _log_optional("[闲鱼-转聊] 客户消息未转聊，原因：messageId 不符合32位hex | messageId=%s 正文=%s" % (message_id or "(空)", (text or "")[:40]), level="info")
                            elif message_id and len(message_id) == 32 and all(c in "0123456789abcdefABCDEF" for c in message_id):
                                # 上家回复可能先走上家回复路径已注入，四元路径不再重复调用 handler，避免同一条转发两次/多次（只读检查，不写去重表）
                                try:
                                    _my_item_sup = _get_my_item_id_by_source_cached(_db_im(main_window), sender_id, item_id)
                                    if _my_item_sup and _supplier_reply_already_forwarded(sender_id, item_id, text or "", message_id):
                                        continue
                                except Exception:
                                    pass
                                if not _is_likely_user_text_message(extra) and not image_url and not audio_url and not has_video:
                                    _log_optional("[闲鱼-转聊] 客户消息未转聊，原因：非用户普通文本（卡片/系统任务等） | 正文=%s" % ((text or "")[:40],), level="info")
                                    continue  # 非用户普通文本且非图片且非语音且非视频（卡片/系统任务等），不转聊
                                if (text or "").strip() == XIANYU_SYSTEM_MSG_IGNORE:
                                    _log_optional("[闲鱼-转聊] 客户消息未转聊，原因：系统固定文案 | 正文=%s" % ((text or "")[:40],), level="info")
                                    continue  # 系统固定文案，不转聊不自动回复
                                # 语音消息但无 audio_url 时跳过，让 process_and_reply（含 audioUrl）处理，避免百度 ASR 无法调用
                                if ((text or "").strip() == "[语音]" or (text or "").strip() == "[ 语音 ]") and not (audio_url or "").strip():
                                    _log_optional("[闲鱼-转聊] 客户消息未转聊，原因：语音消息无 audioUrl，等待含 audioUrl 推送再处理", level="info")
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
                                _log_optional("[闲鱼-转聊] 收集到四元齐备 cid=%s senderId=%s itemId=%s messageId=%s 正文=%s，准备调用 handler" % (cid, sender_id, item_id, message_id, (text or "")[:60] + ("..." if len(text or "") > 60 else "")), level="info")
                                # 多账号时：仅在与消息己方 uid 一致的 tab 内处理转聊，避免用 A 账号的 view 注入导致用 A 的 cid 发 B 的转聊（ILLEGAL_ITEM）
                                msg_my_uid = (payload.get("myUid") or (self_uid or "")).strip()
                                if "@" in msg_my_uid:
                                    msg_my_uid = msg_my_uid.split("@")[0].strip()
                                _users = users
                                _tab_uid = ""
                                if _users and 0 <= tab_index < len(_users):
                                    _u = _users[tab_index] if isinstance(_users[tab_index], dict) else {}
                                    _tab_uid = (_u.get("page_unb") or (_u.get("cookie_dict") or {}).get("unb") or "").strip()
                                    if "@" in _tab_uid:
                                        _tab_uid = _tab_uid.split("@")[0].strip()
                                if msg_my_uid and _tab_uid and msg_my_uid != _tab_uid:
                                    _log_optional("[闲鱼-转聊] recv 跳过本 tab：消息己方 uid=%s 与当前 tab uid=%s 不一致，避免用错 view 注入" % (msg_my_uid, _tab_uid), level="info")
                                    continue

                                def _run_then_inject_recv():
                                    import asyncio
                                    from browser_message_handler import process_message_and_get_reply
                                    # 落库对方消息；角标只显示服务器推送的未读数，不做本地 +1
                                    try:
                                        _persist_im_incoming(main_window, tab_index, payload)
                                    except Exception as _e:
                                        _log_optional("[闲鱼-角标] recv 四元 未读更新前异常: %s" % _e, level="warning")
                                    _users_im = users
                                    _cookie_dict = (_users_im[tab_index].get("cookie_dict") or {}) if (0 <= tab_index < len(_users_im)) else None
                                    _loop = asyncio.new_event_loop()
                                    asyncio.set_event_loop(_loop)
                                    try:
                                        result = _loop.run_until_complete(process_message_and_get_reply(payload, db=_db_im(main_window), im_cookie_dict=_cookie_dict))
                                        if result and isinstance(result, dict):
                                            if result.get("relay"):
                                                _log_optional("[闲鱼-转聊] step5d handler 返回 relay=True，即将 emit 注入页面", level="info")
                                            # 己方发出统一以回显落库，此处不再落库
                                            main_window.inject_pending_result_signal.emit((result, view))
                                    except Exception as e:
                                        try:
                                            import traceback
                                            _log_optional("[闲鱼-recv转发-异常] %s\n%s" % (e, traceback.format_exc()), level="warning")
                                        except Exception:
                                            pass
                                    finally:
                                        _loop.close()

                                # 语音消息：使用百度短语音识别 转文字（直接支持 amr，无需 ffmpeg），再调 handler
                                def _start_handler():
                                    import threading
                                    threading.Thread(target=_run_then_inject_recv, daemon=True).start()

                                def _voice_log(msg):
                                    _log_optional("[语音转文字] %s" % msg, level="info")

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
                    elif typ == TYPE_SEND:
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
                    elif typ == TYPE_SESSION_SYNC:
                        # 角标只由 dom_badge 写入，此处不再写角标
                        pass
                    elif typ == TYPE_DOM_BADGE:
                        # dom_badge 来自当前轮询的该 tab 页面；不写终端日志，避免轮询刷屏
                        _uid = (item.get("uid") or "").strip()
                        _count = item.get("count")
                        _no_element = item.get("noElement") is True
                        _source = item.get("source") or ""
                        if _no_element or (_count is None and not _source):
                            pass
                        else:
                            if _count is not None:
                                _ti = tab_index
                                if _uid:
                                    _users = users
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
                    elif typ == TYPE_RECV_RAW:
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
                                        # 反查仅由「点击查询上家 id」触发 DOM 收集后再查库，推送不再触发
                                        # 列表推送里通常带对方头像/昵称，按 customer_uid 回写 im_customers（跳过己方 uid）
                                        try:
                                            _user_id = _im_current_user_id(main_window)
                                            _db = _db_im(main_window)
                                            _my_uid = ""
                                            if tab_index >= 0 and tab_index < len(users):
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
                    elif typ == TYPE_SEND_RAW:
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
                    elif typ == TYPE_PROCESS_AND_REPLY:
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
                            _log_optional("[闲鱼-转聊] process_and_reply 客户消息未转聊，原因：四元不齐备 cid=%s senderId=%s itemId=%s messageId_len=%s 正文=%s" % (bool(p_cid), bool(p_sender), bool(p_item), len(p_msg_id or ""), (p_text or "")[:40]), level="info")
                            continue
                        if payload.get("fromSelf"):
                            continue  # 己方发出不转聊
                        if not p_text and not p_image and not p_audio and not p_has_video:
                            continue
                        if _recv_dedup_should_skip(p_cid, p_msg_id, "process_and_reply"):
                            _log_optional("[闲鱼-转聊] process_and_reply 客户消息未转聊，原因：去重跳过 cid=%s messageId=%s" % (p_cid, p_msg_id), level="info")
                            continue
                        _log_optional("[闲鱼-转聊] process_and_reply 收集到四元齐备 cid=%s senderId=%s itemId=%s messageId=%s 正文=%s，准备调用 handler" % (p_cid, p_sender, p_item, p_msg_id, (p_text or "")[:60] + ("..." if len(p_text or "") > 60 else "")), level="info")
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
                        _users_pp = users
                        _tab_uid_pp = ""
                        if _users_pp and 0 <= tab_index < len(_users_pp):
                            _u_pp = _users_pp[tab_index] if isinstance(_users_pp[tab_index], dict) else {}
                            _tab_uid_pp = (_u_pp.get("page_unb") or (_u_pp.get("cookie_dict") or {}).get("unb") or "").strip()
                            if "@" in _tab_uid_pp:
                                _tab_uid_pp = _tab_uid_pp.split("@")[0].strip()
                        if _msg_my_uid and _tab_uid_pp and _msg_my_uid != _tab_uid_pp:
                            _log_optional("[闲鱼-转聊] process_and_reply 跳过本 tab：消息己方 uid=%s 与当前 tab uid=%s 不一致，避免用错 view 注入" % (_msg_my_uid, _tab_uid_pp), level="info")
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
                            _users_im = users
                            _cookie_dict = (_users_im[tab_index].get("cookie_dict") or {}) if (0 <= tab_index < len(_users_im)) else None
                            _loop = asyncio.new_event_loop()
                            asyncio.set_event_loop(_loop)
                            try:
                                result = _loop.run_until_complete(process_message_and_get_reply(_payload, db=_db_im(main_window), im_cookie_dict=_cookie_dict))
                                if result and isinstance(result, dict):
                                    if result.get("relay"):
                                        _log_optional("[闲鱼-转聊] step5d handler 返回 relay=True，即将 emit 注入页面", level="info")
                                    # 己方发出统一以回显落库，此处不再落库
                                    main_window.inject_pending_result_signal.emit((result, view))
                            except Exception as e:
                                try:
                                    import traceback
                                    _log_optional("[闲鱼-process_and_reply-异常] %s\n%s" % (e, traceback.format_exc()), level="warning")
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
                    elif typ == TYPE_SENT_BY_ME:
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
                    elif typ == TYPE_RELAY_LOG:
                        msg = (item.get("message") or "").strip()
                        if msg:
                            # 连续相同转聊日志只打一次，避免 WS 多次触发导致刷屏
                            _last = getattr(main_window, "_last_relay_log_message", None)
                            if msg != _last:
                                main_window._last_relay_log_message = msg
                                lines_to_print.append("[闲鱼-转聊] " + msg)
                    elif typ == TYPE_IMAGE_SEND_CAPTURE:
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
                    for line in lines_to_print:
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
                    # 投递到主线程再写界面日志，避免 JS 回调非主线程导致界面不刷新
                    if main_window and hasattr(main_window, "_log") and lines_to_print:
                        lines_copy = list(lines_to_print)
                        _max_ui = 100
                        if len(lines_copy) > _max_ui:
                            _t = len(lines_copy) - _max_ui
                            lines_copy = lines_copy[:_max_ui]
                            lines_copy.append("[闲鱼-队列] 本批界面日志超过%d条，已省略后%d条" % (_max_ui, _t))
                        def _flush_ui_log():
                            for ln in lines_copy:
                                try:
                                    main_window._log(ln)
                                except Exception:
                                    pass
                        QTimer.singleShot(0, _flush_ui_log)
            except KeyboardInterrupt:
                import sys
                sys.exit(0)
            except Exception as e:
                pass
        view.page().runJavaScript(js, on_result)

    # 前台与后台页面轮询间隔一致，统一每 800ms 轮询所有标签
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

