# -*- coding: utf-8 -*-
"""
WB cards/upload dimensions shape 探测器：用你自己 token 反复打不同 payload 形态，
让 WB 的真实 errorText 直接告诉我们哪种结构能过。

用法（PowerShell，在项目根 wb/ 目录下）：
    cd C:\\Users\\li\\Desktop\\curosr\\wb
    python -m scripts.test_dimensions_shapes \
        --seller-sid 16f89c11-5bb4-47e7-b43d-fa383d0f66ae \
        --subject-id 777 \
        --uid 2

可选：
    --uid           当前账号 user_id（不传则用 wb_auth_db.resolve_wb_sync_user_id 兜底）
    --token         直接传 token（绕过 DB 取 token；二选一）
    --seller-sid    必填（DB 取 token 用）
    --subject-id    要用什么类目发布（默认 777，无量纲）
    --vendor-prefix 卖家货号前缀（默认 'shapeprobe'，会附时间戳避免碰撞）

脚本不会真的让商品上线 —— 只是发请求让 WB 校验 schema；除非全部字段都过了 WB
才会真生成卡，那时候你要手动去后台删掉测试卡。
"""
from __future__ import annotations

import argparse
import copy
import json
import os
import sys
import time
from typing import Any

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)


def _resolve_token(args) -> str:
    if args.token:
        return args.token.strip()
    sid = (args.seller_sid or "").strip()
    if not sid:
        print("ERROR: 没传 --token，也没传 --seller-sid，无法定位 token", flush=True)
        sys.exit(1)
    try:
        import wb_auth_db
    except Exception as e:
        print(f"ERROR: 无法 import wb_auth_db: {e}", flush=True)
        sys.exit(1)
    uid = args.uid
    if uid is None:
        try:
            uid = wb_auth_db.resolve_wb_sync_user_id()
        except Exception as e:
            print(f"WARN: resolve_wb_sync_user_id 失败: {e}", flush=True)
            uid = None
    if uid is None:
        print("ERROR: 没传 --uid 且无法兜底；指定 --uid <user_id>", flush=True)
        sys.exit(1)
    tok = wb_auth_db.get_wb_api_token_for_shop(int(uid), sid)
    if not tok:
        print(f"ERROR: 在 wb_user_shops 找不到 user_id={uid} + sid={sid} 的 token", flush=True)
        sys.exit(1)
    return tok


def _post_cards_upload(token: str, cards: list) -> dict:
    """直接调 wb_api.content_cards_upload，把 raw response 也带回来。"""
    try:
        from wb_api import content_cards_upload
    except Exception as e:
        return {"success": False, "error": f"import wb_api failed: {e}", "raw": "", "http_status": None}
    try:
        return content_cards_upload(token, cards)
    except Exception as e:
        return {"success": False, "error": str(e), "raw": "", "http_status": None}


def _build_variant_base(vendor: str) -> dict:
    """一个最小的合法 variant（暂不带 dimensions/sizes，由各 shape 单独添加）。"""
    return {
        "vendorCode": vendor[:255],
        "title": "DIM SHAPE PROBE",
        "description": "this is a schema probe, please ignore.",
        "brand": "ProbeBrand",
        "characteristics": [],
        "sizes": [],
    }


# ---------- 各 shape 构造器 ----------
def shape_object(v: dict, dims: dict, n_sizes: int) -> None:
    v["dimensions"] = dict(dims)


def shape_object_lwh(v: dict, dims: dict, n_sizes: int) -> None:
    v["dimensions"] = {k: dims[k] for k in ("length", "width", "height") if k in dims}


def shape_array_full(v: dict, dims: dict, n_sizes: int) -> None:
    v["dimensions"] = [copy.deepcopy(dims) for _ in range(max(1, n_sizes))]


def shape_array_one(v: dict, dims: dict, n_sizes: int) -> None:
    v["dimensions"] = [copy.deepcopy(dims)]


def shape_array_weight(v: dict, dims: dict, n_sizes: int) -> None:
    v["dimensions"] = [{"weightBrutto": dims.get("weightBrutto")}] if "weightBrutto" in dims else []


def shape_size_object(v: dict, dims: dict, n_sizes: int) -> None:
    for s in v["sizes"]:
        s["dimensions"] = copy.deepcopy(dims)


def shape_size_weight(v: dict, dims: dict, n_sizes: int) -> None:
    if "weightBrutto" in dims:
        for s in v["sizes"]:
            s["weightBrutto"] = dims["weightBrutto"]
    lwh = {k: dims[k] for k in ("length", "width", "height") if k in dims}
    if len(lwh) == 3:
        v["dimensions"] = lwh


def shape_size_inner(v: dict, dims: dict, n_sizes: int) -> None:
    """sizes[].dimensions = {weightBrutto only}，variant.dimensions = {LWH only}"""
    lwh = {k: dims[k] for k in ("length", "width", "height") if k in dims}
    if len(lwh) == 3:
        v["dimensions"] = lwh
    if "weightBrutto" in dims:
        for s in v["sizes"]:
            s["dimensions"] = {"weightBrutto": dims["weightBrutto"]}


def shape_top_level_weight(v: dict, dims: dict, n_sizes: int) -> None:
    """variant.dimensions = {LWH only}, variant.weightBrutto = X (variant 顶级裸字段)"""
    lwh = {k: dims[k] for k in ("length", "width", "height") if k in dims}
    if len(lwh) == 3:
        v["dimensions"] = lwh
    if "weightBrutto" in dims:
        v["weightBrutto"] = dims["weightBrutto"]


def shape_array_size_aligned(v: dict, dims: dict, n_sizes: int) -> None:
    """dimensions 数组每元素加 chrtID 对齐 sizes（部分 API 这么要求）"""
    arr = []
    for i in range(max(1, n_sizes)):
        arr.append(copy.deepcopy(dims))
    v["dimensions"] = arr


SHAPES: list[tuple[str, Any]] = [
    ("object", shape_object),
    ("object_lwh", shape_object_lwh),
    ("array_full", shape_array_full),
    ("array_one", shape_array_one),
    ("array_weight", shape_array_weight),
    ("size_object", shape_size_object),
    ("size_weight", shape_size_weight),
    ("size_inner", shape_size_inner),
    ("top_level_weight", shape_top_level_weight),
]

WEIGHTS = [
    ("float_kg_0.3", 0.3),
    ("float_kg_1.0", 1.0),
    ("int_kg_1", 1),
    ("int_kg_5", 5),
    ("int_g_300", 300),    # 万一 WB 改成要 grams
    ("int_g_1000", 1000),
]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--token", default="")
    ap.add_argument("--seller-sid", default="")
    ap.add_argument("--uid", type=int, default=None)
    ap.add_argument("--subject-id", type=int, default=777)
    ap.add_argument("--vendor-prefix", default="shapeprobe")
    ap.add_argument("--shape", default="", help="只测一种 shape（如 size_weight），不传则测全部")
    ap.add_argument("--weight", default="", help="只测一种 weight 格式（如 int_kg_1），不传则测全部")
    ap.add_argument("--sleep", type=float, default=7.0,
                    help="每次请求之间的间隔秒（默认 7s 以避开 cards/upload 10 req/min 限流）")
    args = ap.parse_args()

    token = _resolve_token(args)
    print(f"[probe] using token={token[:6]}…{token[-4:]} ({len(token)} chars)", flush=True)

    sid = int(args.subject_id)
    base_lwh = {"length": 15, "width": 10, "height": 5}

    n_sizes = 1
    base_size = {
        "skus": [f"shapeprobe{int(time.time())}"],
        "price": 1000,
    }

    shape_filter = (args.shape or "").strip().lower()
    weight_filter = (args.weight or "").strip().lower()
    target_shapes = [(n, fn) for n, fn in SHAPES if not shape_filter or n.lower() == shape_filter]
    target_weights = [(n, v) for n, v in WEIGHTS if not weight_filter or n.lower() == weight_filter]
    if not target_shapes or not target_weights:
        print(f"ERROR: 过滤条件无匹配 shape/weight。可用 shape: {[n for n,_ in SHAPES]}", flush=True)
        print(f"  可用 weight: {[n for n,_ in WEIGHTS]}", flush=True)
        sys.exit(1)
    total = len(target_shapes) * len(target_weights)
    print(f"[probe] 计划试 {total} 个组合，每组 ~{args.sleep:.1f}s（避 WB 10 req/min 限流）", flush=True)

    results: list[dict] = []
    for shape_name, shape_fn in target_shapes:
        for w_name, w_val in target_weights:
            ts = int(time.time() * 1000)
            vendor = f"{args.vendor_prefix}_{shape_name}_{w_name}_{ts}"[:255]

            v = _build_variant_base(vendor)
            v["sizes"] = [copy.deepcopy(base_size)]
            dims = dict(base_lwh)
            dims["weightBrutto"] = w_val
            try:
                shape_fn(v, dims, n_sizes)
            except Exception as e:
                results.append({
                    "shape": shape_name, "weight": w_name, "ok": False,
                    "http": None, "error": f"build error: {e}",
                })
                continue

            cards = [{"subjectID": sid, "variants": [v]}]
            res = _post_cards_upload(token, cards)
            ok = bool(res.get("success"))
            err_text = ""
            data = res.get("data") or {}
            if isinstance(data, dict):
                err_text = str(data.get("errorText") or "").strip()
            elif isinstance(data, list) and data and isinstance(data[0], dict):
                err_text = str(data[0].get("errorText") or "").strip()
            elif res.get("error"):
                err_text = str(res.get("error"))[:300]
            short = (err_text or "")[:160]
            print(f"[probe] shape={shape_name:<18} weight={w_name:<14} http={res.get('http_status')} ok={ok}  err={short!r}", flush=True)
            results.append({
                "shape": shape_name, "weight": w_name, "ok": ok,
                "http": res.get("http_status"), "error": short, "raw_excerpt": (res.get("raw") or "")[:300],
            })
            if total > 1:
                time.sleep(max(0.0, float(args.sleep)))  # 默认 7s，避开 cards/upload 10 req/min 限流

    print("\n=== SUMMARY ===", flush=True)
    passed = [r for r in results if r["ok"]]
    print(f"passed: {len(passed)} / {len(results)}", flush=True)
    for r in passed:
        print(f"  [PASS] {r['shape']} + {r['weight']}", flush=True)
    if not passed:
        # 按 errorText 分组找最有信息量的失败
        from collections import Counter
        ctr = Counter([r["error"] for r in results if r["error"]])
        print("\nfailure clusters:", flush=True)
        for txt, cnt in ctr.most_common(8):
            print(f"  ×{cnt}  {txt}", flush=True)


if __name__ == "__main__":
    main()
