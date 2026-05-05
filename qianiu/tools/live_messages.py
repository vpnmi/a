r"""
Live Message Tailer
===================

读取 probe_messages.js 写入的 messages_live.jsonl,做:
  - 实时 tail(类似 tail -f)
  - 按 uniqid 去重(千牛会 INSERT/UPDATE 同一条多次)
  - 仅显示 message 表的事件,过滤其他噪声
  - 关心字段精简显示
  - 可选:输出到 callback / 写到第二个 JSONL 给 AI 层消费

用法:
    # 实时监听控制台
    python live_messages.py

    # 也写一份到精简 JSONL 给后续 AI 层用
    python live_messages.py --out c:\Users\li\Desktop\curosr\qianiu\.secrets\messages_clean.jsonl

    # 只看某个店铺的消息(按 db 路径过滤)
    python live_messages.py --shop 6e4c

    # 不去重,看所有事件(调试用)
    python live_messages.py --no-dedupe

    # 历史回放:从文件头开始读不监听新增
    python live_messages.py --from-start --no-follow

后续 AI 接入思路:
    把 emit_record() 替换成你的 AI 处理函数即可。当前实现只 print + write file。
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

REPO = Path(r"c:\Users\li\Desktop\curosr\qianiu")
DEFAULT_IN = REPO / ".secrets" / "messages_live.jsonl"


def fmt_time(ms: int) -> str:
    if not ms:
        return "?"
    if ms > 1e12:  # ms
        return time.strftime("%H:%M:%S", time.localtime(ms / 1000))
    return time.strftime("%H:%M:%S", time.localtime(ms))


def fmt_event(ev: dict) -> str | None:
    """Return a printable line, or None if event should be skipped."""
    table = (ev.get("table") or "").lower()
    row = ev.get("row") or {}
    op = ev.get("op", "?")

    if table == "message":
        sender = row.get("sender", "?")
        receiver = row.get("receiver", "?")
        conv = (row.get("convcode") or "?")[:32]
        sendtime = row.get("sendtime") or row.get("sortedtime")
        text = row.get("searchtext") or row.get("summary") or "<no text>"
        mtype = row.get("msgtype", "?")
        msgid = row.get("uniqid", "?")
        # short preview
        preview = (text or "")[:60].replace("\n", " ")
        return (f"[{fmt_time(sendtime)}] {op:<7} type={mtype} "
                f"conv={conv}  {sender} → {receiver}\n"
                f"          uniqid={msgid}\n"
                f"          {preview!r}")
    elif table == "conversation":
        conv = row.get("convcode", "?")
        unread = row.get("unreadnumber", 0)
        last = (row.get("msg_content") or "")[:40]
        sender = row.get("msg_sender_id", "?")
        return f"[{fmt_time(row.get('msg_time'))}] CONV    conv={conv} unread={unread} from={sender} {last!r}"
    return None  # skip other tables by default


def follow_jsonl(path: Path, from_start: bool, follow: bool):
    """Yield events as dicts, optionally tailing the file forever."""
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()
    with path.open("r", encoding="utf-8", errors="ignore") as f:
        if not from_start:
            f.seek(0, 2)  # to end
        while True:
            line = f.readline()
            if not line:
                if not follow:
                    return
                time.sleep(0.3)
                continue
            line = line.strip()
            if not line:
                continue
            try:
                yield json.loads(line)
            except json.JSONDecodeError:
                continue


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--in", dest="inp", type=Path, default=DEFAULT_IN)
    ap.add_argument("--out", type=Path, help="also write deduped events to this JSONL")
    ap.add_argument("--shop", help="filter to events whose db path contains this substring (e.g. '6e4c' or 'd379')")
    ap.add_argument("--table", default="message",
                    help="comma-separated table names to show (default: message). use 'all' for everything")
    ap.add_argument("--no-dedupe", action="store_true", help="show every event, even duplicates")
    ap.add_argument("--no-follow", action="store_true", help="exit at end of file")
    ap.add_argument("--from-start", action="store_true", help="read from beginning instead of tail")
    ap.add_argument("--show-keys", action="store_true",
                    help="on first event, print all column names (for debugging field names)")
    args = ap.parse_args()

    show_tables = None if args.table == "all" else set(t.strip().lower() for t in args.table.split(","))
    seen_uniqids: set[str] = set()
    out_fp = args.out.open("a", encoding="utf-8") if args.out else None
    keys_printed = False

    print(f"[+] tailing {args.inp}")
    if args.shop: print(f"[+] shop filter: '{args.shop}'")
    if show_tables: print(f"[+] tables: {show_tables}")
    if not args.no_dedupe: print(f"[+] dedupe: ON (by uniqid)")
    print()

    n_total = 0
    n_shown = 0
    n_dup = 0

    try:
        for ev in follow_jsonl(args.inp, args.from_start, not args.no_follow):
            n_total += 1
            if args.shop and args.shop not in (ev.get("db") or ""):
                continue
            table = (ev.get("table") or "").lower()
            if show_tables is not None and table not in show_tables:
                continue

            row = ev.get("row") or {}

            # Print column-name diagnostic on first qualifying event
            if args.show_keys and not keys_printed:
                print(f"--- columns for table '{table}' ---")
                for k in row.keys():
                    val = row[k]
                    print(f"  {k}: {type(val).__name__}  sample={str(val)[:40]!r}")
                print()
                keys_printed = True

            # Dedupe by uniqid for messages
            if not args.no_dedupe and table == "message":
                uid = row.get("uniqid") or row.get("msgid")
                if uid:
                    if uid in seen_uniqids:
                        n_dup += 1
                        continue
                    seen_uniqids.add(uid)

            line = fmt_event(ev)
            if not line:
                continue
            print(line)
            n_shown += 1

            if out_fp:
                out_fp.write(json.dumps(ev, ensure_ascii=False) + "\n")
                out_fp.flush()

    except KeyboardInterrupt:
        print(f"\n[stop] total={n_total} shown={n_shown} dup={n_dup}")
        if out_fp:
            out_fp.close()


if __name__ == "__main__":
    sys.exit(main() or 0)
