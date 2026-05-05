# -*- coding: utf-8 -*-
"""分析 api2.saz 中与「描述」相关的请求。"""
import zipfile
import re
import os

saz_path = r"C:\Users\li\Desktop\zhuabao\api2.saz"
out_dir = os.path.join(os.path.dirname(__file__), "api2_saz_analysis")
os.makedirs(out_dir, exist_ok=True)

z = zipfile.ZipFile(saz_path, "r")
# 收集每个会话的请求行和 URL
sessions = []
for i in range(1, 190):
    name = "raw/%03d_c.txt" % i
    if name not in z.namelist():
        break
    data = z.read(name).decode("utf-8", errors="replace")
    first_line = data.split("\n")[0].strip() if data else ""
    sessions.append((i, first_line))

# 关键词：描述、详情、detail、desc、content
keywords = ["desc", "detail", "content", "offer", "1688", "detail.1688", "alicdn", "descUrl", "description"]
candidates = []
for idx, line in sessions:
    lower = line.lower()
    if any(k.lower() in lower for k in keywords):
        candidates.append((idx, line))

# 重点找可能拉取「详情描述」的：detail、desc、content、getDesc、offerDesc
desc_like = []
for idx, line in sessions:
    lower = line.lower()
    if "desc" in lower or "detail" in lower and "1688" in lower or "content" in lower and "offer" in lower:
        if "offer" in lower or "detail" in lower or "desc" in lower:
            desc_like.append((idx, line))

# 输出
with open(os.path.join(out_dir, "all_requests.txt"), "w", encoding="utf-8") as f:
    f.write("=== 所有请求（前 200 字符）===\n\n")
    for idx, line in sessions[:80]:
        f.write("%03d %s\n" % (idx, line[:200]))
    if len(sessions) > 80:
        f.write("\n... 共 %d 条\n" % len(sessions))

with open(os.path.join(out_dir, "desc_related.txt"), "w", encoding="utf-8") as f:
    f.write("=== 与 desc/detail/content 相关的请求 ===\n\n")
    for idx, line in desc_like:
        f.write("%03d %s\n" % (idx, line[:300]))
    f.write("\n共 %d 条\n" % len(desc_like))

# 再扫一遍：GET 且 URL 里带 desc 或 detail（非 detail.1688.com 主页）
get_desc_urls = []
for idx, line in sessions:
    if not line.upper().startswith("GET "):
        continue
    url = line.split(" ", 2)[1] if len(line.split()) >= 2 else ""
    if "desc" in url.lower() or ("detail" in url.lower() and "offer" not in url) or "content" in url.lower():
        get_desc_urls.append((idx, line[:400]))
    # 或 POST 且 body 可能含 description
with open(os.path.join(out_dir, "get_desc_urls.txt"), "w", encoding="utf-8") as f:
    f.write("=== GET 且 URL 含 desc/detail/content ===\n\n")
    for idx, line in get_desc_urls:
        f.write("%03d %s\n" % (idx, line))
    f.write("\n共 %d 条\n" % len(get_desc_urls))

# 打印前几条描述相关
print("描述相关请求数:", len(desc_like))
for idx, line in desc_like[:25]:
    print("%03d" % idx, line[:120])
print("\nGET+desc/detail URL 数:", len(get_desc_urls))
for idx, line in get_desc_urls[:15]:
    print("%03d" % idx, line[:120])

z.close()
print("\n结果已写入", out_dir)

# 从 002 详情页响应里找 detailDescUrl / descUrl
z2 = zipfile.ZipFile(saz_path, "r")
s = z2.read("raw/002_s.txt").decode("utf-8", errors="replace")
body = s.split("\r\n\r\n", 1)[-1] if "\r\n\r\n" in s else (s.split("\n\n", 1)[-1] if "\n\n" in s else s)
import re
for m in re.finditer(r'"([^"]*[Dd]esc[Uu]rl?[^"]*)"\s*:\s*"([^"]+)"', body):
    print("FOUND", m.group(1), "=>", m.group(2)[:120])
for m in re.finditer(r'"(https?://[^"]*desc[^"]*)"', body):
    print("URL desc", m.group(1)[:120])
# 找详情描述可能的关键字
for kw in ["offerDesc", "descModule", "detailDesc", "contentUrl", "descUrl"]:
    i = body.find(kw)
    if i >= 0:
        snippet = body[i : i + 180].replace("\n", " ")
        print("KW", kw, "...", snippet[:160])
z2.close()
