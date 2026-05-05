# -*- coding: utf-8 -*-
"""单次 card 入库 worker 各阶段耗时日志（毫秒）。"""


def log_card_worker_timing(nm_id: str, timing_ms: dict | None) -> None:
    if not isinstance(timing_ms, dict):
        return
    cj = float(timing_ms.get("card_json_ms") or 0)
    att = int(timing_ms.get("card_attempts") or 0)
    c1 = "缓存命中" if timing_ms.get("card_cached") else f"HTTP试{att}次"
    print(
        f"[WB card] nm={nm_id} 耗时(ms): "
        f"拉card.json({c1})={cj:.0f} | "
        f"映射product={float(timing_ms.get('map_product_ms') or 0):.0f} | "
        f"主图URL列表={float(timing_ms.get('resolve_images_ms') or 0):.0f} | "
        f"写库={float(timing_ms.get('save_db_ms') or 0):.0f} | "
        f"同款nm解析={float(timing_ms.get('variant_extract_ms') or 0):.0f} | "
        f"合计={float(timing_ms.get('total_ms') or 0):.0f}",
        flush=True,
    )
