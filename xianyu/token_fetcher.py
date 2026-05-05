"""
与对比项目 xianyu 一致的 Token 获取方式（requests.Session），用于主项目避免「挤爆」。
复用 xianyu/XianyuApis.get_token 的请求格式与 Session 用法，同步调用，由 XianyuAutoAsync 在 refresh_token 中 run_in_executor 调用。
"""
import time
import requests
from loguru import logger
from utils.xianyu_utils import trans_cookies, generate_sign


# 与 xianyu/XianyuApis 一致的请求头
TOKEN_SESSION_HEADERS = {
    'accept': 'application/json',
    'accept-language': 'zh-CN,zh;q=0.9',
    'cache-control': 'no-cache',
    'origin': 'https://www.goofish.com',
    'pragma': 'no-cache',
    'priority': 'u=1, i',
    'referer': 'https://www.goofish.com/',
    'sec-ch-ua': '"Not(A:Brand";v="99", "Google Chrome";v="133", "Chromium";v="133"',
    'sec-ch-ua-mobile': '?0',
    'sec-ch-ua-platform': '"Windows"',
    'sec-fetch-dest': 'empty',
    'sec-fetch-mode': 'cors',
    'sec-fetch-site': 'same-site',
    'user-agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/133.0.0.0 Safari/537.36',
}

TOKEN_URL = 'https://h5api.m.goofish.com/h5/mtop.taobao.idlemessage.pc.login.token/1.0/'


def get_token_sync(cookies_str: str, device_id: str) -> dict:
    """
    使用 requests.Session 获取 Token（与 xianyu XianyuApis.get_token 一致）。
    返回接口原始 JSON；失败返回空 dict 或含 ret 的 dict。
    """
    if not cookies_str or not device_id:
        return {}
    try:
        session = requests.Session()
        session.headers.update(TOKEN_SESSION_HEADERS)
        cookies_dict = trans_cookies(cookies_str)
        session.cookies.update(cookies_dict)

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
            'api': 'mtop.taobao.idlemessage.pc.login.token',
            'sessionOption': 'AutoLoginOnly',
            'spm_cnt': 'a21ybx.im.0.0',
        }
        data_val = '{"appKey":"444e9908a51d1cb236a27862abc769c9","deviceId":"' + device_id + '"}'
        token = cookies_dict.get('_m_h5_tk', '').split('_')[0]
        params['sign'] = generate_sign(params['t'], token, data_val)
        data = {'data': data_val}

        response = session.post(TOKEN_URL, params=params, data=data, timeout=30)
        res_json = response.json() if response.text else {}

        if isinstance(res_json, dict):
            ret_value = res_json.get('ret', [])
            if any('SUCCESS::调用成功' in str(r) for r in ret_value):
                logger.info("Token获取成功（requests 方式，与对比项目一致）")
                return res_json
        return res_json if isinstance(res_json, dict) else {}
    except Exception as e:
        logger.error(f"Token 请求异常（requests）: {e}")
        return {}
