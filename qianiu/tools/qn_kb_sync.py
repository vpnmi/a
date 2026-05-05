"""人工 Q&A → FastGPT KB 自动同步。

工作流:
  1. 扫 SessionStore.messages 找相邻的 (买家 user → 人工 assistant) 对
  2. ai_decision 必须是 manual* 或 bridge_native* (确定人工,不收 AI 自答)
  3. 质量过滤:Q 长度 / A 长度 / 黑名单关键词
  4. 本地 hash 去重(data/kb_synced.json)避免重复推
  5. 调 FastGPT pushData API → 入 KB collection,语义检索自动生效

CLI:
  python tools/qn_kb_sync.py                    # dry-run 看候选
  python tools/qn_kb_sync.py --commit           # 真推
  python tools/qn_kb_sync.py --since-hours 168  # 只看最近 7 天
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Iterator

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DB   = PROJECT_ROOT / "data" / "qn_sessions.db"
SYNCED_FILE  = PROJECT_ROOT / "data" / "kb_synced.json"

# FastGPT 默认目标(可被 sidebar config 覆盖)
DEFAULT_BASE = "http://localhost:3300"
DEFAULT_KEY  = "fastgpt-aIbqPAERZcjlwNiCt7bKMOlMR0rSQz53PzuR186AsfFVKVfbpfD3f757t"
DEFAULT_DATASET    = "69f352d6de113837cf0f6abc"
DEFAULT_COLLECTION = "69f4bc7be4567e202e77805c"   # 📞 人工标准答案库

MIN_Q_LEN = 5    # 买家提问最少 5 字
MIN_A_LEN = 10   # 人工回答最少 10 字 (≤ 10 字大概率"好的"/"嗯"敷衍)
MAX_Q_LEN = 200  # 太长的咨询大概率夹杂订单详情,不适合做模板
MAX_A_LEN = 400

# 寒暄黑名单(Q 命中就跳,A 不进 KB 反正 system prompt 已能应付)
GREETING_Q_PATTERNS = (
    "你好", "在吗", "在不", "在么", "hi", "hello", "您好", "请问在吗",
    "上班", "下班", "几点", "客服在不在",
)
# 敷衍黑名单(A 命中就跳,这种答喂进 KB 也学不到东西)
LAZY_A_PATTERNS = (
    "稍等", "稍候", "等下", "稍后", "帮你查", "帮您查", "我看下",
    "我查下", "等我", "稍微等", "马上回", "让我看看",
)

# 人工来源前缀(白名单 — 只这些才算"人工")
HUMAN_AI_DECISIONS = ("manual", "bridge_native")
# AI 来源前缀(黑名单 — 自我循环)
AI_AI_DECISIONS = ("ai_brain",)


# ============== 本地去重 ==============

def _load_synced() -> dict:
    if not SYNCED_FILE.exists():
        return {}
    try:
        return json.loads(SYNCED_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _save_synced(state: dict) -> None:
    SYNCED_FILE.parent.mkdir(parents=True, exist_ok=True)
    SYNCED_FILE.write_text(json.dumps(state, ensure_ascii=False, indent=2),
                            encoding="utf-8")


def _hash_qa(q: str, a: str) -> str:
    return hashlib.sha1((q.strip() + "" + a.strip()).encode("utf-8")).hexdigest()[:16]


# ============== 抽取 ==============

def _is_human_decision(ad: str) -> bool:
    """是否人工(manual / bridge_native);AI 自答和 history 都排除。"""
    if not ad:
        return False
    ad = ad.lower()
    if any(ad.startswith(p) for p in AI_AI_DECISIONS):
        return False
    return any(ad.startswith(p) for p in HUMAN_AI_DECISIONS)


def _is_quality_q(q: str) -> tuple[bool, str]:
    q = q.strip()
    if len(q) < MIN_Q_LEN:
        return False, f"Q 太短({len(q)}<{MIN_Q_LEN})"
    if len(q) > MAX_Q_LEN:
        return False, f"Q 太长({len(q)}>{MAX_Q_LEN})"
    if q.startswith("[") and q.endswith("]"):     # [图片]/[file] 等纯 marker
        return False, "纯 marker"
    if q.startswith("[图片]"):
        return False, "纯图无文字"
    ql = q.lower()
    for pat in GREETING_Q_PATTERNS:
        if pat in ql:
            return False, f"寒暄({pat})"
    return True, ""


def _is_quality_a(a: str) -> tuple[bool, str]:
    a = a.strip()
    if len(a) < MIN_A_LEN:
        return False, f"A 太短({len(a)}<{MIN_A_LEN})"
    if len(a) > MAX_A_LEN:
        return False, f"A 太长({len(a)}>{MAX_A_LEN})"
    if a.startswith("[") and a.endswith("]"):
        return False, "纯 marker"
    al = a.lower()
    for pat in LAZY_A_PATTERNS:
        if pat in al:
            return False, f"敷衍({pat})"
    return True, ""


def extract_qa_pairs(db_path: Path, *, since_ts: int | None = None) -> Iterator[dict]:
    """扫 SessionStore,产出 (买家问 → 紧接的人工答) 对。

    规则:
    - 在同一 (shop, buyer) 序列里,direction='in'(role='user')之后,
      下一条 direction='out'(role='assistant')如果 ai_decision 是人工类,
      就视为这个买家问的人工标准答案。
    - 如果中间夹了别的 'in'(买家连发) → 用最后一条 'in' 配 'out'。
    """
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    where = ""
    args: list = []
    if since_ts:
        where = "WHERE sent_at >= ?"
        args.append(since_ts)
    rows = conn.execute(
        f"SELECT shop_nick, buyer_nick, direction, role, content, sent_at, ai_decision "
        f"FROM messages {where} ORDER BY shop_nick, buyer_nick, sent_at",
        args,
    ).fetchall()
    conn.close()

    # 按 (shop, buyer) 分组
    cur_key: tuple | None = None
    pending_q: dict | None = None
    for r in rows:
        key = (r["shop_nick"], r["buyer_nick"])
        if key != cur_key:
            cur_key = key
            pending_q = None

        direction = r["direction"]
        role      = r["role"]
        content   = (r["content"] or "").strip()
        ai_dec    = r["ai_decision"] or ""

        if not content:
            continue

        if direction == "in" and role == "user":
            # 买家发问 — 记下,等下一条 out 配对
            pending_q = {
                "q": content, "ts": r["sent_at"],
                "shop": r["shop_nick"], "buyer": r["buyer_nick"],
            }
        elif direction == "out" and role == "assistant":
            if pending_q is None:
                continue   # 没对应的 user,跳
            if not _is_human_decision(ai_dec):
                # AI 自答 — 这次的 q 不再保留(不让后面的人工答错配)
                pending_q = None
                continue
            yield {
                **pending_q,
                "a": content, "a_ts": r["sent_at"],
                "ai_decision": ai_dec,
            }
            pending_q = None     # 一个 q 只配一个 a


# ============== FastGPT 推送 ==============

def push_to_fastgpt(qa_list: list[dict], *,
                      base_url: str, api_key: str, collection_id: str,
                      training_type: str = "qa", batch: int = 50) -> dict:
    """批量 push 到 FastGPT KB。返回 {ok_count, fail_count, errors}。"""
    url = f"{base_url.rstrip('/')}/api/core/dataset/data/pushData"
    ok = 0
    fail = 0
    errors: list[str] = []

    for i in range(0, len(qa_list), batch):
        chunk = qa_list[i:i+batch]
        payload = {
            "collectionId": collection_id,
            "trainingType": training_type,
            "data": [{"q": item["q"], "a": item["a"]} for item in chunk],
        }
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(
            url, data=body, method="POST",
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                resp = json.loads(r.read())
            ins = (resp.get("data") or {}).get("insertLen", 0)
            ok += int(ins or 0)
            fail += len(chunk) - int(ins or 0)
        except urllib.error.HTTPError as e:
            try:
                err_body = e.read().decode("utf-8", errors="replace")
            except Exception:
                err_body = "(unreadable)"
            errors.append(f"HTTP {e.code}: {err_body[:300]}")
            fail += len(chunk)
        except Exception as e:
            errors.append(f"{type(e).__name__}: {e}")
            fail += len(chunk)

    return {"ok": ok, "fail": fail, "errors": errors}


# ============== 主流程 ==============

def run_sync(*, db_path: Path = DEFAULT_DB, base_url: str = DEFAULT_BASE,
              api_key: str = DEFAULT_KEY, collection_id: str = DEFAULT_COLLECTION,
              since_hours: int | None = None, commit: bool = False,
              verbose: bool = True) -> dict:
    """主入口。dry-run 默认,commit=True 才真推。"""
    log = (lambda s: print(s, file=sys.stderr, flush=True)) if verbose else (lambda s: None)
    since_ts = int(time.time()) - since_hours * 3600 if since_hours else None

    log(f"[kb_sync] db={db_path}  since_hours={since_hours}  commit={commit}")
    log(f"[kb_sync] target collection={collection_id}")

    synced = _load_synced()
    log(f"[kb_sync] 本地已同步 hash 数: {len(synced)}")

    raw_pairs = list(extract_qa_pairs(db_path, since_ts=since_ts))
    log(f"[kb_sync] raw 候选对: {len(raw_pairs)}")

    # 过滤
    skipped = {"短Q": 0, "短A": 0, "寒暄": 0, "敷衍": 0, "marker": 0,
                "去重(本地)": 0, "其他": 0}
    keep: list[dict] = []
    for p in raw_pairs:
        ok_q, why_q = _is_quality_q(p["q"])
        if not ok_q:
            if "短" in why_q:        skipped["短Q"] += 1
            elif "寒暄" in why_q:    skipped["寒暄"] += 1
            elif "marker" in why_q: skipped["marker"] += 1
            else:                    skipped["其他"] += 1
            continue
        ok_a, why_a = _is_quality_a(p["a"])
        if not ok_a:
            if "短" in why_a:        skipped["短A"] += 1
            elif "敷衍" in why_a:    skipped["敷衍"] += 1
            elif "marker" in why_a: skipped["marker"] += 1
            else:                    skipped["其他"] += 1
            continue
        h = _hash_qa(p["q"], p["a"])
        if h in synced:
            skipped["去重(本地)"] += 1
            continue
        p["_hash"] = h
        keep.append(p)

    log(f"[kb_sync] 过滤后入库候选: {len(keep)}")
    log(f"[kb_sync] skipped: {skipped}")

    if verbose:
        for p in keep[:10]:
            log(f"  Q: {p['q'][:60]}")
            log(f"  A: {p['a'][:80]}")
            log(f"     ({p['shop']} | {p['buyer']} | {p['ai_decision']})")
            log("")
        if len(keep) > 10:
            log(f"  ... (+{len(keep)-10} 条略)")

    if not commit:
        log(f"[kb_sync] dry-run — 加 --commit 真推")
        return {"candidates": len(keep), "pushed": 0, "skipped": skipped}

    if not keep:
        log(f"[kb_sync] 无候选可推 — done")
        return {"candidates": 0, "pushed": 0, "skipped": skipped}

    log(f"[kb_sync] 推送 {len(keep)} 条 → FastGPT...")
    r = push_to_fastgpt(keep, base_url=base_url, api_key=api_key,
                          collection_id=collection_id)
    log(f"[kb_sync] 推送结果:ok={r['ok']} fail={r['fail']}")
    for e in r["errors"][:5]:
        log(f"  err: {e}")

    # 标记本地为已同步
    if r["ok"] > 0:
        now = int(time.time())
        for p in keep[:r["ok"]]:
            synced[p["_hash"]] = {
                "ts": now,
                "shop": p["shop"], "buyer": p["buyer"],
                "q_preview": p["q"][:40], "ai_decision": p["ai_decision"],
            }
        _save_synced(synced)
        log(f"[kb_sync] 本地已同步表更新:+{r['ok']} → 总 {len(synced)}")

    return {"candidates": len(keep), "pushed": r["ok"], "failed": r["fail"],
             "skipped": skipped, "errors": r["errors"]}


# ============== CLI ==============

def main():
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="人工 Q&A → FastGPT KB 同步")
    ap.add_argument("--db", default=str(DEFAULT_DB))
    ap.add_argument("--base", default=DEFAULT_BASE, help="FastGPT base URL")
    ap.add_argument("--key", default=DEFAULT_KEY, help="FastGPT API key")
    ap.add_argument("--collection", default=DEFAULT_COLLECTION, help="目标 collectionId")
    ap.add_argument("--since-hours", type=int, default=None,
                    help="只扫最近 N 小时的对话(默认全量)")
    ap.add_argument("--commit", action="store_true", help="真推(默认 dry-run)")
    args = ap.parse_args()

    r = run_sync(
        db_path=Path(args.db), base_url=args.base, api_key=args.key,
        collection_id=args.collection, since_hours=args.since_hours,
        commit=args.commit,
    )
    print(f"\n[done] {json.dumps(r, ensure_ascii=False)}")


if __name__ == "__main__":
    main()
