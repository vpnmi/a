@echo off
chcp 65001 >nul
cd /d "%~dp0"

echo ========================================
echo 闲鱼助手 UI 启动脚本
echo ========================================
echo.

echo [1/2] 检查 Python...
python --version 2>nul
if errorlevel 1 (
    echo 错误: 未找到 python，请先安装 Python 并加入 PATH。
    pause
    exit /b 1
)

REM 检测是否为 3.14+（alpha/新版本可能导致 PyQt6-WebEngine 崩溃 -1073741819）
for /f "tokens=2 delims= " %%v in ('python -c "import sys; v=sys.version_info; print('%s.%s'%%(v.major,v.minor))" 2^>nul') do set PYVER=%%v
echo 当前 Python 版本: %PYVER%
if "%PYVER%"=="3.14" (
    echo.
    echo *** 警告: Python 3.14 为预览版，PyQt6/WebEngine 可能不兼容，易出现崩溃 -1073741819 ***
    echo *** 建议: 安装 Python 3.11 或 3.12 稳定版，用其创建虚拟环境后运行 ***
    echo     下载: https://www.python.org/downloads/
    echo.
)

echo.
echo [2/2] 启动闲鱼助手（若出现错误会显示在下方）...
echo 若窗口未弹出，请查看本窗口中的报错信息。
echo ========================================
python xianyu_browser_ui.py

echo.
echo 程序已退出，退出码: %errorlevel%
pause
