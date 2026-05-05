#!/usr/bin/env python3
"""
全部清理用的小工具：不占用 .browser_data，由主程序在点击「全部清理」时启动。
主程序退出后本脚本删除 .browser_data，再重新启动主程序，并传入本进程 PID 供主程序关闭。
用法: python clear_browser_data_helper.py <主进程PID> <.browser_data 路径> <程序目录>
"""

import os
import sys
import time
import shutil
import subprocess


def _process_exists(pid: int) -> bool:
    """判断进程 pid 是否仍存在。"""
    try:
        if sys.platform == "win32":
            import ctypes
            kernel32 = ctypes.windll.kernel32  # type: ignore
            PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
            h = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
            if h:
                kernel32.CloseHandle(h)
                return True
            return False
        else:
            os.kill(pid, 0)
            return True
    except (OSError, ProcessLookupError, AttributeError):
        return False


def main():
    if len(sys.argv) < 4:
        return
    try:
        main_pid = int(sys.argv[1])
    except ValueError:
        return
    browser_data_dir = sys.argv[2]
    script_dir = sys.argv[3]
    if not os.path.isdir(script_dir):
        return

    # 进度窗口：播报进度，主程序启动后自动关闭
    progress_win = None
    progress_label = None

    def _show_progress(msg: str):
        nonlocal progress_win, progress_label
        try:
            import tkinter as tk
            if progress_win is None:
                progress_win = tk.Tk()
                progress_win.title("清理全部缓存")
                progress_win.resizable(False, False)
                progress_label = tk.Label(progress_win, text=msg, padx=32, pady=24, font=("Microsoft YaHei", 18))
                progress_label.pack()
                progress_win.attributes("-topmost", True)
                progress_win.update_idletasks()
                w = progress_win.winfo_width()
                h = progress_win.winfo_height()
                sw = progress_win.winfo_screenwidth()
                sh = progress_win.winfo_screenheight()
                x = (sw - w) // 2
                y = (sh - h) // 2
                progress_win.geometry(f"+{x}+{y}")
            else:
                progress_label.config(text=msg)
            progress_win.update()
        except Exception:
            pass

    _show_progress("正在等待主程序关闭…")

    # 等待主进程退出
    while _process_exists(main_pid):
        time.sleep(0.4)
        if progress_win:
            progress_win.update()

    # 再稍等，确保文件句柄释放
    time.sleep(0.5)

    _show_progress("正在清理缓存…")
    if progress_win:
        progress_win.update()

    # 删除 .browser_data
    if os.path.isdir(browser_data_dir):
        try:
            shutil.rmtree(browser_data_dir)
        except Exception:
            pass

    main_script = os.path.join(script_dir, "xianyu_browser_ui.py")
    if not os.path.isfile(main_script):
        if progress_win:
            progress_win.destroy()
        return

    _show_progress("正在重启主程序…")
    if progress_win:
        progress_win.update()

    helper_pid = str(os.getpid())
    try:
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
        subprocess.Popen(
            [sys.executable, main_script, "--cleanup-helper-pid", helper_pid],
            cwd=script_dir,
            creationflags=creationflags,
        )
    except Exception:
        pass

    # 等待主程序启动后关闭进度窗口
    time.sleep(1.5)
    try:
        if progress_win:
            progress_win.destroy()
    except Exception:
        pass
    sys.exit(0)


if __name__ == "__main__":
    main()
