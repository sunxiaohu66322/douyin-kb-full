@echo off
rem ============================================================
rem  Launch ego lite WITH CDP debug port.
rem  All logic and all Chinese output live in launch_ego_debug.py
rem  (cmd.exe reads this file as GBK; any non-ASCII byte here
rem   breaks the parser - that bug happened on 2026-10-24.)
rem  THIS FILE MUST STAY PURE ASCII.
rem ============================================================
setlocal
cd /d "%~dp0"

set "PY=F:\pyenvs\douyin\Scripts\python.exe"
if not exist "%PY%" set "PY=python"

"%PY%" launch_ego_debug.py %*
set RC=%ERRORLEVEL%

echo.
if "%RC%"=="0" echo [DONE] exit=%RC%
if not "%RC%"=="0" echo [STOP] exit=%RC%
echo.
pause
endlocal
