# -*- coding: utf-8 -*-
from __future__ import annotations

import json
import os
import time


def handle_collected_products_batch_price_stock(handler) -> None:
    # 保持原实现不变：通过 self 别名复用原代码
    self = handler
    import wbweb.api_server as api

    WEB_ROOT = api.WEB_ROOT
    _wbweb_log_line = api._wbweb_log_line

    if not self._ensure_login():
        return
    try:
        import math

        import wb_auth_db
        import wb_collected_batch_price
        import wb_db
    except ImportError as e:
        self._server_error(str(e))
        return
    try:
        from config import get_cny_rub_rate
    except ImportError:
        from wb.config import get_cny_rub_rate

    u = self._get_auth_user()
    p = self._read_json_body()
    if not isinstance(p, dict):
        self._bad_request("请求体须为 JSON 对象")
        return
    nm_ids_raw = p.get("nm_ids")
    if not isinstance(nm_ids_raw, list):
        nm_ids_raw = []
    nm_ids: list[int] = []
    for x in nm_ids_raw:
        try:
            nm_ids.append(int(x))
        except (TypeError, ValueError):
            continue
    nm_ids = list(dict.fromkeys(nm_ids))
    if not nm_ids:
        self._bad_request("请选择商品 nm_ids")
        return

    apply_price = bool(p.get("apply_price"))
    apply_stock = bool(p.get("apply_stock"))
    apply_package_dims = bool(p.get("apply_package_dims"))
    apply_brand = bool(p.get("apply_brand"))
    brand_mode = str(p.get("brand_mode") or "").strip().lower()
    brand_name_req = str(p.get("brand_name") or "").strip()
    wb_brand_id_raw = p.get("wb_brand_id")
    if not apply_price and not apply_stock and not apply_package_dims and not apply_brand:
        self._bad_request("须至少勾选改价、保存计划库存、DeepSeek 估算包装或修改品牌之一")
        return
    print(
        f"[wbweb][batch-price-stock][req] user_id={u.get('id')} nm_ids={nm_ids} "
        f"apply_price={apply_price} percent_raw={p.get('price_percent')!r} "
        f"fixed_raw={p.get('price_fixed_add')!r} publish_final_price_cny={p.get('publish_final_price_cny')!r} "
        f"apply_stock={apply_stock} apply_package_dims={apply_package_dims} "
        f"apply_brand={apply_brand} brand_mode={brand_mode!r} "
        f"sync_to_wb={bool(p.get('sync_to_wb'))}",
        flush=True,
    )

    # 新版：支持百分比 + 固定加减组合（先百分比，再固定加减）；或 publish_final_price_cny 直接写折后一口价
    price_percent_raw = p.get("price_percent")
    price_fixed_raw = p.get("price_fixed_add")
    price_mode = (p.get("price_mode") or "").strip().lower()
    price_value_raw = p.get("price_value")
    price_percent: float | None = None
    price_fixed_add: float | None = None
    discount_override: int | None = None
    final_cny_override: float | None = None
    raw_pub_final = p.get("publish_final_price_cny")
    if raw_pub_final is not None and not (
        isinstance(raw_pub_final, str) and not str(raw_pub_final).strip()
    ):
        try:
            final_cny_override = float(raw_pub_final)
        except (TypeError, ValueError):
            self._send_json(
                {"ok": False, "error": "publish_final_price_cny 须为数字"},
                400,
            )
            return
        if not math.isfinite(final_cny_override) or final_cny_override <= 0:
            self._send_json(
                {"ok": False, "error": "publish_final_price_cny 须为大于 0 的有限数"},
                400,
            )
            return
    if final_cny_override is not None and not apply_price:
        self._bad_request("传入了 publish_final_price_cny 时请同时将 apply_price 设为 true")
        return
    if apply_price:
        raw_po = p.get("publish_discount_pct")
        if raw_po is not None and not (isinstance(raw_po, str) and not str(raw_po).strip()):
            try:
                di = int(round(float(raw_po)))
            except (TypeError, ValueError):
                self._send_json(
                    {"ok": False, "error": "publish_discount_pct 须为 0–99 的整数"},
                    400,
                )
                return
            if di < 0 or di > 99:
                self._send_json(
                    {"ok": False, "error": "publish_discount_pct 须在 0–99 之间"},
                    400,
                )
                return
            discount_override = di

        if final_cny_override is not None:
            if price_percent_raw is not None:
                self._send_json(
                    {
                        "ok": False,
                        "error": "填写折后一口价时请勿同时填写百分比调整",
                    },
                    400,
                )
                return
            if price_fixed_raw is not None:
                self._send_json(
                    {
                        "ok": False,
                        "error": "填写折后一口价时请勿同时填写固定加减",
                    },
                    400,
                )
                return
            if price_mode in ("percent", "fixed"):
                self._send_json(
                    {
                        "ok": False,
                        "error": "填写折后一口价时请勿使用 price_mode / price_value",
                    },
                    400,
                )
                return
        else:
            # 兼容旧参数（radio 二选一）；可仅填 publish_discount_pct 统一重算划线不改最终价
            if price_percent_raw is None and price_fixed_raw is None:
                if discount_override is None:
                    if price_mode not in ("percent", "fixed"):
                        self._send_json({"ok": False, "error": "price_mode 须为 percent 或 fixed"}, 400)
                        return
                    try:
                        v = float(price_value_raw)
                    except (TypeError, ValueError):
                        self._send_json({"ok": False, "error": "price_value 无效"}, 400)
                        return
                    if not math.isfinite(v):
                        self._send_json({"ok": False, "error": "price_value 无效"}, 400)
                        return
                    if price_mode == "percent":
                        price_percent = v
                    else:
                        price_fixed_add = v
            else:
                if price_percent_raw is not None:
                    try:
                        price_percent = float(price_percent_raw)
                    except (TypeError, ValueError):
                        self._send_json({"ok": False, "error": "price_percent 无效"}, 400)
                        return
                    if not math.isfinite(price_percent):
                        self._send_json({"ok": False, "error": "price_percent 无效"}, 400)
                        return
                    if price_percent <= -100:
                        self._send_json({"ok": False, "error": "百分比调整不能 ≤ -100"}, 400)
                        return
                if price_fixed_raw is not None:
                    try:
                        price_fixed_add = float(price_fixed_raw)
                    except (TypeError, ValueError):
                        self._send_json({"ok": False, "error": "price_fixed_add 无效"}, 400)
                        return
                    if not math.isfinite(price_fixed_add):
                        self._send_json({"ok": False, "error": "price_fixed_add 无效"}, 400)
                        return
                if (
                    price_percent is None
                    and price_fixed_add is None
                    and discount_override is None
                ):
                    self._send_json({"ok": False, "error": "缺少价格调整参数"}, 400)
                    return

            if (
                price_percent is None
                and price_fixed_add is None
                and discount_override is None
            ):
                self._send_json(
                    {
                        "ok": False,
                        "error": "须填写百分比、固定加减或发布折扣(0–99)之一",
                    },
                    400,
                )
                return

    warehouse_id = None
    stock_amount = None
    warehouse_name = None
    if apply_stock:
        try:
            warehouse_id = int(p.get("warehouse_id"))
        except (TypeError, ValueError):
            self._send_json({"ok": False, "error": "warehouse_id 无效"}, 400)
            return
        if warehouse_id <= 0:
            self._send_json({"ok": False, "error": "请选择卖家仓库"}, 400)
            return
        try:
            stock_amount = int(p.get("stock_amount"))
        except (TypeError, ValueError):
            self._send_json({"ok": False, "error": "stock_amount 须为整数"}, 400)
            return
        if stock_amount < 1:
            self._send_json({"ok": False, "error": "库存数量须 ≥1"}, 400)
            return
        wn = p.get("warehouse_name")
        if wn is not None:
            warehouse_name = str(wn).strip()[:512] or None

    shops = wb_auth_db.list_user_shops(int(u["id"]))
    allowed = {str(s.get("seller_sid") or "").strip() for s in shops if s.get("seller_sid")}
    allowed.discard("")
    sid_to_shop_db_id: dict[str, int] = {}
    for s in shops:
        sid = str(s.get("seller_sid") or "").strip()
        if not sid:
            continue
        try:
            sid_to_shop_db_id[sid] = int(s.get("id") or 0)
        except (TypeError, ValueError):
            continue
    req_sid = str(p.get("seller_sid") or "").strip()
    sync_to_wb = bool(p.get("sync_to_wb"))
    # 仅在需要与店铺强绑定的动作（库存、同步 WB）时要求店铺上下文；
    # 纯本地批量改价按登录账号维度执行，不强制 seller_sid。
    need_shop_context = bool(apply_stock or sync_to_wb)
    claim_rows = {
        r["nm_id"]: r for r in wb_db.get_nm_claim_rows(nm_ids, auth_user_id=int(u["id"]))
    }
    for nmid in nm_ids:
        r = claim_rows.get(nmid)
        if not r:
            self._send_json({"ok": False, "error": f"nm_id={nmid} 不存在"}, 400)
            return
        st = int(r.get("claim_status") or 0)
        cs_row = str(r.get("claimed_seller_sid") or "").strip()
        if st in (1, 2):
            if need_shop_context and (not cs_row or cs_row not in allowed):
                self._send_json({"ok": False, "error": f"nm_id={nmid} 当前店铺无权操作"}, 403)
                return
        elif st == 0:
            if need_shop_context and (not req_sid or req_sid not in allowed):
                self._send_json(
                    {
                        "ok": False,
                        "error": "草稿商品批量处理时请在「我的采集」顶部选择已绑定的店铺（请求需带 seller_sid）",
                    },
                    400,
                )
                return
        else:
            self._send_json(
                {"ok": False, "error": f"nm_id={nmid} claim_status 无效"},
                400,
            )
            return

    if apply_stock:
        eff_sids: set[str] = set()
        for nmid in nm_ids:
            cr = claim_rows[nmid]
            st_row = int(cr.get("claim_status") or 0)
            cs_row = str(cr.get("claimed_seller_sid") or "").strip()
            eff = cs_row if cs_row else (req_sid if st_row == 0 else "")
            if not eff:
                self._send_json({"ok": False, "error": "批量保存计划库存无法解析店铺"}, 400)
                return
            eff_sids.add(eff)
        if len(eff_sids) != 1:
            self._send_json(
                {"ok": False, "error": "批量保存计划库存需所选商品为同一店铺"},
                400,
            )
            return

    rows_by_id = wb_db.get_collected_products_by_nm_ids(nm_ids, auth_user_id=int(u["id"]))
    for nmid in nm_ids:
        if nmid not in rows_by_id:
            self._send_json({"ok": False, "error": f"nm_id={nmid} 记录不存在"}, 400)
            return

    brand_name_final = ""
    wb_brand_id_use: int | None = None
    if apply_brand:
        if brand_mode not in ("clear", "set"):
            self._send_json({"ok": False, "error": "brand_mode 须为 clear 或 set"}, 400)
            return
        if brand_mode == "set":
            subjects_chk: set[int] = set()
            for nmid in nm_ids:
                row_chk = rows_by_id[nmid]
                sid_raw = row_chk.get("subject_id")
                try:
                    si = int(sid_raw) if sid_raw is not None and str(sid_raw).strip() != "" else 0
                except (TypeError, ValueError):
                    si = 0
                if si <= 0:
                    self._send_json(
                        {
                            "ok": False,
                            "error": f"nm_id={nmid} 未设置类目 subject_id，无法批量选择品牌",
                        },
                        400,
                    )
                    return
                subjects_chk.add(si)
            if len(subjects_chk) != 1:
                self._send_json(
                    {
                        "ok": False,
                        "error": "所选商品末级类目 subject_id 不一致，无法批量选择品牌（清空品牌不受此限制）",
                    },
                    400,
                )
                return
            if not brand_name_req:
                self._send_json(
                    {"ok": False, "error": "选择品牌时请在列表中选定品牌名称"},
                    400,
                )
                return
            brand_name_final = brand_name_req[:200]
            wb_brand_id_use = wb_db._normalize_mysql_bigint_brand_id(wb_brand_id_raw)

    rate = get_cny_rub_rate()
    try:
        rate_f = float(rate)
    except (TypeError, ValueError):
        rate_f = 11.5
    if rate_f <= 0:
        rate_f = 11.5

    dims_map: dict[int, dict] = {}
    if apply_package_dims:
        try:
            import wb_deepseek_package_dims as epd
        except ImportError as e:
            self._send_json({"ok": False, "error": str(e)}, 500)
            return
        try:
            ds_chunk = int(os.environ.get("WB_PACKAGE_DIMS_BATCH_CHUNK", "20"))
        except ValueError:
            ds_chunk = 20
        try:
            ds_tmo = float(os.environ.get("WB_PACKAGE_DIMS_BATCH_TIMEOUT", "120"))
        except ValueError:
            ds_tmo = 120.0
        dims_map, ds_err = epd.resolve_package_dims_with_subject_cache(
            nm_ids,
            rows_by_id,
            chunk_size=ds_chunk,
            timeout_per_chunk=ds_tmo,
        )
        if ds_err:
            self._send_json({"ok": False, "error": ds_err}, 400)
            return
        try:
            _wbweb_log_line(
                "[wbweb][batch-price-stock][package_dims] nm_selected="
                f"{len(nm_ids)} resolved={len(dims_map)} subject_cache=1"
            )
        except Exception:
            pass

    updates: list[tuple[int, dict]] = []
    # 单条校验失败时跳过（而非整个请求 400），继续处理其它条目；
    # 前端在完成回调里看 skipped 展示被跳过的原因，符合"个别不符合则忽略、其余继续加入"的诉求。
    skipped: list[dict] = []
    for nmid in nm_ids:
        row = rows_by_id[nmid]
        fields: dict = {}
        row_skip_reason: str | None = None
        if apply_price:
            old_sizes = row.get("sizes_json") if isinstance(row.get("sizes_json"), list) else []
            old_sample: list[dict] = []
            for i, s in enumerate(old_sizes[:3]):
                if not isinstance(s, dict):
                    continue
                pr_old = s.get("price") if isinstance(s.get("price"), dict) else {}
                old_sample.append(
                    {
                        "idx": i,
                        "publish_price_cny": s.get("publish_price_cny"),
                        "price_product": pr_old.get("product"),
                        "price_basic": pr_old.get("basic"),
                    }
                )
            if final_cny_override is not None:
                new_sizes, _patched, err = wb_collected_batch_price.apply_publish_final_cny_to_sizes_json(
                    row.get("sizes_json"),
                    final_cny_override,
                    discount_override=discount_override,
                )
            else:
                new_sizes, _patched, err = wb_collected_batch_price.apply_price_adjust_combo_to_sizes_json(
                    row.get("sizes_json"),
                    rate_f,
                    percent=price_percent,
                    fixed_add=price_fixed_add,
                    discount_override=discount_override,
                )
            if err:
                row_skip_reason = err
            else:
                new_sample: list[dict] = []
                for i, s in enumerate((new_sizes or [])[:3]):
                    if not isinstance(s, dict):
                        continue
                    pr_new = s.get("price") if isinstance(s.get("price"), dict) else {}
                    new_sample.append(
                        {
                            "idx": i,
                            "publish_price_cny": s.get("publish_price_cny"),
                            "price_product": pr_new.get("product"),
                            "price_basic": pr_new.get("basic"),
                        }
                    )
                print(
                    f"[wbweb][batch-price-stock][nmid={nmid}] old={old_sample} -> new={new_sample}",
                    flush=True,
                )
                fields["sizes_json"] = new_sizes
                fp = wb_collected_batch_price.first_price_from_sizes_json(new_sizes or [], rate=rate_f)
                if fp:
                    if fp.get("product") is not None:
                        fields["price_product"] = fp["product"]
                    if fp.get("basic") is not None:
                        fields["price_basic"] = fp["basic"]
        if row_skip_reason:
            skipped.append({"nm_id": nmid, "reason": row_skip_reason})
            continue
        if apply_stock:
            fields["pending_stock_amount"] = stock_amount
            fields["claimed_warehouse_id"] = warehouse_id
            fields["claimed_warehouse_name"] = warehouse_name
        if apply_package_dims:
            d = dims_map.get(nmid)
            if not d:
                skipped.append({"nm_id": nmid, "reason": "缺少包装估算结果"})
                continue
            fields["dim_length"] = d["dim_length"]
            fields["dim_width"] = d["dim_width"]
            fields["dim_height"] = d["dim_height"]
            fields["weight"] = d["weight"]
        if apply_brand:
            if brand_mode == "clear":
                fields["brand"] = ""
                fields["brand_id"] = None
            else:
                fields["brand"] = brand_name_final
                fields["brand_id"] = wb_brand_id_use
        if need_shop_context:
            cr = claim_rows[nmid]
            st_row = int(cr.get("claim_status") or 0)
            cs_row = str(cr.get("claimed_seller_sid") or "").strip()
            csid = cs_row if cs_row else (req_sid if st_row == 0 else "")
            shop_db_id = sid_to_shop_db_id.get(csid) if csid else None
            if not shop_db_id:
                skipped.append(
                    {
                        "nm_id": nmid,
                        "reason": "无法解析店铺数据库 id（请确认全局设置中已绑定该店铺）",
                    }
                )
                continue
            fields["vendor_code"] = wb_db.vendor_code_for_collect_product_row(shop_db_id, row, nmid)
        updates.append((nmid, fields))

    if not updates:
        # 全部条目都不符合条件；返回 400 并附上 skipped 明细，便于前端展示
        self._send_json(
            {
                "ok": False,
                "error": "全部商品均不满足条件，已跳过" + (f"：{len(skipped)} 条" if skipped else ""),
                "skipped": skipped,
                "applied": 0,
            },
            400,
        )
        return

    uid_int = int(u["id"])
    if sync_to_wb:
        for nmid in nm_ids:
            st = int(claim_rows[nmid].get("claim_status") or 0)
            if st != 2:
                self._send_json(
                    {
                        "ok": False,
                        "error": (
                            "sync_to_wb 仅适用于已发布商品（claim_status=2），"
                            f"nm_id={nmid} 不满足"
                        ),
                    },
                    400,
                )
                return
        n_ok = 0
        for nmid, flds in updates:
            ok_wb, err_wb = self._wb_sync_published_fields_then_local(uid_int, nmid, flds)
            if not ok_wb:
                self._send_json(
                    {
                        "ok": False,
                        "error": f"nm_id={nmid}: {err_wb}",
                        "wb_updated_before_fail": n_ok,
                    },
                    400,
                )
                return
            n_ok += 1
        print(
            f"[wbweb][batch-price-stock] sync_to_wb user_id={uid_int} wb_ok={n_ok} "
            f"nm_ids={nm_ids} apply_price={apply_price} apply_stock={apply_stock} "
            f"apply_package_dims={apply_package_dims} apply_brand={apply_brand}",
            flush=True,
        )
        self._send_json(
            {
                "ok": True,
                "message": f"已向 Wildberries 提交更新并成功写入本地 {n_ok} 条",
                "updated": n_ok,
                "sync_to_wb": True,
            }
        )
        return

    ok, msg, n_up = wb_db.batch_update_collected_products_local(updates, auth_user_id=int(u["id"]))
    if not ok:
        self._send_json({"ok": False, "error": msg}, 400)
        return

    # 清空品牌：抽样回读核验，便于排查“看似成功但未落库”的情况
    if apply_brand and brand_mode == "clear":
        try:
            sample_ids = [int(x) for x in nm_ids[:3] if int(x) > 0]
        except Exception:
            sample_ids = []
        if sample_ids:
            try:
                chk_rows = wb_db.get_collected_products_by_nm_ids(
                    sample_ids, auth_user_id=int(u["id"])
                )
                chk_out: list[dict] = []
                for sid in sample_ids:
                    rr = chk_rows.get(int(sid)) if isinstance(chk_rows, dict) else None
                    if not isinstance(rr, dict):
                        continue
                    chk_out.append(
                        {
                            "nm_id": int(sid),
                            "brand": str(rr.get("brand") or ""),
                            "brand_id": rr.get("brand_id"),
                        }
                    )
                print(
                    "[wbweb][batch-price-stock][brand_clear_verify] "
                    f"user_id={u.get('id')} updated={n_up} sample={chk_out}",
                    flush=True,
                )
            except Exception as e:
                print(
                    "[wbweb][batch-price-stock][brand_clear_verify] "
                    f"user_id={u.get('id')} verify_failed={e}",
                    flush=True,
                )

    print(
        f"[wbweb][batch-price-stock] user_id={u.get('id')} updated={n_up} nm_ids={nm_ids} "
        f"apply_price={apply_price} apply_stock={apply_stock} apply_package_dims={apply_package_dims} "
        f"apply_brand={apply_brand}",
        flush=True,
    )
    if apply_brand:
        print(
            f"[wbweb][batch-price-stock][brand] user_id={u.get('id')} "
            f"brand_mode={brand_mode!r} brand_name={(brand_name_final or '')!r} wb_brand_id={wb_brand_id_use!r} "
            f"nm_count={len(nm_ids)} updated={n_up}",
            flush=True,
        )
    # 带上 skipped 列表，让前端能展示"哪些条因不符合条件被忽略"——仍允许继续"加入列队"已成功条目
    msg = f"已批量更新 {n_up} 条（单事务）"
    if skipped:
        msg += f"；跳过 {len(skipped)} 条不符合条件的商品"
    applied_nm_ids = [nm for nm, _ in updates]
    self._send_json({
        "ok": True,
        "message": msg,
        "updated": n_up,
        "applied": len(applied_nm_ids),
        "applied_nm_ids": applied_nm_ids,
        "skipped": skipped,
    })


def handle_collected_products_publish(handler) -> None:
    # 保持原实现不变：通过 self 别名复用原代码
    self = handler
    import wbweb.api_server as api

    WEB_ROOT = api.WEB_ROOT
    _wbweb_log_line = api._wbweb_log_line

    if not self._ensure_login():
        return
    import wb_auth_db
    import wb_db
    import wb_publish_service

    u = self._get_auth_user()
    p = self._read_json_body()
    nm_ids = p.get("nm_ids")
    if not isinstance(nm_ids, list):
        nm_ids = []
    push_to_wb = p.get("push_to_wb")
    if push_to_wb is None:
        push_to_wb = True
    upload_media = p.get("upload_media")
    if upload_media is None:
        upload_media = True
    try:
        max_media = int(p.get("max_media") or 15)
    except (TypeError, ValueError):
        max_media = 15
    max_media = max(1, min(30, max_media))

    ids: list[int] = []
    for x in nm_ids:
        try:
            ids.append(int(x))
        except (TypeError, ValueError):
            continue
    ids = list(dict.fromkeys(ids))
    _mp = p.get("merge_publish") or p.get("mergePublish") or p.get("combined_release")
    print(
        f"[wbweb][publish] 收到请求 user_id={u.get('id')} nm_ids={ids} push_to_wb={push_to_wb} "
        f"upload_media={upload_media} max_media={max_media} merge_publish_hint={_mp!r}",
        flush=True,
    )
    if not ids:
        print("[wbweb][publish] 拒绝: 未选择商品", flush=True)
        self._bad_request("请选择要发布的商品")
        return
    shops = wb_auth_db.list_user_shops(int(u["id"]))
    allowed = {str(s.get("seller_sid") or "").strip() for s in shops if s.get("seller_sid")}
    claim_rows = {r["nm_id"]: r for r in wb_db.get_nm_claim_rows(ids, auth_user_id=int(u["id"]))}
    body_sid = p.get("seller_sid") if isinstance(p, dict) else None
    body_sid = (str(body_sid).strip()[:128] if body_sid is not None else "") or ""
    pub_rec_wh_id: int | None = None
    pub_rec_wh_name: str | None = None
    pub_rec_ps: int | None = None

    def _row_edited_at_set(r: dict) -> bool:
        v = r.get("edited_at")
        if v is None:
            return False
        if hasattr(v, "strftime"):
            return True
        return bool(str(v).strip())

    need_auto_claim: list[int] = []
    uid_i = int(u["id"])
    for nmid in ids:
        r = claim_rows.get(nmid)
        if not r:
            print(f"[wbweb][publish] 拒绝: nm_id={nmid} 不存在", flush=True)
            self._bad_request(f"商品 nm_id={nmid} 不存在")
            return
        if not _row_edited_at_set(r):
            print(f"[wbweb][publish] 拒绝: nm_id={nmid} 未编辑", flush=True)
            self._bad_request(f"nm_id={nmid} 尚未编辑，请先在编辑页保存后再发布")
            return
        cs_st = int(r.get("claim_status") or 0)
        if cs_st == 2:
            tgt_sid = body_sid if body_sid else str(r.get("claimed_seller_sid") or "").strip()
            if not tgt_sid or tgt_sid not in allowed:
                print(f"[wbweb][publish] 拒绝: nm_id={nmid} 已发布需指定店铺", flush=True)
                self._bad_request(
                    f"nm_id={nmid} 已发布过，请在下拉中选择要发布的店铺；同一店铺不可重复发布，可换绑其他店铺再发"
                )
                return
            if wb_db.collected_shop_already_published(uid_i, nmid, tgt_sid):
                print(f"[wbweb][publish] 拒绝: nm_id={nmid} 店铺已发布过 sid={tgt_sid!r}", flush=True)
                self._bad_request(f"nm_id={nmid}：店铺 {tgt_sid} 已发布过该商品，不可重复发布")
                return
            continue
        if cs_st == 0:
            need_auto_claim.append(nmid)
        elif cs_st in (1, 3):
            if body_sid and body_sid in allowed:
                cur_sid = str(r.get("claimed_seller_sid") or "").strip()
                if cur_sid != body_sid:
                    ok_sw, msg_sw = wb_db.update_user_item_claimed_seller_sid(uid_i, nmid, body_sid)
                    if not ok_sw:
                        self._bad_request(f"nm_id={nmid} 切换店铺失败：{msg_sw}")
                        return
        elif cs_st not in (0, 1, 2, 3):
            self._bad_request(f"nm_id={nmid} 状态异常")
            return

    claim_rows = {r["nm_id"]: r for r in wb_db.get_nm_claim_rows(ids, auth_user_id=uid_i)}

    if need_auto_claim:
        if not body_sid or body_sid not in allowed:
            print(f"[wbweb][publish] 拒绝: 需绑定店铺 seller_sid，body_sid={body_sid!r}", flush=True)
            self._send_json(
                {"ok": False, "error": "请在发布请求中指定 seller_sid（发布弹窗内选择要发布到的店铺）"},
                400,
            )
            return
        wid_ac = p.get("warehouse_id") if isinstance(p, dict) else None
        wname_ac = p.get("warehouse_name") if isinstance(p, dict) else None
        try:
            wid_i = int(wid_ac) if wid_ac is not None and str(wid_ac).strip() != "" else None
        except (TypeError, ValueError):
            wid_i = None
        wn_s = (str(wname_ac).strip()[:512] if wname_ac is not None else "") or ""
        ok_c, msg_c, n_c = wb_db.claim_collected_products(
            need_auto_claim,
            body_sid,
            warehouse_id=wid_i,
            warehouse_name=wn_s or None,
            auth_user_id=int(u["id"]),
        )
        if not ok_c or n_c < len(need_auto_claim):
            print(f"[wbweb][publish] 自动关联店铺失败: {msg_c} n={n_c}", flush=True)
            self._send_json({"ok": False, "error": msg_c or "发布前自动关联店铺失败"}, 400)
            return
        claim_rows = {r["nm_id"]: r for r in wb_db.get_nm_claim_rows(ids, auth_user_id=int(u["id"]))}

    for nmid in ids:
        r = claim_rows.get(nmid)
        cs_st = int(r.get("claim_status") or 0) if r else -1
        if cs_st == 2:
            tgt_sid = body_sid if body_sid else str(r.get("claimed_seller_sid") or "").strip()
            if tgt_sid and str(r.get("claimed_seller_sid") or "").strip() != tgt_sid:
                ok_sw, msg_sw = wb_db.update_user_item_claimed_seller_sid(uid_i, nmid, tgt_sid)
                if not ok_sw:
                    self._send_json({"ok": False, "error": f"nm_id={nmid} 切换发布店铺失败：{msg_sw}"}, 400)
                    return

    claim_rows = {r["nm_id"]: r for r in wb_db.get_nm_claim_rows(ids, auth_user_id=int(u["id"]))}

    for nmid in ids:
        r = claim_rows.get(nmid)
        if not r:
            self._send_json({"ok": False, "error": f"商品 nm_id={nmid} 不存在"}, 400)
            return
        cs_st = int(r.get("claim_status") or 0)
        if cs_st not in (1, 2, 3):
            print(f"[wbweb][publish] 拒绝: nm_id={nmid} claim_status 非法", flush=True)
            self._send_json(
                {
                    "ok": False,
                    "error": f"nm_id={nmid} 须为已编辑且已指定发布店铺，或已发布（换店追加），或发布失败后重试",
                },
                400,
            )
            return
        cs = r.get("claimed_seller_sid") or ""
        if not cs or cs not in allowed:
            print(f"[wbweb][publish] 拒绝: nm_id={nmid} 店铺无权 sid={cs!r}", flush=True)
            self._send_json({"ok": False, "error": f"nm_id={nmid} 的绑定店铺无权操作"}, 403)
            return
        if wb_db.collected_shop_already_published(uid_i, nmid, str(cs).strip()):
            self._send_json({"ok": False, "error": f"nm_id={nmid}：店铺 {cs} 已发布过该商品，不可重复发布"}, 400)
            return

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
        # Qt WebEngine 场景下偶发 input 值丢失；发布时缺库存数量默认按 1 处理，避免无提示 400。
        if pub_ps_i is None or pub_ps_i < 1:
            pub_ps_i = 1
            _wbweb_log_line(
                f"[wbweb][publish] pending_stock_amount 缺失/非法，已回退为 1; "
                f"user_id={uid_i} nm_ids={ids} seller_sid={body_sid or ''} warehouse_id={pub_wh_id}"
            )
        pub_rec_wh_id = pub_wh_id
        pub_rec_wh_name = pub_wh_name
        pub_rec_ps = pub_ps_i
        for nmid_w in ids:
            ok_w, msg_w = wb_db.update_collected_product_local(
                nmid_w,
                {
                    "claimed_warehouse_id": pub_wh_id,
                    "claimed_warehouse_name": pub_wh_name,
                    "pending_stock_amount": pub_ps_i,
                },
                auth_user_id=uid_i,
            )
            if not ok_w:
                self._send_json({"ok": False, "error": f"nm_id={nmid_w}：发布前写入仓库/库存失败：{msg_w}"}, 400)
                return
        claim_rows = {r["nm_id"]: r for r in wb_db.get_nm_claim_rows(ids, auth_user_id=int(u["id"]))}

    if not push_to_wb:
        recs_lc = []
        for nmid in ids:
            rr = claim_rows.get(nmid)
            if not rr:
                continue
            sid_lc = str(rr.get("claimed_seller_sid") or "").strip()
            pnm = rr.get("publish_seller_nm_id")
            try:
                snm = int(pnm) if pnm is not None and str(pnm).strip() != "" else None
            except (TypeError, ValueError):
                snm = None
            if snm is not None and snm <= 0:
                snm = None
            recs_lc.append((nmid, sid_lc, snm, pub_rec_wh_id, pub_rec_wh_name, pub_rec_ps))
        ok, msg, n = wb_db.finalize_collected_publish_shop_records(uid_i, recs_lc)
        if not ok:
            print(f"[wbweb][publish] 仅本地标记失败: {msg}", flush=True)
            self._send_json({"ok": False, "error": msg}, 400)
            return
        print(f"[wbweb][publish] 仅本地标记成功 updated={n}（未调 WB）", flush=True)
        self._send_json({"ok": True, "message": f"已标记发布 {n} 条（未调用 WB API）", "updated": n})
        return

    try:
        import publish_log_buffer as _publish_ring

        _publish_ring.clear()
    except ImportError:
        pass

    rows_ordered: list[dict] = []
    uid_pub = int(u["id"])

    def _mark_publish_failed_items(nm_ids_to_mark: list[int], reason: str) -> None:
        targets: list[int] = []
        for _x in nm_ids_to_mark or []:
            try:
                _n = int(_x)
            except (TypeError, ValueError):
                continue
            if _n > 0:
                targets.append(_n)
        targets = list(dict.fromkeys(targets))
        if not targets:
            return
        rs = (reason or "").strip()[:1000] or "发布失败"
        recs_m = [(t, rs) for t in targets]
        ok_rb, msg_rb, n_rb = wb_db.mark_collected_publish_failed(recs_m, auth_user_id=uid_pub)
        if ok_rb:
            print(
                f"[wbweb][publish] 已标发布失败 claim_status=3 n={n_rb} nm_ids={targets} reason={rs[:300]}",
                flush=True,
            )
        else:
            print(
                f"[wbweb][publish] 标发布失败写入库失败 nm_ids={targets} err={msg_rb} reason={rs[:300]}",
                flush=True,
            )

    def _backfill_vendor_code_for_publish_row(row: dict, nmid: int, seller_sid: str) -> None:
        """
        与 /api/collected-product/save 的 touch_vendor 一致：仅认平台格式卖家编码；
        若库中为空或非平台格式（例如仍为 WB 采集原文），按店铺表 id + 创建日 + nm_id 生成并写回，
        避免「已保存编辑但从未走批量价库保存」时发布报卖家编码未就绪。
        """
        try:
            nm = int(nmid)
        except (TypeError, ValueError):
            return
        vc_raw = row.get("vendor_code")
        vc = str(vc_raw).strip() if vc_raw is not None else ""
        if vc and wb_db.is_platform_vendor_code(vc, nm):
            return
        sid = (seller_sid or "").strip()
        if not sid:
            return
        shop_db_id = wb_auth_db.get_shop_db_id_for_user_sid(uid_pub, sid)
        if not shop_db_id:
            return
        new_vc = wb_db.vendor_code_for_collect_product_row(int(shop_db_id), row, nm)
        if not new_vc:
            return
        row["vendor_code"] = new_vc
        ok_u, msg_u = wb_db.update_collected_product_local(nm, {"vendor_code": new_vc}, auth_user_id=uid_pub)
        if ok_u:
            print(f"[wbweb][publish] 补写卖家编码 nm_id={nm} vendor_code={new_vc!r}", flush=True)
        else:
            print(f"[wbweb][publish] 补写卖家编码入库失败 nm_id={nm}: {msg_u}", flush=True)

    for nmid in ids:
        row_m = wb_db.get_collected_product(nmid, auth_user_id=uid_pub)
        if not row_m:
            print(f"[wbweb][publish] 拒绝: nm_id={nmid} 数据库无记录", flush=True)
            self._send_json({"ok": False, "error": f"nm_id={nmid} 记录不存在"}, 400)
            return
        rows_ordered.append(row_m)

    for idx, nmid in enumerate(ids):
        crp = claim_rows.get(nmid)
        sid_p = str((crp or {}).get("claimed_seller_sid") or "").strip()
        _backfill_vendor_code_for_publish_row(rows_ordered[idx], nmid, sid_p)

    def _json_truthy(v) -> bool:
        if v is True or v == 1:
            return True
        if isinstance(v, str) and v.strip().lower() in ("1", "true", "yes", "on"):
            return True
        return False

    merge_publish = _json_truthy(p.get("merge_publish")) or _json_truthy(p.get("mergePublish")) or _json_truthy(
        p.get("combined_release")
    )

    def _collected_merge_partition_groups(ids_list: list[int], rows_list: list[dict]) -> list[tuple[list[int], list[dict]]]:
        """
        按上家 (imt_id, subject_id) 分组；缺 imt 或缺 subject 的行各自单独成组，避免误捆。
        组内顺序与勾选顺序（ids_list）一致。
        """
        from collections import OrderedDict

        buckets: OrderedDict[tuple, list[tuple[int, int, dict]]] = OrderedDict()
        for idx, nmid in enumerate(ids_list):
            row = rows_list[idx]
            im_raw = row.get("imt_id")
            su_raw = row.get("subject_id")
            try:
                im_i = int(im_raw) if im_raw is not None and str(im_raw).strip() != "" else None
            except (TypeError, ValueError):
                im_i = None
            try:
                su_i = int(su_raw) if su_raw is not None and str(su_raw).strip() != "" else None
            except (TypeError, ValueError):
                su_i = None
            if im_i is None:
                gkey = ("__singleton__", int(nmid))
            elif su_i is None:
                gkey = ("__imt_only__", im_i, int(nmid))
            else:
                gkey = ("__grp__", im_i, su_i)
            if gkey not in buckets:
                buckets[gkey] = []
            buckets[gkey].append((idx, int(nmid), row))
        out: list[tuple[list[int], list[dict]]] = []
        for _k, members in sorted(buckets.items(), key=lambda kv: min(t[0] for t in kv[1])):
            members_sorted = sorted(members, key=lambda t: t[0])
            ns = [t[1] for t in members_sorted]
            rs = [t[2] for t in members_sorted]
            out.append((ns, rs))
        return out

    _part_groups = _collected_merge_partition_groups(ids, rows_ordered)
    _has_mergeable_group = any(len(ns) >= 2 for ns, _ in _part_groups)

    use_merge_upload = merge_publish and len(ids) >= 2 and _has_mergeable_group
    auto_merge_batch = False
    if not use_merge_upload and len(ids) >= 2:
        first_imt: int | None = None
        first_sub: int | None = None
        same_imt = True
        same_sub = True
        all_fresh_nm = True
        for rr in rows_ordered:
            im = rr.get("imt_id")
            if im is None or str(im).strip() == "":
                same_imt = False
                break
            try:
                im_i = int(im)
            except (TypeError, ValueError):
                same_imt = False
                break
            if first_imt is None:
                first_imt = im_i
            elif im_i != first_imt:
                same_imt = False
                break
            ps = rr.get("publish_seller_nm_id")
            if ps is not None and str(ps).strip() != "":
                try:
                    if int(ps) > 0:
                        all_fresh_nm = False
                        break
                except (TypeError, ValueError):
                    pass
            su = rr.get("subject_id")
            if su is None:
                same_sub = False
                break
            try:
                s_i = int(su)
            except (TypeError, ValueError):
                same_sub = False
                break
            if first_sub is None:
                first_sub = s_i
            elif s_i != first_sub:
                same_sub = False
                break
        if same_imt and same_sub and all_fresh_nm and first_imt is not None and first_sub is not None:
            use_merge_upload = True
            auto_merge_batch = True
            print(
                "[wbweb][publish] 批量发布→自动合并：勾选多条同 imt、同 subject、"
                "且均无 publish_seller_nm_id，改为一次 cards/upload（避免逐条挂接到旧卡）",
                flush=True,
            )

    # 调用 WB 发布并在成功后 finalize 库记录（不可再递归 api_server._handle_collected_products_publish）。
    web_root = WEB_ROOT
    uid_pub = int(u["id"])
    r0 = claim_rows.get(ids[0]) or {}
    sid0 = str(r0.get("claimed_seller_sid") or "").strip()
    token = wb_auth_db.get_wb_api_token_for_shop(uid_pub, sid0)
    if not token:
        self._send_json({"ok": False, "error": f"店铺 {sid0!r} 未配置 WB API Token，请在 Web 全局设置绑定"}, 400)
        return

    try:
        import publish_log_buffer as _publish_ring

        _publish_ring.clear()
    except Exception:
        pass

    def _details_to_finalize_recs(details: list[dict]) -> list[tuple]:
        recs: list[tuple] = []
        by_nm: dict[int, dict] = {}
        for d in details or []:
            if not isinstance(d, dict):
                continue
            try:
                nn = int(d.get("nm_id") or 0)
            except (TypeError, ValueError):
                continue
            if nn > 0:
                by_nm[nn] = d
        for nmid in ids:
            d = by_nm.get(nmid)
            cr = claim_rows.get(nmid) or {}
            if not d or not d.get("row_ok"):
                continue
            snm = d.get("seller_nm_id")
            if snm is None:
                snm = d.get("new_nm_id")
            try:
                snm_i = int(snm) if snm is not None and str(snm).strip() != "" else None
            except (TypeError, ValueError):
                snm_i = None
            if snm_i is not None and snm_i <= 0:
                snm_i = None
            sid_r = str(cr.get("claimed_seller_sid") or "").strip()
            if sid_r and snm_i:
                recs.append((nmid, sid_r, snm_i, pub_rec_wh_id, pub_rec_wh_name, pub_rec_ps))
        return recs

    def _send_publish_json(wb_details: list[dict], merged_top: dict | None, *, http_ok: bool) -> None:
        published_nm_ids: list[int] = []
        failed_nm_ids: list[int] = []
        for d in wb_details or []:
            if not isinstance(d, dict):
                continue
            try:
                nn = int(d.get("nm_id") or 0)
            except (TypeError, ValueError):
                continue
            if nn <= 0:
                continue
            if d.get("row_ok") is True:
                published_nm_ids.append(nn)
            else:
                failed_nm_ids.append(nn)
        msg = (merged_top or {}).get("error") if merged_top else ""
        if (merged_top or {}).get("ok") and published_nm_ids:
            msg = (merged_top or {}).get("partial_summary") or f"已发布 {len(published_nm_ids)} 条"
        elif published_nm_ids and failed_nm_ids:
            msg = f"部分成功：{len(published_nm_ids)} 条 OK，{len(failed_nm_ids)} 条失败"
        elif published_nm_ids:
            msg = f"已发布 {len(published_nm_ids)} 条"
        elif failed_nm_ids:
            msg = (merged_top or {}).get("error") or "发布失败"
        else:
            msg = msg or "发布结束"
        body: dict = {
            "ok": http_ok,
            "message": msg[:2000],
            "wb_details": wb_details,
            "published_nm_ids": published_nm_ids,
            "failed_nm_ids": failed_nm_ids,
        }
        if auto_merge_batch:
            body["auto_merge_from_batch"] = True
        if merged_top:
            for k in ("partial", "partial_summary", "merge_row_success_count", "merge_row_fail_count"):
                if k in merged_top:
                    body[k] = merged_top[k]
        self._send_json(body, 200 if http_ok else 400)

    if use_merge_upload and len(rows_ordered) >= 2:
        merged_top = wb_publish_service.publish_merged_collected_rows_to_wb(
            token,
            rows_ordered,
            web_root,
            upload_media=upload_media,
            max_media=max_media,
        )
        wb_details = merged_top.get("wb_details") or []
        if not isinstance(wb_details, list):
            wb_details = []
        recs = _details_to_finalize_recs(wb_details)
        if recs:
            ok_f, msg_f, n_f = wb_db.finalize_collected_publish_shop_records(uid_pub, recs)
            if not ok_f:
                print(f"[wbweb][publish] finalize 失败: {msg_f}", flush=True)
        http_ok = bool(merged_top.get("ok"))
        _send_publish_json(wb_details, merged_top, http_ok=http_ok)
        return

    wb_details_seq: list[dict] = []
    merged_dummy: dict = {"ok": True, "error": ""}
    for idx, nmid in enumerate(ids):
        row_m = rows_ordered[idx]
        cr = claim_rows.get(nmid) or {}
        sid_r = str(cr.get("claimed_seller_sid") or "").strip()
        tok = wb_auth_db.get_wb_api_token_for_shop(uid_pub, sid_r) if sid_r else token
        if not tok:
            tok = token
        pr = wb_publish_service.publish_collected_row_to_wb(
            tok,
            row_m,
            web_root,
            upload_media=upload_media,
            max_media=max_media,
        )
        try:
            src_nm = int(nmid)
        except (TypeError, ValueError):
            src_nm = 0
        one: dict = {
            "nm_id": src_nm,
            "vendor_code": pr.get("vendor_code") or "",
            "seller_nm_id": pr.get("new_nm_id"),
            "row_ok": bool(pr.get("ok")),
            "row_error": (pr.get("error") or "")[:800],
            "media_ok": pr.get("media_ok"),
            "media_log": (pr.get("media_log") or "")[:2000],
            "prices_discount_ok": pr.get("prices_discount_ok"),
            "prices_discount_log": (pr.get("prices_discount_log") or "")[:500],
            "pending_stock_ok": pr.get("pending_stock_ok"),
            "pending_stock_log": (pr.get("pending_stock_log") or "")[:500],
        }
        wb_details_seq.append(one)

    recs2 = _details_to_finalize_recs(wb_details_seq)
    if recs2:
        ok_f2, msg_f2, _n2 = wb_db.finalize_collected_publish_shop_records(uid_pub, recs2)
        if not ok_f2:
            print(f"[wbweb][publish] finalize 失败: {msg_f2}", flush=True)
            merged_dummy["ok"] = False
            merged_dummy["error"] = msg_f2
    ok_any = any(bool(x.get("row_ok")) for x in wb_details_seq)
    merged_dummy["ok"] = ok_any
    if not ok_any and wb_details_seq:
        merged_dummy["error"] = wb_details_seq[0].get("row_error") or "发布失败"
    _send_publish_json(wb_details_seq, merged_dummy, http_ok=ok_any)

