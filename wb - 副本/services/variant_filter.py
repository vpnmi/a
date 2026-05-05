# -*- coding: utf-8 -*-
"""同款 nm 列表按主商品 imt_id（card.json）过滤。"""

from concurrent.futures import ThreadPoolExecutor, as_completed

from .card_fetch import v4_parallel_max_workers
from .card_map import card_imt_group_id


def filter_nm_ids_by_primary_root(
    primary_nm: str,
    raw_ids: list,
    *,
    detail_primary_root: object = None,
) -> list[str]:
    """
    只保留与主商品相同「同款组」的 nm（用各 nm 的 card.json imt_id 比对，主 nm 始终保留）。
    detail_primary_root 为 None 时不过滤（与首包未写入 primary_root 行为一致）。
    非主 nm 并行拉 card.json 取 imt_id。
    """
    primary_nm = str(primary_nm).strip()
    base = detail_primary_root
    seen: set[str] = set()
    raw_list: list[str] = []
    for x in raw_ids or []:
        s = str(x).strip()
        if not s.isdigit() or s in seen:
            continue
        seen.add(s)
        raw_list.append(s)
    if primary_nm not in seen:
        seen.add(primary_nm)
        raw_list.insert(0, primary_nm)
    else:
        raw_list = [primary_nm] + [x for x in raw_list if x != primary_nm]
    if base is None:
        return raw_list
    try:
        base_int = int(base)
    except (TypeError, ValueError):
        return raw_list
    to_check = [s for s in raw_list if s != primary_nm]
    root_map: dict[str, object] = {}
    if to_check:
        workers = v4_parallel_max_workers(len(to_check))

        def _root_job(sid: str):
            return sid, card_imt_group_id(sid)

        with ThreadPoolExecutor(max_workers=workers) as ex:
            futs = [ex.submit(_root_job, s) for s in to_check]
            for fut in as_completed(futs):
                sid, r = fut.result()
                root_map[sid] = r
    kept: list[str] = [primary_nm]
    for s in raw_list:
        if s == primary_nm:
            continue
        r = root_map.get(s)
        if r is None:
            print(
                f"[WB 同款全部SKU] imt 校验：nm={s} 未取到 imt_id（card），保留以免误删同款",
                flush=True,
            )
            kept.append(s)
            continue
        try:
            ri = int(r)
        except (TypeError, ValueError):
            print(
                f"[WB 同款全部SKU] imt 校验：nm={s} imt_id 异常，保留",
                flush=True,
            )
            kept.append(s)
            continue
        if ri == base_int:
            kept.append(s)
        else:
            print(
                f"[WB 同款全部SKU] imt 过滤：剔除 nm={s}（imt={ri} ≠ 主商品 imt={base_int}）",
                flush=True,
            )
    if len(kept) < len(raw_list):
        print(
            f"[WB 同款全部SKU] imt 过滤后 nm 列表: {kept}（原 {len(raw_list)} 个）",
            flush=True,
        )
    return kept
