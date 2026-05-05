#!/usr/bin/env python3
"""
获取订单号脚本 - 通过 Cookie 连接 WebSocket，监听付款消息并提取订单号
用法: python get_order_id.py
      (运行后按提示粘贴 Cookie，或通过命令行参数传入)
      
用法2: python get_order_id.py "你的cookie字符串"
"""

import asyncio
import json
import re
import sys
import os

# 切换到脚本所在目录，确保相对路径正确
script_dir = os.path.dirname(os.path.abspath(__file__))
os.chdir(script_dir)
sys.path.insert(0, script_dir)

def extract_order_id_from_message(message):
    """从消息中提取订单号"""
    order_id = None
    try:
        content_json_str = message.get('1', {}).get('6', {}).get('3', {}).get('5', '')
        if not content_json_str:
            return None
            
        content_data = json.loads(content_json_str)
        
        # 方法1a: 从 button.targetUrl 提取 orderId
        target_url = content_data.get('dxCard', {}).get('item', {}).get('main', {}).get('exContent', {}).get('button', {}).get('targetUrl', '')
        if target_url:
            order_match = re.search(r'orderId=(\d+)', target_url)
            if order_match:
                return order_match.group(1)
        
        # 方法1b: 从 main.targetUrl 提取 order_detail id
        main_target_url = content_data.get('dxCard', {}).get('item', {}).get('main', {}).get('targetUrl', '')
        if main_target_url:
            order_match = re.search(r'order_detail\?id=(\d+)', main_target_url)
            if order_match:
                return order_match.group(1)
        
        # 方法2: 从 dynamicOperation 提取
        dynamic_target_url = content_data.get('dynamicOperation', {}).get('changeContent', {}).get('dxCard', {}).get('item', {}).get('main', {}).get('exContent', {}).get('button', {}).get('targetUrl', '')
        if dynamic_target_url:
            order_match = re.search(r'order_detail\?id=(\d+)', dynamic_target_url)
            if order_match:
                return order_match.group(1)
    except Exception as e:
        print(f"[错误] 解析订单号失败: {e}")
    return order_id


async def run_get_order_id(cookie_str: str):
    """运行获取订单号逻辑"""
    # 延迟导入，避免循环依赖
    from XianyuAutoAsync import XianyuLive
    
    # 保存原始 handle_message
    original_handle_message = XianyuLive.handle_message
    
    order_ids_found = []
    
    async def patched_handle_message(self, message, websocket):
        """拦截付款消息，仅提取订单号并打印"""
        try:
            if not isinstance(message, dict) or "1" not in message:
                return await original_handle_message(self, message, websocket)
            
            message_1 = message.get("1", {})
            if not isinstance(message_1, dict) or "10" not in message_1:
                return await original_handle_message(self, message, websocket)
            
            message_10 = message_1.get("10", {})
            send_message = message_10.get("reminderContent", "")
            
            # 检测付款消息
            if send_message in ['[我已付款，等待你发货]', '[已付款，待发货]']:
                order_id = extract_order_id_from_message(message)
                if order_id:
                    order_ids_found.append(order_id)
                    print("\n" + "=" * 60)
                    print(f"  【订单号】 {order_id}")
                    print("=" * 60 + "\n")
                else:
                    print("[警告] 收到付款消息但未能解析出订单号")
                return  # 只提取订单号，不执行自动发货
        
        except Exception as e:
            print(f"[错误] 处理消息异常: {e}")
        
        return await original_handle_message(self, message, websocket)
    
    # 替换 handle_message
    XianyuLive.handle_message = patched_handle_message
    
    try:
        print("\n正在连接闲鱼 WebSocket...")
        print("等待买家付款消息（有买家付款时会自动显示订单号）")
        print("按 Ctrl+C 退出\n")
        
        live = XianyuLive(cookie_str, cookie_id="get_order")
        await live.main()
    finally:
        # 恢复原始方法
        XianyuLive.handle_message = original_handle_message


def main():
    cookie_str = None
    
    if len(sys.argv) >= 2:
        cookie_str = sys.argv[1].strip()
        print("已从命令行参数读取 Cookie")
    else:
        print("请粘贴你的闲鱼 Cookie（从浏览器 F12 -> Network -> 复制 Cookie）：")
        print("(粘贴后按 Enter)\n")
        cookie_str = input().strip()
    
    if not cookie_str:
        print("\n[错误] 未提供 Cookie，退出")
        sys.exit(1)
    
    # 简单清理 Cookie（可能包含 "Cookie:" 前缀）
    if cookie_str.lower().startswith("cookie:"):
        cookie_str = cookie_str[7:].strip()
    
    print(f"\nCookie 长度: {len(cookie_str)} 字符")
    
    try:
        asyncio.run(run_get_order_id(cookie_str))
    except KeyboardInterrupt:
        print("\n\n已退出")


if __name__ == "__main__":
    main()
