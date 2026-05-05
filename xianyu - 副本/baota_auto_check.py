# 启动时自动检查宝塔面板连通与服务器 Python 环境，结果写入日志，无需用户手动运行脚本。
import os
import sys

_ROOT = os.path.dirname(os.path.abspath(__file__))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)
_SCRIPTS = os.path.join(_ROOT, "scripts")
if _SCRIPTS not in sys.path:
    sys.path.insert(0, _SCRIPTS)

try:
    from dotenv import load_dotenv
    load_dotenv(os.path.join(_ROOT, ".env"))
    load_dotenv(os.path.join(_ROOT, ".env.local"))
except Exception:
    pass


def do_auto_check():
    """在后台线程中执行一次宝塔 + Python 环境检查，结果打日志。"""
    try:
        from baota_api_help import run_auto_check
        did_run, msg = run_auto_check()
        if not did_run or not msg:
            return
        try:
            from loguru import logger
            logger.info("[宝塔自动检查] {}", msg)
        except Exception:
            print("[宝塔自动检查]", msg, flush=True)
    except Exception as e:
        try:
            from loguru import logger
            logger.debug("宝塔自动检查跳过: {}", e)
        except Exception:
            pass


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "deploy":
        from baota_api_help import run_deploy
        print(run_deploy())
