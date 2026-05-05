@echo off
cd /d "%~dp0"
REM 使用 -B 不寫入 .pyc，強制載入最新程式碼（避免舊快取導致 ppassword_hash 等錯誤）
"%~dp0venv\Scripts\python.exe" -B xianyu_browser_ui.py
pause
