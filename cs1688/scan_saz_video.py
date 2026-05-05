# -*- coding: utf-8 -*-
"""扫描 saz 抓包里与视频相关的请求和响应。"""
import zipfile
import re

saz_path = r"C:\Users\li\Desktop\zhuabao\api4.saz"
z = zipfile.ZipFile(saz_path, "r")

# 1) 请求 URL 含 video / mp4 / cloud.video
print("=== 请求 URL 含 video/mp4/cloud.video ===")
for i in range(1, 600):
    name = "raw/%03d_c.txt" % i
    if name not in z.namelist():
        break
    data = z.read(name).decode("utf-8", errors="replace")
    first_line = data.split("\n")[0] if data else ""
    if "video" in first_line.lower() or "mp4" in first_line.lower() or "cloud.video" in first_line.lower():
        print("%03d %s" % (i, first_line[:160]))

# 2) 响应体含 cloud.video.taobao.com 或 .mp4
print("\n=== 响应体含 cloud.video.taobao.com 或 视频 URL ===")
for i in range(1, 600):
    name = "raw/%03d_s.txt" % i
    if name not in z.namelist():
        break
    data = z.read(name).decode("utf-8", errors="replace")
    body = data.split("\r\n\r\n", 1)[-1] if "\r\n\r\n" in data else data
    if "cloud.video.taobao.com" in body or (".mp4" in body and "video" in body[:500].lower()):
        first = data.split("\n")[0][:100]
        urls = re.findall(r"https://cloud\.video\.taobao\.com[^\s\"'<>]+\.mp4", body)
        print("%03d %s" % (i, first))
        for u in urls[:3]:
            print("    -> %s" % u[:100])
        if not urls and "cloud.video" in body:
            idx = body.find("cloud.video")
            print("    ... %s" % body[max(0,idx-20):idx+120].replace("\n"," "))

# 3) 响应体含 <video 或 "detail-video" 或 video-wapper
print("\n=== 响应体含 <video / detail-video / video-wapper ===")
for i in range(1, 600):
    name = "raw/%03d_s.txt" % i
    if name not in z.namelist():
        break
    data = z.read(name).decode("utf-8", errors="replace")
    body = data.split("\r\n\r\n", 1)[-1] if "\r\n\r\n" in data else data
    if "<video" in body or "detail-video" in body or "video-wapper" in body or "video-wrapper" in body:
        first = data.split("\n")[0][:100]
        print("%03d %s" % (i, first))
        m = re.search(r"<video[^>]+>", body)
        if m:
            print("    tag: %s" % m.group(0)[:150])
        m = re.search(r'src\s*=\s*["\']?(https://cloud[^"\']+\.mp4)', body)
        if m:
            print("    src: %s" % m.group(1)[:100])

# 4) 058 getVideoById 响应结构
print("\n=== 058 getVideoById 响应摘要 ===")
try:
    s058 = z.read("raw/058_s.txt").decode("utf-8", errors="replace")
    body = s058.split("\r\n\r\n", 1)[-1] if "\r\n\r\n" in s058 else s058
    # JSONP: axiosJsonpCallback1({...})
    import json
    m = re.search(r"axiosJsonpCallback1\s*\(\s*(\{[\s\S]*\})\s*\)", body)
    if m:
        js = json.loads(m.group(1))
        with open("cs1688/api4_058_video_response.txt", "w", encoding="utf-8") as f:
            f.write(json.dumps(js, ensure_ascii=False, indent=2)[:3000])
        print("058 响应已写入 api4_058_video_response.txt")
        if isinstance(js, dict):
            for k, v in list(js.items())[:15]:
                print("  %s: %s" % (k, str(v)[:80]))
    else:
        print("058 body 前500字:", body[:500].replace("\r", " ").replace("\n", " "))
except Exception as e:
    print("058 解析异常:", e)

z.close()
print("\n完成")
