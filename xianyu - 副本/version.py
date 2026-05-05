# 本地程序版本号：仅以全局设置保存的 local_app_version.txt 为准，唯一方案，无兜底
# 打包(frozen)时：先读 exe 同目录（用户保存的），若无或空再读 _MEIPASS（打包进去的默认），避免打包后版本号不显示
import os
import sys


def _get_version_file_dir():
    """写版本号时用：打包后 exe 同目录；未打包时与 version.py 同目录（项目根），这样保存的就是你看到的 local_app_version.txt。"""
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))


def _get_packed_version_file():
    """打包后打包进去的 local_app_version.txt 在 _MEIPASS 下。"""
    if getattr(sys, "frozen", False) and getattr(sys, "_MEIPASS", None):
        return os.path.join(sys._MEIPASS, "local_app_version.txt")
    return None


_version_file_dir = _get_version_file_dir()
LOCAL_APP_VERSION_FILE = os.path.join(_version_file_dir, "local_app_version.txt")


def get_local_app_version():
    """只读本地文件：未打包读项目根；打包后先读 exe 同目录，若无或空再读 _MEIPASS（onedir 下 datas 在 _internal）。"""
    try:
        if os.path.isfile(LOCAL_APP_VERSION_FILE):
            with open(LOCAL_APP_VERSION_FILE, "r", encoding="utf-8") as f:
                s = (f.read() or "").strip()
            if s:
                return s
    except Exception:
        pass
    packed = _get_packed_version_file()
    if packed and os.path.isfile(packed):
        try:
            with open(packed, "r", encoding="utf-8") as f:
                s = (f.read() or "").strip()
            if s:
                # 打包后首次运行：把 _MEIPASS 里的版本文件复制到 exe 同目录，这样根目录能看到且下次直接读
                try:
                    import shutil
                    os.makedirs(_version_file_dir, exist_ok=True)
                    shutil.copy2(packed, LOCAL_APP_VERSION_FILE)
                except Exception:
                    pass
                return s
        except Exception:
            pass
    return ""


def set_local_app_version(version: str):
    """全局设置里点保存时写入本地文件；你设置多少就保存多少，不写数据库。"""
    v = (version or "").strip()
    try:
        os.makedirs(_version_file_dir, exist_ok=True)
        with open(LOCAL_APP_VERSION_FILE, "w", encoding="utf-8") as f:
            f.write(v)
        return True
    except Exception:
        return False
