# -*- coding: utf-8 -*-
from __future__ import annotations

import cgi
import json
import os
import shutil
import urllib.parse
from http import HTTPStatus


def handle_collected_product_get(handler, parsed: urllib.parse.ParseResult) -> None:
    self = handler
    import wbweb.api_server as api

    _parse_v4_root_from_raw = api._parse_v4_root_from_raw
    _v4_first_product = api._v4_first_product
    _coerce_int_or_none = api._coerce_int_or_none
    _load_subject_id_zh_map = api._load_subject_id_zh_map
    _load_entity_ru_to_zh_map = api._load_entity_ru_to_zh_map
    _lookup_ru_entity_zh = api._lookup_ru_entity_zh
    _build_category_display = api._build_category_display

    if not self._ensure_login():
        return
    try:
        import wb_db
    except ImportError as e:
        self._send_json({"ok": False, "error": str(e)}, 500)
        return
    qs = urllib.parse.parse_qs(parsed.query or "")
    try:
        nmid = int((qs.get("nm_id") or ["0"])[0] or 0)
    except ValueError:
        nmid = 0
    if nmid <= 0:
        self._send_json({"ok": False, "error": "缺少 nm_id"}, 400)
        return
    batch_edit_raw = (qs.get("batch_edit") or ["0"])[0]
    batch_edit = str(batch_edit_raw).strip().lower() in ("1", "true", "yes")
    u = self._get_auth_user()
    print(
        f"[wbweb][collected-get] user_id={u.get('id')} nm_id={nmid} batch_edit={batch_edit}",
        flush=True,
    )
    row = wb_db.get_collected_product(nmid, auth_user_id=int(u["id"]))
    if not row:
        print(f"[wbweb][collected-get] not found nm_id={nmid}", flush=True)
        self._send_json({"ok": False, "error": "商品不存在"}, 404)
        return
    sizes_j = row.get("sizes_json")
    if not isinstance(sizes_j, list):
        sizes_j = []
    try:
        sample = []
        for i, s in enumerate((sizes_j or [])[:3]):
            if not isinstance(s, dict):
                continue
            pr = s.get("price") if isinstance(s.get("price"), dict) else {}
            sample.append(
                {
                    "idx": i,
                    "publish_price_cny": s.get("publish_price_cny"),
                    "price_product": pr.get("product"),
                    "price_basic": pr.get("basic"),
                }
            )
        print(
            f"[wbweb][collected-get] nm_id={nmid} sizes={len(sizes_j or [])} sample={sample}",
            flush=True,
        )
    except Exception:
        pass
    if batch_edit:
        try:
            from config import get_cny_rub_rate
        except ImportError:
            from wb.config import get_cny_rub_rate
    
        cny_rub_rate = get_cny_rub_rate()
        self._send_json(
            {
                "ok": True,
                "item": {
                    "nm_id": nmid,
                    "sizes_json": sizes_j,
                    "cny_rub_rate": cny_rub_rate,
                },
            }
        )
        return
    imgs_j = row.get("images_json")
    if not isinstance(imgs_j, list):
        imgs_j = []
    cat_j = row.get("catalog_attrs_json")
    
    cj_card = row.get("card_json")
    if isinstance(cj_card, str) and cj_card.strip():
        try:
            cj_card = json.loads(cj_card)
        except json.JSONDecodeError:
            cj_card = None
    if not isinstance(cj_card, dict):
        cj_card = None
    
    v4_root = _parse_v4_root_from_raw(row.get("raw_json"))
    p0 = _v4_first_product(v4_root)
    subject_id = _coerce_int_or_none(row.get("subject_id"))
    subject_parent_id = _coerce_int_or_none(row.get("subject_parent_id"))
    entity = (row.get("entity") or "").strip()
    if p0:
        if subject_id is None:
            subject_id = _coerce_int_or_none(p0.get("subjectId"))
        if subject_parent_id is None:
            subject_parent_id = _coerce_int_or_none(p0.get("subjectParentId"))
        if not entity:
            entity = (p0.get("entity") or "").strip()[:200]
    
    zh_map = _load_subject_id_zh_map()
    ru_zh_map = _load_entity_ru_to_zh_map()
    name_zh = zh_map.get(str(subject_id)) if subject_id is not None else None
    if not name_zh:
        name_zh = _lookup_ru_entity_zh(entity, ru_zh_map)
    
    # 不在本接口内请求 WB Content API（resolve_subject_api_name / object/all）：
    # 外网延迟或多次往返可达数十秒，易导致客户端超时断开（如 WinError 10053），
    # 页面表现为「商品信息加载不出来」。官方俄语类目名可在编辑页级联下拉中查看。
    name_api = None
    
    category_display = _build_category_display(
        subject_id, entity, name_zh, name_api
    )
    
    card_sell = row.get("card_selling_json")
    card_sizes = row.get("card_sizes_table_json")
    # 以下 *_display_names 仅给编辑页 UI 用，不参与发布/对齐逻辑。
    charc_display_names: dict = {}
    size_attr_display_names: dict = {}
    catalog_option_display_names: dict = {}
    try:
        import wb_charc_translate
    
        charc_display_names = wb_charc_translate.resolve_charc_display_names(
            row.get("charcs_schema_json")
        )
        size_attr_display_names = wb_charc_translate.resolve_size_attr_display_names(
            sizes_j
        )
        merged_cat_for_zh = wb_charc_translate.merge_catalog_attrs_with_card_json(
            cat_j, cj_card
        )
        catalog_option_display_names = (
            wb_charc_translate.resolve_catalog_option_display_names(merged_cat_for_zh)
        )
    except Exception as e:
        print(f"[api] charc/size/catalog 展示名翻译失败（可忽略）: {e}", flush=True)
    
    cj = cj_card
    cm = row.get("card_media_json")
    if isinstance(cm, str) and cm.strip():
        try:
            cm = json.loads(cm)
        except json.JSONDecodeError:
            cm = None
    video_card_urls: list[str] = []
    video_has_flag = False
    try:
        import wb_video_urls
    
        video_card_urls = wb_video_urls.extract_video_urls_from_card(
            cj if isinstance(cj, dict) else None,
            media_json=cm if isinstance(cm, dict) else None,
        )
    except Exception as e:
        print(f"[api] 提取视频 URL 失败（可忽略）: {e}", flush=True)
    if isinstance(cj, dict):
        med = cj.get("media")
        if isinstance(med, dict) and med.get("has_video"):
            video_has_flag = True
    
    pv = row.get("product_video_json")
    if pv is not None and not isinstance(pv, (dict, list)):
        pv = None
    
    try:
        from config import get_cny_rub_rate
    except ImportError:
        from wb.config import get_cny_rub_rate
    
    cny_rub_rate = get_cny_rub_rate()
    
    ps_raw = row.get("pending_stock_amount")
    try:
        ps_out = int(ps_raw) if ps_raw is not None else None
    except (TypeError, ValueError):
        ps_out = None
    if ps_out is not None and ps_out < 1:
        ps_out = None
    
    item = {
        "nm_id": nmid,
        "title": (row.get("title") or "")[:500],
        "description": row.get("description") or "",
        "main_image": (row.get("main_image") or "")[:600],
        "images_json": imgs_j,
        "sizes_json": sizes_j,
        "subject_id": subject_id,
        "subject_parent_id": subject_parent_id,
        "entity": entity,
        "brand": row.get("brand") or "",
        "brand_id": row.get("brand_id"),
        "volume": row.get("volume"),
        "weight": row.get("weight"),
        "dim_length": row.get("dim_length"),
        "dim_width": row.get("dim_width"),
        "dim_height": row.get("dim_height"),
        "publish_seller_nm_id": row.get("publish_seller_nm_id"),
        "price_basic": row.get("price_basic"),
        "price_product": row.get("price_product"),
        "catalog_attrs_json": cat_j if cat_j is not None else None,
        "claim_status": int(row.get("claim_status") or 0),
        "claimed_seller_sid": row.get("claimed_seller_sid"),
        "claimed_warehouse_id": row.get("claimed_warehouse_id"),
        "claimed_warehouse_name": row.get("claimed_warehouse_name") or "",
        "pending_stock_amount": ps_out,
        "category_display": category_display,
        "category_name_zh": name_zh or "",
        "category_name_api": name_api or "",
        "vendor_code": row.get("vendor_code") or "",
        "imt_id": row.get("imt_id"),
        "product_slug": row.get("product_slug") or "",
        "card_subj_name": row.get("card_subj_name") or "",
        "card_subj_root_name": row.get("card_subj_root_name") or "",
        "card_selling_json": card_sell if isinstance(card_sell, dict) else card_sell,
        "card_sizes_table_json": card_sizes if isinstance(card_sizes, dict) else card_sizes,
        "card_media_json": row.get("card_media_json"),
        "charcs_schema_json": row.get("charcs_schema_json"),
        "charc_display_names": charc_display_names,
        "size_attr_display_names": size_attr_display_names,
        "catalog_option_display_names": catalog_option_display_names,
        "collect_shop_trade_mark": row.get("collect_shop_trade_mark") or "",
        "collect_seller_country_hint": row.get("collect_seller_country_hint") or "",
        "collect_seller_juridical_address": row.get("collect_seller_juridical_address") or "",
        "collect_seller_fact_address": row.get("collect_seller_fact_address") or "",
        # basket card.json 全量快照（与采集入库同源，longtext 约 6MB 上限；无则 null）
        "card_json": row.get("card_json"),
        "video_card_urls": video_card_urls,
        "video_has_video_flag": video_has_flag,
        "product_video_json": pv if isinstance(pv, dict) else None,
        "cny_rub_rate": cny_rub_rate,
    }
    self._send_json({"ok": True, "item": item})

def handle_collected_product_save(handler) -> None:
    self = handler
    from collected_save_fields import collect_product_delta_fields_from_request

    if not self._ensure_login():
        return
    try:
        import wb_auth_db
        import wb_db
    except ImportError as e:
        self._send_json({"ok": False, "error": str(e)}, 500)
        return
    p = self._read_json_body()
    try:
        in_sizes = p.get("sizes_json") if isinstance(p, dict) else None
        in_cnt = len(in_sizes) if isinstance(in_sizes, list) else 0
        sample = []
        if isinstance(in_sizes, list):
            for i, s in enumerate(in_sizes[:3]):
                if not isinstance(s, dict):
                    continue
                pr = s.get("price") if isinstance(s.get("price"), dict) else {}
                sample.append(
                    {
                        "idx": i,
                        "publish_price_cny": s.get("publish_price_cny"),
                        "price_product": pr.get("product"),
                        "price_basic": pr.get("basic"),
                    }
                )
        print(
            f"[wbweb][collected-save] recv nm_id={p.get('nm_id') if isinstance(p, dict) else None} "
            f"sizes={in_cnt} sample={sample}",
            flush=True,
        )
    except Exception:
        pass
    try:
        nmid = int(p.get("nm_id") or 0)
    except (TypeError, ValueError):
        nmid = 0
    if nmid <= 0:
        self._send_json({"ok": False, "error": "缺少 nm_id"}, 400)
        return
    u = self._get_auth_user()
    if not u:
        self._send_json({"ok": False, "error": "请先登录"}, 401)
        return
    
    fields, cerr = collect_product_delta_fields_from_request(p)
    try:
        print(
            f"[wbweb][collected-save] nmid={nmid} field_keys={sorted(list(fields.keys())) if isinstance(fields, dict) else []}",
            flush=True,
        )
    except Exception:
        pass
    if cerr:
        print(f"[wbweb][collected-save] reject nmid={nmid} err={cerr}", flush=True)
        self._send_json({"ok": False, "error": cerr}, 400)
        return
    
    touch_vendor_code = (
        "pending_stock_amount" in p
        or "claimed_warehouse_id" in p
        or "claimed_warehouse_name" in p
        or "price_basic" in p
        or "price_product" in p
    )
    
    row_save_ctx = None
    if "sizes_json" in fields or touch_vendor_code:
        row_save_ctx = wb_db.get_collected_product(nmid, auth_user_id=int(u["id"]))
        if not row_save_ctx:
            self._send_json({"ok": False, "error": "记录不存在"}, 400)
            return
    
    if "sizes_json" in fields:
        try:
            import wb_sizes_json_publish_save as wsp_save
        except ImportError:
            from wb import wb_sizes_json_publish_save as wsp_save
        try:
            from config import get_cny_rub_rate
        except ImportError:
            from wb.config import get_cny_rub_rate
        rate_sv = float(get_cny_rub_rate())
        if rate_sv <= 0:
            rate_sv = 11.5
        new_sz, sz_err = wsp_save.normalize_sizes_json_for_collected_save(
            fields["sizes_json"], row_save_ctx.get("sizes_json"), rate_sv
        )
        if sz_err:
            self._send_json({"ok": False, "error": sz_err}, 400)
            return
        fields["sizes_json"] = new_sz
    
    if touch_vendor_code:
        row0 = row_save_ctx
        uid = int(u["id"])
        csid = str(row0.get("claimed_seller_sid") or "").strip()
        body_sid = str(p.get("seller_sid") or "").strip()
        if not csid and body_sid:
            csid = body_sid
        if not csid:
            self._send_json(
                {
                    "ok": False,
                    "error": (
                        "保存价格、计划上架库存或卖家仓库时需生成卖家编码，但未找到店铺："
                        "请在请求 JSON 中传入 seller_sid（须为当前账号在全局设置已绑定的店铺），"
                        "或确保该商品在用户数据中已有关联店铺"
                    ),
                },
                400,
            )
            return
        shop_db_id = wb_auth_db.get_shop_db_id_for_user_sid(uid, csid)
        if not shop_db_id:
            self._send_json(
                {
                    "ok": False,
                    "error": "无法解析店铺数据库 id，请确认该 seller_sid 已在全局设置绑定",
                },
                400,
            )
            return
        existing_vc = str(row0.get("vendor_code") or "").strip()
        if existing_vc and not wb_db.is_platform_vendor_code(existing_vc, nmid):
            pass
        else:
            fields["vendor_code"] = wb_db.vendor_code_for_collect_product_row(
                shop_db_id, row0, nmid
            )
    
    if not fields:
        self._send_json({"ok": False, "error": "无可更新字段"}, 400)
        return
    
    ok, msg = wb_db.update_collected_product_local(
        nmid, fields, auth_user_id=int(u["id"])
    )
    if not ok:
        print(f"[wbweb][collected-save] fail nmid={nmid} msg={msg}", flush=True)
        self._send_json({"ok": False, "error": msg}, 400)
        return
    print(f"[wbweb][collected-save] ok nmid={nmid} msg={msg}", flush=True)
    self._send_json({"ok": True, "message": msg or "已保存"})

def handle_product_video_upload(handler) -> None:
    self = handler
    import wbweb.api_server as api

    WEB_ROOT = api.WEB_ROOT
    _MAX_PRODUCT_VIDEO_BYTES = api._MAX_PRODUCT_VIDEO_BYTES
    _ALLOWED_PRODUCT_VIDEO_EXT = api._ALLOWED_PRODUCT_VIDEO_EXT
    _MAX_PRODUCT_IMAGE_BYTES = api._MAX_PRODUCT_IMAGE_BYTES
    _ALLOWED_PRODUCT_IMAGE_EXT = api._ALLOWED_PRODUCT_IMAGE_EXT

    if not self._ensure_login():
        return
    if "multipart/form-data" not in (self.headers.get("Content-Type") or ""):
        self._send_json({"ok": False, "error": "需要 multipart/form-data"}, 400)
        return
    try:
        clen = int(self.headers.get("Content-Length", "0"))
    except ValueError:
        clen = 0
    if clen <= 0:
        self._send_json({"ok": False, "error": "空请求体"}, 400)
        return
    if clen > _MAX_PRODUCT_VIDEO_BYTES:
        self._send_json(
            {"ok": False, "error": f"视频过大（上限 {_MAX_PRODUCT_VIDEO_BYTES // (1024 * 1024)}MB）"},
            400,
        )
        return
    fs = cgi.FieldStorage(
        fp=self.rfile,
        headers=self.headers,
        environ={
            "REQUEST_METHOD": "POST",
            "CONTENT_TYPE": self.headers.get("Content-Type") or "",
            "CONTENT_LENGTH": str(clen),
        },
        keep_blank_values=True,
    )
    nm_raw = fs.getfirst("nm_id")
    try:
        nmid = int(nm_raw)
    except (TypeError, ValueError):
        self._send_json({"ok": False, "error": "nm_id 无效"}, 400)
        return
    if nmid <= 0:
        self._send_json({"ok": False, "error": "nm_id 无效"}, 400)
        return
    field = fs["file"] if "file" in fs else None
    if isinstance(field, list):
        field = field[0] if field else None
    if field is None:
        self._send_json({"ok": False, "error": "缺少 file 字段"}, 400)
        return
    fn = str(getattr(field, "filename", "") or "").strip()
    if not fn:
        self._send_json({"ok": False, "error": "未选择文件"}, 400)
        return
    ext = os.path.splitext(fn)[1].lower()
    if ext not in _ALLOWED_PRODUCT_VIDEO_EXT:
        self._send_json(
            {"ok": False, "error": f"仅支持扩展名: {sorted(_ALLOWED_PRODUCT_VIDEO_EXT)}"},
            400,
        )
        return
    import uuid
    
    safe_name = f"{nmid}_{uuid.uuid4().hex}{ext}"
    rel_dir = os.path.join("uploads", "product_videos", str(nmid))
    dir_path = os.path.join(WEB_ROOT, rel_dir)
    os.makedirs(dir_path, mode=0o755, exist_ok=True)
    dest = os.path.join(dir_path, safe_name)
    try:
        if hasattr(field, "file") and field.file is not None:
            with open(dest, "wb") as out_f:
                shutil.copyfileobj(field.file, out_f, length=1024 * 1024)
        else:
            raw = field.value
            if isinstance(raw, str):
                raw = raw.encode("utf-8", errors="replace")
            if not isinstance(raw, (bytes, bytearray)):
                self._send_json({"ok": False, "error": "无法读取上传内容"}, 400)
                return
            if len(raw) > _MAX_PRODUCT_VIDEO_BYTES:
                self._send_json({"ok": False, "error": "文件过大"}, 400)
                return
            with open(dest, "wb") as out_f:
                out_f.write(bytes(raw))
    except OSError as e:
        self._send_json({"ok": False, "error": str(e)}, 500)
        return
    mime = (getattr(field, "type", None) or "").strip() or (
        "video/mp4" if ext == ".mp4" else "video/webm" if ext == ".webm" else "video/quicktime"
    )
    self._send_json({"ok": True, "filename": safe_name, "mime": mime})

def handle_product_image_upload(handler) -> None:
    self = handler
    import wbweb.api_server as api

    WEB_ROOT = api.WEB_ROOT
    _MAX_PRODUCT_VIDEO_BYTES = api._MAX_PRODUCT_VIDEO_BYTES
    _ALLOWED_PRODUCT_VIDEO_EXT = api._ALLOWED_PRODUCT_VIDEO_EXT
    _MAX_PRODUCT_IMAGE_BYTES = api._MAX_PRODUCT_IMAGE_BYTES
    _ALLOWED_PRODUCT_IMAGE_EXT = api._ALLOWED_PRODUCT_IMAGE_EXT

    if not self._ensure_login():
        return
    if "multipart/form-data" not in (self.headers.get("Content-Type") or ""):
        self._send_json({"ok": False, "error": "需要 multipart/form-data"}, 400)
        return
    try:
        clen = int(self.headers.get("Content-Length", "0"))
    except ValueError:
        clen = 0
    if clen <= 0:
        self._send_json({"ok": False, "error": "空请求体"}, 400)
        return
    if clen > _MAX_PRODUCT_IMAGE_BYTES:
        self._send_json(
            {"ok": False, "error": f"图片过大（上限 {_MAX_PRODUCT_IMAGE_BYTES // (1024 * 1024)}MB）"},
            400,
        )
        return
    fs = cgi.FieldStorage(
        fp=self.rfile,
        headers=self.headers,
        environ={
            "REQUEST_METHOD": "POST",
            "CONTENT_TYPE": self.headers.get("Content-Type") or "",
            "CONTENT_LENGTH": str(clen),
        },
        keep_blank_values=True,
    )
    nm_raw = fs.getfirst("nm_id")
    try:
        nmid = int(nm_raw)
    except (TypeError, ValueError):
        self._send_json({"ok": False, "error": "nm_id 无效"}, 400)
        return
    if nmid <= 0:
        self._send_json({"ok": False, "error": "nm_id 无效"}, 400)
        return
    field = fs["file"] if "file" in fs else None
    if isinstance(field, list):
        field = field[0] if field else None
    if field is None:
        self._send_json({"ok": False, "error": "缺少 file 字段"}, 400)
        return
    fn = str(getattr(field, "filename", "") or "").strip()
    if not fn:
        self._send_json({"ok": False, "error": "未选择文件"}, 400)
        return
    ext = os.path.splitext(fn)[1].lower()
    if ext == ".jpe":
        ext = ".jpeg"
    if ext not in _ALLOWED_PRODUCT_IMAGE_EXT:
        self._send_json(
            {"ok": False, "error": f"仅支持扩展名: {sorted(_ALLOWED_PRODUCT_IMAGE_EXT)}"},
            400,
        )
        return
    import uuid
    
    safe_name = f"{nmid}_{uuid.uuid4().hex}{ext}"
    rel_dir = os.path.join("uploads", "product_images", str(nmid))
    dir_path = os.path.join(WEB_ROOT, rel_dir)
    os.makedirs(dir_path, mode=0o755, exist_ok=True)
    dest = os.path.join(dir_path, safe_name)
    try:
        if hasattr(field, "file") and field.file is not None:
            with open(dest, "wb") as out_f:
                shutil.copyfileobj(field.file, out_f, length=1024 * 1024)
        else:
            raw = field.value
            if isinstance(raw, str):
                raw = raw.encode("utf-8", errors="replace")
            if not isinstance(raw, (bytes, bytearray)):
                self._send_json({"ok": False, "error": "无法读取上传内容"}, 400)
                return
            if len(raw) > _MAX_PRODUCT_IMAGE_BYTES:
                self._send_json({"ok": False, "error": "文件过大"}, 400)
                return
            with open(dest, "wb") as out_f:
                out_f.write(bytes(raw))
    except OSError as e:
        self._send_json({"ok": False, "error": str(e)}, 500)
        return
    if os.path.getsize(dest) > _MAX_PRODUCT_IMAGE_BYTES:
        try:
            os.remove(dest)
        except OSError:
            pass
        self._send_json({"ok": False, "error": "文件过大"}, 400)
        return
    mime = (getattr(field, "type", None) or "").strip() or {
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".png": "image/png",
        ".webp": "image/webp",
    }.get(ext, "application/octet-stream")
    api_url = (
        "/api/product-image-file?nm_id="
        + urllib.parse.quote(str(nmid), safe="")
        + "&file="
        + urllib.parse.quote(safe_name, safe="")
    )
    self._send_json({"ok": True, "filename": safe_name, "mime": mime, "url": api_url})

def handle_product_image_file(handler, parsed: urllib.parse.ParseResult) -> None:
    self = handler
    import wbweb.api_server as api

    WEB_ROOT = api.WEB_ROOT
    _MAX_PRODUCT_VIDEO_BYTES = api._MAX_PRODUCT_VIDEO_BYTES
    _ALLOWED_PRODUCT_VIDEO_EXT = api._ALLOWED_PRODUCT_VIDEO_EXT
    _MAX_PRODUCT_IMAGE_BYTES = api._MAX_PRODUCT_IMAGE_BYTES
    _ALLOWED_PRODUCT_IMAGE_EXT = api._ALLOWED_PRODUCT_IMAGE_EXT

    if not self._ensure_login():
        return
    qs = urllib.parse.parse_qs(parsed.query or "")
    try:
        nmid = int((qs.get("nm_id") or ["0"])[0] or 0)
    except ValueError:
        nmid = 0
    fn = (qs.get("file") or [""])[0] or ""
    fn = os.path.basename(str(fn))
    if nmid <= 0 or not fn:
        self.send_error(HTTPStatus.BAD_REQUEST)
        return
    base = os.path.realpath(os.path.join(WEB_ROOT, "uploads", "product_images", str(nmid)))
    full = os.path.realpath(os.path.join(base, fn))
    if not full.startswith(base + os.sep):
        self.send_error(HTTPStatus.FORBIDDEN)
        return
    if not os.path.isfile(full):
        self.send_error(HTTPStatus.NOT_FOUND)
        return
    ext = os.path.splitext(full)[1].lower()
    ctype = {
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".png": "image/png",
        ".webp": "image/webp",
    }.get(ext, "application/octet-stream")
    try:
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "private, max-age=3600")
        length = os.path.getsize(full)
        self.send_header("Content-Length", str(length))
        self.end_headers()
        with open(full, "rb") as f:
            shutil.copyfileobj(f, self.wfile, length=1024 * 1024)
    except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError, OSError):
        pass

def handle_product_video_file(handler, parsed: urllib.parse.ParseResult) -> None:
    self = handler
    import wbweb.api_server as api

    WEB_ROOT = api.WEB_ROOT
    _MAX_PRODUCT_VIDEO_BYTES = api._MAX_PRODUCT_VIDEO_BYTES
    _ALLOWED_PRODUCT_VIDEO_EXT = api._ALLOWED_PRODUCT_VIDEO_EXT
    _MAX_PRODUCT_IMAGE_BYTES = api._MAX_PRODUCT_IMAGE_BYTES
    _ALLOWED_PRODUCT_IMAGE_EXT = api._ALLOWED_PRODUCT_IMAGE_EXT

    if not self._ensure_login():
        return
    qs = urllib.parse.parse_qs(parsed.query or "")
    try:
        nmid = int((qs.get("nm_id") or ["0"])[0] or 0)
    except ValueError:
        nmid = 0
    fn = (qs.get("file") or [""])[0] or ""
    fn = os.path.basename(str(fn))
    if nmid <= 0 or not fn:
        self.send_error(HTTPStatus.BAD_REQUEST)
        return
    base = os.path.realpath(os.path.join(WEB_ROOT, "uploads", "product_videos", str(nmid)))
    full = os.path.realpath(os.path.join(base, fn))
    if not full.startswith(base + os.sep):
        self.send_error(HTTPStatus.FORBIDDEN)
        return
    if not os.path.isfile(full):
        self.send_error(HTTPStatus.NOT_FOUND)
        return
    ext = os.path.splitext(full)[1].lower()
    ctype = {
        ".mp4": "video/mp4",
        ".webm": "video/webm",
        ".mov": "video/quicktime",
    }.get(ext, "application/octet-stream")
    try:
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", ctype)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Cache-Control", "private, max-age=3600")
        length = os.path.getsize(full)
        self.send_header("Content-Length", str(length))
        self.end_headers()
        with open(full, "rb") as f:
            shutil.copyfileobj(f, self.wfile, length=1024 * 1024)
    except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError, OSError):
        pass

