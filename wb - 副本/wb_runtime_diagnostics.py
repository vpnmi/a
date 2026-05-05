# -*- coding: utf-8 -*-
"""
桌面端运行诊断：未捕获异常、线程异常、faulthandler 栈、心跳时间戳。
日志目录优先为「可执行文件同目录/logs」；若无法创建则使用 %LOCALAPPDATA%\\WB采集台\\logs。
"""
from __future__ import annotations

import atexit
import faulthandler
import logging
import os
import sys
import threading
import time
import traceback
from datetime import datetime

_faulthandler_fp = None
_installed = False


def _now_ts() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def resolve_log_dir() -> str:
    """返回可写的日志目录（已尝试创建）。"""
    if getattr(sys, "frozen", False):
        base = os.path.dirname(os.path.abspath(sys.executable))
    else:
        base = os.path.dirname(os.path.abspath(__file__))
    primary = os.path.join(base, "logs")
    try:
        os.makedirs(primary, exist_ok=True)
        return primary
    except OSError:
        pass
    la = (os.environ.get("LOCALAPPDATA") or "").strip()
    if la:
        fallback = os.path.join(la, "WB采集台", "logs")
        try:
            os.makedirs(fallback, exist_ok=True)
            return fallback
        except OSError:
            pass
    return base


def install(*, heartbeat_interval_sec: float = 30.0) -> None:
    """
    在进程早期调用一次：文件日志、sys.excepthook、threading.excepthook、faulthandler、心跳文件。
    """
    global _faulthandler_fp, _installed
    if _installed:
        return
    _installed = True

    log_dir = resolve_log_dir()
    day = datetime.now().strftime("%Y%m%d")
    app_log = os.path.join(log_dir, f"wb_desktop_{day}.log")
    fault_log = os.path.join(log_dir, "wb_faulthandler.log")
    heartbeat_path = os.path.join(log_dir, "wb_heartbeat.txt")

    log = logging.getLogger("wb.diagnostics")
    log.setLevel(logging.DEBUG)
    log.propagate = False
    if not log.handlers:
        fh = logging.FileHandler(app_log, encoding="utf-8")
        fh.setLevel(logging.DEBUG)
        fh.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s"))
        log.addHandler(fh)
    log.info(
        "诊断启动 pid=%s frozen=%s exe=%s cwd=%s log_dir=%s",
        os.getpid(),
        getattr(sys, "frozen", False),
        sys.executable,
        os.getcwd(),
        log_dir,
    )

    try:
        _faulthandler_fp = open(fault_log, "a", encoding="utf-8", buffering=1)
        faulthandler.enable(_faulthandler_fp, all_threads=True)
    except OSError as e:
        log.warning("faulthandler 未启用: %s", e)

    def excepthook(exc_type, exc_value, exc_tb):
        log.critical("未捕获异常\n%s", "".join(traceback.format_exception(exc_type, exc_value, exc_tb)))
        try:
            sys.__excepthook__(exc_type, exc_value, exc_tb)
        except Exception:
            pass

    sys.excepthook = excepthook

    if hasattr(threading, "excepthook"):
        _prev_thread = threading.excepthook

        def threading_excepthook(args):  # type: ignore[no-redef]
            log.critical(
                "线程未捕获异常 thread=%r\n%s",
                getattr(args.thread, "name", None) or args.thread,
                "".join(traceback.format_exception(args.exc_type, args.exc_value, args.exc_traceback)),
            )
            try:
                _prev_thread(args)
            except Exception:
                pass

        threading.excepthook = threading_excepthook  # type: ignore[assignment]

    def _heartbeat_loop():
        while True:
            try:
                with open(heartbeat_path, "w", encoding="utf-8") as hf:
                    hf.write(f"{_now_ts()} pid={os.getpid()} heartbeat_ok\n")
            except OSError:
                pass
            time.sleep(heartbeat_interval_sec)

    threading.Thread(target=_heartbeat_loop, name="wb-heartbeat", daemon=True).start()

    def _atexit_normal():
        log.info("atexit: 进程即将退出（正常路径或解释器关闭）")

    atexit.register(_atexit_normal)
