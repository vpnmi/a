"""千牛买家 ID 映射表 —— tb_id ↔ internal_id (encryptId)

为什么需要:mtop.taobao.qianniu.airisland.invite.order.send 必须用 internal-id
(如乔峰 = 2217037013544),但入站 UIA 只能拿到 tb-id (tb423108116229)。
internal-id 在千牛主进程内部 IPC 流转,不暴露给 UIA / 不通过 mtop 反查。

短期 MVP:每个新买家第一次邀请时,从 Fiddler 抓包补一次 internal-id,
        以后查表自动调用,无需重复抓包。

长期:做 ReadProcessMemory 扫描 / panel-driven IndexedDB 提取(见 TODO)。

DB schema:
    buyer_map(tb_id PK, nick, internal_id, last_used_ts, source)
    source: 'fiddler' | 'manual' | 'auto'(后续自动方案)

CLI:
    python qn_buyer_map.py add tb423108116229 2217037013544 --nick 乔峰
    python qn_buyer_map.py get tb423108116229
    python qn_buyer_map.py list
    python qn_buyer_map.py from-saz <path-to-fiddler.saz>   # 从抓包自动提取所有 buyer
"""
from __future__ import annotations

import argparse
import re
import sqlite3
import sys
import time
import zipfile
from pathlib import Path

DB_PATH = Path("data/qn_buyer_map.db")
DB_PATH.parent.mkdir(parents=True, exist_ok=True)


def _conn():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(DB_PATH)
    c.execute("""
        CREATE TABLE IF NOT EXISTS buyer_map (
            tb_id        TEXT PRIMARY KEY,
            nick         TEXT,
            internal_id  TEXT NOT NULL,
            last_used_ts INTEGER,
            source       TEXT
        )
    """)
    c.execute("CREATE INDEX IF NOT EXISTS idx_internal ON buyer_map(internal_id)")
    return c


def add(tb_id: str, internal_id: str, nick: str = "", source: str = "manual") -> None:
    with _conn() as c:
        c.execute(
            "INSERT INTO buyer_map(tb_id, nick, internal_id, last_used_ts, source) VALUES(?,?,?,?,?) "
            "ON CONFLICT(tb_id) DO UPDATE SET nick=excluded.nick, internal_id=excluded.internal_id, "
            "last_used_ts=excluded.last_used_ts, source=excluded.source",
            (tb_id.removeprefix("cntaobao"), nick, str(internal_id), int(time.time()), source),
        )


def get(tb_id: str) -> str | None:
    """tb-id → internal-id,找不到返 None。"""
    tb_id = tb_id.removeprefix("cntaobao")
    with _conn() as c:
        cur = c.execute("SELECT internal_id FROM buyer_map WHERE tb_id=?", (tb_id,))
        row = cur.fetchone()
        if row:
            c.execute("UPDATE buyer_map SET last_used_ts=? WHERE tb_id=?", (int(time.time()), tb_id))
        return row[0] if row else None


def list_all() -> list[tuple]:
    with _conn() as c:
        return c.execute(
            "SELECT tb_id, nick, internal_id, last_used_ts, source FROM buyer_map ORDER BY last_used_ts DESC"
        ).fetchall()


def from_saz(saz_path: str) -> int:
    """从 Fiddler SAZ 抓包文件中扫描所有 mtop.airisland.invite.order.send 请求,
       提取 (sn cookie 里的 tb-id, body 里的 encryptId)→ 入库。
       返回新增条数。"""
    import urllib.parse
    added = 0
    with zipfile.ZipFile(saz_path) as z:
        for name in z.namelist():
            if not name.endswith("_c.txt"):
                continue
            txt = z.read(name).decode("utf-8", "replace")
            if "invite.order.send" not in txt:
                continue
            # 找 sn=tb<...>:<nick> 在 Cookie 里
            m_tb = re.search(r"sn=tb(\d+)(?:%3A|:)([^;]+)", txt)
            # 找 encryptId 在 body data 里
            body_match = re.search(r"data=([^&\s]+)", txt)
            if not body_match:
                continue
            body = urllib.parse.unquote(body_match.group(1))
            m_eid = re.search(r'"encryptId"\s*:\s*"(\d+)"', body)
            if not (m_tb and m_eid):
                continue
            # **重要**:sn cookie 里的 tb-id 是当前**卖家**自己,不是 buyer。
            # encryptId 是 buyer。要给 sn 反向关联到 buyer 需要更多信息。
            # 但**如果当前对话是这个 buyer**,我们可以从 trace_id 或别的字段找 buyer-tb-id。
            # SAZ 抓包没有"我点了哪个买家"的明确字段,所以只能记录 encryptId。
            # 真正的 mapping 只能靠 user 手动补 tb-id。
            # 这里我们记下"已知 internal-id 但 tb-id 未知"作 placeholder。
            internal_id = m_eid.group(1)
            print(f"  [SAZ] 在 {name} 里看到 encryptId={internal_id},需要 user 手动绑定 tb-id")
            # 未自动入库,等 user 用 add 命令显式绑定
    return added


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_add = sub.add_parser("add", help="录入一对 tb-id ↔ internal-id 映射")
    p_add.add_argument("tb_id")
    p_add.add_argument("internal_id")
    p_add.add_argument("--nick", default="")
    p_add.add_argument("--source", default="manual")

    p_get = sub.add_parser("get", help="查 tb-id 对应的 internal-id")
    p_get.add_argument("tb_id")

    sub.add_parser("list", help="列所有映射")

    p_saz = sub.add_parser("from-saz", help="扫 Fiddler SAZ 提取 internal-id 候选")
    p_saz.add_argument("saz_path")

    args = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")

    if args.cmd == "add":
        add(args.tb_id, args.internal_id, nick=args.nick, source=args.source)
        print(f"[ok] 已录入  tb_id={args.tb_id}  internal_id={args.internal_id}  nick={args.nick!r}")
    elif args.cmd == "get":
        iid = get(args.tb_id)
        print(iid if iid else "[!] 未找到,请先 add 录入")
        sys.exit(0 if iid else 1)
    elif args.cmd == "list":
        rows = list_all()
        if not rows:
            print("(空)")
        for tb, nk, iid, ts, src in rows:
            t = time.strftime("%Y-%m-%d %H:%M", time.localtime(ts)) if ts else ""
            print(f"  tb_id={tb:25}  nick={nk[:15]!r:17}  internal_id={iid:15}  last={t}  src={src}")
    elif args.cmd == "from-saz":
        n = from_saz(args.saz_path)
        print(f"[扫描完成] 候选 internal-id 已打印,需 user 手动 add 绑定到 tb-id")


if __name__ == "__main__":
    main()
