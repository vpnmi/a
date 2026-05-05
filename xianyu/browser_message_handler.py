#!/usr/bin/env python3
"""
浏览器推送消息处理：事件驱动，收到消息后同步处理并返回待发送内容，由浏览器直接 ws.send（无轮询）
"""
import asyncio
import time
from typing import Optional, Dict, Any
from loguru import logger

# 转聊会话仅存数据库，不再用内存；唯一性只认 32 位 hex messageId，由前端只对该类推送调用 process-and-reply

# 视频消息固定回复文案
VIDEO_REPLY_MSG = "今天我这边网络很卡打不开视频文件，你可以发图片加以描述具体问题给我谢谢!"

# 系统模板消息，不转聊且不自动回复（与推送格式无关，仅按内容匹配；系统提示与正常回复在推送里结构相同）
SYSTEM_SKIP_TEMPLATES = (
    '[我已拍下，待付款]', '[已付款，待发货]', '[你关闭了订单，钱款已原路退返]',
    '发来一条消息', '发来一条新消息', '[买家确认收货，交易成功]', '[你已确认收货，交易成功]',
    '[你已发货]', '快给ta一个评价吧~', '快给ta一个评价吧～', '卖家人不错？送Ta闲鱼小红花', '[卡片消息]',
    '想要卖家更快回复？平台帮你催促，点击"叮一下"',  # 平台「叮一下」系统提示，界面灰底无头像
)

# 广告特征关键词：消息中含任意一条「强特征」或含 2 条及以上「一般特征」则视为广告，不转聊、不自动回复
AD_STRONG_KEYWORDS = (
    '骏达寄件', '小禾呈序', '小 禾呈 序', '小 禾 呈 序', '上门取件首重', '首重只要',
    '寄件小程', '嗖《', '搜《', '薅个运费',
    '快手亲朋好友来发财', '扫码助力', '助力成功即可', '1佣金',
)
# 不含「寄快递/顺丰/网购退货/运费差价」等正常客户常说的词，避免误拦
AD_NORMAL_KEYWORDS = (
    '上门取件', '首重', '闲鱼大卖', '三通一达',
)
# 老物件广告词：同时命中 2 个及以上则视为广告，不转聊
AD_OLD_ITEMS_KEYWORDS = (
    '瓷器', '茶壶', '算盘', '墨盒', '老酒', '药丸', '像章', '书画', '蛐蛐罐', '紫砂壶',
    '眼镜', '秤杆', '烟嘴', '老葫芦', '小人书', '老照片', '数码相机', '旧手机',
)


def _relay_global_enabled(db) -> bool:
    """转聊总开关：仅当库中明确为 1/true 时开启；未设置、空或其它值视为关闭（默认关闭）。"""
    if not db:
        return False
    try:
        raw = (db.get_system_setting("relay_global_enabled") or "").strip().lower()
        return raw in ("1", "true")
    except Exception:
        return False


def _relay_blocked_by_user_keywords(db, message: str) -> bool:
    """若当前用户配置了「屏蔽转聊关键字」，且消息命中任一条则返回 True（不转聊）。"""
    if not message or not isinstance(message, str) or not db:
        return False
    try:
        raw = db.get_system_setting("relay_block_keywords") or ""
        if not raw.strip():
            return False
        import json
        kw_list = json.loads(raw)
        if not isinstance(kw_list, list):
            return False
        msg = message.strip()
        for k in kw_list:
            s = (str(k) or "").strip()
            if s and s in msg:
                return True
        return False
    except Exception:
        return False


def _looks_like_ad(text: str) -> bool:
    """判断消息是否像广告（寄件/运费推广、老物件批发等），此类不转聊、不自动回复。"""
    if not text or not isinstance(text, str):
        return False
    t = text.strip()
    if len(t) < 10:
        return False
    for k in AD_STRONG_KEYWORDS:
        if k in t:
            return True
    hits = sum(1 for k in AD_NORMAL_KEYWORDS if k in t)
    if hits >= 2:
        return True
    # 老物件广告词：同时命中 2 个及以上则不转聊
    old_items_hits = sum(1 for k in AD_OLD_ITEMS_KEYWORDS if k in t)
    return old_items_hits >= 2


def _get_cookie_id() -> Optional[str]:
    """获取第一个启用的 cookie_id，优先从 CookieManager（浏览器模式）"""
    try:
        import cookie_manager as cm
        if cm.manager and cm.manager.cookies:
            for cid in cm.manager.cookies:
                if cm.manager.get_cookie_status(cid):
                    return cid
            return next(iter(cm.manager.cookies.keys()), None)
        from db import db_manager
        all_cookies = db_manager.get_all_cookies()
        if not all_cookies:
            return None
        for cid in all_cookies.keys():
            if cm.manager and cm.manager.get_cookie_status(cid):
                return cid
        return next(iter(all_cookies.keys()))
    except Exception:
        return None


def _get_cookie_value(cookie_id: str) -> Optional[str]:
    """获取 cookie 值，优先从 CookieManager（浏览器模式）"""
    try:
        import cookie_manager as cm
        if cm.manager and cm.manager.cookies:
            return cm.manager.cookies.get(cookie_id)
        from db import db_manager
        return db_manager.get_cookie(cookie_id)
    except Exception:
        return None


def _contains_video_url(s) -> bool:
    """简单判断：文本中是否包含闲鱼视频 URL 特征。排除 xianyu_imaudio（音频也走 xianyu-video 域名）。"""
    if not s or not isinstance(s, str):
        return False
    if "xianyu_imaudio" in s:
        return False  # 音频 URL，非视频
    return "xianyu-video" in s or "xianyu_imvod_private" in s or ".mp4" in s


def _get_myid(cookie_id: str) -> Optional[str]:
    """从 cookie 获取 myid (unb)"""
    val = _get_cookie_value(cookie_id)
    if not val:
        return None
    try:
        c = {}
        for part in val.split(';'):
            part = part.strip()
            if '=' in part:
                k, v = part.split('=', 1)
                c[k.strip()] = v.strip()
        return c.get('unb') or c.get('unb'.split('@')[0])
    except Exception:
        return None


async def process_message_and_get_reply(payload: Dict[str, Any], db=None, im_cookie_dict: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    """
    事件驱动：收到消息后同步处理，返回需浏览器发送的内容（若有）
    db: 可选，与「已发布/设置转聊」同库的 DBManager，用于转聊查询；不传则用全局 db_manager。
    im_cookie_dict: 可选，当前 IM 标签页的 cookie 字典（转聊在 IM 页触发时传入），优先使用，不再依赖 DB/CookieManager。
    返回: {send: bool, cid?, senderId?, text?}
    """
    try:
        from config import AUTO_REPLY
        from db import db_manager
        from ai_reply_engine import ai_reply_engine

        # 转聊相关查库与「已发布」一致，避免换表后查错库
        _db = db if db is not None else db_manager
        if db is not None:
            logger.debug("[闲鱼-转聊] 使用传入 DB 进行转聊查询（与已发布同库）")

        if im_cookie_dict and isinstance(im_cookie_dict, dict):
            unb = (im_cookie_dict.get("unb") or "").strip()
            cookie_id = "shop_%s" % (unb or "im")
        else:
            cookie_id = _get_cookie_id()
        if not cookie_id:
            return {"send": False}

        import re

        def _decode_unicode(s):
            if not s or not isinstance(s, str) or '\\u' not in s:
                return s
            try:
                return re.sub(r'\\u([0-9a-fA-F]{4})', lambda m: chr(int(m.group(1), 16)), s)
            except Exception:
                return s

        if isinstance(payload, dict):
            for k in list(payload.keys()):
                v = payload[k]
                if isinstance(v, str) and '\\u' in v:
                    payload[k] = _decode_unicode(v)

        myid = payload.get('myUid') or (im_cookie_dict.get("unb") if (im_cookie_dict and isinstance(im_cookie_dict, dict)) else None) or _get_myid(cookie_id)
        send_user_id = (payload.get('senderId') or '').strip()
        send_user_name = (payload.get('senderName') or '未知用户').strip()
        send_message = (payload.get('text') or '').strip()
        image_url = (payload.get('imageUrl') or '').strip()
        audio_url = (payload.get('audioUrl') or '').strip()
        chat_id = (payload.get('cid') or '').strip()
        item_id = (payload.get('itemId') or '').strip()
        from_self = payload.get('fromSelf', False)

        # 若前端传来的是整段原始内容（text 里含 itemId/senderUserId/reminderUrl 等），从整段里解析出正文、商品ID、对方ID，便于日志和转聊
        raw_str = send_message or str(payload) if isinstance(payload, dict) else str(payload)
        # 视频判断：仅通过 URL 特征（xianyu-video / xianyu_imvod_private / .mp4）
        is_video = (
            _contains_video_url(send_message) or _contains_video_url(raw_str)
            or _contains_video_url(str(payload))
            or send_message in ("[视频]", "[ 视频 ]")
        )
        # 优先从 reminderUrl 解析（链接里常有 itemId= & peerUserId=）
        reminder_url = (payload.get("reminderUrl") or "") if isinstance(payload.get("reminderUrl"), str) else ""
        if not reminder_url and isinstance(payload, dict):
            m = re.search(r"reminderUrl[\"']?\s*:\s*[\"']([^\"']+)", raw_str)
            if m:
                reminder_url = (m.group(1) or "").strip()
        if reminder_url:
            if not item_id:
                m = re.search(r"itemId=(\d+)", reminder_url)
                if m:
                    item_id = m.group(1).strip()
            if not send_user_id:
                m = re.search(r"peerUserId=(\d+)", reminder_url)
                if m:
                    send_user_id = m.group(1).strip()
        if isinstance(payload, dict) and (not item_id or not send_user_id or (len(send_message) > 200 and "itemId=" in send_message)):
            if "itemId=" in raw_str and not item_id:
                m = re.search(r"itemId=(\d+)", raw_str)
                if m:
                    item_id = m.group(1).strip()
            if not send_user_id:
                m = re.search(r"senderUserId[\"']?\s*:\s*[\"']?(\d+)", raw_str)
                if not m:
                    m = re.search(r"peerUserId=(\d+)", raw_str)
                if not m:
                    m = re.search(r"(\d{10,})@goofish", raw_str)
                if m:
                    send_user_id = m.group(1).strip()
            # 从原始串里抽出对方发送的正文（如 "冲冲冲"），避免日志里是一整坨乱码（payload 已入口统一转码，此处 cand 若来自 raw_str 可能仍含 \u，再解一次）
            for pat in [r"reminderContent[\"']?\s*:\s*[\"']([^\"']{1,200})[\"']", r'"text"\s*:\s*"([^"]{1,200})"']:
                m = re.search(pat, raw_str)
                if m:
                    cand = (m.group(1) or "").strip()
                    if len(cand) <= 200 and not cand.startswith("{") and cand:
                        send_message = _decode_unicode(cand)
                        break
            if not send_message or (len(send_message) > 100 and "itemId=" in raw_str):
                m = re.search(r"[\u4e00-\u9fff]{2,30}", raw_str)
                if m:
                    cand = m.group(0).strip()
                    if 2 <= len(cand) <= 50:
                        send_message = cand

        if from_self or send_user_id == myid:
            to_info = f"发给 {send_user_id}" if send_user_id else ""
            logger.info(f"[浏览器] 【手动发出】 {to_info} 商品({item_id}): {send_message}")
            # 供 ui_tab_im 对手动发出消息落库：带上 manual_sent、text、senderId（对方 uid）
            return {"send": False, "manual_sent": True, "text": send_message or "", "senderId": send_user_id or ""}

        msg_time = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime())
        logger.info(f"[{msg_time}] 【收到】用户: {send_user_name} (ID: {send_user_id}), 商品({item_id}): {send_message}")
        logger.info(f"[{msg_time}] 【对方发送】「{send_message}」 关联商品ID= {item_id or '(空)'} 对方ID= {send_user_id or '(空)'}")

        # 唯一性只认 32 位 hex messageId，由前端仅对该类推送调用 process-and-reply；通过正文/时间判断去重已取消

        # 若前端未传 itemId，尝试从 payload 的 extra/reminderUrl 中解析（如 "fleamarket://...?itemId=1021420410228&..."）
        if not item_id and isinstance(payload, dict):
            extra = payload.get("extra") or payload.get("reminderUrl") or ""
            if isinstance(extra, dict):
                extra = (extra.get("reminderUrl") or "") if isinstance(extra.get("reminderUrl"), str) else ""
            if isinstance(extra, str) and "itemId=" in extra:
                m = re.search(r"itemId=([^&]+)", extra)
                if m:
                    item_id = (m.group(1) or "").strip()
                    if item_id:
                        logger.info(f"[{msg_time}] 【转聊】从 payload 中解析到 itemId={item_id}")
            if not item_id and raw_str and "itemId=" in raw_str:
                m = re.search(r"itemId=(\d+)", raw_str)
                if m:
                    item_id = m.group(1).strip()
                    logger.info(f"[{msg_time}] 【转聊】从 payload 正文中解析到 itemId={item_id}")
        if not item_id:
            item_id = f"auto_{send_user_id}_{int(time.time())}"
            logger.info(f"[{msg_time}] 【转聊】缺少商品ID，使用占位 item_id={item_id}，无法按商品判断转聊")

        # ---------- 转聊逻辑（详见项目内 上家下家转聊.md）----------
        # 场景A 客户->上家：发送者非上家、商品为本店转聊商品 -> 返回 relay:True，前端 create 后发正文。
        # 场景B 上家->买家：发送者+商品命中上家绑定 -> 查捆绑表得买家 uid/cid -> 返回 send:True, relayToBuyer:True，前端直接 send_message。
        if not _relay_global_enabled(_db):
            logger.info(f"[{msg_time}] 【转聊】转聊总开关已关闭，跳过转聊逻辑")
        elif item_id:
            try:
                logger.info(f"[{msg_time}] 【转聊】step1 收到推送: senderId={send_user_id or '(空)'}, itemId={item_id}, cid={chat_id or '(空)'}, 正文长度={len(send_message or '')}")

                # 0) 若已有该客户的转聊会话但当时 cid 为空，后续同客户同商品推送带 cid 时回填（仅数据库）
                key_item = str(item_id).strip()
                if key_item and chat_id and not key_item.startswith("auto_"):
                    db_sess = _db.get_relay_session(key_item)
                    if db_sess and db_sess.get("customer_id") == send_user_id:
                        existing_cid = (db_sess.get("customer_chat_id") or "").strip()
                        if not existing_cid:
                            try:
                                _db.save_relay_session(key_item, send_user_id, chat_id.strip())
                            except Exception as ex:
                                logger.warning(f"[{msg_time}] 【转聊】step1b 回填cid写DB失败: {ex}")
                            logger.info(f"[{msg_time}] 【转聊】step1b 回填客户会话 cid，item_id={key_item}，customer_id={send_user_id}")

                # 唯一判断：先查 (发送者id, 商品id) 是否上家→我们绑定
                logger.info(f"[{msg_time}] 【转聊】step2 查(发送者,商品id)是否上家->我们绑定: send_user_id={send_user_id}, item_id={item_id}")
                my_item_id = _db.get_my_item_id_by_source(send_user_id, item_id)
                logger.info(f"[{msg_time}] 【转聊】step3 上家绑定查询结果: my_item_id={my_item_id or '(空，表示非上家消息)'}")

                # 场景B：上家回复（推送里 item_id 为上家商品 id）→ 仅按捆绑表(上家uid+上家商品id)查，命中则转发，未命中则不转发（无回退）
                if my_item_id:
                    my_item_id_str = str(my_item_id).strip()
                    logger.info(f"[{msg_time}] 【转聊】step4 判定为上家回复，需转发给客户；本店商品id={my_item_id_str}，查捆绑表 上家uid={send_user_id} 上家商品id={item_id}")
                    binding = _db.get_relay_binding_by_source(send_user_id, item_id)
                    if not binding or not binding.get("customer_uid"):
                        logger.info(f"[{msg_time}] 【转聊】step5 捆绑表未命中，不转发（仅捆绑表，无回退） 上家uid={send_user_id} 上家商品id={item_id}")
                        logger.info(f"[{msg_time}] 【转聊】step7 不转发原因: 无捆绑记录(客户未先咨询该上家商品或捆绑未写入)，上家uid={send_user_id} 上家商品id={item_id}")
                    else:
                        customer_id = binding.get("customer_uid")
                        db_cid = (binding.get("customer_chat_id") or "").strip()
                        my_item_id_str = (binding.get("my_item_id") or my_item_id_str).strip()
                        logger.info(f"[{msg_time}] 【转聊】step5 捆绑表命中: 买家={customer_id} 本店商品={my_item_id_str} cid={db_cid or '(空)'}")
                        logger.info(f"[{msg_time}] 【转聊】step6 从捆绑表取到客户会话 -> 转发给客户 {customer_id}，cid={db_cid or '由前端create'}" + (" 图片" if image_url else "") + (" 语音" if audio_url else "") + " -> 转发成功")
                        _unb_from_cookie = (im_cookie_dict.get("unb") if (im_cookie_dict and isinstance(im_cookie_dict, dict)) else None)
                        _myid_from_get = _get_myid(cookie_id)
                        logger.info(f"[{msg_time}] 【转聊】step6b myid 来源: payload.myUid={payload.get('myUid')!r}, im_cookie_dict.unb={_unb_from_cookie!r}, _get_myid(cookie_id)={_myid_from_get!r}, 最终 myid={myid!r}")
                        result = {"send": True, "cid": db_cid, "senderId": customer_id, "text": send_message, "myUid": myid or "", "itemId": my_item_id_str, "relayToBuyer": True}
                        _content_preview = (send_message or "")[:200].replace("\n", " ")
                        logger.info(f"[{msg_time}] 【转聊】转聊结果(上家回复): 内容={_content_preview}{'...' if len(send_message or '') > 200 else ''} | 目标客户={customer_id} cid={db_cid or '由前端create'}")
                        if image_url:
                            result["imageUrl"] = image_url
                            logger.info(f"[{msg_time}] 【转聊】step6 上家回图片，转发给客户 imageUrl={image_url[:80]}...")
                        elif is_video:
                            result["text"] = VIDEO_REPLY_MSG
                            logger.info(f"[{msg_time}] 【转聊】step6 上家回视频，回复客户固定文案")
                        elif audio_url:
                            extra = payload.get("extra") or {}
                            voice_transcript = (extra.get("voiceTranscript") or "").strip() if isinstance(extra, dict) else ""
                            if voice_transcript:
                                result["text"] = voice_transcript
                                logger.info(f"[{msg_time}] 【转聊】step6 上家回语音，使用官方转文字 text={voice_transcript[:50]}...")
                            else:
                                logger.info(f"[{msg_time}] 【转聊】step6 上家回语音，无转写结果，不转发")
                                return {"send": False}
                        else:
                            logger.info(f"[{msg_time}] 【转聊】step6 上家回文本，转发给客户 text={send_message[:50]}")
                        return result

                # 场景A：客户咨询（推送里 item_id 为我们商品 id）→ 转发给上家
                logger.info(f"[{msg_time}] 【转聊】step2b 查商品id是否我们商品->上家绑定: item_id={item_id}")
                info = _db.get_relay_info_by_my_item_id(item_id)
                relay_on = bool(info and info.get("relay_chat"))
                src_shop = info.get("source_shop_id") if info else ""
                is_source = send_user_id == src_shop
                logger.info(f"[{msg_time}] 【转聊】step3b 我们商品绑定结果: 是转聊商品={relay_on}, source_shop_id={src_shop or '(空)'}, 发送者是否上家={is_source}")
                if info and info.get("relay_chat") and send_user_id != info.get("source_shop_id"):
                    if send_message in SYSTEM_SKIP_TEMPLATES:
                        logger.info(f"[闲鱼-转聊] 客户消息未转聊，原因：系统模板消息 | 内容=[{send_message[:30]}...]")
                    elif _looks_like_ad(send_message):
                        logger.info(f"[闲鱼-转聊] 客户消息未转聊，原因：识别为广告消息 | 内容=[{send_message[:50]}...]")
                    elif _relay_blocked_by_user_keywords(_db, send_message):
                        logger.info(f"[闲鱼-转聊] 客户消息未转聊，原因：命中屏蔽转聊关键字 | 内容=[{send_message[:50]}...]")
                    else:
                        source_shop_id = info.get("source_shop_id")
                        source_item_id = info.get("source_item_id")
                        if source_shop_id and source_item_id:
                            key_item = (info.get("my_item_id") or "").strip() or str(item_id).strip()
                            logger.info(f"[{msg_time}] 【转聊】step5b 判定为客户咨询，生成转聊指令: 客户({send_user_id})->上家({source_shop_id}) 源商品({source_item_id})，绑定写入数据库 -> 转聊成功")
                            try:
                                _db.save_relay_session(key_item, send_user_id, chat_id or "")
                            except Exception as ex:
                                logger.error(f"[{msg_time}] 【转聊】客户会话写入数据库失败(上家回复将无法转发): {ex}")
                            try:
                                _db.save_relay_binding(send_user_id, key_item, source_item_id, source_shop_id, chat_id or "")
                                logger.info(f"[{msg_time}] 【转聊】捆绑写入成功: 买家={send_user_id} 本店商品={key_item} 上家={source_shop_id} 上家商品={source_item_id} cid={chat_id or '(空)'}")
                            except Exception as ex:
                                logger.error(f"[{msg_time}] 【转聊】捆绑写入数据库失败(上家回复将无法按捆绑转发): {ex}")
                                # 不打出「捆绑写入成功」，上面已打失败
                            if is_video:
                                logger.info(f"[{msg_time}] 【转聊】step5b 客户发视频，不转聊，直接回复固定文案")
                                return {"send": True, "cid": chat_id, "senderId": send_user_id, "text": VIDEO_REPLY_MSG, "myUid": myid or ""}
                            result = {
                                "send": False,
                                "relay": True,
                                "relayPeerUserId": source_shop_id,
                                "relayItemId": source_item_id,
                                "relayText": send_message,
                                "relayMyUid": myid or "",
                                "relayMyItemId": key_item,
                                "relayBuyerCid": (chat_id or "").strip(),
                                "relayBuyerSenderId": (send_user_id or "").strip(),
                            }
                            if image_url:
                                result["relayImageUrl"] = image_url
                                logger.info(f"[{msg_time}] 【转聊】step5b 客户发图片，relayImageUrl={image_url[:80]}...")
                            elif audio_url:
                                # 语音只转文本转发，不直接转发；转文字失败则不转发
                                extra = payload.get("extra") or {}
                                voice_transcript = (extra.get("voiceTranscript") or "").strip() if isinstance(extra, dict) else ""
                                if voice_transcript:
                                    result["relayText"] = voice_transcript
                                    logger.info(f"[{msg_time}] 【转聊】step5b 客户发语音，使用官方转文字 relayText={voice_transcript[:50]}...")
                                else:
                                    # 仅依赖浏览器内 JS 转写，不再用 Python 取 cookie 兜底（该方案已证实失败）
                                    logger.info(f"[{msg_time}] 【转聊】step5b 客户发语音，无转写结果，不转发")
                                    return {"send": False}
                            else:
                                logger.info(f"[{msg_time}] 【转聊】step5b 客户发文本，relayText={send_message[:50]}")
                            # 完整日志：便于排查转聊卡在哪一步
                            relay_text = result.get("relayText") or ""
                            logger.info(
                                f"[{msg_time}] 【转聊】step5c 返回转聊结果: relayPeerUserId={source_shop_id}, relayItemId={source_item_id}, "
                                f"relayText长度={len(relay_text)}, relayMyItemId={key_item}, keys={list(result.keys())}"
                            )
                            return result
                        else:
                            logger.warning(f"[闲鱼-转聊] 客户消息未转聊，原因：上家/源商品ID为空 | source_shop_id={source_shop_id or '(空)'} source_item_id={source_item_id or '(空)'}")
                elif not info or not info.get("relay_chat"):
                    logger.info(f"[闲鱼-转聊] 客户消息未转聊 | 商品id={item_id}，具体原因见上方 [闲鱼-转聊] 不转聊原因 日志")
                elif is_source:
                    logger.info(f"[闲鱼-转聊] 客户消息未转聊，原因：发送者就是上家，不重复转给上家")
            except Exception as e:
                logger.warning(f"[{msg_time}] 【转聊】转聊处理异常: {type(e).__name__}: {e}")

        # ---------- 自动回复 ----------
        if not AUTO_REPLY.get('enabled', True):
            logger.info(f"[{msg_time}] 【{cookie_id}】【系统】自动回复已禁用")
            return {"send": False}

        if send_message in SYSTEM_SKIP_TEMPLATES:
            logger.info(f"[{msg_time}] 【{cookie_id}】系统消息不处理")
            return {"send": False}
        if _looks_like_ad(send_message):
            logger.info(f"[{msg_time}] 【{cookie_id}】广告消息不处理、不回复 内容=[{send_message[:50]}...]")
            return {"send": False}

        # 收到视频文件时直接回复固定文案（客户发视频、非转聊场景等）
        if is_video:
            logger.info(f"[{msg_time}] 【{cookie_id}】收到视频，回复固定文案")
            return {"send": True, "cid": chat_id, "senderId": send_user_id, "text": VIDEO_REPLY_MSG, "myUid": myid or ""}

        reply = None
        if AUTO_REPLY.get('api', {}).get('enabled', False):
            try:
                import aiohttp
                api_url = AUTO_REPLY.get('api', {}).get('url', 'http://localhost:18080/xianyu/reply')
                async with aiohttp.ClientSession() as session:
                    async with session.post(api_url, json={
                        "send_user_id": send_user_id, "send_user_name": send_user_name,
                        "send_message": send_message, "item_id": item_id
                    }, timeout=aiohttp.ClientTimeout(total=10)) as resp:
                        data = await resp.json()
                        if str(data.get('code')) == '200':
                            reply = data.get('data', {}).get('send_msg')
                            if reply:
                                reply = reply.format(send_user_id=send_user_id, send_user_name=send_user_name, send_message=send_message)
            except Exception as e:
                logger.error(f"API 回复失败: {e}")

        if not reply:
            reply = await _get_keyword_reply(cookie_id, send_user_name, send_user_id, send_message, item_id)
        if not reply:
            reply = await _get_ai_reply(cookie_id, send_user_name, send_user_id, send_message, item_id, chat_id)
        if not reply:
            reply = await _get_default_reply(cookie_id, send_user_name, send_user_id, send_message)

        if reply:
            logger.info(f"[{msg_time}] 【{cookie_id}】【发出】用户: {send_user_name} (ID: {send_user_id}), 商品({item_id}): {reply}")
            return {"send": True, "cid": chat_id, "senderId": send_user_id, "text": reply, "myUid": myid or ""}
        logger.info(f"[{msg_time}] 【{cookie_id}】【系统】未找到匹配的回复规则，不回复")
        return {"send": False}

    except Exception as e:
        logger.error(f"处理浏览器消息异常: {e}")
        import traceback
        logger.debug(traceback.format_exc())
        return {"send": False}


async def process_message(payload: Dict[str, Any]) -> None:
    """兼容旧接口：调用事件驱动逻辑（无队列，仅日志场景用）"""
    await process_message_and_get_reply(payload)


async def _get_keyword_reply(cookie_id: str, send_user_name: str, send_user_id: str, send_message: str, item_id: str) -> Optional[str]:
    try:
        from db import db_manager
        keywords = db_manager.get_keywords_with_item_id(cookie_id)
        if not keywords:
            return None
        if item_id:
            for keyword, reply, kw_item_id in keywords:
                if kw_item_id == item_id and keyword.lower() in send_message.lower():
                    return reply.format(send_user_name=send_user_name, send_user_id=send_user_id, send_message=send_message)
        for keyword, reply, kw_item_id in keywords:
            if not kw_item_id and keyword.lower() in send_message.lower():
                return reply.format(send_user_name=send_user_name, send_user_id=send_user_id, send_message=send_message)
    except Exception:
        pass
    return None


async def _get_ai_reply(cookie_id: str, send_user_name: str, send_user_id: str, send_message: str, item_id: str, chat_id: str) -> Optional[str]:
    try:
        from db import db_manager
        from ai_reply_engine import ai_reply_engine
        if not ai_reply_engine.is_ai_enabled(cookie_id):
            return None
        item_info_raw = db_manager.get_item_info(cookie_id, item_id)
        item_info = {
            'title': item_info_raw.get('item_title', '未知商品') if item_info_raw else '未知商品',
            'price': float(str(item_info_raw.get('item_price', '0')).replace(',', '')) if item_info_raw else 0,
            'desc': item_info_raw.get('item_description', '暂无') if item_info_raw else '暂无'
        }
        return ai_reply_engine.generate_reply(
            message=send_message, item_info=item_info, chat_id=chat_id,
            cookie_id=cookie_id, user_id=send_user_id, item_id=item_id
        )
    except Exception:
        pass
    return None


async def _get_default_reply(cookie_id: str, send_user_name: str, send_user_id: str, send_message: str) -> Optional[str]:
    try:
        from db import db_manager
        result = db_manager.get_default_reply(cookie_id)
        if not result or not result.get('enabled'):
            return None
        content = result.get('reply_content') or ''
        return content.format(send_user_name=send_user_name, send_user_id=send_user_id, send_message=send_message)
    except Exception:
        pass
    return None
