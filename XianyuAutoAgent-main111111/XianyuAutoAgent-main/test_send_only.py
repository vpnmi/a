"""
只测发消息：终端粘贴 Cookie 后启动，在终端和买家对话。买家发来的消息会显示在终端，你在终端输入回复并发送。不填 cid/uid/商品 id。
用法：python test_send_only.py  ->  粘贴 Cookie  ->  买家发消息会显示  ->  终端输入「你回复:」发送
"""
import asyncio
import json
import sys
import time

import websockets
from loguru import logger

from main import XianyuLive


async def run():
    print("=== 终端和买家对话（只粘贴 Cookie，不填 cid/uid）===\n")
    print("请粘贴闲鱼 Cookie（整行粘贴后回车）：")
    cookies_str = input().strip()
    if not cookies_str:
        logger.error("未粘贴 Cookie，退出")
        return

    live = XianyuLive(cookies_str)
    await live.refresh_token()
    if not live.current_token:
        logger.error("获取 token 失败，请检查 Cookie 是否有效")
        return

    loop = asyncio.get_event_loop()

    async def get_reply():
        return await loop.run_in_executor(None, lambda: input("你回复: "))

    base_url = live.base_url
    headers = {
        "Cookie": live.cookies_str,
        "Host": "wss-goofish.dingtalk.com",
        "Connection": "Upgrade",
        "Pragma": "no-cache",
        "Cache-Control": "no-cache",
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/133.0.0.0 Safari/537.36",
        "Origin": "https://www.goofish.com",
        "Accept-Encoding": "gzip, deflate, br, zstd",
        "Accept-Language": "zh-CN,zh;q=0.9",
    }

    logger.info("连接成功，等待买家消息。买家发消息会显示在下方，你在终端输入回复并回车即可发送。")
    async with websockets.connect(base_url, extra_headers=headers) as ws:
        await live.init(ws)
        live.last_heartbeat_time = time.time()
        live.last_heartbeat_response = time.time()
        heartbeat_task = asyncio.create_task(live.heartbeat_loop(ws))

        try:
            async for message in ws:
                try:
                    message_data = json.loads(message)
                    if await live.handle_heartbeat_response(message_data):
                        continue
                    if "headers" in message_data and "mid" in message_data["headers"]:
                        ack = {
                            "code": 200,
                            "headers": {
                                "mid": message_data["headers"]["mid"],
                                "sid": message_data["headers"].get("sid", ""),
                            },
                        }
                        for key in ["app-key", "ua", "dt"]:
                            if key in message_data["headers"]:
                                ack["headers"][key] = message_data["headers"][key]
                        await ws.send(json.dumps(ack))
                    await live.handle_message_terminal_chat(message_data, ws, get_reply)
                except json.JSONDecodeError:
                    pass
                except Exception as e:
                    logger.debug("消息处理: %s", e)
        finally:
            heartbeat_task.cancel()
            try:
                await heartbeat_task
            except asyncio.CancelledError:
                pass
    logger.info("连接已关闭。")


if __name__ == "__main__":
    logger.remove()
    logger.add(sys.stderr, level="INFO", format="<green>{time:HH:mm:ss}</green> | <level>{message}</level>")
    asyncio.run(run())
