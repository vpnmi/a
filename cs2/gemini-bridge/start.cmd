@echo off
cd /d "%~dp0"
REM ================================================================
REM Supervisor mode: 不管 node 怎么死, cmd 自己保活, 3 秒重启.
REM Task Scheduler 启 start.cmd 一次, 后续靠 :loop 自循环, 不会卡 5 次重试上限.
REM 想停: 关 cmd 窗口 / Stop-Process cmd.exe (filter start.cmd) + node.exe (filter bridge.js)
REM ================================================================
:loop
echo === GeminiBridge starting at %DATE% %TIME% === >> bridge.log
node bridge.js >> bridge.log 2>> bridge.err.log
echo === GeminiBridge exited code %ERRORLEVEL% at %DATE% %TIME%, restart in 3s === >> bridge.log
timeout /t 3 /nobreak > nul
goto loop
