# 本地与服务器的长连接：WebSocket 保活、断线重试、业务推送、双向回执
# 连接 reply_server 的 /ws/live：心跳保活、接收 push、断线指数退避重连；可发 ack 回执
import asyncio
import json
import logging
import os
import queue
import threading
import time
from typing import Callable, Optional

# 本模块被调用前确保已加载 .env（避免从其他入口启动时未加载）
try:
    from dotenv import load_dotenv
    _root = os.path.dirname(os.path.abspath(__file__))
    load_dotenv(os.path.join(_root, ".env"))
    load_dotenv(os.path.join(_root, ".env.local"))
except Exception:
    pass

try:
    from loguru import logger as _log
except ImportError:
    _log = logging.getLogger(__name__)

def _float_env(key: str, default: float) -> float:
    try:
        v = os.environ.get(key, "").strip()
        return float(v) if v else default
    except ValueError:
        return default


# 心跳间隔（秒），略小于服务端超时；5s 可避免代理 60s 断连；可通过 LIVE_WS_HEARTBEAT_INTERVAL 配置
HEARTBEAT_INTERVAL = _float_env("LIVE_WS_HEARTBEAT_INTERVAL", 5.0)
# 是否打印每次心跳（便于确认保活）；可通过 LIVE_WS_LOG_HEARTBEAT=1 开启
LOG_HEARTBEAT = os.environ.get("LIVE_WS_LOG_HEARTBEAT", "").strip() in ("1", "true", "yes")
# 断线重连：首次间隔、最大间隔、退避倍数；可通过 LIVE_WS_RECONNECT_* 配置
RECONNECT_INITIAL = _float_env("LIVE_WS_RECONNECT_INITIAL", 1.0)
RECONNECT_MAX = _float_env("LIVE_WS_RECONNECT_MAX", 60.0)
RECONNECT_MULTIPLIER = _float_env("LIVE_WS_RECONNECT_MULTIPLIER", 2.0)


def _get_ws_url(port: Optional[int] = None) -> str:
    url = os.environ.get("REPLY_SERVER_WS_URL", "").strip()
    if url:
        if url.startswith("ws://") or url.startswith("wss://"):
            return url if url.rstrip("/").endswith("/ws/live") else url.rstrip("/") + "/ws/live"
        base = url.replace("https://", "").replace("http://", "").strip("/")
        return f"ws://{base}/ws/live" if base else f"ws://127.0.0.1:{port or 5000}/ws/live"
    p = port if port is not None else int(os.environ.get("API_PORT", "18080"))
    return f"ws://127.0.0.1:{p}/ws/live"


async def _run_loop(
    port: Optional[int],
    on_connected: Optional[Callable[[], None]] = None,
    on_disconnected: Optional[Callable[[], None]] = None,
    on_push: Optional[Callable[..., None]] = None,
    ack_queue: Optional[queue.Queue] = None,
    stop_event: Optional[threading.Event] = None,
    get_ping_extra: Optional[Callable[[], dict]] = None,
):
    import websockets
    url = _get_ws_url(port)
    _log.info("长连接将连接: %s", url)
    print("长连接将连接: %s" % url, flush=True)
    delay = RECONNECT_INITIAL
    while stop_event is None or not stop_event.is_set():
        try:
            async with websockets.connect(url, ping_interval=None, ping_timeout=None, close_timeout=5) as ws:
                delay = RECONNECT_INITIAL
                _log.info("长连接已建立: %s", url)
                print("长连接已建立，等待服务器握手: %s" % url, flush=True)
                handshake_done = False
                last_ping = time.time()
                q = ack_queue if ack_queue is not None else queue.Queue()

                def _send_ack(msg: dict) -> None:
                    try:
                        q.put_nowait(msg)
                    except Exception:
                        pass

                while stop_event is None or not stop_event.is_set():
                    try:
                        while q.qsize():
                            try:
                                m = q.get_nowait()
                                await ws.send(json.dumps(m))
                            except queue.Empty:
                                break
                        now = time.time()
                        if now - last_ping >= HEARTBEAT_INTERVAL:
                            ping_msg = {"type": "ping", "ts": now}
                            if get_ping_extra:
                                try:
                                    extra = get_ping_extra()
                                    if isinstance(extra, dict):
                                        ping_msg.update(extra)
                                except Exception:
                                    pass
                            await ws.send(json.dumps(ping_msg))
                            last_ping = now
                            if LOG_HEARTBEAT:
                                _log.debug("长连接心跳已发送 ts=%.0f", now)
                                print("[长连接] 心跳已发送", flush=True)
                        # 超时缩短，以便队列里的 ack 能尽快发出（否则最多等 5s 网页才收到本地上报）
                        msg = await asyncio.wait_for(ws.recv(), timeout=1.5)
                        try:
                            data = json.loads(msg)
                            if not isinstance(data, dict):
                                continue
                            t = data.get("type")
                            if t == "connected":
                                if not handshake_done:
                                    handshake_done = True
                                    _log.info("【长连接】握手成功，服务器已确认连接，心跳间隔 %s 秒", int(HEARTBEAT_INTERVAL))
                                    print("【长连接】握手成功，服务器已确认连接，心跳每 %s 秒" % int(HEARTBEAT_INTERVAL), flush=True)
                                    if on_connected:
                                        try:
                                            on_connected()
                                        except Exception:
                                            pass
                            elif t == "pong":
                                pass
                            elif t == "push" and on_push:
                                payload = data.get("payload")
                                ev = data.get("event", "")
                                if isinstance(payload, dict):
                                    _log.info("长连接收到推送: event=%s payload=%s" % (ev, payload))
                                    print("[长连接] >>> 收到推送 event=%s (如 sync_orders 会触发本地拉单)" % ev, flush=True)
                                    # sync_orders：收到推送后立即上报一次「received」，避免网页轮询一直拿不到本地上报而显示超时
                                    if ev == "sync_orders":
                                        try:
                                            ack_early = {
                                                "type": "ack",
                                                "event": "sync_orders",
                                                "request_id": (payload.get("request_id") or "").strip(),
                                                "status": "received",
                                                "shop_uid": (payload.get("shop_uid") or "").strip(),
                                                "message": "本地已收到，正在拉取…",
                                            }
                                            await ws.send(json.dumps(ack_early))
                                            _log.debug("sync_orders 已立即上报 received request_id=%s", ack_early.get("request_id"))
                                        except Exception as e:
                                            _log.warning("sync_orders 立即上报失败: %s", e)
                                    try:
                                        on_push({"event": ev, "payload": payload, "ts": data.get("ts")}, _send_ack)
                                    except Exception as e:
                                        _log.warning("live_connection on_push error: %s", e)
                                        print("on_push 异常: %s" % e, flush=True)
                        except (json.JSONDecodeError, TypeError):
                            pass
                    except asyncio.TimeoutError:
                        continue
                    except (websockets.exceptions.ConnectionClosed, ConnectionError, OSError) as e:
                        _log.debug("live_connection closed: %s", e)
                        break
                # 连接已断开：若从未收到服务器握手，打握手失败日志
                if not handshake_done:
                    _log.warning("【长连接】握手失败或连接已断开（未收到服务器 type=connected）")
                    print("【长连接】握手失败或连接已断开（未收到服务器握手）", flush=True)
        except Exception as e:
            _log.warning("live_connection 连接/运行异常: %s", e)
            print("【长连接】连接失败: %s" % e, flush=True)
        if on_disconnected:
            try:
                on_disconnected()
            except Exception:
                pass
        if stop_event and stop_event.is_set():
            break
        _log.debug("live_connection reconnect in %.1fs", delay)
        print("%.0f 秒后重连…" % delay, flush=True)
        time.sleep(delay)
        delay = min(delay * RECONNECT_MULTIPLIER, RECONNECT_MAX)


def start_live_connection(
    port: Optional[int] = None,
    on_connected: Optional[Callable[[], None]] = None,
    on_disconnected: Optional[Callable[[], None]] = None,
    on_push: Optional[Callable[..., None]] = None,
    get_ping_extra: Optional[Callable[[], dict]] = None,
) -> threading.Event:
    """在后台线程中启动长连接客户端：心跳保活、接收服务端 push、断线自动重试；on_push(push_data, send_ack) 可调用 send_ack(msg) 回执。get_ping_extra() 可选，返回 dict 会合并进 ping（如 device_identifier、online_shops）供服务端判断店铺是否在线。"""
    stop_event = threading.Event()
    ack_queue = queue.Queue()
    loop = asyncio.new_event_loop()

    def _thread_target():
        asyncio.set_event_loop(loop)
        try:
            loop.run_until_complete(_run_loop(port, on_connected, on_disconnected, on_push, ack_queue, stop_event, get_ping_extra))
        finally:
            loop.close()

    t = threading.Thread(target=_thread_target, daemon=True)
    t.start()
    return stop_event
