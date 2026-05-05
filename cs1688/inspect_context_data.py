# -*- coding: utf-8 -*-
import re
with open("captured_api/01_detail_html.html", "r", encoding="utf-8", errors="ignore") as f:
    html = f.read()
idx = html.find("window.contextPath,")
if idx == -1:
    print("no contextPath")
else:
    start = html.find("{", idx)
    depth = 0
    for i in range(start, min(start + 1200000, len(html))):
        c = html[i]
        if c == "{": depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                break
    chunk = html[start:i+1]
    m = re.search(r'"result"\s*:\s*\{\s*"data"\s*:\s*\{', chunk)
    if m:
        data_start = chunk.find("{", m.end())
        depth = 0
        for j in range(data_start, min(data_start + 500000, len(chunk))):
            c = chunk[j]
            if c == "{": depth += 1
            elif c == "}":
                depth -= 1
                if depth == 0:
                    break
        data_block = chunk[data_start:j+1]
        for m in re.finditer(r'"([^"]+)"\s*:\s*\{', data_block):
            print(m.group(1))
        # also search for "xxxImage" or "xxxPic" in full html
        print("--- keys with Image/Pic in data block ---")
        for m in re.finditer(r'"([^"]*[Ii]mage[^"]*)"\s*:', data_block):
            print("  ", m.group(1))
        for m in re.finditer(r'"([^"]*[Pp]ic[^"]*)"\s*:', data_block):
            print("  pic:", m.group(1))

    # dump gallery section from full context chunk
    gi = chunk.find('"gallery"')
    if gi >= 0:
        print("--- gallery snippet (3000 chars) ---")
        print(chunk[gi:gi+3000])
    # search for specId + image in chunk
    import re as re2
    for m in re2.finditer(r'"specId"\s*:\s*["\']?(\d+)["\']?\s*[,}\]]\s*[^}]*?"(?:imageUrl|picUrl|image)"\s*:\s*"([^"]+)"', chunk):
        print("specId->image:", m.group(1), m.group(2)[:80])
    for m in re2.finditer(r'"(?:imageUrl|picUrl|image)"\s*:\s*"([^"]+)"[^}]*?"specId"\s*:\s*["\']?(\d+)', chunk):
        print("image->specId:", m.group(2), m.group(1)[:80])
    # search skuMapOriginal item structure (one item)
    si = chunk.find('"skuMapOriginal"')
    if si >= 0:
        print("--- skuMapOriginal first item (800 chars) ---")
        # find first { after [
        arr_start = chunk.find("[", si)
        if arr_start >= 0:
            item_start = chunk.find("{", arr_start)
            if item_start >= 0:
                depth = 0
                for k in range(item_start, min(item_start + 2000, len(chunk))):
                    if chunk[k] == "{": depth += 1
                    elif chunk[k] == "}":
                        depth -= 1
                        if depth == 0:
                            print(chunk[item_start:k+1][:800])
                            break
