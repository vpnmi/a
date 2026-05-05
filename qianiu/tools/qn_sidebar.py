"""千牛 AI 客服 — 吸附栏入口(PySide6 重构后,这里只转发到 qn_sidebar_qt.app)。

兼容旧 CLI:
  python tools/qn_sidebar.py                # 自动:多千牛 → 每个 1 子进程,单千牛 → 单跑
  python tools/qn_sidebar.py --launch-all   # 显式多账号 launcher
  python tools/qn_sidebar.py --hwnd 0xXXX   # 子进程模式(由 launcher 自动传)
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))


def _ensure_qt():
    try:
        import PySide6  # noqa: F401
    except ImportError:
        sys.stderr.write(
            "\n[qn_sidebar] 缺依赖:PySide6\n"
            "  请运行:  pip install PySide6\n"
            "  (吸附栏已重构为 PySide6 桌面 app,旧 tkinter 版已弃用)\n\n"
        )
        sys.exit(2)


if __name__ == "__main__":
    _ensure_qt()
    from qn_sidebar_qt.app import main
    main()
