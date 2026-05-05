# Parse Fiddler .saz to find upload requests (main vs SKU)
import zipfile
import os
import re

saz_path = r"c:\Users\li\Desktop\zhuabao\shang.saz"
out_path = os.path.join(os.path.dirname(saz_path), "saz_parsed.txt")

os.makedirs(os.path.dirname(out_path), exist_ok=True)
z = zipfile.ZipFile(saz_path, "r")

lines = []
for i in range(1, 55):
    m_name = "raw/%02d_m.xml" % i
    c_name = "raw/%02d_c.txt" % i
    if m_name not in z.namelist():
        continue
    meta = z.read(m_name).decode("utf-8-sig", errors="ignore")
    # Get first line of request (URL/method) from _c.txt
    if c_name in z.namelist():
        req = z.read(c_name).decode("utf-8-sig", errors="ignore")
        first_line = req.split("\n")[0] if req else ""
        headers = req.split("\n\n")[0] if "\n\n" in req else req[:500]
    else:
        first_line = ""
        headers = ""
    # Look for upload / stream / goofish
    if "upload" in meta.lower() or "upload" in first_line.lower() or "stream-upload" in first_line or "goofish" in first_line or (i <= 15 and "POST" in first_line):
        lines.append("========== #%02d ==========" % i)
        lines.append("meta: " + meta[:500].replace("\n", " "))
        lines.append("request first: " + first_line)
        lines.append("request headers (snippet): " + headers[:1200])
        lines.append("")

with open(out_path, "w", encoding="utf-8") as f:
    f.write("\n".join(lines))

z.close()
print("Wrote", out_path)
