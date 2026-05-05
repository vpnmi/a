# -*- coding: utf-8 -*-
"""
WB 字段名 → 简体中文持久化翻译（共用表 wb_charc_label_zh）。

- charcs 类目属性名（多为俄文等）
- 尺码行 sizes_json 除 price 外的 JSON 键名（多为英文 camelCase）
- 内嵌浏览器商品标题（搜索列表卡、详情页等），见 resolve_product_title_zh_batch

打开编辑页 GET /api/collected-product 时：查库 → 缺失项批量 DeepSeek → upsert → 返回
charc_display_names、size_attr_display_names、catalog_option_display_names（catalog_attrs_json.options 等属性名）。

**约束：上述展示名 map 仅供前端/UI 渲染，不得用于发布、catalog 与 WB 对齐、特征取值等业务逻辑；**
业务键以 charcID 与属性原文名（如 basket 俄文 name）为准，见 wb_publish_service.build_characteristics_for_upload。

- 环境变量 DEEPSEEK_API_KEY 或 wb_config.json 的 deepseek_api_key。
- WB_SKIP_CHARC_DEEPSEEK=1 关闭在线翻译（charcs、尺码键名、选品仓地址等均不请求 API，仅用库内已有）。
- 选品列表发货仓列：resolve_warehouse_address_zh_batch，未命中时 DeepSeek 并 upsert（单次最多 WB_WAREHOUSE_DS_MAX_KEYS，默认 24）。
- 按发货仓弹层接口不串行 DeepSeek，避免「加载网点列表」长时间无响应。
"""
from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.request
from typing import Any

from config import get_deepseek_api_key


def normalize_charcs_schema_to_list(charcs_schema: Any) -> list[dict]:
    """与前端 normalizeCharcsSchema 一致，得到特性项 dict 列表。"""
    schema = charcs_schema
    if isinstance(schema, str) and schema.strip():
        try:
            schema = json.loads(schema)
        except json.JSONDecodeError:
            return []
    if schema and isinstance(schema, dict) and not isinstance(schema, list):
        for key in ("data", "characteristics", "charcs", "items", "result"):
            arr = schema.get(key)
            if isinstance(arr, list):
                schema = arr
                break
    if not isinstance(schema, list):
        return []
    return [x for x in schema if isinstance(x, dict)]


def extract_charc_schema_item_names(charcs_schema: Any) -> list[str]:
    """从 charcs_schema_json 提取属性名字符串（去重保序）。"""
    items = normalize_charcs_schema_to_list(charcs_schema)
    seen: dict[str, None] = {}
    for it in items:
        n = str(
            it.get("name") or it.get("charcName") or it.get("title") or ""
        ).strip()
        if n and n not in seen:
            seen[n] = None
    return list(seen.keys())


def _strip_json_fence(text: str) -> str:
    s = (text or "").strip()
    if s.startswith("```"):
        s = re.sub(r"^```(?:json)?\s*", "", s, flags=re.I)
        s = re.sub(r"\s*```\s*$", "", s)
    return s.strip()


def translate_labels_via_deepseek(
    labels: list[str], *, timeout: float = 60.0, mode: str = "charc"
) -> dict[str, str]:
    """
    批量 → 简中展示名。返回 {原文: 中文}。
    模型输出 JSON：{"zh": ["与 labels 等长的中文数组"]}。
    mode: charc=类目属性名；size_key=尺码/库存 JSON 英文字段名；product_title=商品标题（搜索卡/详情）；
    warehouse_address=网点/仓库地址（选品仓列与弹层）。
    """
    api_key = get_deepseek_api_key()
    if not api_key or not labels:
        return {}
    user_payload = json.dumps({"labels": labels}, ensure_ascii=False)
    if mode == "size_key":
        system = (
            "你是电商与 Wildberries 接口文档助手。用户发送 JSON：{\"labels\":[字段名,...]}，"
            "为商品卡「尺码/库存」行对象上的 JSON 键名，多为英文 camelCase（如 techSize、origName、optionId）。"
            "你必须只输出一个 JSON 对象，不要 markdown，不要其它文字："
            "{\"zh\":[与 labels 完全等长的简体中文简短标签数组]}。"
            "每个标签适合放在表单里；可结合常见含义意译（如 warehouse→仓库）；"
            "纯内部码/无明显语义可保留英文或音译，不要编造具体业务数值。"
        )
    elif mode == "product_title":
        system = (
            "你是 Wildberries 跨境电商助手。用户发送 JSON：{\"labels\":[商品标题相关文案,...]}，"
            "每条可能为俄语、英语、拉丁品牌名或混合（如「品牌 / 商品名」整段）。"
            "你必须只输出一个 JSON 对象，不要 markdown，不要其它文字："
            "{\"zh\":[与 labels 完全等长的简体中文数组]}。"
            "译文简洁自然，适合商品列表与详情展示；知名品牌用常见中文译名或保留习惯写法；"
            "不要编造规格、价格或库存。"
        )
    elif mode == "warehouse_address":
        system = (
            "你是 Wildberries 物流与仓库地址翻译。用户发送 JSON：{\"labels\":[网点或卖家仓地址文案,...]}，"
            "每条可能为俄语、英语或其它语言，含路名、建筑号、区/州/城市名。"
            "你必须只输出一个 JSON 对象，不要 markdown，不要其它文字："
            "{\"zh\":[与 labels 完全等长的简体中文数组]}。"
            "译文用于后台列表与筛选：地名通顺即可，保留数字与常见缩写习惯；不要编造门牌、邮编或国家。"
        )
    else:
        system = (
            "你是电商类目属性翻译。用户发送 JSON：{\"labels\":[属性名,...]}，多为俄语。"
            "你必须只输出一个 JSON 对象，不要 markdown，不要其它文字："
            "{\"zh\":[与 labels 完全等长的简体中文属性名数组]}。"
            "翻译要简短，适合表单标签；无法翻译时可保留原字符。"
        )
    body = {
        "model": "deepseek-chat",
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user_payload},
        ],
        "temperature": 0.2,
    }
    data = json.dumps(body, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        "https://api.deepseek.com/v1/chat/completions",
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
        print(f"[charc_translate] DeepSeek 请求失败: {e}", flush=True)
        return {}
    try:
        root = json.loads(raw)
    except json.JSONDecodeError:
        print("[charc_translate] DeepSeek 响应非 JSON", flush=True)
        return {}
    choices = root.get("choices")
    if not isinstance(choices, list) or not choices:
        return {}
    msg = choices[0].get("message") or {}
    content = msg.get("content")
    if not isinstance(content, str):
        return {}
    obj = _strip_json_fence(content)
    try:
        parsed = json.loads(obj)
    except json.JSONDecodeError:
        print("[charc_translate] DeepSeek content 解析失败", flush=True)
        return {}
    if not isinstance(parsed, dict):
        return {}
    zh_list = parsed.get("zh")
    if not isinstance(zh_list, list) or len(zh_list) != len(labels):
        print(
            f"[charc_translate] zh 数组长度不符: expect {len(labels)} got {len(zh_list) if isinstance(zh_list, list) else type(zh_list)}",
            flush=True,
        )
        return {}
    out: dict[str, str] = {}
    for src, zh in zip(labels, zh_list):
        s = str(src).strip()
        z = str(zh).strip() if zh is not None else ""
        if s and z:
            out[s] = z
    return out


def translate_search_query_zh_to_ru_via_deepseek(text: str, *, timeout: float = 45.0) -> str:
    """
    搜索框：简中（可夹杂符号）→ Wildberries 常用俄语搜索词。
    未配置密钥、WB_SKIP_CHARC_DEEPSEEK、或请求失败时返回空串（调用方应回退为原文）。
    """
    t = (text or "").strip()
    if not t:
        return ""
    skip_api = os.environ.get("WB_SKIP_CHARC_DEEPSEEK", "").strip().lower() in (
        "1",
        "true",
        "yes",
    )
    if skip_api:
        return ""
    api_key = get_deepseek_api_key()
    if not api_key:
        return ""
    system = (
        "You translate e-commerce search queries for Wildberries (Russian marketplace). "
        "The user query may be in Chinese or mixed; output exactly ONE line: "
        "the Russian search phrase only — natural product keywords shoppers use on WB, "
        "no quotes, no explanation, no Chinese."
    )
    body = {
        "model": "deepseek-chat",
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": t},
        ],
        "temperature": 0.2,
    }
    data = json.dumps(body, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        "https://api.deepseek.com/v1/chat/completions",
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
        print(f"[charc_translate] DeepSeek zh→ru 搜索词失败: {e}", flush=True)
        return ""
    try:
        root = json.loads(raw)
    except json.JSONDecodeError:
        print("[charc_translate] DeepSeek zh→ru 响应非 JSON", flush=True)
        return ""
    choices = root.get("choices")
    if not isinstance(choices, list) or not choices:
        return ""
    msg = choices[0].get("message") or {}
    content = msg.get("content")
    if not isinstance(content, str):
        return ""
    line = content.strip().splitlines()[0].strip() if content.strip() else ""
    line = re.sub(r"^[\"']|[\"']$", "", line).strip()
    return line if line else ""


def resolve_charc_display_names(charcs_schema: Any) -> dict[str, str]:
    """
    返回 {模板中的属性名字符串: 简中展示名}；无翻译时展示名等于原文。
    会读库、按需调 DeepSeek 并 upsert。
    仅供前端/UI；不参与发布或与 catalog 键匹配。
    """
    names = extract_charc_schema_item_names(charcs_schema)
    if not names:
        return {}
    try:
        import wb_db
    except ImportError:
        return {n: n for n in names}

    cached = wb_db.charc_label_zh_batch_get(names)
    missing = [n for n in names if n not in cached]
    skip_api = os.environ.get("WB_SKIP_CHARC_DEEPSEEK", "").strip().lower() in (
        "1",
        "true",
        "yes",
    )
    chunk_size = 40
    if missing and not skip_api:
        for i in range(0, len(missing), chunk_size):
            chunk = missing[i : i + chunk_size]
            part = translate_labels_via_deepseek(chunk)
            if part:
                wb_db.charc_label_zh_upsert_many(part)
                cached.update(part)

    out: dict[str, str] = {}
    for n in names:
        out[n] = cached.get(n) or n
    return out


def resolve_product_title_zh_batch(labels: list[str]) -> dict[str, str]:
    """
    商品标题（搜索列表卡、详情页等）俄/英等 → 简中展示名。
    与 charcs / 尺码键名共用表 wb_charc_label_zh：先批量读库，缺失再 DeepSeek 并 upsert。
    返回 {原文: 中文}；无库/API 时未命中项为原文。
    """
    uniq: list[str] = []
    seen: set[str] = set()
    for x in labels:
        s = str(x).strip()[:384] if x is not None else ""
        if s and s not in seen:
            seen.add(s)
            uniq.append(s)
    if not uniq:
        return {}
    try:
        import wb_db
    except ImportError:
        return {u: u for u in uniq}

    cached = wb_db.charc_label_zh_batch_get(uniq)
    missing = [u for u in uniq if u not in cached]
    skip_api = os.environ.get("WB_SKIP_CHARC_DEEPSEEK", "").strip().lower() in (
        "1",
        "true",
        "yes",
    )
    chunk_size = 40
    if missing and not skip_api:
        for i in range(0, len(missing), chunk_size):
            chunk = missing[i : i + chunk_size]
            part = translate_labels_via_deepseek(chunk, mode="product_title")
            if part:
                wb_db.charc_label_zh_upsert_many(part)
                cached.update(part)

    out: dict[str, str] = {}
    for u in uniq:
        out[u] = cached.get(u) or u
    return out


def resolve_warehouse_address_zh_batch(source_keys: list[str]) -> dict[str, str]:
    """
    选品仓 / 网点 address（俄英等）→ 简中：先读 wb_charc_label_zh，缺失则 DeepSeek 写入缓存。
    source_keys 须为已与查表一致的清洗键（每项最长 384，与表 uk_source_label 一致）。
    返回 {原文键: 中文}，仅包含有译文的项（便于 merge 进 zh_map）。
    """
    uniq: list[str] = []
    seen: set[str] = set()
    for x in source_keys:
        s = str(x).strip() if x is not None else ""
        if not s:
            continue
        if len(s) > 384:
            s = s[:384]
        if s not in seen:
            seen.add(s)
            uniq.append(s)
    if not uniq:
        return {}
    try:
        import wb_db
    except ImportError:
        try:
            from wb import wb_db
        except ImportError:
            return {}

    cached = wb_db.charc_label_zh_batch_get(uniq)
    missing = [u for u in uniq if u not in cached]
    skip_api = os.environ.get("WB_SKIP_CHARC_DEEPSEEK", "").strip().lower() in (
        "1",
        "true",
        "yes",
    )
    # 单次 HTTP 内避免串行过多 DeepSeek（例如列表 limit 较大时），余下条下次打开再译
    max_keys = int(os.environ.get("WB_WAREHOUSE_DS_MAX_KEYS", "24") or "24")
    if max_keys < 1:
        max_keys = 24
    if len(missing) > max_keys:
        missing = missing[:max_keys]
    chunk_size = 12
    if missing and not skip_api and get_deepseek_api_key():
        for i in range(0, len(missing), chunk_size):
            chunk = missing[i : i + chunk_size]
            part = translate_labels_via_deepseek(
                chunk, mode="warehouse_address", timeout=90.0
            )
            if part:
                wb_db.charc_label_zh_upsert_many(part)
                cached.update(part)
            else:
                print(
                    f"[charc_translate] warehouse_address DeepSeek 无返回 chunk={i // chunk_size + 1}",
                    flush=True,
                )
    return {
        k: v
        for k, v in cached.items()
        if k in seen and str(v or "").strip()
    }


def extract_size_attr_keys_from_sizes_json(sizes_json: Any) -> list[str]:
    """从 sizes_json 各条对象收集除 price 外的键，去重且保持首次出现顺序。"""
    if not isinstance(sizes_json, list):
        return []
    seen: dict[str, None] = {}
    for row in sizes_json:
        if not isinstance(row, dict):
            continue
        for k in row:
            if k == "price":
                continue
            ks = str(k).strip()
            if ks and ks not in seen:
                seen[ks] = None
    return list(seen.keys())


def resolve_size_attr_display_names(sizes_json: Any) -> dict[str, str]:
    """
    返回 {JSON 键名: 展示中文}；无翻译时展示名等于原文。
    与 charcs 共用 wb_charc_label_zh；缺失时按 size_key 模式调 DeepSeek 并 upsert。
    仅供前端/UI；保存与发布仍以 sizes_json 原键为准。
    """
    keys = extract_size_attr_keys_from_sizes_json(sizes_json)
    if not keys:
        return {}
    try:
        import wb_db
    except ImportError:
        return {k: k for k in keys}

    cached = wb_db.charc_label_zh_batch_get(keys)
    missing = [k for k in keys if k not in cached]
    skip_api = os.environ.get("WB_SKIP_CHARC_DEEPSEEK", "").strip().lower() in (
        "1",
        "true",
        "yes",
    )
    chunk_size = 40
    if missing and not skip_api:
        for i in range(0, len(missing), chunk_size):
            chunk = missing[i : i + chunk_size]
            part = translate_labels_via_deepseek(chunk, mode="size_key")
            if part:
                wb_db.charc_label_zh_upsert_many(part)
                cached.update(part)

    out: dict[str, str] = {}
    for k in keys:
        out[k] = cached.get(k) or k
    return out


def merge_catalog_attrs_with_card_json(cat_attrs: Any, card_json: Any) -> dict:
    """
    将 card.json 的 options / grouped_options 中、catalog_attrs_json 尚未出现的项补入 options，
    便于俄文属性名与 subject-charcs 中文模板对照预填（库内 catalog 常比 basket 卡片缺行）。
    """
    import copy

    ca = cat_attrs
    if isinstance(ca, str) and ca.strip():
        try:
            ca = json.loads(ca)
        except json.JSONDecodeError:
            ca = {}
    base = copy.deepcopy(ca) if isinstance(ca, dict) else {}
    if not isinstance(base, dict):
        base = {}
    if not isinstance(card_json, dict):
        return base
    if not isinstance(base.get("options"), list):
        base["options"] = []
    seen: set[str] = set()
    for o in base["options"]:
        if isinstance(o, dict) and o.get("name") is not None:
            n = str(o["name"]).strip()
            if n:
                seen.add(n)

    def push_from_list(lst: Any) -> None:
        if not isinstance(lst, list):
            return
        for x in lst:
            if not isinstance(x, dict) or x.get("name") is None:
                continue
            n = str(x["name"]).strip()
            if not n or n in seen:
                continue
            seen.add(n)
            entry: dict[str, Any] = {"name": n, "value": x.get("value")}
            for ek, ev in x.items():
                if ek in ("name", "value") or ev is None:
                    continue
                entry.setdefault(ek, ev)
            base["options"].append(entry)

    push_from_list(card_json.get("options"))
    grp = card_json.get("groupedOptions") or card_json.get("grouped_options")
    if isinstance(grp, list):
        for g in grp:
            if isinstance(g, dict):
                push_from_list(g.get("options"))
    return base


def extract_catalog_option_names(catalog_attrs: Any) -> list[str]:
    """从 catalog_attrs_json 收集 options / grouped_options 里的 name，去重保序。"""
    ca = catalog_attrs
    if isinstance(ca, str) and ca.strip():
        try:
            ca = json.loads(ca)
        except json.JSONDecodeError:
            return []
    if not ca or not isinstance(ca, dict):
        return []
    seen: dict[str, None] = {}
    out: list[str] = []

    def add_one(n: Any) -> None:
        s = str(n or "").strip()
        if s and s not in seen:
            seen[s] = None
            out.append(s)

    opts = ca.get("options")
    if isinstance(opts, list):
        for x in opts:
            if isinstance(x, dict) and x.get("name") is not None:
                add_one(x.get("name"))
    grp = ca.get("groupedOptions") or ca.get("grouped_options")
    if isinstance(grp, list):
        for g in grp:
            if isinstance(g, dict) and isinstance(g.get("options"), list):
                for x in g["options"]:
                    if isinstance(x, dict) and x.get("name") is not None:
                        add_one(x.get("name"))
    return out


def resolve_catalog_option_display_names(catalog_attrs: Any) -> dict[str, str]:
    """
    返回 {属性原文(多为俄文): 简中展示名}；无翻译时展示名等于原文。
    与 charcs 共用 wb_charc_label_zh；缺失时按 charc 模式调 DeepSeek 并 upsert。
    仅供前端/UI；不参与发布、保存或与 WB 对齐。
    """
    names = extract_catalog_option_names(catalog_attrs)
    if not names:
        return {}
    try:
        import wb_db
    except ImportError:
        return {n: n for n in names}

    cached = wb_db.charc_label_zh_batch_get(names)
    missing = [n for n in names if n not in cached]
    skip_api = os.environ.get("WB_SKIP_CHARC_DEEPSEEK", "").strip().lower() in (
        "1",
        "true",
        "yes",
    )
    chunk_size = 40
    if missing and not skip_api:
        for i in range(0, len(missing), chunk_size):
            chunk = missing[i : i + chunk_size]
            part = translate_labels_via_deepseek(chunk, mode="charc")
            if part:
                wb_db.charc_label_zh_upsert_many(part)
                cached.update(part)

    out: dict[str, str] = {}
    for n in names:
        out[n] = cached.get(n) or n
    return out


def translate_wb_brand_names_via_deepseek(
    labels: list[str], *, timeout: float = 75.0
) -> dict[str, tuple[str, str]]:
    """
    WB 类目下品牌官方名 → (简中展示, 俄文侧展示)。
    模型输出 JSON：{"zh": [...], "ru": [...]}，与 labels 等长。
    """
    api_key = get_deepseek_api_key()
    if not labels or not api_key:
        return {}
    user_payload = json.dumps({"labels": labels}, ensure_ascii=False)
    system = (
        "你是 Wildberries 跨境电商助手。用户发送 JSON：{\"labels\":[品牌官方名称,...]}，"
        "每条可能为拉丁字母、西里尔文或其它符号。"
        "你必须只输出一个 JSON 对象，不要 markdown，不要其它文字："
        "{\"zh\":[与 labels 完全等长的简体中文简短名称数组],"
        "\"ru\":[与 labels 完全等长的俄语市场展示用名称数组]}。"
        "zh：自然简中，知名品牌用通行中文或音译；不要编造品类。"
        "ru：俄国消费者常见写法；若原名已是西里尔文且合适可沿用；"
        "若为国际拉丁品牌且俄国亦常用拉丁，ru 可与原文一致。"
    )
    body = {
        "model": "deepseek-chat",
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user_payload},
        ],
        "temperature": 0.2,
    }
    data = json.dumps(body, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        "https://api.deepseek.com/v1/chat/completions",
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
        print(f"[charc_translate] DeepSeek 品牌翻译失败: {e}", flush=True)
        return {}
    try:
        root = json.loads(raw)
    except json.JSONDecodeError:
        print("[charc_translate] DeepSeek 品牌响应非 JSON", flush=True)
        return {}
    choices = root.get("choices")
    if not isinstance(choices, list) or not choices:
        return {}
    msg = choices[0].get("message") or {}
    content = msg.get("content")
    if not isinstance(content, str):
        return {}
    obj = _strip_json_fence(content)
    try:
        parsed = json.loads(obj)
    except json.JSONDecodeError:
        print("[charc_translate] DeepSeek 品牌 content 解析失败", flush=True)
        return {}
    if not isinstance(parsed, dict):
        return {}
    zh_list = parsed.get("zh")
    ru_list = parsed.get("ru")
    if not isinstance(zh_list, list) or not isinstance(ru_list, list):
        return {}
    if len(zh_list) != len(labels) or len(ru_list) != len(labels):
        print(
            "[charc_translate] 品牌 zh/ru 长度不符",
            flush=True,
        )
        return {}
    out: dict[str, tuple[str, str]] = {}
    for src, zh, ru in zip(labels, zh_list, ru_list):
        s = str(src).strip()
        z = str(zh).strip() if zh is not None else ""
        r = str(ru).strip() if ru is not None else ""
        if s and z:
            if not r:
                r = s
            out[s] = (z, r)
    return out
