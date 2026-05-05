"""
Dump complete UIA tree for ALL Qianniu top-level windows to a single file.

For each window, record:
  - window properties (name, class, hwnd, rect, process_id)
  - flat node list (depth, control_type, name, automation_id, rect, has_pattern)

Output: tools/out/uia_full_dump.txt  (UTF-8)

Companion analyzer: dump_full_uia_tree.py --analyze  reads the file and
prints stats: top control types, common names, depth distribution, node
clusters by rect Y-coordinate (which roughly maps to visual layout).
"""

from __future__ import annotations

import argparse
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

OUT_PATH = Path("tools/out/uia_full_dump.txt")


def collect():
    import uiautomation as auto
    import psutil

    qn_pids = set()
    for p in psutil.process_iter(["pid", "name"]):
        n = (p.info.get("name") or "").lower()
        if any(k in n for k in ("aliworkbench", "alirender")):
            qn_pids.add(p.info["pid"])
    print(f"[+] qn pids: {sorted(qn_pids)}", file=sys.stderr)

    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    out = OUT_PATH.open("w", encoding="utf-8", errors="replace")

    root = auto.GetRootControl()
    win_count = 0
    total_nodes = 0
    for w in root.GetChildren():
        try:
            pid = w.ProcessId
            if pid not in qn_pids:
                continue
            cls = w.ClassName
            nm = w.Name or "(no name)"
            try:
                rect = w.BoundingRectangle
                wsize = (rect.right - rect.left, rect.bottom - rect.top)
            except Exception:
                wsize = (0, 0)
            win_count += 1
            print(f"\n{'='*100}", file=out)
            print(f"WINDOW #{win_count}", file=out)
            print(f"  pid       = {pid}", file=out)
            print(f"  hwnd      = {hex(w.NativeWindowHandle)}", file=out)
            print(f"  class     = {cls}", file=out)
            print(f"  name      = {nm}", file=out)
            print(f"  size      = {wsize[0]}x{wsize[1]}", file=out)
            print(f"  rect      = ({rect.left},{rect.top})-({rect.right},{rect.bottom})", file=out)
            print(f"{'='*100}", file=out)

            count = [0]

            def rec(c, d=0):
                if d > 50 or count[0] > 50000:
                    return
                count[0] += 1
                try:
                    ct = c.ControlTypeName
                    nm_inner = (c.Name or "").strip()
                    aid = ""
                    try:
                        aid = c.AutomationId or ""
                    except Exception:
                        pass
                    try:
                        r = c.BoundingRectangle
                        rect_str = f"({r.left},{r.top}) {r.right - r.left}x{r.bottom - r.top}"
                    except Exception:
                        rect_str = "?"
                    if nm_inner and len(nm_inner) > 200:
                        nm_inner = nm_inner[:200] + "...[truncated]"
                    nm_quoted = nm_inner.replace("\n", "\\n").replace("\r", "\\r")
                    print(f"  {' '*d}[{d:2d}] {ct:25s} aid={aid[:30]:30s} rect={rect_str:35s} name={nm_quoted!r}", file=out)
                except Exception as e:
                    print(f"  {' '*d}[{d:2d}] (read error: {e})", file=out)
                try:
                    for ch in c.GetChildren():
                        rec(ch, d + 1)
                except Exception:
                    pass

            rec(w)
            total_nodes += count[0]
            print(f"\n  → total {count[0]} nodes in this window", file=out)
        except Exception as e:
            print(f"\n[!] window enum error: {e}", file=out)
    out.close()
    print(f"[+] {win_count} windows, {total_nodes} total nodes → {OUT_PATH}")


# ---------- analyzer ----------

NODE_RE = re.compile(
    r"^\s*\[(?P<depth>\d+)\] (?P<ct>\S+)\s+aid=(?P<aid>.{30}) rect=(?P<rect>\(.*?\) \d+x\d+)\s+name=(?P<name>.+)$"
)
WIN_HEADER_RE = re.compile(r"^WINDOW #(\d+)$")


def analyze():
    if not OUT_PATH.is_file():
        print(f"[!] {OUT_PATH} not found; run without --analyze first")
        return
    data = OUT_PATH.read_text(encoding="utf-8", errors="replace")

    windows = []  # list of {props, nodes}
    cur = None
    cur_meta = []
    for line in data.splitlines():
        if WIN_HEADER_RE.match(line):
            if cur is not None:
                windows.append(cur)
            cur = {"meta": [], "nodes": []}
            continue
        if cur is None:
            continue
        m = NODE_RE.match(line)
        if m:
            cur["nodes"].append({
                "depth": int(m.group("depth")),
                "ct": m.group("ct"),
                "aid": m.group("aid").strip(),
                "rect": m.group("rect"),
                "name": m.group("name").strip("'\""),
            })
        elif line.startswith("  "):
            # window meta lines
            cur["meta"].append(line.strip())
    if cur is not None:
        windows.append(cur)

    print(f"[+] parsed {len(windows)} windows from dump")
    for i, w in enumerate(windows, 1):
        nodes = w["nodes"]
        print(f"\n{'='*70}")
        print(f"WINDOW #{i}  ({len(nodes)} nodes)")
        for line in w["meta"][:6]:
            print(f"  {line}")
        if not nodes:
            print(f"  (no nodes)")
            continue

        # control type distribution
        ct_counter = Counter(n["ct"] for n in nodes)
        print(f"\n  控件类型分布(top 10):")
        for ct, c in ct_counter.most_common(10):
            print(f"    {ct:25s} × {c}")

        # 深度分布
        depth_counter = Counter(n["depth"] for n in nodes)
        print(f"\n  深度分布(深度 → 节点数):")
        for d in sorted(depth_counter):
            print(f"    d={d:2d}  × {depth_counter[d]}")

        # 名称长度统计
        named_nodes = [n for n in nodes if n["name"] and n["name"] != "''"]
        print(f"\n  有 name 的节点: {len(named_nodes)} / {len(nodes)}")

        # 关键模式识别
        hits = {
            "买家昵称": 0,           # 客户信息卡片
            "@cntaobao": 0,
            "AI咨询摘要": 0,         # AI 摘要面板
            "正在接待": 0,           # tab
            "全部买家": 0,           # tab
            "已读": 0,               # 消息状态
            "菜单": 0,               # 消息菜单
            "买家信用": 0,
            "千牛消息聊天": 0,        # CEF chat document
            "TreeItem": 0,
            "时间戳头(ts+nick)": 0,
            "时间戳头(nick+ts)": 0,
            "聊天列表": 0,
        }
        TS = r"\d{4}-\d{1,2}-\d{1,2} \d{1,2}:\d{2}:\d{2}"
        NICK = r"(?:tb|cntaobao|cntalk)\w+(?::[^\s]+)?"
        for n in nodes:
            nm = n["name"]
            if not nm:
                continue
            for k in ["买家昵称", "@cntaobao", "AI咨询摘要", "正在接待", "全部买家", "已读", "菜单", "买家信用", "千牛消息聊天", "聊天列表"]:
                if k in nm:
                    hits[k] += 1
            if n["ct"] == "TreeItemControl":
                hits["TreeItem"] += 1
            if re.match(rf"^{TS}{NICK}$", nm):
                hits["时间戳头(ts+nick)"] += 1
            elif re.match(rf"^{NICK}{TS}$", nm):
                hits["时间戳头(nick+ts)"] += 1

        print(f"\n  关键模式命中:")
        for k, c in hits.items():
            if c > 0:
                print(f"    {k:25s} × {c}")

        # rect Y 集群(粗略可视化)
        ys = []
        for n in nodes:
            m = re.match(r"\((-?\d+),(-?\d+)\)", n["rect"])
            if m:
                ys.append(int(m.group(2)))
        if ys:
            print(f"\n  Y 坐标范围: {min(ys)} ~ {max(ys)}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--analyze", action="store_true", help="analyze previously-dumped tree")
    args = ap.parse_args()
    if args.analyze:
        analyze()
    else:
        collect()
        print(f"\n[+] now run: python tools/dump_full_uia_tree.py --analyze")


if __name__ == "__main__":
    main()
