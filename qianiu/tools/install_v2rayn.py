import os
import shutil
import subprocess
import urllib.request
import zipfile
from pathlib import Path


TAG = "7.20.4"
ASSET = "v2rayN-windows-64-desktop.zip"
URL = f"https://github.com/2dust/v2rayN/releases/download/{TAG}/{ASSET}"
INSTALL_DIR = Path(r"C:\Users\li\Desktop\v2rayN")
ZIP_PATH = Path(r"C:\Users\li\Desktop\v2rayN-windows-64-desktop.zip")


def main() -> None:
    if INSTALL_DIR.exists():
        shutil.rmtree(INSTALL_DIR)
    INSTALL_DIR.mkdir(parents=True, exist_ok=True)

    urllib.request.urlretrieve(URL, ZIP_PATH)
    with zipfile.ZipFile(ZIP_PATH, "r") as zf:
        zf.extractall(INSTALL_DIR)
    ZIP_PATH.unlink(missing_ok=True)

    exe_path = INSTALL_DIR / "v2rayN.exe"
    if not exe_path.exists():
        raise FileNotFoundError(f"v2rayN.exe not found in {INSTALL_DIR}")

    subprocess.Popen([str(exe_path)], cwd=str(INSTALL_DIR), shell=False)
    print(f"INSTALLED_DIR={INSTALL_DIR}")
    print(f"EXE={exe_path}")


if __name__ == "__main__":
    main()
