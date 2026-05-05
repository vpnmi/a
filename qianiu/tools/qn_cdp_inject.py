"""CDP 自动注入器 — 把 qn_chat_inject.js 推进千牛 chat webview.

千牛必须带 --remote-debugging-port 启动:
    "D:\\软件安装\\千牛\\AliWorkbench.exe" --remote-debugging-port=9333

本模块:
  - 列 http://127.0.0.1:9333/json/list 找 alires-webui/web_chat*/recent.html target
  - 走 CDP websocket 调 Runtime.evaluate 注入 qn_chat_inject.js
  - 探针 `typeof window.__qnBridge`,已注入的不重复注

CLI:
    python tools/qn_cdp_inject.py            # 一次注入
    python tools/qn_cdp_inject.py --watch    # 持续巡检,新 chat 出现自动注
    python tools/qn_cdp_inject.py --force    # 强制重注

库用法:
    from qn_cdp_inject import inject_all_sync
    ret = inject_all_sync(port=9333)
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
import urllib.error
import urllib.request
from pathlib import Path

import websockets


DEBUG_PORT_DEFAULT = 9333
INJECT_JS_PATH = Path(__file__).resolve().parent / "qn_chat_inject.js"
PROBE_JS = "typeof window.__qnBridge"


def list_targets(port: int):
    """同步拉 CDP target 列表;CDP 不通返回 None."""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/list", timeout=2) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.URLError:
        return None
    except Exception:
        return None


def find_chat_targets(targets):
    """筛千牛 chat history webview target."""
    if not targets:
        return []
    out = []
    for t in targets:
        url = t.get("url", "") or ""
        ttype = t.get("type", "")
        if ttype != "page":
            continue
        if "alires-webui" in url and "web_chat" in url and "recent" in url:
            out.append(t)
    return out


async def cdp_eval(ws_url: str, code: str, timeout: float = 10.0):
    """对一个 target 走 CDP Runtime.evaluate."""
    async with websockets.connect(ws_url, max_size=20 * 1024 * 1024) as ws:
        req = {
            "id": 1,
            "method": "Runtime.evaluate",
            "params": {
                "expression": code,
                "awaitPromise": False,
                "returnByValue": True,
                "userGesture": True,
                "allowUnsafeEvalBlockedByCSP": True,
            },
        }
        await ws.send(json.dumps(req))
        deadline = asyncio.get_event_loop().time() + timeout
        async for raw in ws:
            msg = json.loads(raw)
            if msg.get("id") == 1:
                return msg
            if asyncio.get_event_loop().time() > deadline:
                raise asyncio.TimeoutError("CDP eval timeout")
    raise RuntimeError("CDP closed without response")


async def inject_target(target: dict, force: bool = False):
    ws_url = target.get("webSocketDebuggerUrl")
    title = (target.get("title") or "?")[:40]
    if not ws_url:
        return {"target": title, "status": "no_ws_url"}

    if not force:
        # 探针:已注入跳过
        try:
            res = await asyncio.wait_for(cdp_eval(ws_url, PROBE_JS), timeout=3)
            v = (res.get("result") or {}).get("result", {}).get("value")
            if v == "object":
                return {"target": title, "status": "already_injected"}
        except Exception:
            pass

    code = INJECT_JS_PATH.read_text(encoding="utf-8")
    try:
        res = await asyncio.wait_for(cdp_eval(ws_url, code), timeout=10)
        rresult = res.get("result") or {}
        if rresult.get("exceptionDetails"):
            ed = rresult["exceptionDetails"]
            return {
                "target": title,
                "status": "inject_err",
                "detail": ed.get("text") or str(ed)[:200],
            }
        return {"target": title, "status": "injected"}
    except Exception as e:
        return {"target": title, "status": "inject_throw", "err": str(e)}


async def inject_all(port: int = DEBUG_PORT_DEFAULT, force: bool = False):
    targets = list_targets(port)
    if targets is None:
        return {
            "error": f"CDP not reachable on 127.0.0.1:{port};"
                     f" 确认千牛带 --remote-debugging-port={port} 启动",
        }
    chats = find_chat_targets(targets)
    if not chats:
        sample = [(t.get("url") or "")[:90] for t in (targets or [])[:6]]
        return {
            "error": f"找不到 chat target (alires-webui/web_chat*/recent.html);"
                     f" 总 target 数={len(targets)}",
            "targets_sample": sample,
        }
    results = []
    for t in chats:
        r = await inject_target(t, force=force)
        results.append(r)
    return {"count": len(chats), "results": results}


def inject_all_sync(port: int = DEBUG_PORT_DEFAULT, force: bool = False):
    """同步包装,sidebar 启动时调用."""
    return asyncio.run(inject_all(port=port, force=force))


async def watch_loop(port: int, interval: float):
    last_status = ""
    while True:
        try:
            ret = await inject_all(port=port, force=False)
            err = ret.get("error")
            if err:
                if err != last_status:
                    print(f"[cdp-inject] {err}", file=sys.stderr)
                    last_status = err
                # CDP 没起来,慢点重试
                await asyncio.sleep(interval * 2 if "not reachable" in err else interval)
                continue
            for r in ret.get("results", []) or []:
                if r["status"] == "injected":
                    print(f"[cdp-inject] ✓ injected -> {r['target']}", file=sys.stderr)
                elif r["status"] == "inject_err":
                    print(f"[cdp-inject] ✗ {r['target']}: {r.get('detail')}", file=sys.stderr)
                # already_injected 静默
            last_status = "ok"
        except Exception as e:
            print(f"[cdp-inject] watch loop err: {e}", file=sys.stderr)
        await asyncio.sleep(interval)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=DEBUG_PORT_DEFAULT)
    ap.add_argument("--force", action="store_true", help="re-inject even if already")
    ap.add_argument("--watch", action="store_true", help="持续巡检")
    ap.add_argument("--interval", type=float, default=5.0)
    args = ap.parse_args()

    if args.watch:
        try:
            asyncio.run(watch_loop(args.port, args.interval))
        except KeyboardInterrupt:
            pass
        return
    ret = asyncio.run(inject_all(port=args.port, force=args.force))
    print(json.dumps(ret, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
