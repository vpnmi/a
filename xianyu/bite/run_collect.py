#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
比特浏览器采集闲鱼商品详情 - 入口脚本

用法:
  python -m bite.run_collect 871206715990
  python -m bite.run_collect "https://www.goofish.com/item?id=871206715990"
  python -m bite.run_collect 871206715990 --browser-id xxx   # 指定已有窗口
  python -m bite.run_collect 871206715990 --no-reuse        # 不复用上次窗口，强制创建新窗口
  python -m bite.run_collect 871206715990 --raw             # 输出原始 API JSON
  python -m bite.run_collect 871206715990 --keep-open        # 采集完成后不关闭浏览器

前置:
  1. 比特浏览器已启动，API 地址 http://127.0.0.1:54345
  2. 可选：在 bite/proxies.txt 配置代理，挤爆时自动换 IP
  3. pip install playwright requests && playwright install chromium
"""
import sys
import os
import json
import argparse

# 确保项目根目录在 path 中
_script_dir = os.path.dirname(os.path.abspath(__file__))
_project_root = os.path.dirname(_script_dir)
sys.path.insert(0, _project_root)
os.chdir(_project_root)

from bite.collector import collect


def main():
    parser = argparse.ArgumentParser(description="比特浏览器采集闲鱼商品详情")
    parser.add_argument("item", help="商品 ID 或 URL")
    parser.add_argument("--browser-id", "-b", help="指定已有比特浏览器窗口 ID")
    parser.add_argument("--no-reuse", action="store_true", help="不复用上次创建的窗口，强制创建新窗口")
    parser.add_argument("--headless", action="store_true", help="无头模式（闲鱼可能检测，采集可能失败）")
    parser.add_argument("--off-screen", action="store_true", help="隐藏窗口（负坐标移出屏幕，不触发闲鱼检测）")
    parser.add_argument("--max-retry", "-n", type=int, default=3, help="挤爆时最大重试次数")
    parser.add_argument("--raw", "-r", action="store_true", help="输出原始 API JSON")
    parser.add_argument("--keep-open", "-k", action="store_true", help="采集完成后不关闭浏览器，便于观察")
    args = parser.parse_args()

    def log(msg):
        print(f"[bite] {msg}")

    result = collect(
        args.item,
        browser_id=args.browser_id,
        max_retry=args.max_retry,
        log_fn=log,
        keep_browser_open=args.keep_open,
        reuse_created=not args.no_reuse,
        headless=args.headless,
        off_screen=args.off_screen,
    )

    if result["ok"]:
        if args.raw:
            print(json.dumps(result["raw"], ensure_ascii=False, indent=2))
        else:
            from fetch_item_detail import _parse_detail
            try:
                parsed = _parse_detail(result["raw"])
                print(json.dumps(parsed, ensure_ascii=False, indent=2))
            except Exception:
                print(json.dumps(result["raw"], ensure_ascii=False, indent=2))
        sys.exit(0)
    else:
        print(f"采集失败: {result['error']}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
