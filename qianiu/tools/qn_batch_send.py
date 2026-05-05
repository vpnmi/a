"""
Excel/CSV 批量发消息 — 复刻你当年 F12 粘贴循环的体验,只是用 Python 跑。

CSV 格式(UTF-8,首行表头可选):
    to,msg
    tb423108116229,订单已发货 单号:SF001
    tb111111111111,感谢支持请确认收货

或 Excel(.xlsx,首行表头 to/msg):同上两列。

用法:
    python tools/qn_batch_send.py --file batch.csv
    python tools/qn_batch_send.py --file batch.xlsx --delay 2.0
"""

from __future__ import annotations

import argparse
import csv
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from qn_outbound import send_text


def load_csv(path: Path) -> list[tuple[str, str]]:
    rows = []
    with path.open(encoding="utf-8-sig", newline="") as f:
        reader = csv.reader(f)
        first = next(reader, None)
        if not first:
            return rows
        if first[0].strip().lower() in ("to", "buyer", "touid", "买家", "账号"):
            pass
        else:
            rows.append((first[0].strip(), first[1].strip()))
        for row in reader:
            if len(row) >= 2 and row[0].strip() and row[1].strip():
                rows.append((row[0].strip(), row[1].strip()))
    return rows


def load_xlsx(path: Path) -> list[tuple[str, str]]:
    from openpyxl import load_workbook
    wb = load_workbook(path, read_only=True)
    ws = wb.active
    rows = []
    for i, row in enumerate(ws.iter_rows(values_only=True)):
        if not row or not row[0]:
            continue
        if i == 0 and str(row[0]).strip().lower() in ("to", "buyer", "touid", "买家", "账号"):
            continue
        if len(row) >= 2 and row[0] and row[1]:
            rows.append((str(row[0]).strip(), str(row[1]).strip()))
    return rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--file", required=True, help="CSV or XLSX with to,msg columns")
    ap.add_argument("--delay", type=float, default=1.5, help="seconds between sends")
    ap.add_argument("--dry-run", action="store_true", help="only print, don't send")
    args = ap.parse_args()

    path = Path(args.file)
    if not path.is_file():
        print(f"[!] file not found: {path}", file=sys.stderr); sys.exit(1)

    rows = load_xlsx(path) if path.suffix.lower() in (".xlsx", ".xlsm") else load_csv(path)
    print(f"[+] loaded {len(rows)} rows from {path}")

    ok, fail = 0, 0
    for i, (to, msg) in enumerate(rows, 1):
        print(f"[{i}/{len(rows)}] → {to}: {msg[:50]}{'...' if len(msg) > 50 else ''}")
        if args.dry_run:
            ok += 1
            continue
        try:
            if send_text(to, msg):
                ok += 1
            else:
                fail += 1
                print(f"    [FAIL] send_text returned False for {to}")
        except Exception as e:
            fail += 1
            print(f"    [EXC] {e}")
        if i < len(rows):
            time.sleep(args.delay)

    print(f"\n[done] ok={ok} fail={fail}")


if __name__ == "__main__":
    main()
