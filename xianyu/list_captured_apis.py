# -*- coding: utf-8 -*-
"""列出 zhuabao2 抓包中可重放的接口（排除 CONNECT）"""
import os

raw = os.path.join("zhuabao2_extracted", "raw")
if not os.path.isdir(raw):
    print("请先解压 zhuabao2.saz 到 zhuabao2_extracted")
    exit(1)

c_files = sorted(
    [f for f in os.listdir(raw) if f.endswith("_c.txt")],
    key=lambda x: int(x.split("_")[0]),
)

print("=== zhuabao2 抓包中可重放的接口（非 CONNECT）===\n")
for f in c_files:
    path = os.path.join(raw, f)
    with open(path, "r", encoding="utf-8", errors="ignore") as fp:
        first = fp.readline().strip()
    if first.startswith("CONNECT "):
        continue
    num = f.split("_")[0]
    method = first.split()[0] if first else ""
    url = first.split(None, 1)[1].split()[0] if len(first.split(None, 1)) > 1 else ""
    print("会话 {}  {}  {}".format(num, method, url))
print("\n以上为可复制 Raw 并在 Python 里重放的请求。")
