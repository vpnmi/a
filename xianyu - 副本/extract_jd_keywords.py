# -*- coding: utf-8 -*-
"""从 京东关键字.txt 提取商品关键字，去掉含京东/描述的关键字，写回原文件。"""
import re
import urllib.parse
from pathlib import Path

path = Path(r"c:\Users\li\Desktop\京东关键字.txt")
text = path.read_text(encoding="utf-8")

# 1) 从 <a class="cate_menu_lk" ...>文字</a> 提取
link_texts = re.findall(r'class="cate_menu_lk"[^>]*>([^<]+)</a>', text)
# 2) 从 keyword=xxx 提取（URL 解码）
keyword_in_url = re.findall(r'keyword=([^&"\s]+)', text)
decoded = []
for k in keyword_in_url:
    try:
        decoded.append(urllib.parse.unquote(k))
    except Exception:
        decoded.append(k)
# 3) 从 "title":"xxx" 提取（json_param 里的 title）
title_in_json = re.findall(r'"title"\s*:\s*"([^"]+)"', text)

all_keywords = set()
for w in link_texts + decoded + title_in_json:
    w = w.strip()
    if not w or len(w) > 50:  # 忽略空或过长（多半是整句描述）
        continue
    if "京东" in w or "描述" in w:
        continue
    # 仅保留像商品/类目名的：主要是中文、数字、少量英文与符号
    if re.search(r'[\u4e00-\u9fff]', w):
        all_keywords.add(w)

# 按原出现顺序排序（以 link_texts 为主），然后每行一个写回
seen = set()
ordered = []
for w in link_texts + decoded + title_in_json:
    w = w.strip()
    if not w or len(w) > 50:
        continue
    if "京东" in w or "描述" in w:
        continue
    if w in seen:
        continue
    if re.search(r'[\u4e00-\u9fff]', w):
        seen.add(w)
        ordered.append(w)

out = "\n".join(ordered)
path.write_text(out, encoding="utf-8")
print(f"已提取 {len(ordered)} 个商品关键字，已写回: {path}")
