# -*- coding: utf-8 -*-
"""
Wildberries 卖家门户地图网点：GET v4/portal/map/offices，将 JSON 流式保存到 wb/。

响应体按块写入磁盘（默认每 256KB 刷盘），断流时尽量保留已下载部分；不完整时退出码为 2。

凭证（优先级：命令行 > 环境变量 > 终端交互粘贴）：
  -a / --auth     AuthorizeV3 整段 JWT
  -c / --cookie   Cookie 整段
  或环境变量：WB_PORTAL_AUTHV3、WB_PORTAL_COOKIE
  若仍缺：运行后会提示在终端粘贴（勿把凭证提交 git）

可选环境变量：
  WB_PORTAL_OFFICE_TYPES、WB_PORTAL_OUT、WB_PORTAL_WB_SELLER_LK（部分账号需要）

用法（项目根 curosr）：
  python -u -m wb.fetch_portal_offices
  （-u 减少输出缓冲；若像卡住，先确认粘贴 Cookie 后已按 Enter）
  python -m wb.fetch_portal_offices -a \"JWT\" -c \"cookie...\"
  python -m wb.fetch_portal_offices -t pp
"""
from __future__ import annotations

import argparse
import http.client
import json
import os
import socket
import sys
import threading
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

_PORTAL_OFFICES_URL = (
    "https://marketplace.wildberries.ru/ns/offices-map/marketplace-remote-wh"
    "/api/v4/portal/map/offices"
)


def _looks_like_jwt(s: str) -> bool:
    t = (s or "").strip()
    return len(t) > 40 and t.startswith("eyJ")


def _looks_like_browser_cookie(s: str) -> bool:
    """与 JWT（eyJ…两段点号）区分：Cookie 多为 name=value; name2=value2。"""
    t = (s or "").strip()
    if ";" not in t or "=" not in t:
        return False
    if _looks_like_jwt(t):
        return False
    return (
        "_wbauid=" in t
        or "external-locale=" in t
        or "cfidsw-wb=" in t
        or "x-supplier-id=" in t
    )


def _stdout_line_buffered() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(line_buffering=True)
        except Exception:
            pass


def _urlopen_stream_to_file_with_pulse(
    req: urllib.request.Request,
    out_path: str,
    *,
    timeout_sec: int | None,
    pulse_sec: int = 25,
    chunk_size: int = 256 * 1024,
) -> tuple[bool, str | None]:
    """
    在子线程里 urlopen，按块 read 并立即写入 out_path（有多少写多少）。
    返回 (是否完整读完, 警告或 None)。遇 IncompleteRead 时保留已写入文件，完整度为 False。
    """
    box: dict[str, object] = {
        "err": None,
        "complete": True,
        "warn": None,
        "bytes": 0,
    }

    def run() -> None:
        total = 0
        try:
            with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
                parent = os.path.dirname(os.path.abspath(out_path))
                if parent:
                    os.makedirs(parent, exist_ok=True)
                with open(out_path, "wb") as f:
                    while True:
                        try:
                            chunk = resp.read(chunk_size)
                        except http.client.IncompleteRead as e:
                            if e.partial:
                                f.write(e.partial)
                                f.flush()
                                total += len(e.partial)
                            box["bytes"] = total
                            box["complete"] = False
                            exp = getattr(e, "expected", None)
                            miss = f"，服务端声明尚缺约 {exp} 字节" if exp is not None else ""
                            box["warn"] = (
                                f"IncompleteRead：已落盘 {total} 字节{miss}，文件可能不完整"
                            )
                            return
                        if not chunk:
                            break
                        f.write(chunk)
                        f.flush()
                        total += len(chunk)
                        box["bytes"] = total
        except BaseException as e:
            box["err"] = e
            box["bytes"] = total

    old = socket.getdefaulttimeout()
    if timeout_sec is not None:
        socket.setdefaulttimeout(float(timeout_sec))
    else:
        socket.setdefaulttimeout(None)
    try:
        th = threading.Thread(target=run, daemon=True)
        th.start()
        waited = 0
        last_b = -1
        while th.is_alive():
            th.join(timeout=pulse_sec)
            if th.is_alive():
                waited += pulse_sec
                b = int(box["bytes"])
                if b != last_b:
                    last_b = b
                    extra = f"，已写入磁盘约 {b} 字节"
                else:
                    extra = ""
                tail = f"超时 {timeout_sec}s）" if timeout_sec is not None else "无读超时）"
                print(
                    f"  仍在下载… 已约 {waited}s（{tail}{extra}",
                    flush=True,
                )
    finally:
        socket.setdefaulttimeout(old)

    err = box["err"]
    if err is not None:
        raise err
    complete = bool(box["complete"])
    warn = box["warn"] if isinstance(box["warn"], str) else None
    return complete, warn


def main(argv: list[str] | None = None) -> int:
    _stdout_line_buffered()
    p = argparse.ArgumentParser(description="抓取门户 map/offices JSON 到 wb/")
    p.add_argument("-a", "--auth", default="", help="AuthorizeV3（JWT），可省略改由环境变量或交互粘贴")
    p.add_argument("-c", "--cookie", default="", help="Cookie 整段，可省略改由环境变量或交互粘贴")
    p.add_argument("-t", "--office-types", default="", help="查询参数 officeTypes，如 pp、sw、sw,pp；默认读环境或空")
    p.add_argument("-o", "--out", default="", help="输出文件路径，默认 wb/portal_map_offices_<UTC>.json")
    p.add_argument(
        "--timeout",
        type=int,
        default=1800,
        metavar="SEC",
        help="读响应最长等待秒数（默认 1800）；设为 0 表示不限制（可能一直卡住）",
    )
    ns = p.parse_args(argv)

    auth = (ns.auth or os.environ.get("WB_PORTAL_AUTHV3") or "").strip()
    cookie = (ns.cookie or os.environ.get("WB_PORTAL_COOKIE") or "").strip()

    if not auth:
        try:
            auth = input(
                "请粘贴 AuthorizeV3（JWT，一般以 eyJ 开头；不要粘贴 Cookie）后按 Enter：\n"
            ).strip()
        except EOFError:
            pass
    if not cookie:
        try:
            cookie = input(
                "请粘贴 Cookie（整段，含 external-locale=…）后按 Enter：\n"
            ).strip()
        except EOFError:
            pass

    # 常见误操作：两步里只在第一步贴了 Cookie，第二步直接回车
    if (
        not cookie
        and auth
        and _looks_like_browser_cookie(auth)
        and not _looks_like_jwt(auth)
    ):
        cookie = auth
        auth = ""
        print(
            "已把上一步内容识别为 Cookie。请再单独粘贴 AuthorizeV3（JWT，eyJ 开头）：",
            flush=True,
        )
        try:
            auth = input().strip()
        except EOFError:
            pass

    # 第一步直接回车，JWT 误贴在第二步
    if not auth and cookie and _looks_like_jwt(cookie):
        auth = cookie
        cookie = ""
        print(
            "检测到：AuthorizeV3 为空，但第二步是 JWT，已作为 JWT 使用。请再粘贴 Cookie：",
            flush=True,
        )
        try:
            cookie = input().strip()
        except EOFError:
            pass
    elif (
        auth
        and cookie
        and _looks_like_browser_cookie(auth)
        and _looks_like_jwt(cookie)
    ):
        auth, cookie = cookie, auth
        print("已自动纠正：JWT 与 Cookie 顺序已对调。", flush=True)
    elif not auth and cookie and _looks_like_browser_cookie(cookie):
        print(
            "AuthorizeV3 仍为空；第二步已是 Cookie。请再粘贴 JWT（eyJ 开头）：",
            flush=True,
        )
        try:
            auth = input().strip()
        except EOFError:
            pass

    if not auth:
        print("缺少 AuthorizeV3：请用 -a、环境变量 WB_PORTAL_AUTHV3 或交互粘贴", file=sys.stderr)
        return 2
    if not cookie:
        print("缺少 Cookie：请用 -c、环境变量 WB_PORTAL_COOKIE 或交互粘贴", file=sys.stderr)
        return 2

    print(
        f"已收到凭证（JWT {len(auth)} 字符，Cookie {len(cookie)} 字符）。",
        flush=True,
    )

    office_types = (
        (ns.office_types or os.environ.get("WB_PORTAL_OFFICE_TYPES") or "").strip()
    )
    qs = urllib.parse.urlencode(
        {
            "cargoTypes": "",
            "officeTypes": office_types,
            "sortBy": "rating",
            "sortOrder": "desc",
        },
        safe="",
    )
    url = f"{_PORTAL_OFFICES_URL}?{qs}"

    headers = {
        "Accept": "*/*",
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
        "AuthorizeV3": auth,
        "Connection": "keep-alive",
        "Content-Type": "application/json",
        "Cookie": cookie,
        "Origin": "https://seller.wildberries.ru",
        "Referer": "https://seller.wildberries.ru/",
        "Sec-Fetch-Dest": "empty",
        "Sec-Fetch-Mode": "cors",
        "Sec-Fetch-Site": "same-site",
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
        ),
        "root-version": "v1.86.1",
        "sec-ch-ua": '"Chromium";v="120", "Not-A.Brand";v="24", "Google Chrome";v="120"',
        "sec-ch-ua-mobile": "?0",
        "sec-ch-ua-platform": '"Windows"',
    }
    lk = (os.environ.get("WB_PORTAL_WB_SELLER_LK") or "").strip()
    if lk:
        headers["Wb-Seller-Lk"] = lk

    raw_to = int(ns.timeout if ns.timeout is not None else 1800)
    to: int | None
    if raw_to <= 0:
        to = None
        to_msg = "不限制（0）"
    else:
        to = max(120, raw_to)
        to_msg = f"{to}s"
    print(
        f"正在请求 Wildberries（大 JSON 可能需数分钟；读超时 {to_msg}；每 25s 一行进度）…",
        flush=True,
    )
    print(f"  officeTypes={office_types!r}", flush=True)
    if not lk:
        print(
            "  提示：若久无数据或 403，可在环境变量设置 WB_PORTAL_WB_SELLER_LK（与浏览器请求头一致）",
            flush=True,
        )

    out = (ns.out or os.environ.get("WB_PORTAL_OUT") or "").strip()
    if not out:
        ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        out = os.path.join("wb", f"portal_map_offices_{ts}.json")

    req = urllib.request.Request(url, headers=headers, method="GET")
    try:
        complete, stream_warn = _urlopen_stream_to_file_with_pulse(
            req, out, timeout_sec=to, pulse_sec=25
        )
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", errors="replace")[:2000]
        print(f"HTTP {e.code}: {body}", file=sys.stderr)
        return 1
    except Exception as e:
        print(str(e), file=sys.stderr)
        low = str(e).lower()
        if "timed out" in low or "timeout" in type(e).__name__.lower():
            print(
                "读响应超时。可试：\n"
                "  1) 加长等待：python -u -m wb.fetch_portal_offices --timeout 3600\n"
                "  2) 只要自提点（包小些）：加参数 -t pp\n"
                "  3) 设环境变量 WB_PORTAL_WB_SELLER_LK（与浏览器该请求头一致）\n"
                "  4) 访问俄站慢时开 VPN，或设 HTTPS_PROXY\n"
                "  5) 极慢网络可试 --timeout 0（不限制，可能挂很久）",
                file=sys.stderr,
            )
        if "incompleteread" in low:
            print(
                "连接提前断开，若已生成文件则为已写入部分；可重试或换网络。",
                file=sys.stderr,
            )
        return 1

    sz = os.path.getsize(out) if os.path.isfile(out) else 0
    print(f"已写入磁盘 {sz} 字节 -> {out}", flush=True)
    if not complete and stream_warn:
        print(stream_warn, file=sys.stderr)

    try:
        with open(out, encoding="utf-8", errors="replace") as f:
            text = f.read()
    except OSError as e:
        print(f"读取已保存文件失败: {e}", file=sys.stderr)
        return 1

    try:
        data = json.loads(text)
        offices = None
        if isinstance(data, dict):
            d = data.get("data")
            if isinstance(d, dict):
                offices = d.get("offices")
            if offices is None:
                offices = data.get("offices")
        n = len(offices) if isinstance(offices, list) else None
        if n is not None:
            print(f"解析到 offices 条数: {n}", flush=True)
        else:
            print("未解析到 data.offices / offices 数组，请自行打开检查", flush=True)
    except json.JSONDecodeError:
        print("正文不是完整合法 JSON（可能为断流残片），可重试下载或用手动保存的响应", flush=True)

    return 0 if complete else 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
