@echo off
chcp 65001 >nul
cls

:: ============================================
:: 千牛AI客服系统 - 智能安装程序
:: 自动检测并配置浏览器环境
:: ============================================

echo.
echo ╔══════════════════════════════════════════════════════╗
echo ║      千牛AI客服系统 - 智能安装程序                   ║
echo ║      版本：1.0                                      ║
echo ╚══════════════════════════════════════════════════════╝
echo.

:: 设置颜色（可选）
color 0A

:: ============================================
:: 步骤1：检查Python环境
:: ============================================
echo [1/5] 检查Python环境...
python --version >nul 2>&1
if %errorlevel% neq 0 (
    echo.
    echo ❌ 错误：未检测到Python！
    echo.
    echo 请先安装Python 3.8或更高版本
    echo 下载地址：https://www.python.org/downloads/
    echo.
    pause
    exit /b 1
)

echo ✅ Python环境正常
echo.

:: ============================================
:: 步骤2：检测Chrome浏览器
:: ============================================
echo [2/5] 检测Chrome浏览器...

set "CHROME_FOUND=0"
set "CHROME_PATH="

:: 检测常见Chrome安装位置
if exist "%ProgramFiles%\Google\Chrome\Application\chrome.exe" (
    set "CHROME_FOUND=1"
    set "CHROME_PATH=%ProgramFiles%\Google\Chrome\Application\chrome.exe"
)

if exist "%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe" (
    set "CHROME_FOUND=1"
    set "CHROME_PATH=%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe"
)

if exist "%LocalAppData%\Google\Chrome\Application\chrome.exe" (
    set "CHROME_FOUND=1"
    set "CHROME_PATH=%LocalAppData%\Google\Chrome\Application\chrome.exe"
)

if "%CHROME_FOUND%"=="1" (
    echo ✅ 检测到Chrome浏览器
    echo    位置：%CHROME_PATH%
    echo.
    echo 系统将使用已安装的Chrome浏览器
    set "USE_SYSTEM_CHROME=1"
) else (
    echo ⚠️  未检测到Chrome浏览器
    echo.
    echo 将使用内置的Chromium浏览器
    set "USE_SYSTEM_CHROME=0"
)

echo.

:: ============================================
:: 步骤3：安装Python依赖
:: ============================================
echo [3/5] 安装Python依赖...
echo.

:: 使用国内镜像加速
pip install playwright selenium pyautogui pyperclip uiautomation psutil -i https://pypi.tuna.tsinghua.edu.cn/simple

if %errorlevel% neq 0 (
    echo.
    echo ❌ 依赖安装失败！
    pause
    exit /b 1
)

echo.
echo ✅ 依赖安装成功
echo.

:: ============================================
:: 步骤4：配置浏览器环境
:: ============================================
echo [4/5] 配置浏览器环境...

if "%USE_SYSTEM_CHROME%"=="0" (
    echo.
    echo 正在配置内置Chromium浏览器...
    
    :: 检查是否已有打包的Chromium
    if exist "chromium_portable" (
        echo ✅ 使用打包的Chromium浏览器
        
        :: 设置环境变量（写入配置文件）
        echo USE_BUNDLED_CHROMIUM=1 > config.ini
        echo CHROMIUM_PATH=%cd%\chromium_portable >> config.ini
        
    ) else (
        echo.
        echo 未找到打包的Chromium，将自动下载...
        echo 这可能需要几分钟时间，请耐心等待...
        echo.
        
        :: 安装Playwright的Chromium
        playwright install chromium
        
        if %errorlevel% neq 0 (
            echo.
            echo ❌ Chromium安装失败！
            echo.
            echo 可能的原因：
            echo 1. 网络连接问题
            echo 2. 防火墙限制
            echo.
            echo 解决方案：
            echo - 检查网络连接
            echo - 手动运行：playwright install chromium
            pause
            exit /b 1
        )
        
        echo USE_BUNDLED_CHROMIUM=0 > config.ini
    )
) else (
    echo ✅ 配置使用系统Chrome浏览器
    echo USE_SYSTEM_CHROME=1 > config.ini
)

echo.

:: ============================================
:: 步骤5：创建快捷方式
:: ============================================
echo [5/5] 创建快捷方式...

:: 创建运行脚本
(
echo @echo off
echo cd /d "%%~dp0"
echo.
echo :: 读取配置
echo if exist config.ini ^(
echo     for /f "tokens=1,2 delims==" %%%%a in ^(config.ini^) do ^(
echo         if "%%%%a"=="CHROMIUM_PATH" set "PLAYWRIGHT_BROWSERS_PATH=%%%%b"
echo     ^)
echo ^)
echo.
echo :: 运行主程序
echo cd 程序文件
echo python 千牛AI客服自动化.py
echo.
echo pause
) > "运行千牛AI客服.bat"

echo ✅ 快捷方式创建成功
echo.

:: ============================================
:: 安装完成
:: ============================================
echo.
echo ╔══════════════════════════════════════════════════════╗
echo ║              ✅ 安装完成！                           ║
echo ╚══════════════════════════════════════════════════════╝
echo.
echo 环境配置：
if "%USE_SYSTEM_CHROME%"=="1" (
    echo   浏览器：系统Chrome
) else (
    echo   浏览器：内置Chromium
)
echo.
echo 使用方法：
echo   双击"运行千牛AI客服.bat"启动程序
echo.
echo 首次使用：
echo   1. 程序会自动打开浏览器
echo   2. 请在浏览器中手动登录淘宝账号
echo   3. 登录成功后按回车继续
echo   4. 以后无需重复登录
echo.

pause
