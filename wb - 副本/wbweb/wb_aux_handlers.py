# -*- coding: utf-8 -*-
"""杂项 HTTP 处理器：发布进度日志、本地类目树、采集列表分页、分析漏斗与回收站。"""
from __future__ import annotations

import os
import urllib.parse


def _wb_web_verbose_collected() -> bool:
    """与 api_server 一致：WB_WEB_VERBOSE=1 时打印 [wbweb][collected-products] 逐请求日志。"""
    return (os.environ.get("WB_WEB_VERBOSE") or "").strip().lower() in ("1", "true", "yes", "on")


def handle_wb_subject_catalog_local_branches(
    handler, parsed: urllib.parse.ParseResult
) -> None:
    """
    GET /api/wb/subject-catalog/local-branches?parent_id=
    无 parent_id：返回「父级文件夹」（parent_id 不在 nodes 中的那些），先选父再选子。
    有 parent_id：返回该父下的直接子节点（可发布 subject）。
    """
    self = handler
    import wbweb.api_server as api

    if not self._ensure_login():
        return
    qs = urllib.parse.parse_qs(parsed.query or "")
    raw = (qs.get("parent_id") or [None])[0]
    nodes = api._load_wb_catalog_nodes_dict()
    if not nodes:
        self._send_json(
            {
                "ok": False,
                "source": "mysql",
                "error": "类目数据不可用：请确认 MySQL 表 wb_subject_nodes 已导入",
                "items": [],
            },
            503,
        )
        return
    zh_map = api._load_subject_id_zh_map()
    node_ids = set(nodes.keys())
    children_by_parent: dict[int, list[dict]] = {}
    for n in nodes.values():
        pid = n.get("parent_id")
        if pid is None:
            continue
        try:
            p = int(pid)
        except (TypeError, ValueError):
            continue
        children_by_parent.setdefault(p, []).append(n)

    def folder_label(pid: int, sample: dict) -> tuple[str, str]:
        nz = (sample.get("parent_name_zh") or "").strip()
        nr = (sample.get("parent_name_ru") or "").strip()
        if not nz:
            nz = (zh_map.get(str(pid)) or "").strip()
        return (nz or nr or str(pid), nr)

    def child_item(ch: dict) -> dict:
        oid = int(ch["id"])
        nz = (ch.get("name_zh") or "").strip()
        nr = (ch.get("name_ru") or "").strip()
        if not nz:
            nz = (zh_map.get(str(oid)) or "").strip()
        name = nz or nr or str(oid)
        has_sub = oid in children_by_parent and len(children_by_parent[oid]) > 0
        return {
            "id": oid,
            "name": name,
            "name_ru": nr,
            "has_children": has_sub,
        }

    if raw is None or str(raw).strip() == "":
        tier0 = [p for p in children_by_parent if p not in node_ids]
        if not tier0:
            tier0 = sorted(children_by_parent.keys())
        items: list[dict] = []
        for p in sorted(tier0, key=lambda x: folder_label(x, children_by_parent[x][0])[0]):
            nm, nr = folder_label(p, children_by_parent[p][0])
            items.append(
                {
                    "id": p,
                    "name": nm,
                    "name_ru": nr,
                    "has_children": True,
                    "is_folder": True,
                }
            )
        self._send_json({"ok": True, "source": "mysql", "items": items})
        return

    try:
        pid = int(raw)
    except ValueError:
        self._send_json(
            {"ok": False, "source": "mysql", "error": "parent_id 无效", "items": []},
            400,
        )
        return
    chlist = children_by_parent.get(pid, [])
    items = [child_item(ch) for ch in chlist]
    items.sort(key=lambda x: x["name"])
    self._send_json({"ok": True, "source": "mysql", "items": items})


def handle_collected_products(handler, parsed: urllib.parse.ParseResult) -> None:
    self = handler
    import time

    if not self._ensure_login():
        return
    try:
        import wb_db
    except ImportError as e:
        self._server_error(f"无法加载依赖模块: {e}")
        return
    # DB 瞬时抖动（_ensure_login 通过后、数据查询时又断）兜底：返回 503 而非 500 堆栈
    try:
        return _handle_collected_products_body(self, parsed, time, wb_db)
    except Exception as e:
        if _is_db_outage_error(e):
            print(f"[wbweb][collected-products] DB 抖动转 503: {e}", flush=True)
            self._send_json({"ok": False, "error": "数据库暂时不可用，请稍后重试"}, 503)
            return
        raise


def _is_db_outage_error(e: BaseException) -> bool:
    """匹配 pymysql.OperationalError 等 DB 抖动错误（不管来源是 RuntimeError 还是原生异常）。"""
    try:
        import pymysql
        if isinstance(e, pymysql.err.OperationalError):
            return True
    except Exception:
        pass
    etype = type(e).__name__
    msg = (str(e) or "").lower()
    keywords = (
        "can't connect", "lost connection", "timed out",
        "operationalerror", "2003", "2013",
        "数据库连接", "数据库未配置", "数据库暂时不可用",
    )
    return etype == "OperationalError" or any(k in msg for k in keywords)


def _handle_collected_products_body(self, parsed: urllib.parse.ParseResult, time, wb_db) -> None:

    qs = urllib.parse.parse_qs(parsed.query or "")
    try:
        page = max(1, int(qs.get("page", ["1"])[0] or 1))
    except ValueError:
        page = 1
    try:
        page_size = int(qs.get("page_size", ["20"])[0] or 20)
    except ValueError:
        page_size = 20
    page_size = max(1, min(500, page_size))
    offset = (page - 1) * page_size

    qs_sid = (qs.get("seller_sid") or [""])[0] or ""
    seller_sid = qs_sid.strip()[:128] if qs_sid.strip() else None
    qs_ex_sid = (qs.get("exclude_published_seller_sid") or [""])[0] or ""
    exclude_published_seller_sid = qs_ex_sid.strip()[:128] if qs_ex_sid.strip() else None
    view = (qs.get("view") or ["edited"])[0] or "edited"
    if view not in ("all", "draft", "edited", "unclaimed", "claimed", "published", "failed"):
        view = "edited"
    if view == "unclaimed":
        view = "edited"
    scope = (qs.get("scope") or ["user"])[0] or "user"
    scope = scope.strip().lower()
    if scope not in ("user", "all_accounts"):
        scope = "user"

    u = self._get_auth_user()
    if not u:
        # _ensure_login 刚通过却取不到用户 → DB 在这两次调用之间抖了；交给外层 503 兜底
        raise RuntimeError("can't connect: auth user lookup returned None after ensure_login")
    uid = int(u["id"])
    _t_req = time.perf_counter()

    def _log_cp(msg: str) -> None:
        if not _wb_web_verbose_collected():
            return
        ms = (time.perf_counter() - _t_req) * 1000.0
        print(
            f"[wbweb][collected-products] {msg} cumulative={ms:.1f}ms "
            f"uid={uid} view={view} page={page} ex_pub={'y' if exclude_published_seller_sid else 'n'}",
            flush=True,
        )

    omit_total = (qs.get("omit_total") or [""])[0].strip().lower() in ("1", "true", "yes", "on")
    hide_imp = (qs.get("hide_imported") or [""])[0].strip().lower() in ("1", "true", "yes", "on")
    omit_wh_disp = (qs.get("omit_wh_display") or [""])[0].strip().lower() in ("1", "true", "yes", "on")
    sm_pk_order = (qs.get("sm_pk_order") or [""])[0].strip().lower() in ("1", "true", "yes", "on")
    _raw_cs = str((qs.get("sm_created_sort") or [""])[0] or "").strip().lower()
    sm_created_sort = _raw_cs if _raw_cs in ("asc", "desc") else None
    subj_blocks = qs.get("subject_ids") or []
    subject_leaf_ids: list[int] = []
    seen_subj: set[int] = set()
    for block in subj_blocks:
        for part in str(block or "").split(","):
            part = part.strip()
            if not part:
                continue
            try:
                xi = int(part)
            except ValueError:
                continue
            if xi > 0 and xi not in seen_subj:
                seen_subj.add(xi)
                subject_leaf_ids.append(xi)
                if len(subject_leaf_ids) >= 800:
                    break
        if len(subject_leaf_ids) >= 800:
            break
    if scope == "user" and view == "all":
        view = "draft"
    if scope == "all_accounts" and view != "all":
        scope = "user"
    auth_uid = uid
    if scope == "all_accounts":
        auth_uid = None

    _log_cp("parsed")

    subj_kw = subject_leaf_ids if subject_leaf_ids else None
    wh_reg = str((qs.get("warehouse_region") or [""])[0] or "").strip()
    wh_kw = wh_reg if wh_reg and wh_reg != "全部" else None
    wh_name = str((qs.get("warehouse_name") or [""])[0] or "").strip()
    wh_name_kw = wh_name if wh_name else None
    wh_oid_kw = None
    raw_oid = str((qs.get("warehouse_office_id") or [""])[0] or "").strip()
    if raw_oid:
        try:
            ov = int(raw_oid)
            if ov > 0:
                wh_oid_kw = ov
        except ValueError:
            pass
    if scope != "all_accounts" or view != "all":
        wh_kw = None
        wh_name_kw = None
        wh_oid_kw = None
    if wh_oid_kw:
        wh_kw = None
        wh_name_kw = None
    elif wh_name_kw:
        wh_kw = None
    count_only = (qs.get("count_only") or [""])[0].strip().lower() in ("1", "true", "yes", "on")
    if count_only:
        if scope != "all_accounts" or view != "all":
            self._bad_request("count_only 仅用于选品市场（scope=all_accounts 且 view=all）")
            return
        total_co, _ = wb_db.query_collected_products_page(
            offset=0,
            limit=1,
            seller_sid=seller_sid,
            exclude_published_seller_sid=exclude_published_seller_sid,
            view=view,
            auth_user_id=auth_uid,
            viewer_user_id=uid,
            hide_imported=bool(hide_imp and scope == "all_accounts" and view == "all"),
            subject_leaf_ids=subj_kw,
            include_total=False,
            count_only=True,
            warehouse_region_filter=wh_kw,
            warehouse_name_filter=wh_name_kw,
            warehouse_office_id_filter=wh_oid_kw,
            omit_warehouse_region_display=bool(omit_wh_disp),
            selection_market_pk_order=bool(sm_pk_order) if sm_created_sort is None else False,
            selection_market_created_sort=sm_created_sort,
            raise_on_error=True,
        )
        self._json_ok(total=int(total_co or 0))
        _log_cp("count_only_return")
        return

    include_total = not omit_total
    fetch_limit = page_size

    total, items_raw = wb_db.query_collected_products_page(
        offset=offset,
        limit=fetch_limit,
        seller_sid=seller_sid,
        exclude_published_seller_sid=exclude_published_seller_sid,
        view=view,
        auth_user_id=auth_uid,
        viewer_user_id=uid,
        hide_imported=bool(hide_imp and scope == "all_accounts" and view == "all"),
        subject_leaf_ids=subj_kw,
        include_total=include_total,
        warehouse_region_filter=wh_kw,
        warehouse_name_filter=wh_name_kw,
        warehouse_office_id_filter=wh_oid_kw,
        omit_warehouse_region_display=bool(omit_wh_disp),
        selection_market_pk_order=bool(sm_pk_order) if sm_created_sort is None else False,
        selection_market_created_sort=sm_created_sort,
        raise_on_error=True,
    )
    _log_cp(f"query_page done total={total!s} raw_n={len(items_raw or [])} fetch_limit={fetch_limit}")
    items = items_raw
    payload: dict = {
        "ok": True,
        "page": page,
        "page_size": page_size,
        "items": items,
    }
    if total is not None:
        payload["total"] = total
    _log_cp(f"send_json items_n={len(payload.get('items') or [])}")
    self._send_json(payload)


def handle_collected_products_warehouse_catalog_names(
    handler, parsed: urllib.parse.ParseResult
) -> None:
    """GET /api/collected-products/warehouse-catalog-names — 选品市场筛选：wb_office_catalog 网点名称列表（须登录）。"""
    self = handler
    if not self._ensure_login():
        return
    try:
        import wb_db
    except ImportError as e:
        self._server_error(f"无法加载依赖模块: {e}")
        return
    items = wb_db.fetch_office_catalog_filter_items()
    self._send_json(
        {
            "ok": True,
            "items": items,
            "names": [str(x.get("name") or "") for x in items if x.get("name")],
        }
    )


def handle_publish_progress_log_get(
    handler, parsed: urllib.parse.ParseResult
) -> None:
    """GET /api/publish-progress-log?after=0 — 返回本轮发布内存日志（须登录）。"""
    self = handler

    if not self._ensure_login():
        return
    try:
        import publish_log_buffer as plb
    except ImportError as e:
        self._send_json({"ok": False, "error": str(e), "items": [], "max_seq": 0}, 500)
        return
    qs = urllib.parse.parse_qs(parsed.query or "")
    raw = (qs.get("after") or ["0"])[0]
    try:
        after = int(raw)
    except (TypeError, ValueError):
        after = 0
    items, mx = plb.fetch_after(after)
    self._send_json({"ok": True, "items": items, "max_seq": mx})


def handle_analytics_funnel_post(handler) -> None:
    """POST /api/analytics/funnel JSON { seller_sid, ...params } -> 复用 wb_api.get_sales_funnel_analytics。"""
    self = handler
    import wbweb.api_server as api

    if not self._ensure_login():
        return
    try:
        import wb_api
    except ImportError as e:
        self._send_json({"ok": False, "error": str(e)}, 500)
        return
    p = self._read_json_body()
    if not isinstance(p, dict):
        self._send_json({"ok": False, "error": "请求体须为 JSON 对象"}, 400)
        return
    code, err, token = self._resolve_user_shop_token_viewonly(p.get("seller_sid") or "")
    if code:
        self._send_json({"ok": False, "error": err}, code)
        return

    selected_start = (p.get("selected_start") or "").strip()
    selected_end = (p.get("selected_end") or "").strip()
    if not selected_start or not selected_end:
        self._send_json({"ok": False, "error": "selected_start / selected_end 必填"}, 400)
        return
    try:
        limit = int(p.get("limit") or 100)
    except (TypeError, ValueError):
        limit = 100
    try:
        offset = int(p.get("offset") or 0)
    except (TypeError, ValueError):
        offset = 0
    params = {
        "selected_start": selected_start,
        "selected_end": selected_end,
        "past_start": (p.get("past_start") or "").strip() or None,
        "past_end": (p.get("past_end") or "").strip() or None,
        "nm_ids": p.get("nm_ids") if isinstance(p.get("nm_ids"), list) else None,
        "brand_names": p.get("brand_names") if isinstance(p.get("brand_names"), list) else None,
        "subject_ids": p.get("subject_ids") if isinstance(p.get("subject_ids"), list) else None,
        "tag_ids": p.get("tag_ids") if isinstance(p.get("tag_ids"), list) else None,
        "skip_deleted_nm": bool(p.get("skip_deleted_nm")),
        "order_by_field": (p.get("order_by_field") or "").strip() or None,
        "order_by_mode": (p.get("order_by_mode") or "desc").strip() or "desc",
        "limit": limit,
        "offset": offset,
    }
    r = wb_api.get_sales_funnel_analytics(token, **params)
    if not r.get("success"):
        self._send_json({"ok": False, "error": r.get("error") or "查询失败", "data": {"products": []}}, 400)
        return
    data = r.get("data") if isinstance(r.get("data"), dict) else {"products": []}
    products = data.get("products")
    seller_sid_key = (p.get("seller_sid") or "").strip()
    if seller_sid_key and isinstance(products, list) and products:
        try:
            import wb_db

            nm_for_map: list = []
            for it in products:
                if not isinstance(it, dict):
                    continue
                tgt = it.get("product") if isinstance(it.get("product"), dict) else it
                if not isinstance(tgt, dict):
                    continue
                nm_raw = tgt.get("nmId")
                if nm_raw is None:
                    nm_raw = tgt.get("nmID")
                if nm_raw is not None:
                    nm_for_map.append(nm_raw)
            imap = wb_db.shop_product_imt_id_map_by_seller(seller_sid_key, nm_for_map)
            cmap = wb_db.shop_product_wb_created_at_map_by_seller(seller_sid_key, nm_for_map)
            mmap = wb_db.shop_product_main_image_map_by_seller(seller_sid_key, nm_for_map)
            if imap or cmap or mmap:
                for it in products:
                    if not isinstance(it, dict):
                        continue
                    if isinstance(it.get("product"), dict):
                        tgt = it["product"]
                    else:
                        tgt = it
                    if not isinstance(tgt, dict):
                        continue
                    nm_raw = tgt.get("nmId")
                    if nm_raw is None:
                        nm_raw = tgt.get("nmID")
                    try:
                        nmid = int(nm_raw) if nm_raw is not None else None
                    except (TypeError, ValueError):
                        nmid = None
                    if nmid is None:
                        continue
                    if imap:
                        has_imt = any(
                            tgt.get(k) is not None
                            for k in ("imtId", "imtID", "imt_id")
                        )
                        if not has_imt:
                            db_imt = imap.get(nmid)
                            if db_imt is not None:
                                tgt["imtId"] = int(db_imt)
                    if cmap and not (tgt.get("releaseDate") or "").strip():
                        db_c = cmap.get(nmid)
                        if db_c:
                            tgt["releaseDate"] = db_c
                    if mmap:
                        db_m = mmap.get(nmid)
                        if db_m:
                            tgt["main_image"] = db_m
            nodes = api._load_wb_catalog_nodes_dict()
            if nodes:
                for it in products:
                    if not isinstance(it, dict):
                        continue
                    tgt = it.get("product") if isinstance(it.get("product"), dict) else it
                    if not isinstance(tgt, dict):
                        continue
                    sid_raw = tgt.get("subjectId")
                    if sid_raw is None:
                        sid_raw = tgt.get("subjectID")
                    if sid_raw is None:
                        sid_raw = tgt.get("subject_id")
                    try:
                        sid = int(sid_raw) if sid_raw is not None else None
                    except (TypeError, ValueError):
                        sid = None
                    if sid is None:
                        continue
                    node = nodes.get(int(sid))
                    if not isinstance(node, dict):
                        continue
                    name_zh = (node.get("name_zh") or "").strip()
                    if not name_zh:
                        continue
                    tgt["subjectName"] = name_zh
                    tgt["subject_name_zh"] = name_zh
        except Exception:
            pass

    # 顺便把数据落到看板缓存：
    #   1. 登记店铺为活跃（scheduler 会开始后台定时同步）
    #   2. 若是单日查询（start == end），直接 upsert 到 wb_dashboard_funnel_daily
    #      —— 用户花了 WB 配额就不浪费，给看板免费用
    try:
        if seller_sid_key and selected_start and selected_end:
            import wb_dashboard_db as _dashboard_ddb

            uid_any = 0
            try:
                u = self._get_auth_user()
                if u and "id" in u:
                    uid_any = int(u["id"])
            except Exception:
                pass
            if uid_any:
                _dashboard_ddb.register_active_shop(seller_sid_key, uid_any)
            if selected_start == selected_end and isinstance(products, list) and products:
                n_up = _dashboard_ddb.upsert_funnel_daily(seller_sid_key, selected_start, products)
                _dashboard_ddb.update_fetch_log_success(
                    seller_sid_key, "funnel_daily", selected_start
                )
                print(
                    f"[analytics funnel → dashboard] 顺带落库 sid={seller_sid_key} date={selected_start} upserted={n_up}",
                    flush=True,
                )
    except Exception as e:
        print(f"[analytics funnel → dashboard] 落库跳过: {e}", flush=True)

    self._send_json({"ok": True, "data": data})


def handle_analytics_trash_get(handler, parsed: urllib.parse.ParseResult) -> None:
    """GET /api/analytics/trash?seller_sid=&limit=50"""
    self = handler

    if not self._ensure_login():
        return
    try:
        import wb_api
    except ImportError as e:
        self._send_json({"ok": False, "error": str(e)}, 500)
        return
    qs = urllib.parse.parse_qs(parsed.query or "")
    sid = (qs.get("seller_sid") or [""])[0].strip()
    code, err, token = self._resolve_user_shop_token_viewonly(sid)
    if code:
        self._send_json({"ok": False, "error": err, "data": []}, code)
        return
    try:
        limit = int((qs.get("limit") or ["50"])[0] or 50)
    except ValueError:
        limit = 50
    limit = max(1, min(200, limit))
    r = wb_api.get_cards_trash(token, limit=limit)
    if not r.get("success"):
        self._send_json({"ok": False, "error": r.get("error") or "加载回收站失败", "data": []}, 400)
        return
    self._send_json({"ok": True, "data": r.get("data") if isinstance(r.get("data"), list) else []})


def handle_analytics_trash_delete_post(handler) -> None:
    """POST /api/analytics/trash-delete JSON { seller_sid, nm_ids }"""
    self = handler

    if not self._ensure_login():
        return
    try:
        import wb_api
    except ImportError as e:
        self._send_json({"ok": False, "error": str(e)}, 500)
        return
    p = self._read_json_body()
    if not isinstance(p, dict):
        self._send_json({"ok": False, "error": "请求体须为 JSON 对象"}, 400)
        return
    code, err, token = self._resolve_user_shop_token(p.get("seller_sid") or "")
    if code:
        self._send_json({"ok": False, "error": err}, code)
        return
    nm_raw = p.get("nm_ids")
    if not isinstance(nm_raw, list):
        nm_raw = []
    nm_ids: list[int] = []
    for x in nm_raw:
        try:
            n = int(x)
        except (TypeError, ValueError):
            continue
        if n > 0:
            nm_ids.append(n)
    nm_ids = list(dict.fromkeys(nm_ids))
    if not nm_ids:
        self._send_json({"ok": False, "error": "请选择 nm_ids"}, 400)
        return
    r = wb_api.delete_cards_trash(token, nm_ids)
    if not r.get("success"):
        self._send_json({"ok": False, "error": r.get("error") or "删除失败"}, 400)
        return
    self._send_json(
        {
            "ok": True,
            "deleted": int(r.get("deleted") or 0),
            "failed": int(r.get("failed") or 0),
            "errors": r.get("errors") if isinstance(r.get("errors"), list) else [],
        }
    )


# ============================================================
# 数据看板（dashboard.html）—— DB 优先读 + 任务队列触发拉取
# ============================================================

import datetime as _dash_dt


def _dash_parse_ymd(s: str) -> _dash_dt.date | None:
    if not s:
        return None
    try:
        return _dash_dt.datetime.strptime(str(s).strip(), "%Y-%m-%d").date()
    except Exception:
        return None


def _dash_get_auth_user_id(handler) -> int | None:
    try:
        u = handler._get_auth_user()
        if u and "id" in u:
            return int(u["id"])
    except Exception:
        pass
    return None


def _dash_import_ddb_and_sched():
    """统一在各 handler 入口导入，避免模块级循环 import。"""
    try:
        import wb_dashboard_db as ddb
        import wb_dashboard_scheduler as sched
        return ddb, sched, None
    except ImportError as e:
        return None, None, str(e)


def handle_dashboard_register_post(handler) -> None:
    """
    POST /api/dashboard/register  JSON { seller_sid }
    用户打开看板时调用：登记该店铺为"活跃"；若是新店触发 90 天回填。
    返回 { ok, backfill_pending }。
    """
    self = handler
    if not self._ensure_login():
        return
    ddb, sched, err = _dash_import_ddb_and_sched()
    if err:
        self._send_json({"ok": False, "error": f"dashboard 模块加载失败: {err}"}, 500)
        return
    p = self._read_json_body()
    if not isinstance(p, dict):
        self._send_json({"ok": False, "error": "请求体须为 JSON 对象"}, 400)
        return
    sid = (p.get("seller_sid") or "").strip()
    code, err, _token = self._resolve_user_shop_token_viewonly(sid)
    if code:
        self._send_json({"ok": False, "error": err}, code)
        return
    uid = _dash_get_auth_user_id(self) or 0
    ok = ddb.register_active_shop(sid, uid)
    if not ok:
        self._send_json({"ok": False, "error": "注册失败（MySQL 未配置？）"}, 500)
        return
    # 冷启动：backfill_pending=1 的店立即入队回填任务
    shops = ddb.list_active_shops()
    backfill_pending = False
    for s in shops:
        if s["seller_sid"] == sid and s.get("backfill_pending"):
            sched.enqueue_backfill_for_shop(sid)
            ddb.clear_backfill_pending(sid)
            backfill_pending = True
            break
    # 顺手把该用户其他所有店铺一并登记为活跃（不触发 backfill，仅让 scheduler 4 定点自动同步）
    # 超管：登记全部系统店铺；普通用户：仅登记本账号绑定的店铺
    other_new = 0
    try:
        real_user = self._get_session_real_user()
        is_admin = bool(
            isinstance(real_user, dict) and self._is_super_admin_user(real_user)
        )
        if is_admin:
            other_new = ddb.register_all_user_shops(0, include_all=True)
        elif uid:
            other_new = ddb.register_all_user_shops(uid)
    except Exception:
        other_new = 0
    self._send_json({
        "ok": True,
        "backfill_pending": backfill_pending,
        "other_shops_registered": int(other_new),
    })


def handle_dashboard_global_status_get(handler, parsed: urllib.parse.ParseResult) -> None:
    """GET /api/dashboard/global-status 全局统计：活跃店铺数、待执行任务数、不可用数。"""
    self = handler
    if not self._ensure_login():
        return
    ddb, _sched, err = _dash_import_ddb_and_sched()
    if err:
        self._send_json({"ok": False, "error": err}, 500)
        return
    stats = ddb.global_stats()
    self._send_json({"ok": True, "stats": stats})


def handle_dashboard_sync_status_get(handler, parsed: urllib.parse.ParseResult) -> None:
    """
    GET /api/dashboard/sync-status?seller_sid=
    返回每个 endpoint 的 last_success_at/last_error + 待执行任务数。
    """
    self = handler
    if not self._ensure_login():
        return
    ddb, _sched, err = _dash_import_ddb_and_sched()
    if err:
        self._send_json({"ok": False, "error": err}, 500)
        return
    qs = urllib.parse.parse_qs(parsed.query or "")
    sid = (qs.get("seller_sid") or [""])[0].strip()
    code, err, _token = self._resolve_user_shop_token_viewonly(sid)
    if code:
        self._send_json({"ok": False, "error": err}, code)
        return
    log = ddb.get_all_fetch_log(sid)
    pending = ddb.count_pending_tasks(sid)
    # 最新的 last_success_at 作为看板整体"更新于 X"
    latest = None
    for ep, info in log.items():
        t = info.get("last_success_at")
        if t and (latest is None or t > latest):
            latest = t
    self._send_json({
        "ok": True,
        "log": log,
        "pending_tasks": pending,
        "overall_last_success_at": latest,
    })


def handle_dashboard_refresh_post(handler) -> None:
    """
    POST /api/dashboard/refresh  JSON { seller_sid }
    用户手动刷新：
      - 距上次成功同步 < 60s：拒绝（数据已是最新）
      - 否则入 P1 优先级任务（orders/sales/stocks/funnel today）
    返回 { ok, enqueued, last_success_at }。
    """
    self = handler
    if not self._ensure_login():
        return
    ddb, sched, err = _dash_import_ddb_and_sched()
    if err:
        self._send_json({"ok": False, "error": err}, 500)
        return
    p = self._read_json_body()
    if not isinstance(p, dict):
        self._send_json({"ok": False, "error": "请求体须为 JSON 对象"}, 400)
        return
    sid = (p.get("seller_sid") or "").strip()
    code, err, _token = self._resolve_user_shop_token_viewonly(sid)
    if code:
        self._send_json({"ok": False, "error": err}, code)
        return
    # 60s 内有任意成功同步 → 拒绝
    log = ddb.get_all_fetch_log(sid)
    recent_ok = False
    latest = None
    for info in log.values():
        t = info.get("last_success_at")
        if t:
            if latest is None or t > latest:
                latest = t
    if latest:
        try:
            t_dt = _dash_dt.datetime.fromisoformat(latest)
            if (_dash_dt.datetime.now() - t_dt).total_seconds() < 60:
                recent_ok = True
        except Exception:
            pass
    if recent_ok:
        self._send_json({
            "ok": True, "enqueued": 0,
            "message": "数据已是最新（60s 内刚同步过）",
            "last_success_at": latest,
        })
        return
    n = sched.enqueue_manual_refresh(sid)
    self._send_json({
        "ok": True,
        "enqueued": int(n),
        "message": f"已排队 {n} 个任务，后台拉取中",
        "last_success_at": latest,
    })


def handle_dashboard_summary_get(handler, parsed: urllib.parse.ParseResult) -> None:
    """
    GET /api/dashboard/summary?seller_sid=&start=&end=[&past_start=&past_end=&top_limit=20]
    从 wb_dashboard_funnel_daily 聚合（SQL），不打 WB。
    """
    self = handler
    if not self._ensure_login():
        return
    ddb, _sched, err = _dash_import_ddb_and_sched()
    if err:
        self._send_json({"ok": False, "error": err}, 500)
        return
    qs = urllib.parse.parse_qs(parsed.query or "")
    sid = (qs.get("seller_sid") or [""])[0].strip()
    code, err, _token = self._resolve_user_shop_token_viewonly(sid)
    if code:
        self._send_json({"ok": False, "error": err}, code)
        return
    start = (qs.get("start") or [""])[0].strip()
    end = (qs.get("end") or [""])[0].strip()
    if not _dash_parse_ymd(start) or not _dash_parse_ymd(end):
        self._send_json({"ok": False, "error": "start/end 必须是 YYYY-MM-DD"}, 400)
        return
    try:
        top_limit = int((qs.get("top_limit") or ["20"])[0] or 20)
    except ValueError:
        top_limit = 20
    top_limit = max(5, min(50, top_limit))

    data = ddb.query_funnel_aggregated(sid, start, end, top_limit=top_limit)
    # 上期对比
    kpi_past = None
    past_start = (qs.get("past_start") or [""])[0].strip()
    past_end = (qs.get("past_end") or [""])[0].strip()
    if _dash_parse_ymd(past_start) and _dash_parse_ymd(past_end):
        past_data = ddb.query_funnel_aggregated(sid, past_start, past_end, top_limit=1)
        kpi_past = past_data.get("kpi") if past_data else None
    if data:
        data["kpi_past"] = kpi_past

    # 同步状态信息
    log = ddb.get_all_fetch_log(sid)
    latest = None
    for info in log.values():
        t = info.get("last_success_at")
        if t and (latest is None or t > latest):
            latest = t

    self._send_json({
        "ok": True,
        "data": data or {},
        "sync": {
            "last_success_at": latest,
            "per_endpoint": log,
            "pending_tasks": ddb.count_pending_tasks(sid),
        },
    })


def handle_dashboard_daily_rollup_get(handler, parsed: urllib.parse.ParseResult) -> None:
    """
    GET /api/dashboard/daily-rollup?seller_sid=&start=&end=
    返回日级汇总（orders/sales/funnel_daily 合流），前端一次拉完后本地按区间筛选。
    """
    self = handler
    if not self._ensure_login():
        return
    ddb, _sched, err = _dash_import_ddb_and_sched()
    if err:
        self._send_json({"ok": False, "error": err, "data": []}, 500)
        return
    qs = urllib.parse.parse_qs(parsed.query or "")
    sid = (qs.get("seller_sid") or [""])[0].strip()
    code, err, _token = self._resolve_user_shop_token_viewonly(sid)
    if code:
        self._send_json({"ok": False, "error": err, "data": []}, code)
        return
    start = (qs.get("start") or [""])[0].strip()
    end = (qs.get("end") or [""])[0].strip()
    if not _dash_parse_ymd(start) or not _dash_parse_ymd(end):
        self._send_json({"ok": False, "error": "start/end 必须是 YYYY-MM-DD", "data": []}, 400)
        return
    rows = ddb.query_funnel_daily_rollup(sid, start, end)
    self._send_json({"ok": True, "data": rows})


def handle_dashboard_orders_get(handler, parsed: urllib.parse.ParseResult) -> None:
    """GET /api/dashboard/orders?seller_sid=&start=&end=  从 DB 读订单（供每日趋势图）"""
    self = handler
    if not self._ensure_login():
        return
    ddb, _sched, err = _dash_import_ddb_and_sched()
    if err:
        self._send_json({"ok": False, "error": err, "data": []}, 500)
        return
    qs = urllib.parse.parse_qs(parsed.query or "")
    sid = (qs.get("seller_sid") or [""])[0].strip()
    code, err, _token = self._resolve_user_shop_token_viewonly(sid)
    if code:
        self._send_json({"ok": False, "error": err, "data": []}, code)
        return
    start = (qs.get("start") or [""])[0].strip()
    end = (qs.get("end") or [""])[0].strip()
    if not _dash_parse_ymd(start) or not _dash_parse_ymd(end):
        self._send_json({"ok": False, "error": "start/end 必须是 YYYY-MM-DD", "data": []}, 400)
        return
    rows = ddb.query_orders_in_range(sid, start, end)
    self._send_json({"ok": True, "data": rows})


def handle_dashboard_sales_get(handler, parsed: urllib.parse.ParseResult) -> None:
    """GET /api/dashboard/sales?seller_sid=&start=&end="""
    self = handler
    if not self._ensure_login():
        return
    ddb, _sched, err = _dash_import_ddb_and_sched()
    if err:
        self._send_json({"ok": False, "error": err, "data": []}, 500)
        return
    qs = urllib.parse.parse_qs(parsed.query or "")
    sid = (qs.get("seller_sid") or [""])[0].strip()
    code, err, _token = self._resolve_user_shop_token_viewonly(sid)
    if code:
        self._send_json({"ok": False, "error": err, "data": []}, code)
        return
    start = (qs.get("start") or [""])[0].strip()
    end = (qs.get("end") or [""])[0].strip()
    if not _dash_parse_ymd(start) or not _dash_parse_ymd(end):
        self._send_json({"ok": False, "error": "start/end 必须是 YYYY-MM-DD", "data": []}, 400)
        return
    rows = ddb.query_sales_in_range(sid, start, end)
    self._send_json({"ok": True, "data": rows})


def handle_dashboard_stocks_get(handler, parsed: urllib.parse.ParseResult) -> None:
    """GET /api/dashboard/stocks?seller_sid= 从 DB 读当前库存快照"""
    self = handler
    if not self._ensure_login():
        return
    ddb, _sched, err = _dash_import_ddb_and_sched()
    if err:
        self._send_json({"ok": False, "error": err, "data": []}, 500)
        return
    qs = urllib.parse.parse_qs(parsed.query or "")
    sid = (qs.get("seller_sid") or [""])[0].strip()
    code, err, _token = self._resolve_user_shop_token_viewonly(sid)
    if code:
        self._send_json({"ok": False, "error": err, "data": []}, code)
        return
    rows = ddb.query_stocks(sid)
    self._send_json({"ok": True, "data": rows})
