# -*- coding: utf-8 -*-
# 单独包（onefile）在 Windows 下使用 GBK 编码，避免控制台/管道输出时报 UnicodeEncodeError。
# 作为 PyInstaller runtime_hooks 在主脚本之前执行。
import sys
import io

if sys.platform == "win32":
    try:
        if sys.stdout is not None and getattr(sys.stdout, "buffer", None) is not None:
            sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="gbk", errors="replace", line_buffering=True)
        if sys.stderr is not None and getattr(sys.stderr, "buffer", None) is not None:
            sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding="gbk", errors="replace", line_buffering=True)
    except Exception:
        pass
