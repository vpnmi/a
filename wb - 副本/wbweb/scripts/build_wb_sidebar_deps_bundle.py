# -*- coding: utf-8 -*-
"""
将侧栏/店铺/仓库依赖的多个 JS 合并为单一文件，减少 HTTP/1.1 下同源并发连接排队（避免 wb-web-utils 等长时间「待处理」）。

用法（在仓库内）:
  python wb/wbweb/scripts/build_wb_sidebar_deps_bundle.py

输出: wb/wbweb/js/wb-sidebar-deps-bundle.js
修改依赖顺序时请同步更新本脚本中的 PARTS。
"""
from __future__ import annotations

import os

_WEB_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_JS = os.path.join(_WEB_ROOT, "js")
_OUT = os.path.join(_JS, "wb-sidebar-deps-bundle.js")

PARTS = [
    "wb-web-utils.js",
    "shop-select-shared.js",
    "wb-simple-select.js",
    "wb-shop-select-ui.js",
    "wb-global-shop.js",
    "wb-global-warehouse.js",
]

BANNER = (
    "/**\n"
    " * 由 scripts/build_wb_sidebar_deps_bundle.py 生成，请勿手改。\n"
    " * 合并: " + ", ".join(PARTS) + "\n"
    " */\n"
)


def main() -> None:
    chunks = [BANNER]
    for name in PARTS:
        path = os.path.join(_JS, name)
        with open(path, "r", encoding="utf-8") as f:
            body = f.read().rstrip() + "\n"
        chunks.append(f"\n/* --- begin {name} --- */\n")
        chunks.append(body)
        chunks.append(f"/* --- end {name} --- */\n")
    out = "".join(chunks)
    with open(_OUT, "w", encoding="utf-8", newline="\n") as f:
        f.write(out)
    print(f"Wrote {_OUT} ({len(out)} bytes)")


if __name__ == "__main__":
    main()
