"""
SQLite-backed session store for Qianniu AI customer service.

Schema is intentionally minimal — the LLM context is rebuilt from a sliding
window over `messages`, not from a separately-cached "summary" object. This
keeps writes single-table and reads as a single SELECT.

Tables:
    messages   one row per message (in or out)
    sessions   per (shop, buyer) metadata: last_seen, status, ai_paused

Usage:
    from qn_session import SessionStore
    store = SessionStore("data/qn_sessions.db")
    store.record_inbound(shop="学位211", buyer="tb423108116229",
                        mid="0051026d", text="您好这个还有吗", ts=...)
    history = store.recent_turns(shop="学位211", buyer="tb423108116229", k=20)
    store.record_outbound(shop="学位211", buyer="tb423108116229",
                         text="您好,有现货,链接在橱窗", ai_decision="reply")
"""

from __future__ import annotations

import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Iterable, Optional

DEFAULT_K = 20
COLD_START_GAP_SECONDS = 24 * 3600  # 超过 24h 视为新对话

SCHEMA = """
CREATE TABLE IF NOT EXISTS messages (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    shop_nick     TEXT    NOT NULL,
    buyer_nick    TEXT    NOT NULL,
    direction     TEXT    NOT NULL CHECK(direction IN ('in','out')),
    mid           TEXT,
    role          TEXT    NOT NULL CHECK(role IN ('user','assistant','system')),
    content       TEXT    NOT NULL,
    sent_at       INTEGER NOT NULL,
    ai_decision   TEXT,
    raw_meta      TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_msg_mid ON messages(mid) WHERE mid IS NOT NULL;
CREATE INDEX        IF NOT EXISTS idx_session ON messages(shop_nick, buyer_nick, sent_at);

CREATE TABLE IF NOT EXISTS sessions (
    shop_nick     TEXT    NOT NULL,
    buyer_nick    TEXT    NOT NULL,
    first_seen    INTEGER NOT NULL,
    last_seen     INTEGER NOT NULL,
    last_ai_reply INTEGER,
    ai_paused     INTEGER NOT NULL DEFAULT 0,
    seed_source   TEXT,
    PRIMARY KEY (shop_nick, buyer_nick)
);
"""


class SessionStore:
    def __init__(self, db_path: str | Path):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with self._conn() as c:
            c.executescript(SCHEMA)

    @contextmanager
    def _conn(self):
        conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    # ---------- writes ----------

    def record_inbound(self, *, shop: str, buyer: str, mid: Optional[str],
                       text: str, ts: Optional[int] = None, raw_meta: str = "") -> bool:
        """Returns False if mid was already seen (deduped)."""
        ts = ts or int(time.time())
        with self._conn() as c:
            try:
                c.execute(
                    "INSERT INTO messages(shop_nick,buyer_nick,direction,mid,role,content,sent_at,raw_meta) "
                    "VALUES (?,?,?,?,?,?,?,?)",
                    (shop, buyer, 'in', mid, 'user', text, ts, raw_meta),
                )
            except sqlite3.IntegrityError:
                return False
            self._touch_session(c, shop, buyer, ts, is_outbound=False)
        return True

    def record_outbound(self, *, shop: str, buyer: str, text: str,
                        ai_decision: str = "reply", ts: Optional[int] = None) -> None:
        ts = ts or int(time.time())
        with self._conn() as c:
            c.execute(
                "INSERT INTO messages(shop_nick,buyer_nick,direction,mid,role,content,sent_at,ai_decision) "
                "VALUES (?,?,?,?,?,?,?,?)",
                (shop, buyer, 'out', None, 'assistant', text, ts, ai_decision),
            )
            self._touch_session(c, shop, buyer, ts, is_outbound=True)

    def seed_history(self, *, shop: str, buyer: str,
                     turns: Iterable[dict], source: str = "mtop") -> int:
        """Bulk-insert historical turns from mtop or other source.
        Each turn dict: {role: 'user'|'assistant', content: str, ts: int}.
        Idempotent: skips if any prior message exists for this session."""
        with self._conn() as c:
            row = c.execute(
                "SELECT 1 FROM messages WHERE shop_nick=? AND buyer_nick=? LIMIT 1",
                (shop, buyer)
            ).fetchone()
            if row:
                return 0
            n = 0
            for t in turns:
                direction = 'in' if t['role'] == 'user' else 'out'
                c.execute(
                    "INSERT INTO messages(shop_nick,buyer_nick,direction,mid,role,content,sent_at,raw_meta) "
                    "VALUES (?,?,?,?,?,?,?,?)",
                    (shop, buyer, direction, None, t['role'], t['content'], t['ts'], f"seed:{source}"),
                )
                n += 1
            now = int(time.time())
            c.execute(
                "INSERT OR REPLACE INTO sessions(shop_nick,buyer_nick,first_seen,last_seen,seed_source) "
                "VALUES (?,?,?,?,?)",
                (shop, buyer, now, now, source),
            )
        return n

    def pause_ai(self, shop: str, buyer: str, paused: bool = True) -> None:
        with self._conn() as c:
            c.execute(
                "UPDATE sessions SET ai_paused=? WHERE shop_nick=? AND buyer_nick=?",
                (1 if paused else 0, shop, buyer),
            )

    @staticmethod
    def _touch_session(c, shop: str, buyer: str, ts: int, is_outbound: bool) -> None:
        c.execute(
            "INSERT INTO sessions(shop_nick,buyer_nick,first_seen,last_seen,last_ai_reply) "
            "VALUES (?,?,?,?,?) "
            "ON CONFLICT(shop_nick,buyer_nick) DO UPDATE SET "
            "  last_seen=excluded.last_seen, "
            "  last_ai_reply=CASE WHEN ?=1 THEN excluded.last_ai_reply ELSE last_ai_reply END",
            (shop, buyer, ts, ts, ts if is_outbound else None, 1 if is_outbound else 0),
        )

    # ---------- reads ----------

    def recent_turns(self, *, shop: str, buyer: str, k: int = DEFAULT_K) -> list[dict]:
        """Return last K turns, oldest first, LLM-ready format。
        含 raw_meta 字段(给 ai_brain 找图片 media_path 用)。"""
        with self._conn() as c:
            rows = c.execute(
                "SELECT role, content, sent_at, raw_meta FROM messages "
                "WHERE shop_nick=? AND buyer_nick=? "
                "ORDER BY sent_at DESC LIMIT ?",
                (shop, buyer, k),
            ).fetchall()
        return [{"role": r["role"], "content": r["content"], "ts": r["sent_at"],
                 "raw_meta": r["raw_meta"] or ""} for r in reversed(rows)]

    def session_state(self, *, shop: str, buyer: str) -> dict:
        with self._conn() as c:
            row = c.execute(
                "SELECT * FROM sessions WHERE shop_nick=? AND buyer_nick=?",
                (shop, buyer),
            ).fetchone()
        if not row:
            return {"exists": False}
        now = int(time.time())
        gap = now - row["last_seen"]
        return {
            "exists": True,
            "first_seen": row["first_seen"],
            "last_seen": row["last_seen"],
            "last_ai_reply": row["last_ai_reply"],
            "ai_paused": bool(row["ai_paused"]),
            "gap_seconds": gap,
            "is_cold_after_gap": gap > COLD_START_GAP_SECONDS,
            "seed_source": row["seed_source"],
        }

    def needs_seed(self, *, shop: str, buyer: str) -> bool:
        """True 当 (shop, buyer) 第一次出现 — 触发 mtop 回填的判据."""
        return not self.session_state(shop=shop, buyer=buyer)["exists"]

    def buyers_pending_reply(self, *, shop: str, since_hours: int = 24,
                              max_idle_seconds: int = 0) -> list[dict]:
        """返回 "买家最后一条 inbound 之后我们没回复" 的清单。
           since_hours: 只统计最近 N 小时内的 inbound
           max_idle_seconds: >0 时,只返回 buyer 最后一条 in 距今 ≤ N 秒的(防止陈年消息)
           返回:[{buyer, last_inbound_ts, last_inbound_text, unread_count, idle_seconds}, ...]
                 按 last_inbound_ts 倒序(越新越前)"""
        now = int(time.time())
        cutoff = now - since_hours * 3600
        # 策略:每个 buyer 取**最新一条** message,若 direction='in' 即待回复。
        # (用 (sent_at DESC, id DESC) 确保同秒时按插入顺序判最新,避免同秒 in/out 误判)
        with self._conn() as c:
            rows = c.execute(
                """
                WITH ranked AS (
                    SELECT buyer_nick, direction, sent_at,
                           ROW_NUMBER() OVER (
                               PARTITION BY buyer_nick
                               ORDER BY sent_at DESC, id DESC
                           ) AS rn
                    FROM messages
                    WHERE shop_nick = ? AND sent_at >= ?
                ),
                pending AS (
                    SELECT buyer_nick, sent_at AS last_in_ts
                    FROM ranked
                    WHERE rn = 1 AND direction = 'in'
                ),
                unread_cnt AS (
                    SELECT m.buyer_nick, COUNT(*) AS unread_count
                    FROM messages m
                    JOIN pending p ON p.buyer_nick = m.buyer_nick
                    LEFT JOIN (
                        SELECT buyer_nick, MAX(sent_at) AS out_ts
                        FROM messages WHERE shop_nick=? AND direction='out'
                        GROUP BY buyer_nick
                    ) lo ON lo.buyer_nick = m.buyer_nick
                    WHERE m.shop_nick=? AND m.direction='in'
                      AND (lo.out_ts IS NULL OR m.sent_at >= lo.out_ts)
                    GROUP BY m.buyer_nick
                )
                SELECT p.buyer_nick, p.last_in_ts, COALESCE(u.unread_count, 1) AS unread_count
                FROM pending p
                LEFT JOIN unread_cnt u ON u.buyer_nick = p.buyer_nick
                ORDER BY p.last_in_ts DESC
                """,
                (shop, cutoff, shop, shop),
            ).fetchall()

            out = []
            for r in rows:
                idle = now - r["last_in_ts"]
                if max_idle_seconds and idle > max_idle_seconds:
                    continue
                # 拿这条 buyer 最后一条 inbound 文本
                last_text_row = c.execute(
                    "SELECT content FROM messages WHERE shop_nick=? AND buyer_nick=? AND direction='in' "
                    "ORDER BY sent_at DESC LIMIT 1",
                    (shop, r["buyer_nick"]),
                ).fetchone()
                # human-readable idle(跟千牛 UI"X分钟"/"X小时"格式一致)
                if idle < 60:
                    idle_human = f"{idle}秒"
                elif idle < 3600:
                    idle_human = f"{idle // 60}分钟"
                elif idle < 86400:
                    idle_human = f"{idle // 3600}小时"
                else:
                    idle_human = f"{idle // 86400}天"
                out.append({
                    "buyer": r["buyer_nick"],
                    "last_inbound_ts": r["last_in_ts"],
                    "last_inbound_text": last_text_row["content"] if last_text_row else "",
                    "unread_count": r["unread_count"],
                    "idle_seconds": idle,
                    "idle_minutes": idle // 60,
                    "idle_human": idle_human,  # 跟千牛 UI 显示完全一致
                })
        return out

    def has_replied_after(self, *, shop: str, buyer: str, since_ts: int) -> bool:
        """检查 (shop, buyer) 在 since_ts 之后是否有 outbound — 判 AI/人工是否已回复某个具体时刻之后。"""
        with self._conn() as c:
            row = c.execute(
                "SELECT 1 FROM messages WHERE shop_nick=? AND buyer_nick=? AND direction='out' AND sent_at > ? LIMIT 1",
                (shop, buyer, since_ts),
            ).fetchone()
        return row is not None

    def stats(self) -> dict:
        with self._conn() as c:
            total = c.execute("SELECT COUNT(*) FROM messages").fetchone()[0]
            sessions = c.execute("SELECT COUNT(*) FROM sessions").fetchone()[0]
            in_24h = c.execute(
                "SELECT COUNT(*) FROM messages WHERE sent_at > ?",
                (int(time.time()) - 86400,)
            ).fetchone()[0]
        return {"total_messages": total, "sessions": sessions, "messages_24h": in_24h}


if __name__ == "__main__":
    s = SessionStore("data/qn_sessions.db")
    s.record_inbound(shop="学位211", buyer="tb423108116229", mid="test001",
                     text="您好,这个还有现货吗?")
    s.record_outbound(shop="学位211", buyer="tb423108116229",
                      text="您好,有现货,链接在橱窗", ai_decision="reply")
    s.record_inbound(shop="学位211", buyer="tb423108116229", mid="test002",
                     text="多少钱包邮?")
    print("turns:", s.recent_turns(shop="学位211", buyer="tb423108116229", k=10))
    print("state:", s.session_state(shop="学位211", buyer="tb423108116229"))
    print("stats:", s.stats())
