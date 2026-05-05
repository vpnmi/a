#!/usr/bin/env python3
"""
确认发货脚本 - 根据订单号调用闲鱼 API 执行发货
用法: python confirm_ship.py <订单号>
      (运行后按提示粘贴 Cookie，或通过 -c 参数传入)
      
示例: python confirm_ship.py 5048883324753908930
      python confirm_ship.py 5048883324753908930 -c "你的cookie"
"""

import asyncio
import sys
import os
import time

script_dir = os.path.dirname(os.path.abspath(__file__))
os.chdir(script_dir)
sys.path.insert(0, script_dir)


async def confirm_ship(order_id: str, cookie_str: str) -> dict:
    """调用闲鱼发货 API"""
    from utils.xianyu_utils import trans_cookies, generate_sign
    import aiohttp

    cookies = trans_cookies(cookie_str)
    if 'unb' not in cookies:
        return {"success": False, "error": "Cookie 缺少 unb 字段"}

    token = cookies.get('_m_h5_tk', '').split('_')[0] if cookies.get('_m_h5_tk') else ''
    if not token:
        return {"success": False, "error": "Cookie 缺少 _m_h5_tk，请刷新闲鱼页面后重新复制 Cookie"}

    params = {
        'jsv': '2.7.2',
        'appKey': '34839810',
        't': str(int(time.time()) * 1000),
        'sign': '',
        'v': '1.0',
        'type': 'originaljson',
        'accountSite': 'xianyu',
        'dataType': 'json',
        'timeout': '20000',
        'api': 'mtop.taobao.idle.logistic.consign.dummy',
        'sessionOption': 'AutoLoginOnly',
    }

    data_val = '{"orderId":"' + order_id + '", "tradeText":"","picList":[],"newUnconsign":true}'
    data = {'data': data_val}

    sign = generate_sign(params['t'], token, data_val)
    params['sign'] = sign

    headers = {
        'accept': 'application/json',
        'accept-language': 'zh-CN,zh;q=0.9',
        'origin': 'https://www.goofish.com',
        'referer': 'https://www.goofish.com/',
        'user-agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/133.0.0.0 Safari/537.36',
        'cookie': cookie_str
    }

    url = 'https://h5api.m.goofish.com/h5/mtop.taobao.idle.logistic.consign.dummy/1.0/'

    try:
        async with aiohttp.ClientSession() as session:
            async with session.post(url, params=params, data=data, headers=headers) as response:
                res_json = await response.json()
                ret = res_json.get('ret', [])
                if ret and 'SUCCESS::调用成功' in str(ret[0]):
                    return {"success": True, "order_id": order_id, "message": "发货成功"}
                else:
                    error_msg = ret[0] if ret else str(res_json)
                    return {"success": False, "error": error_msg, "order_id": order_id}
    except Exception as e:
        return {"success": False, "error": str(e), "order_id": order_id}


def main():
    order_id = None
    cookie_str = None

    args = sys.argv[1:]
    i = 0
    while i < len(args):
        if args[i] == '-c' or args[i] == '--cookie':
            if i + 1 < len(args):
                cookie_str = args[i + 1]
                i += 2
            else:
                print("错误: -c 参数后需要提供 Cookie")
                sys.exit(1)
        else:
            order_id = args[i]
            i += 1

    if not order_id:
        print("用法: python confirm_ship.py <订单号> [-c \"Cookie\"]")
        print("示例: python confirm_ship.py 5048883324753908930")
        print()
        order_id = input("请输入订单号: ").strip()

    if not order_id:
        print("\n错误: 未提供订单号")
        sys.exit(1)

    if not cookie_str:
        print("\n请粘贴闲鱼 Cookie：")
        cookie_str = input().strip()
        if cookie_str.lower().startswith("cookie:"):
            cookie_str = cookie_str[7:].strip()

    if not cookie_str:
        print("\n错误: 未提供 Cookie")
        sys.exit(1)

    print(f"\n正在执行发货... 订单号: {order_id}")
    result = asyncio.run(confirm_ship(order_id, cookie_str))

    print("\n" + "=" * 50)
    if result.get("success"):
        print("  发货成功")
        print(f"  订单号: {result.get('order_id')}")
    else:
        print("  发货失败")
        print(f"  错误: {result.get('error', '未知')}")
    print("=" * 50 + "\n")


if __name__ == "__main__":
    main()
