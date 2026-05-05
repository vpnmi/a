# -*- coding: utf-8 -*-
# PyInstaller 运行时钩子：打包后让 SSL/HTTPS 使用 certifi 的 CA 包，避免连线 api.deepseek.com 等出现 APIConnectionError
import sys
import os

if getattr(sys, "frozen", False):
    try:
        import certifi
        cert_path = certifi.where()
        if cert_path and os.path.isfile(cert_path):
            os.environ["SSL_CERT_FILE"] = cert_path
            os.environ["REQUESTS_CA_BUNDLE"] = cert_path
    except Exception:
        pass
