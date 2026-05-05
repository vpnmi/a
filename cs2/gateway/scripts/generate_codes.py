"""
独立 CLI: 批量生成激活码并直接写入 DB.
用法:
  docker exec aizh-gateway python scripts/generate_codes.py \
      --platform grok --amount 1000 --count 50 \
      --note "淘宝订单 #12345" --output /tmp/codes.csv
"""
import argparse
import csv
import secrets
import sys

from app.db import SessionLocal
from app.models import ActivationCode, Platform

CHARSET = "23456789ABCDEFGHJKLMNPQRSTUVWXYZ"


def gen_code(platform: str, segments: int = 4, segment_len: int = 4) -> str:
    parts = ["".join(secrets.choice(CHARSET) for _ in range(segment_len)) for _ in range(segments)]
    return f"{platform.upper()}-{'-'.join(parts)}"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--platform", required=True, help="grok / gemini / claude / openai")
    ap.add_argument("--amount", type=int, required=True, help="面值 (分)")
    ap.add_argument("--count", type=int, required=True, help="数量")
    ap.add_argument("--note", default="", help="备注")
    ap.add_argument("--output", default=None, help="输出 csv 路径，不写则只 stdout")
    args = ap.parse_args()

    db = SessionLocal()
    try:
        p = db.query(Platform).filter(Platform.code == args.platform).first()
        if not p:
            print(f"ERROR: platform {args.platform} not found", file=sys.stderr)
            sys.exit(1)

        batch_id = f"b_{secrets.token_hex(4)}"
        rows = []
        for _ in range(args.count):
            code = gen_code(args.platform)
            while db.query(ActivationCode).filter(ActivationCode.code == code).first():
                code = gen_code(args.platform)
            ac = ActivationCode(
                code=code,
                platform=args.platform,
                amount_cents=args.amount,
                batch_id=batch_id,
                batch_note=args.note,
            )
            db.add(ac)
            rows.append((code, args.platform, args.amount, batch_id))
        db.commit()

        # 输出
        if args.output:
            with open(args.output, "w", newline="", encoding="utf-8") as f:
                w = csv.writer(f)
                w.writerow(["code", "platform", "amount_cents", "batch_id"])
                w.writerows(rows)
            print(f"wrote {args.count} codes to {args.output}, batch_id={batch_id}")
        else:
            for code, *_ in rows:
                print(code)
            print(f"--- {args.count} codes, batch_id={batch_id} ---")
    finally:
        db.close()


if __name__ == "__main__":
    main()
