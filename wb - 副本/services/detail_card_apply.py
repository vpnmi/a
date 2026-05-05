# -*- coding: utf-8 -*-
"""商详 card worker 结果在主线程的应用：日志、同款队列、排队特征抽取（无 Qt）。"""

from dataclasses import dataclass
from typing import Any, Callable

from .card_worker_timing import log_card_worker_timing


@dataclass
class DetailApplyCallbacks:
    run_next_in_queue: Callable[[], None]
    set_detail_primary_root: Callable[[Any], None]
    set_detail_nm_queue: Callable[[list], None]
    start_parallel_variant_fetch: Callable[[list], None]
    status_bar_show: Callable[[str, int], None]
    enqueue_specs_extract: Callable[[str], None]


def _discover_continuation(
    all_skus_first_json_discover: bool,
    payload: dict,
    cbs: DetailApplyCallbacks,
) -> bool:
    """
    处理「含同款全部 SKU」下 discover_variant / 无多 nm 分支。
    返回 True 表示已处理完毕且调用方应直接 return（不再 run_next）。
    """
    if not all_skus_first_json_discover:
        return False
    if payload.get("primary_root") is not None:
        cbs.set_detail_primary_root(payload.get("primary_root"))
    dv = payload.get("discover_variant")
    if dv:
        rest = dv["rest"]
        variant_nms = dv["variant_nms"]
        cbs.set_detail_nm_queue(rest)
        print(
            f"[WB 同款全部SKU] card.json 已解析到 {len(variant_nms)} 个 nmID: {variant_nms}",
            flush=True,
        )
        if rest:
            cbs.start_parallel_variant_fetch(rest)
        else:
            print("[WB 同款全部SKU] 本商品全部 SKU 已拉取完毕", flush=True)
            cbs.set_detail_nm_queue([])
        return True
    print(
        "[WB 同款全部SKU] card.json 未列出其它 nm（或 card 拉取失败），"
        "仅保留当前规格（无 HTML/DOM 兜底）",
        flush=True,
    )
    cbs.status_bar_show("同款全部SKU：card.json 无多规格列表，已结束", 10000)
    return False


def apply_detail_worker_payload(
    nm_id: str,
    all_skus_first_json_discover: bool,
    payload: dict,
    cbs: DetailApplyCallbacks,
) -> None:
    """主线程：打印日志、排队商详参数、继续同款队列或下一 nm。"""
    action = payload.get("action")
    if action == "exception":
        print(f"[WB card] nm={nm_id} worker 异常: {payload.get('err')}")
        cbs.run_next_in_queue()
        return
    if action == "no_products":
        print(f"[WB card] nm={nm_id} 拉取失败:")
        print(payload.get("snippet"))
        log_card_worker_timing(nm_id, payload.get("timing_ms"))
        cbs.run_next_in_queue()
        return
    if action == "parse_error":
        print(f"[WB card] nm={nm_id} 解析失败 ({payload.get('err')}):")
        print(payload.get("snippet"))
        log_card_worker_timing(nm_id, payload.get("timing_ms"))
        cbs.run_next_in_queue()
        return
    if action == "skip_no_price":
        print(
            f"[WB card] nm={nm_id} 无有效价格，已忽略采集入库（未解析多图、未写库）",
            flush=True,
        )
        if payload.get("title"):
            print(f"  标题: {payload['title'][:200]}", flush=True)
        log_card_worker_timing(nm_id, payload.get("timing_ms"))
        if _discover_continuation(all_skus_first_json_discover, payload, cbs):
            return
        cbs.run_next_in_queue()
        return
    if action != "saved":
        print(f"[WB card] nm={nm_id} 未知 payload: {payload}")
        log_card_worker_timing(nm_id, payload.get("timing_ms"))
        cbs.run_next_in_queue()
        return

    p = payload["p"]
    log_lines = payload["log_lines"]
    main_image = log_lines["main_image"]
    all_images = log_lines["all_images"]
    basic = log_lines["basic"]
    product_price = log_lines["product_price"]
    sizes_list = payload.get("sizes_list") or []

    print(f"[WB card] nm={nm_id} 全量（card.json → 库表）:")
    print(f"  标题: {log_lines['title']}")
    print(f"  主图: {main_image}")
    if len(all_images) > 1:
        print(f"  主图共 {len(all_images)} 张:")
        for i, u in enumerate(all_images, 1):
            print(f"    图{i}: {u}")
    print(f"  价格: basic={basic} product={product_price}")
    print(
        f"  类目: subjectId={log_lines.get('subjectId')} "
        f"subjectParentId={log_lines.get('subjectParentId')} entity={log_lines.get('entity')}"
    )
    print(f"  规格/属性: {log_lines['specs']}")
    if p.get("brand"):
        print(f"  品牌: {p.get('brand')} (brandId={p.get('brandId')})")
    if p.get("volume") is not None or p.get("weight") is not None:
        print(f"  体积/重量: volume={p.get('volume')} weight={p.get('weight')}")
    print(f"  card.json 长度: {log_lines['raw_len']} 字符")
    _has_title = bool(p.get("name"))
    _has_images = bool(main_image) or len(all_images) > 0
    _has_price = basic is not None or product_price is not None
    _has_subject = p.get("subjectId") is not None
    _has_sizes = len(sizes_list) > 0
    _has_brand = bool(p.get("brand") or p.get("brandId"))
    _has_desc = bool(p.get("description") or p.get("compositions"))
    print("  --- 采集要件检查（发布到 WB 本平台） ---")
    print(f"  [OK] 标题(name): {'有' if _has_title else '缺'}")
    print(f"  [OK] 主图(多张URL): {'有' if _has_images else '缺'}")
    print(f"  [OK] 价格(basic/product): {'有' if _has_price else '缺'}")
    print(f"  [OK] 类目(subjectId/subjectParentId): {'有' if _has_subject else '缺'}")
    print(f"  [OK] 规格(sizes): {'有' if _has_sizes else '缺'}")
    print(
        f"  [{'OK' if _has_brand else '--'}] 品牌(brand/brandId): "
        f"{'有' if _has_brand else '缺(可能需自填)'}"
    )
    print(
        f"  [{'OK' if _has_desc else '--'}] 商品描述(description): "
        f"{'有' if _has_desc else '缺(发布时可能需自填或另接口)'}"
    )
    print("  (发布时货号 vendorCode 一般自填，类目属性需按 subjectId 查接口 charcs)")
    log_card_worker_timing(nm_id, payload.get("timing_ms"))

    if payload.get("skipped_incomplete"):
        print(
            f"[WB card] nm={nm_id} 无有效价格，已忽略入库（不写数据库）",
            flush=True,
        )
    elif payload.get("db_err"):
        print(f"[WB card] 写入数据库失败: {payload['db_err']}", flush=True)
    else:
        cbs.enqueue_specs_extract(str(payload["pid"]))

    if _discover_continuation(all_skus_first_json_discover, payload, cbs):
        return
    cbs.run_next_in_queue()
