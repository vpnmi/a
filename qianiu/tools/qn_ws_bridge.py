"""
千牛 chat webview JS 桥 (Python WS server 侧)

JS 端用 tools/qn_chat_inject.js,粘到千牛聊天窗 F12 console。
连上后 Python 这边能 scan 历史 / 读当前 buyer / 发消息 / 实时收新消息。

REPL 用法:
    python tools/qn_ws_bridge.py
    > scan            # 列当前 chat 窗 DOM 里所有消息
    > buyer           # _conversationId 当前 buyer
    > send 你好        # 通过 imsdk.invoke 发消息
    > eval Object.keys(QN)   # 在 chat 页跑任意 JS
    > hookinvoke      # 把每次 imsdk.invoke 调用 push 上来(看千牛真实接口名+参数)
    > listen          # 阻塞,持续打印 newMessage / imsdk.invoke 事件
    > quit
"""
import asyncio
import json
import sys
import uuid
import websockets

PORT = 18888


class Bridge:
    def __init__(self):
        self.ws = None
        self.pending = {}
        self.event_q = asyncio.Queue()

    async def handler(self, ws):
        if self.ws is not None:
            try:
                await ws.close(code=4000, reason="another client connected")
            except Exception:
                pass
            return
        self.ws = ws
        print(f"[bridge] JS connected: {ws.remote_address}")
        try:
            async for raw in ws:
                try:
                    msg = json.loads(raw)
                except Exception:
                    print(f"[recv-bad] {raw[:200]}")
                    continue
                t = msg.get('type')
                if t == 'response':
                    req_id = msg.get('id')
                    fut = self.pending.pop(req_id, None)
                    if fut and not fut.done():
                        fut.set_result(msg)
                elif t == 'event':
                    await self.event_q.put(msg)
                    name = msg.get('name', '?')
                    data = msg.get('data')
                    preview = json.dumps(data, ensure_ascii=False)[:240] if data is not None else ''
                    print(f"[event] {name}: {preview}")
                else:
                    print(f"[recv] {raw[:200]}")
        except websockets.ConnectionClosed:
            pass
        except Exception as e:
            print(f"[handler err] {e}")
        finally:
            print("[bridge] JS disconnected")
            self.ws = None
            for fut in self.pending.values():
                if not fut.done():
                    fut.set_exception(ConnectionError("JS disconnected"))
            self.pending.clear()

    async def request(self, action, timeout=10, **kwargs):
        if not self.ws:
            raise RuntimeError("JS 未连接;先把 tools/qn_chat_inject.js 粘到千牛 F12 console")
        req_id = uuid.uuid4().hex[:8]
        msg = {'type': 'request', 'id': req_id, 'action': action, **kwargs}
        fut = asyncio.get_event_loop().create_future()
        self.pending[req_id] = fut
        await self.ws.send(json.dumps(msg, ensure_ascii=False))
        try:
            resp = await asyncio.wait_for(fut, timeout=timeout)
        except asyncio.TimeoutError:
            self.pending.pop(req_id, None)
            raise RuntimeError(f"timeout waiting for {action}")
        if resp.get('error'):
            raise RuntimeError(f"JS error: {resp['error']}")
        return resp.get('data')


bridge = Bridge()


def fmt_msg(m):
    arrow = '<-' if m.get('inbound') else '->'
    nick = m.get('fromnick') or '?'
    ts = m.get('ts') or 0
    text = (m.get('text') or '').replace('\n', ' ')[:90]
    return f"  {arrow} {nick:<14} t={ts}  {text}"


async def repl():
    print("commands: scan | buyer | send <text> | eval <js> | hookinvoke | listen | quit")
    while True:
        try:
            line = await asyncio.to_thread(input, "> ")
        except (EOFError, KeyboardInterrupt):
            break
        line = line.strip()
        if not line:
            continue
        try:
            if line == 'scan':
                msgs = await bridge.request('scan')
                print(f"DOM has {len(msgs)} msgs (showing last 12):")
                for m in msgs[-12:]:
                    print(fmt_msg(m))
            elif line == 'buyer':
                b = await bridge.request('buyer')
                print(json.dumps(b, ensure_ascii=False, indent=2))
            elif line.startswith('send '):
                text = line[5:]
                resp = await bridge.request('send', text=text, timeout=15)
                print('send resp:', json.dumps(resp, ensure_ascii=False, indent=2))
            elif line.startswith('eval '):
                code = line[5:]
                resp = await bridge.request('eval', code=code)
                print('eval resp:', json.dumps(resp, ensure_ascii=False)[:1500])
            elif line == 'hookinvoke':
                resp = await bridge.request('hook_invoke')
                print('hook installed:', resp)
                print("现在去千牛里手动发一条消息,看 console 冒出 imsdk.invoke 事件,记下 fn 和 param 的真实结构")
            elif line == 'listen':
                print("listening for events (ctrl-c to stop)...")
                try:
                    while True:
                        await bridge.event_q.get()
                except KeyboardInterrupt:
                    pass
            elif line == 'help':
                print("commands: scan | buyer | send <text> | eval <js> | hookinvoke | listen | quit")
            elif line == 'quit':
                break
            else:
                print("unknown; type 'help'")
        except Exception as e:
            print(f"err: {e}")


async def main():
    print(f"[bridge] starting ws://127.0.0.1:{PORT}/qn")
    print("paste tools/qn_chat_inject.js into 千牛聊天窗 F12 console to connect")
    server = await websockets.serve(bridge.handler, "127.0.0.1", PORT)
    try:
        await repl()
    finally:
        server.close()
        await server.wait_closed()


if __name__ == '__main__':
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
