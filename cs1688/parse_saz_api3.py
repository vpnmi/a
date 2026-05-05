# -*- coding: utf-8 -*-
"""分析 api3.saz：描述相关请求与首屏 HTML。"""
import zipfile
import re
import urllib.parse

saz_path = r"C:\Users\li\Desktop\zhuabao\api3.saz"
z = zipfile.ZipFile(saz_path, "r")

# 005 = 详情页 HTML
s = z.read("raw/005_s.txt").decode("utf-8", errors="replace")
body = s.split("\r\n\r\n", 1)[-1] if "\r\n\r\n" in s else s
cbu = body.count("cbu01.alicdn.com")
print("005 HTML: cbu01.alicdn.com 出现次数", cbu)
print("005 含 detailDescription:", "detailDescription" in body)
print("005 含 detailDescUrl:", "detailDescUrl" in body)
# 導出 detailDescription 附近 8000 字供檢查
idx = body.find("detailDescription")
if idx >= 0:
    with open("cs1688/api3_005_detailDescription_snippet.txt", "w", encoding="utf-8") as f:
        f.write(body[max(0, idx - 200):idx + 8000])
    print("已寫入 api3_005_detailDescription_snippet.txt")
for kw in ["detailDesc", "contentUrl", "descUrl", "offerDesc", "richText"]:
    i = body.find(kw)
    if i >= 0:
        print("  ", kw, "...", body[i:i+100].replace("\n", " "))

# 001 是点击详情 Tab
c001 = z.read("raw/001_c.txt").decode("utf-8", errors="replace")
print("\n001 请求:", c001.split("\n")[0][:120])

# 024 = od-product-description 组件
c024 = z.read("raw/024_c.txt").decode("utf-8", errors="replace")
print("\n024 请求:", c024.split("\n")[0][:120])

# mtop serviceName 列表
print("\nmtop offerdetail serviceName:")
for i in range(1, 240):
    name = "raw/%03d_c.txt" % i
    if name not in z.namelist():
        break
    data = z.read(name).decode("utf-8", errors="replace")
    if "mmga.offerdetail.service" not in data or "serviceName" not in data:
        continue
    if "data=" in data:
        idx = data.find("data=")
        part = data[idx:idx+500]
        try:
            val = urllib.parse.unquote(part.split("data=", 1)[1].split()[0])
            m = re.search(r'"serviceName"\s*:\s*"([^"]+)"', val)
            if m:
                print("  %03d %s" % (i, m.group(1)))
        except Exception:
            pass
z.close()
print("\n完成")
