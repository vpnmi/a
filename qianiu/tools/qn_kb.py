"""千牛 AI 客服 — 知识库 CRUD 模块。

5 张表(SQLite,纯本地):
  kb_groups   商品分组(支持嵌套树)
  kb_products 商品(关联淘宝 item_id)
  kb_skus     SKU(对应 send_text 里的 sku_keyword)
  kb_items    知识 chunk(scope: global/group/product/sku 4 级)
  kb_prompts  Prompt 模板(全局默认 + per-shop 覆盖)

知识检索的 scope 优先顺序:sku > product > group > global(子层覆盖父层)。

无 vector embedding(MVP),全 enabled items 塞 prompt。商品多了再加 P1 vector 化。
"""
from __future__ import annotations

import json
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any

DB_PATH = Path("data/qn_kb.db")

# 默认全局 prompt(首次 init 时写入,id=1, shop_id=NULL)
DEFAULT_GLOBAL_PROMPT = {
    "role_persona": (
        "你是「{{shop_name}}」的资深客服。语气热情专业,回答简洁直接。"
        "对方是淘宝买家,你的目标是促成下单 / 解决售后疑虑 / 不让用户等。"
    ),
    "guard_rules": [
        "绝不承诺超出商品页的优惠或折扣",
        "敏感词触发(投诉/起诉/老板/12315/差评)→ 输出 [HUMAN] 让人工接管",
        "不知道的事直接说不清楚,不编造细节",
        "回复不超过 80 字,关键信息用短句",
    ],
    "output_format": (
        "直接给买家回复,不要解释你在做什么。禁止 markdown,emoji ≤1 个/句。"
        "若需要发图/邀请下单/转人工,在末尾加 [ACTION:send_image|invite_order|HUMAN]"
    ),
    "escalation_keywords": ["投诉", "起诉", "老板", "差评", "12315", "工商"],
    "close_phrases": ["祝您购物愉快~", "亲有任何问题随时找我哦"],
    "max_history_turns": 8,
    "max_kb_chunks": 5,
}


SCHEMA = """
CREATE TABLE IF NOT EXISTS kb_groups (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  shop_id     TEXT NOT NULL,
  parent_id   INTEGER REFERENCES kb_groups(id) ON DELETE CASCADE,
  name        TEXT NOT NULL,
  description TEXT DEFAULT '',
  sort_order  INTEGER DEFAULT 0,
  UNIQUE(shop_id, parent_id, name)
);
CREATE INDEX IF NOT EXISTS idx_kb_groups_shop ON kb_groups(shop_id, parent_id);

CREATE TABLE IF NOT EXISTS kb_products (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  shop_id  TEXT NOT NULL,
  group_id INTEGER REFERENCES kb_groups(id) ON DELETE SET NULL,
  item_id  TEXT,
  title    TEXT NOT NULL,
  summary  TEXT DEFAULT '',
  enabled  INTEGER DEFAULT 1
);
CREATE INDEX IF NOT EXISTS idx_kb_products_shop ON kb_products(shop_id, group_id);

CREATE TABLE IF NOT EXISTS kb_skus (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  product_id    INTEGER REFERENCES kb_products(id) ON DELETE CASCADE,
  sku_keyword   TEXT NOT NULL,
  price         REAL,
  stock         INTEGER,
  redeem_format TEXT DEFAULT '',
  UNIQUE(product_id, sku_keyword)
);

CREATE TABLE IF NOT EXISTS kb_items (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  shop_id          TEXT NOT NULL,
  scope            TEXT CHECK(scope IN ('global','group','product','sku')) NOT NULL,
  scope_target     INTEGER,
  intent           TEXT,
  subtopics        TEXT DEFAULT '[]',
  question_aliases TEXT DEFAULT '[]',
  answer           TEXT NOT NULL,
  answer_template  TEXT DEFAULT '',
  conditions       TEXT DEFAULT '{}',
  priority         INTEGER DEFAULT 0,
  enabled          INTEGER DEFAULT 1,
  version          INTEGER DEFAULT 1,
  updated_at       INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_kb_items_lookup ON kb_items(shop_id, intent, scope, enabled);

CREATE TABLE IF NOT EXISTS kb_prompts (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  shop_id              TEXT,
  role_persona         TEXT DEFAULT '',
  guard_rules          TEXT DEFAULT '[]',
  output_format        TEXT DEFAULT '',
  escalation_keywords  TEXT DEFAULT '[]',
  close_phrases        TEXT DEFAULT '[]',
  max_history_turns    INTEGER DEFAULT 8,
  max_kb_chunks        INTEGER DEFAULT 5,
  updated_at           INTEGER NOT NULL,
  UNIQUE(shop_id)
);
"""


# ============== connection ==============

def _ensure_dir():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)


@contextmanager
def _conn():
    _ensure_dir()
    c = sqlite3.connect(DB_PATH)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA foreign_keys = ON")
    try:
        yield c
        c.commit()
    finally:
        c.close()


def init_db():
    """建表 + 写入默认 global prompt。"""
    with _conn() as c:
        c.executescript(SCHEMA)
        # 检查 global prompt 是否存在
        row = c.execute("SELECT id FROM kb_prompts WHERE shop_id IS NULL").fetchone()
        if not row:
            c.execute(
                """INSERT INTO kb_prompts (shop_id, role_persona, guard_rules,
                       output_format, escalation_keywords, close_phrases,
                       max_history_turns, max_kb_chunks, updated_at)
                   VALUES (NULL, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    DEFAULT_GLOBAL_PROMPT["role_persona"],
                    json.dumps(DEFAULT_GLOBAL_PROMPT["guard_rules"], ensure_ascii=False),
                    DEFAULT_GLOBAL_PROMPT["output_format"],
                    json.dumps(DEFAULT_GLOBAL_PROMPT["escalation_keywords"], ensure_ascii=False),
                    json.dumps(DEFAULT_GLOBAL_PROMPT["close_phrases"], ensure_ascii=False),
                    DEFAULT_GLOBAL_PROMPT["max_history_turns"],
                    DEFAULT_GLOBAL_PROMPT["max_kb_chunks"],
                    int(time.time()),
                ),
            )


def _now():
    return int(time.time())


def _row_to_dict(r: sqlite3.Row | None) -> dict | None:
    if r is None: return None
    return dict(r)


# ============== shops ==============

def list_shops() -> list[str]:
    """从 SessionStore 历史出现过的 + KB 已用过的 shop 合并(去重)。"""
    shops = set()
    # 从 KB 自己拿
    with _conn() as c:
        for r in c.execute("SELECT DISTINCT shop_id FROM kb_groups WHERE shop_id IS NOT NULL"):
            shops.add(r[0])
        for r in c.execute("SELECT DISTINCT shop_id FROM kb_products WHERE shop_id IS NOT NULL"):
            shops.add(r[0])
        for r in c.execute("SELECT DISTINCT shop_id FROM kb_items WHERE shop_id IS NOT NULL"):
            shops.add(r[0])
        for r in c.execute("SELECT DISTINCT shop_id FROM kb_prompts WHERE shop_id IS NOT NULL"):
            shops.add(r[0])
    # 从 SessionStore 拉
    try:
        import sys
        sys.path.insert(0, str(Path(__file__).parent))
        from qn_session import SessionStore
        s = SessionStore("data/qn_sessions.db")
        with s._conn() as c:
            for r in c.execute("SELECT DISTINCT shop_nick FROM messages"):
                if r[0]: shops.add(r[0])
    except Exception:
        pass
    return sorted(shops)


# ============== groups ==============

def list_groups(shop_id: str) -> list[dict]:
    """返回该店所有分组(扁平),前端自己拼树。"""
    with _conn() as c:
        rows = c.execute(
            "SELECT * FROM kb_groups WHERE shop_id=? ORDER BY parent_id, sort_order, id",
            (shop_id,),
        ).fetchall()
    return [_row_to_dict(r) for r in rows]


def add_group(shop_id: str, name: str, parent_id: int | None = None,
                description: str = "") -> int:
    with _conn() as c:
        cur = c.execute(
            "INSERT INTO kb_groups (shop_id, parent_id, name, description) VALUES (?, ?, ?, ?)",
            (shop_id, parent_id, name, description),
        )
        return cur.lastrowid


def update_group(group_id: int, *, name: str | None = None,
                  description: str | None = None, parent_id: int | None = ...,
                  sort_order: int | None = None) -> None:
    sets, vals = [], []
    if name is not None:        sets.append("name=?"); vals.append(name)
    if description is not None: sets.append("description=?"); vals.append(description)
    if parent_id is not Ellipsis: sets.append("parent_id=?"); vals.append(parent_id)
    if sort_order is not None:  sets.append("sort_order=?"); vals.append(sort_order)
    if not sets: return
    vals.append(group_id)
    with _conn() as c:
        c.execute(f"UPDATE kb_groups SET {', '.join(sets)} WHERE id=?", vals)


def delete_group(group_id: int) -> None:
    """级联删子分组(ON DELETE CASCADE)。商品的 group_id 变 NULL。"""
    with _conn() as c:
        c.execute("DELETE FROM kb_groups WHERE id=?", (group_id,))


# ============== products ==============

def list_products(shop_id: str, group_id: int | None = ...) -> list[dict]:
    """group_id=Ellipsis(默认)= 不过滤;None = 只看未分组;具体 id = 那个分组下的。"""
    with _conn() as c:
        if group_id is Ellipsis:
            rows = c.execute(
                "SELECT * FROM kb_products WHERE shop_id=? ORDER BY title",
                (shop_id,),
            ).fetchall()
        elif group_id is None:
            rows = c.execute(
                "SELECT * FROM kb_products WHERE shop_id=? AND group_id IS NULL ORDER BY title",
                (shop_id,),
            ).fetchall()
        else:
            rows = c.execute(
                "SELECT * FROM kb_products WHERE shop_id=? AND group_id=? ORDER BY title",
                (shop_id, group_id),
            ).fetchall()
    return [_row_to_dict(r) for r in rows]


def add_product(shop_id: str, title: str, *, group_id: int | None = None,
                  item_id: str = "", summary: str = "") -> int:
    with _conn() as c:
        cur = c.execute(
            """INSERT INTO kb_products (shop_id, group_id, item_id, title, summary)
               VALUES (?, ?, ?, ?, ?)""",
            (shop_id, group_id, item_id, title, summary),
        )
        return cur.lastrowid


def update_product(product_id: int, **patch) -> None:
    allowed = {"group_id", "item_id", "title", "summary", "enabled"}
    sets, vals = [], []
    for k, v in patch.items():
        if k in allowed:
            sets.append(f"{k}=?"); vals.append(v)
    if not sets: return
    vals.append(product_id)
    with _conn() as c:
        c.execute(f"UPDATE kb_products SET {', '.join(sets)} WHERE id=?", vals)


def delete_product(product_id: int) -> None:
    with _conn() as c:
        c.execute("DELETE FROM kb_products WHERE id=?", (product_id,))


# ============== skus ==============

def list_skus(product_id: int) -> list[dict]:
    with _conn() as c:
        rows = c.execute(
            "SELECT * FROM kb_skus WHERE product_id=? ORDER BY id",
            (product_id,),
        ).fetchall()
    return [_row_to_dict(r) for r in rows]


def add_sku(product_id: int, sku_keyword: str, *,
              price: float | None = None, stock: int | None = None,
              redeem_format: str = "") -> int:
    with _conn() as c:
        cur = c.execute(
            """INSERT INTO kb_skus (product_id, sku_keyword, price, stock, redeem_format)
               VALUES (?, ?, ?, ?, ?)""",
            (product_id, sku_keyword, price, stock, redeem_format),
        )
        return cur.lastrowid


def update_sku(sku_id: int, **patch) -> None:
    allowed = {"sku_keyword", "price", "stock", "redeem_format"}
    sets, vals = [], []
    for k, v in patch.items():
        if k in allowed:
            sets.append(f"{k}=?"); vals.append(v)
    if not sets: return
    vals.append(sku_id)
    with _conn() as c:
        c.execute(f"UPDATE kb_skus SET {', '.join(sets)} WHERE id=?", vals)


def delete_sku(sku_id: int) -> None:
    with _conn() as c:
        c.execute("DELETE FROM kb_skus WHERE id=?", (sku_id,))


# ============== knowledge items ==============

def list_items(shop_id: str, *, intent: str | None = None,
                 scope: str | None = None, scope_target: int | None = None,
                 q: str | None = None, enabled_only: bool = False) -> list[dict]:
    """灵活的 filter。q 是关键词搜索 question_aliases / answer。"""
    sql = "SELECT * FROM kb_items WHERE shop_id=?"
    vals: list = [shop_id]
    if intent:
        sql += " AND intent=?"; vals.append(intent)
    if scope:
        sql += " AND scope=?"; vals.append(scope)
        if scope_target is not None:
            sql += " AND scope_target=?"; vals.append(scope_target)
    if enabled_only:
        sql += " AND enabled=1"
    if q:
        sql += " AND (question_aliases LIKE ? OR answer LIKE ?)"
        vals.extend([f"%{q}%", f"%{q}%"])
    sql += " ORDER BY priority DESC, updated_at DESC"
    with _conn() as c:
        rows = c.execute(sql, vals).fetchall()
    out = []
    for r in rows:
        d = _row_to_dict(r)
        # parse JSON fields
        for k in ("subtopics", "question_aliases", "conditions"):
            try: d[k] = json.loads(d[k]) if d[k] else ([] if k != "conditions" else {})
            except Exception: d[k] = [] if k != "conditions" else {}
        out.append(d)
    return out


def get_item(item_id: int) -> dict | None:
    with _conn() as c:
        r = c.execute("SELECT * FROM kb_items WHERE id=?", (item_id,)).fetchone()
    if not r: return None
    d = _row_to_dict(r)
    for k in ("subtopics", "question_aliases", "conditions"):
        try: d[k] = json.loads(d[k]) if d[k] else ([] if k != "conditions" else {})
        except Exception: d[k] = [] if k != "conditions" else {}
    return d


def add_item(shop_id: str, *, scope: str, scope_target: int | None,
               intent: str | None, answer: str,
               question_aliases: list[str] | None = None,
               subtopics: list[str] | None = None,
               answer_template: str = "", conditions: dict | None = None,
               priority: int = 0, enabled: bool = True) -> int:
    with _conn() as c:
        cur = c.execute(
            """INSERT INTO kb_items
               (shop_id, scope, scope_target, intent, subtopics, question_aliases,
                answer, answer_template, conditions, priority, enabled,
                version, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?)""",
            (
                shop_id, scope, scope_target, intent,
                json.dumps(subtopics or [], ensure_ascii=False),
                json.dumps(question_aliases or [], ensure_ascii=False),
                answer, answer_template,
                json.dumps(conditions or {}, ensure_ascii=False),
                priority, 1 if enabled else 0, _now(),
            ),
        )
        return cur.lastrowid


def update_item(item_id: int, **patch) -> None:
    json_keys = {"subtopics", "question_aliases", "conditions"}
    scalar_keys = {
        "scope", "scope_target", "intent", "answer", "answer_template",
        "priority", "enabled",
    }
    sets, vals = [], []
    for k, v in patch.items():
        if k in json_keys:
            sets.append(f"{k}=?"); vals.append(json.dumps(v, ensure_ascii=False))
        elif k in scalar_keys:
            sets.append(f"{k}=?")
            if k == "enabled": v = 1 if v else 0
            vals.append(v)
    if not sets: return
    sets.append("version = version + 1")
    sets.append("updated_at=?"); vals.append(_now())
    vals.append(item_id)
    with _conn() as c:
        c.execute(f"UPDATE kb_items SET {', '.join(sets)} WHERE id=?", vals)


def delete_item(item_id: int) -> None:
    with _conn() as c:
        c.execute("DELETE FROM kb_items WHERE id=?", (item_id,))


# ============== prompts ==============

def get_prompt(shop_id: str | None) -> dict:
    """拿 shop_id 的 prompt;如果该 shop 没单独 prompt,fallback 到 global。
       返回 dict 包含 _shop_id_actual('global' 或 shop_id)。"""
    with _conn() as c:
        if shop_id is not None:
            r = c.execute("SELECT * FROM kb_prompts WHERE shop_id=?", (shop_id,)).fetchone()
            if r:
                d = _row_to_dict(r)
                d["_actual"] = "shop"
                return _parse_prompt_json(d)
        # fallback global
        r = c.execute("SELECT * FROM kb_prompts WHERE shop_id IS NULL").fetchone()
        if r:
            d = _row_to_dict(r)
            d["_actual"] = "global"
            return _parse_prompt_json(d)
        # 都没有 → 返回默认
        return {**DEFAULT_GLOBAL_PROMPT, "shop_id": None, "_actual": "default"}


def _parse_prompt_json(d: dict) -> dict:
    for k in ("guard_rules", "escalation_keywords", "close_phrases"):
        try: d[k] = json.loads(d[k]) if d[k] else []
        except Exception: d[k] = []
    return d


def save_prompt(shop_id: str | None, **patch) -> None:
    """upsert prompt 模板。shop_id=None 改全局默认。"""
    json_keys = {"guard_rules", "escalation_keywords", "close_phrases"}
    cleaned = {}
    for k, v in patch.items():
        if k in json_keys:
            cleaned[k] = json.dumps(v, ensure_ascii=False) if not isinstance(v, str) else v
        else:
            cleaned[k] = v
    cleaned["updated_at"] = _now()

    with _conn() as c:
        # 先看有没有
        existing = c.execute(
            "SELECT id FROM kb_prompts WHERE shop_id IS ?" if shop_id is None
            else "SELECT id FROM kb_prompts WHERE shop_id=?",
            () if shop_id is None else (shop_id,),
        ).fetchone()
        if existing:
            sets = ", ".join(f"{k}=?" for k in cleaned)
            vals = list(cleaned.values()) + [existing[0]]
            c.execute(f"UPDATE kb_prompts SET {sets} WHERE id=?", vals)
        else:
            cleaned["shop_id"] = shop_id
            cols = ", ".join(cleaned.keys())
            ph = ", ".join("?" for _ in cleaned)
            c.execute(f"INSERT INTO kb_prompts ({cols}) VALUES ({ph})",
                       list(cleaned.values()))


def delete_shop_prompt(shop_id: str) -> None:
    """删 per-shop prompt 覆盖,该店 fallback 回 global。"""
    with _conn() as c:
        c.execute("DELETE FROM kb_prompts WHERE shop_id=?", (shop_id,))


# ============== stats ==============

def stats(shop_id: str | None = None) -> dict:
    with _conn() as c:
        def cnt(table, where_shop=True):
            if shop_id and where_shop:
                return c.execute(f"SELECT COUNT(*) FROM {table} WHERE shop_id=?",
                                  (shop_id,)).fetchone()[0]
            return c.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
        return {
            "groups":   cnt("kb_groups"),
            "products": cnt("kb_products"),
            "skus":     c.execute(
                "SELECT COUNT(*) FROM kb_skus s JOIN kb_products p ON s.product_id=p.id"
                + (" WHERE p.shop_id=?" if shop_id else ""),
                (shop_id,) if shop_id else (),
            ).fetchone()[0],
            "items":    cnt("kb_items"),
            "prompts":  cnt("kb_prompts", where_shop=False),
        }


if __name__ == "__main__":
    init_db()
    print("[kb] init OK")
    print("[kb] global prompt:", get_prompt(None)["_actual"])
    print("[kb] shops:", list_shops())
