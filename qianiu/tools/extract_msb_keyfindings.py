import re
from pathlib import Path


text = Path(r"c:\Users\li\Desktop\curosr\qianiu\tools\msb_deep.txt").read_text(
    encoding="utf-8", errors="ignore"
)

lines = []
lines.append("--- DLL with most SQL DML hits ---")
for m in re.finditer(r"={20,}\n(\S+\.dll).+?\n={20,}(.+?)(?=\n={20,}|\Z)", text, re.DOTALL):
    name = m.group(1)
    body = m.group(2)
    sql_dml_match = re.search(r"--- sql_dml \((\d+) hits", body)
    libaim_match = re.search(r"--- libaim_paths \((\d+) hits", body)
    sqlite_api_match = re.search(r"--- sqlite_api_strings \((\d+) hits", body)
    lines.append(
        f"  {name:<25s} sql_dml={sql_dml_match.group(1) if sql_dml_match else 0:>4} "
        f"libaim={libaim_match.group(1) if libaim_match else 0:>4} "
        f"sqlite_api={sqlite_api_match.group(1) if sqlite_api_match else 0:>4}"
    )

lines.append("")
lines.append("--- INSERT INTO message-related strings (across all DLLs) ---")
matches = re.findall(r"×\d+\s+(INSERT[^\n]+)", text)
seen = set()
for s in matches:
    low = s.lower()
    if ("message" in low or "msg" in low or "chat" in low) and s not in seen:
        seen.add(s)
        lines.append(f"  {s[:200]}")

lines.append("")
lines.append("--- im.sqlite / libaim references ---")
for line in text.splitlines():
    ll = line.lower()
    if "im.sqlite" in ll or "libaim" in ll or "@cntaobao" in line:
        lines.append(f"  {line.strip()[:200]}")

out = Path(r"c:\Users\li\Desktop\curosr\qianiu\tools\msb_keyfindings.txt")
out.write_text("\n".join(lines) + "\n", encoding="utf-8")
print("\n".join(lines))
