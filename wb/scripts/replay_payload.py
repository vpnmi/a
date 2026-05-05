# -*- coding: utf-8 -*-
"""把生产日志里 [DEBUG variant payload] 那一行的 JSON 直接重放到 WB cards/upload。
找出 WB 的 weightBrutto 报错是真问题还是其它字段挂了披着这个皮。

用法：
  python -m scripts.replay_payload --seller-sid <sid> --uid <uid>
然后粘贴 variant JSON（一行），按 Ctrl+Z 然后回车（Windows）/ Ctrl+D（Linux）。
"""
from __future__ import annotations

import argparse
import copy
import json
import os
import sys
import time

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)


def _resolve_token(args) -> str:
    if args.token:
        return args.token.strip()
    sid = (args.seller_sid or "").strip()
    if not sid:
        print("ERROR: 没传 --token 和 --seller-sid", flush=True)
        sys.exit(1)
    import wb_auth_db
    uid = args.uid
    if uid is None:
        try:
            uid = wb_auth_db.resolve_wb_sync_user_id()
        except Exception:
            uid = None
    if uid is None:
        print("ERROR: 没传 --uid 也无法兜底", flush=True)
        sys.exit(1)
    tok = wb_auth_db.get_wb_api_token_for_shop(int(uid), sid)
    if not tok:
        print(f"ERROR: 找不到 user_id={uid} + sid={sid} 的 token", flush=True)
        sys.exit(1)
    return tok


def _post(token, cards):
    from wb_api import content_cards_upload
    return content_cards_upload(token, cards)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--token", default="")
    ap.add_argument("--seller-sid", default="")
    ap.add_argument("--uid", type=int, default=None)
    ap.add_argument("--subject-id", type=int, default=777)
    ap.add_argument("--variant-json", default="",
                    help="一段 variant JSON 字符串。不传则从 stdin 读。")
    ap.add_argument("--strip", default="",
                    help="逗号分隔字段名：去掉这些字段后重发，便于二分定位")
    args = ap.parse_args()

    token = _resolve_token(args)
    print(f"[replay] token={token[:6]}…{token[-4:]}", flush=True)

    raw = (args.variant_json or "").strip()
    if not raw:
        print("[replay] 把 variant JSON 粘贴进来，单行；结束按 Ctrl+Z 回车（Win）/ Ctrl+D（Linux）：", flush=True)
        raw = sys.stdin.read().strip()
    if not raw:
        print("ERROR: 没拿到 variant JSON", flush=True)
        sys.exit(1)
    try:
        variant = json.loads(raw)
    except Exception as e:
        print(f"ERROR: JSON 解析失败: {e}", flush=True)
        sys.exit(1)
    if not isinstance(variant, dict):
        print("ERROR: variant 必须是 JSON 对象", flush=True)
        sys.exit(1)

    # --strip 字段定位
    strip_fields = [s.strip() for s in (args.strip or "").split(",") if s.strip()]
    drop_char_ids: set[int] = set()
    keep_char_ids: set[int] = set()
    for f in strip_fields:
        if f.startswith("char_id="):
            try:
                drop_char_ids.add(int(f[len("char_id="):]))
                continue
            except ValueError:
                pass
        if f.startswith("keep_only_char_id="):
            try:
                keep_char_ids.add(int(f[len("keep_only_char_id="):]))
                continue
            except ValueError:
                pass
        if f in variant:
            variant.pop(f, None)
            print(f"[replay] 已剥离 variant.{f}", flush=True)
        if f.startswith("sizes[]."):
            inner = f[len("sizes[]."):]
            for s in (variant.get("sizes") or []):
                if isinstance(s, dict) and inner in s:
                    s.pop(inner, None)
            print(f"[replay] 已剥离 sizes[].{inner}", flush=True)
    # 二分用：保留特定 char id 或剔除特定 char id
    if drop_char_ids or keep_char_ids:
        chs = variant.get("characteristics")
        if isinstance(chs, list):
            new_chs = []
            for c in chs:
                if not isinstance(c, dict):
                    continue
                try:
                    cid = int(c.get("id") or 0)
                except (TypeError, ValueError):
                    cid = 0
                if drop_char_ids and cid in drop_char_ids:
                    continue
                if keep_char_ids and cid not in keep_char_ids:
                    continue
                new_chs.append(c)
            variant["characteristics"] = new_chs
            print(f"[replay] characteristics: {len(chs)} → {len(new_chs)}", flush=True)

    # 给 vendorCode 加一个 replay 后缀避免重复
    vc = str(variant.get("vendorCode") or "replay") + "_replay" + str(int(time.time()))
    variant["vendorCode"] = vc[:255]
    cards = [{"subjectID": int(args.subject_id), "variants": [variant]}]
    print(f"[replay] 发送 cards/upload，subjectID={args.subject_id}, vendorCode={variant['vendorCode']}", flush=True)

    res = _post(token, cards)
    print(f"[replay] http={res.get('http_status')} ok={res.get('success')}", flush=True)
    raw_resp = (res.get("raw") or "")[:1000]
    print(f"[replay] raw response: {raw_resp}", flush=True)
    err = res.get("error") or ""
    if err:
        print(f"[replay] error: {err[:500]}", flush=True)


if __name__ == "__main__":
    main()
