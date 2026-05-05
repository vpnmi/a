import re
from collections import Counter
from pathlib import Path


LOG = Path(r"c:\Users\li\Desktop\curosr\qianiu\.secrets\file_io.log")
OUT = Path(r"c:\Users\li\Desktop\curosr\qianiu\tools\file_io_summary.txt")


def parse():
    if not LOG.exists() or LOG.stat().st_size == 0:
        return "file_io.log empty - no I/O captured\n"

    text = LOG.read_text(encoding="utf-8", errors="ignore")
    opens = re.findall(r"\[OPEN\]\s+handle=\S+\s+(.+?)\n\s+callers:\s+(.+)", text)
    writes = re.findall(r"\[WRITE\]\s+handle=\S+\s+(\d+)B\s+(.+?)\n\s+callers:\s+(.+)", text)
    reads = re.findall(r"\[READ\]\s+handle=\S+\s+(\d+)B\s+(.+?)\n\s+callers:\s+(.+)", text)

    lines = []
    lines.append(f"=== OPEN events: {len(opens)} ===")
    lines.append(f"=== WRITE events: {len(writes)} ===")
    lines.append(f"=== READ events: {len(reads)} ===")
    lines.append("")

    open_counts = Counter()
    for path, first_caller in opens:
        first = first_caller.split("←")[0].strip()
        mod = first.split("!")[0]
        open_counts[(mod, Path(path.strip()).name)] += 1

    lines.append("Top OPEN by first caller module:")
    for (mod, fname), n in open_counts.most_common(20):
        lines.append(f"  {mod:<25s} opens  {fname:<40s} x{n}")
    lines.append("")

    write_counts = Counter()
    write_bytes = Counter()
    for sz, path, first_caller in writes:
        first = first_caller.split("←")[0].strip()
        mod = first.split("!")[0]
        fname = Path(path.strip()).name
        write_counts[(mod, fname)] += 1
        write_bytes[(mod, fname)] += int(sz)

    lines.append("Top WRITE by first caller module:")
    for (mod, fname), n in write_counts.most_common(20):
        kb = write_bytes[(mod, fname)] / 1024.0
        lines.append(f"  {mod:<25s} writes {fname:<40s} x{n} total={kb:.1f} KB")
    lines.append("")

    im_hits = [(path, caller) for path, caller in opens if "im.sqlite" in path.lower()]
    msg_hits = [(path, caller) for path, caller in opens if "message-" in path.lower()]
    lines.append(f"im.sqlite OPEN hits: {len(im_hits)}")
    for path, caller in im_hits[:20]:
        lines.append(f"  {path}")
        lines.append(f"    callers: {caller}")
    lines.append("")
    lines.append(f"message-*.db OPEN hits: {len(msg_hits)}")
    for path, caller in msg_hits[:20]:
        lines.append(f"  {path}")
        lines.append(f"    callers: {caller}")
    lines.append("")

    return "\n".join(lines) + "\n"


def main():
    report = parse()
    OUT.write_text(report, encoding="utf-8")
    print(report)


if __name__ == "__main__":
    main()
