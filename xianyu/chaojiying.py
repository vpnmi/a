# -*- coding: utf-8 -*-
"""
超级鹰验证码识别：与官方 Python 示例一致，使用 user + pass2(MD5 密码) + softid。
用于闲鱼滑块：上传滑块/缺口图，题型 9901 返回一个中心点坐标 (x,y)。
需在 .env 中配置 CHAOJIYING_USER / CHAOJIYING_PASS / CHAOJIYING_SOFTID。
"""
import os
import requests
from hashlib import md5

try:
    from loguru import logger
except ImportError:
    logger = None

def _log_warn(msg):
    if logger:
        logger.warning(msg)
    else:
        print("[超级鹰] " + msg)

CHAOJIYING_API = "https://upload.chaojiying.net/Upload/Processing.php"


def recognize_image_base64(image_base64: str, codetype: int = 9901):
    """
    上传 base64 图片到超级鹰，返回识别结果 pic_str（如 "x,y" 或 "x1,y1|x2,y2"）。
    认证方式与官方文档一致：pass2 = MD5(密码)。
    codetype: 9901=一个图形块中心点(x,y)，9900=多矩形，9902=两个中心点。
    失败返回 None。
    """
    user = (os.getenv("CHAOJIYING_USER") or "").strip()
    pass_ = (os.getenv("CHAOJIYING_PASS") or "").strip()
    softid = (os.getenv("CHAOJIYING_SOFTID") or "").strip()
    if not user or not pass_ or not softid:
        _log_warn("超级鹰未配置：请设置 CHAOJIYING_USER / CHAOJIYING_PASS / CHAOJIYING_SOFTID")
        return None
    if "," in image_base64:
        image_base64 = image_base64.split(",", 1)[1]
    pass2 = md5(pass_.encode("utf-8")).hexdigest()
    data = {
        "user": user,
        "pass2": pass2,
        "softid": softid,
        "codetype": codetype,
        "file_base64": image_base64,
    }
    try:
        r = requests.post(CHAOJIYING_API, data=data, timeout=30)
        out = r.json()
        err_no = out.get("err_no", -1)
        if err_no == 0:
            return out.get("pic_str", "").strip()
        _log_warn(f"超级鹰识别失败: err_no={err_no}, err_str={out.get('err_str', '')}")
        return None
    except Exception as e:
        _log_warn(f"超级鹰请求异常: {e}")
        return None


def recognize_slider_gap(image_base64: str):
    """
    滑块缺口/图形块：返回一个中心点 "x,y"，解析为 (x, y) 元组；失败返回 None。
    """
    pic_str = recognize_image_base64(image_base64, codetype=9901)
    if not pic_str:
        return None
    try:
        parts = pic_str.split(",")
        if len(parts) >= 2:
            return (int(parts[0].strip()), int(parts[1].strip()))
        return None
    except (ValueError, IndexError):
        return None
