# -*- coding: utf-8 -*-
"""
百度智能云 短语音识别标准版 语音转文字
文档：https://cloud.baidu.com/doc/SPEECH/s/Jlbxdezuf
支持 amr 格式，无需 ffmpeg 转换
"""

import base64
import os
from typing import Optional

import requests


def _load_config() -> dict:
    """从 global_config.yml 加载百度配置"""
    try:
        import yaml
        cfg_path = os.path.join(os.path.dirname(__file__), "global_config.yml")
        if os.path.isfile(cfg_path):
            with open(cfg_path, "r", encoding="utf-8") as f:
                cfg = yaml.safe_load(f) or {}
            return cfg.get("BAIDU_ASR") or {}
    except Exception:
        pass
    return {}


def _log(msg: str) -> None:
    """输出到 stdout，便于在终端看到"""
    try:
        import sys
        sys.stdout.buffer.write(("[百度-ASR] %s\n" % msg).encode("utf-8"))
        sys.stdout.buffer.flush()
    except Exception:
        pass


def _get_access_token(api_key: str, secret_key: str, timeout: int = 10) -> Optional[str]:
    """获取百度 access_token"""
    try:
        url = "https://aip.baidubce.com/oauth/2.0/token"
        params = {
            "grant_type": "client_credentials",
            "client_id": api_key,
            "client_secret": secret_key,
        }
        r = requests.get(url, params=params, timeout=timeout)
        r.raise_for_status()
        data = r.json()
        token = data.get("access_token")
        if token:
            _log("access_token 获取成功")
        else:
            _log("access_token 获取失败: %s" % str(data)[:200])
        return token
    except Exception as e:
        _log("access_token 异常: %s" % str(e))
        return None


def voice_to_text_baidu(audio_url: str, timeout: float = 15.0) -> Optional[str]:
    """
    从音频 URL 下载并调用百度短语音识别。支持 amr 格式，无需 ffmpeg 转换。
    :param audio_url: 闲鱼语音消息的音频 URL（通常为 amr）
    :param timeout: 总超时秒数
    :return: 识别文本，失败返回 None
    """
    cfg = _load_config()
    api_key = (cfg.get("api_key") or os.environ.get("BAIDU_ASR_API_KEY") or "").strip()
    secret_key = (cfg.get("secret_key") or os.environ.get("BAIDU_ASR_SECRET_KEY") or "").strip()

    if not api_key or not secret_key:
        _log("配置缺少 api_key 或 secret_key")
        return None

    if not audio_url or not audio_url.startswith(("http://", "https://")):
        _log("audio_url 无效: %s" % (audio_url[:80] + "..." if audio_url and len(audio_url) > 80 else (audio_url or "(空)")))
        return None

    try:
        # 1. 下载音频
        _log("下载音频 url=%s" % (audio_url[:80] + "..." if len(audio_url) > 80 else audio_url))
        r = requests.get(audio_url, timeout=int(timeout), headers={"User-Agent": "Mozilla/5.0"})
        r.raise_for_status()
        audio_data = r.content
        if not audio_data:
            _log("下载音频为空")
            return None
        _log("下载音频成功 len=%d" % len(audio_data))

        # 2. 获取 access_token
        token = _get_access_token(api_key, secret_key, timeout=int(timeout))
        if not token:
            return None

        # 3. 调用短语音识别（支持 amr）。闲鱼多为 AMR-NB 8kHz，先试 8000，3312 时再试 16000
        url = "https://vop.baidu.com/server_api"
        speech_b64 = base64.b64encode(audio_data).decode("utf-8")
        headers = {"Content-Type": "application/json"}
        for rate in (8000, 16000):
            payload = {
                "format": "amr",
                "rate": rate,
                "channel": 1,
                "cuid": "xianyu_asr",
                "token": token,
                "speech": speech_b64,
                "len": len(audio_data),
            }
            _log("尝试 rate=%d 请求百度" % rate)
            resp = requests.post(url, json=payload, headers=headers, timeout=int(timeout))
            resp.raise_for_status()
            data = resp.json()
            err_no = data.get("err_no", -1)
            err_msg = data.get("err_msg", "")
            result_list = data.get("result") or []
            sn = data.get("sn", "")
            _log("百度返回: err_no=%s err_msg=%s sn=%s result=%s" % (err_no, err_msg, sn, str(result_list)[:300]))
            if err_no == 0:
                if result_list and isinstance(result_list, list):
                    text = (result_list[0] or "").strip()
                    if text:
                        _log("识别成功 rate=%d text=%s" % (rate, (text[:80] + ("..." if len(text) > 80 else ""))))
                        return text
                _log("rate=%d 成功但 result 为空" % rate)
                return None
            if err_no == 3312:
                _log("rate=%d 返回3312 param format invalid，尝试另一采样率" % rate)
                continue
            _log("识别失败 err_no=%s err_msg=%s" % (err_no, err_msg))
            return None
        _log("8000 与 16000 均未成功")
        return None
    except Exception as e:
        _log("异常: %s" % str(e))
        import traceback
        _log("traceback: %s" % traceback.format_exc()[:500])
        return None
