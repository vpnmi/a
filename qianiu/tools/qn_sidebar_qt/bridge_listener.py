"""JS 桥事件监听 — 替代 PopupListener 的实时事件源。

JS 端先把 tools/qn_chat_inject.js 粘到千牛聊天窗 F12 console。
本 QThread 内部跑 asyncio,启动 ws://127.0.0.1:18888/qn server。
JS 接连进来后,DOM MutationObserver / imsdk.on 抓到新消息会推过来。

收到 inbound 新消息 → emit new_popup(nick, tb_id, content),
与 PopupListener 同 signal 签名,sidebar/app.py _on_popup 直接接住。

vs PopupListener:
  - PopupListener: 100ms 桌面气泡轮询,拿不到 content 详情,要再 scan_once
  - BridgeListener: SDK 事件 + DOM mutation,5-50ms 触发,直接拿 content
"""
from __future__ import annotations

import asyncio
import json
import sys

from PySide6.QtCore import QThread, Signal

import websockets

# CDP 自动注入:sidebar 启动时定期巡 http://127.0.0.1:CDP_PORT 找 chat target,
# 自动把 qn_chat_inject.js 注入,免去每次手粘。前提是千牛带
# --remote-debugging-port=CDP_PORT 启动。
import os
import sys as _sys
_TOOLS_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _TOOLS_DIR not in _sys.path:
    _sys.path.insert(0, _TOOLS_DIR)
try:
    from qn_cdp_inject import inject_all as _cdp_inject_all
except Exception:
    _cdp_inject_all = None


PORT = 18888
CDP_PORT = int(os.environ.get("QN_CDP_PORT", "9333"))
CDP_INJECT_INTERVAL = 5.0
INJECT_JS_PATH = os.path.join(_TOOLS_DIR, "qn_chat_inject.js")
CLIPBOARD_PROMPT_DELAY = 6.0    # 多久没 client 就提供剪贴板


class BridgeListener(QThread):
    # 兼容 PopupListener 签名:(nick, tb_id, content)
    new_popup = Signal(str, str, str)
    # 我们(店家/AI)发出去的消息 — 写库当 assistant,补 history(不触发 AI)
    # (buyer_nick, content, mtype)
    outbound_seen = Signal(str, str, str)
    # panel inject 推送的买家信息(信用/等级/足迹/订单/...)
    # (buyer_nick, panel_dict)
    panel_update = Signal(str, dict)
    # 状态:"listening" | "connected" | "disconnected" | "alive" | "stale"
    bridge_status = Signal(str)
    # CDP 注入失败 → 主线程把 inject.js 复制到剪贴板,弹提示
    clipboard_inject_request = Signal(str)   # 参数 = inject.js 全文

    HEARTBEAT_TIMEOUT = 15.0   # 心跳 15s 没来 = 判死

    def __init__(self, parent=None):
        super().__init__(parent)
        self._loop: asyncio.AbstractEventLoop | None = None
        self._stop_evt: asyncio.Event | None = None
        self._server = None
        # 多客户端:chat inject + panel inject 同时连(以前只接 1 个互相踢)
        self._clients: set = set()
        # chat / panel 客户端分别追踪(请求路由 — sendMsg 只能发到 chat)
        self._chat_ws = None
        self._panel_ws = None
        self._clipboard_offered = False
        self._cdp_ok = False    # CDP 注入是否曾经成功过
        self._last_heartbeat = 0.0
        self._is_alive = False  # 心跳活着
        # 请求-响应机制(Python → JS imsdk.sendMessage 等)
        self._pending_requests: dict = {}    # rid → asyncio.Future

    @property
    def _client_connected(self) -> bool:
        return bool(self._clients)

    # ---- QThread 入口 ----
    def run(self):
        self._loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self._loop)
        try:
            self._loop.run_until_complete(self._serve_forever())
        except Exception as e:
            print(f"[bridge] loop crash: {e}", file=sys.stderr)
        finally:
            try: self._loop.close()
            except Exception: pass

    async def _serve_forever(self):
        self._stop_evt = asyncio.Event()
        # 同时跑 CDP 自动注入巡检 + 剪贴板兜底 + 心跳监测
        cdp_task = asyncio.create_task(self._cdp_inject_loop())
        clip_task = asyncio.create_task(self._clipboard_fallback_loop())
        hb_task = asyncio.create_task(self._heartbeat_watchdog_loop())
        try:
            self._server = await websockets.serve(self._handle_ws, "127.0.0.1", PORT)
            print(f"[bridge] ws://127.0.0.1:{PORT}/qn listening", file=sys.stderr)
            self.bridge_status.emit("listening")
            await self._stop_evt.wait()
        except OSError as e:
            print(f"[bridge] cannot bind {PORT}: {e} (端口已占用?)", file=sys.stderr)
        finally:
            for t in (cdp_task, clip_task, hb_task):
                t.cancel()
                try: await t
                except asyncio.CancelledError: pass
                except Exception: pass
            if self._server:
                self._server.close()
                try: await self._server.wait_closed()
                except Exception: pass

    async def _heartbeat_watchdog_loop(self):
        """监控 JS 心跳 — 15s 没来 = JS 死了(F12 关 / 页面刷新 / chat 重建).

        死了之后:
          - bridge_status emit "stale"
          - 重置 _client_connected,让 popup_listener 兜底接管(只是状态语义)
          - 触发剪贴板提示用户重粘
        """
        import time as _t
        while not (self._stop_evt and self._stop_evt.is_set()):
            try:
                if self._client_connected and self._last_heartbeat > 0:
                    age = _t.time() - self._last_heartbeat
                    if age > self.HEARTBEAT_TIMEOUT:
                        if self._is_alive:
                            print(f"[bridge] ⚠️  JS 心跳 {age:.0f}s 没来,判死 (F12 关了 / 页面刷新?)",
                                  file=sys.stderr)
                            self._is_alive = False
                            self.bridge_status.emit("stale")
                            # 触发剪贴板再次提示用户重粘
                            self._clipboard_offered = False
                    else:
                        if not self._is_alive:
                            print("[bridge] ✓ JS 心跳恢复", file=sys.stderr)
                            self._is_alive = True
                            self.bridge_status.emit("alive")
            except Exception as e:
                print(f"[bridge] heartbeat watchdog err: {e}", file=sys.stderr)
            try:
                await asyncio.wait_for(self._stop_evt.wait(), timeout=3)
                if self._stop_evt.is_set():
                    return
            except asyncio.TimeoutError:
                continue

    async def _clipboard_fallback_loop(self):
        """启动 N 秒后,若 CDP 没注入成功也没人手粘 → 把 inject.js 复制到剪贴板,
        发 signal 让主线程提示用户"按 Ctrl+V + 回车"。"""
        await asyncio.sleep(CLIPBOARD_PROMPT_DELAY)
        try:
            with open(INJECT_JS_PATH, "r", encoding="utf-8") as f:
                content = f.read()
        except Exception as e:
            print(f"[bridge] 读 inject.js 失败: {e}", file=sys.stderr)
            return
        while not (self._stop_evt and self._stop_evt.is_set()):
            # 触发条件:无人连 OR 连着但心跳死了 (stale)
            stale = self._client_connected and not self._is_alive
            need_prompt = (
                (not self._client_connected or stale)
                and not self._cdp_ok
                and not self._clipboard_offered
            )
            if need_prompt:
                self.clipboard_inject_request.emit(content)
                self._clipboard_offered = True
                print("[bridge] 📋 inject.js 已复制到剪贴板 — "
                      "千牛聊天窗 F12 console 按 Ctrl+V + Enter (一次性,JS 会自动连回 sidebar)",
                      file=sys.stderr)
            try:
                await asyncio.wait_for(self._stop_evt.wait(), timeout=10)
            except asyncio.TimeoutError:
                # 客户端断了再次需要提示时,reset offered
                if not self._client_connected:
                    self._clipboard_offered = False
                continue

    async def _cdp_inject_loop(self):
        """定期巡 CDP 9333 端口,新出现的 chat webview 自动注入 inject.js."""
        if _cdp_inject_all is None:
            print("[bridge] qn_cdp_inject 模块未加载,自动注入禁用", file=sys.stderr)
            return
        last_err = ""
        announced_ok = False
        while not (self._stop_evt and self._stop_evt.is_set()):
            try:
                ret = await _cdp_inject_all(port=CDP_PORT, force=False)
                err = ret.get("error")
                if err:
                    if err != last_err:
                        print(f"[bridge/cdp] {err}", file=sys.stderr)
                        last_err = err
                else:
                    last_err = ""
                    for r in ret.get("results", []) or []:
                        if r["status"] == "injected":
                            print(f"[bridge/cdp] ✓ inject.js 已自动注入 -> {r['target']}",
                                  file=sys.stderr)
                            self._cdp_ok = True
                            announced_ok = False  # 重新欢迎
                        elif r["status"] == "already_injected":
                            self._cdp_ok = True
                        elif r["status"] == "inject_err":
                            print(f"[bridge/cdp] ✗ {r['target']}: {r.get('detail')}",
                                  file=sys.stderr)
                    if not announced_ok and ret.get("count", 0) > 0:
                        announced_ok = True
            except Exception as e:
                print(f"[bridge/cdp] loop err: {e}", file=sys.stderr)
            try:
                await asyncio.wait_for(self._stop_evt.wait(), timeout=CDP_INJECT_INTERVAL)
                if self._stop_evt.is_set():
                    return
            except asyncio.TimeoutError:
                continue

    async def _handle_ws(self, ws):
        # 多客户端:chat + panel 各占 1 个槽,不再互相踢
        # 同源(同一 inject)重复粘贴时,旧的会被自然 close(JS 端 close 了再重连)
        self._clients.add(ws)
        self._last_heartbeat = __import__('time').time()
        self._is_alive = True
        peer = ws.remote_address
        print(f"[bridge] JS connected from {peer} (现 {len(self._clients)} 个客户端)",
               file=sys.stderr)
        self.bridge_status.emit("connected")
        try:
            async for raw in ws:
                try: msg = json.loads(raw)
                except Exception: continue
                try: self._dispatch(msg, ws=ws)
                except Exception as e:
                    print(f"[bridge] dispatch err: {e}", file=sys.stderr)
        except websockets.ConnectionClosed:
            pass
        except Exception as e:
            print(f"[bridge] ws handler err: {e}", file=sys.stderr)
        finally:
            self._clients.discard(ws)
            if self._chat_ws is ws:  self._chat_ws = None
            if self._panel_ws is ws: self._panel_ws = None
            print(f"[bridge] JS disconnected (剩 {len(self._clients)} 个)", file=sys.stderr)
            if not self._clients:
                self._is_alive = False
                self.bridge_status.emit("disconnected")
            self._last_heartbeat = 0.0
            self.bridge_status.emit("disconnected")

    # ---- 事件分发 ----
    def _dispatch(self, msg: dict, ws=None):
        import time as _t
        # response 类型 — 由 _request() 等待中的 future 接住
        if msg.get('type') == 'response':
            rid = msg.get('id')
            print(f"[bridge-debug] ← response rid={rid} hasErr={'error' in msg} pending={len(self._pending_requests)}",
                   file=sys.stderr)
            fut = self._pending_requests.get(rid)
            if fut and not fut.done():
                if 'error' in msg:
                    fut.set_result({'error': msg.get('error', 'unknown')})
                else:
                    fut.set_result({'data': msg.get('data')})
            else:
                print(f"[bridge-debug] ⚠ rid={rid} 没有 pending future 接住",
                       file=sys.stderr)
            return
        if msg.get('type') != 'event':
            return
        name = msg.get('name')
        data = msg.get('data')
        if name == 'heartbeat':
            self._last_heartbeat = _t.time()
            if not self._is_alive:
                self._is_alive = True
                self.bridge_status.emit("alive")
            return
        if name == 'newMessage' and isinstance(data, list):
            self._last_heartbeat = _t.time()  # newMessage 也算心跳证据
            self._is_alive = True
            reason = msg.get('reason') or '?'
            import re as _re
            _ITEM_ID_RE = _re.compile(r'[?&]id=(\d{8,})')   # 兜底正则
            for m in data:
                text = (m.get('text') or '').strip()
                mtype = m.get('type', 'text')
                img_url = (m.get('imgUrl') or '').strip()
                link_url = (m.get('linkUrl') or '').strip()
                item_id = (m.get('itemId') or '').strip()
                # 兜底:JS 没抽 itemId(老 inject)→ Python 这边正则补
                if link_url and not item_id:
                    mm = _ITEM_ID_RE.search(link_url)
                    if mm: item_id = mm.group(1)
                # 图片 → 多模态走 [图片]URL
                # 链接 → 优先体现 item_id 给 AI,例:"[商品链接 item_id=1046630886951] https://..."
                # 文本 → 原样;其他类型 → [type]
                if mtype == 'image' and img_url:
                    content = f"[图片]{img_url}"
                elif (mtype == 'link' or link_url) and item_id:
                    content = f"[商品链接 item_id={item_id}] {link_url or text}"
                elif (mtype == 'link' or link_url) and link_url:
                    content = f"[链接] {link_url}"
                elif text:
                    content = text
                else:
                    content = f"[{mtype}]"

                if m.get('inbound'):
                    # 买家来消息 → 触发 AI pipeline
                    nick = (m.get('fromnick') or '').strip()
                    tb_id = str(m.get('targetId') or '').strip()
                    if not (nick or tb_id):
                        continue
                    print(f"[bridge] 🔔 [{reason}/{mtype}] {nick} ({tb_id}): {content[:60]}",
                          file=sys.stderr)
                    self.new_popup.emit(nick, tb_id, content)
                else:
                    # 我们发出去 (AI / sidebar / 千牛原生 UI 都会触发) → 写库补 history,不触发 AI
                    # tonick 是收件人(买家昵称)
                    buyer = (m.get('tonick') or '').strip()
                    if not buyer:
                        continue
                    print(f"[bridge] ↗ [{reason}/{mtype}] → {buyer}: {content[:60]}",
                          file=sys.stderr)
                    self.outbound_seen.emit(buyer, content, mtype)
        elif name == 'panelUpdate' and isinstance(data, dict):
            self._last_heartbeat = _t.time()
            self._is_alive = True
            buyer_nick = (data.get('buyer_nick') or '').strip()
            if not buyer_nick:
                return
            fp = data.get('footprint') or []
            fp_brief = ', '.join(f"{f.get('item_id','?')}@{f.get('price','?')}" for f in fp) or '无'
            print(f"[bridge] 📋 panel {buyer_nick} | {data.get('vip_level','-')} | "
                  f"信用 {data.get('credit_score','-')} | 足迹: {fp_brief}",
                  file=sys.stderr)
            self.panel_update.emit(buyer_nick, data)
        elif name == 'hello':
            d = data or {}
            src = d.get('source', 'chat')
            ver = d.get('version', 'v?')
            buyer = d.get('buyer') or {}
            # 路由槽:chat / panel 各 1 个,新连接覆盖同源旧连接
            if src == 'panel':
                self._panel_ws = ws
            else:
                self._chat_ws = ws
                # 探查已完成(找到 im.singlemsg.SendMsg + cid shape),不再自动跑
            print(f"[bridge] hello {src}/{ver}: buyer={buyer.get('nick','?')} "
                  f"msgs={d.get('msgCount','?')}", file=sys.stderr)
        elif name == 'bye':
            d = data or {}
            print(f"[bridge] JS bye ({d.get('source','?')}): {d.get('reason','?')}",
                  file=sys.stderr)
            self._is_alive = False

    # ---- 一次性 imsdk 探查(开发用,首次 chat 连接 3s 后跑 1 次,所有结果打 stderr)----
    async def _probe_imsdk_once(self):
        def log(s): print(s, file=sys.stderr, flush=True)
        log("\n========== [imsdk-probe] 开始探查 ==========")

        # 0. 最简 eval 测试 — 验证 eval 请求-响应通道是否通
        r = await self._request('eval', code="1 + 1", timeout=3.0)
        log(f"[imsdk-probe] sanity check 1+1 → {json.dumps(r, ensure_ascii=False)}")
        if 'data' not in r:
            log("[imsdk-probe] ⚠ eval 通道完全不通,跳过后续探查")
            return

        # 0b. 验证 window.__qnImsdkInvoke 是否定义
        r = await self._request('eval', code="typeof window.__qnImsdkInvoke", timeout=3.0)
        log(f"[imsdk-probe] typeof window.__qnImsdkInvoke → {json.dumps(r, ensure_ascii=False)}")

        # 0c. 验证 window._conversationId
        r = await self._request('eval',
              code="window._conversationId ? {ccode: window._conversationId.ccode, nick: window._conversationId.nick} : null",
              timeout=3.0)
        log(f"[imsdk-probe] window._conversationId → {json.dumps(r, ensure_ascii=False)}")

        # 1. 读 invoke hook 记录(按 fn dedup,不丢失)
        log("[imsdk-probe] === 等 15s 让千牛触发自己的 invoke ===")
        log("[imsdk-probe] === ★ 这 15s 内手动切 2-3 个不同买家(看到他们历史消息加载) ===")
        await asyncio.sleep(15.0)
        code = "(window.__qnBridge && window.__qnBridge.invokeShapesByFn) || {}"
        r = await self._request('eval', code=code, timeout=3.0)
        shapes = (r.get('data') or {}) if isinstance(r, dict) else {}
        log(f"[imsdk-probe] 共记录到 {len(shapes)} 个不同 fn")
        # 优先打印关心的 fn
        priority_fns = [
            'im.singlemsg.GetLocalHisMsg',
            'im.singlemsg.GetRemoteHisMsg',
            'im.singlemsg.GetNewMsg',
            'im.singlemsg.SendMsg',
            'im.singlemsg.SendNewMsg',
            'im.singlemsg.SetConversationRead',
            'im.singlemsg.IsOverseaUser',
        ]
        printed = set()
        for fn in priority_fns:
            if fn in shapes:
                pj = (shapes[fn] or {}).get('paramJson', '')
                log(f"[imsdk-probe] ⭐ {fn:42s} param={pj[:400]}")
                printed.add(fn)
        # 其他全部
        for fn, info in shapes.items():
            if fn in printed:
                continue
            pj = (info or {}).get('paramJson', '')
            log(f"[imsdk-probe]   {fn:42s} param={pj[:300]}")

        log("========== [imsdk-probe] 探查结束 ==========\n")

    # ---- 请求-响应(Python → JS imsdk.sendMessage 等)----
    async def _request(self, action: str, *, timeout: float = 5.0, **kwargs) -> dict:
        """向 chat client 发 request,等 response。返回 {'data': ...} 或 {'error': '...'}。"""
        import uuid as _uuid
        ws = self._chat_ws
        if ws is None:
            return {'error': 'chat client not connected (chat F12 inject 没粘?)'}
        rid = _uuid.uuid4().hex[:12]
        if self._loop is None:
            return {'error': 'bridge loop not running'}
        fut = self._loop.create_future()
        self._pending_requests[rid] = fut
        try:
            payload = {'type': 'request', 'id': rid, 'action': action}
            payload.update(kwargs)
            print(f"[bridge-debug] → request rid={rid} action={action} kwargs_keys={list(kwargs.keys())}",
                   file=sys.stderr)
            await ws.send(json.dumps(payload, ensure_ascii=False))
            try:
                r = await asyncio.wait_for(fut, timeout=timeout)
                print(f"[bridge-debug] ✓ rid={rid} got response (hasErr={'error' in r})",
                       file=sys.stderr)
                return r
            except asyncio.TimeoutError:
                print(f"[bridge-debug] ✗ rid={rid} timeout {timeout}s (没收到 response)",
                       file=sys.stderr)
                return {'error': f'timeout {timeout}s'}
        except Exception as e:
            return {'error': f'{type(e).__name__}: {e}'}
        finally:
            self._pending_requests.pop(rid, None)

    def send_msg_via_bridge(self, content: str, *, buyer: str = '',
                              timeout: float = 5.0) -> tuple[bool, str]:
        """同步接口(给 send_text 用):走 JS bridge 调 imsdk.invoke 千牛底层频道发消息。
        返回 (ok, err_msg)。
        - buyer 给空 = 用当前激活;给值 = 用 convCache 查 ccode(免切对话发指定买家)
        """
        if not content:
            return False, 'empty content'
        if self._loop is None or not self._loop.is_running():
            return False, 'bridge loop not running'
        if self._chat_ws is None:
            return False, 'chat client not connected'
        # 跨线程调度协程到 bridge 的 asyncio loop
        cf = asyncio.run_coroutine_threadsafe(
            self._request('sendMsg', content=content, buyer=buyer, timeout=timeout),
            self._loop,
        )
        try:
            r = cf.result(timeout=timeout + 1.0)
        except Exception as e:
            return False, f'{type(e).__name__}: {e}'
        if 'error' in r:
            return False, r['error']
        return True, ''

    def query_buyer_latest_via_bridge(self, buyer: str, *, count: int = 5,
                                        timeout: float = 3.0) -> tuple[bool, dict]:
        """反查 buyer 最近 N 条消息 — JS 端用 imsdk.invoke('im.singlemsg.GetLocalHisMsg')。
        返回 (ok, data_dict_or_err_dict)。
        - data 含 found / ccode / raw(千牛 GetLocalHisMsg 原始返回)
        - 用于 popup 触发后,反查完整文本(不切对话)。前提:该 buyer 已在 convCache 里
          (= 至少切过一次对话,或者它当前是激活)。"""
        if self._loop is None or not self._loop.is_running():
            return False, {'error': 'bridge loop not running'}
        if self._chat_ws is None:
            return False, {'error': 'chat client not connected'}
        cf = asyncio.run_coroutine_threadsafe(
            self._request('scanBuyer', buyer=buyer, count=count, timeout=timeout),
            self._loop,
        )
        try:
            r = cf.result(timeout=timeout + 1.0)
        except Exception as e:
            return False, {'error': f'{type(e).__name__}: {e}'}
        if 'error' in r:
            return False, r
        return True, r.get('data', {})

    # ---- 退出 ----
    def stop(self):
        if self._loop and self._stop_evt:
            try:
                self._loop.call_soon_threadsafe(self._stop_evt.set)
            except Exception:
                pass
        self.wait(3000)
