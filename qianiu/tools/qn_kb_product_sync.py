"""把千牛在售商品同步到 FastGPT KB,按"用户拖拽=自动绑定"机制分文件夹存。

设计:
  - 新商品默认进 default_folder(qn_kb_product_categories.json)
  - 你 UI 把商品文件拖到其他 folder → sync 启动时自动捕获位置存进 bindings
  - 下次同步:有绑定 → 进绑定 folder;无绑定 → 默认 folder
  - 商品下架 / 你删文件 → 自动清绑定

文件:
  qn_kb_product_categories.json  —— 你改(只填 default_folder 一项)
  qn_kb_product_bindings.json    —— sync 自动管理,**别手改**

[auto] 前缀文件:全权由 sync 管理(全量 wipe + rebuild)
你手写的 [user] 前缀 / 普通文件:**永不被动**

调用:
    from qn_kb_product_sync import sync_products
    stats = sync_products(cookie_text)

CLI:
    python tools/qn_kb_product_sync.py --cookie "<cookie text>"
    python tools/qn_kb_product_sync.py --cookie-file path/to/cookie.txt --max-pages 5
    # 不传 --cookie 时从 data/qn_sidebar_qt.json 默认店读
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import qn_fastgpt_admin as adm
from qn_taobao_products import list_on_sale

# 远端默认是生产 FastGPT
os.environ.setdefault("FASTGPT_BASE", "https://kf.tejiaapi.com")
DATASET_ID    = adm.DEFAULT_DATASET
AUTO_PREFIX   = "[auto] "
CATEGORIES_JSON = HERE / "qn_kb_product_categories.json"
BINDINGS_JSON   = HERE / "qn_kb_product_bindings.json"
EXTRAS_JSON     = HERE / "qn_kb_product_extras.json"

# 一个商品 collection 文件名最多多长(FastGPT 限制 + 太长 UI 看不下去)
MAX_NAME_LEN = 60

# 用户自定义问题保护标签(sync 不动这之间的内容)
CUSTOM_TAG_OPEN  = "<自定义问题>"
CUSTOM_TAG_CLOSE = "<自定义问题/>"


# ============== 配置 / 绑定 文件 ==============

def _load_categories_config() -> dict:
    """读完整 categories.json,带兼容兜底。"""
    if not CATEGORIES_JSON.exists():
        return {"default_folder": "未分类商品", "folder_attributes": {}}
    try:
        return json.loads(CATEGORIES_JSON.read_text(encoding="utf-8"))
    except Exception:
        return {"default_folder": "未分类商品", "folder_attributes": {}}


def load_default_folder() -> str:
    return _load_categories_config().get("default_folder", "未分类商品")


def load_folder_attributes() -> dict:
    """{folder_name: {属性 key: 属性 value, ...}} — 用于注入和总览表。"""
    return _load_categories_config().get("folder_attributes", {}) or {}


def load_bindings() -> dict:
    """读 bindings.json:{item_id: folder_name}。无文件 / 损坏 → 空 dict。"""
    if not BINDINGS_JSON.exists():
        return {}
    try:
        return json.loads(BINDINGS_JSON.read_text(encoding="utf-8"))
    except Exception:
        return {}


def save_bindings(b: dict) -> None:
    """覆盖式写 bindings.json。"""
    BINDINGS_JSON.write_text(
        json.dumps(b, ensure_ascii=False, indent=2, sort_keys=True),
        encoding="utf-8"
    )


def load_extras() -> dict:
    """读 extras.json:{item_id: custom_block_text}(标签内的内容,不含标签本身)。
    自动过滤占位字符串(老版 bug 留下的污染)。
    """
    if not EXTRAS_JSON.exists(): return {}
    try:
        d = json.loads(EXTRAS_JSON.read_text(encoding="utf-8"))
    except Exception:
        return {}
    # 过滤含占位指纹的条目
    cleaned = {}
    for k, v in d.items():
        if not isinstance(v, str) or not v.strip(): continue
        if any(fp in v for fp in PLACEHOLDER_FINGERPRINTS): continue
        cleaned[k] = v
    return cleaned


def save_extras(e: dict) -> None:
    EXTRAS_JSON.write_text(
        json.dumps(e, ensure_ascii=False, indent=2, sort_keys=True),
        encoding="utf-8"
    )


# 占位指纹:内容含这些字符串就算"未编辑过的占位",不当用户自定义保留
PLACEHOLDER_FINGERPRINTS = (
    "在这两个标签之间编辑商品自定义问题",
    "问:这个怎么使用",        # 模板示例
    "答:直接登录使用",        # 模板示例
)


def extract_custom_block(text: str) -> str:
    """从含标签的文本里抽出 <自定义问题>...<自定义问题/> 之间的内容。
    返回:用户真实编辑的内容(不含标签);未编辑(占位)或不闭合 → 空字符串。
    """
    if not text: return ""
    i = text.find(CUSTOM_TAG_OPEN)
    if i < 0: return ""
    j = text.find(CUSTOM_TAG_CLOSE, i + len(CUSTOM_TAG_OPEN))
    if j < 0: return ""
    inner = text[i + len(CUSTOM_TAG_OPEN):j].strip("\n").strip()
    if not inner: return ""
    # 占位识别:含任一占位指纹 → 视为未编辑,丢弃
    for fp in PLACEHOLDER_FINGERPRINTS:
        if fp in inner:
            return ""
    return inner


def extract_item_id_from_name(name: str) -> str | None:
    """从 collection name 抽商品 ID。
    格式: '[auto] <item_id> - <title>'
    返回 item_id 或 None(非 [auto] 文件)
    """
    if not name or not name.startswith(AUTO_PREFIX):
        return None
    rest = name[len(AUTO_PREFIX):]   # "<item_id> - <title>"
    if " - " not in rest:
        return None
    iid = rest.split(" - ", 1)[0].strip()
    return iid or None


def scan_current_bindings(dataset_id: str = DATASET_ID) -> dict:
    """遍历所有 folder,把现存的 [auto] 文件位置记录成 bindings。
    {item_id: folder_name}。根级文件忽略(只算 folder 内的)。
    """
    bindings: dict[str, str] = {}
    all_items = adm.list_collections_recursive(dataset_id)
    # 先建 _id → name 索引(给 parentId 反查用)
    folder_name_by_id = {it["_id"]: it["name"] for it in all_items
                          if it.get("type") == "folder"}
    for it in all_items:
        if it.get("type") != "file": continue
        name = it.get("name", "")
        iid = extract_item_id_from_name(name)
        if not iid: continue
        parent_id = it.get("parentId")
        if not parent_id: continue   # 根级 [auto] 文件,不进 bindings
        folder_name = folder_name_by_id.get(parent_id)
        if folder_name:
            bindings[iid] = folder_name
    return bindings


# ============== 商品文本格式化 ==============

def _safe_filename(s: str) -> str:
    """去掉 windows / FastGPT 不喜欢的字符。"""
    s = re.sub(r'[\\/:*?"<>|\n\r\t]', " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s


def make_collection_name(item_id: str, title: str) -> str:
    """[auto] <item_id> - <title 截短>(FastGPT 自己会加 .txt 后缀,我们不加,免重复)"""
    title = _safe_filename(title)
    base = f"{AUTO_PREFIX}{item_id} - {title}"
    if len(base) > MAX_NAME_LEN:
        base = base[:MAX_NAME_LEN].rstrip()
    return base


def format_product_text(p: dict, *,
                         folder_name: str = "",
                         folder_attrs: dict | None = None) -> str:
    """把商品 dict 渲染成 KB 文本(markdown 类风格,bge-m3 友好)。

    folder_name + folder_attrs:把"分类 + 网络要求 / 适用人群"等显式字段
    注入到 chunk 内,让 bge-m3 检索时能命中分类相关查询,且让 DeepSeek
    清楚区分"国内直登 vs 海外版需翻墙"等矛盾属性。
    """
    iid    = p.get("item_id", "")
    title  = p.get("title", "")
    price  = p.get("price", "")
    stock  = p.get("stock", "")
    url    = p.get("url") or f"https://item.taobao.com/item.htm?id={iid}"
    skus   = p.get("skus") or []

    lines = [
        f"# 商品 {title}",
        "",
        f"**商品 ID**: {iid}",
        f"**标题**: {title}",
    ]
    if folder_name:
        lines.append(f"**分类**: {folder_name}")
    if folder_attrs:
        for k, v in folder_attrs.items():
            if k.startswith("_"): continue   # 注释字段跳过
            lines.append(f"**{k}**: {v}")
    lines.extend([
        f"**价格**: ¥{price}",
        f"**库存**: {stock}",
        f"**链接**: {url}",
    ])
    if skus:
        lines.append("")
        lines.append("**SKU 规格**:")
        for sku in skus[:30]:   # 太多 SKU 截 30
            if isinstance(sku, dict):
                sname  = sku.get("name") or sku.get("text") or ""
                sprice = sku.get("price") or ""
                sstock = sku.get("stock") or ""
                lines.append(f"- {sname} | ¥{sprice} | 库存 {sstock}")
            else:
                # 字符串类型的 sku(简单格式)
                lines.append(f"- {sku}")

    lines.append("")
    lines.append("**回复约定**: 推荐本商品时,末尾必带")
    lines.append(f"`[ACTION:invite_order:item={iid},sku=<SKU名>]`")
    return "\n".join(lines)


def _build_catalog_text(catalog_by_folder: dict, folder_attrs_map: dict) -> str:
    """生成全店「商品属性表」文本 — 给 DeepSeek 一个"全局对照表"参考。

    格式按 folder 分组,每组列出该分类的属性 + 商品 ID + 标题,
    bge-m3 检索"国内直登"等分类型查询时容易命中,DeepSeek 答客户时
    能跨产品对比属性(防张冠李戴)。
    """
    parts = ["# 全店商品属性总览(自动生成,sync 时刷新)", ""]
    for folder_name in sorted(catalog_by_folder.keys()):
        items = catalog_by_folder[folder_name]
        attrs = folder_attrs_map.get(folder_name, {}) or {}
        parts.append(f"## 📁 {folder_name} ({len(items)} 件)")
        # 属性
        if attrs:
            parts.append("")
            parts.append("**本分类属性**:")
            for k, v in attrs.items():
                if k.startswith("_"): continue
                parts.append(f"- {k}: {v}")
        # 商品列表
        parts.append("")
        parts.append("**商品列表**:")
        for iid, title in sorted(items):
            parts.append(f"- ID `{iid}` — {title}")
        parts.append("")
        parts.append("---")
        parts.append("")
    parts.append("## 使用说明(给 AI 看)")
    parts.append("")
    parts.append("- 买家提到某商品 ID 或商品名,先在上表找到它属于哪个分类")
    parts.append("- 该分类下的属性(如『网络要求』『适用人群』)就是该商品的属性")
    parts.append("- 不同分类的属性可能矛盾(如国内直登 vs 海外版),严格按 ID 对应,不要混淆")
    return "\n".join(parts)


def build_full_text(p: dict, custom_block: str = "",
                     folder_name: str = "",
                     folder_attrs: dict | None = None) -> str:
    """生成完整 [auto] 文件内容 = 基本信息(含分类属性)+ <自定义问题> 标签段。"""
    base = format_product_text(p, folder_name=folder_name, folder_attrs=folder_attrs)
    cb = (custom_block or "").strip("\n")
    if cb:
        block = f"{CUSTOM_TAG_OPEN}\n{cb}\n{CUSTOM_TAG_CLOSE}"
    else:
        # 占位提示用 ">" 引用符号(不会被 FastGPT 当作标题切成独立索引)
        block = (f"{CUSTOM_TAG_OPEN}\n"
                 f"> 在这两个标签之间编辑商品自定义问题(sync 时不会被覆盖)\n"
                 f"> 例如:问:这个怎么使用 / 答:直接登录使用\n"
                 f"{CUSTOM_TAG_CLOSE}")
    return base + "\n\n" + block


# ============== 商品全量拉取(分页) ==============

def fetch_all_products(cookie_text: str, *, max_pages: int = 50,
                        page_size: int = 50) -> list[dict]:
    """循环分页拉取所有 on_sale 商品,直到没有更多。"""
    all_items = []
    seen_ids = set()
    for page in range(1, max_pages + 1):
        r = list_on_sale(cookie_text, page=page, page_size=page_size, tab="on_sale")
        if not r.get("ok"):
            raise RuntimeError(f"商品拉取失败 page={page}: {r.get('error')}")
        items = r.get("products") or []
        if not items:
            break
        new_count = 0
        for p in items:
            iid = p.get("item_id")
            if iid and iid not in seen_ids:
                seen_ids.add(iid)
                all_items.append(p)
                new_count += 1
        # 没有新数据 → 结束
        if new_count == 0:
            break
        # 已拉到 total 也结束
        total = r.get("total") or 0
        if total and len(all_items) >= total:
            break
        time.sleep(0.3)   # 给淘宝喘息
    return all_items


# ============== 主同步流程 ==============

def sync_products(cookie_text: str, *,
                    dataset_id: str = DATASET_ID,
                    progress_cb=None,
                    max_pages: int = 50,
                    page_size: int = 50) -> dict:
    """主入口:扫现状捕获绑定 + 拉商品 + 删旧 [auto] + 按 bindings 重建。

    progress_cb: 可选 callable(stage_str, payload_dict),给 UI 打进度

    流程:
      1. scan_current_bindings:从 KB 现状捕获用户的所有手动移动 → bindings
      2. 跟旧 bindings.json merge(KB 现状优先,因为是用户最新动作)
      3. 拉商品 list
      4. 删所有现有 [auto] 文件
      5. 对每商品:bindings 有 → 进绑定 folder;无 → 默认 folder
      6. 创建文件 + 持久化新 bindings.json(只保留还在售的商品)

    返回:
      {fetched, deleted_old, created_new, by_folder, skipped_no_id,
       new_bindings_count, errors}
    """
    def _p(stage, **payload):
        if progress_cb: progress_cb(stage, payload)

    default_folder = load_default_folder()
    folder_attrs_map = load_folder_attributes()
    _p("config", default_folder=default_folder,
       folder_attrs_known=len(folder_attrs_map))

    # === 1) 从 KB 当前状态捕获绑定(用户的最新拖拽动作)===
    kb_bindings = scan_current_bindings(dataset_id)
    saved_bindings = load_bindings()
    merged_bindings = {**saved_bindings, **kb_bindings}
    _p("scanned_bindings", from_kb=len(kb_bindings), from_file=len(saved_bindings),
       merged=len(merged_bindings))

    # === 2) 拉商品 ===
    _p("fetching")
    products = fetch_all_products(cookie_text, max_pages=max_pages, page_size=page_size)
    _p("fetched", count=len(products))

    # === 3) 扫旧 [auto] 文件 + ⭐ 抽出每条文件里的 <自定义问题> 段 ===
    all_existing = adm.list_collections_recursive(dataset_id)
    auto_olds = [c for c in all_existing
                 if (c.get("name") or "").startswith(AUTO_PREFIX)
                    and c.get("type") == "file"]

    saved_extras = load_extras()        # 老的 extras 兜底(以防上次同步异常)
    fresh_extras: dict[str, str] = {}   # 本次抽到的新 extras
    errors = []
    for c in auto_olds:
        iid = extract_item_id_from_name(c.get("name") or "")
        if not iid: continue
        try:
            text = adm.read_collection_text(c["_id"])
            block = extract_custom_block(text)
            if block:
                fresh_extras[iid] = block
        except Exception as e:
            errors.append(f"read {c.get('name')}: {e}")
    # KB 抽到的优先,补 saved_extras 里缺的(防 KB 暂时坏)
    extras = {**saved_extras, **fresh_extras}
    _p("captured_extras", from_kb=len(fresh_extras), from_file=len(saved_extras),
       merged=len(extras))

    # === 4) 删旧 [auto] 文件 ===
    deleted = 0
    for c in auto_olds:
        try:
            adm.delete_collection(c["_id"])
            deleted += 1
        except Exception as e:
            errors.append(f"delete {c.get('name')}: {e}")
    _p("deleted_old", count=deleted)

    # === 5) 按绑定 / 默认重建,把保留的 custom_block 拼回去 ===
    by_folder: dict[str, int] = {}
    skipped_no_id = 0
    created = 0
    custom_preserved = 0
    new_bindings: dict[str, str] = {}    # 本次同步保留的 binding(只保留还在售的)
    new_extras: dict[str, str] = {}      # 本次同步保留的 custom 内容(只保留还在售的)
    # 用于生成"商品属性表"总览:{folder_name: [(item_id, title), ...]}
    catalog_by_folder: dict[str, list[tuple[str, str]]] = {}

    folder_cache: dict[str, str] = {}
    def get_folder_id(name: str) -> str:
        if name not in folder_cache:
            folder_cache[name] = adm.find_or_create_folder(
                name, dataset_id=dataset_id, parent_id=None
            )
        return folder_cache[name]

    for i, p in enumerate(products):
        iid = (p.get("item_id") or "").strip()
        title = (p.get("title") or "").strip()
        if not iid or not title:
            skipped_no_id += 1
            continue
        try:
            folder_name = merged_bindings.get(iid, default_folder)
            folder_id = get_folder_id(folder_name)
            coll_name = make_collection_name(iid, title)
            custom_block = extras.get(iid, "")
            attrs = folder_attrs_map.get(folder_name, {})
            text = build_full_text(p, custom_block=custom_block,
                                    folder_name=folder_name,
                                    folder_attrs=attrs)
            r = adm.create_collection(
                coll_name,
                dataset_id=dataset_id,
                parent_id=folder_id,
                text=text,
                training_type="chunk",
                chunk_size=512,
            )
            if "error" in r:
                errors.append(f"create {coll_name}: {r}")
                continue
            by_folder[folder_name] = by_folder.get(folder_name, 0) + 1
            created += 1
            catalog_by_folder.setdefault(folder_name, []).append((iid, title))
            if custom_block:
                custom_preserved += 1
                new_extras[iid] = custom_block
            if iid in merged_bindings:
                new_bindings[iid] = folder_name
            if (i + 1) % 5 == 0:
                _p("creating", done=i + 1, total=len(products))
        except Exception as e:
            errors.append(f"item {iid}: {type(e).__name__}: {e}")

    # === 6) 持久化 bindings + extras ===
    try: save_bindings(new_bindings)
    except Exception as e: errors.append(f"save bindings: {e}")
    try: save_extras(new_extras)
    except Exception as e: errors.append(f"save extras: {e}")

    # === 7) 生成全店「商品属性表」总览(根目录的一个 [auto] 文件)===
    # 这个文件对 DeepSeek 答客户特别有用:它能在一个 chunk 里看到"哪些 ID
    # 属于国内直登 / 哪些属于代充值",防止跨产品答错属性。
    # 旧版本的 [auto] 商品属性表 已在 step 4 跟其他 [auto] 文件一起被删了。
    try:
        if catalog_by_folder:
            catalog_text = _build_catalog_text(catalog_by_folder, folder_attrs_map)
            adm.create_collection(
                "[auto] 商品属性表",
                dataset_id=dataset_id,
                parent_id=None,           # 放根目录
                text=catalog_text,
                training_type="chunk",
                chunk_size=1024,           # 总览表大点的 chunk,保留全局对照关系
            )
            _p("catalog_generated", folders=len(catalog_by_folder),
               total_items=sum(len(v) for v in catalog_by_folder.values()))
    except Exception as e:
        errors.append(f"catalog: {type(e).__name__}: {e}")

    _p("done", created=created, deleted=deleted, by_folder=by_folder,
       new_bindings=len(new_bindings), custom_preserved=custom_preserved)

    return {
        "fetched": len(products),
        "deleted_old": deleted,
        "created_new": created,
        "by_folder": by_folder,
        "skipped_no_id": skipped_no_id,
        "new_bindings_count": len(new_bindings),
        "custom_preserved": custom_preserved,
        "errors": errors,
    }


# ============== CLI ==============

def _read_default_cookie() -> str:
    """从 data/qn_sidebar_qt.json 读默认店的 cookie_text。"""
    cfg_path = HERE.parent / "data" / "qn_sidebar_qt.json"
    if not cfg_path.exists():
        return ""
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    shops = cfg.get("shops", {}) or {}
    for name, sc in shops.items():
        ct = sc.get("cookie_text", "")
        if ct:
            return ct
    return ""


def main():
    # Windows GBK 终端打不出 emoji,强制 UTF-8 输出
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    ap = argparse.ArgumentParser(description="同步千牛商品到 FastGPT KB")
    ap.add_argument("--cookie", help="cookie 文本(从浏览器抓的)")
    ap.add_argument("--cookie-file", help="或从文件读")
    ap.add_argument("--max-pages", type=int, default=50)
    ap.add_argument("--page-size", type=int, default=50)
    ap.add_argument("--dry-run", action="store_true",
                     help="只列规则匹配结果,不写 KB")
    args = ap.parse_args()

    cookie = args.cookie or ""
    if not cookie and args.cookie_file:
        cookie = Path(args.cookie_file).read_text(encoding="utf-8")
    if not cookie:
        cookie = _read_default_cookie()
    if not cookie:
        print("ERR: 没 cookie。--cookie / --cookie-file 或 data/qn_sidebar_qt.json 任一",
              file=sys.stderr)
        sys.exit(2)

    if args.dry_run:
        default_folder = load_default_folder()
        bindings = load_bindings()
        kb_bindings = scan_current_bindings()
        merged = {**bindings, **kb_bindings}
        products = fetch_all_products(cookie, max_pages=args.max_pages,
                                       page_size=args.page_size)
        print(f"拉到 {len(products)} 件商品。")
        print(f"默认 folder: {default_folder}")
        print(f"已存绑定 (file/KB merged): {len(merged)} 条\n")
        by = {}
        for p in products:
            iid = p.get("item_id") or ""
            folder = merged.get(iid, default_folder)
            tag = "📌" if iid in merged else "  "
            by.setdefault(folder, []).append((tag, p))
        for folder, items in by.items():
            print(f"\n📁 {folder} ({len(items)} 件)")
            for tag, p in items[:8]:
                print(f"  {tag} [{p.get('item_id')}] {(p.get('title') or '')[:50]}")
            if len(items) > 8:
                print(f"  ... 还有 {len(items) - 8} 件")
        print("\n(📌 = 已绑定 / 留空 = 走默认)")
        return

    print("→ 开始同步…")
    def _cb(stage, payload):
        print(f"  [{stage}] {payload}")
    result = sync_products(cookie, progress_cb=_cb,
                            max_pages=args.max_pages, page_size=args.page_size)
    print(f"\n=== 完成 ===")
    print(f"拉到商品   : {result['fetched']}")
    print(f"删旧 [auto]: {result['deleted_old']}")
    print(f"新建 [auto]: {result['created_new']}")
    print(f"按分类     : {result['by_folder']}")
    if result['skipped_no_id']:
        print(f"跳过无 ID  : {result['skipped_no_id']}")
    if result['errors']:
        print(f"错误({len(result['errors'])}):")
        for e in result['errors'][:10]:
            print(f"  {e}")


if __name__ == "__main__":
    main()
