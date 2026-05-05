# -*- coding: utf-8 -*-
"""
拉取 Wildberries 官方 Content API 全量类目树（GET /content/v2/object/all），
可选将俄文名称机翻为简体中文，生成本地 JSON 库。

用法（在 wb 目录下）:
  python fetch_wb_subject_catalog.py
  python fetch_wb_subject_catalog.py --full-tree --http-sleep 0.15
  # 全树写入新目录（含 parent_id 与 parent_index.json 父子索引）:
  python fetch_wb_subject_catalog.py --full-tree --http-sleep 0.15 --out wb_subject_catalog_full_tree
  python fetch_wb_subject_catalog.py --translate --delay 0.35
  python fetch_wb_subject_catalog.py --translate-only --out wb_subject_catalog_out3 --delay 0.35
  # DeepSeek 并发机翻（密钥用环境变量 DEEPSEEK_API_KEY 或 wb_config.json 的 deepseek_api_key）:
  set DEEPSEEK_API_KEY=sk-xxxx
  python fetch_wb_subject_catalog.py --translate-only --catalog wb_subject_catalog_with_parent_v2/wb_subject_catalog.json --out wb_subject_catalog_zh --translator deepseek --deepseek-workers 8
  # 父类目 id：若 object/all 条目中带父字段会写入 parent_id；否则用采集表合并：
  python enrich_catalog_parent.py --probe-object-all
  python enrich_catalog_parent.py --catalog wb_subject_catalog_out3/wb_subject_catalog.json --from-mysql

默认 --root-only：只拉「根级」分页（通常已含全部可发布 subjectId），请求量少、不易被服务端掐断。
需要真正树形时再使用 --full-tree（慢且易触发限流）。

Token: 环境变量 WB_API_TOKEN，或 wb_config.json 的 api_token（与项目 config 一致）。

说明:
  - Google 机翻依赖 deep-translator；DeepSeek 用官方 API（urllib，无需额外 pip）。
  - 切勿把 API 密钥提交到 Git；优先用环境变量。
  - 可与 subject_id_zh.json 合并：subject_id_zh_auto.json 中同 id 可覆盖或手工合并。
"""
from __future__ import annotations

import argparse
import concurrent.futures
import json
import random
import os
import sys
import threading
import time
import urllib.error
import urllib.request
from collections import deque

# 保证可导入同目录 wb_api、config
_SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)

import wb_api  # noqa: E402


def _get_token() -> str:
    t = (os.environ.get("WB_API_TOKEN") or "").strip()
    if t:
        return t
    try:
        from config import get_api_token

        return (get_api_token() or "").strip()
    except ImportError:
        return ""


def _get_deepseek_api_key() -> str:
    """
    DeepSeek API Key 读取顺序：
    1) 环境变量 DEEPSEEK_API_KEY
    2) wb_config.json 的 deepseek_api_key（可直接把 sk-… 填进该字段）
    """
    k = (os.environ.get("DEEPSEEK_API_KEY") or "").strip()
    if k:
        return k
    cfg = os.path.join(_SCRIPT_DIR, "wb_config.json")
    if os.path.isfile(cfg):
        try:
            with open(cfg, "r", encoding="utf-8") as f:
                o = json.load(f)
            if isinstance(o, dict):
                k = (o.get("deepseek_api_key") or "").strip()
                if k:
                    return k
        except Exception:
            pass
    return ""


DEEPSEEK_CHAT_URL = "https://api.deepseek.com/v1/chat/completions"


def _fetch_page(token: str, parent_id: int | None, limit: int, offset: int):
    return wb_api.content_object_all(
        token, parent_id=parent_id, limit=limit, offset=offset
    )


def _fetch_page_retry(
    token: str,
    parent_id: int | None,
    limit: int,
    offset: int,
    *,
    max_retries: int = 8,
    base_sleep: float = 2.0,
) -> dict:
    """带重试的 object/all，应对 Remote end closed connection / 限流。"""
    last_err = ""
    for attempt in range(max_retries):
        try:
            r = _fetch_page(token, parent_id, limit, offset)
            if r.get("success"):
                return r
            last_err = r.get("error") or "success=false"
        except Exception as e:
            last_err = str(e)
        if attempt + 1 >= max_retries:
            break
        sleep_s = min(60.0, base_sleep * (1.35**attempt))
        print(
            f"  [重试 {attempt + 1}/{max_retries}] {last_err[:160]} → {sleep_s:.1f}s 后重试",
            flush=True,
        )
        time.sleep(sleep_s)
    raise RuntimeError(last_err or "object/all 失败")


def fetch_all_nodes(
    token: str,
    *,
    page_limit: int = 1000,
    max_nodes: int | None = None,
    on_progress=None,
    root_only: bool = True,
    http_sleep: float = 0.0,
) -> dict[int, dict]:
    """
    拉取节点。root_only=True 时只请求 parent=null 的分页（适合建 subjectId 库）。
    root_only=False 时 BFS 每个节点拉子级（请求量极大，易触发断连）。
    返回 id -> {id, parent_id, name_ru}
    """
    nodes: dict[int, dict] = {}
    expanded: set = set()
    # 每个 id 只入队一次，避免同一 subject 被重复 append 导致队列爆炸、长时间「没反应」
    enqueued: set[int] = set()
    q: deque[int | None] = deque([None])
    page_limit = max(1, min(1000, int(page_limit)))
    expanded_parent_count = 0
    http_calls = 0
    t0 = time.monotonic()
    last_hb = t0

    def mark_expanded(pid: int | None) -> None:
        expanded.add("__root__" if pid is None else int(pid))

    def is_expanded(pid: int | None) -> bool:
        return ("__root__" if pid is None else int(pid)) in expanded

    while q:
        pid = q.popleft()
        if is_expanded(pid):
            continue
        mark_expanded(pid)
        expanded_parent_count += 1
        offset = 0
        while True:
            r = _fetch_page_retry(token, pid, page_limit, offset)
            http_calls += 1
            now = time.monotonic()
            # 根节点会连续分页很多次；后面还有约「节点数」次子请求，原先每 100 个父级才打一行会像卡住
            if (
                http_calls <= 3
                or http_calls % 35 == 0
                or (now - last_hb) >= 12.0
            ):
                last_hb = now
                ptag = "root" if pid is None else str(pid)
                print(
                    f"  …HTTP×{http_calls} 第{expanded_parent_count}个父级({ptag}) "
                    f"本页offset={offset} 已收录{len(nodes)} 待展开队列{len(q)} "
                    f"累计{int(now - t0)}s",
                    flush=True,
                )
            chunk = r.get("data") or []
            if not chunk:
                break
            for it in chunk:
                if not isinstance(it, dict):
                    continue
                sid = wb_api._object_item_subject_id(it)
                if sid is None:
                    continue
                name = wb_api._object_item_subject_name(it) or ""
                api_parent = wb_api._object_item_parent_id(it)
                parent_name_ru = wb_api._object_item_parent_name(it) or ""
                # 优先使用接口条目中自带的父 id；否则用本次请求的 parent（BFS 上下文）
                eff_parent = api_parent if api_parent is not None else pid
                if sid not in nodes:
                    nodes[sid] = {
                        "id": sid,
                        "parent_id": eff_parent,
                        "name_ru": name,
                        "parent_name_ru": parent_name_ru,
                    }
                    if on_progress:
                        on_progress(len(nodes), sid, name[:40])
                    if max_nodes is not None and len(nodes) >= max_nodes:
                        return nodes
                else:
                    # 已有节点（少见）：若原为根占位且接口补了父 id，则回填
                    if (
                        nodes[sid].get("parent_id") is None
                        and api_parent is not None
                    ):
                        nodes[sid]["parent_id"] = api_parent
                if sid not in enqueued:
                    enqueued.add(sid)
                    if not root_only:
                        q.append(sid)
            if len(chunk) < page_limit:
                break
            offset += page_limit
            if http_sleep > 0:
                time.sleep(http_sleep)
    return nodes


def _unique_ru_strings(nodes: dict[int, dict]) -> list[str]:
    """去重收集需机翻的俄文串：类目名 + 父类目名（parent_name_ru）。"""
    seen: set[str] = set()
    out: list[str] = []
    for n in nodes.values():
        for key in ("name_ru", "parent_name_ru"):
            s = (n.get(key) or "").strip()
            if s and s not in seen:
                seen.add(s)
                out.append(s)
    return out


def translate_ru_to_zh(
    texts: list[str],
    *,
    delay_sec: float = 0.3,
    batch_size: int = 1,
) -> dict[str, str]:
    try:
        from deep_translator import GoogleTranslator
    except ImportError as e:
        raise SystemExit(
            "需要安装 deep-translator 才能机翻: pip install deep-translator\n"
            f"原始错误: {e}"
        ) from e
    translator = GoogleTranslator(source="ru", target="zh-CN")
    ru_to_zh: dict[str, str] = {}
    total = len(texts)
    for i, text in enumerate(texts):
        # 每条网络翻译可能要数秒～数十秒；必须在「发起请求前」打一行，否则会长时间停在 1/total
        preview = (text[:40] + "…") if len(text) > 40 else text
        print(f"  [{i + 1}/{total}] 请求中… {preview}", flush=True)
        try:
            zh = translator.translate(text)
            ru_to_zh[text] = (zh or "").strip() or text
        except Exception as ex:
            print(f"      [失败] {ex}", flush=True)
            ru_to_zh[text] = text
        if delay_sec > 0 and (i + 1) % batch_size == 0:
            time.sleep(delay_sec)
    return ru_to_zh


def _deepseek_translate_one(
    api_key: str,
    text: str,
    *,
    model: str,
    timeout: float,
    max_retries: int = 4,
) -> str:
    """单条俄→简中，失败返回原文。"""
    body = {
        "model": model,
        "messages": [
            {
                "role": "system",
                "content": (
                    "你是电商类目与商品属性翻译。将用户给出的俄语文本翻译为简体中文，"
                    "简洁准确；只输出译文，不要引号、说明或多余换行。"
                ),
            },
            {"role": "user", "content": text},
        ],
        "temperature": 0.15,
        "max_tokens": 512,
    }
    data = json.dumps(body, ensure_ascii=False).encode("utf-8")
    last_err = ""
    for attempt in range(max_retries):
        req = urllib.request.Request(
            DEEPSEEK_CHAT_URL,
            data=data,
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = json.loads(resp.read().decode("utf-8"))
            choices = raw.get("choices") or []
            if not choices:
                return text
            msg = choices[0].get("message") or {}
            out = (msg.get("content") or "").strip()
            return out or text
        except urllib.error.HTTPError as e:
            try:
                last_err = e.read().decode("utf-8", errors="replace")[:400]
            except Exception:
                last_err = str(e)
            if e.code in (429, 503) and attempt + 1 < max_retries:
                time.sleep(min(30.0, 2.0 * (2**attempt)))
                continue
            print(f"      [DeepSeek HTTP {e.code}] {text[:40]}… {last_err[:120]}", flush=True)
            return text
        except Exception as e:
            last_err = str(e)
            if attempt + 1 < max_retries:
                time.sleep(min(15.0, 1.0 * (attempt + 1)))
                continue
            print(f"      [DeepSeek] {text[:40]}… {last_err[:120]}", flush=True)
            return text
    return text


def translate_ru_to_zh_deepseek(
    texts: list[str],
    api_key: str,
    *,
    workers: int = 6,
    model: str = "deepseek-chat",
    timeout: float = 90.0,
    stagger_sec: float = 0.0,
) -> dict[str, str]:
    """
    使用 DeepSeek Chat API 多线程批量俄→简中。
    workers：并发数（建议 4～12，过大易 429）。
    stagger_sec：每条任务开始前随机休眠上限，用于轻微打散请求。
    """
    if not api_key:
        raise SystemExit("DeepSeek API Key 为空")
    workers = max(1, min(32, int(workers)))
    ru_to_zh: dict[str, str] = {}
    lock = threading.Lock()
    done = [0]
    total = len(texts)

    def work(ru: str) -> tuple[str, str]:
        if stagger_sec > 0:
            time.sleep(random.uniform(0, stagger_sec))
        zh = _deepseek_translate_one(
            api_key, ru, model=model, timeout=timeout
        )
        with lock:
            done[0] += 1
            c = done[0]
            if c <= 3 or c % 50 == 0 or c == total:
                preview = (ru[:36] + "…") if len(ru) > 36 else ru
                print(f"  [DeepSeek {c}/{total}] {preview}", flush=True)
        return ru, (zh or "").strip() or ru

    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as ex:
        futures = [ex.submit(work, t) for t in texts]
        for fut in concurrent.futures.as_completed(futures):
            ru, zh = fut.result()
            ru_to_zh[ru] = zh
    return ru_to_zh


def _apply_translations_to_nodes(nodes: dict[int, dict], ru_to_zh: dict[str, str]) -> None:
    for n in nodes.values():
        ru = (n.get("name_ru") or "").strip()
        n["name_zh"] = ru_to_zh.get(ru, ru)
        pru = (n.get("parent_name_ru") or "").strip()
        if pru:
            n["parent_name_zh"] = ru_to_zh.get(pru, pru)


def _run_translator(uniq: list[str], args: argparse.Namespace) -> dict[str, str]:
    if args.translator == "deepseek":
        key = _get_deepseek_api_key()
        if not key:
            raise SystemExit(
                "使用 DeepSeek 请设置环境变量 DEEPSEEK_API_KEY，"
                "或在 wb_config.json 中配置 deepseek_api_key（勿提交密钥到 Git）"
            )
        print(
            f"[translate] DeepSeek workers={args.deepseek_workers} model={args.deepseek_model}",
            flush=True,
        )
        return translate_ru_to_zh_deepseek(
            uniq,
            key,
            workers=args.deepseek_workers,
            model=args.deepseek_model,
            timeout=args.deepseek_timeout,
            stagger_sec=args.deepseek_stagger,
        )
    print("[translate] Google（deep-translator）", flush=True)
    return translate_ru_to_zh(uniq, delay_sec=args.delay)


def _dict_from_catalog_json(data: dict) -> dict[int, dict]:
    nodes_list = data.get("nodes")
    if not isinstance(nodes_list, list):
        raise ValueError("JSON 缺少 nodes 数组")
    out: dict[int, dict] = {}
    for n in nodes_list:
        if not isinstance(n, dict) or "id" not in n:
            continue
        try:
            oid = int(n["id"])
        except (TypeError, ValueError):
            continue
        out[oid] = dict(n)
    return out


def write_parent_index(out_dir: str, nodes: dict[int, dict]) -> None:
    """
    写入 parent_index.json：便于直接查看父子关系，无需自己遍历 nodes。
    - roots: parent_id 为 null 的类目 id（通常为一级）
    - children_by_parent_id: 键为父类目 id（字符串），值为该父下直接子类目 id 列表（已排序）
    """
    roots: list[int] = []
    by_parent: dict[str, list[int]] = {}
    for n in nodes.values():
        nid = n["id"]
        pid = n.get("parent_id")
        if pid is None:
            roots.append(nid)
        else:
            k = str(int(pid))
            by_parent.setdefault(k, []).append(nid)
    for k in by_parent:
        by_parent[k].sort()
    roots.sort()
    path = os.path.join(out_dir, "parent_index.json")
    payload = {
        "description": "roots=无父节点；children_by_parent_id[父id]=直接子节点 id；名称见 wb_subject_catalog.json",
        "root_count": len(roots),
        "parents_with_children_count": len(by_parent),
        "roots": roots,
        "children_by_parent_id": dict(
            sorted(by_parent.items(), key=lambda x: int(x[0]))
        ),
    }
    with open(path, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    print(f"[write] {path}", flush=True)


def write_catalog_outputs(
    out_dir: str,
    nodes: dict[int, dict],
    *,
    fetch_mode: str,
    translated: bool,
) -> None:
    """写入 wb_subject_catalog.json、subject_id_zh_auto.json 或 subject_id_name_ru.json、README。"""
    os.makedirs(out_dir, exist_ok=True)
    catalog_path = os.path.join(out_dir, "wb_subject_catalog.json")
    root_only = fetch_mode == "root_only"
    payload = {
        "source": "content-api.wildberries.ru/content/v2/object/all",
        "fetch_mode": "root_only" if root_only else "full_tree",
        "node_count": len(nodes),
        "nodes": sorted(nodes.values(), key=lambda x: x["id"]),
    }
    if translated:
        payload["translated"] = True
    with open(catalog_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    print(f"[write] {catalog_path}", flush=True)

    write_parent_index(out_dir, nodes)

    zh_map = {
        str(n["id"]): (
            (n.get("name_zh") or "").strip() or (n.get("name_ru") or "")
        )
        for n in nodes.values()
    }
    # 父类目 id 若未作为独立节点出现，用子节点上的 parent_name_zh 补一条（便于 id→中文）
    if translated:
        for n in nodes.values():
            pid = n.get("parent_id")
            if pid is None:
                continue
            k = str(int(pid))
            if k in zh_map:
                continue
            pzh = (n.get("parent_name_zh") or "").strip()
            if pzh:
                zh_map[k] = pzh
    zh_map_path = os.path.join(
        out_dir,
        "subject_id_zh_auto.json" if translated else "subject_id_name_ru.json",
    )
    with open(zh_map_path, "w", encoding="utf-8") as f:
        json.dump(zh_map, f, ensure_ascii=False, indent=2)
    print(f"[write] {zh_map_path}", flush=True)

    readme = os.path.join(out_dir, "README.txt")
    with open(readme, "w", encoding="utf-8") as f:
        f.write(
            "wb_subject_catalog.json: id, parent_id, name_ru/name_zh, parent_name_ru/parent_name_zh（机翻后）\n"
            "parent_index.json: roots + children_by_parent_id（父子 id 索引，名称仍以 catalog 为准）\n"
            "subject_id_zh_auto.json: id -> 中文（机翻）\n"
            "subject_id_name_ru.json: id -> 俄文\n"
            "可与项目 wb/subject_id_zh.json 合并（手工表优先覆盖同 id）。\n"
        )


def main() -> None:
    ap = argparse.ArgumentParser(description="拉取 WB object/all 全类目并可选机翻中文")
    ap.add_argument(
        "--out",
        default=os.path.join(_SCRIPT_DIR, "wb_subject_catalog_out"),
        help="输出目录（将写入多个 json）",
    )
    ap.add_argument(
        "--translate",
        action="store_true",
        help="是否将俄文机译为简体中文（Google 需 pip install deep-translator；DeepSeek 见 --translator）",
    )
    ap.add_argument(
        "--translator",
        choices=("google", "deepseek"),
        default="google",
        help="机翻引擎：google=deep-translator；deepseek=DeepSeek API 多线程（密钥见 DEEPSEEK_API_KEY）",
    )
    ap.add_argument(
        "--deepseek-workers",
        type=int,
        default=8,
        help="DeepSeek 并发线程数（建议 4～12，过大易 429）",
    )
    ap.add_argument(
        "--deepseek-model",
        default="deepseek-chat",
        help="DeepSeek 模型名，如 deepseek-chat",
    )
    ap.add_argument(
        "--deepseek-timeout",
        type=float,
        default=90.0,
        help="DeepSeek 单次请求超时秒数",
    )
    ap.add_argument(
        "--deepseek-stagger",
        type=float,
        default=0.05,
        help="DeepSeek 每条任务随机休眠 0～N 秒，减轻突发",
    )
    ap.add_argument(
        "--delay",
        type=float,
        default=0.35,
        help="Google 机翻每条间隔秒数，降低限流风险",
    )
    ap.add_argument(
        "--max-nodes",
        type=int,
        default=None,
        help="仅调试用：最多收录节点数后停止",
    )
    ap.add_argument(
        "--full-tree",
        action="store_true",
        help="递归拉每个 subject 的子类目（请求量极大、易断连）；默认仅根级分页",
    )
    ap.add_argument(
        "--http-sleep",
        type=float,
        default=0.06,
        help="每次 object/all 成功后的休眠秒数，减轻限流/断连（可加大到 0.15～0.3）",
    )
    ap.add_argument(
        "--translate-only",
        action="store_true",
        help="不调用 WB，只读取已有 wb_subject_catalog.json 机翻俄文→中文并写回",
    )
    ap.add_argument(
        "--catalog",
        default=None,
        help="translate-only 时指定 catalog 路径；默认 <out>/wb_subject_catalog.json",
    )
    args = ap.parse_args()
    out_dir = os.path.abspath(args.out)
    os.makedirs(out_dir, exist_ok=True)

    if args.translate_only:
        catalog_in = (
            os.path.abspath(args.catalog)
            if args.catalog
            else os.path.join(out_dir, "wb_subject_catalog.json")
        )
        if not os.path.isfile(catalog_in):
            raise SystemExit(f"找不到 catalog：{catalog_in}")
        print(f"[translate-only] 读取 {catalog_in}", flush=True)
        with open(catalog_in, "r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            raise SystemExit("catalog JSON 格式错误")
        try:
            nodes = _dict_from_catalog_json(data)
        except ValueError as e:
            raise SystemExit(str(e)) from e
        fetch_mode = str(data.get("fetch_mode") or "root_only")
        uniq = _unique_ru_strings(nodes)
        print(f"[translate] 去重后待翻译俄文条数: {len(uniq)}", flush=True)
        if args.translator == "google":
            print(
                f"  （Google 粗估 ~{len(uniq) * max(0.2, args.delay) / 60:.0f} 分钟）",
                flush=True,
            )
        else:
            w = max(1, args.deepseek_workers)
            print(
                f"  （DeepSeek 并发={w}，耗时视限流；粗估 ~{len(uniq) * 2.5 / w / 60:.0f} 分钟量级）",
                flush=True,
            )
        ru_to_zh = _run_translator(uniq, args)
        _apply_translations_to_nodes(nodes, ru_to_zh)
        write_catalog_outputs(
            out_dir, nodes, fetch_mode=fetch_mode, translated=True
        )
        print("[done]", flush=True)
        return

    token = _get_token()
    if not token:
        raise SystemExit("未找到 Token：请设置 WB_API_TOKEN 或配置 wb_config.json 的 api_token")

    root_only = not args.full_tree
    print(
        "[fetch] 开始拉取 object/all（"
        + ("仅根级分页" if root_only else "完整递归树")
        + f"，http-sleep={args.http_sleep}s）…",
        flush=True,
    )

    def prog(n, sid, name_preview):
        if n % 200 == 0 or n <= 5:
            print(f"  …已收录 {n} 个节点 (示例 id={sid} {name_preview})", flush=True)

    nodes = fetch_all_nodes(
        token,
        max_nodes=args.max_nodes,
        on_progress=prog,
        root_only=root_only,
        http_sleep=max(0.0, float(args.http_sleep)),
    )
    print(f"[fetch] 完成，共 {len(nodes)} 条节点", flush=True)

    fetch_mode = "root_only" if root_only else "full_tree"
    translated = False
    if args.translate:
        uniq = _unique_ru_strings(nodes)
        print(f"[translate] 去重后待翻译俄文条数: {len(uniq)}", flush=True)
        ru_to_zh = _run_translator(uniq, args)
        _apply_translations_to_nodes(nodes, ru_to_zh)
        translated = True

    write_catalog_outputs(
        out_dir, nodes, fetch_mode=fetch_mode, translated=translated
    )
    print("[done]", flush=True)


if __name__ == "__main__":
    main()
