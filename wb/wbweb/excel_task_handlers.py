# -*- coding: utf-8 -*-
"""批量列队发布：无图建卡 → 统一列表比对卖家编码 → 批量价折(upload/task) → Marketplace 库存 → 官方 media/save 挂图。"""
from __future__ import annotations

import copy
import os
import time
import threading
from datetime import datetime
from typing import Any

_excel_publish_locks_guard = threading.Lock()
_excel_publish_locks_by_uid: dict[int, threading.Lock] = {}


def _excel_publish_lock_for_uid(user_id: int) -> threading.Lock:
    """同一用户 Excel 列队发布互斥：多标签页并发请求时串行执行，避免挤在一起打 WB。"""
    uid_i = int(user_id)
    with _excel_publish_locks_guard:
        lk = _excel_publish_locks_by_uid.get(uid_i)
        if lk is None:
            lk = threading.Lock()
            _excel_publish_locks_by_uid[uid_i] = lk
        return lk


def _excel_truthy_json(v: Any) -> bool:
    if v is True:
        return True
    if isinstance(v, (int, float)) and v != 0:
        return True
    s = str(v or "").strip().lower()
    return s in ("1", "true", "yes", "on")


def _excel_row_publish_seller_nm_id(row: dict[str, Any]) -> int:
    try:
        v = row.get("publish_seller_nm_id")
        if v is None or str(v).strip() == "":
            return 0
        return int(v)
    except (TypeError, ValueError):
        return 0


def _excel_task_build_publish_snapshot(
    nm_ids: list[int], details: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    by_nm_detail: dict[int, dict[str, Any]] = {}
    for d in details:
        if not isinstance(d, dict):
            continue
        try:
            nid = int(d.get("nm_id") or 0)
        except (TypeError, ValueError):
            continue
        if nid > 0:
            by_nm_detail[nid] = d
    snap: list[dict[str, Any]] = []
    for nmid in nm_ids:
        d = by_nm_detail.get(int(nmid))
        if not d:
            snap.append(
                {
                    "nm_id": int(nmid),
                    "seller_nm_id": None,
                    "vendor_code": "",
                    "row_ok": False,
                    "row_error": "无明细",
                }
            )
            continue
        snm_raw = d.get("seller_nm_id")
        try:
            snm_i = int(snm_raw) if snm_raw is not None and str(snm_raw).strip() != "" else 0
        except (TypeError, ValueError):
            snm_i = 0
        snap.append(
            {
                "nm_id": int(nmid),
                "seller_nm_id": snm_i if snm_i > 0 else None,
                "vendor_code": str(d.get("vendor_code") or ""),
                "row_ok": bool(d.get("row_ok")),
                "row_error": str(d.get("row_error") or "")[:400],
                "prices_discount_ok": d.get("prices_discount_ok"),
                "prices_discount_log": str(d.get("prices_discount_log") or "")[:400],
                "stock_ok": d.get("stock_ok"),
                "stock_log": str(d.get("stock_log") or "")[:400],
                "media_save_ok": d.get("media_save_ok"),
                "media_save_log": str(d.get("media_save_log") or "")[:400],
            }
        )
    return snap


def _excel_task_store_publish_snapshots_for_shop(
    hit: dict[str, Any], seller_sid: str, snap_final: list[dict[str, Any]]
) -> None:
    """落盘本任务的行级发布快照；publish_snapshot 保留最后一次（兼容旧前端）；按店铺分桶供切换店铺时各看各的结果。"""
    sid_k = str(seller_sid or "").strip()
    hit["publish_snapshot"] = snap_final
    if not sid_k:
        return
    by_shop = hit.get("publish_snapshots_by_seller_sid")
    if not isinstance(by_shop, dict):
        by_shop = {}
    by_shop[sid_k] = copy.deepcopy(snap_final)
    hit["publish_snapshots_by_seller_sid"] = by_shop


def _excel_persist_excel_task_vendor_codes(
    uid: int,
    task_id: str,
    nm_ids: list[int],
    details: list[dict[str, Any]],
    *,
    log_write: bool = False,
) -> None:
    """
    将本任务对应的卖家编码落库到采集表：优先用发布明细里的 vendor_code，
    否则用与发布入口一致的 task_id_序号。失败/中断后补发仍可与 WB 列表对齐。
    """
    import wb_db

    by_nm: dict[int, str] = {}
    for d in details:
        if not isinstance(d, dict):
            continue
        try:
            nid = int(d.get("nm_id") or 0)
        except (TypeError, ValueError):
            continue
        if nid <= 0:
            continue
        vc = str(d.get("vendor_code") or "").strip()
        if vc:
            by_nm[nid] = vc[:256]

    for i, nmid in enumerate(nm_ids):
        try:
            nid = int(nmid)
        except (TypeError, ValueError):
            continue
        if nid <= 0:
            continue
        vc = by_nm.get(nid) or f"{task_id}_{i + 1}"
        wb_db.update_collected_product_local(nid, {"vendor_code": vc}, auth_user_id=uid)

    if log_write:
        import wb_publish_service as _wps

        _wps._publish_log(
            f"批量列队发布 {task_id!r}：已按任务顺序回写卖家编码到采集表（共 {len(nm_ids)} 个 nm_id）。"
        )


def _excel_run_content_media_save_phase(
    token: str,
    task_id: str,
    details: list[dict[str, Any]],
    media_rows: list[dict[str, Any]],
    *,
    republish_media_only: bool = False,
) -> tuple[int, int, int]:
    """content/v3/media/save 批量挂图。republish_media_only 时按挂图成败回写每条 row_ok。"""
    import wb_publish_service as wps

    media_save_ok = 0
    media_save_fail = 0
    media_save_skipped = 0
    if not media_rows:
        return media_save_ok, media_save_fail, media_save_skipped
    try:
        from wb_api import content_media_save_for_nm
        from concurrent.futures import ThreadPoolExecutor, as_completed

        wps._publish_log(
            f"批量列队发布 {task_id!r}：开始官方挂图（media/save），nm 数={len(media_rows)}…"
        )

        detail_by_seller_nm: dict[int, dict[str, Any]] = {}
        for d in details:
            if not isinstance(d, dict):
                continue
            try:
                snm = int(d.get("seller_nm_id") or 0)
            except (TypeError, ValueError):
                continue
            if snm > 0:
                detail_by_seller_nm[snm] = d

        jobs: list[tuple[int, list[str]]] = []
        for r in media_rows:
            snm = r.get("seller_nm_id")
            urls = r.get("image_urls") if isinstance(r.get("image_urls"), list) else []
            try:
                nm_i = int(snm) if snm is not None else 0
            except (TypeError, ValueError):
                nm_i = 0
            if nm_i <= 0:
                media_save_skipped += 1
                continue
            clean_urls = [u for u in urls if isinstance(u, str) and u.strip().startswith("http")]
            if not clean_urls:
                media_save_skipped += 1
                continue
            jobs.append((nm_i, clean_urls))

        def _media_save_with_retry(nm_i: int, clean_urls: list[str]) -> tuple[int, bool, str, int | None]:
            last_rr: dict[str, Any] = {}
            for att in range(3):
                rr = content_media_save_for_nm(token, nm_i, clean_urls)
                last_rr = rr if isinstance(rr, dict) else {}
                if bool(last_rr.get("success")):
                    return nm_i, True, "ok", last_rr.get("http_status")
                if int(last_rr.get("http_status") or 0) == 429 and att + 1 < 3:
                    time.sleep(3)
                    continue
                break
            err_txt = (last_rr.get("error") or "fail") if isinstance(last_rr, dict) else "fail"
            return nm_i, False, str(err_txt)[:1200], last_rr.get("http_status")

        done = 0
        total = len(jobs)
        if total:
            wps._publish_log(
                f"批量列队发布 {task_id!r}：media/save 并发提交开始（并发=5；429 重试），任务数={total}…"
            )
        with ThreadPoolExecutor(max_workers=5) as ex:
            futs = [ex.submit(_media_save_with_retry, nm_i, clean_urls) for (nm_i, clean_urls) in jobs]
            for fut in as_completed(futs):
                nm_i, ok_one, log_txt, _http_st = fut.result()
                done += 1
                if ok_one:
                    media_save_ok += 1
                else:
                    media_save_fail += 1
                d = detail_by_seller_nm.get(int(nm_i))
                if isinstance(d, dict):
                    d["media_save_ok"] = bool(ok_one)
                    d["media_save_log"] = (log_txt or "")[:1200]
                    if republish_media_only:
                        d["row_ok"] = bool(ok_one)
                if done == total or done % 10 == 0:
                    wps._publish_log(
                        f"批量列队发布 {task_id!r}：media/save 进度 {done}/{total}（ok={media_save_ok} fail={media_save_fail} skip={media_save_skipped}）"
                    )
        wps._publish_log(
            f"批量列队发布 {task_id!r}：官方挂图（media/save）完成：ok={media_save_ok} fail={media_save_fail} skip={media_save_skipped}"
        )
    except Exception as e:
        wps._publish_log(f"批量列队发布 {task_id!r}：官方挂图（media/save）阶段异常：{e}")

    if media_rows:
        wps._publish_log(
            "批量列队发布 本条任务挂图映射汇总（卖家编码 → 列表 nmID）："
            + " | ".join(f"{r.get('vendor_code')!r}→{r.get('seller_nm_id')}" for r in media_rows)
        )

    return media_save_ok, media_save_fail, media_save_skipped


def _excel_task_append_publish_history(
    hit: dict[str, Any],
    uid: int,
    seller_sid: str,
    *,
    success_count: int,
    total: int,
    status: str,
) -> None:
    """同一任务可多次发布到不同店铺：追加一条记录到 publish_history（最多保留 80 条）。"""
    import wb_auth_db

    hist_raw = hit.get("publish_history")
    hist: list[dict[str, Any]] = [x for x in hist_raw if isinstance(x, dict)] if isinstance(hist_raw, list) else []
    name = ""
    for s in wb_auth_db.list_user_shops(int(uid)):
        if not isinstance(s, dict):
            continue
        if str(s.get("seller_sid") or "").strip() == str(seller_sid).strip():
            n = s.get("shop_name")
            name = str(n).strip()[:200] if n is not None else ""
            break
    tot_i = int(total)
    succ_i = int(success_count)
    entry: dict[str, Any] = {
        "seller_sid": str(seller_sid).strip(),
        "shop_name": (name or None),
        "published_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "status": str(status or "success").strip()[:32],
        "success_count": succ_i,
        "total": tot_i,
        "fail_count": max(0, tot_i - succ_i),
    }
    hist.append(entry)
    hit["publish_history"] = hist[-80:]


def _claim_row_edited_at_ok(r: dict) -> bool:
    v = r.get("edited_at")
    if v is None:
        return False
    if hasattr(v, "strftime"):
        return True
    return bool(str(v).strip())


def _excel_task_try_write_status(api, tasks: list[dict], task_id: str, *, note: str) -> None:
    """
    批量列队发布状态落盘：失败不阻断主流程，但要写日志（否则前端一直显示“发布中”难排查）。
    """
    import wb_publish_service

    last_err = ""
    for att in range(3):
        try:
            api._excel_tasks_write_all(tasks)
            return
        except Exception as e:
            last_err = str(e)
            time.sleep(0.2)
    wb_publish_service._publish_log(
        f"批量列队发布 {task_id!r}：任务状态写入失败（{note}）：{last_err}"
    )


def _excel_task_force_upsert_one(task: dict[str, Any], *, task_id: str, note: str) -> None:
    """
    双保险：单条 upsert 写入 MySQL，避免「写全量 tasks」在异常/并发场景下失效导致前端一直显示 publishing。
    失败仅写日志，不阻断主流程（与 _excel_task_try_write_status 一致）。
    """
    import wb_db
    import wb_publish_service

    last_err = ""
    for _ in range(3):
        ok, err = wb_db.excel_task_upsert(task)
        if ok:
            return
        last_err = err or "unknown"
        time.sleep(0.2)
    wb_publish_service._publish_log(
        f"批量列队发布 {task_id!r}：单条任务 upsert 失败（{note}）：{last_err}"
    )


def _excel_jsonable(obj: Any) -> Any:
    """供 prep 响应 JSON：datetime/Decimal 等转为可序列化形态。"""
    if obj is None or isinstance(obj, (bool, int, float, str)):
        return obj
    if isinstance(obj, dict):
        return {str(k): _excel_jsonable(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_excel_jsonable(x) for x in obj]
    if hasattr(obj, "strftime"):
        try:
            return obj.strftime("%Y-%m-%d %H:%M:%S")
        except Exception:
            return str(obj)
    return str(obj)


def _excel_publish_apply_finish_from_client_report(
    *,
    api: Any,
    tasks: list[dict],
    hit: dict[str, Any],
    uid: int,
    task_id: str,
    seller_sid: str,
    nm_ids: list[int],
    smart_continue: bool,
    details: list[dict[str, Any]],
    media_rows: list[dict[str, Any]],
    media_save_ok: int,
    media_save_fail: int,
    media_save_skipped: int,
) -> dict[str, Any]:
    """客户端已完成 WB 调用后的落库与任务状态（与旧版尾部逻辑一致）。"""
    import wb_db
    import wb_publish_service

    seller_nm_pairs: list[tuple[int, int]] = []
    for d in details:
        if not isinstance(d, dict):
            continue
        try:
            nmid = int(d.get("nm_id") or 0)
            snm = int(d.get("seller_nm_id") or 0)
        except (TypeError, ValueError):
            continue
        if nmid > 0 and snm > 0:
            seller_nm_pairs.append((nmid, snm))

    if seller_nm_pairs:
        ok_nm, msg_nm = wb_db.update_collected_publish_seller_nm_ids(seller_nm_pairs, auth_user_id=uid)
        if not ok_nm:
            wb_publish_service._publish_log(
                f"批量列队发布 {task_id!r}：写入 publish_seller_nm_id 失败：{msg_nm}"
            )

    hit["finished_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    hit["media_save_ok"] = int(media_save_ok)
    hit["media_save_fail"] = int(media_save_fail)
    hit["media_save_skipped"] = int(media_save_skipped)
    hit["published_seller_sid"] = str(seller_sid).strip()
    if not smart_continue:
        _excel_persist_excel_task_vendor_codes(uid, task_id, nm_ids, details)
    snap_for_retried = _excel_task_build_publish_snapshot(nm_ids, details)

    # 补发只处理失败子集；合并回完整 snapshot，不覆盖上次已成功的条目。
    # total / ok_n / fail_n 也按任务完整 nm_ids 计（不是本轮的子集）。
    task_nm_all_raw = hit.get("nm_ids")
    if isinstance(task_nm_all_raw, list):
        task_nm_all: list[int] = []
        for _x in task_nm_all_raw:
            try:
                _xi = int(_x)
            except (TypeError, ValueError):
                continue
            if _xi > 0:
                task_nm_all.append(_xi)
        task_nm_all = list(dict.fromkeys(task_nm_all))
    else:
        task_nm_all = list(nm_ids)

    if smart_continue and task_nm_all and set(nm_ids) != set(task_nm_all):
        existing_by_nm: dict[int, dict[str, Any]] = {}
        prev_snap_raw: Any = None
        by_shop_raw = hit.get("publish_snapshots_by_seller_sid")
        if isinstance(by_shop_raw, dict):
            prev_snap_raw = by_shop_raw.get(seller_sid)
        if not isinstance(prev_snap_raw, list):
            prev_snap_raw = hit.get("publish_snapshot")
        if isinstance(prev_snap_raw, list):
            for _s in prev_snap_raw:
                if not isinstance(_s, dict):
                    continue
                try:
                    _k = int(_s.get("nm_id") or 0)
                except (TypeError, ValueError):
                    continue
                if _k > 0:
                    existing_by_nm[_k] = _s
        new_by_nm: dict[int, dict[str, Any]] = {}
        for _s in snap_for_retried:
            if not isinstance(_s, dict):
                continue
            try:
                _k = int(_s.get("nm_id") or 0)
            except (TypeError, ValueError):
                continue
            if _k > 0:
                new_by_nm[_k] = _s
        merged_snap: list[dict[str, Any]] = []
        for _nm in task_nm_all:
            if _nm in new_by_nm:
                merged_snap.append(new_by_nm[_nm])
            elif _nm in existing_by_nm:
                merged_snap.append(existing_by_nm[_nm])
            else:
                merged_snap.append(
                    {
                        "nm_id": int(_nm),
                        "seller_nm_id": None,
                        "vendor_code": "",
                        "row_ok": False,
                        "row_error": "未处理",
                    }
                )
        snap_final = merged_snap
    else:
        snap_final = snap_for_retried

    _excel_task_store_publish_snapshots_for_shop(hit, seller_sid, snap_final)
    hit["total"] = int(len(task_nm_all) if task_nm_all else len(nm_ids))
    ok_n = sum(1 for s in snap_final if isinstance(s, dict) and bool(s.get("row_ok")))
    fail_n = max(0, hit["total"] - ok_n)
    inv_fail_n = sum(
        1
        for s in snap_final
        if isinstance(s, dict) and bool(s.get("row_ok")) and s.get("stock_ok") is False
    )
    hit["inventory_fail_count"] = int(inv_fail_n)
    hit["success_count"] = int(ok_n)
    hit["fail_count"] = int(fail_n)
    task_total = int(hit.get("total") or 0)
    if ok_n <= 0:
        hit["status"] = "failed"
        hist_status = "failed"
    elif task_total > 0 and ok_n >= task_total:
        if inv_fail_n > 0:
            hit["status"] = "partial_success"
            hist_status = "partial_success"
        else:
            hit["status"] = "success"
            hist_status = "success"
    else:
        hit["status"] = "partial_success"
        hist_status = "partial_success"
    inv_tail = f"；{inv_fail_n} 条 Marketplace 库存未写入" if inv_fail_n > 0 else ""
    if smart_continue:
        retried_n = len(nm_ids)
        retried_ok_n = sum(
            1 for s in snap_for_retried if isinstance(s, dict) and bool(s.get("row_ok"))
        )
        retried_fail_n = max(0, retried_n - retried_ok_n)
        hit["last_message"] = (
            f"补发完成（仅失败子集，{retried_n} 个）：本轮 ok={retried_ok_n} fail={retried_fail_n}；"
            f"任务整体成功 {ok_n}/{task_total}；"
            f"挂图 ok={media_save_ok} fail={media_save_fail} skip={media_save_skipped}"
            f"{inv_tail}"
        )
    else:
        hit["last_message"] = (
            f"发布完成：列表命中成功 {ok_n}/{task_total}，失败 {fail_n}；"
            f"挂图 ok={media_save_ok} fail={media_save_fail} skip={media_save_skipped}"
            f"{inv_tail}"
        )
    _excel_task_append_publish_history(
        hit,
        uid,
        seller_sid,
        success_count=int(ok_n),
        total=int(hit.get("total") or len(nm_ids)),
        status=hist_status,
    )
    _excel_task_try_write_status(api, tasks, task_id, note=str(hit.get("status") or "done"))
    _excel_task_force_upsert_one(hit, task_id=task_id, note=str(hit.get("status") or "done"))
    return {
        "ok": ok_n > 0,
        "message": (
            (
                (
                    f"补发（仅失败子集 {len(nm_ids)} 个）：本轮命中 {sum(1 for s in snap_for_retried if isinstance(s, dict) and bool(s.get('row_ok')))}/{len(nm_ids)}；"
                    f"任务整体成功 {ok_n}/{hit.get('total') or len(nm_ids)}；挂图 {len(media_rows)} 条"
                )
                if smart_continue
                else (
                    f"批量列队发布（建卡+列表比对+批量价折→库存→挂图）：列表命中成功 {ok_n}/{hit.get('total') or len(nm_ids)} 条，失败 {fail_n} 条；"
                    f"挂图 {len(media_rows)} 条"
                )
            )
            + (
                f"；官方挂图 media/save：ok={media_save_ok} fail={media_save_fail} skip={media_save_skipped}"
                if media_rows
                else ""
            )
            + "。价折/库存/挂图见每条 details。"
        ),
        "task_id": task_id,
        "success_count": ok_n,
        "fail_count": fail_n,
        "total": int(hit.get("total") or len(nm_ids)),
        "details": details,
    }


def handle_excel_tasks_publish_prep(handler) -> None:
    """组装批量列队发布资料并标记 publishing；不在服务端调用 Wildberries。"""
    self = handler
    import wbweb.api_server as api
    import wb_auth_db
    import wb_db
    import wb_publish_service as wps

    if not self._ensure_login():
        return
    u = self._get_auth_user()
    uid = int(u["id"])
    p = self._read_json_body()
    if not isinstance(p, dict):
        self._send_json({"ok": False, "error": "请求体须为 JSON 对象"}, 400)
        return
    task_id = str(p.get("task_id") or "").strip()
    if not task_id:
        self._send_json({"ok": False, "error": "缺少 task_id"}, 400)
        return
    seller_sid = str(p.get("seller_sid") or "").strip()
    if not seller_sid:
        self._send_json({"ok": False, "error": "缺少 seller_sid（请在全局店铺中选择后重试）"}, 400)
        return

    shops = wb_auth_db.list_user_shops(uid)
    allowed = {str(s.get("seller_sid") or "").strip() for s in shops if s.get("seller_sid")}
    if seller_sid not in allowed:
        self._send_json({"ok": False, "error": "无权使用该店铺"}, 403)
        return

    with _excel_publish_lock_for_uid(uid):
        tasks = api._excel_tasks_read_all_for_user(uid)
        hit: dict | None = None
        for t in tasks:
            if isinstance(t, dict) and str(t.get("task_id") or "") == task_id:
                hit = t
                break
        if not hit:
            self._send_json({"ok": False, "error": "任务不存在"}, 404)
            return
        if int(hit.get("created_by") or 0) != uid:
            self._send_json({"ok": False, "error": "无权操作该任务"}, 403)
            return

        raw_nm = hit.get("nm_ids")
        if not isinstance(raw_nm, list):
            raw_nm = []
        nm_ids: list[int] = []
        for x in raw_nm:
            try:
                n = int(x)
            except (TypeError, ValueError):
                continue
            if n > 0:
                nm_ids.append(n)
        nm_ids = list(dict.fromkeys(nm_ids))
        if not nm_ids:
            self._send_json({"ok": False, "error": "任务中无有效 nm_id"}, 400)
            return

        pub_wh_id: int | None = None
        pub_wh_name: str | None = None
        pub_ps_i: int | None = None
        wh_body = p.get("warehouse_id")
        if wh_body is not None and str(wh_body).strip() != "":
            try:
                pub_wh_id = int(wh_body)
            except (TypeError, ValueError):
                self._send_json({"ok": False, "error": "warehouse_id 无效"}, 400)
                return
            if pub_wh_id <= 0:
                self._send_json({"ok": False, "error": "warehouse_id 须为正整数"}, 400)
                return
            wn_b = p.get("warehouse_name")
            pub_wh_name = str(wn_b).strip()[:512] if wn_b is not None else None
            if not pub_wh_name:
                pub_wh_name = None
            try:
                pub_ps_raw = p.get("pending_stock_amount")
                pub_ps_i = int(pub_ps_raw) if pub_ps_raw is not None and str(pub_ps_raw).strip() != "" else None
            except (TypeError, ValueError):
                pub_ps_i = None
            if pub_ps_i is None or pub_ps_i < 1:
                pub_ps_i = 1
            # 批量写仓库/库存——一次事务 N 条 UPDATE；取代原来每 nm 一次远端握手的 N+1
            wh_updates = [
                (
                    nm_w,
                    {
                        "claimed_warehouse_id": pub_wh_id,
                        "claimed_warehouse_name": pub_wh_name,
                        "pending_stock_amount": pub_ps_i,
                    },
                )
                for nm_w in nm_ids
            ]
            ok_wh, msg_wh, _ = wb_db.batch_update_collected_products_local(wh_updates, auth_user_id=uid)
            if not ok_wh:
                self._send_json(
                    {"ok": False, "error": f"发布前批量写入仓库/库存失败：{msg_wh}"},
                    400,
                )
                return

        details: list[dict[str, Any]] = []
        smart_continue = _excel_truthy_json(p.get("smart_continue"))

        # 补发仅针对上一次未完成的 nm：读取任务的 publish_snapshot（若有按店铺分桶则优先该店铺），
        # 过滤掉已经全部 OK 的（row_ok + prices_discount/stock/media_save 均未 False）。
        # 这样避免把成功的也重新跑一遍 cards/list + prices + stocks + media/save，
        # 减少 per-seller 限流配额占用，降低 429 概率。
        skipped_already_ok: list[int] = []
        # smart_continue 的 snapshot 按 nm 索引：用于后面区分"已有 seller_nm_id（跳过建卡）"和
        # "无 seller_nm_id（需要重新 cards/upload）"，产出混合 cards_batches + work_entries。
        prior_snap_by_nm: dict[int, dict[str, Any]] = {}
        if smart_continue:
            snap_list: list[dict[str, Any]] = []
            by_shop = hit.get("publish_snapshots_by_seller_sid")
            if isinstance(by_shop, dict):
                cand = by_shop.get(seller_sid)
                if isinstance(cand, list):
                    snap_list = [x for x in cand if isinstance(x, dict)]
            if not snap_list:
                snap_raw = hit.get("publish_snapshot")
                if isinstance(snap_raw, list):
                    snap_list = [x for x in snap_raw if isinstance(x, dict)]
            for _s in snap_list:
                try:
                    _n = int(_s.get("nm_id") or 0)
                except (TypeError, ValueError):
                    continue
                if _n > 0:
                    prior_snap_by_nm[_n] = _s

            def _stage_not_failed(v: Any) -> bool:
                # 未跑过（None）视为未失败；只有显式 False 才算失败
                return v is not False

            def _fully_ok(s: dict[str, Any]) -> bool:
                if not bool(s.get("row_ok")):
                    return False
                if not _stage_not_failed(s.get("prices_discount_ok")):
                    return False
                if not _stage_not_failed(s.get("stock_ok")):
                    return False
                if not _stage_not_failed(s.get("media_save_ok")):
                    return False
                return True

            if prior_snap_by_nm:
                retained: list[int] = []
                for _nm in nm_ids:
                    snap = prior_snap_by_nm.get(_nm)
                    if snap is not None and _fully_ok(snap):
                        skipped_already_ok.append(_nm)
                    else:
                        retained.append(_nm)
                if not retained:
                    self._send_json(
                        {
                            "ok": False,
                            "error": (
                                "补发无事可做：任务中 "
                                + str(len(nm_ids))
                                + " 个商品上次均已发布成功（row_ok/价折/库存/挂图 全 OK）。"
                                + "若要强制全量重跑，请从「发布」按钮而非「补发」进入。"
                            ),
                            "skipped_already_ok": skipped_already_ok,
                        },
                        400,
                    )
                    return
                nm_ids = retained

        def _excel_post_upload_sleep_sec() -> float:
            raw = (os.environ.get("WB_EXCEL_PUBLISH_POST_UPLOAD_SLEEP") or "3").strip()
            return max(0.0, float(raw or "3"))

        def _excel_cards_upload_batch_size() -> int:
            raw = (os.environ.get("WB_EXCEL_CARDS_UPLOAD_BATCH_SIZE") or "100").strip()
            try:
                n = int(raw or "100")
            except ValueError:
                n = 100
            return max(1, min(n, 100))

        def _excel_cards_upload_inter_batch_sleep_sec() -> float:
            # WB cards/upload 限流：每店铺每分钟 10 次。两批之间默认 sleep 7s 把吞吐压到 ~8 次/分钟，
            # 留 2 次余量给 cards/list 等其它建卡相关请求。需要更激进时可设 0；
            # 需要更慢（多店铺并发等）时可设更高值。
            raw = (os.environ.get("WB_EXCEL_CARDS_UPLOAD_INTER_BATCH_SLEEP") or "7").strip()
            try:
                return max(0.0, float(raw or "7"))
            except ValueError:
                return 7.0

        def _excel_unified_list_max_attempts() -> int:
            raw = (os.environ.get("WB_EXCEL_UNIFIED_LIST_MAX_ATTEMPTS") or "3").strip()
            try:
                n = int(raw or "3")
            except ValueError:
                n = 3
            return max(1, min(n, 20))

        def _excel_unified_list_retry_sleep_sec() -> float:
            raw = (os.environ.get("WB_EXCEL_UNIFIED_LIST_RETRY_SLEEP") or "3").strip()
            try:
                return max(0.0, float(raw or "3"))
            except ValueError:
                return 3.0

        def _excel_unified_list_max_pages() -> int:
            raw = (os.environ.get("WB_EXCEL_UNIFIED_LIST_MAX_PAGES") or "5").strip()
            try:
                n = int(raw or "5")
            except ValueError:
                n = 5
            return max(1, min(n, 50))

        work_list: list[tuple[int, dict, str, dict[str, Any]]] = []

        # ========= 批量 prep（取代原来每 nm 一串 6 次远端 DB 调用的 N+1 循环） =========
        # 1) 三次批量读（公网 RTT ~50ms 的情况下，从 300 次握手压到 3 次）
        already_pub_set = wb_db.collected_shop_already_published_batch(uid, nm_ids, seller_sid)
        claim_rows_list = wb_db.get_nm_claim_rows(nm_ids, auth_user_id=uid) or []
        claim_by_nm: dict[int, dict] = {}
        for _r in claim_rows_list:
            try:
                claim_by_nm[int(_r.get("nm_id") or 0)] = _r
            except (TypeError, ValueError):
                continue

        # 2) 一次遍历分桶：立即跳过的 / 需要认领的 / 需要换店的 / 合格的
        initial_err_map: dict[int, str] = {}
        to_claim_nmids: list[int] = []
        to_switch_sid_nmids: list[int] = []

        for nm in nm_ids:
            if nm in already_pub_set:
                initial_err_map[nm] = "该店铺已发布过此采集记录，已跳过"
                continue
            crow = claim_by_nm.get(nm)
            if not crow:
                initial_err_map[nm] = "记录不存在或未认领"
                continue
            if not _claim_row_edited_at_ok(crow):
                initial_err_map[nm] = "尚未编辑，请先在编辑页保存后再发布"
                continue
            cs = int(crow.get("claim_status") or 0)
            if cs == 0:
                to_claim_nmids.append(nm)
            else:
                cur_sid = str(crow.get("claimed_seller_sid") or "").strip()
                if cur_sid != seller_sid:
                    to_switch_sid_nmids.append(nm)

        # 3) 批量 claim（如有需要）+ 批量重读 claim rows
        if to_claim_nmids:
            ok_c, msg_c, n_c = wb_db.claim_collected_products(
                to_claim_nmids,
                seller_sid,
                warehouse_id=pub_wh_id,
                warehouse_name=pub_wh_name,
                auth_user_id=uid,
            )
            if not ok_c or n_c < 1:
                err_msg = msg_c or "自动认领店铺失败"
                for n in to_claim_nmids:
                    initial_err_map[n] = err_msg
            else:
                refresh = wb_db.get_nm_claim_rows(to_claim_nmids, auth_user_id=uid) or []
                refreshed_set: set[int] = set()
                for _r in refresh:
                    try:
                        k = int(_r.get("nm_id") or 0)
                    except (TypeError, ValueError):
                        continue
                    if k:
                        claim_by_nm[k] = _r
                        refreshed_set.add(k)
                for n in to_claim_nmids:
                    if n not in refreshed_set:
                        initial_err_map[n] = "认领后读取记录失败"

        # 4) 换店（稀有路径，没批量接口；只在已认领但 sid 不匹配时进）
        for n in to_switch_sid_nmids:
            if n in initial_err_map:
                continue
            ok_sw, msg_sw = wb_db.update_user_item_claimed_seller_sid(uid, n, seller_sid)
            if not ok_sw:
                initial_err_map[n] = f"切换店铺失败：{msg_sw}"

        # 5) 一次性批量读所有合格 nm 的完整采集记录
        valid_nmids_for_read = [n for n in nm_ids if n not in initial_err_map]
        rows_by_nm: dict[int, dict] = wb_db.get_collected_products_by_nm_ids(
            valid_nmids_for_read, auth_user_id=uid
        ) if valid_nmids_for_read else {}

        # 6) 非 smart_continue：批量写 vendor_code（一次事务 N 行）
        vendor_map: dict[int, str] = {}
        if not smart_continue:
            vc_updates: list[tuple[int, dict]] = []
            for i, nm in enumerate(nm_ids):
                if nm in initial_err_map:
                    continue
                if nm not in rows_by_nm:
                    initial_err_map[nm] = "读取商品失败"
                    continue
                vendor_map[nm] = f"{task_id}_{i + 1}"
                vc_updates.append((nm, {"vendor_code": vendor_map[nm]}))
            if vc_updates:
                ok_vu, msg_vu, _ = wb_db.batch_update_collected_products_local(
                    vc_updates, auth_user_id=uid
                )
                if not ok_vu:
                    err_vc = f"写入卖家编码失败：{msg_vu}"
                    for nm, _f in vc_updates:
                        initial_err_map[nm] = err_vc

        # 7) 最终遍历：纯内存逻辑构造 details + work_list，不再触发 DB
        for i, nmid in enumerate(nm_ids):
            vendor_default = f"{task_id}_{i + 1}"
            one: dict[str, Any] = {
                "nm_id": nmid,
                "vendor_code": vendor_default,
                "seller_nm_id": None,
                "row_ok": False,
                "row_error": "",
            }
            if nmid in initial_err_map:
                one["row_error"] = initial_err_map[nmid]
                details.append(one)
                continue
            row = rows_by_nm.get(nmid)
            if not row:
                one["row_error"] = "读取商品失败"
                details.append(one)
                continue
            if smart_continue:
                vc_row = str(row.get("vendor_code") or "").strip()
                if not vc_row:
                    one["row_error"] = (
                        "补发：采集表卖家编码为空。卡片与条码已在 WB 侧存在时，"
                        "请使用界面上的商家编码（勿依赖程序改 task 序号）；填写后再补发。"
                    )
                    details.append(one)
                    continue
                vendor = vc_row
            else:
                vendor = vendor_map.get(nmid, vendor_default)
            one["vendor_code"] = vendor
            work_list.append((nmid, row, vendor, one))

        if not work_list:
            self._send_json(
                {
                    "ok": False,
                    "error": "没有可发布的条目（请检查认领、编辑或补发卖家编码）",
                    "initial_details": _excel_jsonable(details),
                },
                400,
            )
            return

        hit["status"] = "publishing"
        hit["publishing_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        _excel_task_try_write_status(api, tasks, task_id, note="publishing(prep)")
        _excel_task_force_upsert_one(hit, task_id=task_id, note="publishing(prep)")

        max_attempts = _excel_unified_list_max_attempts()
        _, budget_sec = wps._nmid_lookup_deadline_seconds()

        def _prices_upload_max_goods() -> int:
            raw = (os.environ.get("WB_PRICES_UPLOAD_TASK_MAX_GOODS") or "1000").strip()
            try:
                n = int(raw or "1000")
            except ValueError:
                n = 1000
            return max(1, min(n, 1000))

        def _marketplace_put_max_lines() -> int:
            raw = (os.environ.get("WB_MARKETPLACE_STOCKS_PUT_MAX_LINES") or "500").strip()
            try:
                n = int(raw or "500")
            except ValueError:
                n = 500
            return max(1, min(n, 5000))

        def _stock_card_list_max_pages() -> int:
            raw = (os.environ.get("WB_PUBLISH_STOCK_CARD_LIST_MAX_PAGES") or "20").strip()
            try:
                n = int(raw or "20")
            except ValueError:
                n = 20
            return max(1, min(n, 200))

        config = {
            "post_upload_sleep_ms": int(_excel_post_upload_sleep_sec() * 1000),
            "cards_upload_batch_size": _excel_cards_upload_batch_size(),
            "cards_upload_inter_batch_sleep_ms": int(_excel_cards_upload_inter_batch_sleep_sec() * 1000),
            "unified_list_max_attempts": max_attempts,
            "unified_list_retry_sleep_ms": int(_excel_unified_list_retry_sleep_sec() * 1000),
            "unified_list_max_pages": _excel_unified_list_max_pages(),
            "list_scan_budget_sec": float(budget_sec),
            "prices_upload_max_goods": _prices_upload_max_goods(),
            "marketplace_put_max_lines": _marketplace_put_max_lines(),
            "stock_card_list_max_pages": _stock_card_list_max_pages(),
        }

        # ---- 发布前：向 WB 预取本批要用的全局唯一 EAN-13 条码，灌进 _BARCODE_CACHE。 ----
        # 不预取就会走本地 CRC 凑数 → WB 全平台条码空间撞别人 SKU 的概率不低。
        # 预取失败时函数会自己退化为旧逻辑（向后兼容），不影响发布流程。
        try:
            _shop_token = wb_auth_db.get_wb_api_token_for_shop(uid, seller_sid) or ""
            wps.prefetch_wb_barcodes_into_cache(_shop_token, work_list)
        except Exception as _e_bc_prefetch:
            try:
                wps._publish_log(
                    f"[publish-prep] WB 条码预取异常（将退化为本地 CRC 凑数）：{_e_bc_prefetch}"
                )
            except Exception:
                pass

        if smart_continue:
            # 混合补发：按上次 snapshot 的 seller_nm_id 把 work_list 分两拨
            # - 已有 seller_nm_id：跳过建卡，直接进 work_entries（列表比对/价折/库存/挂图）
            # - 无 seller_nm_id：说明上次 cards/upload 阶段就没成功（例如 429），走 cards_batches 重新建卡
            reupload_work: list[tuple[int, dict, str, dict[str, Any]]] = []
            ready_work: list[tuple[int, dict, str, dict[str, Any]]] = []
            for nmid, row, vendor, one in work_list:
                snap_prev = prior_snap_by_nm.get(int(nmid))
                prev_snm = 0
                if isinstance(snap_prev, dict):
                    try:
                        prev_snm = int(snap_prev.get("seller_nm_id") or 0)
                    except (TypeError, ValueError):
                        prev_snm = 0
                if prev_snm > 0:
                    # 把上次的 seller_nm_id 带进来，浏览器 rowPublishSellerNmId 能直接读到，不用再做列表比对
                    one["seller_nm_id"] = prev_snm
                    ready_work.append((nmid, row, vendor, one))
                else:
                    reupload_work.append((nmid, row, vendor, one))

            batches_rep: list[Any] = []
            pre_failed_rep: list[dict[str, Any]] = []
            if reupload_work:
                batches_rep, pre_failed_rep = wps.excel_publish_collect_phase1_batches(
                    reupload_work,
                    batch_size=_excel_cards_upload_batch_size(),
                    inter_batch_sleep_sec=_excel_cards_upload_inter_batch_sleep_sec(),
                )

            work_entries = [
                {
                    "nm_id": int(nmid),
                    "vendor": str(vendor),
                    "one": copy.deepcopy(one),
                    "row": copy.deepcopy(row),
                }
                for nmid, row, vendor, one in ready_work
            ]
            merged_initial_sc = details + pre_failed_rep
            out = {
                "ok": True,
                "prep_version": 1,
                "task_id": task_id,
                "seller_sid": seller_sid,
                "smart_continue": True,
                "nm_ids": nm_ids,
                "pub_wh_id": pub_wh_id,
                "pub_wh_name": pub_wh_name,
                "pub_ps_i": pub_ps_i,
                "config": config,
                "initial_details": [_excel_jsonable(d) for d in merged_initial_sc],
                "cards_batches": _excel_jsonable(batches_rep),
                "work_entries": _excel_jsonable(work_entries),
                "reupload_count": len(reupload_work),
                "ready_count": len(ready_work),
            }
            self._send_json(out)
            return

        batches, pre_failed = wps.excel_publish_collect_phase1_batches(
            work_list,
            batch_size=_excel_cards_upload_batch_size(),
            inter_batch_sleep_sec=_excel_cards_upload_inter_batch_sleep_sec(),
        )
        merged_initial = details + pre_failed
        out = {
            "ok": True,
            "prep_version": 1,
            "task_id": task_id,
            "seller_sid": seller_sid,
            "smart_continue": False,
            "nm_ids": nm_ids,
            "pub_wh_id": pub_wh_id,
            "pub_wh_name": pub_wh_name,
            "pub_ps_i": pub_ps_i,
            "config": config,
            "initial_details": [_excel_jsonable(d) for d in merged_initial],
            "cards_batches": _excel_jsonable(batches),
        }
        self._send_json(out)


def handle_excel_tasks_publish_assemble(handler) -> None:
    """根据列表命中后的 pending 组装价折 goods 与库存 stocks 行（不调用 WB）。"""
    self = handler
    if not self._ensure_login():
        return
    import wb_auth_db

    u = self._get_auth_user()
    uid = int(u["id"])
    p = self._read_json_body()
    if not isinstance(p, dict):
        self._send_json({"ok": False, "error": "请求体须为 JSON 对象"}, 400)
        return
    seller_sid = str(p.get("seller_sid") or "").strip()
    if not seller_sid:
        self._send_json({"ok": False, "error": "缺少 seller_sid"}, 400)
        return
    shops = wb_auth_db.list_user_shops(uid)
    allowed = {str(s.get("seller_sid") or "").strip() for s in shops if s.get("seller_sid")}
    if seller_sid not in allowed:
        self._send_json({"ok": False, "error": "无权使用该店铺"}, 403)
        return
    pending = p.get("pending")
    if not isinstance(pending, list):
        self._send_json({"ok": False, "error": "缺少 pending 数组"}, 400)
        return
    pub_wh_id = p.get("pub_wh_id")
    pub_ps_i = p.get("pub_ps_i")
    wh_i = int(pub_wh_id) if pub_wh_id is not None and str(pub_wh_id).strip() != "" else None
    ps_i = int(pub_ps_i) if pub_ps_i is not None and str(pub_ps_i).strip() != "" else None

    import wb_publish_service as wps

    assembled = wps.excel_publish_assemble_goods_and_stocks_for_excel(
        uid,
        pending,
        pub_wh_id=wh_i,
        pub_ps_i=ps_i,
    )
    self._send_json(_excel_jsonable(assembled))


def handle_excel_tasks_publish_finish(handler) -> None:
    """写入发布结果、任务状态与历史（客户端已完成 WB 调用）。"""
    self = handler
    import wbweb.api_server as api
    import wb_auth_db
    import wb_publish_service

    if not self._ensure_login():
        return
    u = self._get_auth_user()
    uid = int(u["id"])
    p = self._read_json_body()
    if not isinstance(p, dict):
        self._send_json({"ok": False, "error": "请求体须为 JSON 对象"}, 400)
        return
    task_id = str(p.get("task_id") or "").strip()
    seller_sid = str(p.get("seller_sid") or "").strip()
    if not task_id or not seller_sid:
        self._send_json({"ok": False, "error": "缺少 task_id 或 seller_sid"}, 400)
        return
    shops = wb_auth_db.list_user_shops(uid)
    allowed = {str(s.get("seller_sid") or "").strip() for s in shops if s.get("seller_sid")}
    if seller_sid not in allowed:
        self._send_json({"ok": False, "error": "无权使用该店铺"}, 403)
        return
    details = p.get("details")
    if not isinstance(details, list):
        self._send_json({"ok": False, "error": "缺少 details 数组"}, 400)
        return
    smart_continue = _excel_truthy_json(p.get("smart_continue"))
    media_rows = p.get("media_rows") if isinstance(p.get("media_rows"), list) else []
    try:
        media_save_ok = int(p.get("media_save_ok") or 0)
        media_save_fail = int(p.get("media_save_fail") or 0)
        media_save_skipped = int(p.get("media_save_skipped") or 0)
    except (TypeError, ValueError):
        media_save_ok = media_save_fail = media_save_skipped = 0

    raw_nm = p.get("nm_ids")
    nm_ids: list[int] = []
    if isinstance(raw_nm, list):
        for x in raw_nm:
            try:
                n = int(x)
            except (TypeError, ValueError):
                continue
            if n > 0:
                nm_ids.append(n)
    nm_ids = list(dict.fromkeys(nm_ids))
    if not nm_ids:
        self._send_json({"ok": False, "error": "nm_ids 无效"}, 400)
        return

    with _excel_publish_lock_for_uid(uid):
        tasks = api._excel_tasks_read_all_for_user(uid)
        hit: dict | None = None
        for t in tasks:
            if isinstance(t, dict) and str(t.get("task_id") or "") == task_id:
                hit = t
                break
        if not hit:
            self._send_json({"ok": False, "error": "任务不存在"}, 404)
            return
        if int(hit.get("created_by") or 0) != uid:
            self._send_json({"ok": False, "error": "无权操作该任务"}, 403)
            return
        st = str(hit.get("status") or "")
        if st != "publishing":
            self._send_json({"ok": False, "error": f"任务状态非发布中（当前 {st or '—'}），拒绝 finish"}, 409)
            return

        payload = _excel_publish_apply_finish_from_client_report(
            api=api,
            tasks=tasks,
            hit=hit,
            uid=uid,
            task_id=task_id,
            seller_sid=seller_sid,
            nm_ids=nm_ids,
            smart_continue=smart_continue,
            details=details,
            media_rows=media_rows,
            media_save_ok=media_save_ok,
            media_save_fail=media_save_fail,
            media_save_skipped=media_save_skipped,
        )
        self._send_json(_excel_jsonable(payload))


def _handle_excel_tasks_publish_server_legacy(handler) -> None:
    self = handler
    import wbweb.api_server as api

    if not self._ensure_login():
        return
    import wb_auth_db
    import wb_db
    import wb_publish_service

    u = self._get_auth_user()
    uid = int(u["id"])
    p = self._read_json_body()
    if not isinstance(p, dict):
        self._send_json({"ok": False, "error": "请求体须为 JSON 对象"}, 400)
        return
    task_id = str(p.get("task_id") or "").strip()
    if not task_id:
        self._send_json({"ok": False, "error": "缺少 task_id"}, 400)
        return
    seller_sid = str(p.get("seller_sid") or "").strip()
    if not seller_sid:
        self._send_json({"ok": False, "error": "缺少 seller_sid（请在全局店铺中选择后重试）"}, 400)
        return

    shops = wb_auth_db.list_user_shops(uid)
    allowed = {str(s.get("seller_sid") or "").strip() for s in shops if s.get("seller_sid")}
    if seller_sid not in allowed:
        self._send_json({"ok": False, "error": "无权使用该店铺"}, 403)
        return

    token = wb_auth_db.get_wb_api_token_for_shop(uid, seller_sid)
    if not token:
        self._send_json({"ok": False, "error": "该店铺未配置 API Token"}, 400)
        return

    with _excel_publish_lock_for_uid(uid):
        tasks = api._excel_tasks_read_all_for_user(uid)
        hit: dict | None = None
        for t in tasks:
            if isinstance(t, dict) and str(t.get("task_id") or "") == task_id:
                hit = t
                break
        if not hit:
            self._send_json({"ok": False, "error": "任务不存在"}, 404)
            return
        if int(hit.get("created_by") or 0) != uid:
            self._send_json({"ok": False, "error": "无权操作该任务"}, 403)
            return

        # 标记任务进入发布中（用于前端状态展示/避免误操作）
        hit["status"] = "publishing"
        hit["publishing_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        _excel_task_try_write_status(api, tasks, task_id, note="publishing")
        _excel_task_force_upsert_one(hit, task_id=task_id, note="publishing")

        raw_nm = hit.get("nm_ids")
        if not isinstance(raw_nm, list):
            raw_nm = []
        nm_ids: list[int] = []
        for x in raw_nm:
            try:
                n = int(x)
            except (TypeError, ValueError):
                continue
            if n > 0:
                nm_ids.append(n)
        nm_ids = list(dict.fromkeys(nm_ids))
        if not nm_ids:
            self._send_json({"ok": False, "error": "任务中无有效 nm_id"}, 400)
            return

        pub_wh_id: int | None = None
        pub_wh_name: str | None = None
        pub_ps_i: int | None = None
        wh_body = p.get("warehouse_id")
        if wh_body is not None and str(wh_body).strip() != "":
            try:
                pub_wh_id = int(wh_body)
            except (TypeError, ValueError):
                self._send_json({"ok": False, "error": "warehouse_id 无效"}, 400)
                return
            if pub_wh_id <= 0:
                self._send_json({"ok": False, "error": "warehouse_id 须为正整数"}, 400)
                return
            wn_b = p.get("warehouse_name")
            pub_wh_name = str(wn_b).strip()[:512] if wn_b is not None else None
            if not pub_wh_name:
                pub_wh_name = None
            try:
                pub_ps_raw = p.get("pending_stock_amount")
                pub_ps_i = int(pub_ps_raw) if pub_ps_raw is not None and str(pub_ps_raw).strip() != "" else None
            except (TypeError, ValueError):
                pub_ps_i = None
            if pub_ps_i is None or pub_ps_i < 1:
                pub_ps_i = 1
            # 批量写仓库/库存——一次事务 N 条 UPDATE；取代原来每 nm 一次远端握手的 N+1
            wh_updates = [
                (
                    nm_w,
                    {
                        "claimed_warehouse_id": pub_wh_id,
                        "claimed_warehouse_name": pub_wh_name,
                        "pending_stock_amount": pub_ps_i,
                    },
                )
                for nm_w in nm_ids
            ]
            ok_wh, msg_wh, _ = wb_db.batch_update_collected_products_local(wh_updates, auth_user_id=uid)
            if not ok_wh:
                self._send_json(
                    {"ok": False, "error": f"发布前批量写入仓库/库存失败：{msg_wh}"},
                    400,
                )
                return

        details: list[dict[str, Any]] = []
        media_rows: list[dict[str, Any]] = []
        ok_count = 0
        smart_continue = _excel_truthy_json(p.get("smart_continue"))

        def _excel_post_upload_sleep_sec() -> float:
            raw = (os.environ.get("WB_EXCEL_PUBLISH_POST_UPLOAD_SLEEP") or "3").strip()
            return max(0.0, float(raw or "3"))

        def _excel_cards_upload_batch_size() -> int:
            raw = (os.environ.get("WB_EXCEL_CARDS_UPLOAD_BATCH_SIZE") or "100").strip()
            try:
                n = int(raw or "100")
            except ValueError:
                n = 100
            return max(1, min(n, 100))

        def _excel_cards_upload_inter_batch_sleep_sec() -> float:
            # WB cards/upload 限流：每店铺每分钟 10 次。两批之间默认 sleep 7s 把吞吐压到 ~8 次/分钟，
            # 留 2 次余量给 cards/list 等其它建卡相关请求。需要更激进时可设 0；
            # 需要更慢（多店铺并发等）时可设更高值。
            raw = (os.environ.get("WB_EXCEL_CARDS_UPLOAD_INTER_BATCH_SLEEP") or "7").strip()
            try:
                return max(0.0, float(raw or "7"))
            except ValueError:
                return 7.0

        def _excel_unified_list_max_attempts() -> int:
            raw = (os.environ.get("WB_EXCEL_UNIFIED_LIST_MAX_ATTEMPTS") or "3").strip()
            try:
                n = int(raw or "3")
            except ValueError:
                n = 3
            return max(1, min(n, 20))

        def _excel_unified_list_retry_sleep_sec() -> float:
            raw = (os.environ.get("WB_EXCEL_UNIFIED_LIST_RETRY_SLEEP") or "3").strip()
            try:
                return max(0.0, float(raw or "3"))
            except ValueError:
                return 3.0

        # 阶段一：整批仅 cards/upload（独立卡合并为单次请求最多 100 条）；阶段二：同一条列表 cursor 链翻页。
        work_list: list[tuple[int, dict, str, dict[str, Any]]] = []

        for i, nmid in enumerate(nm_ids):
            vendor_default = f"{task_id}_{i + 1}"
            one: dict[str, Any] = {
                "nm_id": nmid,
                "vendor_code": vendor_default,
                "seller_nm_id": None,
                "row_ok": False,
                "row_error": "",
            }
            if wb_db.collected_shop_already_published(uid, nmid, seller_sid):
                one["row_error"] = "该店铺已发布过此采集记录，已跳过"
                details.append(one)
                continue

            cr = wb_db.get_nm_claim_rows([nmid], auth_user_id=uid)
            if not cr:
                one["row_error"] = "记录不存在或未认领"
                details.append(one)
                continue
            crow = cr[0]
            if not _claim_row_edited_at_ok(crow):
                one["row_error"] = "尚未编辑，请先在编辑页保存后再发布"
                details.append(one)
                continue
            cs = int(crow.get("claim_status") or 0)
            if cs == 0:
                ok_c, msg_c, n_c = wb_db.claim_collected_products(
                    [nmid],
                    seller_sid,
                    warehouse_id=pub_wh_id,
                    warehouse_name=pub_wh_name,
                    auth_user_id=uid,
                )
                if not ok_c or n_c < 1:
                    one["row_error"] = msg_c or "自动认领店铺失败"
                    details.append(one)
                    continue
                cr = wb_db.get_nm_claim_rows([nmid], auth_user_id=uid)
                if not cr:
                    one["row_error"] = "认领后读取记录失败"
                    details.append(one)
                    continue
                crow = cr[0]
            cur_sid = str(crow.get("claimed_seller_sid") or "").strip()
            if cur_sid != seller_sid:
                ok_sw, msg_sw = wb_db.update_user_item_claimed_seller_sid(uid, nmid, seller_sid)
                if not ok_sw:
                    one["row_error"] = f"切换店铺失败：{msg_sw}"
                    details.append(one)
                    continue

            row = wb_db.get_collected_product(nmid, auth_user_id=uid)
            if not row:
                one["row_error"] = "读取商品失败"
                details.append(one)
                continue

            if smart_continue:
                vc_row = str(row.get("vendor_code") or "").strip()
                if not vc_row:
                    one["row_error"] = (
                        "补发：采集表卖家编码为空。卡片与条码已在 WB 侧存在时，"
                        "请使用界面上的商家编码（勿依赖程序改 task 序号）；填写后再补发。"
                    )
                    details.append(one)
                    continue
                vendor = vc_row
            else:
                vendor = vendor_default
                ok_vc, msg_vc = wb_db.update_collected_product_local(
                    nmid, {"vendor_code": vendor}, auth_user_id=uid
                )
                if not ok_vc:
                    one["row_error"] = f"写入卖家编码失败：{msg_vc}"
                    details.append(one)
                    continue

            one["vendor_code"] = vendor
            work_list.append((nmid, row, vendor, one))

        pending: list[tuple[int, dict, str, dict[str, Any]]] = []
        found_map: dict[str, tuple[int, dict[str, Any]]] = {}
        pages_scanned_total = 0
        list_err = ""
        max_attempts = _excel_unified_list_max_attempts()
        seller_nm_pairs: list[tuple[int, int]] = []

        if smart_continue:
            wb_publish_service._publish_log(
                f"批量列队发布 {task_id!r}：补发：跳过建卡；"
                "使用采集表已有卖家编码（不强制改 task_序号）；"
                "无本地 publish_seller_nm_id 时凭该编码扫列表；随后价折→库存→挂图。"
            )
            found_republish: dict[str, tuple[int, dict[str, Any]]] = {}
            list_err_rep = ""
            pages_rep = 0
            max_att_r = max_attempts
            vendors_need = [
                str(v).strip()
                for (_n, _r, v, _o) in work_list
                if _excel_row_publish_seller_nm_id(_r) <= 0 and str(v).strip()
            ]
            vendors_need = list(dict.fromkeys(vendors_need))
            if vendors_need:
                deadline_r, _budget_r = wb_publish_service._nmid_lookup_deadline_seconds()
                retry_sleep_r = _excel_unified_list_retry_sleep_sec()
                for att_r in range(max_att_r):
                    still_r = [x for x in vendors_need if x not in found_republish]
                    if not still_r:
                        break
                    wb_publish_service._publish_log(
                        f"批量列队发布 {task_id!r}：补发 统一列表匹配 第 {att_r + 1}/{max_att_r} 轮，"
                        f"待解析卖家编码 {len(still_r)}/{len(vendors_need)} 个…"
                    )
                    chunk_r, pages_done_r, list_err_rep = (
                        wb_publish_service.resolve_vendor_codes_via_unified_list_scan(
                            token,
                            still_r,
                            progress_label=f"补发{task_id}",
                            deadline=deadline_r,
                        )
                    )
                    found_republish.update(chunk_r)
                    pages_rep += int(pages_done_r)
                    pages_scanned_total += int(pages_done_r)
                    if len(found_republish) >= len(vendors_need):
                        break
                    if att_r + 1 < max_att_r and retry_sleep_r > 0:
                        wb_publish_service._publish_log(
                            f"批量列队发布 {task_id!r}：补发 列表本轮仍有 "
                            f"{len(vendors_need) - len(found_republish)} 个货号未命中，"
                            f"等待 {retry_sleep_r:g}s 后重试…"
                        )
                        time.sleep(retry_sleep_r)
            list_err = list_err_rep

            for nmid, row, vendor, one in work_list:
                vkey = str(vendor).strip()
                snm_i0 = _excel_row_publish_seller_nm_id(row)
                list_card_r: dict[str, Any] = {}
                snm_use = int(snm_i0) if snm_i0 > 0 else 0
                if snm_use <= 0:
                    hit_r = found_republish.get(vkey)
                    if not hit_r:
                        tail_r = list_err_rep or f"累计扫列表约 {pages_rep} 页（{max_att_r} 轮）"
                        one["row_error"] = (
                            f"补发：凭卖家编码 {vendor!r} 未解析到卖家 nmID（{tail_r}；"
                            f"可调 WB_EXCEL_UNIFIED_LIST_MAX_PAGES、WB_EXCEL_UNIFIED_LIST_MAX_ATTEMPTS 或稍后重试）"
                        )[:1200]
                        one["row_ok"] = False
                        details.append(one)
                        continue
                    try:
                        snm_use = int(hit_r[0])
                    except (TypeError, ValueError):
                        one["row_error"] = "补发：列表命中但 seller_nmID 无效"
                        one["row_ok"] = False
                        details.append(one)
                        continue
                    if isinstance(hit_r[1], dict):
                        list_card_r = hit_r[1]
                if snm_use <= 0:
                    one["row_error"] = "补发：卖家 nmID 无效"
                    one["row_ok"] = False
                    details.append(one)
                    continue
                found_map[vkey] = (int(snm_use), list_card_r)
                one["seller_nm_id"] = int(snm_use)
                one["row_error"] = ""
                one["prices_discount_ok"] = None
                one["prices_discount_log"] = ""
                one["stock_ok"] = None
                one["stock_log"] = ""
                wb_publish_service._publish_log(
                    f"Excel 补发：卖家编码={vendor!r} → seller_nmID={int(snm_use)}；"
                    "已加入价折/库存/挂图队列…"
                )
                one["row_ok"] = True
                ok_count += 1
                seller_nm_pairs.append((int(nmid), int(snm_use)))
                urls = wb_publish_service.collect_row_image_urls(row, limit=30)
                media_rows.append(
                    {
                        "nm_id": nmid,
                        "vendor_code": vendor,
                        "seller_nm_id": int(snm_use),
                        "image_urls": urls,
                    }
                )
                details.append(one)
                pending.append((nmid, row, vendor, one))

            if not pending:
                wb_publish_service._publish_log(
                    f"批量列队发布 {task_id!r}：补发 无有效条目（列表未解析到 nm 等），"
                    "跳过价折/库存/挂图。"
                )
                hit["status"] = "failed"
                hit["finished_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                hit["last_message"] = "补发 0 条可继续"
                hit["fail_count"] = int(len(nm_ids))
                _excel_task_store_publish_snapshots_for_shop(
                    hit, seller_sid, _excel_task_build_publish_snapshot(nm_ids, details)
                )
                _excel_task_append_publish_history(
                    hit,
                    uid,
                    seller_sid,
                    success_count=0,
                    total=len(nm_ids),
                    status="failed",
                )
                _excel_task_try_write_status(api, tasks, task_id, note="failed(republish-empty)")
                self._send_json(
                    {
                        "ok": False,
                        "message": (
                            "补发：无可用条目（例如卖家编码未在列表中解析到 nm）。"
                            "未执行价折/库存/挂图。"
                        ),
                        "task_id": task_id,
                        "success_count": 0,
                        "fail_count": len(nm_ids),
                        "total": len(nm_ids),
                        "details": details,
                    }
                )
                return

        if not smart_continue:
            upload_wl = list(work_list)
            pending = wb_publish_service.excel_publish_phase1_by_source_imt(
                token,
                upload_wl,
                batch_size=_excel_cards_upload_batch_size(),
                inter_batch_sleep_sec=_excel_cards_upload_inter_batch_sleep_sec(),
            )

            for _nmid, _row, _vendor, one in work_list:
                if str(one.get("row_error") or "").strip():
                    details.append(one)

            if not pending:
                wb_publish_service._publish_log(
                    f"批量列队发布 {task_id!r}：建卡 cards/upload 成功 0 条（共尝试 {len(work_list)}/{len(nm_ids)} 条），"
                    "跳过后续列表匹配、价折、库存与挂图。"
                )
                hit["status"] = "failed"
                hit["finished_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                hit["last_message"] = "建卡 0 成功"
                hit["fail_count"] = int(len(nm_ids))
                _excel_persist_excel_task_vendor_codes(uid, task_id, nm_ids, details, log_write=True)
                _excel_task_store_publish_snapshots_for_shop(
                    hit, seller_sid, _excel_task_build_publish_snapshot(nm_ids, details)
                )
                _excel_task_append_publish_history(
                    hit,
                    uid,
                    seller_sid,
                    success_count=0,
                    total=len(nm_ids),
                    status="failed",
                )
                _excel_task_try_write_status(api, tasks, task_id, note="failed(cads/upload=0)")
                self._send_json(
                    {
                        "ok": False,
                        "message": (
                            f"批量列队发布：建卡 0 成功，已中止。"
                            f"无卖家 nmID 不可挂图，请根据 details 中 row_error 排查后重试。"
                        ),
                        "task_id": task_id,
                        "success_count": 0,
                        "fail_count": len(nm_ids),
                        "total": len(nm_ids),
                        "details": details,
                    }
                )
                return

            found_map.clear()
            pages_scanned_total = 0
            list_err = ""
            seller_nm_pairs.clear()
            post_sleep = _excel_post_upload_sleep_sec()
            wb_publish_service._publish_log(
                f"批量列队发布 {task_id!r}：整批 cards/upload 已完成 {len(upload_wl)}/{len(nm_ids)} 条；"
                f"等待 {post_sleep:g}s 后**统一**拉卖家列表（单链翻页）匹配全部货号…"
            )
            if post_sleep > 0:
                time.sleep(post_sleep)

            vendors_ordered = [v for (_n, _r, v, _o) in pending]
            deadline, _budget = wb_publish_service._nmid_lookup_deadline_seconds()
            retry_sleep = _excel_unified_list_retry_sleep_sec()
            for att in range(max_attempts):
                still = [v for v in vendors_ordered if v not in found_map]
                if not still:
                    break
                wb_publish_service._publish_log(
                    f"批量列队发布 {task_id!r}：统一列表匹配 第 {att + 1}/{max_attempts} 轮，"
                    f"待匹配 {len(still)}/{len(vendors_ordered)} 个卖家编码"
                    f"（每轮页数上限 WB_EXCEL_UNIFIED_LIST_MAX_PAGES，默认 5；"
                    f"轮次上限 WB_EXCEL_UNIFIED_LIST_MAX_ATTEMPTS，默认 3）…"
                )
                chunk, pages_done, list_err = wb_publish_service.resolve_vendor_codes_via_unified_list_scan(
                    token,
                    still,
                    progress_label=f"任务{task_id}",
                    deadline=deadline,
                )
                found_map.update(chunk)
                pages_scanned_total += int(pages_done)
                if len(found_map) >= len(vendors_ordered):
                    break
                if att + 1 < max_attempts and retry_sleep > 0:
                    wb_publish_service._publish_log(
                        f"批量列队发布 {task_id!r}：本轮仍有 "
                        f"{len(vendors_ordered) - len(found_map)} 个货号未命中，"
                        f"等待 {retry_sleep:g}s 后重试…"
                    )
                    time.sleep(retry_sleep)

            for nmid, row, vendor, one in pending:
                hit_pair = found_map.get(vendor)
                if not hit_pair:
                    tail = list_err or f"累计扫列表约 {pages_scanned_total} 页（{max_attempts} 轮）"
                    one["row_error"] = (
                        f"统一列表扫描未匹配到卖家编码 {vendor!r}（{tail}；可调 WB_EXCEL_UNIFIED_LIST_MAX_PAGES、"
                        f"WB_EXCEL_UNIFIED_LIST_MAX_ATTEMPTS、WB_EXCEL_UNIFIED_LIST_RETRY_SLEEP 或稍后重试）"
                    )[:1200]
                    details.append(one)
                    continue

                try:
                    snm_i = int(hit_pair[0])
                except (TypeError, ValueError):
                    one["row_error"] = "列表命中但 seller_nmID 无效"
                    details.append(one)
                    continue
                one["seller_nm_id"] = snm_i
                seller_nm_pairs.append((int(nmid), int(snm_i)))

                one["prices_discount_ok"] = None
                one["prices_discount_log"] = ""
                one["stock_ok"] = None
                one["stock_log"] = ""

                wb_publish_service._publish_log(
                    f"Excel：卖家编码={vendor!r} → seller_nmID={snm_i}；"
                    f"已加入批量价折/库存队列…"
                )

                one["row_ok"] = True
                ok_count += 1
                urls = wb_publish_service.collect_row_image_urls(row, limit=30)
                media_rows.append(
                    {
                        "nm_id": nmid,
                        "vendor_code": vendor,
                        "seller_nm_id": snm_i,
                        "image_urls": urls,
                    }
                )
                details.append(one)

        # 批量提交价折（upload/task）：最多 1000 goods/次（WB 官方上限）
        # 按用户要求：不再逐 nm 调价库 list/goods 对齐折前价，直接用本地（与建卡同源）推算的折前 price，
        # 并提交编辑页设置的 discount%（由 publish_*_cny 推导）。
        goods: list[dict[str, Any]] = []
        goods_err_by_nm: dict[int, str] = {}
        n_ok_rows = sum(1 for _a, _b, _c, o in pending if o.get("row_ok"))
        wb_publish_service._publish_log(
            f"批量列队发布 {task_id!r}：批量 prices/discount：跳过价库 list/goods，对齐以建卡同源折前价为准；"
            f"待提交 nm 数约 {n_ok_rows} 条…"
        )

        # 重新遍历 pending 构建 goods（需要 row 与 vendor_code）
        g_prog = 0
        for nmid, row, vendor, one in pending:
            if not one.get("row_ok"):
                continue
            g_prog += 1
            snm_i = one.get("seller_nm_id")
            try:
                nm_i = int(snm_i) if snm_i is not None else 0
            except (TypeError, ValueError):
                nm_i = 0
            if nm_i <= 0:
                one["prices_discount_ok"] = False
                one["prices_discount_log"] = "无 seller_nm_id，跳过 prices/discount"
                continue
            row_live = wb_db.get_collected_product(nmid, auth_user_id=uid) or row
            try:
                # 复用原逐条函数的推导与价库对齐：直接调用内部逻辑生成 goods 一条
                # 注意：_publish_prices_discount_task 会真正发请求，因此此处改为本地复制必要逻辑（用公共函数 batched 提交）。
                s = wb_publish_service._first_publishable_size_row_for_prices(row_live, vendor)
                if not s:
                    one["prices_discount_ok"] = True
                    one["prices_discount_log"] = "无首条有效尺码，跳过 prices/discount"
                    continue
                if s.get("publish_price_cny") is None:
                    one["prices_discount_ok"] = True
                    one["prices_discount_log"] = "upload/task：尺码行缺 publish_price_cny（最终价¥），已跳过 prices/discount"
                    continue
                pair = wb_publish_service._wb_upload_task_price_discount_from_publish_cny(s)
                if not pair:
                    one["prices_discount_ok"] = True
                    one["prices_discount_log"] = "无法从 publish_*_cny 生成 upload/task，已跳过"
                    continue
                price_task, disc = pair
                price_for_task = int(price_task)
                price_note = "本地推算折前（与建卡同源，已跳过价库 list/goods 对齐）"
                if g_prog % 5 == 0 or g_prog == 1:
                    wb_publish_service._publish_log(
                        f"批量列队发布 {task_id!r}：组装 upload/task goods 进度 {g_prog}/{n_ok_rows}（当前 nmID={nm_i}）"
                    )
                gd = {"nmID": int(nm_i), "price": int(price_for_task), "discount": int(disc)}
                goods.append(gd)
                one["prices_discount_ok"] = None
                one["prices_discount_log"] = f"待批量提交 upload/task：price={price_for_task}（{price_note}）discount={int(disc)}%"
            except Exception as e:
                goods_err_by_nm[int(nm_i)] = str(e)[:400]
                one["prices_discount_ok"] = False
                one["prices_discount_log"] = f"生成 upload/task 参数失败：{e}"

        if goods:
            wb_publish_service._publish_log(
                f"批量列队发布 {task_id!r}：提交批量 upload/task，goods={len(goods)} 条…"
            )
            ok_batch, msg_batch = wb_publish_service.publish_prices_discount_tasks_batched(token, goods)
            for _nmid, _row, _vendor, one in pending:
                if not one.get("row_ok"):
                    continue
                snm_i = one.get("seller_nm_id")
                try:
                    nm_i = int(snm_i) if snm_i is not None else 0
                except (TypeError, ValueError):
                    nm_i = 0
                if nm_i <= 0:
                    continue
                if nm_i in goods_err_by_nm:
                    continue
                if ok_batch:
                    one["prices_discount_ok"] = True
                    one["prices_discount_log"] = (msg_batch or "已批量提交 upload/task")[:2000]
                else:
                    one["prices_discount_ok"] = False
                    one["prices_discount_log"] = (msg_batch or "prices/discount 批量失败")[:2000]

        # 批量提交 Marketplace 库存（同一仓库）：
        if pub_wh_id is not None and pub_ps_i is not None and int(pub_wh_id) > 0 and int(pub_ps_i) >= 1:
            stocks_all: list[dict] = []
            fallback_seller_nms: list[int] = []
            for _nmid, _row, _vendor, one in pending:
                if not one.get("row_ok"):
                    continue
                snm_i = one.get("seller_nm_id")
                try:
                    nm_i = int(snm_i) if snm_i is not None else 0
                except (TypeError, ValueError):
                    nm_i = 0
                if nm_i <= 0:
                    continue
                # 优先复用“统一列表扫描”返回的 list_card，直接提取该 vendor 对应的 chrtId/sku，避免库存阶段再逐 nm 拉卡
                try:
                    hit2 = found_map.get(str(one.get("vendor_code") or "").strip())
                    list_card = hit2[1] if isinstance(hit2, tuple) and len(hit2) >= 2 else None
                except Exception:
                    list_card = None
                extracted = []
                if isinstance(list_card, dict):
                    try:
                        extracted = wb_publish_service.marketplace_stock_lines_from_list_card(
                            list_card, int(pub_ps_i)
                        )
                    except Exception:
                        extracted = []
                if extracted:
                    stocks_all.extend(extracted)
                else:
                    fallback_seller_nms.append(nm_i)
            wb_publish_service._publish_log(
                f"批量列队发布 {task_id!r}：批量写 Marketplace 库存："
                f"复用列表卡提取 stocks 行={len(stocks_all)}；"
                f"回退逐 nm 拉卡 nm 数={len(fallback_seller_nms)}…"
            )
            s_ok = True
            s_msgs: list[str] = []
            if stocks_all:
                ok1, msg1 = wb_publish_service.put_marketplace_stocks_batched(
                    token, int(pub_wh_id), stocks_all
                )
                s_ok = bool(ok1)
                if msg1:
                    s_msgs.append(str(msg1))
            if fallback_seller_nms and s_ok:
                ok2, msg2 = wb_publish_service.push_marketplace_stocks_for_seller_nms_batched(
                    token, fallback_seller_nms, int(pub_wh_id), int(pub_ps_i)
                )
                s_ok = bool(ok2)
                if msg2:
                    s_msgs.append(str(msg2))
            s_msg = "；".join([m for m in s_msgs if str(m).strip()]) or ""
            for _nmid, _row, _vendor, one in pending:
                if not one.get("row_ok"):
                    continue
                one["stock_ok"] = bool(s_ok)
                one["stock_log"] = (s_msg or "")[:2000]
        else:
            for _nmid, _row, _vendor, one in pending:
                if not one.get("row_ok"):
                    continue
                one["stock_ok"] = None
                one["stock_log"] = "未带仓库与计划库存（或数量为 0），跳过 Marketplace 库存"

        if seller_nm_pairs:
            ok_nm, msg_nm = wb_db.update_collected_publish_seller_nm_ids(seller_nm_pairs, auth_user_id=uid)
            if not ok_nm:
                wb_publish_service._publish_log(
                    f"批量列队发布 {task_id!r}：写入 publish_seller_nm_id 失败：{msg_nm}"
                )

        # ——官方 OpenAPI 挂图：content/v3/media/save
        media_save_ok, media_save_fail, media_save_skipped = _excel_run_content_media_save_phase(
            token,
            task_id,
            details,
            media_rows,
            republish_media_only=False,
        )

        # 已移除：补图表 xlsx 落盘/打开逻辑（发布后直接官方 media/save 挂图）

        # 任务状态：按快照 row_ok 统计成功/失败条数（与展开列表、发布记录一致）
        hit["finished_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        hit["total"] = int(len(nm_ids))
        hit["media_save_ok"] = int(media_save_ok)
        hit["media_save_fail"] = int(media_save_fail)
        hit["media_save_skipped"] = int(media_save_skipped)
        # 展开列表走 WB 实时数据：落盘 nm→卖家 nm 映射与店铺，避免再读本地采集行拼展示字段
        hit["published_seller_sid"] = str(seller_sid).strip()
        if not smart_continue:
            _excel_persist_excel_task_vendor_codes(uid, task_id, nm_ids, details)
        snap_final = _excel_task_build_publish_snapshot(nm_ids, details)
        _excel_task_store_publish_snapshots_for_shop(hit, seller_sid, snap_final)
        ok_n = sum(1 for s in snap_final if isinstance(s, dict) and bool(s.get("row_ok")))
        fail_n = max(0, len(nm_ids) - ok_n)
        inv_fail_n = sum(
            1
            for s in snap_final
            if isinstance(s, dict) and bool(s.get("row_ok")) and s.get("stock_ok") is False
        )
        hit["inventory_fail_count"] = int(inv_fail_n)
        hit["success_count"] = int(ok_n)
        hit["fail_count"] = int(fail_n)
        if ok_n <= 0:
            hit["status"] = "failed"
            hist_status = "failed"
        elif ok_n >= len(nm_ids):
            # 列表行全成功但 Marketplace 库存未写入时，与展开行「库存失败」一致，标为部分成功
            if inv_fail_n > 0:
                hit["status"] = "partial_success"
                hist_status = "partial_success"
            else:
                hit["status"] = "success"
                hist_status = "success"
        else:
            hit["status"] = "partial_success"
            hist_status = "partial_success"
        inv_tail = f"；{inv_fail_n} 条 Marketplace 库存未写入" if inv_fail_n > 0 else ""
        if smart_continue:
            hit["last_message"] = (
                f"补发完成（未建卡）：列表命中成功 {ok_n}/{len(nm_ids)}，失败 {fail_n}；"
                f"挂图 ok={media_save_ok} fail={media_save_fail} skip={media_save_skipped}"
                f"{inv_tail}"
            )
        else:
            hit["last_message"] = (
                f"发布完成：列表命中成功 {ok_n}/{len(nm_ids)}，失败 {fail_n}；"
                f"挂图 ok={media_save_ok} fail={media_save_fail} skip={media_save_skipped}"
                f"{inv_tail}"
            )
        _excel_task_append_publish_history(
            hit,
            uid,
            seller_sid,
            success_count=int(ok_n),
            total=int(len(nm_ids)),
            status=hist_status,
        )
        _excel_task_try_write_status(api, tasks, task_id, note=str(hit.get("status") or "done"))
        _excel_task_force_upsert_one(hit, task_id=task_id, note=str(hit.get("status") or "done"))

        self._send_json(
            {
                "ok": ok_n > 0,
                "message": (
                    (
                        (
                            f"补发（跳过建卡）：列表比对+价折+库存+挂图；列表命中 {ok_n}/{len(nm_ids)} 条，失败 {fail_n} 条；"
                            f"挂图 {len(media_rows)} 条"
                        )
                        if smart_continue
                        else (
                            f"批量列队发布（建卡+列表比对+批量价折→库存→挂图）：列表命中成功 {ok_n}/{len(nm_ids)} 条，失败 {fail_n} 条；"
                            f"挂图 {len(media_rows)} 条"
                        )
                    )
                    + (
                        f"；官方挂图 media/save：ok={media_save_ok} fail={media_save_fail} skip={media_save_skipped}"
                        if media_rows
                        else ""
                    )
                    + "。价折/库存/挂图见每条 details。"
                ),
                "task_id": task_id,
                "success_count": ok_n,
                "fail_count": fail_n,
                "total": len(nm_ids),
                "details": details,
            }
        )


def handle_excel_tasks_publish(handler) -> None:
    """默认走前端直连 WB；设 WB_EXCEL_PUBLISH_LEGACY=1 时恢复旧版服务端整段发布。"""
    if (os.environ.get("WB_EXCEL_PUBLISH_LEGACY") or "").strip().lower() in ("1", "true", "yes"):
        _handle_excel_tasks_publish_server_legacy(handler)
        return
    handler._send_json(
        {
            "ok": False,
            "error": (
                "已改为浏览器直连 WB 发布，请刷新采集台页面后重试。"
                "若需临时恢复服务端代发，可设置环境变量 WB_EXCEL_PUBLISH_LEGACY=1 并重启采集台。"
            ),
        },
        400,
    )
