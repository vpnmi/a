# -*- coding: utf-8 -*-
"""
测试：用库里已采集的 nm_id 组装 POST /content/v2/cards/upload，预览或真提交。

用法（在 wb 目录下）:
  python wb_publish_test.py 211422296 --dry-run
  python wb_publish_test.py 211422296 --apply --upload-media
  python wb_publish_test.py 211422296 --apply --vendor 前缀 --upload-media
  python wb_publish_test.py 211422296 --apply --vendor 固定整段 --no-vendor-random --upload-media

说明:
  - **Web 正式发布**仅接受库中卖家编码：格式为 `wb_user_shops.id` + `YYYYMMDD`（采集记录创建日）+ 上家 `nm_id`；由「批量设置库存和价格」或保存价/计划库存时写入。未写入则发布报错。
  - **本脚本 --apply 且未加 --no-vendor-random 时**：仍为整段 **随机** vendorCode（便于本地试传、与线上发布规则不同）。
  - **--no-vendor-random**：使用 --vendor 或默认 COLLECT-{nm_id} 作为完整货号（须店内未占用）。
  - 需要 wb_config.json 里 db、api_token（Content 权限）。
  - 主图：勿把 basket 外链写进 `mediaFiles`。请用 **`--upload-media`**：先发无图的 `cards/upload`，解析 nmID 后：
    basket/wbcontent 链会**本机下载**再走 **`POST /content/v3/media/file`**；公网直链先 **`media/save`**。
    列表接口可能需要 **Promotion** Token。下载 basket 失败时可 `pip install curl_cffi`。
  - characteristics 默认空列表，类目有必填属性时 API 会返回校验错误，请按错误信息用 charcs 补全后再发。
  - 搬运他人商品图文可能违反平台规则，请自担合规责任。
"""
from __future__ import annotations

import argparse
import json
import secrets
import sys
import time


def _wb_random_vendor_code(*, prefix: str | None) -> str:
    """生成一段新的卖家货号（字母数字，长度在 WB 限制内）。"""
    tail = secrets.token_hex(5).upper()
    p = (prefix or "").strip()
    if p:
        v = f"{p}-{tail}"
    else:
        v = f"WB{secrets.token_hex(6).upper()}"
    return v[:255]


def main() -> int:
    ap = argparse.ArgumentParser(description="WB 采集记录 -> content/v2/cards/upload 测试")
    ap.add_argument("nm_id", type=int, help="数据库中的 nm_id")
    ap.add_argument(
        "--vendor",
        type=str,
        default=None,
        help="--no-vendor-random 时为完整货号；否则为随机货号的前缀（可不传，则默认 WB+随机）",
    )
    ap.add_argument(
        "--no-vendor-random",
        action="store_true",
        help="不随机：使用 --vendor 或 COLLECT-{nm_id} 作为完整 vendorCode",
    )
    ap.add_argument(
        "--vendor-random",
        action="store_true",
        help="仅 --dry-run：预览本脚本用的随机货号（与 Web 发布「仅自家编码」规则不同）",
    )
    ap.add_argument("--dry-run", action="store_true", help="只打印 JSON，不调 API")
    ap.add_argument("--apply", action="store_true", help="真正调用 upload（谨慎）")
    ap.add_argument(
        "--upload-media",
        action="store_true",
        help="不发 mediaFiles；上传成功后解析 nmID，且仅调用官方 media/save 挂图",
    )
    ap.add_argument("--max-media", type=int, default=15, help="--upload-media 时最多处理几张图，默认 15")
    args = ap.parse_args()

    if args.apply and args.dry_run:
        print("不能同时使用 --apply 与 --dry-run", file=sys.stderr)
        return 2
    if not args.apply and not args.dry_run:
        print("请指定 --dry-run 或 --apply", file=sys.stderr)
        return 2

    try:
        from wb_db import get_collected_product
        from config import get_api_token
        from wb_api import content_cards_upload
        from wb_publish_service import (
            build_cards_payload,
            collect_product_ids_from_json,
            collect_row_image_urls,
            extract_nm_id_from_list_card,
            find_card_nm_by_vendor,
            upload_ordered_images_to_nm,
        )
    except ImportError as e:
        print(f"导入失败（请在 wb 目录执行）: {e}", file=sys.stderr)
        return 1

    row = get_collected_product(args.nm_id)
    if not row:
        print(f"库中无 nm_id={args.nm_id}，请先采集入库", file=sys.stderr)
        return 1

    # 发布时默认整段随机货号，避免与店内已有 vendorCode 冲突
    if args.apply and not args.no_vendor_random:
        vendor = _wb_random_vendor_code(prefix=args.vendor)
        print(f"[货号] 发布已随机生成 vendorCode = {vendor}", flush=True)
    elif args.dry_run and args.vendor_random:
        vendor = _wb_random_vendor_code(prefix=args.vendor)
        print(f"[货号] dry-run 预览随机 vendorCode = {vendor}", flush=True)
    else:
        vendor = (args.vendor or "").strip() or f"COLLECT-{args.nm_id}"

    token = get_api_token()
    src_for_media: list[str] = []
    if args.upload_media:
        src_for_media = collect_row_image_urls(row, limit=max(1, args.max_media))
        if not src_for_media:
            print("库中无图片 URL，无法 --upload-media", file=sys.stderr)
            return 1
        print(f"\n[媒体] 将为 nmID 挂图，共 {len(src_for_media)} 张 URL（最多处理 {args.max_media} 张）…", flush=True)

    if not args.upload_media:
        cand = collect_row_image_urls(row, limit=30)
        if cand and any("wbbasket" in u or "wbcontent" in u for u in cand):
            print(
                "\n[提示] 检测到 basket/wbcontent 外链：直接发布常无主图，请加参数 **--upload-media**。\n",
                flush=True,
            )

    try:
        payload = build_cards_payload(row, vendor, omit_media_files=bool(args.upload_media))
    except ValueError as e:
        print(f"组装失败: {e}", file=sys.stderr)
        return 1

    print(json.dumps(payload, ensure_ascii=False, indent=2))

    if args.dry_run:
        if args.upload_media:
            print(
                "\n[提示] --apply 时将先提交 cards/upload（无 mediaFiles），再按 nmID 调用 media/save。",
                flush=True,
            )
            print(
                "[将调用] media/save 请求体示例（nmId 在 upload 成功后从商品列表解析）:",
                flush=True,
            )
            print(
                json.dumps({"nmId": 0, "data": src_for_media}, ensure_ascii=False, indent=2),
                flush=True,
            )
        print("\n[OK] --dry-run 仅预览，未请求 API。", flush=True)
        return 0

    if not token:
        print("未配置 api_token（wb_config.json 或 WB_API_TOKEN）", file=sys.stderr)
        return 1

    r = content_cards_upload(token, payload)
    raw_text = (r.get("raw") or "").strip()
    http_st = r.get("http_status")

    if r.get("success"):
        body = r.get("data") or {}
        print("\n[API] HTTP 状态:", http_st, flush=True)
        if raw_text:
            print("[API] 原始响应正文:\n", raw_text, sep="", flush=True)
        else:
            print("\n[API] 响应(JSON):", json.dumps(body, ensure_ascii=False, indent=2), flush=True)

        ids = collect_product_ids_from_json(body)
        print("\n[API] 从响应中解析到的商品相关 ID:", flush=True)
        print(
            json.dumps(
                {k: v for k, v in ids.items() if k != "_extras" and v},
                ensure_ascii=False,
                indent=2,
            ),
            flush=True,
        )
        flat_nm = ids.get("nmID") or []
        flat_imt = ids.get("imtID") or []
        nm_resolved = None
        if flat_nm:
            try:
                nm_resolved = int(flat_nm[0])
            except (TypeError, ValueError):
                nm_resolved = None

        # 官方：卡片异步落库；挂图前需在列表中解析 nmID，允许多次间隔查询（仍为同一路径，非第二套方案）
        # 新卡按 updatedAt 倒序，一般出现在前几页；每轮勿翻全店 40 页（会刷屏且极慢），最后几轮再加深扫描。
        _LIST_ATTEMPTS_MEDIA = 12
        _LIST_SLEEP_FIRST = 5
        _LIST_SLEEP_RETRY = 4
        _LIST_MAX_PAGES_EARLY = 8
        _LIST_MAX_PAGES_LATE = 25

        lookup_for_media = bool(args.upload_media and src_for_media and nm_resolved is None)
        lookup_for_msg = bool(not flat_nm and not flat_imt)

        if lookup_for_media:
            print(
                "\n[API] 挂图需要 nmID：upload 响应未带 nmID。"
                f"按官方异步节奏最多查询 {_LIST_ATTEMPTS_MEDIA} 次（先等 {_LIST_SLEEP_FIRST}s，之后间隔 {_LIST_SLEEP_RETRY}s）。"
                f"每轮只在商品列表里静默翻若干页匹配 vendorCode（非故障，是脚本在等新卡进列表）。",
                flush=True,
            )
            card = None
            err = ""
            for attempt in range(_LIST_ATTEMPTS_MEDIA):
                if attempt == 0:
                    time.sleep(_LIST_SLEEP_FIRST)
                else:
                    time.sleep(_LIST_SLEEP_RETRY)
                deep = attempt >= _LIST_ATTEMPTS_MEDIA - 3
                max_pg = _LIST_MAX_PAGES_LATE if deep else _LIST_MAX_PAGES_EARLY
                print(
                    f"[API] 第 {attempt + 1}/{_LIST_ATTEMPTS_MEDIA} 次：列表内查找 vendorCode={vendor!r}（本轮最多 {max_pg} 页，无逐页日志）…",
                    flush=True,
                )
                card, err = find_card_nm_by_vendor(
                    token, vendor, max_pages=max_pg, list_verbose=False
                )
                if card:
                    nm_resolved = extract_nm_id_from_list_card(card, vendor)
                    print("[API] 列表匹配到卡片: nmID=", nm_resolved, sep="", flush=True)
                    print(
                        "[API] 卡片摘要:",
                        json.dumps(
                            {
                                "nmID": nm_resolved,
                                "imtID": card.get("imtID") or card.get("imtId"),
                                "vendorCode": card.get("vendorCode"),
                                "title": card.get("title"),
                            },
                            ensure_ascii=False,
                        ),
                        flush=True,
                    )
                    break
                if err:
                    print(f"[API] 第 {attempt + 1} 次列表请求: {err}", flush=True)
                    if "403" in err or "401" in err:
                        print(
                            "[API] 提示: WB 文档写明商品列表接口可能需要 **Promotion** 类 Token；"
                            "若仅有 Content，列表可能失败或异常。",
                            flush=True,
                        )
                else:
                    print(
                        f"[API] 第 {attempt + 1}/{_LIST_ATTEMPTS_MEDIA} 次未在列表中找到 vendorCode={vendor!r}。",
                        flush=True,
                    )
            if not card and lookup_for_media:
                print(
                    "[API] 已达最大重试次数仍未解析到 nmID；卡片可能仍在同步（官方说明可达约 30 分钟）。",
                    flush=True,
                )
                return 1

        elif lookup_for_msg:
            print(
                "\n[API] 提示: upload 响应里未出现 nmID/imtID（常见）。按 vendorCode 在商品列表中查询一次…",
                flush=True,
            )
            card, err = find_card_nm_by_vendor(
                token, vendor, max_pages=20, list_verbose=False
            )
            if card:
                nm_resolved = extract_nm_id_from_list_card(card, vendor)
                print("[API] 列表匹配到卡片: nmID=", nm_resolved, sep="", flush=True)
                print(
                    "[API] 卡片摘要:",
                    json.dumps(
                        {
                            "nmID": nm_resolved,
                            "imtID": card.get("imtID") or card.get("imtId"),
                            "vendorCode": card.get("vendorCode"),
                            "title": card.get("title"),
                        },
                        ensure_ascii=False,
                    ),
                    flush=True,
                )
            else:
                if err:
                    print(f"[API] 列表查询失败: {err}", flush=True)
                    if "403" in err or "401" in err:
                        print(
                            "[API] 提示: 商品列表可能需要 **Promotion** Token，见 WB OpenAPI 说明。",
                            flush=True,
                        )
                else:
                    print("[API] 未找到该 vendorCode。", flush=True)

        if args.upload_media and src_for_media:
            if nm_resolved is None:
                print(
                    "\n[媒体] 未能解析 nmID，无法调用 media/save，流程终止。",
                    file=sys.stderr,
                    flush=True,
                )
                return 1
            ok, mlog = upload_ordered_images_to_nm(
                token,
                nm_resolved,
                row,
                "",
                max_files=max(1, args.max_media),
            )
            print("\n[媒体]", mlog, flush=True)
            if not ok:
                return 1

        return 0

    print("\n[API] 失败:", r.get("error"), file=sys.stderr)
    if raw_text:
        print("[API] 原始响应正文:\n", raw_text, sep="", file=sys.stderr)
    err_blob = f"{r.get('error') or ''}{raw_text}"
    if "vendor code is used in other cards" in err_blob.lower():
        print(
            "\n[说明] 卖家货号 vendorCode 在店铺里已被其它商品卡占用，不能再用「创建上传」重复占用。\n"
            "  · 若要**新发布**：请换一个未用过的 `--vendor`，例如带日期或随机后缀。\n"
            "  · 若要**改已有卡**：应使用官方「更新卡片」接口（content/v2/cards/update）并带上已有 nmID，"
            "而不是再次 cards/upload。\n",
            file=sys.stderr,
            flush=True,
        )
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
