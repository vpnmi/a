# -*- coding: utf-8 -*-
"""
浏览器扩展专用：在扩展内拉取 basket card.json 后提交入库（与桌面 detail_card 同源映射）。
需登录：Authorization: Bearer <session_token>。
"""
from __future__ import annotations

import json
import urllib.parse


def handle_chajian_collect_card(handler) -> None:
    self = handler
    if not self._ensure_login():
        return
    try:
        import wb_db
        from services.card_fetch import resolve_product_image_urls
        from services.card_map import product_dict_from_card
    except ImportError as e:
        self._send_json({"ok": False, "error": str(e)}, 500)
        return

    p = self._read_json_body()
    if not isinstance(p, dict):
        self._send_json({"ok": False, "error": "请求体须为 JSON 对象"}, 400)
        return
    try:
        nmid = int(p.get("nm_id") or 0)
    except (TypeError, ValueError):
        nmid = 0
    if nmid <= 0:
        self._send_json({"ok": False, "error": "缺少或无效的 nm_id"}, 400)
        return
    card = p.get("card_json")
    if not isinstance(card, dict):
        self._send_json({"ok": False, "error": "缺少 card_json 对象（请由扩展请求 basket card.json）"}, 400)
        return

    u = self._get_auth_user()
    uid = int(u["id"])

    pd = product_dict_from_card(card, str(nmid))
    if not pd:
        self._send_json(
            {"ok": False, "error": "card_json 无法映射为商品（nm 不匹配或结构异常）", "nm_id": nmid},
            400,
        )
        return

    if not wb_db._product_dict_has_collect_price(pd):
        self._send_json(
            {
                "ok": False,
                "error": "该 card 无有效采集价，跳过入库（与桌面采集一致）",
                "nm_id": nmid,
                "action": "skip_no_price",
            },
            400,
        )
        return

    sizes_list = pd.get("sizes") or []
    if not isinstance(sizes_list, list):
        sizes_list = []
    try:
        pid = int(pd.get("id") or nmid)
    except (TypeError, ValueError):
        pid = nmid
    pics = pd.get("pics") or 0
    try:
        pics_i = int(pics) if pics is not None else 0
    except (TypeError, ValueError):
        pics_i = 0
    all_images = resolve_product_image_urls(pid, pics_i)
    main_image = all_images[0] if all_images else ""
    raw_str = json.dumps(card, ensure_ascii=False)

    entry_type = p.get("collect_entry_type")
    entry_val = p.get("collect_entry_value")
    ct = str(entry_type).strip()[:64] if entry_type is not None else None
    cv = str(entry_val).strip()[:512] if entry_val is not None else None
    if not ct:
        ct = "chajian"
    if not cv:
        cv = str(nmid)

    ok_save = wb_db.save_product(
        pid,
        pd,
        all_images,
        sizes_list,
        raw_str,
        root_id=pd.get("root"),
        card_dict=card,
        auth_user_id=uid,
        source_platform="wb",
        collect_entry_type=ct,
        collect_entry_value=cv,
    )
    if not ok_save:
        self._send_json({"ok": False, "error": "写入数据库失败", "nm_id": nmid}, 500)
        return
    self._send_json(
        {
            "ok": True,
            "message": f"已采集入库 nm_id={nmid}",
            "nm_id": nmid,
            "title": (pd.get("name") or "")[:300],
        }
    )


def handle_chajian_ping(handler) -> None:
    self = handler
    self._send_json({"ok": True, "chajian": True})


def handle_chajian_wb_token_get(handler, parsed: urllib.parse.ParseResult) -> None:
    """
    GET /api/chajian/wb-token?seller_sid=
    扩展已用会话登录后，按店铺拉取库中保存的 WB Personal API Token（与全局设置绑定同源）。
    仅返回当前账号已绑定且拥有的 seller_sid；勿在网页端公开调用日志中打印完整 Token。
    """
    self = handler
    if not self._ensure_login():
        return
    try:
        import wb_auth_db
    except ImportError as e:
        self._send_json({"ok": False, "error": str(e)}, 500)
        return

    qs = urllib.parse.parse_qs(parsed.query or "")
    seller_sid = (qs.get("seller_sid") or [""])[0].strip()
    if not seller_sid:
        self._send_json({"ok": False, "error": "缺少 seller_sid"}, 400)
        return

    u = self._get_auth_user()
    uid = int(u["id"])
    if not wb_auth_db.user_has_shop_sid(uid, seller_sid):
        self._send_json({"ok": False, "error": "该店铺未绑定到当前账号"}, 403)
        return

    token = (wb_auth_db.get_wb_api_token_for_shop(uid, seller_sid) or "").strip()
    if not token:
        self._send_json(
            {"ok": False, "error": "该店铺未配置 WB API Token，请在采集台「全局设置」绑定"},
            400,
        )
        return

    self._send_json({"ok": True, "seller_sid": seller_sid, "wb_api_token": token})
