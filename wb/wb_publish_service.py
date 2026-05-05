# -*- coding: utf-8 -*-
"""
采集表一行 -> Wildberries Content API：cards/upload + 挂图（media/save 或 media/file）。
供 Web「发布」与 wb_publish_test 共用。
"""
from __future__ import annotations

import copy
import json
import math
import mimetypes
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
import unicodedata
import urllib.parse
import zlib
from typing import Any

from wb_api import (
    _extract_subject_id_from_card,
    _extract_variants_from_card,
    _find_seller_card_by_nm,
    all_chrt_ids_for_marketplace_stocks,
    all_skus_for_marketplace_stocks,
    content_cards_error_list,
    content_cards_upload,
    content_media_upload_file,
    count_photos_on_seller_card_for_nm,
    discounts_prices_upload_task,
    download_bytes_from_url,
    generate_barcodes,
    get_subject_charcs,
    prices_list_goods_filter_by_nm,
    post_marketplace_stocks_query,
    post_marketplace_stocks_query_chrt_ids,
    put_marketplace_stocks,
)
from wb_charc_translate import normalize_charcs_schema_to_list

try:
    from wb_db import is_platform_vendor_code
except ImportError:
    from .wb_db import is_platform_vendor_code


def _publish_log(msg: str) -> None:
    print(f"[wb_publish] {msg}", flush=True)
    try:
        import publish_log_buffer as _plbuf
    except ImportError:
        _plbuf = None
    if _plbuf:
        try:
            _plbuf.append(msg)
        except Exception:
            pass


def _publish_log_vendor_nm_match_ok(
    vendor: str,
    seller_nm_id: int,
    *,
    source: str,
    page: int | None = None,
    prog_label: str | None = None,
) -> None:
    """列表卡或 upload 回包已与本地卖家编码对齐，并解析出对应 seller_nmID。"""
    extra = f"，列表第 {page} 页命中" if page is not None else ""
    lab = f" [{prog_label}]" if prog_label and str(prog_label).strip() else ""
    _publish_log(
        f"发布后货号比对成功{lab}：本地卖家编码={vendor!r} → seller_nmID={seller_nm_id}"
        f"（{source}{extra}）"
    )


def _publish_compact_log() -> bool:
    """
    默认关闭精简：动作日志逐步输出（挂图每张进度、列表摘要、价库完整响应等）。
    设 WB_PUBLISH_COMPACT_LOG=1（或 true/yes/on）启用精简，减少终端与 publish_log_buffer 写入量。
    """
    v = (os.environ.get("WB_PUBLISH_COMPACT_LOG") or "0").strip().lower()
    return v in ("1", "true", "yes", "on")


def _publish_media_max_workers() -> int:
    """挂图下载与上传并发数：WB_PUBLISH_MEDIA_PARALLEL，默认 4，范围 1～8。"""
    try:
        w = int((os.environ.get("WB_PUBLISH_MEDIA_PARALLEL") or "4").strip())
    except ValueError:
        w = 4
    return max(1, min(8, w))


def _publish_nm_media_parallel_workers() -> int:
    """
    合并发布跟进时，**不同卖家 nmID** 同时跑挂图（media/file）的并行度。
    同 nm 内仍由 upload_ordered_images_to_nm 保证 POST 串行。

    官方 Content 类目（含 content/v3/media/file）常见限制：约 100 次/分钟、间隔 600ms、burst 5
    （见 WB 开放平台 Product Management 文档）。
    默认 3，范围 1～5；设 1 即关闭跨 nm 并行（与旧行为一致）。
    环境变量：WB_PUBLISH_NM_MEDIA_PARALLEL（默认 3；若仍 429 可改为 2 或 1）。
    media/file 遇 HTTP 429 时由 wb_api 指数退避重试：WB_PUBLISH_MEDIA_FILE_429_MAX_ATTEMPTS（默认 3）、
    WB_PUBLISH_MEDIA_FILE_429_SLEEP_SEC（默认 2）、WB_PUBLISH_MEDIA_FILE_429_MAX_SLEEP_SEC（单次等待上限，默认 45）。
    """
    try:
        w = int((os.environ.get("WB_PUBLISH_NM_MEDIA_PARALLEL") or "3").strip())
    except ValueError:
        w = 3
    return max(1, min(5, w))


def _prepare_one_image_entry(
    item: tuple[int, str, str],
) -> tuple[int, bytes | None, str, str, str]:
    """
    为挂图预加载单张图。返回 (index, blob|None, fn, ctype, load_error)。
    load_error 非空则跳过上传。
    """
    i, kind, val = item
    if kind == "path":
        try:
            with open(val, "rb") as f:
                blob = f.read()
        except OSError as e:
            return (i, None, "", "", f"第{i + 1}张本地读取失败: {val} ({e})")
        fn = os.path.basename(val) or f"img_{i + 1}.jpg"
        ctype = _guess_type_from_path(val)
        return (i, blob, fn, ctype, "")
    try:
        blob, ctype = download_bytes_from_url(val)
    except Exception as e:
        return (
            i,
            None,
            "",
            "",
            f"第{i + 1}张下载失败: {val[:120]}… ({e})",
        )
    fn = val.rsplit("/", 1)[-1].split("?")[0] or f"img_{i + 1}.webp"
    if not fn.lower().endswith((".webp", ".jpg", ".jpeg", ".png", ".gif")):
        fn = fn + ".webp"
    return (i, blob, fn, ctype, "")


def _publish_log_wb_response(phase: str, wb_result: dict, *, max_len: int = 12000) -> None:
    """将 WB 返回的 HTTP 状态、success、error、body（及有则 raw）写入日志，便于对照官方错误。"""
    http = wb_result.get("http_status")
    ok = wb_result.get("success")
    err = (wb_result.get("error") or "").strip()
    data = wb_result.get("data")
    raw = wb_result.get("raw") if isinstance(wb_result.get("raw"), str) else ""
    parts = [f"{phase} 服务端返回: http_status={http} success={ok}"]
    if err:
        parts.append(f"{phase} error 字段: {err[:4000]}")
    try:
        body_s = json.dumps(data, ensure_ascii=False, default=str) if data is not None else "null"
    except Exception:
        body_s = repr(data)
    if len(body_s) > max_len:
        parts.append(f"{phase} body(JSON，已截断至 {max_len} 字): {body_s[:max_len]}…")
    else:
        parts.append(f"{phase} body(JSON): {body_s}")
    if raw:
        rs = raw if len(raw) <= max_len else raw[:max_len] + "…(raw 已截断)"
        parts.append(f"{phase} raw: {rs}")
    _publish_log("\n".join(parts))


def _wb_result_has_official_transport(wb_result: dict) -> bool:
    """是否存在 HTTP 状态或非空响应正文（可视为官方有返回，区别于纯本地校验）。"""
    if wb_result.get("http_status") is not None:
        return True
    raw = wb_result.get("raw")
    return isinstance(raw, str) and bool(raw.strip())


def _publish_log_wb_failure_if_official(phase: str, wb_result: dict, *, max_len: int = 12000) -> None:
    """
    对官方请求：失败且存在 http_status 或 raw 时，将 error / body / raw 写入 [wb_publish]。
    cards/upload、prices/discount 已在每次调用后打全量返回，无需再调本函数。
    """
    if wb_result.get("success"):
        return
    if not _wb_result_has_official_transport(wb_result):
        return
    shadow = dict(wb_result)
    if shadow.get("data") is None:
        if shadow.get("items") is not None:
            shadow["data"] = {"items": shadow.get("items"), "cursor": shadow.get("cursor")}
        elif shadow.get("rows") is not None:
            shadow["data"] = {"rows": shadow.get("rows")}
    _publish_log_wb_response(f"{phase}（失败）", shadow, max_len=max_len)


def _publish_log_get_cards_list_response(phase: str, r: dict, *, extra: str = "") -> None:
    """
    打印 POST /content/v2/get/cards/list 的摘要（默认不打印整段 JSON，避免终端刷屏）。
    - WB_PUBLISH_LOG_CARDS_LIST=0：本函数不打任何日志。
    - WB_PUBLISH_COMPACT_LOG=1：成功列表请求不打本摘要（失败仍由调用方打官方原因）；默认非精简则成功也打摘要。
    - WB_PUBLISH_CARDS_LIST_LOG_MAX：>0 时才追加响应 body 原文（截断到该字数）；默认 0 表示只打摘要 + 响应长度说明。
    """
    flag = (os.environ.get("WB_PUBLISH_LOG_CARDS_LIST") or "1").strip().lower()
    if flag in ("0", "false", "no", "off"):
        return
    if _publish_compact_log() and r.get("success"):
        return
    max_len = _env_int("WB_PUBLISH_CARDS_LIST_LOG_MAX", 0)
    ok = r.get("success")
    err = (r.get("error") or "").strip()
    cards = r.get("data") or []
    n = len(cards) if isinstance(cards, list) else 0
    cur = r.get("cursor")
    http = r.get("http_status")
    raw = r.get("raw") if isinstance(r.get("raw"), str) else ""
    preview = ""
    if isinstance(cards, list) and cards and isinstance(cards[0], dict):
        c0 = cards[0]
        preview = (
            f" 本页首卡摘要: nmID={c0.get('nmID') or c0.get('nmId')} "
            f"vendorCode={c0.get('vendorCode')!r} title={(str(c0.get('title') or '')[:40])!r}"
        )
    parts = [
        f"{phase} POST /content/v2/get/cards/list → http_status={http} success={ok} 解析卡片数={n} "
        f"cursor={cur!r}{preview}",
    ]
    if err:
        parts.append(f"{phase} error 摘要: {err[:2000]}")
    if raw:
        if max_len > 0:
            rs = raw if len(raw) <= max_len else raw[:max_len] + f"\n…(raw 已截断至 {max_len} 字)"
            parts.append(f"{phase} 官方响应 body(raw):\n{rs}")
        else:
            parts.append(f"{phase} 响应体约 {len(raw)} 字符（已省略；需原文可设 WB_PUBLISH_CARDS_LIST_LOG_MAX=2000）")
    elif ok and max_len > 0:
        parts.append(f"{phase} 官方响应 body(raw): （空，请检查 wb_api.get_product_list）")
    if extra:
        parts.append(extra)
    _publish_log("\n".join(parts))


def _wb_upload_error_combined_text(up: dict) -> str:
    parts: list[str] = []
    for key in ("error", "raw"):
        v = up.get(key)
        if isinstance(v, str) and v.strip():
            parts.append(v)
    data = up.get("data")
    if isinstance(data, dict):
        et = data.get("errorText")
        if isinstance(et, str) and et.strip():
            parts.append(et)
    return " ".join(parts)


def _is_vendor_code_used_in_other_cards(up: dict) -> bool:
    return "vendor code is used in other cards" in _wb_upload_error_combined_text(up).lower()


def _friendly_vendor_code_used_in_other_cards(vendor: str) -> str:
    v = (vendor or "").strip() or "（空）"
    return (
        f"Wildberries 拒绝：卖家货号 vendorCode={v!r} 已在「另一张」商品卡上使用，"
        f"不能作为新变体挂到当前这张卡上。"
        f"常见原因：该货号之前已单独发布过，仍作为独立卡片存在。"
        f"处理：在卖家后台删除或合并占用该货号的旧商品卡，或使用官方 moveNm/合并能力；"
        f"也可在本系统编辑页为本条改用**未占用**的新卖家货号后再发布。"
    )


def _publish_log_official_async_create_note() -> None:
    _publish_log(
        "官方说明（Creating Product Cards）：创建为异步，同步最长约 30 分钟；"
        "HTTP 200 常见 data 为空，响应体通常不含 nmID。"
        "若怀疑未创建成功：先查 POST /content/v2/cards/error/list，再在卖家后台核对。"
        "文档: https://dev.wildberries.ru/en/docs/openapi/work-with-products#tag/Creating-Product-Cards"
    )


def _publish_log_submitted_cards_payload(
    payload: list,
    http_status: int | None,
    reason: str,
) -> None:
    """
    WB 常对 cards/upload 只回 Invalid request format，不指明字段。
    默认在失败时把「已 POST 的请求 JSON」打到控制台，便于对照官方文档。
    设 WB_PUBLISH_FAIL_PAYLOAD_LOG=0 可关闭；WB_PUBLISH_FAIL_PAYLOAD_LOG_MAX 控制截断长度。
    """
    flag = (os.environ.get("WB_PUBLISH_FAIL_PAYLOAD_LOG") or "1").strip().lower()
    if flag in ("0", "false", "no", "off"):
        return
    max_len = _env_int("WB_PUBLISH_FAIL_PAYLOAD_LOG_MAX", 12000)
    try:
        s = json.dumps(payload, ensure_ascii=False, default=str)
    except TypeError as e:
        _publish_log(f"cards/upload 失败({reason})：请求体无法 JSON 序列化（请检查 price 等是否为 Decimal）: {e}")
        return
    intro = (
        f"cards/upload 失败环节: Wildberries POST content/v2/cards/upload | {reason} | "
        f"http_status={http_status} | 请求 JSON 字符数={len(s)}"
    )
    if len(s) > max_len:
        _publish_log(intro + f"\n请求体（前 {max_len} 字）:\n{s[:max_len]}…")
    else:
        _publish_log(intro + f"\n请求体:\n{s}")


def _env_int(name: str, default: int) -> int:
    raw = (os.environ.get(name) or "").strip()
    if not raw:
        return default
    try:
        v = int(raw)
        return v if v > 0 else default
    except ValueError:
        return default


def _env_float(name: str, default: float) -> float:
    raw = (os.environ.get(name) or "").strip()
    if not raw:
        return default
    try:
        return float(raw)
    except ValueError:
        return default


def _nmid_lookup_deadline_seconds() -> tuple[float | None, float]:
    """
    上传后通过列表/textSearch 解析 nmID 的总时间上限（秒）。
    返回 (monotonic_deadline 或 None, 配置秒数)。<=0 表示不限制。
    """
    # WB 新卡进列表常有数十秒延迟；过短会导致永远走不到挂图步骤（卡片已建但无图）
    sec = _env_float("WB_PUBLISH_NMID_LOOKUP_MAX_SEC", 180.0)
    if sec <= 0:
        return None, sec
    return time.monotonic() + sec, sec


def resolve_vendor_code_for_publish(row: dict) -> str:
    """
    仅使用平台卖家编码：wb_user_shops.id + 采集记录创建日 YYYYMMDD + 上家 nm_id。
    须在「批量设置库存和价格」或编辑页保存价/库存时写入 vendor_code。
    """
    try:
        nm = int(row.get("nm_id") or 0)
    except (TypeError, ValueError):
        nm = 0
    if nm <= 0:
        raise ValueError("发布失败：缺少有效的 nm_id，无法确定卖家编码")
    vc = row.get("vendor_code")
    vc = str(vc).strip() if vc is not None else ""
    if vc and is_platform_vendor_code(vc, nm):
        return vc[:255]
    raise ValueError(
        "发布失败：卖家编码未就绪。请先在「批量设置库存和价格」中执行保存（改价、计划库存或 DeepSeek 估包装），"
        "或在编辑页保存价格/计划库存后再发布。"
    )


def collect_row_image_urls(row: dict, *, limit: int = 30) -> list[str]:
    """仅 http(s) 外链（供 media/save / 下载再 file）。"""
    images: list = []
    ij = row.get("images_json")
    if isinstance(ij, list):
        for u in ij:
            if isinstance(u, str) and u.strip().startswith("http"):
                images.append(u.strip().split()[0])
    images = images[:limit]
    if not images and row.get("main_image"):
        m = str(row["main_image"]).strip()
        if m.startswith("http"):
            images = [m.split()[0]]
    return images


def _guess_type_from_path(path: str) -> str:
    ext = os.path.splitext(path)[1].lower()
    return {
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".png": "image/png",
        ".webp": "image/webp",
    }.get(ext, mimetypes.guess_type(path)[0] or "application/octet-stream")


def _card_json_as_dict(row: dict) -> dict | None:
    cj = row.get("card_json")
    if isinstance(cj, dict):
        return cj
    if isinstance(cj, str) and cj.strip():
        try:
            o = json.loads(cj)
            return o if isinstance(o, dict) else None
        except json.JSONDecodeError:
            return None
    return None


def _dimensions_from_row(row: dict) -> dict[str, Any] | None:
    """
    库内数据：dim_length/width/height（cm）、weight（kg→weightBrutto）、card_json.dimensions。

    编辑页保存的表列优先于 card_json 内嵌 dimensions，否则发布仍会用采集卡片的旧包装尺寸，
    表现为「后台已填尺寸但 WB 仍提示包装尺寸异常 / 像没接上」。
    缺项再用 card_json.dimensions 补齐。
    """
    out: dict[str, Any] = {}
    for col, key in (("dim_length", "length"), ("dim_width", "width"), ("dim_height", "height")):
        v = row.get(col)
        if v is None:
            continue
        try:
            fv = float(v)
        except (TypeError, ValueError):
            continue
        if fv > 0:
            out[key] = fv
    w = row.get("weight")
    if w is not None:
        try:
            wf = float(w)
            if wf >= 0.01:
                out["weightBrutto"] = wf
        except (TypeError, ValueError):
            pass

    card = _card_json_as_dict(row)
    if card:
        d = card.get("dimensions")
        if isinstance(d, dict):
            for k in ("length", "width", "height", "weightBrutto"):
                if k in out:
                    continue
                if k not in d:
                    continue
                try:
                    fv = float(d[k])
                except (TypeError, ValueError):
                    continue
                if k == "weightBrutto":
                    if fv < 0.01:
                        continue
                elif fv <= 0:
                    continue
                out[k] = fv
    return out if out else None


def _dimensions_for_wb_upload(row: dict) -> dict[str, Any] | None:
    """
    WB 对残缺 dimensions 常直接 HTTP 400 + Invalid request format。
    规则：要么同时带齐 length/width/height（cm）+ weightBrutto（kg），要么只带 weightBrutto。
    """
    raw = _dimensions_from_row(row)
    if not raw:
        return None

    def _pos(name: str) -> float | None:
        v = raw.get(name)
        if v is None:
            return None
        try:
            f = float(v)
        except (TypeError, ValueError):
            return None
        if not math.isfinite(f) or f <= 0:
            return None
        return round(f, 4)

    pl = _pos("length")
    pw = _pos("width")
    ph = _pos("height")
    pwb = _pos("weightBrutto")
    has_wb = pwb is not None and pwb >= 0.01
    has_lwh = (pl is not None, pw is not None, ph is not None)
    lwh_any = any(has_lwh)
    lwh_all = all(has_lwh)
    if lwh_any and not lwh_all:
        return None
    if lwh_all:
        if not has_wb:
            return None
        # WB 校验常不接受 float 形态整数（22.0）；长宽高用 cm 整数，重量 kg 保留有限小数
        return {
            "length": int(round(pl)),
            "width": int(round(pw)),
            "height": int(round(ph)),
            "weightBrutto": int(pwb) if abs(pwb - round(pwb)) < 1e-9 else round(pwb, 3),
        }
    if has_wb and not lwh_any:
        wb_out: float | int = int(pwb) if abs(pwb - round(pwb)) < 1e-9 else round(pwb, 3)
        return {"weightBrutto": wb_out}
    return None


def _parse_json_if_str(val: Any) -> Any:
    if isinstance(val, str) and val.strip():
        try:
            return json.loads(val)
        except json.JSONDecodeError:
            return val
    return val


def _catalog_option_charc_id(o: dict) -> int | None:
    """选项对象上的特征 ID（与 schema charcID 对齐）；不用泛型 id，避免与变量值 id 混淆。"""
    for k in ("charcID", "charcId", "charc_id"):
        if k not in o:
            continue
        v = o.get(k)
        try:
            n = int(v)
            if n > 0:
                return n
        except (TypeError, ValueError):
            continue
    return None


def _ingest_catalog_option(o: dict, out: dict[str, str], by_cid: dict[int, str]) -> None:
    if not isinstance(o, dict):
        return
    n = str(o.get("name") or "").strip()
    v = o.get("value")
    if v is None:
        return
    if isinstance(v, list):
        parts = [str(x).strip() for x in v if x is not None and str(x).strip()]
        vs = ", ".join(parts) if parts else ""
    else:
        vs = str(v).strip()
    if not vs:
        return
    cid = _catalog_option_charc_id(o)
    if cid is not None:
        by_cid[cid] = vs
    if n:
        out[n] = vs


def _catalog_charc_id_value_map(row: dict) -> dict[int, str]:
    """catalog_attrs_json.options 中带 charcID 的项 → 取值（与 subject-charcs 的 charcID 对齐）。"""
    by_cid: dict[int, str] = {}
    name_dummy: dict[str, str] = {}
    ca = _parse_json_if_str(row.get("catalog_attrs_json"))
    if isinstance(ca, dict):
        opts = ca.get("options")
        if isinstance(opts, list):
            for o in opts:
                if isinstance(o, dict):
                    _ingest_catalog_option(o, name_dummy, by_cid)
        grp = ca.get("groupedOptions") or ca.get("grouped_options")
        if isinstance(grp, list):
            for g in grp:
                if isinstance(g, dict) and isinstance(g.get("options"), list):
                    for o in g["options"]:
                        if isinstance(o, dict):
                            _ingest_catalog_option(o, name_dummy, by_cid)
    return by_cid


def _catalog_name_value_map(row: dict) -> dict[str, str]:
    """编辑页「商品属性」catalog_attrs_json.options + product_specs_kv_json，键为俄文等属性名。"""
    out: dict[str, str] = {}
    cid_dummy: dict[int, str] = {}
    ca = _parse_json_if_str(row.get("catalog_attrs_json"))
    if isinstance(ca, dict):
        opts = ca.get("options")
        if isinstance(opts, list):
            for o in opts:
                if not isinstance(o, dict):
                    continue
                _ingest_catalog_option(o, out, cid_dummy)
    kv = _parse_json_if_str(row.get("product_specs_kv_json"))
    if isinstance(kv, dict):
        for k, v in kv.items():
            kn = str(k).strip()
            if not kn or v is None:
                continue
            vs = str(v).strip()
            if vs and kn not in out:
                out[kn] = vs
    return out


def _schema_item_name(it: dict) -> str:
    return str(it.get("name") or it.get("charcName") or it.get("title") or "").strip()


def _schema_charc_id(it: dict) -> int | None:
    for k in ("charcID", "charcId", "charc_id", "id", "ID"):
        if k not in it:
            continue
        v = it.get(k)
        try:
            n = int(v)
            if n > 0:
                return n
        except (TypeError, ValueError):
            continue
    return None


_CHARC_OFFICIAL_NAME_MAPS_CACHE: dict[int, tuple[float, dict[int, str], dict[int, str]]] = {}
_CHARC_OFFICIAL_NAME_MAPS_TTL = 3600.0


def _charc_data_to_id_name_map(data: Any) -> dict[int, str]:
    out: dict[int, str] = {}
    for it in normalize_charcs_schema_to_list(data if isinstance(data, (list, dict)) else None):
        if not isinstance(it, dict):
            continue
        cid = _schema_charc_id(it)
        nm = _schema_item_name(it)
        if cid is not None and nm:
            out[cid] = nm
    return out


def _official_charc_name_maps_by_id(subject_id: int) -> tuple[dict[int, str], dict[int, str]]:
    """
    与官方 GET /content/v2/object/charcs/{subjectId} 一致：仅用语义稳定的 charcID；
    name 仅用于和本地 catalog.options[].name 对齐，取官方 locale=ru / en（文档支持 ru|en|zh），
    不使用入库模板里随 locale 变化的中文名去查 catalog。
    """
    try:
        sid = int(subject_id)
    except (TypeError, ValueError):
        return {}, {}
    if sid <= 0:
        return {}, {}
    now = time.monotonic()
    hit = _CHARC_OFFICIAL_NAME_MAPS_CACHE.get(sid)
    if hit and (now - hit[0]) < _CHARC_OFFICIAL_NAME_MAPS_TTL:
        return hit[1], hit[2]
    try:
        try:
            from config import get_api_token
        except ImportError:
            from wb.config import get_api_token
    except ImportError:
        return {}, {}
    tok = get_api_token()
    if not tok:
        return {}, {}
    ru_map: dict[int, str] = {}
    en_map: dict[int, str] = {}
    rr = get_subject_charcs(tok, sid, locale="ru")
    if rr.get("success") and rr.get("data") is not None:
        ru_map = _charc_data_to_id_name_map(rr.get("data"))
    er = get_subject_charcs(tok, sid, locale="en")
    if er.get("success") and er.get("data") is not None:
        en_map = _charc_data_to_id_name_map(er.get("data"))
    _CHARC_OFFICIAL_NAME_MAPS_CACHE[sid] = (now, ru_map, en_map)
    return ru_map, en_map


def _schema_item_required(it: dict) -> bool:
    return bool(it.get("required") or it.get("isRequired") or it.get("isMandatory"))


def _schema_item_multi(it: dict) -> bool:
    return bool(
        it.get("multiselect")
        or it.get("multiSelect")
        or it.get("isMultiple")
        or (
            it.get("maxCount") is not None
            and it.get("maxCount") != 0
            and it.get("maxCount") != 1
        )
    )


def _schema_item_option_rows(it: dict) -> list[dict[str, Any]]:
    """与 edit-product.js schemaItemOptionRows 对齐，得到 {value, label, altNames?}。"""
    opts = it.get("dictionary") or it.get("values") or it.get("variants") or it.get("options")
    if opts is None and isinstance(it.get("charcValues"), list):
        opts = it["charcValues"]
    if isinstance(opts, dict):
        opts = [
            v if isinstance(v, dict) else {"value": str(k), "label": str(v if v is not None else k)}
            for k, v in opts.items()
        ]
    if not isinstance(opts, list):
        return []
    seen: set[str] = set()
    out: list[dict[str, Any]] = []
    for x in opts:
        row: dict[str, Any] | None = None
        if isinstance(x, str):
            s = x.strip()
            if s:
                row = {"value": s, "label": s}
        elif isinstance(x, dict):
            val = x.get("value")
            if val is not None and str(val).strip() != "":
                val_s = str(val).strip()
            else:
                val_s = ""
            lab = (
                str(x.get("name") or "").strip()
                or str(x.get("title") or "").strip()
                or str(x.get("label") or "").strip()
            )
            if not val_s and lab:
                val_s = lab
            if not val_s:
                cid = x.get("id")
                if cid is not None and str(cid).strip() != "":
                    val_s = str(cid).strip()
                    if not lab:
                        lab = str(x.get("name") or x.get("title") or val_s).strip() or val_s
            if not val_s:
                continue
            if not lab:
                lab = val_s
            row = {"value": val_s, "label": lab}
            an = x.get("altNames")
            if isinstance(an, list) and an:
                row["altNames"] = [str(a).strip() for a in an if str(a).strip()]
        else:
            t = str(x or "").strip()
            if t:
                row = {"value": t, "label": t}
        if not row:
            continue
        vk = row["value"]
        if vk in seen:
            continue
        seen.add(vk)
        out.append(row)
    return out


def _token_matches_dictionary_row(row: dict, token: str) -> bool:
    t = token.strip()
    if not t:
        return False
    t_low = t.casefold()
    val = str(row.get("value") or "").strip()
    lab = str(row.get("label") or "").strip()
    if t == val or t == lab:
        return True
    if t_low == val.casefold() or t_low == lab.casefold():
        return True
    for a in row.get("altNames") or []:
        if isinstance(a, str) and a.strip() and t_low == a.strip().casefold():
            return True
    return False


def _coerce_dictionary_token_to_upload_value(rows: list[dict], token: str) -> Any | None:
    """在字典行中匹配 token，优先返回 int id（WB 枚举值），否则返回原文字符串。"""
    t = token.strip()
    if not t:
        return None
    if t.isdigit():
        for r in rows:
            if str(r.get("value") or "").strip() == t:
                try:
                    return int(t)
                except ValueError:
                    return t
    for r in rows:
        if not _token_matches_dictionary_row(r, t):
            continue
        vs = str(r.get("value") or "").strip()
        if vs.isdigit():
            try:
                return int(vs)
            except ValueError:
                return vs
        return vs
    return None


def _normalize_charc_scalar_text(raw: str) -> str:
    """WB 数字类特征常拒多行/整段描述：只取首行。"""
    s = (raw or "").strip()
    if not s:
        return ""
    return s.replace("\r\n", "\n").split("\n", 1)[0].strip()


def _extract_first_number(text: str) -> float | None:
    if not text or not str(text).strip():
        return None
    t = str(text).strip().replace("\u00a0", " ")
    m = re.search(r"[-+]?\d+(?:[.,]\d+)?", t.replace(",", "."))
    if not m:
        return None
    try:
        return float(m.group(0).replace(",", "."))
    except ValueError:
        return None


def _schema_item_prefers_scalar_number(it: dict) -> bool:
    ct = it.get("charcType")
    if isinstance(ct, int) and ct == 4:
        return True
    t = str(it.get("type") or it.get("valueType") or it.get("charcType") or "").lower()
    if re.search(r"number|numeric|int|float|decimal|digit", t):
        return True
    name = _schema_item_name(it)
    nl = name.casefold()
    for hint in (
        "重量",
        "克",
        "g)",
        "g）",
        "(g)",
        "鞋底高度",
        "鞋跟高",
        "高度",
        "толщина",
        "высота",
        "вес",
    ):
        if hint.casefold() in nl:
            return True
    return False


def _coerce_number_for_charc(n: float) -> int | float:
    if math.isfinite(n) and abs(n - round(n)) < 1e-9:
        return int(round(n))
    return round(n, 6)


def _charc_value_for_upload(it: dict, raw: str, multi: bool) -> Any | None:
    raw = _normalize_charc_scalar_text(str(raw))
    if not raw:
        return None
    rows = _schema_item_option_rows(it)
    prefers_num = _schema_item_prefers_scalar_number(it)
    parts = [p.strip() for p in raw.split(",") if p.strip()]
    if not parts:
        parts = [raw]
    if rows:
        resolved: list[Any] = []
        for p in parts:
            pn = _normalize_charc_scalar_text(p)
            v = _coerce_dictionary_token_to_upload_value(rows, pn)
            if v is None:
                v = pn
            resolved.append(v)
        if multi:
            return resolved
        v0 = resolved[0]
        if prefers_num and isinstance(v0, str):
            num = _extract_first_number(v0)
            if num is not None:
                return _coerce_number_for_charc(num)
        return v0
    if prefers_num:
        num = _extract_first_number(parts[0])
        if num is not None:
            if multi:
                out_nums: list[int | float] = [_coerce_number_for_charc(num)]
                for p in parts[1:]:
                    n2 = _extract_first_number(p)
                    if n2 is not None:
                        out_nums.append(_coerce_number_for_charc(n2))
                return out_nums if len(out_nums) > 1 else out_nums[0]
            return _coerce_number_for_charc(num)
    if multi:
        return parts
    if len(parts) > 1:
        return parts[0]
    return parts[0]


def _wb_characteristic_entry(charc_id: int, value: Any) -> dict[str, Any]:
    """POST /content/v2/cards/upload 常见形态：{ \"id\": charcID, \"value\": … }。"""
    return {"id": charc_id, "value": value}


# WB 2026-05 起把这些"包装毛重"类目特征废弃，包装重量/尺寸只能通过 dimensions/weightBrutto
# 字段提交。如果还在 characteristics[] 里发，WB 会以「Параметр «Вес с упаковкой» теперь нужно
# передавать в variants[i].dimensions[j].weightBrutto в киллограммах」HTTP 400 拒收（错误信息有
# 误导性 —— 实际是这个 deprecated chrtId 被识别才报）。本套 ID 实测于 2026-05 通过 cards/upload
# 二分定位：用脚本 scripts/replay_payload.py + --strip char_id=88952 复现/反复验证。
# 若以后 WB 又废弃别的 chrtId，往这里补即可（也可用环境变量 WB_DEPRECATED_PUBLISH_CHARC_IDS 覆盖）。
_WB_DEPRECATED_PUBLISH_CHARC_IDS: frozenset[int] = frozenset({
    # 「Вес с упаковкой」(包装毛重) —— WB 2026-05 起统一迁到 variant.dimensions.weightBrutto，
    # 不同类目用不同的 chrtId，所以这里把同族 ID 全列上。仍保留按名字匹配的兜底（_is_deprecated_charc_name）。
    88952,  # 实测 subject 777（手机配件）
    88953,  # 实测 subject 523（游戏 / 数字订阅）
    # 这一族的 chrtId 估计还有 88954 / 88955 / ...（不同类目 catalog），但官方文档没列全。
    # 所以下面 _is_deprecated_charc_name 也按"Вес с упаковкой"名字匹配兜底。
})

# 名字关键字（不区分大小写）：只要 schema 里这条 charc 的 name 命中，就视为已废弃，跳过提交。
# 覆盖俄文 / 英文 / 中文常见称谓，未来 WB 又出新 ID 也能自动屏蔽。
_WB_DEPRECATED_PUBLISH_CHARC_NAMES_RE = re.compile(
    r"вес\s*с\s*упаковк|weight.*pack|包装\s*[毛净]?\s*重|gross\s*weight",
    re.IGNORECASE,
)


def _is_deprecated_charc_name(name: str) -> bool:
    if not name:
        return False
    try:
        return bool(_WB_DEPRECATED_PUBLISH_CHARC_NAMES_RE.search(name))
    except Exception:
        return False


def _wb_deprecated_publish_charc_ids() -> frozenset[int]:
    """允许环境变量覆盖：WB_DEPRECATED_PUBLISH_CHARC_IDS=88952,88953,..."""
    raw = (os.environ.get("WB_DEPRECATED_PUBLISH_CHARC_IDS") or "").strip()
    if not raw:
        return _WB_DEPRECATED_PUBLISH_CHARC_IDS
    out: set[int] = set()
    for s in raw.split(","):
        s = s.strip()
        if not s:
            continue
        try:
            out.add(int(s))
        except ValueError:
            continue
    return frozenset(out) if out else _WB_DEPRECATED_PUBLISH_CHARC_IDS


def build_characteristics_for_upload(row: dict) -> tuple[list[dict[str, Any]], list[str]]:
    """
    组装 POST cards/upload|update 的 characteristics：每条为官方要求的 { \"id\": charcID, \"value\": … }。
    从本地 catalog 取值顺序（与官方「以 charcID 为准」一致）：
    ① catalog.options 中已带 charcID 的项；② 官方 charcs locale=ru 的 name；③ 官方 charcs locale=en 的 name。
    不再用入库 charcs 模板里的展示名（如中文）去查 catalog，避免非官方键对齐。
    会自动剔除已废弃的发布 characteristics（如 88952「包装毛重」），它们已迁到 dimensions.weightBrutto。
    返回 (entries, missing_required_names)。missing 非空时应阻止发布并提示用户。
    """
    deprecated = _wb_deprecated_publish_charc_ids()
    schema = normalize_charcs_schema_to_list(row.get("charcs_schema_json"))
    cmap = _catalog_name_value_map(row)
    cmap_cid = _catalog_charc_id_value_map(row)
    entries: list[dict[str, Any]] = []
    missing_req: list[str] = []
    if not schema:
        return entries, missing_req
    ru_by_id: dict[int, str] = {}
    en_by_id: dict[int, str] = {}
    sid_raw = row.get("subject_id")
    if sid_raw is not None:
        try:
            ru_by_id, en_by_id = _official_charc_name_maps_by_id(int(sid_raw))
        except (TypeError, ValueError):
            pass
    for it in schema:
        if not isinstance(it, dict):
            continue
        cid = _schema_charc_id(it)
        if cid is None:
            continue
        _name_for_dep_check = _schema_item_name(it)
        if cid in deprecated or _is_deprecated_charc_name(_name_for_dep_check):
            # 已废弃的 publish 特征（按 ID 或按"Вес с упаковкой"名字匹配兜底）：跳过，不进 cards/upload。
            # 已被迁到 variant.dimensions.weightBrutto；真值仍由 _dimensions_for_wb_upload 走 dimensions 字段提交，不会丢数据。
            _publish_log(
                f"characteristics: 跳过已废弃的发布特征 chrtId={cid} name={_name_for_dep_check!r}（已迁到 dimensions/weightBrutto）"
            )
            continue
        label = _name_for_dep_check or f"charcID {cid}"
        raw = cmap_cid.get(cid) if cid is not None else None
        if not raw or not str(raw).strip():
            ru_nm = ru_by_id.get(cid) if ru_by_id else None
            if ru_nm:
                raw = cmap.get(ru_nm)
        if not raw or not str(raw).strip():
            en_nm = en_by_id.get(cid) if en_by_id else None
            if en_nm:
                raw = cmap.get(en_nm)
        if not raw or not str(raw).strip():
            if _schema_item_required(it):
                missing_req.append(label)
            continue
        multi = _schema_item_multi(it)
        val = _charc_value_for_upload(it, str(raw), multi)
        if val is None:
            if _schema_item_required(it):
                missing_req.append(label)
            continue
        entries.append(_wb_characteristic_entry(cid, val))
    return entries, missing_req


def _int_wb_kopecks(val: Any) -> int | None:
    """将尺码行里的价格字段解析为正整数戈比；无法解析或 <=0 则 None。"""
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, int):
        return val if val > 0 else None
    if isinstance(val, float):
        if val != val or val == float("inf") or val <= 0:
            return None
        return int(round(val))
    s = str(val).strip().replace(",", ".")
    if not s:
        return None
    try:
        v = int(round(float(s)))
    except ValueError:
        return None
    return v if v > 0 else None


def _wb_task_price_int_from_kopecks(k: int) -> int:
    """
    与原先 price.basic / price.product（整数×100）链路一致：÷100 四舍五入为 upload/task 用的整数价。
    数值来源已改为 publish_basic_cny / publish_price_cny（元×100 同形制），不再读俄币字段。
    """
    return max(1, int(round(float(k) / 100.0)))


def _wb_prices_api_ruble_value_to_kopecks(v: Any) -> int | None:
    """list/goods/filter 里 sizes[].price、discountedPrice 等卢布小数 → 戈比。"""
    if v is None:
        return None
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    if x <= 0:
        return None
    return int(round(x * 100.0))


def _wb_list_goods_sizes_to_strike_task_int(sizes: list) -> int | None:
    """
    价库 GET list/goods/filter 返回的 sizes[] → upload/task 的 price 整数（折前）。
    与 api_server._wb_sizes_min_final_and_strike_kopecks 口径一致：取最低成交价对应行的 price（折前）。
    """
    if not isinstance(sizes, list) or not sizes:
        return None
    best_f: int | None = None
    best_sk: int | None = None
    for s in sizes:
        if not isinstance(s, dict):
            continue
        sk = _wb_prices_api_ruble_value_to_kopecks(s.get("price"))
        disc_raw = s.get("discountedPrice")
        if disc_raw is None:
            disc_raw = s.get("discounted_price")
        fk = _wb_prices_api_ruble_value_to_kopecks(disc_raw)
        if fk is None or fk <= 0:
            fk = sk
        if fk is None or fk <= 0:
            continue
        if best_f is None or fk < best_f:
            best_f = fk
            best_sk = sk
    if best_f is None:
        return None
    strike_k = best_sk if (best_sk is not None and best_sk > 0) else best_f
    return _wb_task_price_int_from_kopecks(int(strike_k))


def _size_row_kopecks_from_publish_cny_fields(s: dict) -> tuple[int | None, int | None]:
    """
    只读 publish_basic_cny、publish_price_cny（人民币元）→ 转成与 WB 库字段同形制的整数（元×100，四舍五入），
    再交给 _wb_task_price_int_from_kopecks。发布算法与旧版戈比÷100 一致，仅「取价字段」换成人民币列。
    """
    bk: int | None = None
    pk: int | None = None
    raw_p = s.get("publish_price_cny")
    if raw_p is not None:
        try:
            v = float(raw_p)
            if v > 0 and v <= 1_000_000_000:
                pk = int(round(v * 100.0))
        except (TypeError, ValueError):
            pass
    raw_b = s.get("publish_basic_cny")
    if raw_b is not None:
        try:
            v = float(raw_b)
            if v > 0 and v <= 1_000_000_000:
                bk = int(round(v * 100.0))
        except (TypeError, ValueError):
            pass
    return (bk, pk)


def _discount_pct_expected_from_publish_row_kopecks(s: dict) -> int | None:
    """与 upload/task 同源：publish 字段推出的整数×100 经 ÷100 后算期望折扣%。"""
    bk, pk = _size_row_kopecks_from_publish_cny_fields(s)
    if pk is None or pk <= 0:
        return None
    pr = _wb_task_price_int_from_kopecks(int(pk))
    if bk is None or bk <= 0:
        return 0
    br = _wb_task_price_int_from_kopecks(int(bk))
    if br < pr:
        return None
    if br == pr:
        return 0
    pct = int(round((1.0 - float(pr) / float(br)) * 100.0))
    return max(0, min(99, pct))


def _kopecks_from_publish_cny(s: dict) -> tuple[int | None, str]:
    """
    publish_price_cny（元）：四舍五入为**整数元**写入 WB price 字段，
    **不 ×100、不换算卢布**（与「人民币是多少就多少」一致，仅取整）。
    """
    raw = s.get("publish_price_cny")
    if raw is None:
        return None, ""
    try:
        cny = float(raw)
    except (TypeError, ValueError):
        return None, ""
    if cny <= 0 or cny > 1_000_000_000:
        return None, ""
    k = int(round(cny))
    if k <= 0:
        return None, ""
    return k, "publish_price_cny整数元(不×100不换算)"


def _kopecks_from_publish_basic_cny(s: dict) -> tuple[int | None, str]:
    """划线 publish_basic_cny（元）：同上，整数元。"""
    raw = s.get("publish_basic_cny")
    if raw is None:
        return None, ""
    try:
        cny = float(raw)
    except (TypeError, ValueError):
        return None, ""
    if cny <= 0 or cny > 1_000_000_000:
        return None, ""
    k = int(round(cny))
    if k <= 0:
        return None, ""
    return k, "publish_basic_cny整数元(不×100不换算)"


def _discount_pct_from_publish_cny_pair(s: dict) -> int | None:
    """
    同时存在 publish_basic_cny（划线¥）与 publish_price_cny（最终¥）时，
    按人民币直接算卖家折扣%（与编辑页「折扣」语义一致，不依赖戈比截断差）。
    返回 None 表示仅单行 ¥ 或缺字段，由其它分支算折扣。
    """
    raw_b = s.get("publish_basic_cny")
    raw_f = s.get("publish_price_cny")
    if raw_b is None or raw_f is None:
        return None
    try:
        b = float(raw_b)
        f = float(raw_f)
    except (TypeError, ValueError):
        return None
    if b <= 0 or f <= 0:
        return None
    if f > b * 1.000001:
        return None
    pct = int(round((1.0 - f / b) * 100.0))
    if pct < 0:
        pct = 0
    if pct > 99:
        pct = 99
    return pct


def _resolve_size_row_price_kopecks(s: dict) -> tuple[int | None, str]:
    """写入 sizes[].price 的正整数：仅 publish_price_cny（整数元），不用采集戈比。"""
    return _kopecks_from_publish_cny(s)


def _prices_discount_api_enabled() -> bool:
    return (os.environ.get("WB_PUBLISH_PRICES_DISCOUNTS") or "1").strip().lower() not in (
        "0",
        "false",
        "no",
        "off",
    )


def _resolve_size_row_price_kopecks_for_cards_upload(s: dict) -> tuple[int | None, str]:
    """
    content/v2/cards/upload 的 sizes[].price：有 publish_price_cny 时与 upload/task 同口径；
    否则与 _resolve_size_row_price_kopecks 一致（仅人民币发布字段）。有折扣且开 task 时折前同 publish_basic_cny。
    """
    bk, pk = _size_row_kopecks_from_publish_cny_fields(s)
    if pk is not None and pk > 0:
        sale_k = _wb_task_price_int_from_kopecks(int(pk))
        sale_src = "publish_price_cny（与task同÷100口径）"
    else:
        sale_k, sale_src = _resolve_size_row_price_kopecks(s)
    if sale_k is None or sale_k <= 0:
        return None, ""
    if not _prices_discount_api_enabled():
        return sale_k, sale_src
    pair = _wb_upload_task_price_discount_from_publish_cny(s)
    if not pair:
        return sale_k, sale_src
    _price_task, disc = pair
    if disc <= 0:
        return sale_k, sale_src
    if bk is not None and bk > 0:
        sk = _wb_task_price_int_from_kopecks(int(bk))
        if sk >= sale_k:
            return sk, "publish_basic_cny（与task同÷100口径）（建卡折前）"
    return sale_k, sale_src


def _first_publishable_size_row_for_prices(row: dict, vendor_code: str) -> dict | None:
    """与 build_cards_payload 一致：首条参与建卡且含有效售价的尺码行（用于 nm 级 price+discount）。"""
    subject_id = row.get("subject_id")
    if subject_id is None:
        return None
    sid = int(subject_id)
    dimless = _row_is_dimensionless_publish(row, sid)
    sizes_list = row.get("sizes_json")
    if not isinstance(sizes_list, list):
        return None
    for s in sizes_list:
        if not isinstance(s, dict):
            continue
        tech = _size_row_tech_for_upload(s, row, vendor_code)
        if not dimless and not tech:
            continue
        price_k, _ = _resolve_size_row_price_kopecks(s)
        if price_k is None or price_k <= 0:
            continue
        return s
    return None


def _wb_upload_task_price_discount_from_publish_cny(s: dict) -> tuple[int, int] | None:
    """
    POST /api/v2/upload/task：算法与原先读 price.basic/product（÷100）完全一致；
    仅把数据来源换成 publish_basic_cny / publish_price_cny（元→×100 同形制后再 ÷100）。
    """
    bk, pk = _size_row_kopecks_from_publish_cny_fields(s)
    if pk is None or pk <= 0:
        return None
    sale_int = _wb_task_price_int_from_kopecks(int(pk))
    if bk is None or bk <= 0:
        return (sale_int, 0)
    before_int = _wb_task_price_int_from_kopecks(int(bk))
    if before_int < sale_int:
        return None
    if before_int == sale_int:
        return (before_int, 0)
    pct = int(round((1.0 - float(sale_int) / float(before_int)) * 100.0))
    return (before_int, max(0, min(99, pct)))


def _upload_task_http_redundant_after_cards_upload(
    out: dict[str, Any],
    row: dict,
    vendor: str,
) -> bool:
    """
    本轮已成功 POST content/v2/cards/upload 且 sizes[].price 已按 _resolve_size_row_price_kopecks_for_cards_upload
    写入时：若 nm 级卖家折扣为 0%，则 POST /api/v2/upload/task 仅重复同一价格，不再请求。
    非零折扣必须由 upload/task 提交（官方价折接口带 discount），不跳过。
    """
    if not out.get("wb_cards_upload_wrote_sizes_prices"):
        return False
    if not _prices_discount_api_enabled():
        return False
    s = _first_publishable_size_row_for_prices(row, vendor)
    if not s or s.get("publish_price_cny") is None:
        return False
    pair = _wb_upload_task_price_discount_from_publish_cny(s)
    if not pair:
        return False
    _pt, disc = pair
    return int(disc) == 0


def _publish_prices_discount_task(
    token: str,
    row: dict,
    seller_nm_id: int,
    vendor_code: str,
) -> tuple[bool, str]:
    """
    调用 discounts-prices-api.wildberries.ru POST /api/v2/upload/task。
    **折扣**：仍由本地 publish_basic_cny / publish_price_cny 推导 discount%。
    **折前价 price**：优先从价库 GET list/goods/filter 读取（与建卡写入的 sizes[].price 一致），
    不再在第二步用人民币重算折前整数；价库暂未同步时回退为与建卡同源的本地推算（与 _wb_upload_task_price_discount_from_publish_cny 的 price 一致）。
    多尺码不同价时仅取与建卡相同的首条尺码（nm 级接口限制）；分尺码价需另接 /api/v2/upload/task/size。
    """
    flag = (os.environ.get("WB_PUBLISH_PRICES_DISCOUNTS") or "1").strip().lower()
    if flag in ("0", "false", "no", "off"):
        return True, "已跳过 prices/discount（WB_PUBLISH_PRICES_DISCOUNTS=0）"

    s = _first_publishable_size_row_for_prices(row, vendor_code)
    if not s:
        return True, "无首条有效尺码，跳过 prices/discount"

    if s.get("publish_price_cny") is None:
        return True, "upload/task：尺码行缺 publish_price_cny（最终价¥），已跳过 prices/discount"

    bk, pk = _size_row_kopecks_from_publish_cny_fields(s)
    if pk is not None and pk > 0 and bk is not None and bk > 0:
        br_c = _wb_task_price_int_from_kopecks(int(bk))
        pr_c = _wb_task_price_int_from_kopecks(int(pk))
        if br_c < pr_c:
            return False, "upload/task：划线（publish_basic_cny÷100口径）须≥ 售价（publish_price_cny÷100口径）"

    expected_pct = _discount_pct_expected_from_publish_row_kopecks(s)
    pair = _wb_upload_task_price_discount_from_publish_cny(s)
    if not pair:
        if expected_pct is not None and expected_pct > 0:
            return False, "应有折扣但未能生成 upload/task（请检查 publish_basic_cny / publish_price_cny）"
        return True, "无法从 publish_*_cny 生成 upload/task，已跳过"

    price_task, disc = pair
    if expected_pct is not None and expected_pct > 0 and int(disc) <= 0:
        return False, (
            f"推导应有折扣 {expected_pct}% ，但实际 discount={int(disc)}%，已拒绝提交"
        )
    nm = int(seller_nm_id)

    price_for_task = int(price_task)
    price_note = "本地推算折前（价库未返回，与建卡同源）"
    list_retries = max(1, min(_env_int("WB_PUBLISH_TASK_PRICE_FROM_LIST_RETRIES", 8), 30))
    list_sleep = max(0.0, min(_env_float("WB_PUBLISH_TASK_PRICE_FROM_LIST_SLEEP_SEC", 1.0), 30.0))
    for li in range(list_retries):
        pres = prices_list_goods_filter_by_nm(token, nm)
        if pres.get("success"):
            szl = pres.get("sizes") or []
            p_list = _wb_list_goods_sizes_to_strike_task_int(szl if isinstance(szl, list) else [])
            if p_list is not None and p_list > 0:
                price_for_task = int(p_list)
                price_note = "价库 list/goods 折前（建卡已写价，本步只带 discount）"
                break
        if li + 1 < list_retries and list_sleep > 0:
            time.sleep(list_sleep)

    goods = [{"nmID": nm, "price": int(price_for_task), "discount": int(disc)}]
    _publish_log(
        f"调用 POST /api/v2/upload/task：nmID={nm} price={price_for_task}（{price_note}；"
        f"publish 参考 basic={bk!s} product={pk!s}） discount={disc}% "
        f"expected_discount={expected_pct if expected_pct is not None else 'n/a'} …"
    )

    # 默认仅 1 次请求：失败即结束，避免长时间 sleep 阻塞同批后续 SKU。可调大 WB_PUBLISH_PRICES_DISCOUNT_RETRIES；硬上限 10。
    retries = max(1, min(_env_int("WB_PUBLISH_PRICES_DISCOUNT_RETRIES", 1), 10))
    sleep_sec = _env_float("WB_PUBLISH_PRICES_DISCOUNT_RETRY_SEC", 8.0)
    sleep_sec = max(0.0, min(sleep_sec, 120.0))
    last_err = ""
    used = 0
    for attempt in range(retries):
        used = attempt + 1
        if attempt > 0 and sleep_sec > 0:
            _publish_log(
                f"prices/discount 重试 {attempt + 1}/{retries}，间隔 {sleep_sec:g}s …"
            )
            time.sleep(sleep_sec)
        r = discounts_prices_upload_task(token, goods)
        full_pd = (os.environ.get("WB_PUBLISH_LOG_PRICES_FULL") or "").strip().lower() in (
            "1",
            "true",
            "yes",
            "on",
        )
        if full_pd:
            _publish_log_wb_response(f"prices/discount 第{attempt + 1}次", r, max_len=8000)
        elif _publish_compact_log() and r.get("success"):
            tid = None
            data_r = r.get("data")
            if isinstance(data_r, dict):
                tid = data_r.get("id") or data_r.get("taskId")
            _publish_log(
                f"prices/discount 第{attempt + 1}次 OK http={r.get('http_status')} nmID={nm} "
                f"task_id={tid if tid is not None else 'n/a'}"
            )
        else:
            _publish_log_wb_response(f"prices/discount 第{attempt + 1}次", r, max_len=8000)
        if r.get("success"):
            return True, f"已提交 upload/task：price={price_for_task}、discount={disc}%（口径见上方日志）"
        last_err = (r.get("error") or "未知错误")[:800]
        hs = r.get("http_status")
        try:
            hi = int(hs) if hs is not None else None
        except (TypeError, ValueError):
            hi = None
        # 业务/客户端 4xx 与 429：不再 sleep 重试，本条尽快失败，不耽误合并降级里后续 nm
        if hi is not None and hi in (400, 401, 403, 404, 409, 422, 429):
            _publish_log(
                f"prices/discount：HTTP {hi} 不再重试（已试 {used}/{retries}），避免阻塞后续 SKU"
            )
            break
    return False, f"prices/discount 失败（{used} 次）: {last_err}"


def _apply_prices_discount_step(
    out: dict[str, Any],
    token: str,
    row: dict,
    vendor: str,
) -> bool:
    """
    在 out['new_nm_id'] 已有卖家 nmID 时调用价格折扣接口。
    WB_PUBLISH_PRICES_DISCOUNTS_STRICT=1 且失败时：out['ok']=False、out['error']，仍返回 True 以便继续写库存。
    """
    nm = out.get("new_nm_id")
    if nm is None:
        out["prices_discount_ok"] = None
        out["prices_discount_log"] = "无 seller_nmID，未调用 /api/v2/upload/task"
        return True
    ok_pd, log_pd = _publish_prices_discount_task(token, row, int(nm), vendor)
    out["prices_discount_ok"] = ok_pd
    out["prices_discount_log"] = log_pd
    strict = (os.environ.get("WB_PUBLISH_PRICES_DISCOUNTS_STRICT") or "0").strip().lower() in (
        "1",
        "true",
        "yes",
    )
    if strict and not ok_pd:
        out["ok"] = False
        out["error"] = log_pd[:2000]
        # 仍返回 True，让上层继续尝试写库存；若库存写入成功则整条标记成功
        return True
    return ok_pd


def _promote_publish_ok_if_marketplace_stock_succeeded(out: dict[str, Any]) -> None:
    """Marketplace 计划库存已成功提交时，本条发布整体视为成功（价折等步骤的非致命失败不阻断）。"""
    if out.get("pending_stock_ok") is True:
        out["ok"] = True
        out["error"] = ""


def _apply_prices_and_stock_if_seller_photos_gt2(
    out: dict[str, Any],
    token: str,
    row: dict,
    vendor: str,
    *,
    local_media_upload_all_ok: bool | None = None,
    prefetched_seller_card: dict | None = None,
    skip_photo_gate_for_stock: bool = False,
) -> bool:
    """
    发布后写 prices/discount 与计划库存：
    1）按 get/cards/list 解析该 nm 在卖家侧的「图片张数」；
    2）可选：本次流程内 media/file 是否已全部成功（local_media_upload_all_ok）。

    规则：
    - prices/discount：有 seller nmID 时，若本轮建卡已写 sizes[].price 且卖家折扣为 0%，不再 POST /api/v2/upload/task；
      否则调用一次 /api/v2/upload/task（price 与 discount 同一请求，与官方一致）。
    - 计划库存：满足 **任一** 条件才写（防止卡片尚未可见时库存写入失败）：
    - 列表解析张数 **> 2**；或
    - local_media_upload_all_ok 为 True（本次挂图已全部成功，避免列表 JSON 滞后/精简导致数成 0）。
    - skip_photo_gate_for_stock=True（仅 Excel 无图发布 no_card_media）：不校验张数/挂图，定位到卖家卡后直接写库存。

    若 Marketplace 库存已成功写入（pending_stock_ok=True），则本条 out['ok'] 置 True，不因价折单独失败判整条失败。
    """
    try:
        nm = out.get("new_nm_id")
        if nm is None:
            # 没有 seller nm 时无法写价/库存（保持原有语义）
            return _apply_prices_discount_step(out, token, row, vendor)

        # 1) 价折：零折扣且本轮建卡已提交同口径 price 时不重复请求 upload/task
        if _upload_task_http_redundant_after_cards_upload(out, row, vendor):
            msg = (
                "本轮建卡已提交 sizes[].price，且卖家折扣为 0%，不再 POST /api/v2/upload/task。"
            )
            out["prices_discount_ok"] = True
            out["prices_discount_log"] = msg
            _publish_log(msg)
        else:
            _apply_prices_discount_step(out, token, row, vendor)

        # 2) 若未设置计划库存，直接成功返回
        amt = _parse_pending_stock_amount(row)
        if amt is None:
            out["pending_stock_ok"] = None
            out["pending_stock_log"] = "未设置计划库存，跳过 Marketplace 库存写入"
            return True

        max_pg = _env_int("WB_PUBLISH_STOCK_CARD_LIST_MAX_PAGES", 20)
        if prefetched_seller_card is not None and isinstance(prefetched_seller_card, dict):
            card = prefetched_seller_card
            err_fc = ""
        else:
            card, err_fc = _find_seller_card_by_nm(token, int(nm), max_pages=max_pg)
        if not card:
            msg = f"无法在卖家商品列表定位 nmID={nm}（{err_fc or '未知'}），跳过库存写入"
            out["pending_stock_ok"] = None
            out["pending_stock_log"] = msg[:500]
            return True

        cnt = count_photos_on_seller_card_for_nm(card, int(nm))
        try:
            out["seller_list_photo_count"] = int(cnt)
        except (TypeError, ValueError):
            out["seller_list_photo_count"] = cnt
        if skip_photo_gate_for_stock:
            _publish_log(
                f"Excel 无图发布：跳过列表图片张数门控，nmID={nm} 列表解析张数={cnt}，直接写库存"
            )
            return _apply_pending_stock_after_publish(out, token, row, seller_card=card)
        list_ok = cnt > 2
        local_ok = bool(local_media_upload_all_ok)
        _publish_log(
            f"写库存前：nmID={nm} 列表解析图片张数={cnt}（>2 则满足）；"
            f"本次挂图全部成功={local_ok!r}（任一满足则写库存）"
        )
        if not list_ok and not local_ok:
            msg = (
                f"卖家 nmID={nm} 列表解析 {cnt} 张（须>2），且本次未记录挂图全部成功，已跳过库存写入"
            )
            out["pending_stock_ok"] = None
            out["pending_stock_log"] = msg[:500]
            return True

        return _apply_pending_stock_after_publish(out, token, row, seller_card=card)
    finally:
        _promote_publish_ok_if_marketplace_stock_succeeded(out)


def _wb_publish_media_strict_require_all_uploads_ok() -> bool:
    """为 1 时：挂图须张张成功才继续；默认 0：与库存门控一致，列表解析>2 张也可继续。"""
    return (os.environ.get("WB_PUBLISH_MEDIA_STRICT_ALL_OK") or "0").strip().lower() in (
        "1",
        "true",
        "yes",
        "on",
    )


def _try_continue_publish_after_partial_media_upload(
    token: str,
    seller_nm_id: int,
    out: dict[str, Any],
    row: dict,
    vendor: str,
) -> bool:
    """
    本次 media/file 未全部成功时：拉卖家列表数该 nm 主图张数；
    与 _apply_prices_and_stock_if_seller_photos_gt2 写库存门控一致——**>2 张**则继续改价/库存并视为发布成功。
    """
    if _wb_publish_media_strict_require_all_uploads_ok():
        _publish_log(
            f"挂图未全成功：seller_nm_id={seller_nm_id} 已设 WB_PUBLISH_MEDIA_STRICT_ALL_OK=1，"
            "不允许按列表张数兜底，本条失败"
        )
        return False
    max_pg = _env_int("WB_PUBLISH_STOCK_CARD_LIST_MAX_PAGES", 20)
    card_fc, _e2 = _find_seller_card_by_nm(token, int(seller_nm_id), max_pages=max_pg)
    cnt = (
        count_photos_on_seller_card_for_nm(card_fc, int(seller_nm_id))
        if card_fc
        else 0
    )
    try:
        out["seller_list_photo_count"] = int(cnt)
    except (TypeError, ValueError):
        out["seller_list_photo_count"] = cnt
    if not card_fc:
        _publish_log(
            f"挂图未全成功且无法兜底：seller_nm_id={seller_nm_id} 拉取卖家卡失败（{_e2 or '无卡'}），"
            "无法继续改价/写库存"
        )
        return False
    if cnt <= 2:
        _publish_log(
            f"挂图未全成功且无法兜底：seller_nm_id={seller_nm_id} 列表解析图片数={cnt}（须>2 才在部分挂图后继续"
            "改价与库存；否则须挂图全部成功或稍后重试）。本条将标为失败，详见 media_log"
        )
        return False
    if not _apply_prices_and_stock_if_seller_photos_gt2(
        out,
        token,
        row,
        vendor,
        local_media_upload_all_ok=False,
        prefetched_seller_card=card_fc,
    ):
        return False
    out["ok"] = True
    out["error"] = ""
    return True


def _parse_pending_stock_amount(row: dict) -> int | None:
    v = row.get("pending_stock_amount")
    if v is None:
        return None
    try:
        n = int(v)
    except (TypeError, ValueError):
        return None
    return n if n >= 1 else None


def _apply_pending_stock_after_publish(
    out: dict[str, Any],
    token: str,
    row: dict,
    *,
    seller_card: dict | None = None,
) -> bool:
    """
    在价格任务成功后调用：若本地已填计划库存（pending_stock_amount>=1）且已选卖家仓库，
    则按卖家 nmID 拉 cards/list 取 chrtID/sku，调用 Marketplace PUT /api/v3/stocks。
    未设置计划库存时跳过。设置但写入失败时 out['ok']=False。
    seller_card：若调用方已拉过 get/cards/list 单卡（如图片张数门控），可传入以避免重复请求。
    """
    amt = _parse_pending_stock_amount(row)
    if amt is None:
        out["pending_stock_ok"] = None
        out["pending_stock_log"] = "未设置计划库存，跳过 Marketplace 库存写入"
        return True

    wh_raw = row.get("claimed_warehouse_id")
    try:
        wh_id = int(wh_raw) if wh_raw is not None else 0
    except (TypeError, ValueError):
        wh_id = 0
    if wh_id <= 0:
        out["ok"] = False
        msg = "已填写计划上架库存，但缺少卖家仓库，请在采集箱选择卖家仓库后再发布"
        out["error"] = msg
        out["pending_stock_ok"] = False
        out["pending_stock_log"] = msg
        return False

    nm = out.get("new_nm_id")
    if nm is None:
        out["ok"] = False
        msg = "已填写计划上架库存，但未取得卖家 nmID，无法写入库存"
        out["error"] = msg
        out["pending_stock_ok"] = False
        out["pending_stock_log"] = msg
        return False

    max_pg = _env_int("WB_PUBLISH_STOCK_CARD_LIST_MAX_PAGES", 20)
    if seller_card is not None and isinstance(seller_card, dict):
        card = seller_card
        err_fc = ""
    else:
        card, err_fc = _find_seller_card_by_nm(token, int(nm), max_pages=max_pg)
    if not card:
        out["ok"] = False
        msg = f"写入库存失败：无法在卖家商品列表中定位 nmID={nm}（{err_fc}）"
        out["error"] = msg
        out["pending_stock_ok"] = False
        out["pending_stock_log"] = msg
        return False

    chrt_ids = all_chrt_ids_for_marketplace_stocks(card)
    stocks: list[dict] = []
    if chrt_ids:
        for cid in chrt_ids:
            stocks.append({"chrtId": cid, "amount": amt})
    else:
        skus = all_skus_for_marketplace_stocks(card)
        if not skus:
            out["ok"] = False
            msg = "写入库存失败：卖家卡片上无可用 chrtID/条码"
            out["error"] = msg
            out["pending_stock_ok"] = False
            out["pending_stock_log"] = msg
            return False
        for s in skus:
            stocks.append({"sku": s, "amount": amt})

    r = put_marketplace_stocks(token, wh_id, stocks)
    if r.get("success"):
        log_ok = (
            f"Marketplace 库存已提交 warehouse_id={wh_id} 行数={len(stocks)} 每行数量={amt} "
            f"http={r.get('http_status')}"
        )
        out["pending_stock_ok"] = True
        out["pending_stock_log"] = log_ok
        _publish_log(log_ok)
        return True

    _publish_log_wb_failure_if_official(
        f"Marketplace PUT /api/v3/stocks warehouse_id={wh_id} 行数={len(stocks)}", r
    )
    err = (r.get("error") or "未知错误")[:2000]
    out["ok"] = False
    out["error"] = f"写入库存失败：{err}"
    out["pending_stock_ok"] = False
    out["pending_stock_log"] = out["error"]
    return False


def push_marketplace_stock_for_seller_nm(
    token: str,
    seller_nm_id: int,
    warehouse_id: int,
    amount: int,
) -> tuple[bool, str]:
    """
    已发布场景：已知卖家 nmID 时，拉 cards/list 取 chrt/sku，调用 Marketplace 写入库存。
    与 _apply_pending_stock_after_publish 中写库存段逻辑一致，但不依赖发布流程的 out 字典。
    返回 (是否成功, 日志或错误文案)。
    """
    if not token:
        return False, "未配置 API Token"
    try:
        nm = int(seller_nm_id)
        wh_id = int(warehouse_id)
        amt = int(amount)
    except (TypeError, ValueError):
        return False, "卖家 nm、仓库或数量无效"
    if nm <= 0 or wh_id <= 0 or amt < 1:
        return False, "卖家 nm、仓库或数量无效"
    max_pg = _env_int("WB_PUBLISH_STOCK_CARD_LIST_MAX_PAGES", 20)
    card, err_fc = _find_seller_card_by_nm(token, nm, max_pages=max_pg)
    if not card:
        return False, f"无法在卖家商品列表定位 nmID={nm}（{err_fc}）"
    chrt_ids = all_chrt_ids_for_marketplace_stocks(card)
    stocks: list[dict] = []
    if chrt_ids:
        for cid in chrt_ids:
            stocks.append({"chrtId": cid, "amount": amt})
    else:
        skus = all_skus_for_marketplace_stocks(card)
        if not skus:
            return False, "卖家卡片上无可用 chrtID/条码"
        for s in skus:
            stocks.append({"sku": s, "amount": amt})
    r = put_marketplace_stocks(token, wh_id, stocks)
    if r.get("success"):
        log_ok = (
            f"Marketplace 库存 nm={nm} warehouse_id={wh_id} 行数={len(stocks)} 每行数量={amt} "
            f"http={r.get('http_status')}"
        )
        _publish_log(log_ok)
        return True, log_ok
    _publish_log_wb_failure_if_official(
        f"Marketplace PUT /api/v3/stocks nm={nm} warehouse_id={wh_id} 行数={len(stocks)}", r
    )
    err = (r.get("error") or "未知错误")[:2000]
    return False, f"写入库存失败：{err}"


def push_marketplace_stocks_for_seller_nms_batched(
    token: str,
    seller_nm_ids: list[int],
    warehouse_id: int,
    amount: int,
    *,
    max_lines_per_request: int | None = None,
) -> tuple[bool, str]:
    """
    批量写 Marketplace 库存（同一仓库）：尽可能少的 PUT /api/v3/stocks/{warehouseId}。

    注意：仍需逐个 nm 拉 cards/list 取 chrtId/sku（WB 无直接 nm 批量→sku/chrt 映射接口），
    但真正“写库存”的 PUT 通过汇总 stocks 数组尽量一次提交（超限则分块）。
    返回 (是否整体成功, 日志/错误摘要)。
    """
    if not token:
        return False, "未配置 API Token"
    try:
        wh_id = int(warehouse_id)
        amt = int(amount)
    except (TypeError, ValueError):
        return False, "仓库或数量无效"
    if wh_id <= 0 or amt < 1:
        return False, "仓库或数量无效"
    ids: list[int] = []
    for x in seller_nm_ids or []:
        try:
            n = int(x)
        except (TypeError, ValueError):
            continue
        if n > 0:
            ids.append(n)
    ids = list(dict.fromkeys(ids))
    if not ids:
        return True, "无 seller_nm_id，跳过 Marketplace 库存"

    lim_env = _env_int("WB_MARKETPLACE_STOCKS_PUT_MAX_LINES", 500)
    lim_env = max(1, min(lim_env, 5000))
    lim = lim_env if max_lines_per_request is None else int(max(1, min(int(max_lines_per_request), 5000)))

    max_pg = _env_int("WB_PUBLISH_STOCK_CARD_LIST_MAX_PAGES", 20)

    # 先汇总所有 nm 的 sku/chrtId → stocks 行
    stocks_all: list[dict] = []
    missing: list[int] = []
    for nm in ids:
        card, err_fc = _find_seller_card_by_nm(token, int(nm), max_pages=max_pg)
        if not card:
            missing.append(int(nm))
            _publish_log(f"Marketplace 批量库存：nm={nm} 无法定位卖家卡（{err_fc}）")
            continue
        chrt_ids = all_chrt_ids_for_marketplace_stocks(card)
        if chrt_ids:
            for cid in chrt_ids:
                stocks_all.append({"chrtId": int(cid), "amount": amt})
            continue
        skus = all_skus_for_marketplace_stocks(card)
        if not skus:
            missing.append(int(nm))
            _publish_log(f"Marketplace 批量库存：nm={nm} 卖家卡片上无可用 chrtID/条码")
            continue
        for s in skus:
            stocks_all.append({"sku": s, "amount": amt})

    if not stocks_all:
        if missing:
            return False, f"无可写入库存行（{len(missing)}/{len(ids)} 个 nm 无卡或无 sku/chrt）"
        return True, "无可写入库存行（空 stocks）"

    # 按 stocks 行数分块提交（尽量一次）
    ok_chunks = 0
    for i in range(0, len(stocks_all), lim):
        chunk = stocks_all[i : i + lim]
        r = put_marketplace_stocks(token, wh_id, chunk)
        if not r.get("success"):
            _publish_log_wb_failure_if_official(
                f"Marketplace PUT /api/v3/stocks(批量) warehouse_id={wh_id} 行数={len(chunk)}", r
            )
            err = (r.get("error") or "未知错误")[:2000]
            return False, f"写入库存失败：{err}"
        ok_chunks += 1
        _publish_log(
            f"Marketplace 批量库存已提交 warehouse_id={wh_id} 行数={len(chunk)} 每行数量={amt} "
            f"http={r.get('http_status')}（分块 {ok_chunks}）"
        )

    tail = f"批量库存提交完成：nm={len(ids)} 个，stocks 行={len(stocks_all)}，PUT 分块={ok_chunks}"
    if missing:
        tail += f"（缺 {len(missing)} 个 nm 无卡/无 sku/chrt）"
    return True, tail


def publish_prices_discount_tasks_batched(
    token: str,
    goods: list[dict],
    *,
    max_goods_per_request: int | None = None,
) -> tuple[bool, str]:
    """
    批量提交 prices/discount：discounts-prices-api POST /api/v2/upload/task。
    goods 形如 [{"nmID": int, "price": int, "discount": int}, ...]。
    官方上限在 wb_api.discounts_prices_upload_task 注释中为 1000；此处默认同上限并可通过环境变量调整。
    """
    if not token:
        return False, "未配置 API Token"
    if not isinstance(goods, list) or not goods:
        return True, "无 goods，跳过 prices/discount"
    lim_env = _env_int("WB_PRICES_UPLOAD_TASK_MAX_GOODS", 1000)
    lim_env = max(1, min(lim_env, 1000))
    lim = lim_env if max_goods_per_request is None else int(max(1, min(int(max_goods_per_request), 1000)))

    ok_chunks = 0
    last_task_id = None
    for i in range(0, len(goods), lim):
        chunk = goods[i : i + lim]
        r = discounts_prices_upload_task(token, chunk)
        _publish_log_wb_response(f"prices/discount(批量) 第{ok_chunks + 1}块", r, max_len=2000)
        if not r.get("success"):
            err = (r.get("error") or "未知错误")[:800]
            return False, f"prices/discount 批量失败：{err}"
        ok_chunks += 1
        data_r = r.get("data")
        if isinstance(data_r, dict):
            last_task_id = data_r.get("id") or data_r.get("taskId") or last_task_id

    msg = f"prices/discount 批量提交完成：goods={len(goods)} 分块={ok_chunks}"
    if last_task_id is not None:
        msg += f" task_id={last_task_id}"
    return True, msg

def _merge_finish_stock_total_one_nm_wh(
    token: str,
    warehouse_id: int,
    seller_nm_id: int,
) -> tuple[int | None, str]:
    """
    单个卖家 nm 在指定仓库：拉卡后按 chrt（无则 sku）POST /api/v3/stocks/{wh} 汇总 amount。
    total 为 None 表示未能完成有效查询。
    """
    chunk_chrt = 800
    chunk_sku = 80
    max_pg = _env_int("WB_PUBLISH_STOCK_CARD_LIST_MAX_PAGES", 20)
    try:
        wh_id = int(warehouse_id)
        nm_i = int(seller_nm_id)
    except (TypeError, ValueError):
        return None, "warehouse_id 或 seller_nm_id 无效"
    if wh_id <= 0 or nm_i <= 0:
        return None, "warehouse_id 或 seller_nm_id 无效"

    card, err_fc = _find_seller_card_by_nm(token, nm_i, max_pages=max_pg)
    if not card:
        return None, f"nm={nm_i} 无卖家卡({err_fc or '未知'})"

    chrts_here: set[int] = set()
    for cid in all_chrt_ids_for_marketplace_stocks(card):
        chrts_here.add(int(cid))
    skus_here: set[str] = set()
    for s in all_skus_for_marketplace_stocks(card):
        t = str(s).strip() if s is not None else ""
        if t:
            skus_here.add(t)

    log_parts: list[str] = []
    any_query_ok = False

    if chrts_here:
        wh_sum = 0
        chrt_list = sorted(chrts_here)
        for i in range(0, len(chrt_list), chunk_chrt):
            chunk = chrt_list[i : i + chunk_chrt]
            qr = post_marketplace_stocks_query_chrt_ids(token, wh_id, chunk)
            if not qr.get("success"):
                log_parts.append(f"chrt查询失败: {(qr.get('error') or '')[:160]}")
                _publish_log_wb_failure_if_official(
                    f"Marketplace POST /api/v3/stocks 按 chrtIds 查询 "
                    f"warehouse_id={wh_id} chunk={i // chunk_chrt + 1}",
                    qr,
                )
                continue
            any_query_ok = True
            for rrow in qr.get("rows") or []:
                if not isinstance(rrow, dict):
                    continue
                ck = rrow.get("chrt_id")
                try:
                    cid_k = int(ck)
                except (TypeError, ValueError):
                    continue
                if cid_k not in chrts_here:
                    continue
                try:
                    am = int(rrow.get("amount") or 0)
                except (TypeError, ValueError):
                    am = 0
                wh_sum += am
        log_parts.append(f"仓{wh_id} nm{nm_i} chrt件数合计={wh_sum}")
        if not any_query_ok:
            return None, "; ".join(log_parts)[:500]
        return wh_sum, "; ".join(log_parts)[:500]

    if skus_here:
        wh_sum_s = 0
        sku_list = sorted(skus_here)
        for i in range(0, len(sku_list), chunk_sku):
            chunk = sku_list[i : i + chunk_sku]
            qr = post_marketplace_stocks_query(token, wh_id, chunk)
            if not qr.get("success"):
                log_parts.append(f"sku查询失败: {(qr.get('error') or '')[:160]}")
                _publish_log_wb_failure_if_official(
                    f"Marketplace POST /api/v3/stocks 按 sku 查询 "
                    f"warehouse_id={wh_id} chunk={i // chunk_sku + 1}",
                    qr,
                )
                continue
            any_query_ok = True
            for rrow in qr.get("rows") or []:
                if not isinstance(rrow, dict):
                    continue
                sku_k = str(rrow.get("sku") or "").strip()
                if not sku_k or sku_k not in skus_here:
                    continue
                try:
                    am = int(rrow.get("amount") or 0)
                except (TypeError, ValueError):
                    am = 0
                wh_sum_s += am
        log_parts.append(f"仓{wh_id} nm{nm_i} sku件数合计={wh_sum_s}")
        if not any_query_ok:
            return None, "; ".join(log_parts)[:500]
        return wh_sum_s, "; ".join(log_parts)[:500]

    return None, f"仓{wh_id} nm{nm_i} 无可用 chrt/sku"


def _apply_merge_finish_stock_retry_failed_rows(
    token: str,
    rows: list[dict],
    wb_details: list[dict],
    container: dict[str, Any],
) -> None:
    """
    统一收尾：前面已 row_ok 的行保持不变。
    仅对 row_ok 为 false 的行用平台库存二次确认：该 nm 在选定仓可汇总件数 >= 1 则改判本行成功。
    最后按行重算 merge 级 ok / partial / 计数。
    """
    fail_indices = [
        i
        for i, d in enumerate(wb_details)
        if i < len(rows) and isinstance(d, dict) and not d.get("row_ok")
    ]
    if not fail_indices:
        container["merge_finish_stock_retry_log"] = "收尾库存：无待二次确认的失败行"
        return

    promoted: list[str] = []
    for idx in fail_indices:
        row = rows[idx]
        d = wb_details[idx]
        try:
            nm_i = int(d.get("seller_nm_id") or 0)
        except (TypeError, ValueError):
            nm_i = 0
        wh_raw = row.get("claimed_warehouse_id")
        try:
            wh_i = int(wh_raw) if wh_raw is not None else 0
        except (TypeError, ValueError):
            wh_i = 0
        if nm_i <= 0 or wh_i <= 0:
            continue
        total, slog = _merge_finish_stock_total_one_nm_wh(token, wh_i, nm_i)
        d["merge_finish_stock_retry_total"] = total
        d["merge_finish_stock_retry_log"] = (slog or "")[:500]
        if total is not None and total >= 1:
            d["row_ok"] = True
            d["row_error"] = ""
            promoted.append(f"行{idx + 1} nm={nm_i} 库存合计={total}")

    n = len(wb_details)
    ok_after = sum(1 for x in wb_details if isinstance(x, dict) and x.get("row_ok") is True)
    fail_after = n - ok_after
    container["merge_row_success_count"] = ok_after
    container["merge_row_fail_count"] = fail_after
    base_log = (
        f"收尾库存二次确认：待确认 {len(fail_indices)} 行，凭库存≥1 改判成功 {len(promoted)} 行"
    )
    if promoted:
        container["merge_finish_stock_retry_log"] = base_log + "；" + "；".join(promoted[:20])
    else:
        container["merge_finish_stock_retry_log"] = base_log

    if ok_after == 0:
        container["ok"] = False
        return
    container["ok"] = True
    container["error"] = ""
    if fail_after > 0:
        container["partial"] = True
        container["partial_summary"] = (
            f"{ok_after} 个变体成功，{fail_after} 个失败（含流程失败且收尾库存未达标的行）"
        )
    else:
        container.pop("partial", None)
        container.pop("partial_summary", None)


def _size_row_tech_label(s: dict) -> str:
    """
    WB 卡片尺码需要 techSize 文案。采集数据常有 tech_size 而无 name/origName，需兼容。
    name/origName/tech 为 \"0\" 视为占位（单规格无尺码表），与 chrt 等分开处理。
    """
    if not isinstance(s, dict):
        return ""
    for key in ("name", "origName"):
        v = s.get(key)
        if v is not None:
            t = str(v).strip()
            if t and t != "0":
                return t[:100]
    for key in ("tech_size", "techSize", "wbSize"):
        v = s.get(key)
        if v is not None:
            t = str(v).strip()
            if t and t != "0":
                return t[:100]
    for key in ("chrt_id", "chrtId", "optionId"):
        v = s.get(key)
        if v is None:
            continue
        t = str(v).strip()
        if t:
            return t[:100]
    return ""


def _size_row_merchandising_tech(s: dict) -> str:
    """发布 techSize 用人读尺码字段，不含 chrt；不把 '0' 当有效尺码。"""
    if not isinstance(s, dict):
        return ""
    for key in ("name", "origName"):
        v = s.get(key)
        if v is not None:
            t = str(v).strip()
            if t and t != "0":
                return t[:100]
    for key in ("tech_size", "techSize", "wbSize"):
        v = s.get(key)
        if v is not None:
            t = str(v).strip()
            if t and t != "0":
                return t[:100]
    return ""


def _size_row_tech_for_upload(s: dict, row: dict, vendor_code: str) -> str:
    """无尺码表占位时勿把 0/chrt 当 techSize，改用卖家货号或标题，减少 WB 类目拒收。"""
    t = _size_row_merchandising_tech(s).strip()
    if t:
        return t[:100]
    vc = (vendor_code or "").strip()
    if vc:
        return vc[:100]
    title = (row.get("title") or "").strip()
    if title:
        return title[:100]
    return "SKU"


def _env_subject_ids_csv(env_key: str) -> set[int]:
    raw = (os.environ.get(env_key) or "").strip()
    if not raw:
        return set()
    out: set[int] = set()
    for part in raw.split(","):
        p = part.strip()
        if not p:
            continue
        try:
            out.add(int(p))
        except ValueError:
            continue
    return out


def _card_has_meaningful_sizes_table(card: Any) -> bool:
    """card_json.sizes_table 是否存在「非占位」尺码行（与前端无尺码网格判断对齐）。"""
    if not isinstance(card, dict):
        return False
    st = card.get("sizes_table")
    if not isinstance(st, dict):
        return False
    vals = st.get("values")
    if not isinstance(vals, list) or not vals:
        return False
    for v in vals:
        if not isinstance(v, dict):
            continue
        ts = str(v.get("tech_size") or "").strip()
        if ts and ts != "0":
            return True
        det = v.get("details")
        if isinstance(det, list) and len(det) > 0:
            return True
        if isinstance(det, str) and det.strip():
            return True
    return False


def _row_is_dimensionless_publish(row: dict, subject_id: int) -> bool:
    """
    无量纲类目：WB 不接受在 sizes[] 里带 techSize/wbSize（即使用货号也会被拒）。
    满足时仅上传 skus + price。

    - 环境变量 WB_PUBLISH_DIMENSIONLESS_SUBJECT_IDS=1352,... 可强制（仅当 sizes_json 恰一行）。
    - sizes_json 单行可设 wb_publish_no_size: true 强制。
    """
    sizes_list = row.get("sizes_json")
    if not isinstance(sizes_list, list) or len(sizes_list) != 1:
        return False
    s0 = sizes_list[0]
    if not isinstance(s0, dict):
        return False

    if subject_id in _env_subject_ids_csv("WB_PUBLISH_DIMENSIONLESS_SUBJECT_IDS"):
        return True

    if s0.get("wb_publish_no_size") in (1, True, "1", "true", "yes", "on"):
        return True

    if _size_row_merchandising_tech(s0):
        return False
    card = _parse_json_if_str(row.get("card_json"))
    if _card_has_meaningful_sizes_table(card):
        return False
    return True


def _ean13_check_digit(d12: str) -> str:
    """12 位数字 → 第 13 位校验码（GS1 EAN-13）。"""
    if len(d12) != 12 or not d12.isdigit():
        raise ValueError("EAN-13 基数须为 12 位数字")
    total = sum(int(d12[i]) * (1 if i % 2 == 0 else 3) for i in range(12))
    return str((10 - (total % 10)) % 10)


# --- EAN-13 自动生成缓存（用于加速“准备发布”阶段） ---
_BARCODE_CACHE: dict[str, str] | None = None
_BARCODE_CACHE_DIRTY: bool = False
_BARCODE_CACHE_PATH: str | None = None
_BARCODE_AUTO_GEN_COUNT: int = 0
_BARCODE_AUTO_GEN_SAMPLES: list[str] = []


def _barcode_cache_key(vendor_code: str, row_index: int) -> str:
    # 注意：EAN 派生算法包含 row_index；多尺码必须区分，否则会误复用同一条码。
    return f"{normalize_vendor_code(vendor_code)}|{int(row_index)}"


def _barcode_cache_ensure_loaded() -> None:
    global _BARCODE_CACHE, _BARCODE_CACHE_PATH
    if _BARCODE_CACHE is not None:
        return
    _BARCODE_CACHE = {}
    try:
        from config import resolve_wb_barcode_cache_path

        _BARCODE_CACHE_PATH = resolve_wb_barcode_cache_path()
    except Exception:
        _BARCODE_CACHE_PATH = None
    p = _BARCODE_CACHE_PATH
    if not p or not os.path.isfile(p):
        return
    try:
        with open(p, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            for k, v in data.items():
                ks = str(k).strip()
                vs = str(v).strip() if v is not None else ""
                if ks and vs:
                    _BARCODE_CACHE[ks] = vs
    except Exception:
        # 读失败不影响发布流程
        _BARCODE_CACHE = {}


def _barcode_cache_save_if_dirty() -> None:
    global _BARCODE_CACHE_DIRTY
    if not _BARCODE_CACHE_DIRTY:
        return
    if not isinstance(_BARCODE_CACHE, dict) or not _BARCODE_CACHE:
        _BARCODE_CACHE_DIRTY = False
        return
    p = _BARCODE_CACHE_PATH
    if not p:
        _BARCODE_CACHE_DIRTY = False
        return
    tmp = p + ".tmp"
    for _ in range(3):
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(_BARCODE_CACHE, f, ensure_ascii=False, indent=2)
            os.replace(tmp, p)
            _BARCODE_CACHE_DIRTY = False
            return
        except Exception:
            try:
                if os.path.isfile(tmp):
                    os.remove(tmp)
            except Exception:
                pass
            time.sleep(0.1)


def _barcode_auto_gen_stats_reset() -> None:
    global _BARCODE_AUTO_GEN_COUNT, _BARCODE_AUTO_GEN_SAMPLES
    _BARCODE_AUTO_GEN_COUNT = 0
    _BARCODE_AUTO_GEN_SAMPLES = []


def _barcode_auto_gen_stats_flush_log(prefix: str) -> None:
    if int(_BARCODE_AUTO_GEN_COUNT) <= 0:
        return
    samples = " | ".join(_BARCODE_AUTO_GEN_SAMPLES[:5])
    tail = f"；样例: {samples}" if samples else ""
    _publish_log(f"{prefix}：本批自动生成 EAN-13 条码 {int(_BARCODE_AUTO_GEN_COUNT)} 个{tail}")


def _auto_ean13_barcode_for_size_row(
    s: dict, nm_id: int, row_index: int, vendor_code: str
) -> str:
    """
    无采集条码时生成 13 位 EAN-13 形内码。
    由「卖家货号 vendorCode + nm_id + chrt_id + 行号」派生（固定不变、非纯随机），
    降低与平台已有条形码碰撞；仍非 GS1 正式注册码。
    """
    chrt = s.get("chrtID")
    if chrt is None:
        chrt = s.get("chrtId")
    if chrt is None:
        chrt = s.get("chrt_id")
    try:
        chrt_i = int(chrt) if chrt is not None and str(chrt).strip() != "" else 0
    except (TypeError, ValueError):
        chrt_i = 0
    vk = unicodedata.normalize("NFKC", (vendor_code or "").strip()).encode("utf-8")
    cr = zlib.crc32(vk) & 0xFFFFFFFF
    try:
        nm_abs = abs(int(nm_id))
    except (TypeError, ValueError):
        nm_abs = 0
    nm_tail = nm_abs % (10**7)
    mix = (chrt_i * 10007 + row_index * 10009 + (cr % 9973)) % (10**4)
    d12 = f"9{nm_tail:07d}{mix:04d}"
    return d12 + _ean13_check_digit(d12)


def _resolve_sku_from_collected_size_row(
    s: dict,
    *,
    nm_id: int = 0,
    row_index: int = 0,
    vendor_code: str = "",
    row: dict | None = None,
) -> str:
    """
    尺码行 SKU/条码：优先 skus[]、sku、barcode、wbBarcode、vendorCode 等（strip）。
    缺省时自动生成 EAN-13 形内码；设环境变量 WB_PUBLISH_NO_AUTO_BARCODE=1 则缺省仍报错。
    """
    if not isinstance(s, dict):
        raise ValueError("sizes_json 中存在非对象的尺码行")
    skus = s.get("skus")
    if isinstance(skus, list):
        for x in skus:
            if x is None:
                continue
            c = str(x).strip()
            if c:
                return c
    for key in ("sku", "barcode", "wbBarcode", "vendorCode", "supplierVendorCode", "article"):
        v = s.get(key)
        if v is None:
            continue
        c = str(v).strip()
        if c:
            return c
    # 若缺省要走自动生成，则先查本地缓存（避免重跑/重试时重复生成与日志刷屏）
    try:
        _barcode_cache_ensure_loaded()
        k = _barcode_cache_key(vendor_code, row_index)
        if isinstance(_BARCODE_CACHE, dict):
            hit = _BARCODE_CACHE.get(k)
            if isinstance(hit, str) and hit.strip():
                return hit.strip()
    except Exception:
        pass
    no_auto = (os.environ.get("WB_PUBLISH_NO_AUTO_BARCODE") or "").strip().lower() in (
        "1",
        "true",
        "yes",
    )
    tech = _size_row_tech_for_upload(s, row or {}, vendor_code) or "?"
    if no_auto:
        raise ValueError(
            f"尺码行（标识≈{tech!r}）在 sizes_json 中缺少 skus / sku / barcode 等与源数据一致的字段；"
            f"请完善采集或手工编辑 sizes_json。已设 WB_PUBLISH_NO_AUTO_BARCODE，未自动生成条码。"
        )
    code = _auto_ean13_barcode_for_size_row(s, nm_id, row_index, vendor_code)
    # 写入缓存（key = vendorCode|row_index），并做汇总日志（避免每条尺码行刷屏）
    try:
        _barcode_cache_ensure_loaded()
        k = _barcode_cache_key(vendor_code, row_index)
        if isinstance(_BARCODE_CACHE, dict):
            if not _BARCODE_CACHE.get(k):
                _BARCODE_CACHE[k] = code
                global _BARCODE_CACHE_DIRTY, _BARCODE_AUTO_GEN_COUNT, _BARCODE_AUTO_GEN_SAMPLES
                _BARCODE_CACHE_DIRTY = True
                _BARCODE_AUTO_GEN_COUNT += 1
                if len(_BARCODE_AUTO_GEN_SAMPLES) < 5:
                    _BARCODE_AUTO_GEN_SAMPLES.append(
                        f"{tech!r}->{code}（nm_id={nm_id} row={row_index}）"
                    )
    except Exception:
        pass
    return code


def build_variant_dict_from_row(
    row: dict,
    vendor_code: str,
    *,
    omit_media_files: bool = False,
) -> dict[str, Any]:
    """
    组装 cards/upload 的单个 variant（不含 subjectID）。
    """
    subject_id = row.get("subject_id")
    if subject_id is None:
        raise ValueError("记录缺少 subject_id，请先在编辑页选择类目")
    sid = int(subject_id)

    title = (row.get("title") or "").strip() or "Untitled"
    description = (row.get("description") or "").strip()
    if not description:
        kv = row.get("product_specs_kv_json")
        if isinstance(kv, dict):
            for key in ("Описание", "description", "Description"):
                v = kv.get(key)
                if v:
                    description = str(v).strip()
                    break
    if not description:
        description = title

    brand = (row.get("brand") or "").strip()

    sizes_out: list = []
    sizes_list = row.get("sizes_json")
    first_price_logged = False
    try:
        nm_for_sku = int(row.get("nm_id") or row.get("id") or 0)
    except (TypeError, ValueError):
        nm_for_sku = 0
    dimless = _row_is_dimensionless_publish(row, sid)
    if dimless:
        _publish_log(
            f"subject_id={sid} 按无量纲发布：sizes[] 仅含 skus+price，不传 techSize/wbSize。"
        )
    if isinstance(sizes_list, list):
        for row_i, s in enumerate(sizes_list):
            if not isinstance(s, dict):
                continue
            tech = _size_row_tech_for_upload(s, row, vendor_code)
            if not dimless and not tech:
                continue
            sale_k, sale_src = _resolve_size_row_price_kopecks(s)
            if sale_k is None or sale_k <= 0:
                continue
            price, src = _resolve_size_row_price_kopecks_for_cards_upload(s)
            if price is None or price <= 0:
                continue
            if not first_price_logged:
                label = "(无量纲)" if dimless else f"首尺码 tech={tech!r}"
                if price != sale_k:
                    _publish_log(
                        f"建卡 sizes[].price（{label}）: 折前={price}（{src}），"
                        f"最终={sale_k}（{sale_src}）；单位=人民币整数元；upload/task 的 discount 对齐最终价。"
                    )
                else:
                    _publish_log(f"售价解析（{label}）: 上传 price={price}，来源={src}。")
                first_price_logged = True
            sku = _resolve_sku_from_collected_size_row(
                s,
                nm_id=nm_for_sku,
                row_index=row_i,
                vendor_code=vendor_code,
                row=row,
            )
            if dimless:
                sizes_out.append({"skus": [sku], "price": price})
            else:
                sizes_out.append(
                    {
                        "techSize": tech[:100],
                        "wbSize": tech[:100],
                        "skus": [sku],
                        "price": price,
                    }
                )
    if not sizes_out:
        raise ValueError(
            "sizes_json 中无有效规格与价格："
            + (
                "无量纲类目只需一行且含有效价格（及条码/SKU 或允许自动生成）；"
                if dimless
                else "每条需有可识别规格（name/origName/tech_size/chrt_id 等任一），"
            )
            + "每条尺码须设置有效 publish_price_cny（人民币发布最终价）；"
            + "有卖家折扣时 publish_basic_cny（划线¥）与 upload/task 折前一致；"
            "若已填价格请先点「保存」再发布。"
        )

    char_entries, missing_charc = build_characteristics_for_upload(row)
    if char_entries:
        _publish_log(f"组装 characteristics 共 {len(char_entries)} 条（subject_id={sid}）")
    if missing_charc:
        preview = "、".join(missing_charc[:12])
        if len(missing_charc) > 12:
            preview += "…"
        raise ValueError(
            f"类目 subject_id={sid} 有必填特征未在「商品属性」中填写或值为空：{preview}。"
            f"请在编辑页对照类目模板填齐后点「保存」，再发布。"
        )

    variant: dict[str, Any] = {
        "vendorCode": vendor_code[:255],
        "title": title[:600],
        "description": description[:15000],
        "characteristics": char_entries,
        "sizes": sizes_out,
    }
    if brand:
        variant["brand"] = brand[:200]
    dims = _dimensions_for_wb_upload(row)
    if dims:
        # ── 重量值的格式（WB_WEIGHT_FORMAT）：万一 WB 现在不接受 0.3 kg 之类小数
        #   - "float_kg"（默认）：保留小数 kg，与官方 example 一致
        #   - "int_kg_ceil"     ：math.ceil 取整（0.3 → 1，最低 1 kg）
        #   - "int_kg_round"    ：四舍五入取整（0.3 → 0，下限拉到 1）
        #   - "int_g"           ：×1000 整数克（0.3 → 300，谨慎使用，文档说要 kg）
        wf_mode = (os.environ.get("WB_WEIGHT_FORMAT") or "float_kg").strip().lower()
        def _massage_weight(v):
            try:
                f = float(v)
            except (TypeError, ValueError):
                return v
            if wf_mode == "int_kg_ceil":
                return max(1, math.ceil(f))
            if wf_mode == "int_kg_round":
                return max(1, int(round(f)))
            if wf_mode == "int_g":
                return max(1, int(round(f * 1000)))
            return int(f) if abs(f - round(f)) < 1e-9 else round(f, 3)

        if "weightBrutto" in dims:
            dims = dict(dims)  # 不污染原对象
            dims["weightBrutto"] = _massage_weight(dims["weightBrutto"])

        # ── dimensions 注入位置（WB_DIMENSIONS_SHAPE）：多种 shape 任选，方便以后 WB 再改时切换。
        # 默认 "object"：variant.dimensions = {length,width,height,weightBrutto}，与官方文档示例一致。
        # 之前以为该形态过不了：实则是 characteristics 里夹了 deprecated chrtId 88952 «Вес с упаковкой»
        # 触发 WB 那条「weightBrutto 必须放 dimensions[j]」的误导性 400 错误。
        # 真凶 88952 已在 build_characteristics_for_upload 里过滤；object 形态既通过又会真正写入
        # WB 的「包装重量」字段（用 size_weight 形态时 WB 200 通过但后台显示"未填写重量"）。
        shape = (os.environ.get("WB_DIMENSIONS_SHAPE") or "object").strip().lower()
        dims_full = copy.deepcopy(dims)
        dims_lwh: dict[str, Any] = {k: dims[k] for k in ("length", "width", "height") if k in dims}
        dims_lwh_complete = len(dims_lwh) == 3
        dims_weight_only: dict[str, Any] = (
            {"weightBrutto": dims["weightBrutto"]} if "weightBrutto" in dims else {}
        )

        n_sizes = max(1, len(sizes_out))
        applied_desc = ""
        if shape == "object":
            variant["dimensions"] = dims_full
            applied_desc = f"variant.dimensions(object) = {dims_full}"
        elif shape == "object_lwh":
            if dims_lwh_complete:
                variant["dimensions"] = dims_lwh
            applied_desc = f"variant.dimensions(object_lwh) = {dims_lwh if dims_lwh_complete else '（不全，未设）'}"
        elif shape == "array_one":
            variant["dimensions"] = [copy.deepcopy(dims_full)]
            applied_desc = f"variant.dimensions(array_one) = [{dims_full}]"
        elif shape == "array_weight":
            if dims_weight_only:
                variant["dimensions"] = [copy.deepcopy(dims_weight_only)]
            applied_desc = f"variant.dimensions(array_weight) = [{dims_weight_only or '空'}]"
        elif shape == "size_object":
            for s_out in sizes_out:
                if isinstance(s_out, dict):
                    s_out["dimensions"] = copy.deepcopy(dims_full)
            applied_desc = f"sizes[].dimensions(size_object) = {dims_full}（×{n_sizes}）"
        elif shape == "size_weight":
            wb_v = dims.get("weightBrutto")
            if wb_v is not None:
                for s_out in sizes_out:
                    if isinstance(s_out, dict):
                        s_out["weightBrutto"] = wb_v
            if dims_lwh_complete:
                variant["dimensions"] = dims_lwh
            applied_desc = (
                f"sizes[].weightBrutto = {wb_v}（裸字段，×{n_sizes}）"
                + (f"；variant.dimensions = {dims_lwh}" if dims_lwh_complete else "")
            )
        elif shape == "both":
            variant["dimensions"] = dims_full
            for s_out in sizes_out:
                if isinstance(s_out, dict):
                    s_out["dimensions"] = copy.deepcopy(dims_full)
            applied_desc = f"variant.dimensions = {dims_full}；sizes[].dimensions = {dims_full}（×{n_sizes}）"
        elif shape == "size_weight_obj_lwh":
            wb_v = dims.get("weightBrutto")
            if wb_v is not None:
                for s_out in sizes_out:
                    if isinstance(s_out, dict):
                        s_out["weightBrutto"] = wb_v
            if dims_lwh_complete:
                variant["dimensions"] = dims_lwh
            applied_desc = (
                f"sizes[].weightBrutto = {wb_v}（裸字段，×{n_sizes}）"
                + (f"；variant.dimensions = {dims_lwh}" if dims_lwh_complete else "")
            )
        else:  # 默认 array_full
            variant["dimensions"] = [copy.deepcopy(dims_full) for _ in range(n_sizes)]
            applied_desc = f"variant.dimensions(array_full ×{n_sizes}) = {dims_full}"
        _publish_log(
            f"提交 dimensions（shape={shape}, weight_format={wf_mode}）：{applied_desc}"
        )
    else:
        _publish_log(
            "本次 upload 未带 dimensions（无可用数据，或长宽高只填了部分；须四者齐或仅重量）。"
        )
    # 临时强制 dump 一份完整 variant payload 到日志，用于排查 dimensions 形态问题。
    # 设 WB_PUBLISH_DEBUG_PAYLOAD=0 可显式关闭。
    _dbg_off = (os.environ.get("WB_PUBLISH_DEBUG_PAYLOAD") or "").strip() in ("0", "false", "no", "off")
    if not _dbg_off:
        try:
            _publish_log(
                "DEBUG variant payload: " + json.dumps(variant, ensure_ascii=False, default=str)[:8000]
            )
        except Exception as e:
            _publish_log(f"DEBUG variant payload 序列化失败: {e}")
    if not omit_media_files:
        variant["mediaFiles"] = collect_row_image_urls(row, limit=30)
    return variant


def build_cards_payload(
    row: dict,
    vendor_code: str,
    *,
    omit_media_files: bool = False,
) -> list:
    subject_id = row.get("subject_id")
    if subject_id is None:
        raise ValueError("记录缺少 subject_id，请先在编辑页选择类目")
    sid = int(subject_id)
    variant = build_variant_dict_from_row(row, vendor_code, omit_media_files=omit_media_files)
    return [{"subjectID": sid, "variants": [variant]}]


def build_merged_excel_cards_payload_same_source_imt(
    rows: list[dict],
    vendor_codes: list[str],
    *,
    omit_media_files: bool = False,
) -> list:
    """
    Excel 列队：同组已按上家 imt 分桶，不再比对各条 subject_id 是否相同；
    整卡 subjectID 取首条（无则报错）。variant 货号为 task_id_序号；文案/特征与合并发布一致，按首条对齐。
    """
    if not isinstance(rows, list) or len(rows) < 2:
        raise ValueError("合并发布至少需要 2 条采集记录")
    if len(vendor_codes) != len(rows):
        raise ValueError("合并发布：货号条数与记录条数不一致")
    r0 = rows[0]
    if not isinstance(r0, dict):
        raise ValueError("合并发布数据异常")
    sub0 = r0.get("subject_id")
    if sub0 is None:
        raise ValueError("记录缺少 subject_id，请先在编辑页选择类目")
    sid = int(sub0)
    variants: list[dict] = []
    for r, vc in zip(rows, vendor_codes):
        if not isinstance(r, dict):
            raise ValueError("合并发布数据异常")
        variants.append(build_variant_dict_from_row(r, vc, omit_media_files=omit_media_files))
    _unify_merged_variant_card_level_fields(variants)
    return [{"subjectID": sid, "variants": variants}]


# Wildberries：POST /content/v2/cards/upload 单次最多 100 个独立商品卡（文档上限）。
CARDS_UPLOAD_MAX_INDEPENDENT_CARDS_PER_REQUEST = 100


def excel_publish_phase1_batched_independent_cards_upload(
    token: str,
    work_list: list[tuple[int, dict, str, dict[str, Any]]],
    *,
    batch_size: int = CARDS_UPLOAD_MAX_INDEPENDENT_CARDS_PER_REQUEST,
    inter_batch_sleep_sec: float = 0.0,
) -> list[tuple[int, dict, str, dict[str, Any]]]:
    """
    Excel 无图建卡阶段：多条「独立卡」合并为尽可能少的 POST /content/v2/cards/upload。
    请求体为数组，每项 {subjectID, variants:[单变体]}，单次最多 100 项（不足则一次发完，超过则拆批）。

    work_list 每项 (采集 nm_id, row, 卖家编码 vendor, one 明细 dict)；失败时写入 one[\"row_error\"]。
    返回本阶段成功的条目列表（与后续统一列表扫描衔接）。
    """
    pending: list[tuple[int, dict, str, dict[str, Any]]] = []
    if not work_list:
        return pending
    # 本阶段会大量调用 _resolve_sku...；这里先加载条码缓存并重置统计，减少准备耗时与日志刷屏。
    try:
        _barcode_cache_ensure_loaded()
    except Exception:
        pass
    _barcode_auto_gen_stats_reset()
    try:
        bs = int(batch_size)
    except (TypeError, ValueError):
        bs = CARDS_UPLOAD_MAX_INDEPENDENT_CARDS_PER_REQUEST
    bs = max(1, min(bs, CARDS_UPLOAD_MAX_INDEPENDENT_CARDS_PER_REQUEST))
    sleep_between = max(0.0, float(inter_batch_sleep_sec))

    for ci in range(0, len(work_list), bs):
        chunk = work_list[ci : ci + bs]
        chunk_entries: list[tuple[int, dict, str, dict[str, Any]]] = []
        payload: list[dict[str, Any]] = []
        for nmid, row, vendor, one in chunk:
            try:
                payload.extend(build_cards_payload(row, vendor, omit_media_files=True))
                chunk_entries.append((nmid, row, vendor, one))
            except ValueError as e:
                one["row_error"] = str(e)[:1200]

        if not chunk_entries:
            continue

        # 汇总输出：本批自动生成了多少条码（避免每条尺码行打一条日志）
        _barcode_auto_gen_stats_flush_log(
            f"批量列队发布 cards/upload 准备阶段（{len(chunk_entries)} 卡）"
        )
        # 将新生成的条码落盘缓存（尽量只在每批提交前写一次）
        try:
            _barcode_cache_save_if_dirty()
        except Exception:
            pass

        _publish_log(
            f"批量列队发布 批量 POST content/v2/cards/upload：本批 {len(chunk_entries)} 张独立卡（数组 {len(payload)} 项）…"
        )
        up = content_cards_upload(token, payload)
        _publish_log_wb_response("cards/upload(Excel批量独立卡)", up)

        if not up.get("success"):
            _publish_log_submitted_cards_payload(
                payload, up.get("http_status"), "Excel 批量 HTTP 或网络层拒绝"
            )
            err = (up.get("error") or "cards/upload 请求失败")[:1200]
            if _is_vendor_code_used_in_other_cards(up):
                err = _friendly_vendor_code_used_in_other_cards("")
            for _nmid, _row, _vendor, one in chunk_entries:
                one["row_error"] = err
            continue

        body = up.get("data")
        bad, msg = _cards_upload_body_has_error(body)
        if bad:
            _publish_log_submitted_cards_payload(
                payload, up.get("http_status"), "Excel 批量 WB 响应 JSON error=true"
            )
            tail = (msg or "cards/upload 返回错误")[:1200]
            for _nmid, _row, _vendor, one in chunk_entries:
                one["row_error"] = tail
            continue

        notices, notices_blocking = _cards_upload_business_notices(body)
        if notices:
            _publish_log(
                "cards/upload 业务通知（Excel 批量）:\n  " + "\n  ".join(notices[:50])
            )
        if notices_blocking:
            joined = " | ".join(notices)[:2000]
            _publish_log_submitted_cards_payload(
                payload, up.get("http_status"), "Excel 批量 WB 业务校验 additionalErrors/errorText"
            )
            tail = f"cards/upload 返回业务校验信息: {joined}"[:1200]
            for _nmid, _row, _vendor, one in chunk_entries:
                one["row_error"] = tail
            continue

        pending.extend(chunk_entries)

        if sleep_between > 0 and ci + bs < len(work_list):
            time.sleep(sleep_between)

    return pending


def _excel_partition_work_list_by_source_imt(
    work_list: list[tuple[int, dict, str, dict[str, Any]]],
) -> list[list[tuple[int, dict, str, dict[str, Any]]]]:
    """按上家 imt_id 分组；无 imt 的每条单独成组。组顺序为 work_list 中各 imt 首次出现顺序。"""
    from collections import OrderedDict

    buckets: OrderedDict[tuple[Any, ...], list[tuple[int, dict, str, dict[str, Any]]]] = OrderedDict()
    for item in work_list:
        nmid, row, _v, _o = item
        im_raw = row.get("imt_id")
        try:
            im_i = int(im_raw) if im_raw is not None and str(im_raw).strip() != "" else None
        except (TypeError, ValueError):
            im_i = None
        key: tuple[Any, ...] = ("imt", int(im_i)) if im_i is not None else ("single", int(nmid))
        if key not in buckets:
            buckets[key] = []
        buckets[key].append(item)
    return list(buckets.values())


def _excel_phase1_run_cards_upload(
    token: str,
    payload: list[dict[str, Any]],
    chunk_entries: list[tuple[int, dict, str, dict[str, Any]]],
    *,
    log_line: str,
) -> bool:
    """
    执行一次 content_cards_upload；成功返回 True（调用方将 chunk_entries 并入 pending），
    失败时为 chunk_entries 内每条写入 one[\"row_error\"]。
    """
    if not chunk_entries:
        return False
    _publish_log(log_line)
    try:
        _barcode_auto_gen_stats_flush_log(
            f"批量列队发布 cards/upload 准备阶段（{len(chunk_entries)} 条）"
        )
        _barcode_cache_save_if_dirty()
    except Exception:
        pass
    up = content_cards_upload(token, payload)
    _publish_log_wb_response("cards/upload(Excel批量)", up)

    if not up.get("success"):
        _publish_log_submitted_cards_payload(
            payload, up.get("http_status"), "Excel 批量 HTTP 或网络层拒绝"
        )
        err = (up.get("error") or "cards/upload 请求失败")[:1200]
        if _is_vendor_code_used_in_other_cards(up):
            err = _friendly_vendor_code_used_in_other_cards("")
        for _nmid, _row, _vendor, one in chunk_entries:
            one["row_error"] = err
        return False

    body = up.get("data")
    bad, msg = _cards_upload_body_has_error(body)
    if bad:
        _publish_log_submitted_cards_payload(
            payload, up.get("http_status"), "Excel 批量 WB 响应 JSON error=true"
        )
        tail = (msg or "cards/upload 返回错误")[:1200]
        for _nmid, _row, _vendor, one in chunk_entries:
            one["row_error"] = tail
        return False

    notices, notices_blocking = _cards_upload_business_notices(body)
    if notices:
        _publish_log(
            "cards/upload 业务通知（Excel 批量）:\n  " + "\n  ".join(notices[:50])
        )
    if notices_blocking:
        joined = " | ".join(notices)[:2000]
        _publish_log_submitted_cards_payload(
            payload, up.get("http_status"), "Excel 批量 WB 业务校验 additionalErrors/errorText"
        )
        tail = f"cards/upload 返回业务校验信息: {joined}"[:1200]
        for _nmid, _row, _vendor, one in chunk_entries:
            one["row_error"] = tail
        return False

    return True


def excel_publish_phase1_by_source_imt(
    token: str,
    work_list: list[tuple[int, dict, str, dict[str, Any]]],
    *,
    batch_size: int = CARDS_UPLOAD_MAX_INDEPENDENT_CARDS_PER_REQUEST,
    inter_batch_sleep_sec: float = 0.0,
) -> list[tuple[int, dict, str, dict[str, Any]]]:
    """
    Excel 无图建卡：默认按「上家 imt_id」分组。
    同组 ≥2 条且 task 货号互异时，合并为单次 cards/upload（多 variant）；subjectID 取组内首条。
    若货号重复等导致无法合并，则同组改按多张独立卡提交。无 imt 的条目各自单独成组。
    """
    pending: list[tuple[int, dict, str, dict[str, Any]]] = []
    if not work_list:
        return pending
    try:
        _barcode_cache_ensure_loaded()
    except Exception:
        pass
    _barcode_auto_gen_stats_reset()
    try:
        bs = int(batch_size)
    except (TypeError, ValueError):
        bs = CARDS_UPLOAD_MAX_INDEPENDENT_CARDS_PER_REQUEST
    bs = max(1, min(bs, CARDS_UPLOAD_MAX_INDEPENDENT_CARDS_PER_REQUEST))
    sleep_between = max(0.0, float(inter_batch_sleep_sec))

    groups = _excel_partition_work_list_by_source_imt(work_list)
    ind_buffer_payload: list[dict[str, Any]] = []
    ind_buffer_entries: list[tuple[int, dict, str, dict[str, Any]]] = []

    def flush_ind_buffer() -> None:
        nonlocal ind_buffer_payload, ind_buffer_entries
        if not ind_buffer_entries:
            return
        for ci in range(0, len(ind_buffer_entries), bs):
            sub_p = ind_buffer_payload[ci : ci + bs]
            sub_e = ind_buffer_entries[ci : ci + bs]
            ok = _excel_phase1_run_cards_upload(
                token,
                sub_p,
                sub_e,
                log_line=(
                    f"批量列队发布 按上家 imt 分组：独立卡批次 {len(sub_e)} 张（数组 {len(sub_p)} 项）…"
                ),
            )
            if ok:
                pending.extend(sub_e)
            if sleep_between > 0 and ci + bs < len(ind_buffer_entries):
                time.sleep(sleep_between)
        ind_buffer_payload = []
        ind_buffer_entries = []

    for gi, group in enumerate(groups):
        if len(group) == 1:
            nmid, row, vendor, one = group[0]
            try:
                ind_buffer_payload.extend(build_cards_payload(row, vendor, omit_media_files=True))
                ind_buffer_entries.append((nmid, row, vendor, one))
            except ValueError as e:
                one["row_error"] = str(e)[:1200]
            if len(ind_buffer_entries) >= bs:
                flush_ind_buffer()
            continue

        rows = [x[1] for x in group]
        vendors = [x[2] for x in group]
        try_merge = len(set(vendors)) == len(vendors)
        merged_payload: list[dict[str, Any]] | None = None
        if try_merge:
            try:
                merged_payload = build_merged_excel_cards_payload_same_source_imt(
                    rows, vendors, omit_media_files=True
                )
            except ValueError:
                merged_payload = None

        if merged_payload is not None:
            flush_ind_buffer()
            im_dbg = rows[0].get("imt_id")
            ok_m = _excel_phase1_run_cards_upload(
                token,
                merged_payload,
                group,
                log_line=(
                    f"批量列队发布 同 上家 imt={im_dbg!r}：合并 {len(group)} 个 variant 单次 cards/upload…"
                ),
            )
            if ok_m:
                pending.extend(group)
            if sleep_between > 0 and gi + 1 < len(groups):
                time.sleep(sleep_between)
            continue

        for nmid, row, vendor, one in group:
            try:
                ind_buffer_payload.extend(build_cards_payload(row, vendor, omit_media_files=True))
                ind_buffer_entries.append((nmid, row, vendor, one))
            except ValueError as e:
                one["row_error"] = str(e)[:1200]
            if len(ind_buffer_entries) >= bs:
                flush_ind_buffer()
        if sleep_between > 0 and gi + 1 < len(groups):
            time.sleep(sleep_between)

    flush_ind_buffer()
    return pending


def _size_row_has_source_sku(s: dict) -> bool:
    """判断尺码行是否带有源条码/SKU/EAN（即不需要我们生成新的）。
    优先字段与 _resolve_sku_from_collected_size_row 完全一致。"""
    if not isinstance(s, dict):
        return False
    skus = s.get("skus")
    if isinstance(skus, list):
        for x in skus:
            if x is None:
                continue
            if str(x).strip():
                return True
    for key in ("sku", "barcode", "wbBarcode", "vendorCode", "supplierVendorCode", "article"):
        v = s.get(key)
        if v is None:
            continue
        if str(v).strip():
            return True
    return False


def prefetch_wb_barcodes_into_cache(
    token: str,
    work_list: list[tuple[int, dict, str, dict[str, Any]]],
) -> tuple[int, int, str]:
    """
    发布前预热：扫一遍 work_list，统计需要新生成 EAN 的尺码行数（去重 cache hit），
    向 WB POST /content/v2/barcodes 一次性领取 N 个全局唯一 EAN-13，
    填进 _BARCODE_CACHE，让后续 build_cards_payload → _resolve_sku_from_collected_size_row
    直接取真实 WB-issued 条码，从根上避免与别人 SKU 撞车。

    返回 (planned_count, fetched_count, msg)。任何环节失败都静默退化为旧的本地 CRC 算法
    （行为兼容；但日志里会写一行说明，方便排查）。
    """
    if not work_list:
        return 0, 0, ""
    no_auto = (os.environ.get("WB_PUBLISH_NO_AUTO_BARCODE") or "").strip().lower() in (
        "1", "true", "yes",
    )
    if no_auto:
        return 0, 0, "已设 WB_PUBLISH_NO_AUTO_BARCODE，跳过 WB 条码预取"
    skip_remote = (os.environ.get("WB_PUBLISH_SKIP_REMOTE_BARCODES") or "").strip().lower() in (
        "1", "true", "yes",
    )
    if skip_remote:
        return 0, 0, "已设 WB_PUBLISH_SKIP_REMOTE_BARCODES，跳过 WB 条码预取（使用本地 CRC 凑数）"
    if not token:
        return 0, 0, "无 WB token，跳过 WB 条码预取"

    try:
        _barcode_cache_ensure_loaded()
    except Exception:
        pass

    # 1) 扫描 work_list 找出真正需要"生成"的 (vendor, row_index) 键
    needed_keys: list[str] = []
    seen_keys: set[str] = set()
    for entry in work_list:
        try:
            _nmid, row, vendor, _one = entry
        except Exception:
            continue
        if not isinstance(row, dict):
            continue
        sizes_list = row.get("sizes_json")
        if not isinstance(sizes_list, list):
            continue
        for i, s in enumerate(sizes_list):
            if not isinstance(s, dict):
                continue
            if _size_row_has_source_sku(s):
                continue
            try:
                k = _barcode_cache_key(vendor, i)
            except Exception:
                continue
            if k in seen_keys:
                continue
            seen_keys.add(k)
            # 已缓存的也跳过：避免重发时浪费 WB 配额
            if isinstance(_BARCODE_CACHE, dict):
                hit = _BARCODE_CACHE.get(k)
                if isinstance(hit, str) and hit.strip():
                    continue
            needed_keys.append(k)

    if not needed_keys:
        return 0, 0, "无需新条码（全部 size 行都已有源 SKU 或本地缓存命中）"

    n_need = len(needed_keys)
    _publish_log(f"WB 条码预取：本批需要 {n_need} 个新 EAN-13，正在向 /content/v2/barcodes 申请…")
    res = generate_barcodes(token, n_need)
    if not isinstance(res, dict) or not res.get("success"):
        err = (res or {}).get("error") if isinstance(res, dict) else None
        msg = f"WB 条码预取失败：{err or '未知错误'}（将退化为本地 CRC 凑数）"
        _publish_log(msg)
        return n_need, 0, msg

    codes = res.get("data") or []
    if not isinstance(codes, list):
        codes = []
    # 仅取我们需要的数量；多领的丢弃（WB 已记账给本卖家，留给下次也行）
    codes = [str(c).strip() for c in codes if str(c or "").strip()]
    n_got = min(len(codes), n_need)
    if n_got <= 0:
        msg = "WB 条码预取返回空数组（将退化为本地 CRC 凑数）"
        _publish_log(msg)
        return n_need, 0, msg

    # 2) 灌进缓存（与 _resolve_sku_from_collected_size_row 用同一个 key/cache）
    global _BARCODE_CACHE_DIRTY
    if not isinstance(_BARCODE_CACHE, dict):
        _publish_log("WB 条码预取：本地缓存未就绪，跳过填充（将退化为本地 CRC 凑数）")
        return n_need, n_got, "本地缓存未就绪"
    for i, k in enumerate(needed_keys[:n_got]):
        _BARCODE_CACHE[k] = codes[i]
    _BARCODE_CACHE_DIRTY = True
    try:
        _barcode_cache_save_if_dirty()
    except Exception:
        pass

    if n_got < n_need:
        msg = (
            f"WB 仅返回 {n_got}/{n_need} 个条码；剩余 {n_need - n_got} 个尺码行将退化为本地 CRC 凑数"
        )
        _publish_log(msg)
        return n_need, n_got, msg

    msg = f"WB 条码预取成功：{n_got} 个 EAN-13 已写入缓存（本批不再走本地 CRC 凑数）"
    _publish_log(msg)
    return n_need, n_got, msg


def excel_publish_collect_phase1_batches(
    work_list: list[tuple[int, dict, str, dict[str, Any]]],
    *,
    batch_size: int = CARDS_UPLOAD_MAX_INDEPENDENT_CARDS_PER_REQUEST,
    inter_batch_sleep_sec: float = 0.0,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """
    仅组装 Excel 建卡阶段多批 POST /content/v2/cards/upload 的 JSON 数组，不发起 HTTP。
    返回 (cards_batches, pre_failed_details)。pre_failed_details 为已写入 row_error 的明细 dict（须并入任务 details）。
    """
    cards_batches: list[dict[str, Any]] = []
    pre_failed: list[dict[str, Any]] = []
    if not work_list:
        return cards_batches, pre_failed
    try:
        _barcode_cache_ensure_loaded()
    except Exception:
        pass
    _barcode_auto_gen_stats_reset()
    try:
        bs = int(batch_size)
    except (TypeError, ValueError):
        bs = CARDS_UPLOAD_MAX_INDEPENDENT_CARDS_PER_REQUEST
    bs = max(1, min(bs, CARDS_UPLOAD_MAX_INDEPENDENT_CARDS_PER_REQUEST))

    groups = _excel_partition_work_list_by_source_imt(work_list)
    ind_buffer_payload: list[dict[str, Any]] = []
    ind_buffer_entries: list[tuple[int, dict, str, dict[str, Any]]] = []

    def flush_ind_buffer() -> None:
        nonlocal ind_buffer_payload, ind_buffer_entries
        if not ind_buffer_entries:
            return
        for ci in range(0, len(ind_buffer_entries), bs):
            sub_p = ind_buffer_payload[ci : ci + bs]
            sub_e = ind_buffer_entries[ci : ci + bs]
            try:
                _barcode_auto_gen_stats_flush_log(
                    f"批量列队发布 cards/upload 准备阶段（{len(sub_e)} 卡）"
                )
                _barcode_cache_save_if_dirty()
            except Exception:
                pass
            entries_out: list[dict[str, Any]] = []
            for nmid, row, vendor, one in sub_e:
                entries_out.append(
                    {
                        "nm_id": int(nmid),
                        "vendor": str(vendor),
                        "one": copy.deepcopy(one),
                        "row": copy.deepcopy(row),
                    }
                )
            cards_batches.append({"payload": copy.deepcopy(sub_p), "entries": entries_out})
        ind_buffer_payload = []
        ind_buffer_entries = []

    for gi, group in enumerate(groups):
        if len(group) == 1:
            nmid, row, vendor, one = group[0]
            try:
                ind_buffer_payload.extend(build_cards_payload(row, vendor, omit_media_files=True))
                ind_buffer_entries.append((nmid, row, vendor, one))
            except ValueError as e:
                one["row_error"] = str(e)[:1200]
                pre_failed.append(copy.deepcopy(one))
            if len(ind_buffer_entries) >= bs:
                flush_ind_buffer()
            continue

        rows = [x[1] for x in group]
        vendors = [x[2] for x in group]
        try_merge = len(set(vendors)) == len(vendors)
        merged_payload: list[dict[str, Any]] | None = None
        if try_merge:
            try:
                merged_payload = build_merged_excel_cards_payload_same_source_imt(
                    rows, vendors, omit_media_files=True
                )
            except ValueError:
                merged_payload = None

        if merged_payload is not None:
            flush_ind_buffer()
            try:
                _barcode_auto_gen_stats_flush_log(
                    f"批量列队发布 cards/upload 准备阶段（合并 {len(group)} variant）"
                )
                _barcode_cache_save_if_dirty()
            except Exception:
                pass
            entries_out = [
                {
                    "nm_id": int(nmid),
                    "vendor": str(vendor),
                    "one": copy.deepcopy(one),
                    "row": copy.deepcopy(row),
                }
                for nmid, row, vendor, one in group
            ]
            cards_batches.append({"payload": copy.deepcopy(merged_payload), "entries": entries_out})
            continue

        for nmid, row, vendor, one in group:
            try:
                ind_buffer_payload.extend(build_cards_payload(row, vendor, omit_media_files=True))
                ind_buffer_entries.append((nmid, row, vendor, one))
            except ValueError as e:
                one["row_error"] = str(e)[:1200]
                pre_failed.append(copy.deepcopy(one))
            if len(ind_buffer_entries) >= bs:
                flush_ind_buffer()

    flush_ind_buffer()
    return cards_batches, pre_failed


def excel_publish_assemble_goods_and_stocks_for_excel(
    uid: int,
    pending: list[dict[str, Any]],
    *,
    pub_wh_id: int | None,
    pub_ps_i: int | None,
) -> dict[str, Any]:
    """
    由服务端根据 pending 行（含采集 row、卖家 nm、列表卡）组装 upload/task 的 goods 与 Marketplace stocks 行。
    pending 每项: nm_id, vendor_code, seller_nm_id, row (dict), list_card (dict|None 可选)
    """
    import wb_db

    goods: list[dict[str, Any]] = []
    goods_err_by_nm: dict[int, str] = {}
    for it in pending:
        if not isinstance(it, dict):
            continue
        if not it.get("row_ok"):
            continue
        try:
            snm_i = int(it.get("seller_nm_id") or 0)
        except (TypeError, ValueError):
            snm_i = 0
        if snm_i <= 0:
            continue
        try:
            nmid = int(it.get("nm_id") or 0)
        except (TypeError, ValueError):
            continue
        if nmid <= 0:
            continue
        row_body = it.get("row")
        row_live: dict[str, Any] | None
        if isinstance(row_body, dict) and row_body:
            row_live = wb_db.get_collected_product(nmid, auth_user_id=uid) or row_body
        else:
            row_live = wb_db.get_collected_product(nmid, auth_user_id=uid)
        if not row_live:
            goods_err_by_nm[int(snm_i)] = "无采集行"
            continue
        vendor = str(it.get("vendor_code") or "").strip()
        try:
            s = _first_publishable_size_row_for_prices(row_live, vendor)
            if not s:
                continue
            if s.get("publish_price_cny") is None:
                continue
            pair = _wb_upload_task_price_discount_from_publish_cny(s)
            if not pair:
                continue
            price_task, disc = pair
            price_for_task = int(price_task)
            gd = {"nmID": int(snm_i), "price": int(price_for_task), "discount": int(disc)}
            goods.append(gd)
        except Exception as e:
            goods_err_by_nm[int(snm_i)] = str(e)[:400]

    stocks_all: list[dict] = []
    fallback_seller_nms: list[int] = []
    wh_ok = (
        pub_wh_id is not None
        and pub_ps_i is not None
        and int(pub_wh_id) > 0
        and int(pub_ps_i) >= 1
    )
    if wh_ok:
        wh_i = int(pub_wh_id or 0)
        ps_i = int(pub_ps_i or 0)
        for it in pending:
            if not isinstance(it, dict):
                continue
            if not it.get("row_ok"):
                continue
            try:
                snm_i = int(it.get("seller_nm_id") or 0)
            except (TypeError, ValueError):
                snm_i = 0
            if snm_i <= 0:
                continue
            list_card = it.get("list_card")
            extracted: list[dict] = []
            if isinstance(list_card, dict):
                try:
                    extracted = marketplace_stock_lines_from_list_card(list_card, ps_i)
                except Exception:
                    extracted = []
            if extracted:
                stocks_all.extend(extracted)
            else:
                fallback_seller_nms.append(int(snm_i))

    return {
        "ok": True,
        "goods": goods,
        "goods_err_by_nm": {str(k): v for k, v in goods_err_by_nm.items()},
        "stocks_all": stocks_all,
        "fallback_seller_nms": list(dict.fromkeys(fallback_seller_nms)),
        "has_warehouse": bool(wh_ok),
    }


def _unify_merged_variant_card_level_fields(variants: list[dict]) -> None:
    """
    Wildberries 同一次 cards/upload 里若各 variant 的 title、description、brand、characteristics 不一致，
    常见结果是拆成多个独立 imt/卖家卡（前台 Артикул 区只见单规格）。合并发布时统一为首条 variant；
    差异仅保留在 vendorCode、sizes（条码与价）、variant.dimensions 等。
    """
    if not isinstance(variants, list) or len(variants) < 2:
        return
    ref = variants[0]
    if not isinstance(ref, dict):
        return
    keys = ("title", "description", "brand", "characteristics")
    for v in variants[1:]:
        if not isinstance(v, dict):
            continue
        for k in keys:
            if k not in ref:
                continue
            val = ref[k]
            if k == "characteristics" and isinstance(val, list):
                v[k] = copy.deepcopy(val)
            else:
                v[k] = val
    _publish_log(
        "合并发布：已统一各 variant 的 title/description/brand/characteristics 与首条一致；"
        "货号、条码、价、包装尺寸仍以各行数据为准。"
    )


def build_merged_cards_payload(rows: list[dict], *, omit_media_files: bool = False) -> list:
    """
    合并发布：一次 cards/upload，subjectID 相同，多条 variant。
    要求：至少 2 行、subject_id 一致；凡填写了上家 imt_id 的行须彼此相同。
    """
    if not isinstance(rows, list) or len(rows) < 2:
        raise ValueError("合并发布至少需要 2 条采集记录")
    sids: set[int] = set()
    imt_seen: set[int] = set()
    for r in rows:
        if not isinstance(r, dict):
            raise ValueError("合并发布数据异常")
        sub = r.get("subject_id")
        if sub is None:
            raise ValueError("合并发布：每条记录均需 subject_id")
        sids.add(int(sub))
        im = r.get("imt_id")
        if im is not None and str(im).strip() != "":
            try:
                imt_seen.add(int(im))
            except (TypeError, ValueError):
                pass
    if len(sids) != 1:
        raise ValueError("合并发布要求所选商品类目 subject_id 一致")
    if len(imt_seen) > 1:
        raise ValueError("合并发布要求所选行的上家 imt_id 相同")

    variants: list[dict] = []
    for r in rows:
        vc = resolve_vendor_code_for_publish(r)
        variants.append(build_variant_dict_from_row(r, vc, omit_media_files=omit_media_files))
    _unify_merged_variant_card_level_fields(variants)
    return [{"subjectID": int(rows[0]["subject_id"]), "variants": variants}]


def normalize_vendor_code(s: str) -> str:
    """与 WB 列表返回对比时统一 Unicode（含俄文）形态。"""
    return unicodedata.normalize("NFKC", (s or "").strip())


def _direct_vendor_strings(d: dict) -> list[str]:
    """单条卡片/尺码行上可能出现的货号、SKU 字符串。"""
    out: list[str] = []
    for key in (
        "vendorCode",
        "vendor_code",
        "supplierVendorCode",
        "supplierArticle",
        "article",
        "articleNumber",
    ):
        v = d.get(key)
        if v is None:
            continue
        s = str(v).strip()
        if s:
            out.append(s)
    skus = d.get("skus")
    if isinstance(skus, list):
        for x in skus:
            if x is None:
                continue
            s = str(x).strip()
            if s:
                out.append(s)
    elif d.get("sku") is not None:
        s = str(d["sku"]).strip()
        if s:
            out.append(s)
    return out


def _vendor_string_matches_want(code: str, want: str) -> bool:
    w = normalize_vendor_code(want)
    t = normalize_vendor_code(code)
    if not w or not t:
        return False
    if t == w:
        return True
    # 纯数字货号：列表与上传前导零可能不一致，按整数比较
    if t.isdigit() and w.isdigit():
        try:
            if int(t) == int(w):
                return True
        except ValueError:
            pass
    # 列表里常见 skus: 货号-尺码，如 WB769E701B169D-36
    if t.startswith(w + "-") or t.startswith(w + "_"):
        return True
    return False


def _vendor_strings_match_want(strings: list[str], want: str) -> bool:
    return any(_vendor_string_matches_want(s, want) for s in strings)


def _publish_scan_error_list_for_vendor(token: str, vendor: str) -> None:
    r = content_cards_error_list(token, limit=50)
    if not r.get("success"):
        _publish_log(f"cards/error/list 查询失败（可忽略）: {(r.get('error') or '')[:500]}")
        _publish_log_wb_failure_if_official("cards/error/list", r)
        return
    hits: list[str] = []
    for batch in r.get("items") or []:
        if not isinstance(batch, dict):
            continue
        vcs = batch.get("vendorCodes")
        if not isinstance(vcs, list):
            continue
        matched = any(_vendor_string_matches_want(str(vc), vendor) for vc in vcs)
        if not matched:
            continue
        errs = batch.get("errors")
        try:
            blob = json.dumps(errs, ensure_ascii=False, default=str)
        except Exception:
            blob = repr(errs)
        if len(blob) > 1800:
            blob = blob[:1800] + "…"
        hits.append(blob)
    if hits:
        _publish_log("cards/error/list 中与当前货号相关的错误批次:\n  " + "\n  ---\n  ".join(hits[:5]))
    else:
        _publish_log("cards/error/list 首页未出现本货号批次（可能尚未入错误或已通过）")


def card_matches_vendor_in_list_item(card: dict, want_vendor: str) -> bool:
    """
    WB get/cards/list 单项：vendorCode 可能在顶层，也可能只在 sizes[].skus（带 -尺码 后缀）。
    """
    if not isinstance(card, dict):
        return False
    if _vendor_strings_match_want(_direct_vendor_strings(card), want_vendor):
        return True
    for arr_key in ("sizes", "nomenclatures", "variants"):
        arr = card.get(arr_key)
        if not isinstance(arr, list):
            continue
        for row in arr:
            if isinstance(row, dict) and _vendor_strings_match_want(_direct_vendor_strings(row), want_vendor):
                return True
    return False


def extract_nm_id_from_list_card(card: dict, want_vendor: str) -> int | None:
    """
    在列表返回的卡片对象上解析与 want_vendor 对应的卖家 nmID。

    合并卡/多变体：货号常在 sizes（或 nomenclatures、variants）子对象上，且每行各有 nmID；
    顶层 nmID 往往只是「其中一个变体」。若先匹配到子行却返回顶层 nmID，会把图价挂到错误的 nm，
    前台也会像「没捆在一起」。因此必须先命中匹配货号的子行并取其 nmID，再回退顶层。
    """
    if not isinstance(card, dict):
        return None
    parent_nm: int | None = None
    for k in ("nmID", "nmId"):
        if k not in card:
            continue
        try:
            parent_nm = int(card[k])
            break
        except (TypeError, ValueError):
            pass
    for arr_key in ("sizes", "nomenclatures", "variants"):
        arr = card.get(arr_key)
        if not isinstance(arr, list):
            continue
        for row in arr:
            if not isinstance(row, dict):
                continue
            if not _vendor_strings_match_want(_direct_vendor_strings(row), want_vendor):
                continue
            for k in ("nmID", "nmId"):
                if k not in row:
                    continue
                try:
                    return int(row[k])
                except (TypeError, ValueError):
                    continue
            if parent_nm is not None:
                return parent_nm
    if _vendor_strings_match_want(_direct_vendor_strings(card), want_vendor):
        return parent_nm
    return None


def marketplace_stock_lines_from_list_card_for_vendor(
    card: dict,
    want_vendor: str,
    amount: int,
) -> list[dict]:
    """
    从 get/cards/list 返回的“单卡”对象里，提取 **指定 vendorCode 对应那一行** 的库存写入行。

    目的：Excel 发布流程中，列表命中 vendor→nm 时同一张 card 已在内存中，
    可以直接抽取 chrtID/sku 供 Marketplace PUT /api/v3/stocks 使用，避免库存阶段再次逐 nm 拉卡。

    返回 stocks 行：优先 chrtId（更稳），否则 sku。每行都带 amount。
    """
    try:
        amt = int(amount)
    except (TypeError, ValueError):
        amt = 0
    if amt < 1 or not isinstance(card, dict):
        return []

    def add_sku_rows(row: dict) -> list[dict]:
        out: list[dict] = []
        skus = row.get("skus")
        if isinstance(skus, list):
            for x in skus:
                s = str(x).strip() if x is not None else ""
                if s:
                    out.append({"sku": s, "amount": amt})
        # 注意：vendorCode 不是 Marketplace 的 sku/条码，不能用于写库存（会 409 NotFound）
        for k in ("sku", "barcode", "wbBarcode"):
            v = row.get(k)
            s = str(v).strip() if v is not None else ""
            if s and not any(it.get("sku") == s for it in out):
                out.append({"sku": s, "amount": amt})
        return out

    def add_chrt_rows(row: dict) -> list[dict]:
        from wb_api import size_row_chrt_id

        cid = size_row_chrt_id(row) if isinstance(row, dict) else None
        return [{"chrtId": int(cid), "amount": amt}] if cid is not None else []

    # 先在 sizes/nomenclatures/variants 上找“匹配 vendor 的子行”，并从该子行取 chrtID/sku
    for arr_key in ("sizes", "nomenclatures", "variants"):
        arr = card.get(arr_key)
        if not isinstance(arr, list):
            continue
        for row in arr:
            if not isinstance(row, dict):
                continue
            if not _vendor_strings_match_want(_direct_vendor_strings(row), want_vendor):
                continue
            chrt_rows = add_chrt_rows(row)
            if chrt_rows:
                return chrt_rows
            sku_rows = add_sku_rows(row)
            if sku_rows:
                return sku_rows

    # 若子行没带货号，但顶层带货号（较少见），仍不要使用顶层 vendorCode 作为 sku；
    # 这里仅允许顶层自身就带了 chrtId/sku（极少见）。
    if _vendor_strings_match_want(_direct_vendor_strings(card), want_vendor):
        chrt_rows = add_chrt_rows(card)
        if chrt_rows:
            return chrt_rows
        sku_rows = add_sku_rows(card)
        if sku_rows:
            return sku_rows

    return []


def marketplace_stock_lines_from_list_card(
    card: dict,
    amount: int,
) -> list[dict]:
    """
    从 get/cards/list 返回的“单卡”对象里，直接提取可用于 Marketplace PUT /api/v3/stocks 的库存行。

    注意：Marketplace 库存接口的 sku 需要真实条码；vendorCode 不是条码，禁止作为 sku。
    因此这里的优先级是：sizes[].chrtId > sizes[].skus/sku/barcode/wbBarcode。
    """
    try:
        amt = int(amount)
    except (TypeError, ValueError):
        amt = 0
    if amt < 1 or not isinstance(card, dict):
        return []

    from wb_api import all_chrt_ids_for_marketplace_stocks, all_skus_for_marketplace_stocks

    chrt_ids = all_chrt_ids_for_marketplace_stocks(card)
    if chrt_ids:
        return [{"chrtId": int(x), "amount": amt} for x in chrt_ids if int(x) > 0]

    skus = all_skus_for_marketplace_stocks(card)
    out: list[dict] = []
    seen: set[str] = set()
    for s in skus:
        t = str(s).strip() if s is not None else ""
        if not t or t in seen:
            continue
        seen.add(t)
        out.append({"sku": t, "amount": amt})
    return out


def put_marketplace_stocks_batched(
    token: str,
    warehouse_id: int,
    stocks_all: list[dict],
    *,
    max_lines_per_request: int | None = None,
) -> tuple[bool, str]:
    """
    仅负责“把已组装好的 stocks 行”分块提交到 Marketplace PUT /api/v3/stocks/{warehouseId}。
    用于 Excel 场景复用 list_card 提取出的 sku/chrtId，避免重复拉卡。
    """
    if not token:
        return False, "未配置 API Token"
    try:
        wh_id = int(warehouse_id)
    except (TypeError, ValueError):
        return False, "仓库无效"
    if wh_id <= 0:
        return False, "仓库无效"
    if not isinstance(stocks_all, list) or not stocks_all:
        return True, "无 stocks 行，跳过 Marketplace 库存"

    lim_env = _env_int("WB_MARKETPLACE_STOCKS_PUT_MAX_LINES", 500)
    lim_env = max(1, min(lim_env, 5000))
    lim = lim_env if max_lines_per_request is None else int(max(1, min(int(max_lines_per_request), 5000)))

    from wb_api import put_marketplace_stocks

    ok_chunks = 0
    for i in range(0, len(stocks_all), lim):
        chunk = stocks_all[i : i + lim]
        r = put_marketplace_stocks(token, wh_id, chunk)
        if not r.get("success"):
            _publish_log_wb_failure_if_official(
                f"Marketplace PUT /api/v3/stocks(批量) warehouse_id={wh_id} 行数={len(chunk)}", r
            )
            err = (r.get("error") or "未知错误")[:2000]
            return False, f"写入库存失败：{err}"
        ok_chunks += 1
        _publish_log(
            f"Marketplace 批量库存已提交 warehouse_id={wh_id} 行数={len(chunk)} "
            f"http={r.get('http_status')}（分块 {ok_chunks}）"
        )
    return True, f"批量库存提交完成：stocks 行={len(stocks_all)}，PUT 分块={ok_chunks}"

def extract_seller_nm_from_upload_response(data: Any, raw: str | None = None) -> int | None:
    """
    cards/upload 的 HTTP 200 正文里，nmID 可能在任意嵌套层；递归收集后再从常见槽位取。
    """
    ids = collect_product_ids_from_json(data or {})
    for x in ids.get("nmID") or []:
        try:
            return int(x)
        except (TypeError, ValueError):
            continue
    if isinstance(data, dict):
        d = data.get("data")
        if isinstance(d, dict):
            for key in ("nomenclatures", "cards", "variants", "upload", "items"):
                arr = d.get(key)
                if isinstance(arr, list):
                    for item in arr:
                        if not isinstance(item, dict):
                            continue
                        nm = item.get("nmID") or item.get("nmId") or item.get("nm_id")
                        if nm is not None:
                            try:
                                return int(nm)
                            except (TypeError, ValueError):
                                pass
                elif isinstance(arr, dict):
                    nm = arr.get("nmID") or arr.get("nmId")
                    if nm is not None:
                        try:
                            return int(nm)
                        except (TypeError, ValueError):
                            pass
    if raw and isinstance(raw, str):
        for pat in (r'"nmID"\s*:\s*(\d{6,})', r'"nmId"\s*:\s*(\d{6,})'):
            m = re.search(pat, raw)
            if m:
                try:
                    return int(m.group(1))
                except ValueError:
                    pass
    return None


def build_vendor_nm_map_from_upload_response(data: Any) -> dict[str, int]:
    """
    合并 upload 成功后，WB 响应 JSON 里可能在任意嵌套处出现 { vendorCode, nmID }。
    收集为 normalize_vendor_code 后的货号 -> 卖家 nmID，供每条变体挂图/改价前优先使用，
    避免仅依赖商品列表扫描时误命中兄弟变体。
    """
    out: dict[str, int] = {}

    def _put(vc_raw: Any, nm_raw: Any) -> None:
        if vc_raw is None or nm_raw is None:
            return
        k = normalize_vendor_code(str(vc_raw).strip())
        if not k:
            return
        try:
            n = int(nm_raw)
        except (TypeError, ValueError):
            return
        if n <= 0:
            return
        prev = out.get(k)
        if prev is not None and prev != n:
            _publish_log(
                f"合并发布 upload 响应：货号 {k!r} 出现多个 nmID（{prev} 与 {n}），保留后者"
            )
        out[k] = n

    def _walk(obj: Any) -> None:
        if isinstance(obj, dict):
            vc = obj.get("vendorCode") or obj.get("vendor_code")
            nm = obj.get("nmID") or obj.get("nmId") or obj.get("nm_id")
            if vc is not None and nm is not None:
                _put(vc, nm)
            for v in obj.values():
                _walk(v)
        elif isinstance(obj, list):
            for x in obj:
                _walk(x)

    _walk(data)
    return out


def _vendor_code_suffix_search_queries(v: str) -> list[str]:
    """
    从卖家货号派生更短的 textSearch 候选：尾部连续数字段、去掉前 9 位全数字前缀后的尾段
    （常见为日期 yyyymmdd + 源 nm_id）。WB 的 textSearch 对整串货号常返回空，对数字尾段有时能命中。
    """
    norm = normalize_vendor_code(v)
    out: list[str] = []
    m = re.search(r"(\d{6,})$", norm)
    if m:
        suf = m.group(1)
        if len(suf) >= 6:
            out.append(suf)
    if len(norm) >= 18 and norm[:9].isdigit() and norm[9:].isdigit():
        tail = norm[9:]
        if len(tail) >= 6 and tail not in out:
            out.append(tail)
    return out


def _text_search_vendor_candidates(vendor: str) -> list[str]:
    v = normalize_vendor_code(vendor)
    out: list[str] = []
    for x in (v, v.split(",")[0].strip() if "," in v else "", v[:24].strip(), v[:16].strip()):
        if x and len(x) >= 3 and x not in out:
            out.append(x)
    if v.isdigit():
        try:
            norm = str(int(v))
            if norm and norm not in out and len(norm) >= 3:
                out.append(norm)
        except ValueError:
            pass
    for s in _vendor_code_suffix_search_queries(v):
        if s not in out:
            out.append(s)
    return out


def try_find_card_via_text_search(
    token: str,
    vendor: str,
    *,
    deadline: float | None = None,
    with_photo: int | None = -1,
) -> tuple[dict | None, str]:
    """
    用列表接口 filter.textSearch 缩小范围，再在结果里按 vendorCode / sizes[].skus 等与货号匹配。
    deadline: monotonic 时刻，超过则立即放弃。
    """
    from wb_api import get_product_list

    last_err = ""
    for q in _text_search_vendor_candidates(vendor):
        if deadline is not None and time.monotonic() >= deadline:
            _publish_log("textSearch 中止：已超过 nmID 查找时间上限")
            return None, last_err or "nmID 查找超时"
        r = get_product_list(
            token,
            limit=100,
            cursor_next=None,
            text_search=q,
            verbose=False,
            with_photo=with_photo,
        )
        _publish_log_get_cards_list_response(
            f"textSearch q={q!r}",
            r,
            extra="（在返回卡片中按 vendorCode/skus 匹配本次货号）",
        )
        if not r.get("success"):
            er = r.get("error") or ""
            _publish_log(f"textSearch 商品列表请求失败 textSearch={q!r}: {er}")
            _publish_log_wb_failure_if_official(f"get/cards/list textSearch={q!r}", r)
            last_err = er or last_err
            continue
        for c in r.get("data") or []:
            if not isinstance(c, dict):
                continue
            if extract_nm_id_from_list_card(c, vendor) is not None:
                return c, ""
    return None, last_err


def collect_product_ids_from_json(obj: Any, out: dict | None = None) -> dict:
    if out is None:
        out = {"nmID": [], "imtID": [], "nomenclatures": [], "upload": [], "_extras": []}
    keys_nm = frozenset({"nmID", "nmId", "nm_id"})
    keys_imt = frozenset({"imtID", "imtId", "imt_id"})
    keys_nomen = frozenset({"nomenclatures", "nomenclature"})
    keys_upload = frozenset({"uploadID", "uploadId", "upload_id", "taskId", "task_id"})

    def add_unique(lst, val):
        if val is None or val in lst:
            return
        lst.append(val)

    if isinstance(obj, dict):
        for k, v in obj.items():
            if k in keys_nm:
                add_unique(out["nmID"], v)
            elif k in keys_imt:
                add_unique(out["imtID"], v)
            elif k in keys_nomen and isinstance(v, (list, dict)):
                add_unique(out["nomenclatures"], v)
            elif k in keys_upload:
                add_unique(out["upload"], v)
            elif isinstance(k, str) and k.lower() in ("nmid", "imtid") and isinstance(v, (int, str)):
                add_unique(out["nmID" if "nm" in k.lower() else "imtID"], v)
            if isinstance(v, (dict, list)):
                collect_product_ids_from_json(v, out)
    elif isinstance(obj, list):
        for x in obj:
            collect_product_ids_from_json(x, out)
    return out


def _find_card_nm_list_pages(
    token: str,
    vendor_code: str,
    *,
    text_search: str | None,
    max_pages: int,
    list_verbose: bool,
    progress_label: str,
    deadline: float | None,
    with_photo: int | None,
    log_phase: str,
) -> tuple[dict | None, str]:
    """在 get/cards/list 上翻页，直到命中与 vendor_code 对应的 nm 行或页尽。"""
    from wb_api import get_product_list

    vc_raw = str(vendor_code).strip()
    cursor = None
    label = (progress_label or "vendor").strip() or "vendor"
    pages_done = 0
    ts_note = f" textSearch={text_search!r}" if text_search else " 无 textSearch（全量排序列表）"
    for pg in range(max(1, max_pages)):
        if deadline is not None and time.monotonic() >= deadline:
            _publish_log("商品列表扫描中止：已超过 nmID 查找时间上限")
            return None, "nmID 查找超时"
        r = get_product_list(
            token,
            limit=100,
            cursor_next=cursor,
            text_search=text_search,
            verbose=list_verbose,
            with_photo=with_photo,
        )
        pages_done = pg + 1
        _publish_log_get_cards_list_response(
            f"{log_phase} vendor={vc_raw!r} 第{pages_done}/{max_pages}页{ts_note}",
            r,
            extra=f"请求 cursor={cursor!r}",
        )
        if not r.get("success"):
            er = r.get("error") or "list failed"
            _publish_log(f"商品列表接口失败（{log_phase} 第 {pages_done}/{max_pages} 页）: {er}")
            _publish_log_wb_failure_if_official(
                f"get/cards/list {log_phase} 第{pages_done}/{max_pages}页 vendor={vc_raw!r}{ts_note}",
                r,
            )
            return None, er
        for c in r.get("data") or []:
            if not isinstance(c, dict):
                continue
            nm_hit = extract_nm_id_from_list_card(c, vendor_code)
            if nm_hit is not None:
                _publish_log(
                    f"商品列表匹配成功 {label} 第 {pages_done} 页 seller_nmID={nm_hit} "
                    f"货号={vc_raw!r}（日志中的「本页首卡摘要」仅反映接口返回顺序，不代表命中行）"
                )
                _publish_log_vendor_nm_match_ok(
                    vc_raw,
                    nm_hit,
                    source="get/cards/list 卡内 vendorCode/skus 与本地货号一致",
                    page=pages_done,
                    prog_label=label,
                )
                return c, ""
        cursor = r.get("cursor")
        cards = r.get("data") or []
        if not cards or not cursor:
            break
    return None, ""


def find_card_nm_by_vendor(
    token: str,
    vendor_code: str,
    *,
    max_pages: int = 15,
    list_verbose: bool = False,
    progress_label: str = "",
    deadline: float | None = None,
    with_photo: int | None = -1,
):
    """
    先按货号尾段等做列表预筛（filter.textSearch），再全量翻页扫描。
    WB_PUBLISH_LIST_SCAN_PREFILTER=0 关闭预筛；WB_PUBLISH_LIST_PREFILTER_MAX_PAGES 控制每轮预筛最大页数（默认 2）。
    """
    vc_raw = str(vendor_code).strip()
    label = (progress_label or "vendor").strip() or "vendor"
    hints = _vendor_code_suffix_search_queries(vc_raw)
    if _env_int("WB_PUBLISH_LIST_SCAN_PREFILTER", 1) != 0 and hints:
        pre_pages = max(1, _env_int("WB_PUBLISH_LIST_PREFILTER_MAX_PAGES", 2))
        for hi, q in enumerate(hints):
            if deadline is not None and time.monotonic() >= deadline:
                _publish_log("列表预筛中止：已超过 nmID 查找时间上限")
                return None, "nmID 查找超时"
            _publish_log(
                f"列表预筛[{hi + 1}/{len(hints)}] {label} 货号={vc_raw!r} textSearch={q!r} "
                f"最多 {min(pre_pages, max_pages)} 页（命中则跳过全量大页）"
            )
            card, err = _find_card_nm_list_pages(
                token,
                vendor_code,
                text_search=q,
                max_pages=min(pre_pages, max_pages),
                list_verbose=list_verbose,
                progress_label=progress_label,
                deadline=deadline,
                with_photo=with_photo,
                log_phase="列表预筛",
            )
            if card:
                return card, err
            if err and err not in ("", "nmID 查找超时"):
                return None, err
            if err == "nmID 查找超时":
                return None, err

    _publish_log(
        f"卖家商品列表按 vendorCode 全量扫描 {label}={vc_raw!r}，最多 {max_pages} 页（不逐页刷屏；失败会打接口错误）"
    )
    card, err = _find_card_nm_list_pages(
        token,
        vendor_code,
        text_search=None,
        max_pages=max_pages,
        list_verbose=list_verbose,
        progress_label=progress_label,
        deadline=deadline,
        with_photo=with_photo,
        log_phase="列表扫描",
    )
    if card:
        return card, err
    if err == "nmID 查找超时":
        return None, err
    _publish_log(
        f"商品列表扫描结束：未匹配 vendorCode={vc_raw!r}（可加大 WB_PUBLISH_LIST_MAX_PAGES 或稍后重试）"
    )
    return None, err or ""


def resolve_vendor_codes_via_unified_list_scan(
    token: str,
    vendor_codes: list[str],
    *,
    progress_label: str = "",
    deadline: float | None = None,
) -> tuple[dict[str, tuple[int, dict]], int, str]:
    """
    Excel 等批量场景：整批 cards/upload 结束后，用**同一条** get/cards/list cursor 链翻页，
    在每一页上对**所有尚未命中**的卖家编码各做一次 extract_nm_id_from_list_card，直到找齐或页尽。

    返回 (vendor -> (seller_nm_id, list_card 字典), 实际扫描页数, 接口错误摘要；无接口错误时第三项为空串)。
    未找齐的货号不会出现在 dict 中，由调用方报错。
    最大页数：WB_EXCEL_UNIFIED_LIST_MAX_PAGES（默认 5；Excel 发布侧可配合多轮重试）。
    """
    from wb_api import get_product_list

    uniq: list[str] = []
    seen: set[str] = set()
    for v in vendor_codes:
        s = str(v).strip()
        if not s or s in seen:
            continue
        seen.add(s)
        uniq.append(s)
    remaining: set[str] = set(uniq)
    found: dict[str, tuple[int, dict]] = {}
    max_pg = max(1, _env_int("WB_EXCEL_UNIFIED_LIST_MAX_PAGES", 5))
    label = (progress_label or "excel_unified").strip() or "excel_unified"
    cursor = None
    pages_done = 0
    last_err = ""

    _publish_log(
        f"Excel 统一列表扫描 [{label}]：待匹配卖家编码 {len(remaining)} 个，"
        f"单链翻页至多 {max_pg} 页（可调 WB_EXCEL_UNIFIED_LIST_MAX_PAGES）"
    )

    def _infer_excel_task_prefix(vendors: list[str]) -> str:
        """
        Excel 发布的 vendorCode 常形如：{task_id}_{index}。
        这里尽量推断出可用于 filter.textSearch 的任务号前缀（例如 20260401029），
        以便先预筛减少翻页扫描成本。
        """
        if not vendors:
            return ""
        v0 = str(vendors[0]).strip()
        if "_" in v0:
            cand = v0.split("_", 1)[0].strip()
            if cand and all(str(v).strip().startswith(cand + "_") for v in vendors):
                return cand[:64]
        # 兜底：取最长公共前缀，再去掉尾部 '_' 与数字
        lcp = v0
        for v in vendors[1:]:
            s = str(v).strip()
            i = 0
            m = min(len(lcp), len(s))
            while i < m and lcp[i] == s[i]:
                i += 1
            lcp = lcp[:i]
            if not lcp:
                break
        lcp = lcp.rstrip("_")
        while lcp and lcp[-1].isdigit():
            lcp = lcp[:-1]
        lcp = lcp.rstrip("_").strip()
        return lcp[:64]

    # A) 先做 textSearch 预筛（通常 1~3 次请求就能把本批新卡筛出来），再精确按 vendorCode/skus 匹配。
    # 注意：WB 的 textSearch 命中规则不稳定：有时任务号前缀命中为 0。这里做多候选 query，尽量减少翻页扫描成本。
    def _excel_text_search_candidates(vendors: list[str]) -> list[str]:
        if not vendors:
            return []
        cands: list[str] = []
        seen_q: set[str] = set()

        def add_q(q: str) -> None:
            t = str(q).strip()
            if not t or t in seen_q:
                return
            seen_q.add(t)
            cands.append(t[:64])

        prefix = _infer_excel_task_prefix(vendors)
        if prefix and len(prefix) >= 6:
            add_q(prefix)
            # 一些情况下只索引了后段数字（例如只搜 8 位能命中）
            if len(prefix) >= 8:
                add_q(prefix[-8:])

        # 再加少量“具体 vendorCode”候选（一般是 {task}_{idx}），最多取前 2 个，避免请求过多
        for v0 in vendors[:2]:
            v0s = str(v0).strip()
            if not v0s:
                continue
            add_q(v0s)
            if "_" in v0s:
                head = v0s.split("_", 1)[0].strip()
                if head:
                    add_q(head)
                    if len(head) >= 8:
                        add_q(head[-8:])
        return cands[:3]

    for qi, q in enumerate(_excel_text_search_candidates(uniq)):
        if not remaining:
            break
        if deadline is not None and time.monotonic() >= deadline:
            last_err = "nmID 查找超时"
            _publish_log(f"Excel 统一列表扫描 [{label}]：textSearch 预筛前已超时，中止")
            return found, pages_done, last_err
        r0 = get_product_list(
            token,
            limit=100,
            cursor_next=None,
            text_search=q,
            verbose=False,
            with_photo=-1,
        )
        _publish_log_get_cards_list_response(
            f"Excel统一列表 [{label}] 预筛[{qi + 1}] textSearch={q!r}",
            r0,
            extra=f"（在返回卡片中按 vendorCode/skus 匹配本批货号）仍缺 {len(remaining)} 个货号",
        )
        if not r0.get("success"):
            last_err = str(r0.get("error") or last_err or "list failed")
            _publish_log(f"Excel 统一列表扫描 textSearch 预筛失败: {last_err}")
            _publish_log_wb_failure_if_official(
                f"get/cards/list Excel统一列表 textSearch 预筛 {q!r}", r0
            )
            continue
        cards0 = r0.get("data") or []
        for c in cards0:
            if not isinstance(c, dict):
                continue
            for v in list(remaining):
                nm_hit = extract_nm_id_from_list_card(c, v)
                if nm_hit is not None:
                    found[v] = (nm_hit, c)
                    remaining.discard(v)
                    _publish_log_vendor_nm_match_ok(
                        v,
                        nm_hit,
                        source="Excel 统一列表（textSearch 预筛后，卡内货号与本地一致）",
                        page=0,
                        prog_label=label,
                    )

    # B) 仍未找齐时再分页兜底；若仅缺少量，限制兜底页数，避免每轮扫满 5 页大响应。
    fallback_max_pg = max_pg
    if remaining and len(remaining) <= 3:
        fallback_max_pg = min(max_pg, 2)
    if remaining and fallback_max_pg != max_pg:
        _publish_log(
            f"Excel 统一列表扫描 [{label}]：预筛后仍缺 {len(remaining)} 个货号，"
            f"本轮分页兜底页数从 {max_pg} 降为 {fallback_max_pg}"
        )

    for pg in range(fallback_max_pg):
        if deadline is not None and time.monotonic() >= deadline:
            last_err = "nmID 查找超时"
            _publish_log(f"Excel 统一列表扫描 [{label}]：已超过 nmID 查找时间上限，中止")
            break
        r = get_product_list(
            token,
            limit=100,
            cursor_next=cursor,
            text_search=None,
            verbose=False,
            with_photo=-1,
        )
        pages_done = pg + 1
        _publish_log_get_cards_list_response(
            f"Excel统一列表 [{label}] 第{pages_done}/{fallback_max_pg}页 无textSearch",
            r,
            extra=f"cursor={cursor!r}；仍缺 {len(remaining)} 个货号",
        )
        if not r.get("success"):
            last_err = str(r.get("error") or "list failed")
            _publish_log(f"Excel 统一列表扫描 第{pages_done}页 接口失败: {last_err}")
            _publish_log_wb_failure_if_official(
                f"get/cards/list Excel统一列表 第{pages_done}页", r
            )
            break
        cards = r.get("data") or []
        for c in cards:
            if not isinstance(c, dict):
                continue
            for v in list(remaining):
                nm_hit = extract_nm_id_from_list_card(c, v)
                if nm_hit is not None:
                    found[v] = (nm_hit, c)
                    remaining.discard(v)
                    _publish_log_vendor_nm_match_ok(
                        v,
                        nm_hit,
                        source="Excel 统一列表（单链翻页，卡内货号与本地一致）",
                        page=pages_done,
                        prog_label=label,
                    )
        if not remaining:
            break
        cursor = r.get("cursor")
        if not cards or not cursor:
            break

    if remaining:
        _publish_log(
            f"Excel 统一列表扫描结束：命中 {len(found)}/{len(uniq)}；"
            f"仍未出现的货号：{', '.join(repr(x) for x in sorted(remaining))}"
            + (f"；{last_err}" if last_err else "")
        )
    else:
        _publish_log(
            f"Excel 统一列表扫描结束：{len(found)} 个卖家编码均已匹配（共扫 {pages_done} 页）"
        )

    return found, pages_done, last_err


def _cards_upload_body_has_error(body: Any) -> tuple[bool, str]:
    if not isinstance(body, dict):
        return False, ""
    if body.get("error") is True:
        return True, str(body.get("errorText") or body.get("message") or body)[:2000]
    data = body.get("data")
    if isinstance(data, dict) and data.get("error") is True:
        return True, str(data.get("errorText") or data)[:2000]
    return False, ""


def _cards_upload_business_notices(body: Any) -> tuple[list[str], bool]:
    """
    WB 常在 HTTP 200 且 error=false 时，把条码/尺码等校验说明放在 additionalErrors 或 errorText。
    返回 (可读行列表, 是否应视为发布失败)。
    """
    lines: list[str] = []
    blocking = False
    if not isinstance(body, dict):
        return lines, blocking

    def _consume_ae(ae: Any, prefix: str) -> None:
        nonlocal blocking
        if ae is None:
            return
        if ae == {} or ae == []:
            return
        blocking = True
        if isinstance(ae, dict):
            for k, v in ae.items():
                lines.append(f"{prefix}[{k}]: {v}")
        else:
            try:
                lines.append(f"{prefix}: {json.dumps(ae, ensure_ascii=False)[:3500]}")
            except TypeError:
                lines.append(f"{prefix}: {str(ae)[:3500]}")

    et = body.get("errorText")
    if isinstance(et, str) and et.strip():
        lines.append(f"errorText: {et.strip()}")
        blocking = True

    _consume_ae(body.get("additionalErrors"), "additionalErrors")

    data = body.get("data")
    if isinstance(data, dict):
        det = data.get("errorText")
        if isinstance(det, str) and det.strip():
            lines.append(f"data.errorText: {det.strip()}")
            blocking = True
        _consume_ae(data.get("additionalErrors"), "data.additionalErrors")

    return lines, blocking


def _media_attempt_primary_err_key(att: list[dict], err_u: str) -> str:
    """从 media/file 尝试明细中取主错误文案，供精简模式下挂图失败去重统计。"""
    for a in att:
        d = a.get("data")
        if isinstance(d, dict):
            v = d.get("errorText")
            if isinstance(v, str) and v.strip():
                return v.strip()[:400]
        e = str(a.get("error") or "").strip()
        if e:
            return e[:400]
    return (err_u or "未知")[:400]


def _format_media_file_official_attempts(attempts: list[dict]) -> str:
    """
    将 uploadfile / file 各一次尝试的官方返回整理成多行文本（写入 _publish_log 与 media 摘要）。
    含 HTTP 状态、errorText（若有）、error 摘要、raw_body（截断）。
    """
    lines: list[str] = []
    for att in attempts:
        fld = att.get("field", "")
        hs = att.get("http_status")
        raw = (att.get("raw") or "").strip()
        data = att.get("data")
        et = ""
        if isinstance(data, dict):
            v = data.get("errorText")
            if isinstance(v, str) and v.strip():
                et = v.strip()
        err_s = str(att.get("error") or "").strip()
        parts: list[str] = [f"字段={fld!r}"]
        if hs is not None:
            parts.append(f"HTTP={hs}")
        if et:
            parts.append(f"errorText={et}")
        elif err_s:
            parts.append(f"error={err_s[:2000]}")
        if raw:
            parts.append(f"raw_body={raw[:3000]}")
        lines.append("  " + " | ".join(parts))
    return "\n".join(lines) if lines else "  (无尝试明细)"


def _media_file_field_names() -> tuple[str, ...]:
    """
    media/file 表单字段顺序。默认只试官方 uploadfile（少一次无效请求）。
    设 WB_MEDIA_FILE_TRY_ALT_FIELD=1/true 时再试 file（与旧行为一致）。
    """
    alt = (os.environ.get("WB_MEDIA_FILE_TRY_ALT_FIELD") or "").strip().lower()
    if alt in ("1", "true", "yes", "on"):
        return ("uploadfile", "file")
    return ("uploadfile",)


def _media_file_try_fields(
    token: str,
    blob: bytes,
    fn: str,
    ctype: str,
    nm_id: int,
    photo_number: int,
) -> tuple[bool, str, list[dict]]:
    """
    依次尝试 _media_file_field_names() 中的字段。返回 (是否成功, 简短错误摘要, 各次尝试的官方返回明细供日志)。
    """
    attempts: list[dict] = []
    last_err = ""
    for fld in _media_file_field_names():
        up = content_media_upload_file(
            token, blob, fn, ctype, nm_id=nm_id, photo_number=photo_number, field_name=fld
        )
        attempts.append(
            {
                "field": fld,
                "http_status": up.get("http_status"),
                "error": up.get("error"),
                "raw": up.get("raw") or "",
                "data": up.get("data"),
            }
        )
        if up.get("success"):
            return True, "", []
        last_err = str(up.get("error") or last_err)
    return False, (last_err or "未知错误")[:800], attempts


def _ordered_image_entries(row: dict, web_root: str) -> list[tuple[str, str]]:
    """
    按 images_json 顺序返回 [("http", url) | ("path", abspath)]。
    """
    try:
        nmid = int(row.get("nm_id") or 0)
    except (TypeError, ValueError):
        nmid = 0
    ij = row.get("images_json")
    items: list[tuple[str, str]] = []
    base = ""
    if nmid > 0 and web_root:
        base = os.path.realpath(os.path.join(web_root, "uploads", "product_images", str(nmid)))
    if isinstance(ij, list):
        for u in ij:
            if not isinstance(u, str):
                continue
            s = u.strip().split()[0]
            if not s:
                continue
            if s.startswith("http://") or s.startswith("https://"):
                items.append(("http", s))
                continue
            if s.startswith("/api/product-image-file") and base:
                q = urllib.parse.urlparse(s)
                qs = urllib.parse.parse_qs(q.query or "")
                try:
                    qnm = int((qs.get("nm_id") or ["0"])[0] or 0)
                except ValueError:
                    qnm = 0
                fn = (qs.get("file") or [""])[0] or ""
                fn = os.path.basename(str(fn))
                if qnm != nmid or not fn:
                    continue
                full = os.path.realpath(os.path.join(base, fn))
                if full.startswith(base + os.sep) and os.path.isfile(full):
                    items.append(("path", full))
    if not items and row.get("main_image"):
        m = str(row["main_image"]).strip().split()[0]
        if m.startswith("http"):
            items.append(("http", m))
    return items


def upload_ordered_images_to_nm(
    token: str,
    nm_id: int,
    row: dict,
    web_root: str,
    *,
    max_files: int = 15,
) -> tuple[bool, str]:
    """
    按 images_json 顺序 POST media/file，避免本地图与外链序号冲突。

    并发：WB_PUBLISH_MEDIA_PARALLEL（默认 4，最大 8）。大于 1 时**仅并行预加载**（下载/读盘）；
    **POST /content/v3/media/file 对同一卖家 nmID 必须串行**——并发上传会导致 WB 返回 400
    「Укажите multipart/form-data  поле uploadfile」等误报。上传仍按序号 i+1 固定 photo_number。
    设为 1 则预加载也串行（与旧行为一致）。
    """
    entries = _ordered_image_entries(row, web_root)[: max(1, max_files)]
    if not entries:
        return True, ""
    from collections import Counter

    compact = _publish_compact_log()
    workers = _publish_media_max_workers()
    if not compact:
        _publish_log(
            f"挂图开始 seller_nm_id={nm_id} 共 {len(entries)} 张（上限 {max_files}），"
            f"预加载并发={workers}（WB_PUBLISH_MEDIA_PARALLEL）；media/file 上传同 nm 串行"
        )

    if workers <= 1:
        logs: list[str] = []
        fail_keys: list[str] = []
        pn = 1
        ok_count = 0
        for i, (kind, val) in enumerate(entries):
            if not compact:
                _publish_log(f"挂图进度 {i + 1}/{len(entries)} seller_nm_id={nm_id} ({kind})")
            if kind == "path":
                try:
                    with open(val, "rb") as f:
                        blob = f.read()
                except OSError as e:
                    logs.append(f"第{i + 1}张本地读取失败: {val} ({e})")
                    if compact:
                        fail_keys.append((f"预读本地: {e}")[:200])
                    else:
                        _publish_log(
                            f"挂图预读失败 seller_nm_id={nm_id} 第{i + 1}/{len(entries)} 张 (path): {e}"
                        )
                    continue
                fn = os.path.basename(val) or f"img_{pn}.jpg"
                ctype = _guess_type_from_path(val)
            else:
                try:
                    blob, ctype = download_bytes_from_url(val)
                except Exception as e:
                    logs.append(f"第{i + 1}张下载失败: {val[:120]}… ({e})")
                    if compact:
                        fail_keys.append((f"下载: {e}")[:200])
                    else:
                        _publish_log(
                            f"挂图下载失败 seller_nm_id={nm_id} 第{i + 1}/{len(entries)} 张 (http): {e}"
                        )
                    continue
                fn = val.rsplit("/", 1)[-1].split("?")[0] or f"img_{pn}.webp"
                if not fn.lower().endswith((".webp", ".jpg", ".jpeg", ".png", ".gif")):
                    fn = fn + ".webp"
            ok_u, err_u, att = _media_file_try_fields(token, blob, fn, ctype, nm_id, pn)
            if not ok_u:
                logs.append(f"第{i + 1}张 media/file 失败: {err_u}")
                if att:
                    logs.append(_format_media_file_official_attempts(att))
                if compact:
                    fail_keys.append(_media_attempt_primary_err_key(att, err_u))
                else:
                    _publish_log(
                        f"挂图上传失败 seller_nm_id={nm_id} 第{i + 1}/{len(entries)} 张 "
                        f"photo_number={pn} ({kind}) 官方返回:\n"
                        + (_format_media_file_official_attempts(att) if att else err_u)
                    )
                continue
            logs.append(f"第{i + 1}张序号 {pn} 成功")
            ok_count += 1
            pn += 1
        all_ok = ok_count == len(entries)
        if compact:
            parts = [f"{k} ×{v}" for k, v in Counter(fail_keys).most_common(12)]
            _publish_log(
                f"挂图 seller_nm_id={nm_id} 结果 成功 {ok_count}/{len(entries)}"
                + (f"；失败归类: {'；'.join(parts)}" if parts else "")
            )
        else:
            _publish_log(f"挂图结束 seller_nm_id={nm_id} 成功 {ok_count}/{len(entries)} all_ok={all_ok}")
        return all_ok, "\n".join(logs)

    indexed_items = [(i, k, v) for i, (k, v) in enumerate(entries)]
    prepared: list[tuple[int, bytes | None, str, str, str] | None] = [None] * len(entries)
    with ThreadPoolExecutor(max_workers=workers) as ex:
        futs = {
            ex.submit(_prepare_one_image_entry, item): item[0] for item in indexed_items
        }
        for fut in as_completed(futs):
            idx = futs[fut]
            prepared[idx] = fut.result()

    # 同一 X-Nm-Id 并发 POST media/file 时，WB 常误报缺 uploadfile；上传必须逐张串行。
    upload_results: dict[int, tuple[bool, str, list[dict]]] = {}
    for i in range(len(entries)):
        row_p = prepared[i]
        if row_p is None:
            continue
        _i, blob, fn, ctype, load_err = row_p
        if load_err or blob is None:
            continue
        kind_i = entries[i][0] if i < len(entries) else "?"
        try:
            ok_u, err_u, att = _media_file_try_fields(token, blob, fn, ctype, nm_id, i + 1)
        except Exception as e:
            ok_u, err_u, att = False, str(e) or repr(e), []
        upload_results[i] = (ok_u, err_u or "", att)
        if not ok_u and not compact:
            _publish_log(
                f"挂图上传失败 seller_nm_id={nm_id} 第{i + 1}/{len(entries)} 张 "
                f"photo_number={i + 1} ({kind_i}) 官方返回:\n"
                + (_format_media_file_official_attempts(att) if att else err_u)
            )

    log_lines: list[str] = []
    fail_keys: list[str] = []
    for i in range(len(entries)):
        row_p = prepared[i]
        if row_p is None:
            msg = f"第{i + 1}张 预加载异常"
            log_lines.append(msg)
            if compact:
                fail_keys.append("预加载异常")
            else:
                _publish_log(f"挂图预加载异常 seller_nm_id={nm_id} {msg}")
            continue
        _i, blob, _fn, _ctype, load_err = row_p
        if load_err:
            log_lines.append(load_err)
            if compact:
                fail_keys.append(load_err[:200])
            else:
                _publish_log(f"挂图预加载失败 seller_nm_id={nm_id}: {load_err[:500]}")
            continue
        if blob is None:
            msg = f"第{i + 1}张 预加载数据为空"
            log_lines.append(msg)
            if compact:
                fail_keys.append("预加载数据为空")
            else:
                _publish_log(f"挂图预加载 seller_nm_id={nm_id} {msg}")
            continue
        ok_u, err_u, att = upload_results.get(i, (False, "未上传", []))
        if not ok_u:
            log_lines.append(f"第{i + 1}张 media/file 失败: {err_u}")
            if att:
                log_lines.append(_format_media_file_official_attempts(att))
            if compact:
                fail_keys.append(_media_attempt_primary_err_key(att, err_u))
        else:
            log_lines.append(f"第{i + 1}张序号 {i + 1} 成功")

    ok_count = sum(1 for i in range(len(entries)) if upload_results.get(i, (False, "", []))[0])
    all_ok = ok_count == len(entries)
    if compact:
        parts = [f"{k} ×{v}" for k, v in Counter(fail_keys).most_common(12)]
        _publish_log(
            f"挂图 seller_nm_id={nm_id} 结果 成功 {ok_count}/{len(entries)}"
            + (f"；失败归类: {'；'.join(parts)}" if parts else "")
        )
    else:
        _publish_log(f"挂图结束 seller_nm_id={nm_id} 成功 {ok_count}/{len(entries)} all_ok={all_ok}")
        if not all_ok and log_lines:
            fail_only = [x for x in log_lines if "成功" not in x]
            if fail_only:
                _publish_log(
                    "挂图失败摘要 seller_nm_id="
                    f"{nm_id}（共 {len(fail_only)} 条）:\n"
                    + "\n".join(fail_only[:20])
                    + (f"\n… 另有 {len(fail_only) - 20} 条见 media_log" if len(fail_only) > 20 else "")
                )
    return all_ok, "\n".join(log_lines)


def row_has_images_for_publish(row: dict, web_root: str, max_media: int = 15) -> bool:
    """与发布逻辑一致：是否有需上传的图片条目（含主图）。"""
    return bool(_ordered_image_entries(row, web_root)[: max(1, max_media)])


def _finish_publish_collected_row_after_card_submitted(
    token: str,
    row: dict,
    vendor: str,
    web_root: str,
    out: dict[str, Any],
    *,
    nm_resolved: int | None,
    upload_media: bool,
    has_media: bool,
    max_media: int,
    prog_label: str,
    la: int,
    early: int,
    late: int,
    sleep_first: float,
    sleep_retry: float,
    force_nm_lookup: bool = False,
    skip_photo_gate_for_stock: bool = False,
) -> dict[str, Any]:
    """cards/upload（或跳过 upload 的二次挂图）已结束后：查 nm → 挂图 → 价库。"""
    need_lookup = nm_resolved is None and (
        force_nm_lookup or (upload_media and has_media)
    )
    lookup_deadline, lookup_budget_sec = _nmid_lookup_deadline_seconds()
    if need_lookup and lookup_deadline is not None:
        _publish_log(
            f"nmID 列表解析时间上限 {lookup_budget_sec:g}s（超时即失败；"
            f"WB_PUBLISH_NMID_LOOKUP_MAX_SEC=0 表示不限制）"
        )

    if need_lookup:
        _publish_log("尝试 filter.textSearch 按货号关键词搜索列表（再逐条比对 vendorCode）…")
        card_ts, err_ts = try_find_card_via_text_search(token, vendor, deadline=lookup_deadline)
        if card_ts:
            nm_resolved = extract_nm_id_from_list_card(card_ts, vendor)
            if nm_resolved is not None:
                _publish_log(f"textSearch 流程已得到 nmID={nm_resolved}")
                _publish_log_vendor_nm_match_ok(
                    vendor,
                    nm_resolved,
                    source="列表 textSearch 命中后，卡内货号字段与本地卖家编码一致",
                    prog_label=prog_label,
                )
        elif err_ts:
            _publish_log(f"textSearch 请求说明: {err_ts[:240]}")

    need_lookup = nm_resolved is None and (
        force_nm_lookup or (upload_media and has_media)
    )

    if need_lookup:
        _publish_log(
            f"列表匹配货号={vendor!r}：{la} 轮，首轮每页上限 {early}、末轮 {late}（默认各 5 页；"
            f"轮次间等待默认 {sleep_retry:g}s；可调 WB_PUBLISH_LIST_MAX_PAGES、WB_PUBLISH_LIST_MAX_PAGES_LATE、"
            f"WB_PUBLISH_LIST_ATTEMPTS、WB_PUBLISH_LIST_SLEEP_RETRY）。"
        )
        err_list = ""
        for attempt in range(max(1, la)):
            if lookup_deadline is not None and time.monotonic() >= lookup_deadline:
                err_list = "nmID 查找超时"
                _publish_log("列表匹配未开始或中断：已超过 nmID 查找时间上限")
                break
            if attempt == 0 and sleep_first > 0:
                if lookup_deadline is not None:
                    rem = lookup_deadline - time.monotonic()
                    if rem <= 0:
                        err_list = "nmID 查找超时"
                        break
                    sl = min(sleep_first, rem)
                else:
                    sl = sleep_first
                if sl > 0:
                    _publish_log(f"首轮列表查询前等待 {sl:g}s（WB 异步落库）…")
                    time.sleep(sl)
            elif attempt > 0:
                if lookup_deadline is not None:
                    rem = lookup_deadline - time.monotonic()
                    if rem <= 0:
                        err_list = "nmID 查找超时"
                        break
                    sl = min(sleep_retry, rem)
                else:
                    sl = sleep_retry
                if sl > 0:
                    _publish_log(f"列表第 {attempt + 1}/{la} 轮：等待 {sl:g}s 后再扫…")
                    time.sleep(sl)
            deep = attempt >= la - 2
            max_pg = late if deep else early
            card, err_list = find_card_nm_by_vendor(
                token,
                vendor,
                max_pages=max_pg,
                list_verbose=False,
                progress_label=prog_label,
                deadline=lookup_deadline,
            )
            if card:
                nm_resolved = extract_nm_id_from_list_card(card, vendor)
                break

        if nm_resolved is None and (
            force_nm_lookup or (upload_media and has_media)
        ):
            if lookup_deadline is not None and (
                err_list == "nmID 查找超时" or time.monotonic() >= lookup_deadline
            ):
                out["error"] = (
                    f"卡片已提交成功，但在 {lookup_budget_sec:g}s 内未能从商品列表接口解析到卖家 nmID，"
                    "已终止查找。"
                    "可调大 WB_PUBLISH_NMID_LOOKUP_MAX_SEC（或设为 0 不限时）、"
                    "WB_PUBLISH_LIST_ATTEMPTS / WB_PUBLISH_LIST_MAX_PAGES / WB_PUBLISH_LIST_MAX_PAGES_LATE；"
                    "新卡落库延迟时可加大 WB_PUBLISH_LIST_SLEEP_FIRST 后再次点发布。"
                    + (f" 详情: {err_list}" if err_list else "")
                )
            else:
                out["error"] = (
                    "卡片已提交成功，但未能从列表按货号匹配到卖家 nmID"
                    + ("，无法挂图。" if (upload_media and has_media) else "。")
                    + "常见原因：新卡尚未进入 get/cards/list（等待后再次发布）、"
                    "Token 无列表权限（官方称部分密钥需含 Promotion）、"
                    "或列表返回的货号字段与本次 vendorCode 形态不一致。"
                    "请核对包装尺寸等业务字段后重试，或调整上述环境变量延长轮询。"
                    + (f" 详情: {err_list}" if err_list else "")
                )
            return out

    if not upload_media:
        out["new_nm_id"] = nm_resolved
        out["media_ok"] = True
        if not _apply_prices_and_stock_if_seller_photos_gt2(
            out,
            token,
            row,
            vendor,
            local_media_upload_all_ok=False,
            skip_photo_gate_for_stock=skip_photo_gate_for_stock,
        ):
            return out
        out["ok"] = True
        out["error"] = ""
        return out

    if not has_media:
        out["new_nm_id"] = nm_resolved
        out["media_ok"] = True
        if not _apply_prices_and_stock_if_seller_photos_gt2(
            out,
            token,
            row,
            vendor,
            local_media_upload_all_ok=False,
            skip_photo_gate_for_stock=skip_photo_gate_for_stock,
        ):
            return out
        out["ok"] = True
        out["error"] = ""
        return out

    if nm_resolved is None:
        out["error"] = "无法解析卖家 nmID，无法完成挂图（发布视为失败）"
        out["ok"] = False
        out["media_ok"] = False
        return out

    ok_media, mlog = upload_ordered_images_to_nm(
        token, nm_resolved, row, web_root, max_files=max_media
    )
    out["new_nm_id"] = nm_resolved
    out["media_ok"] = ok_media
    out["media_log"] = mlog
    if not ok_media:
        if _try_continue_publish_after_partial_media_upload(
            token, int(nm_resolved), out, row, vendor
        ):
            return out
        out["ok"] = False
        out["error"] = (
            "卡片已建立，但图片未全部成功上传，且卖家列表解析未到>2张；详见 media_log。"
            "若须张张成功才通过，请设环境变量 WB_PUBLISH_MEDIA_STRICT_ALL_OK=1。"
        )
        return out
    if not _apply_prices_and_stock_if_seller_photos_gt2(
        out,
        token,
        row,
        vendor,
        local_media_upload_all_ok=True,
        skip_photo_gate_for_stock=skip_photo_gate_for_stock,
    ):
        return out
    out["ok"] = True
    out["error"] = ""
    return out


def publish_collected_row_followup_after_upload_phase(
    token: str,
    row: dict,
    web_root: str,
    upload_phase_result: dict[str, Any],
    *,
    upload_media: bool = True,
    max_media: int = 15,
    list_attempts: int = 4,
    list_sleep_first: float = 0.0,
    list_sleep_retry: float = 0.5,
    list_max_pages_early: int = 5,
    list_max_pages_late: int = 5,
) -> dict[str, Any]:
    """
    与 publish_collected_row_to_wb(..., stop_before_list_lookup=True) 配对：
    在整批 cards/upload 结束后再调用，完成查 nm / 挂图 / 价库。
    """
    if upload_phase_result.get("publish_phase") != "upload_only":
        return {
            "ok": False,
            "error": "缺少有效的 upload_only 阶段结果",
            "vendor_code": str(upload_phase_result.get("vendor_code") or ""),
            "new_nm_id": None,
            "media_ok": None,
            "media_log": "",
            "wb_http_status": upload_phase_result.get("wb_http_status"),
            "wb_body": upload_phase_result.get("wb_body"),
            "prices_discount_ok": None,
            "prices_discount_log": "",
            "pending_stock_ok": None,
            "pending_stock_log": "",
        }
    vendor = str(upload_phase_result.get("vendor_code") or "")
    nm_resolved = upload_phase_result.get("defer_nm_resolved")
    if nm_resolved is not None:
        try:
            nm_resolved = int(nm_resolved)
        except (TypeError, ValueError):
            nm_resolved = None
    has_media = bool(upload_phase_result.get("defer_has_media"))
    upload_media_flag = bool(upload_phase_result.get("defer_upload_media"))
    prog_label = str(upload_phase_result.get("defer_prog_label") or "publish")
    la = _env_int("WB_PUBLISH_LIST_ATTEMPTS", list_attempts)
    early = _env_int("WB_PUBLISH_LIST_MAX_PAGES", list_max_pages_early)
    late = _env_int("WB_PUBLISH_LIST_MAX_PAGES_LATE", list_max_pages_late)
    try:
        sleep_retry = float(
            os.environ.get("WB_PUBLISH_LIST_SLEEP_RETRY", "").strip() or str(list_sleep_retry)
        )
    except ValueError:
        sleep_retry = list_sleep_retry
    if list_sleep_first > 0:
        try:
            sleep_first = float(
                os.environ.get("WB_PUBLISH_LIST_SLEEP_FIRST", "").strip() or str(list_sleep_first)
            )
        except ValueError:
            sleep_first = list_sleep_first
    else:
        sleep_first = 0.0

    out: dict[str, Any] = {
        "ok": False,
        "error": "",
        "vendor_code": vendor,
        "new_nm_id": None,
        "media_ok": None,
        "media_log": "",
        "wb_http_status": upload_phase_result.get("wb_http_status"),
        "wb_body": upload_phase_result.get("wb_body"),
        "prices_discount_ok": None,
        "prices_discount_log": "",
        "pending_stock_ok": None,
        "pending_stock_log": "",
    }
    if upload_phase_result.get("wb_cards_upload_wrote_sizes_prices"):
        out["wb_cards_upload_wrote_sizes_prices"] = True
    return _finish_publish_collected_row_after_card_submitted(
        token,
        row,
        vendor,
        web_root,
        out,
        nm_resolved=nm_resolved,
        upload_media=upload_media_flag,
        has_media=has_media,
        max_media=max_media,
        prog_label=prog_label,
        la=la,
        early=early,
        late=late,
        sleep_first=sleep_first,
        sleep_retry=sleep_retry,
        force_nm_lookup=bool(upload_phase_result.get("defer_force_nm_lookup")),
        skip_photo_gate_for_stock=bool(
            upload_phase_result.get("defer_skip_photo_gate_for_stock")
        ),
    )


def publish_collected_row_to_wb(
    token: str,
    row: dict,
    web_root: str,
    *,
    upload_media: bool = True,
    max_media: int = 15,
    list_attempts: int = 4,
    list_sleep_first: float = 0.0,
    list_sleep_retry: float = 0.5,
    list_max_pages_early: int = 5,
    list_max_pages_late: int = 5,
    stop_before_list_lookup: bool = False,
    vendor_code_override: str | None = None,
    no_card_media: bool = False,
) -> dict:
    """
    返回 dict:
      ok: bool
      error: str
      vendor_code: str
      new_nm_id: int | None  （卖家侧新生成的 nmID）
      media_ok: bool | None
      media_log: str
      wb_http_status: int | None
      wb_body: Any
      prices_discount_ok: bool | None
      prices_discount_log: str
      pending_stock_ok: bool | None
      pending_stock_log: str
    """
    out: dict[str, Any] = {
        "ok": False,
        "error": "",
        "vendor_code": "",
        "new_nm_id": None,
        "media_ok": None,
        "media_log": "",
        "wb_http_status": None,
        "wb_body": None,
        "prices_discount_ok": None,
        "prices_discount_log": "",
        "pending_stock_ok": None,
        "pending_stock_log": "",
    }
    if vendor_code_override is not None:
        vendor = str(vendor_code_override).strip()
        if not vendor:
            out["error"] = "卖家编码（vendor_code_override）无效"
            return out
        vendor = vendor[:255]
        out["vendor_code"] = vendor
    else:
        try:
            vendor = resolve_vendor_code_for_publish(row)
            out["vendor_code"] = vendor
        except Exception as e:
            out["error"] = str(e)
            return out

    if no_card_media:
        upload_media = False

    ordered = _ordered_image_entries(row, web_root)
    has_media = bool(ordered[: max(1, max_media)])

    try:
        if no_card_media:
            payload = build_cards_payload(row, vendor, omit_media_files=True)
        else:
            payload = build_cards_payload(row, vendor, omit_media_files=bool(upload_media))
    except ValueError as e:
        out["error"] = str(e)
        return out

    if not no_card_media and not upload_media:
        cand = collect_row_image_urls(row, limit=30)
        if cand and any("wbbasket" in u.lower() or "wbcontent" in u.lower() for u in cand):
            out["error"] = (
                "图片含 basket/wbcontent 外链：请选择 upload_media=true（先无图 upload 再挂图），"
                "勿在 mediaFiles 中直接提交外链"
            )
            return out

    la = _env_int("WB_PUBLISH_LIST_ATTEMPTS", list_attempts)
    early = _env_int("WB_PUBLISH_LIST_MAX_PAGES", list_max_pages_early)
    late = _env_int("WB_PUBLISH_LIST_MAX_PAGES_LATE", list_max_pages_late)
    try:
        sleep_retry = float(os.environ.get("WB_PUBLISH_LIST_SLEEP_RETRY", "").strip() or str(list_sleep_retry))
    except ValueError:
        sleep_retry = list_sleep_retry
    if list_sleep_first > 0:
        try:
            sleep_first = float(os.environ.get("WB_PUBLISH_LIST_SLEEP_FIRST", "").strip() or str(list_sleep_first))
        except ValueError:
            sleep_first = list_sleep_first
    else:
        sleep_first = 0.0

    try:
        src_nm = int(row.get("nm_id") or 0)
    except (TypeError, ValueError):
        src_nm = 0
    prog_label = f"采集nm_id={src_nm}" if src_nm else "publish"

    ps_raw = row.get("publish_seller_nm_id")
    try:
        ps_saved = int(ps_raw) if ps_raw is not None and str(ps_raw).strip() != "" else None
    except (TypeError, ValueError):
        ps_saved = None

    nm_resolved: int | None = None
    duplicate_vendor_only_media = False
    body: Any = None
    upload_response_raw: str | None = None

    media_retry_skip_upload = (
        ps_saved is not None and ps_saved > 0 and upload_media and has_media
    )
    if media_retry_skip_upload:
        nm_resolved = ps_saved
        _publish_log(
            f"{prog_label}: 记录已有 publish_seller_nm_id={ps_saved}，跳过 cards/upload，"
            "直接挂图（二次挂图，避免已发布货号重复提交建卡）。"
        )
        out["wb_http_status"] = None
        out["wb_body"] = None
    else:
        _publish_log(
            f"调用 WB content/v2/cards/upload vendor={vendor!r} subject_id={row.get('subject_id')} …"
        )
        up = content_cards_upload(token, payload)
        out["wb_http_status"] = up.get("http_status")
        out["wb_body"] = up.get("data")
        _publish_log_wb_response("cards/upload", up)

        if not up.get("success"):
            if upload_media and has_media and _is_vendor_code_used_in_other_cards(up):
                duplicate_vendor_only_media = True
                _publish_log(
                    "WB：货号已在其他卡片使用（vendor code is used in other cards），"
                    "不应重复 upload；将跳过建卡，仅按货号查找 nmID 并挂图。"
                )
            else:
                _publish_log_submitted_cards_payload(
                    payload, up.get("http_status"), "HTTP 或网络层拒绝"
                )
                if _is_vendor_code_used_in_other_cards(up):
                    out["error"] = _friendly_vendor_code_used_in_other_cards(vendor)
                else:
                    out["error"] = up.get("error") or "cards/upload 请求失败"
                return out

        body = up.get("data")
        ur = up.get("raw")
        upload_response_raw = ur if isinstance(ur, str) else None

        if up.get("success") and upload_media and has_media:
            bad_vc, msg_vc = _cards_upload_body_has_error(body)
            if bad_vc and _is_vendor_code_used_in_other_cards(
                {"data": body, "error": msg_vc or "", "raw": ""}
            ):
                duplicate_vendor_only_media = True
                _publish_log(
                    "WB 同步响应提示货号已在其他商品卡使用，将忽略本次建卡结果，"
                    "仅按货号查找 nmID 并挂图。"
                )

        if duplicate_vendor_only_media:
            _publish_log_official_async_create_note()
            _publish_scan_error_list_for_vendor(token, vendor)
            _publish_log("upload 因货号占用未成功建卡，将依赖列表解析 nmID…")
        else:
            bad, msg = _cards_upload_body_has_error(body)
            if bad:
                _publish_log_submitted_cards_payload(
                    payload, up.get("http_status"), "WB 响应 JSON error=true"
                )
                out["error"] = msg or "cards/upload 返回错误"
                _publish_log(f"cards/upload 业务层 error=true: {msg[:800]}")
                return out

            notices, notices_blocking = _cards_upload_business_notices(body)
            if notices:
                _publish_log(
                    "cards/upload 业务通知（卖家后台弹窗类说明常在此；请逐条对照）:\n  "
                    + "\n  ".join(notices[:50])
                )
            if notices_blocking:
                joined = " | ".join(notices)[:2000]
                _publish_log_submitted_cards_payload(
                    payload, up.get("http_status"), "WB 业务校验 additionalErrors/errorText"
                )
                out["error"] = f"cards/upload 返回业务校验信息: {joined}"
                _publish_log(
                    f"cards/upload 因存在 errorText/additionalErrors 视为发布失败: {joined[:800]}"
                )
                return out
            if isinstance(body, dict) and not notices:
                if body.get("error") is False and not (body.get("data") or {}):
                    _publish_log(
                        "cards/upload 同步 JSON 无 errorText/additionalErrors；"
                        "若卖家后台仍有红字，多为异步校验或需查 content/v2/cards/error/list。"
                    )
                    _publish_log_official_async_create_note()
                    _publish_scan_error_list_for_vendor(token, vendor)

            out["wb_cards_upload_wrote_sizes_prices"] = True
            nm_resolved = extract_seller_nm_from_upload_response(body, upload_response_raw)
            if nm_resolved is not None:
                _publish_log(f"从 upload 响应解析到卖家 nmID={nm_resolved}，跳过列表查询")
                _publish_log_vendor_nm_match_ok(
                    vendor,
                    nm_resolved,
                    source="cards/upload 回包解析出 nmID（与本次提交的 vendor 为同一条发布）",
                    prog_label=prog_label,
                )
            else:
                _publish_log(
                    f"upload 响应中未解析到 nmID，将尝试 textSearch + 列表按货号扫描（默认每轮最多 5 页、共 {la} 轮含失败后重试、轮次间默认 0.5s；可调 WB_PUBLISH_LIST_*）"
                )

    if stop_before_list_lookup:
        out["ok"] = True
        out["error"] = ""
        out["publish_phase"] = "upload_only"
        out["defer_nm_resolved"] = nm_resolved
        out["defer_has_media"] = has_media
        out["defer_upload_media"] = upload_media
        out["defer_prog_label"] = prog_label
        out["defer_force_nm_lookup"] = bool(no_card_media)
        out["defer_skip_photo_gate_for_stock"] = bool(no_card_media)
        return out

    return _finish_publish_collected_row_after_card_submitted(
        token,
        row,
        vendor,
        web_root,
        out,
        nm_resolved=nm_resolved,
        upload_media=upload_media,
        has_media=has_media,
        max_media=max_media,
        prog_label=prog_label,
        la=la,
        early=early,
        late=late,
        sleep_first=sleep_first,
        sleep_retry=sleep_retry,
        force_nm_lookup=bool(no_card_media),
        skip_photo_gate_for_stock=bool(no_card_media),
    )


def _resolve_nm_after_upload(
    token: str,
    vendor: str,
    *,
    upload_media: bool,
    row_has_media: bool,
    upload_body: Any,
    upload_raw: str | None,
    use_body_nm: bool,
    prog_label: str,
    list_attempts: int,
    list_sleep_first: float,
    list_sleep_retry: float,
    list_max_pages_early: int,
    list_max_pages_late: int,
    vendor_nm_map: dict[str, int] | None = None,
) -> tuple[int | None, str]:
    """
    upload 成功后解析卖家 nmID。
    vendor_nm_map：合并发布时由 upload 响应预先解析的货号→nm（优先）。
    use_body_nm=True：再尝试从响应 JSON 取单个 nm（单 variant）。
    仍无则按列表 textSearch / 翻页扫描（需 upload_media 且该行有图时才会强制查列表）。
    """
    _cp = _publish_compact_log()
    nm_resolved: int | None = None
    if vendor_nm_map:
        vk = normalize_vendor_code(vendor)
        hit = vendor_nm_map.get(vk)
        if hit is not None:
            nm_resolved = int(hit)
            if not _cp:
                _publish_log(f"{prog_label}: 从 upload 响应映射得到卖家 nmID={nm_resolved}（货号 {vk!r}）")
                _publish_log_vendor_nm_match_ok(
                    vendor,
                    nm_resolved,
                    source="合并发布：upload 回包货号→nm 映射与当前行货号一致",
                    prog_label=prog_label,
                )
    la = _env_int("WB_PUBLISH_LIST_ATTEMPTS", list_attempts)
    early = _env_int("WB_PUBLISH_LIST_MAX_PAGES", list_max_pages_early)
    late = _env_int("WB_PUBLISH_LIST_MAX_PAGES_LATE", list_max_pages_late)
    try:
        sleep_retry = float(os.environ.get("WB_PUBLISH_LIST_SLEEP_RETRY", "").strip() or str(list_sleep_retry))
    except ValueError:
        sleep_retry = list_sleep_retry
    if list_sleep_first > 0:
        try:
            sleep_first = float(os.environ.get("WB_PUBLISH_LIST_SLEEP_FIRST", "").strip() or str(list_sleep_first))
        except ValueError:
            sleep_first = list_sleep_first
    else:
        sleep_first = 0.0

    if use_body_nm and upload_body is not None:
        nm_resolved = extract_seller_nm_from_upload_response(upload_body, upload_raw)
        if nm_resolved is not None and not _cp:
            _publish_log(f"{prog_label}: 从 upload 响应解析到卖家 nmID={nm_resolved}")
            _publish_log_vendor_nm_match_ok(
                vendor,
                nm_resolved,
                source="合并发布：cards/upload 回包解析 nmID",
                prog_label=prog_label,
            )

    need_lookup = upload_media and row_has_media and nm_resolved is None
    lookup_deadline, lookup_budget_sec = _nmid_lookup_deadline_seconds()
    if need_lookup and lookup_deadline is not None and not _cp:
        _publish_log(
            f"{prog_label}: nmID 列表解析时间上限 {lookup_budget_sec:g}s（WB_PUBLISH_NMID_LOOKUP_MAX_SEC=0 不限制）"
        )

    err_list = ""
    need_lookup_ts = upload_media and row_has_media and nm_resolved is None
    t_lookup_start = time.monotonic() if need_lookup_ts else None
    if need_lookup_ts:
        if not _cp:
            _publish_log(f"{prog_label}: 尝试 textSearch 货号={vendor!r} …")
        card_ts, err_ts = try_find_card_via_text_search(token, vendor, deadline=lookup_deadline)
        if card_ts:
            nm_resolved = extract_nm_id_from_list_card(card_ts, vendor)
            if nm_resolved is not None and not _cp:
                _publish_log(f"{prog_label}: textSearch 得到 nmID={nm_resolved}")
                _publish_log_vendor_nm_match_ok(
                    vendor,
                    nm_resolved,
                    source="合并发布：textSearch 命中且卡内货号与本地一致",
                    prog_label=prog_label,
                )
        elif err_ts:
            err_list = err_ts[:500]
            _publish_log(f"{prog_label}: textSearch 说明: {err_ts[:240]}")

    t_after_textsearch = time.monotonic() if t_lookup_start is not None else None

    need_lookup = upload_media and row_has_media and nm_resolved is None
    if need_lookup and not _cp:
        _publish_log(
            f"{prog_label}: 列表扫描货号={vendor!r}，{la} 轮，页上限 {early}/{late}，轮次间隔 {sleep_retry:g}s"
        )
        for attempt in range(max(1, la)):
            if lookup_deadline is not None and time.monotonic() >= lookup_deadline:
                err_list = "nmID 查找超时"
                break
            if attempt == 0 and sleep_first > 0:
                if lookup_deadline is not None:
                    rem = lookup_deadline - time.monotonic()
                    if rem <= 0:
                        err_list = "nmID 查找超时"
                        break
                    sl = min(sleep_first, rem)
                else:
                    sl = sleep_first
                if sl > 0:
                    time.sleep(sl)
            elif attempt > 0:
                if lookup_deadline is not None:
                    rem = lookup_deadline - time.monotonic()
                    if rem <= 0:
                        err_list = "nmID 查找超时"
                        break
                    sl = min(sleep_retry, rem)
                else:
                    sl = sleep_retry
                if sl > 0:
                    time.sleep(sl)
            deep = attempt >= la - 2
            max_pg = late if deep else early
            card, err_list = find_card_nm_by_vendor(
                token,
                vendor,
                max_pages=max_pg,
                list_verbose=False,
                progress_label=prog_label,
                deadline=lookup_deadline,
            )
            if card:
                nm_resolved = extract_nm_id_from_list_card(card, vendor)
                break

    if t_lookup_start is not None and not _cp:
        t_end = time.monotonic()
        total = t_end - t_lookup_start
        ts_sec = (t_after_textsearch - t_lookup_start) if t_after_textsearch is not None else 0.0
        list_sec = (t_end - t_after_textsearch) if need_lookup and t_after_textsearch is not None else 0.0
        _publish_log(
            f"{prog_label}: nmID 查找耗时 合计 {total:.2f}s（textSearch {ts_sec:.2f}s，列表扫描 {list_sec:.2f}s）"
        )

    if upload_media and row_has_media and nm_resolved is None:
        tail = err_list or "列表未匹配到该货号"
        if _cp:
            _publish_log(f"{prog_label}: 无卖家 nmID — {(tail or '')[:500]}")
        return None, tail
    if _cp and nm_resolved is not None:
        _publish_log(f"{prog_label}: 卖家 nmID={nm_resolved}")
    return nm_resolved, ""


def _publish_merged_fallback_sequential(
    token: str,
    rows: list[dict],
    vendors: list[str],
    web_root: str,
    *,
    upload_media: bool,
    max_media: int,
    list_attempts: int,
    list_sleep_first: float,
    list_sleep_retry: float,
    list_max_pages_early: int,
    list_max_pages_late: int,
    merge_http_status: Any = None,
    merge_wb_body: Any = None,
) -> dict[str, Any]:
    """
    合并 cards/upload 因「vendor code is used in other cards」被拒时，
    对各行依次走单卡 publish_collected_row_to_wb（内部可对已占用货号仅解析 nm + 挂图）。
    """
    _publish_log(
        "合并 upload 因货号与其他商品卡冲突被拒，改为逐条单卡发布（不中断；每行独立成败）。"
    )
    out: dict[str, Any] = {
        "ok": False,
        "error": "",
        "wb_http_status": merge_http_status,
        "wb_body": merge_wb_body,
        "wb_details": [],
        "fallback_sequential_after_vendor_conflict": True,
    }
    details: list[dict[str, Any]] = []
    for idx, row in enumerate(rows):
        vendor = vendors[idx] if idx < len(vendors) else ""
        try:
            src_nm = int(row.get("nm_id") or 0)
        except (TypeError, ValueError):
            src_nm = 0
        _publish_log(f"合并降级[{idx + 1}/{len(rows)}] 单卡发布 采集nm_id={src_nm} vendor={vendor!r}")
        pr = publish_collected_row_to_wb(
            token,
            row,
            web_root,
            upload_media=upload_media,
            max_media=max_media,
            list_attempts=list_attempts,
            list_sleep_first=list_sleep_first,
            list_sleep_retry=list_sleep_retry,
            list_max_pages_early=list_max_pages_early,
            list_max_pages_late=list_max_pages_late,
        )
        row_ok = bool(pr.get("ok"))
        one: dict[str, Any] = {
            "nm_id": src_nm,
            "vendor_code": pr.get("vendor_code") or vendor,
            "seller_nm_id": pr.get("new_nm_id"),
            "media_ok": pr.get("media_ok"),
            "media_log": (pr.get("media_log") or "")[:2000],
            "prices_discount_ok": pr.get("prices_discount_ok"),
            "prices_discount_log": (pr.get("prices_discount_log") or "")[:500],
            "pending_stock_ok": pr.get("pending_stock_ok"),
            "pending_stock_log": (pr.get("pending_stock_log") or "")[:500],
            "row_ok": row_ok,
            "row_error": "" if row_ok else (pr.get("error") or "单卡发布失败")[:800],
            "fallback_single_publish": True,
        }
        details.append(one)

    ok_rows = sum(1 for d in details if d.get("row_ok") is True)
    fail_rows = len(details) - ok_rows
    out["wb_details"] = details
    out["merge_row_success_count"] = ok_rows
    out["merge_row_fail_count"] = fail_rows
    if ok_rows == 0:
        out["error"] = (
            "合并因货号冲突改为逐条发布后仍全部失败；请查看各行 row_error，"
            "或先在卖家后台处理占用货号的旧卡。"
        )
    else:
        out["ok"] = True
        out["error"] = ""
        if fail_rows > 0:
            out["partial"] = True
            out["partial_summary"] = (
                f"合并被拒后逐条发布：{ok_rows} 条成功，{fail_rows} 条失败（见 row_error）"
            )
    _apply_merge_finish_stock_retry_failed_rows(token, rows, details, out)
    return out


def _merged_collected_try_cards_upload(
    token: str,
    rows: list[dict],
    web_root: str,
    *,
    upload_media: bool,
    max_media: int,
    list_attempts: int,
    list_sleep_first: float,
    list_sleep_retry: float,
    list_max_pages_early: int,
    list_max_pages_late: int,
) -> dict[str, Any]:
    """
    合并发布仅 cards/upload 段。返回 kind:
      invalid — merged 形态错误 dict
      fallback — 货号冲突须逐条
      uploaded — body/raw/vendor_nm_map/vendors
    """
    merged: dict[str, Any] = {
        "ok": False,
        "error": "",
        "wb_http_status": None,
        "wb_body": None,
        "wb_details": [],
    }
    if not isinstance(rows, list) or len(rows) < 2:
        merged["error"] = "合并发布至少需要 2 条记录"
        return {"kind": "invalid", "merged": merged}
    try:
        vendors = [resolve_vendor_code_for_publish(r) for r in rows]
    except Exception as e:
        merged["error"] = str(e)
        return {"kind": "invalid", "merged": merged}
    if len(set(vendors)) != len(vendors):
        merged["error"] = "合并发布要求各行的卖家货号 vendorCode 互不相同"
        return {"kind": "invalid", "merged": merged}

    if not upload_media:
        for r in rows:
            cand = collect_row_image_urls(r, limit=30)
            if cand and any("wbbasket" in u.lower() or "wbcontent" in u.lower() for u in cand):
                merged["error"] = (
                    "图片含 basket/wbcontent 外链：须 upload_media=true（先无图 upload 再挂图），"
                    "勿在 mediaFiles 中直接提交外链"
                )
                return {"kind": "invalid", "merged": merged}

    try:
        payload = build_merged_cards_payload(rows, omit_media_files=bool(upload_media))
    except ValueError as e:
        merged["error"] = str(e)
        return {"kind": "invalid", "merged": merged}

    _publish_log(
        f"合并发布 POST content/v2/cards/upload，共 {len(rows)} 个 variants，subject_id={rows[0].get('subject_id')}"
    )
    up = content_cards_upload(token, payload)
    merged["wb_http_status"] = up.get("http_status")
    merged["wb_body"] = up.get("data")
    _publish_log_wb_response("cards/upload(合并)", up)

    if not up.get("success"):
        _publish_log_submitted_cards_payload(payload, up.get("http_status"), "合并发布 HTTP 失败")
        if _is_vendor_code_used_in_other_cards(up):
            return {
                "kind": "fallback",
                "vendors": vendors,
                "merge_http_status": up.get("http_status"),
                "merge_wb_body": up.get("data"),
            }
        merged["error"] = up.get("error") or "cards/upload 请求失败"
        return {"kind": "invalid", "merged": merged}

    body = up.get("data")
    bad, msg = _cards_upload_body_has_error(body)
    if bad:
        _publish_log_submitted_cards_payload(payload, up.get("http_status"), "合并发布 WB error=true")
        if _is_vendor_code_used_in_other_cards({"data": body, "error": msg or "", "raw": ""}):
            return {
                "kind": "fallback",
                "vendors": vendors,
                "merge_http_status": up.get("http_status"),
                "merge_wb_body": body,
            }
        merged["error"] = msg or "cards/upload 返回错误"
        return {"kind": "invalid", "merged": merged}
    notices, notices_blocking = _cards_upload_business_notices(body)
    if notices:
        _publish_log("合并发布 业务通知:\n  " + "\n  ".join(notices[:50]))
    if notices_blocking:
        joined = " | ".join(notices)[:2000]
        merged["error"] = f"cards/upload 返回业务校验信息: {joined}"
        return {"kind": "invalid", "merged": merged}

    vendor_nm_map = build_vendor_nm_map_from_upload_response(body)
    if vendor_nm_map:
        _publish_log(
            f"合并发布：upload 响应中解析到货号→卖家 nm 共 {len(vendor_nm_map)} 条（优先用于挂图/改价/库存）"
        )
    else:
        _publish_log(
            "合并发布：upload 响应中未解析到货号→nm 映射，将依赖 textSearch/列表扫描（若响应异步为空属常见）"
        )

    ur = up.get("raw")
    upload_raw = ur if isinstance(ur, str) else None
    return {
        "kind": "uploaded",
        "vendors": vendors,
        "body": body,
        "upload_raw": upload_raw,
        "vendor_nm_map": vendor_nm_map,
        "wb_http_status": merged["wb_http_status"],
        "wb_body": merged["wb_body"],
    }


def _merged_followup_run_parallel_media_uploads(
    token: str,
    web_root: str,
    max_media: int,
    media_tasks: list[tuple[int, dict, str, int, dict[str, Any], dict[str, Any]]],
) -> list[tuple[int, bool, str, dict, str, int, dict[str, Any], dict[str, Any]]]:
    """
    对多个变体并行执行 upload_ordered_images_to_nm（不同 nm；每个 nm 内部仍串行 POST）。
    返回顺序与 media_tasks 一致，供后续按序写价库。
    """
    n = len(media_tasks)
    if n == 0:
        return []
    workers = _publish_nm_media_parallel_workers()
    eff = min(workers, n) if n > 0 else 0
    _publish_log(
        f"合并跟进：{n} 个变体挂图，配置跨 nm 并行度={workers}，本批有效={eff} "
        f"（WB_PUBLISH_NM_MEDIA_PARALLEL；同 nm 仍串行 POST；价库仍按变体顺序）"
    )
    if workers <= 1 or n == 1:
        out: list[tuple[int, bool, str, dict, str, int, dict[str, Any], dict[str, Any]]] = []
        for t in media_tasks:
            idx, row, vendor, nm_r, sub_out, one = t
            ok_m, mlog = upload_ordered_images_to_nm(
                token, int(nm_r), row, web_root, max_files=max_media
            )
            out.append((idx, ok_m, mlog, row, vendor, nm_r, sub_out, one))
        return out

    def _job(
        t: tuple[int, dict, str, int, dict[str, Any], dict[str, Any]],
    ) -> tuple[int, bool, str, dict, str, int, dict[str, Any], dict[str, Any]]:
        idx, row, vendor, nm_r, sub_out, one = t
        ok_m, mlog = upload_ordered_images_to_nm(
            token, int(nm_r), row, web_root, max_files=max_media
        )
        return (idx, ok_m, mlog, row, vendor, nm_r, sub_out, one)

    with ThreadPoolExecutor(max_workers=min(workers, n)) as ex:
        return list(ex.map(_job, media_tasks))


def _merged_apply_media_upload_results_to_details(
    token: str,
    media_results: list[
        tuple[int, bool, str, dict, str, int, dict[str, Any], dict[str, Any]]
    ],
    details: list[dict[str, Any] | None],
) -> None:
    """将并行挂图结果写回 details：价库/库存与首轮逻辑一致。"""
    for idx, ok_media, mlog, row, vendor, nm_r, sub_out, one in media_results:
        one["media_ok"] = ok_media
        one["media_log"] = mlog
        sub_out["new_nm_id"] = nm_r
        sub_out["media_ok"] = ok_media
        sub_out["media_log"] = mlog
        if not ok_media:
            if _try_continue_publish_after_partial_media_upload(
                token, int(nm_r), sub_out, row, vendor
            ):
                one["seller_list_photo_count"] = sub_out.get("seller_list_photo_count")
                one["prices_discount_ok"] = sub_out.get("prices_discount_ok")
                one["prices_discount_log"] = (sub_out.get("prices_discount_log") or "")[:500]
                one["pending_stock_ok"] = sub_out.get("pending_stock_ok")
                one["pending_stock_log"] = (sub_out.get("pending_stock_log") or "")[:500]
                one["row_ok"] = True
                one["row_error"] = ""
                details[idx] = one
                continue
            one["row_error"] = "挂图未全部成功，详见 media_log"
            details[idx] = one
            continue
        if not _apply_prices_and_stock_if_seller_photos_gt2(
            sub_out, token, row, vendor, local_media_upload_all_ok=True
        ):
            one["row_error"] = sub_out.get("error") or "价格/库存未写入（或改价失败）"
            one["prices_discount_ok"] = sub_out.get("prices_discount_ok")
            one["prices_discount_log"] = (sub_out.get("prices_discount_log") or "")[:500]
            one["pending_stock_ok"] = sub_out.get("pending_stock_ok")
            one["pending_stock_log"] = (sub_out.get("pending_stock_log") or "")[:500]
            details[idx] = one
            continue
        one["prices_discount_ok"] = sub_out.get("prices_discount_ok")
        one["prices_discount_log"] = (sub_out.get("prices_discount_log") or "")[:500]
        one["pending_stock_ok"] = sub_out.get("pending_stock_ok")
        one["pending_stock_log"] = (sub_out.get("pending_stock_log") or "")[:500]
        one["row_ok"] = True
        details[idx] = one


def _merged_followup_nm_lookahead_retry(
    token: str,
    rows: list[dict],
    vendors: list[str],
    web_root: str,
    body: Any,
    upload_raw: str | None,
    vendor_nm_map: dict[str, int] | None,
    details: list[dict[str, Any] | None],
    *,
    upload_media: bool,
    max_media: int,
    list_max_pages_early: int,
    list_max_pages_late: int,
) -> None:
    """
    合并发布首轮结束后：对「有图、仍无 seller_nm_id、row_ok=false」的行再等一段时间，
    按卖家编码重跑 _resolve_nm_after_upload，成功则与同首轮一样并行挂图并写价库/库存。

    WB_PUBLISH_MERGE_NM_LOOKAHEAD_RETRY=0 关闭。
    WB_PUBLISH_MERGE_NM_LOOKAHEAD_RETRY_SEC 首轮补查前等待秒数（默认 8，上限 180）。
    WB_PUBLISH_MERGE_NM_RETRY_LIST_ATTEMPTS 补查列表轮次（默认 3）。
    WB_PUBLISH_MERGE_NM_RETRY_MAX_PAGES / _LATE 补查每轮翻页上限（默认 max(首轮页上限,8)）。
    WB_PUBLISH_MERGE_NM_RETRY_LIST_SLEEP_FIRST / _RETRY 补查阶段轮次间隔（默认 2s / 0.8s）。
    """
    flag = (os.environ.get("WB_PUBLISH_MERGE_NM_LOOKAHEAD_RETRY") or "1").strip().lower()
    if flag in ("0", "false", "no", "off"):
        return
    if not upload_media:
        return

    n = len(rows)
    retry_idx: list[int] = []
    for idx in range(n):
        one = details[idx]
        if one is None or not isinstance(one, dict):
            continue
        if one.get("row_ok"):
            continue
        if one.get("seller_nm_id") is not None:
            continue
        row = rows[idx]
        if not row_has_images_for_publish(row, web_root, max_media=max_media):
            continue
        retry_idx.append(idx)

    if not retry_idx:
        return

    try:
        wait_sec = float((os.environ.get("WB_PUBLISH_MERGE_NM_LOOKAHEAD_RETRY_SEC") or "8").strip())
    except ValueError:
        wait_sec = 8.0
    wait_sec = max(0.0, min(wait_sec, 180.0))
    if wait_sec > 0:
        _publish_log(
            f"合并收尾：等待 {wait_sec:g}s 后对 {len(retry_idx)} 行补查卖家 nmID"
            f"（WB_PUBLISH_MERGE_NM_LOOKAHEAD_RETRY_SEC）…"
        )
        time.sleep(wait_sec)

    ra = max(1, min(10, _env_int("WB_PUBLISH_MERGE_NM_RETRY_LIST_ATTEMPTS", 3)))
    rp_def = max(int(list_max_pages_early), int(list_max_pages_late), 8)
    rp_early = max(1, min(40, _env_int("WB_PUBLISH_MERGE_NM_RETRY_MAX_PAGES", rp_def)))
    rp_late = max(1, min(40, _env_int("WB_PUBLISH_MERGE_NM_RETRY_MAX_PAGES_LATE", rp_early)))
    try:
        rsf = float((os.environ.get("WB_PUBLISH_MERGE_NM_RETRY_LIST_SLEEP_FIRST") or "2").strip())
    except ValueError:
        rsf = 2.0
    rsf = max(0.0, min(rsf, 60.0))
    try:
        rsr = float(
            (
                os.environ.get("WB_PUBLISH_MERGE_NM_RETRY_LIST_SLEEP_RETRY")
                or os.environ.get("WB_PUBLISH_LIST_SLEEP_RETRY")
                or "0.8"
            ).strip()
        )
    except ValueError:
        rsr = 0.8
    rsr = max(0.0, min(rsr, 30.0))

    _publish_log(
        f"合并收尾：补查 nmID 共 {len(retry_idx)} 行（轮次={ra} 页上限={rp_early}/{rp_late}；"
        f"可调 WB_PUBLISH_MERGE_NM_RETRY_*）"
    )

    retry_media_tasks: list[tuple[int, dict, str, int, dict[str, Any], dict[str, Any]]] = []
    for j, idx in enumerate(retry_idx):
        row = rows[idx]
        vendor = vendors[idx]
        try:
            src_nm = int(row.get("nm_id") or 0)
        except (TypeError, ValueError):
            src_nm = 0
        prog_label = f"合并收尾补查[{j + 1}/{len(retry_idx)}] 采集nm_id={src_nm}"
        nm_r, err_tail = _resolve_nm_after_upload(
            token,
            vendor,
            upload_media=upload_media,
            row_has_media=True,
            upload_body=body,
            upload_raw=upload_raw,
            use_body_nm=False,
            prog_label=prog_label,
            list_attempts=ra,
            list_sleep_first=rsf,
            list_sleep_retry=rsr,
            list_max_pages_early=rp_early,
            list_max_pages_late=rp_late,
            vendor_nm_map=vendor_nm_map,
        )
        one = details[idx]
        if one is None:
            continue
        prev_err = str(one.get("row_error") or "")[:240]
        if nm_r is None:
            extra = f"；收尾补查仍无 nmID（{err_tail}）" if (err_tail or "").strip() else "；收尾补查仍无 nmID"
            one["row_error"] = (prev_err + extra)[:800]
            one["nm_lookahead_retry_ok"] = False
            continue
        one["seller_nm_id"] = int(nm_r)
        one["row_error"] = ""
        one["nm_lookahead_retry_ok"] = True
        sub_out: dict[str, Any] = {
            "ok": False,
            "error": "",
            "new_nm_id": int(nm_r),
            "media_ok": None,
            "media_log": "",
            "prices_discount_ok": None,
            "prices_discount_log": "",
            "pending_stock_ok": None,
            "pending_stock_log": "",
            "wb_cards_upload_wrote_sizes_prices": True,
        }
        retry_media_tasks.append((idx, row, vendor, int(nm_r), sub_out, one))

    if not retry_media_tasks:
        return
    t2 = time.monotonic()
    media_results2 = _merged_followup_run_parallel_media_uploads(
        token, web_root, max_media, retry_media_tasks
    )
    _publish_log(
        f"合并收尾：补查后挂图合计 {time.monotonic() - t2:.2f}s（{len(retry_media_tasks)} 个卖家 nm）"
    )
    _merged_apply_media_upload_results_to_details(token, media_results2, details)


def _merged_collected_run_followup_after_upload(
    token: str,
    rows: list[dict],
    vendors: list[str],
    web_root: str,
    body: Any,
    upload_raw: str | None,
    vendor_nm_map: dict[str, int] | None,
    merged: dict[str, Any],
    *,
    upload_media: bool,
    max_media: int,
    list_attempts: int,
    list_sleep_first: float,
    list_sleep_retry: float,
    list_max_pages_early: int,
    list_max_pages_late: int,
) -> dict[str, Any]:
    """合并 upload 成功后：逐变体解析 nm / 挂图 / 价库。"""
    n_rows = len(rows)
    details: list[dict[str, Any] | None] = [None] * n_rows
    media_tasks: list[tuple[int, dict, str, int, dict[str, Any], dict[str, Any]]] = []

    t_resolve = time.monotonic()
    for idx, (row, vendor) in enumerate(zip(rows, vendors)):
        try:
            src_nm = int(row.get("nm_id") or 0)
        except (TypeError, ValueError):
            src_nm = 0
        prog_label = f"合并发布[{idx + 1}/{n_rows}] 采集nm_id={src_nm}"
        has_m = row_has_images_for_publish(row, web_root, max_media=max_media)
        nm_r, err_tail = _resolve_nm_after_upload(
            token,
            vendor,
            upload_media=upload_media,
            row_has_media=has_m,
            upload_body=body,
            upload_raw=upload_raw,
            use_body_nm=False,
            prog_label=prog_label,
            list_attempts=list_attempts,
            list_sleep_first=list_sleep_first,
            list_sleep_retry=list_sleep_retry,
            list_max_pages_early=list_max_pages_early,
            list_max_pages_late=list_max_pages_late,
            vendor_nm_map=vendor_nm_map or None,
        )
        one: dict[str, Any] = {
            "nm_id": src_nm,
            "vendor_code": vendor,
            "seller_nm_id": nm_r,
            "media_ok": None,
            "media_log": "",
            "prices_discount_ok": None,
            "prices_discount_log": "",
            "pending_stock_ok": None,
            "pending_stock_log": "",
            "row_ok": False,
            "row_error": "",
        }
        if upload_media and has_m and nm_r is None:
            one["row_error"] = f"未能解析卖家 nmID，无法挂图（{err_tail}）"
            details[idx] = one
            continue

        sub_out: dict[str, Any] = {
            "ok": False,
            "error": "",
            "new_nm_id": nm_r,
            "media_ok": None,
            "media_log": "",
            "prices_discount_ok": None,
            "prices_discount_log": "",
            "pending_stock_ok": None,
            "pending_stock_log": "",
            "wb_cards_upload_wrote_sizes_prices": True,
        }
        if not upload_media:
            one["media_ok"] = True
            sub_out["media_ok"] = True
            if not _apply_prices_and_stock_if_seller_photos_gt2(
                sub_out, token, row, vendor, local_media_upload_all_ok=False
            ):
                one["row_error"] = sub_out.get("error") or "价格/库存未写入（或改价失败）"
                one["prices_discount_ok"] = sub_out.get("prices_discount_ok")
                one["prices_discount_log"] = (sub_out.get("prices_discount_log") or "")[:500]
                one["pending_stock_ok"] = sub_out.get("pending_stock_ok")
                one["pending_stock_log"] = (sub_out.get("pending_stock_log") or "")[:500]
                details[idx] = one
                continue
            one["prices_discount_ok"] = sub_out.get("prices_discount_ok")
            one["prices_discount_log"] = (sub_out.get("prices_discount_log") or "")[:500]
            one["pending_stock_ok"] = sub_out.get("pending_stock_ok")
            one["pending_stock_log"] = (sub_out.get("pending_stock_log") or "")[:500]
            one["row_ok"] = True
            details[idx] = one
            continue

        if not has_m:
            one["media_ok"] = True
            sub_out["media_ok"] = True
            if not _apply_prices_and_stock_if_seller_photos_gt2(
                sub_out, token, row, vendor, local_media_upload_all_ok=False
            ):
                one["row_error"] = sub_out.get("error") or "价格/库存未写入（或改价失败）"
                one["prices_discount_ok"] = sub_out.get("prices_discount_ok")
                one["prices_discount_log"] = (sub_out.get("prices_discount_log") or "")[:500]
                one["pending_stock_ok"] = sub_out.get("pending_stock_ok")
                one["pending_stock_log"] = (sub_out.get("pending_stock_log") or "")[:500]
                details[idx] = one
                continue
            one["prices_discount_ok"] = sub_out.get("prices_discount_ok")
            one["prices_discount_log"] = (sub_out.get("prices_discount_log") or "")[:500]
            one["pending_stock_ok"] = sub_out.get("pending_stock_ok")
            one["pending_stock_log"] = (sub_out.get("pending_stock_log") or "")[:500]
            one["row_ok"] = True
            details[idx] = one
            continue

        media_tasks.append((idx, row, vendor, int(nm_r), sub_out, one))

    _publish_log(
        f"合并跟进：nmID 解析阶段合计 {time.monotonic() - t_resolve:.2f}s（{n_rows} 行；"
        f"各行明细见上文「nmID 查找耗时」）"
    )

    t_media = time.monotonic()
    media_results = _merged_followup_run_parallel_media_uploads(
        token, web_root, max_media, media_tasks
    )
    _publish_log(
        f"合并跟进：挂图阶段合计 {time.monotonic() - t_media:.2f}s（{len(media_tasks)} 个卖家 nm）"
    )

    _merged_apply_media_upload_results_to_details(token, media_results, details)

    _merged_followup_nm_lookahead_retry(
        token,
        rows,
        vendors,
        web_root,
        body,
        upload_raw,
        vendor_nm_map,
        details,
        upload_media=upload_media,
        max_media=max_media,
        list_max_pages_early=list_max_pages_early,
        list_max_pages_late=list_max_pages_late,
    )

    details_final: list[dict[str, Any]] = [d for d in details if d is not None]
    ok_rows = sum(1 for d in details_final if d.get("row_ok") is True)
    fail_rows = len(details_final) - ok_rows
    merged["wb_details"] = details_final
    merged["merge_row_success_count"] = ok_rows
    merged["merge_row_fail_count"] = fail_rows
    if ok_rows == 0:
        merged["ok"] = False
        merged["error"] = (
            "合并上传已成功，但所有变体的后续步骤（解析 nm / 挂图 / 改价 / 库存）均未完整成功；"
            "请查看 wb_details 每行的 row_error、media_log"
        )
    else:
        merged["ok"] = True
        merged["error"] = ""
        if fail_rows > 0:
            merged["partial"] = True
            merged["partial_summary"] = (
                f"{ok_rows} 个变体完整成功，{fail_rows} 个失败（见各行 row_ok=false 与 row_error）"
            )
    _apply_merge_finish_stock_retry_failed_rows(token, rows, details_final, merged)
    return merged


def publish_merged_collected_rows_upload_phase(
    token: str,
    rows: list[dict],
    web_root: str,
    *,
    upload_media: bool = True,
    max_media: int = 15,
    list_attempts: int = 4,
    list_sleep_first: float = 0.0,
    list_sleep_retry: float = 0.5,
    list_max_pages_early: int = 5,
    list_max_pages_late: int = 5,
) -> dict[str, Any]:
    """
    批量两阶段发布 — 阶段 1：仅合并 POST /content/v2/cards/upload。
    返回 upload_ok / sequential_fallback；成功时含 upload_body、vendor_nm_map 等供 followup 使用。
    """
    tr = _merged_collected_try_cards_upload(
        token,
        rows,
        web_root,
        upload_media=upload_media,
        max_media=max_media,
        list_attempts=list_attempts,
        list_sleep_first=list_sleep_first,
        list_sleep_retry=list_sleep_retry,
        list_max_pages_early=list_max_pages_early,
        list_max_pages_late=list_max_pages_late,
    )
    if tr["kind"] == "invalid":
        m = tr["merged"]
        return {
            **m,
            "upload_ok": False,
            "sequential_fallback": False,
        }
    if tr["kind"] == "fallback":
        return {
            "upload_ok": False,
            "sequential_fallback": True,
            "vendors": tr["vendors"],
            "merge_http_status": tr["merge_http_status"],
            "merge_wb_body": tr["merge_wb_body"],
            "rows": rows,
        }
    return {
        "upload_ok": True,
        "sequential_fallback": False,
        "upload_body": tr["body"],
        "upload_raw": tr["upload_raw"],
        "vendor_nm_map": tr["vendor_nm_map"],
        "vendors": tr["vendors"],
        "rows": rows,
        "wb_http_status": tr["wb_http_status"],
        "wb_body": tr["wb_body"],
    }


def publish_merged_collected_rows_followup_phase(
    token: str,
    rows: list[dict],
    web_root: str,
    upload_phase: dict[str, Any],
    *,
    upload_media: bool = True,
    max_media: int = 15,
    list_attempts: int = 4,
    list_sleep_first: float = 0.0,
    list_sleep_retry: float = 0.5,
    list_max_pages_early: int = 5,
    list_max_pages_late: int = 5,
) -> dict[str, Any]:
    """批量两阶段发布 — 阶段 2：解析 nm / 挂图 / 价库（须 upload_phase upload_ok）。"""
    if not upload_phase.get("upload_ok"):
        return {
            "ok": False,
            "error": (upload_phase.get("error") or "合并发布未成功完成 upload 阶段"),
            "wb_http_status": upload_phase.get("wb_http_status"),
            "wb_body": upload_phase.get("wb_body"),
            "wb_details": [],
        }
    vendors = list(upload_phase.get("vendors") or [])
    merged: dict[str, Any] = {
        "ok": False,
        "error": "",
        "wb_http_status": upload_phase.get("wb_http_status"),
        "wb_body": upload_phase.get("wb_body"),
        "wb_details": [],
    }
    vmap = upload_phase.get("vendor_nm_map")
    if isinstance(vmap, dict):
        vmap_typed: dict[str, int] | None = vmap
    else:
        vmap_typed = None
    return _merged_collected_run_followup_after_upload(
        token,
        rows,
        vendors,
        web_root,
        upload_phase["upload_body"],
        upload_phase.get("upload_raw") if isinstance(upload_phase.get("upload_raw"), str) else None,
        vmap_typed,
        merged,
        upload_media=upload_media,
        max_media=max_media,
        list_attempts=list_attempts,
        list_sleep_first=list_sleep_first,
        list_sleep_retry=list_sleep_retry,
        list_max_pages_early=list_max_pages_early,
        list_max_pages_late=list_max_pages_late,
    )


def publish_merged_collected_rows_to_wb(
    token: str,
    rows: list[dict],
    web_root: str,
    *,
    upload_media: bool = True,
    max_media: int = 15,
    list_attempts: int = 4,
    list_sleep_first: float = 0.0,
    list_sleep_retry: float = 0.5,
    list_max_pages_early: int = 5,
    list_max_pages_late: int = 5,
) -> dict[str, Any]:
    """
    合并发布：一次 POST /content/v2/cards/upload，多个 variants。
    返回 ok / error / wb_details（与单条发布接口形态兼容，wb_details 每项对应一条采集 nm）。
    """
    tr = _merged_collected_try_cards_upload(
        token,
        rows,
        web_root,
        upload_media=upload_media,
        max_media=max_media,
        list_attempts=list_attempts,
        list_sleep_first=list_sleep_first,
        list_sleep_retry=list_sleep_retry,
        list_max_pages_early=list_max_pages_early,
        list_max_pages_late=list_max_pages_late,
    )
    if tr["kind"] == "invalid":
        return tr["merged"]
    if tr["kind"] == "fallback":
        return _publish_merged_fallback_sequential(
            token,
            rows,
            tr["vendors"],
            web_root,
            upload_media=upload_media,
            max_media=max_media,
            list_attempts=list_attempts,
            list_sleep_first=list_sleep_first,
            list_sleep_retry=list_sleep_retry,
            list_max_pages_early=list_max_pages_early,
            list_max_pages_late=list_max_pages_late,
            merge_http_status=tr["merge_http_status"],
            merge_wb_body=tr["merge_wb_body"],
        )
    merged: dict[str, Any] = {
        "ok": False,
        "error": "",
        "wb_http_status": tr["wb_http_status"],
        "wb_body": tr["wb_body"],
        "wb_details": [],
    }
    vm = tr["vendor_nm_map"]
    vm_use: dict[str, int] | None = vm if isinstance(vm, dict) else None
    return _merged_collected_run_followup_after_upload(
        token,
        rows,
        tr["vendors"],
        web_root,
        tr["body"],
        tr["upload_raw"],
        vm_use,
        merged,
        upload_media=upload_media,
        max_media=max_media,
        list_attempts=list_attempts,
        list_sleep_first=list_sleep_first,
        list_sleep_retry=list_sleep_retry,
        list_max_pages_early=list_max_pages_early,
        list_max_pages_late=list_max_pages_late,
    )


publish_merged_collected_rows_fallback_sequential = _publish_merged_fallback_sequential


def publish_attach_variant_to_seller_card(
    token: str,
    row: dict,
    web_root: str,
    anchor_seller_nm_id: int,
    *,
    upload_media: bool = True,
    max_media: int = 15,
    list_attempts: int = 4,
    list_sleep_first: float = 0.0,
    list_sleep_retry: float = 0.5,
    list_max_pages_early: int = 5,
    list_max_pages_late: int = 5,
) -> dict[str, Any]:
    """
    在卖家已存在的商品卡上追加一个 variant（再 POST cards/upload，variants = 列表原样 + 新 variant）。
    anchor_seller_nm_id：同店铺已发布记录中的卖家 nmID（用于拉取当前卡片的 variants）。
    """
    out: dict[str, Any] = {
        "ok": False,
        "error": "",
        "vendor_code": "",
        "new_nm_id": None,
        "media_ok": None,
        "media_log": "",
        "wb_http_status": None,
        "wb_body": None,
        "prices_discount_ok": None,
        "prices_discount_log": "",
        "pending_stock_ok": None,
        "pending_stock_log": "",
        "attach_mode": True,
    }
    try:
        vendor = resolve_vendor_code_for_publish(row)
        out["vendor_code"] = vendor
    except Exception as e:
        out["error"] = str(e)
        return out

    ordered = _ordered_image_entries(row, web_root)
    has_media = bool(ordered[: max(1, max_media)])

    if not upload_media:
        cand = collect_row_image_urls(row, limit=30)
        if cand and any("wbbasket" in u.lower() or "wbcontent" in u.lower() for u in cand):
            out["error"] = (
                "图片含 basket/wbcontent 外链：须 upload_media=true（先无图 upload 再挂图），"
                "勿在 mediaFiles 中直接提交外链"
            )
            return out

    try:
        anchor = int(anchor_seller_nm_id)
    except (TypeError, ValueError):
        out["error"] = "挂接发布：锚点卖家 nmID 无效"
        return out

    card, err_card = _find_seller_card_by_nm(token, anchor, max_pages=max(list_max_pages_early, 20))
    if not card:
        out["error"] = err_card or f"未在卖家商品列表找到 nmID={anchor}，无法挂接变体"
        return out

    sid_card = _extract_subject_id_from_card(card)
    if sid_card is None:
        out["error"] = "卖家卡片缺少 subjectID，无法挂接变体"
        return out
    try:
        sid_row = int(row.get("subject_id") or 0)
    except (TypeError, ValueError):
        sid_row = 0
    if sid_row != int(sid_card):
        out["error"] = (
            f"挂接发布：当前行类目 subject_id={sid_row} 与已发布卡片 subjectID={sid_card} 不一致，"
            "请检查是否选错合并组"
        )
        return out

    existing = _extract_variants_from_card(card)
    if not existing:
        out["error"] = "卖家卡片缺少 variants/nomenclatures，无法挂接"
        return out

    new_v = build_variant_dict_from_row(row, vendor, omit_media_files=bool(upload_media))
    new_v.pop("nmID", None)
    new_v.pop("nmId", None)
    try:
        src_nm = int(row.get("nm_id") or 0)
    except (TypeError, ValueError):
        src_nm = 0
    prog_label = f"挂接发布 采集nm_id={src_nm}"

    def _finish_with_resolved_nm(nm_r: int | None, err_tail: str, *, via_vendor_conflict: bool) -> dict[str, Any]:
        if not upload_media:
            out["new_nm_id"] = nm_r
            out["media_ok"] = True
            if not _apply_prices_and_stock_if_seller_photos_gt2(
                out, token, row, vendor, local_media_upload_all_ok=False
            ):
                return out
            out["ok"] = True
            out["error"] = ""
            if via_vendor_conflict:
                out["attach_conflict_fallback"] = True
            return out

        if not has_media:
            out["new_nm_id"] = nm_r
            out["media_ok"] = True
            if not _apply_prices_and_stock_if_seller_photos_gt2(
                out, token, row, vendor, local_media_upload_all_ok=False
            ):
                return out
            out["ok"] = True
            out["error"] = ""
            if via_vendor_conflict:
                out["attach_conflict_fallback"] = True
            return out

        if nm_r is None:
            if via_vendor_conflict:
                out["error"] = (
                    "挂接被 WB 判定为货号已在其他卡使用，且未能反查该货号对应卖家 nmID，"
                    f"无法继续挂图（{err_tail}）"
                )
            else:
                out["error"] = f"挂接变体已提交，但未能解析新卖家 nmID，无法挂图（{err_tail}）"
            out["media_ok"] = False
            return out

        ok_media, mlog = upload_ordered_images_to_nm(token, int(nm_r), row, web_root, max_files=max_media)
        out["new_nm_id"] = nm_r
        out["media_ok"] = ok_media
        out["media_log"] = mlog
        if not ok_media:
            if _try_continue_publish_after_partial_media_upload(
                token, int(nm_r), out, row, vendor
            ):
                if via_vendor_conflict:
                    out["attach_conflict_fallback"] = True
                return out
            out["error"] = "挂接变体已建立，但图片未全部成功上传"
            return out
        if not _apply_prices_and_stock_if_seller_photos_gt2(
            out, token, row, vendor, local_media_upload_all_ok=True
        ):
            return out
        out["ok"] = True
        out["error"] = ""
        if via_vendor_conflict:
            out["attach_conflict_fallback"] = True
        return out

    payload = [{"subjectID": int(sid_card), "variants": list(existing) + [new_v]}]
    _publish_log(
        f"挂接发布：锚点卖家 nmID={anchor}，现有 variants={len(existing)}，追加 1 条 vendor={vendor!r}"
    )
    up = content_cards_upload(token, payload)
    out["wb_http_status"] = up.get("http_status")
    out["wb_body"] = up.get("data")
    _publish_log_wb_response("cards/upload(挂接)", up)

    if not up.get("success"):
        _publish_log_submitted_cards_payload(payload, up.get("http_status"), "挂接 upload HTTP 失败")
        if _is_vendor_code_used_in_other_cards(up):
            _publish_log(
                "挂接发布命中 vendorCode 占用冲突：尝试按货号反查卖家 nmID，并直接继续挂图/改价/库存"
            )
            nm_r, err_tail = _resolve_nm_after_upload(
                token,
                vendor,
                upload_media=upload_media,
                row_has_media=has_media,
                upload_body=None,
                upload_raw=up.get("raw") if isinstance(up.get("raw"), str) else None,
                use_body_nm=False,
                prog_label=prog_label + "（冲突回退）",
                list_attempts=list_attempts,
                list_sleep_first=list_sleep_first,
                list_sleep_retry=list_sleep_retry,
                list_max_pages_early=list_max_pages_early,
                list_max_pages_late=list_max_pages_late,
            )
            return _finish_with_resolved_nm(nm_r, err_tail, via_vendor_conflict=True)
        out["error"] = up.get("error") or "cards/upload 请求失败"
        return out

    body = up.get("data")
    bad, msg = _cards_upload_body_has_error(body)
    if bad:
        if _is_vendor_code_used_in_other_cards({"data": body, "error": msg or "", "raw": ""}):
            _publish_log(
                "挂接发布命中 vendorCode 占用冲突（业务体）：尝试按货号反查卖家 nmID，并直接继续后续步骤"
            )
            nm_r, err_tail = _resolve_nm_after_upload(
                token,
                vendor,
                upload_media=upload_media,
                row_has_media=has_media,
                upload_body=body,
                upload_raw=up.get("raw") if isinstance(up.get("raw"), str) else None,
                use_body_nm=False,
                prog_label=prog_label + "（冲突回退）",
                list_attempts=list_attempts,
                list_sleep_first=list_sleep_first,
                list_sleep_retry=list_sleep_retry,
                list_max_pages_early=list_max_pages_early,
                list_max_pages_late=list_max_pages_late,
            )
            return _finish_with_resolved_nm(nm_r, err_tail, via_vendor_conflict=True)
        out["error"] = msg or "cards/upload 返回错误"
        return out
    notices, notices_blocking = _cards_upload_business_notices(body)
    if notices_blocking:
        joined = " | ".join(notices)[:2000]
        if "vendor code is used in other cards" in joined.lower():
            _publish_log(
                "挂接发布命中 vendorCode 占用冲突（notices）：尝试按货号反查卖家 nmID，并直接继续后续步骤"
            )
            nm_r, err_tail = _resolve_nm_after_upload(
                token,
                vendor,
                upload_media=upload_media,
                row_has_media=has_media,
                upload_body=body,
                upload_raw=up.get("raw") if isinstance(up.get("raw"), str) else None,
                use_body_nm=False,
                prog_label=prog_label + "（冲突回退）",
                list_attempts=list_attempts,
                list_sleep_first=list_sleep_first,
                list_sleep_retry=list_sleep_retry,
                list_max_pages_early=list_max_pages_early,
                list_max_pages_late=list_max_pages_late,
            )
            return _finish_with_resolved_nm(nm_r, err_tail, via_vendor_conflict=True)
        out["error"] = f"cards/upload 返回业务校验信息: {joined}"
        return out
    out["wb_cards_upload_wrote_sizes_prices"] = True
    nm_r, err_tail = _resolve_nm_after_upload(
        token,
        vendor,
        upload_media=upload_media,
        row_has_media=has_media,
        upload_body=body,
        upload_raw=up.get("raw") if isinstance(up.get("raw"), str) else None,
        use_body_nm=True,
        prog_label=prog_label,
        list_attempts=list_attempts,
        list_sleep_first=list_sleep_first,
        list_sleep_retry=list_sleep_retry,
        list_max_pages_early=list_max_pages_early,
        list_max_pages_late=list_max_pages_late,
    )

    return _finish_with_resolved_nm(nm_r, err_tail, via_vendor_conflict=False)
