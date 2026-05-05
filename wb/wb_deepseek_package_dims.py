# -*- coding: utf-8 -*-
"""
根据商品标题用 DeepSeek 估算 Wildberries 发布用的快递外包装尺寸（cm）与毛重（kg）。

密钥：环境变量 DEEPSEEK_API_KEY 或 wb_config.json 的 deepseek_api_key。
可选：DEEPSEEK_API_BASE（默认 https://api.deepseek.com）、DEEPSEEK_MODEL（默认 deepseek-chat）。
关闭：WB_SKIP_PACKAGE_DIMS_DEEPSEEK=1
"""
from __future__ import annotations

import json
import math
import os
import re
import urllib.error
import urllib.request
from typing import Any

from config import get_deepseek_api_key


def _strip_json_fence(text: str) -> str:
    s = (text or "").strip()
    if s.startswith("```"):
        s = re.sub(r"^```(?:json)?\s*", "", s, flags=re.I)
        s = re.sub(r"\s*```\s*$", "", s)
    return s.strip()


def _deepseek_chat_url() -> str:
    base = (os.environ.get("DEEPSEEK_API_BASE") or "https://api.deepseek.com").strip().rstrip("/")
    return f"{base}/v1/chat/completions"


def _pick_float(d: dict[str, Any], *keys: str) -> float | None:
    for k in keys:
        if k not in d:
            continue
        v = d[k]
        try:
            f = float(v)
        except (TypeError, ValueError):
            continue
        if math.isfinite(f) and f > 0:
            return f
    return None


def _clamp_dim_cm(v: float) -> float | None:
    if not math.isfinite(v) or v <= 0:
        return None
    v = min(max(v, 0.5), 150.0)
    return round(v, 1)


def _clamp_weight_kg(v: float) -> float | None:
    if not math.isfinite(v) or v <= 0:
        return None
    v = min(max(v, 0.01), 80.0)
    return round(v, 3)


def estimate_package_dims_from_title(
    title: str,
    *,
    timeout: float = 50.0,
) -> tuple[dict[str, Any] | None, str]:
    """
    返回 (结果字典, 错误信息)。成功时字典含 dim_length、dim_width、dim_height、weight（float），
    以及可选 note（str）。
    """
    title = (title or "").strip()
    if not title:
        return None, "标题为空"
    if len(title) > 2000:
        title = title[:2000]

    system = (
        "你是跨境电商物流与 Wildberries（俄罗斯）卖家助手。用户给出拟在 WB 销售的商品标题，可能含中文、英文、俄文。"
        "请根据常识推断**卖家发往仓库/买家时常见的外包装外廓**（厘米 cm）与**包装毛重**（千克 kg）："
        "应略大于实物并含缓冲；鞋类用鞋盒级、手机壳/贴膜用小盒或气泡袋级、大件家电用大箱级。"
        "信息不足时用该类目常见保守估计，不要返回 0 或负数。"
        "只输出一个 JSON 对象，禁止 markdown、禁止其它文字。字段必须为："
        "{\"length_cm\":数字,\"width_cm\":数字,\"height_cm\":数字,\"weight_kg\":数字,\"note\":字符串可选}。"
        "note 用一行简体中文说明依据（可选）。"
    )
    messages = [
        {"role": "system", "content": system},
        {"role": "user", "content": title},
    ]
    content, req_err = _deepseek_post_messages(messages, timeout=timeout)
    if req_err or content is None:
        return None, req_err or "DeepSeek 无返回"

    try:
        parsed = json.loads(_strip_json_fence(content))
    except json.JSONDecodeError:
        print("[package_dims] DeepSeek content 非合法 JSON", flush=True)
        return None, "模型未返回合法 JSON，请重试"

    if not isinstance(parsed, dict):
        return None, "模型 JSON 须为对象"

    lc = _pick_float(parsed, "length_cm", "length", "l", "长")
    wc = _pick_float(parsed, "width_cm", "width", "w", "宽")
    hc = _pick_float(parsed, "height_cm", "height", "h", "高")
    wk = _pick_float(parsed, "weight_kg", "weight", "weightKg", "毛重", "重量")

    lc = _clamp_dim_cm(lc) if lc is not None else None
    wc = _clamp_dim_cm(wc) if wc is not None else None
    hc = _clamp_dim_cm(hc) if hc is not None else None
    wk = _clamp_weight_kg(wk) if wk is not None else None

    if lc is None or wc is None or hc is None or wk is None:
        return None, "模型返回的尺寸或重量无效，请重试或手填"

    note = parsed.get("note")
    note_s = str(note).strip()[:500] if note is not None else ""

    out: dict[str, Any] = {
        "dim_length": lc,
        "dim_width": wc,
        "dim_height": hc,
        "weight": wk,
    }
    if note_s:
        out["note"] = note_s
    return out, ""


def _deepseek_post_messages(
    messages: list[dict[str, str]],
    *,
    timeout: float,
) -> tuple[str | None, str]:
    """返回 (assistant_content 文本, 错误信息)。"""
    if os.environ.get("WB_SKIP_PACKAGE_DIMS_DEEPSEEK", "").strip().lower() in (
        "1",
        "true",
        "yes",
    ):
        return None, "已设置 WB_SKIP_PACKAGE_DIMS_DEEPSEEK，已关闭包装估算"

    api_key = get_deepseek_api_key()
    if not api_key:
        return (
            None,
            "未配置 DeepSeek API Key（环境变量 DEEPSEEK_API_KEY 或 wb_config.json 的 deepseek_api_key）",
        )

    model = (os.environ.get("DEEPSEEK_MODEL") or "deepseek-chat").strip()
    body = {
        "model": model,
        "messages": messages,
        "temperature": 0.25,
    }
    data = json.dumps(body, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        _deepseek_chat_url(),
        data=data,
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as e:
        print(f"[package_dims] DeepSeek 请求失败: {e}", flush=True)
        return None, f"DeepSeek 请求失败: {e}"

    try:
        root = json.loads(raw)
    except json.JSONDecodeError:
        return None, "DeepSeek 响应解析失败"

    choices = root.get("choices")
    if not isinstance(choices, list) or not choices:
        err = root.get("error")
        if isinstance(err, dict):
            msg = str(err.get("message") or err)
        else:
            msg = str(err or "无 choices")
        return None, f"DeepSeek 未返回内容: {msg[:200]}"

    msg = choices[0].get("message") or {}
    content = msg.get("content")
    if not isinstance(content, str):
        return None, "DeepSeek 返回格式异常"
    return content, ""


def estimate_package_dims_batch(
    items: list[tuple[int, str]],
    *,
    chunk_size: int = 20,
    timeout_per_chunk: float = 120.0,
) -> tuple[dict[int, dict[str, Any]], str]:
    """
    多商品批量估算。items: [(nm_id, title), ...]
    成功返回 ({nm_id: {dim_length, dim_width, dim_height, weight, note?}}, "")；
    失败返回 ({}, 错误说明)。按 chunk_size 分多次请求 DeepSeek。
    """
    clean: list[tuple[int, str]] = []
    for nmid, title in items or []:
        try:
            ni = int(nmid)
        except (TypeError, ValueError):
            continue
        t = (title or "").strip()
        if len(t) > 2000:
            t = t[:2000]
        if not t:
            return {}, f"nm_id={ni} 标题为空，无法估算"
        clean.append((ni, t))
    if not clean:
        return {}, "没有可估算的商品"

    try:
        cs = max(1, min(int(chunk_size), 40))
    except (TypeError, ValueError):
        cs = 20

    system_batch = (
        "你是跨境电商物流与 Wildberries（俄罗斯）卖家助手。用户给出多条商品，每条含 nm_id（整数）与 title（标题，可能含中英俄文）。"
        "请对**每一条**分别推断发往仓库/买家时常见**外包装外廓**（厘米 cm）与**包装毛重**（千克 kg）："
        "略大于实物并含缓冲；按类目常识保守估计，不要 0 或负数。"
        "只输出一个 **JSON 数组**，禁止 markdown、禁止其它文字。数组长度必须与输入条数一致，顺序与输入一致。"
        "每个元素必须是对象，字段："
        '{"nm_id":整数,"length_cm":数字,"width_cm":数字,"height_cm":数字,"weight_kg":数字,"note":字符串可选}。'
        "nm_id 必须与输入中该条 nm_id 完全一致。"
    )

    out_map: dict[int, dict[str, Any]] = {}

    for start in range(0, len(clean), cs):
        chunk = clean[start : start + cs]
        user_payload = json.dumps(
            [{"nm_id": a, "title": b} for a, b in chunk],
            ensure_ascii=False,
        )
        messages = [
            {"role": "system", "content": system_batch},
            {"role": "user", "content": user_payload},
        ]
        content, err = _deepseek_post_messages(messages, timeout=timeout_per_chunk)
        if err or content is None:
            return {}, err or "DeepSeek 无返回"

        try:
            parsed = json.loads(_strip_json_fence(content))
        except json.JSONDecodeError:
            print("[package_dims] 批量 DeepSeek content 非合法 JSON", flush=True)
            return {}, "模型未返回合法 JSON，请重试"

        if not isinstance(parsed, list):
            return {}, "模型须返回 JSON 数组"

        if len(parsed) != len(chunk):
            return (
                {},
                f"本批返回 {len(parsed)} 条，与请求 {len(chunk)} 条不一致，请重试",
            )

        expected_ids = [c[0] for c in chunk]
        for idx, row in enumerate(parsed):
            if not isinstance(row, dict):
                return {}, f"第 {idx + 1} 条不是 JSON 对象"
            try:
                rid = int(row.get("nm_id"))
            except (TypeError, ValueError):
                return {}, f"第 {idx + 1} 条 nm_id 无效"
            if rid != expected_ids[idx]:
                return (
                    {},
                    f"第 {idx + 1} 条 nm_id={rid} 与输入 nm_id={expected_ids[idx]} 不一致",
                )
            lc = _pick_float(row, "length_cm", "length", "l", "长")
            wc = _pick_float(row, "width_cm", "width", "w", "宽")
            hc = _pick_float(row, "height_cm", "height", "h", "高")
            wk = _pick_float(row, "weight_kg", "weight", "weightKg", "毛重", "重量")
            lc = _clamp_dim_cm(lc) if lc is not None else None
            wc = _clamp_dim_cm(wc) if wc is not None else None
            hc = _clamp_dim_cm(hc) if hc is not None else None
            wk = _clamp_weight_kg(wk) if wk is not None else None
            if lc is None or wc is None or hc is None or wk is None:
                return {}, f"nm_id={rid} 的尺寸或重量无效"

            one: dict[str, Any] = {
                "dim_length": lc,
                "dim_width": wc,
                "dim_height": hc,
                "weight": wk,
            }
            note = row.get("note")
            if note is not None:
                ns = str(note).strip()[:200]
                if ns:
                    one["note"] = ns
            out_map[rid] = one

    return out_map, ""


def _row_imt_id_for_dedupe(row: dict[str, Any] | None) -> int | None:
    if not row:
        return None
    v = row.get("imt_id")
    if v is None:
        return None
    try:
        i = int(v)
        return i if i > 0 else None
    except (TypeError, ValueError):
        return None


def dedupe_estimate_items_by_imt(
    nm_ids: list[int],
    rows_by_id: dict[int, dict[str, Any]],
) -> tuple[list[tuple[int, str]], dict[int, int]]:
    """
    同一 imt_id 只向 DeepSeek 传一条：取 nm_ids 顺序中该 imt 首次出现的 nm 及其标题。
    返回 (送 estimate_package_dims_batch 的列表, nm_id -> 取 dims 时用的代表 nm_id)。
    imt_id 为空或无效时按独立 nm 处理。
    """
    items: list[tuple[int, str]] = []
    nm_to_rep: dict[int, int] = {}
    rep_for_imt: dict[int, int] = {}
    for nmid in nm_ids:
        row = rows_by_id.get(nmid)
        if not row:
            continue
        title_o = row.get("title")
        if isinstance(title_o, str):
            title = title_o.strip()
        else:
            title = str(title_o or "").strip()
        ik = _row_imt_id_for_dedupe(row)
        if ik is None:
            items.append((nmid, title))
            nm_to_rep[nmid] = nmid
        else:
            if ik not in rep_for_imt:
                rep_for_imt[ik] = nmid
                items.append((nmid, title))
                nm_to_rep[nmid] = nmid
            else:
                nm_to_rep[nmid] = rep_for_imt[ik]
    return items, nm_to_rep


def expand_package_dims_map_by_rep(
    dims_map: dict[int, dict[str, Any]],
    nm_ids: list[int],
    nm_to_rep_nm: dict[int, int],
) -> dict[int, dict[str, Any]]:
    """将仅含代表 nm 的 dims 结果复制到所选全部 nm_id。"""
    out: dict[int, dict[str, Any]] = {}
    for nmid in nm_ids:
        rep = nm_to_rep_nm.get(nmid, nmid)
        d = dims_map.get(rep)
        if d:
            out[nmid] = d
    return out


def _row_subject_id_for_package(row: dict[str, Any] | None) -> int | None:
    if not row:
        return None
    v = row.get("subject_id")
    if v is None:
        return None
    try:
        i = int(v)
        return i if i > 0 else None
    except (TypeError, ValueError):
        return None


def _dims_payload_ok(d: dict[str, Any] | None) -> bool:
    if not d:
        return False
    try:
        for k in ("dim_length", "dim_width", "dim_height", "weight"):
            x = d.get(k)
            if x is None:
                return False
            v = float(x)
            if v != v or v in (float("inf"), float("-inf")) or v <= 0:
                return False
        return True
    except (TypeError, ValueError):
        return False


def resolve_package_dims_with_subject_cache(
    nm_ids: list[int],
    rows_by_id: dict[int, dict[str, Any]],
    *,
    chunk_size: int = 20,
    timeout_per_chunk: float = 120.0,
) -> tuple[dict[int, dict[str, Any]], str]:
    """
    先按全站 subject_id 读库缓存；未命中的再走 DeepSeek（仍按 imt 合并标题）。
    新估结果 upsert 进 wb_subject_package_dims，供全站下次复用。
    """
    import wb_db as _wdb

    uniq_sids: list[int] = []
    seen: set[int] = set()
    for nmid in nm_ids:
        sid = _row_subject_id_for_package(rows_by_id.get(nmid))
        if sid and sid not in seen:
            seen.add(sid)
            uniq_sids.append(sid)
    cached = _wdb.get_subject_package_dims_batch(uniq_sids) if uniq_sids else {}

    dims_map: dict[int, dict[str, Any]] = {}
    for nmid in nm_ids:
        row = rows_by_id.get(nmid)
        sid = _row_subject_id_for_package(row)
        if sid and sid in cached and _dims_payload_ok(cached[sid]):
            c = cached[sid]
            dims_map[nmid] = {
                "dim_length": float(c["dim_length"]),
                "dim_width": float(c["dim_width"]),
                "dim_height": float(c["dim_height"]),
                "weight": float(c["weight"]),
            }

    subjects_need_ai: set[int] = set()
    for nmid in nm_ids:
        if nmid in dims_map:
            continue
        sid = _row_subject_id_for_package(rows_by_id.get(nmid))
        if sid:
            subjects_need_ai.add(sid)

    remaining = [n for n in nm_ids if n not in dims_map]
    if remaining:
        items, nm_to_rep = dedupe_estimate_items_by_imt(remaining, rows_by_id)
        try:
            print(
                f"[package_dims] subject_cached={len(dims_map)} deepseek_items={len(items)} "
                f"nm_remaining={len(remaining)}",
                flush=True,
            )
        except Exception:
            pass
        new_m, err = estimate_package_dims_batch(
            items,
            chunk_size=chunk_size,
            timeout_per_chunk=timeout_per_chunk,
        )
        if err:
            return {}, err
        new_m = expand_package_dims_map_by_rep(new_m, remaining, nm_to_rep)
        dims_map.update(new_m)

    for sid in sorted(subjects_need_ai):
        rep_title: str | None = None
        ok_any = False
        for nmid in nm_ids:
            if _row_subject_id_for_package(rows_by_id.get(nmid)) != sid:
                continue
            d = dims_map.get(nmid)
            if not _dims_payload_ok(d):
                continue
            row = rows_by_id.get(nmid) or {}
            tit_o = row.get("title")
            if isinstance(tit_o, str):
                rep_title = tit_o.strip()[:500] or None
            else:
                rep_title = str(tit_o or "").strip()[:500] or None
            ok_u, uerr = _wdb.upsert_subject_package_dims(
                sid, d, sample_title=rep_title, source="deepseek"
            )
            if not ok_u:
                return {}, uerr or "写入类目包装缓存失败"
            ok_any = True
            break
        if not ok_any:
            return {}, f"类目 subject_id={sid} 估包装结果无效，未写入缓存"

    return dims_map, ""
