@echo off
rem ====================================================================
rem  Tabbit debug launcher -- starts Tabbit WITH a CDP debug port.
rem
rem  !!! ASCII ONLY !!! The console reads this file with codepage 936.
rem  Chinese text in this file (even in rem lines) gets mangled and the
rem  bytes after it are eaten, so following lines never run.
rem  Same trap is documented in 拆书车间\启动Ollama.cmd.
rem
rem  WHY THIS SCRIPT EXISTS (measured 2026-10-10):
rem    Tabbit is a Chromium single-instance app. When it is ALREADY
rem    running, launching it again just hands the command to the running
rem    instance and exits -- the extra arguments are DISCARDED.
rem    Measured: PID 8964 command line was
rem      Tabbit.exe --no-startup-window /prefetch:5
rem    with no debug flag, even though the shortcut was edited.
rem    So the old instance MUST be killed first. Editing the shortcut
rem    target alone can never work.
rem
rem  Usage:  tabbit-debug.cmd [port]        default port 9222
rem ====================================================================
setlocal enabledelayedexpansion
set "PORT=%~1"
if "%PORT%"=="" set "PORT=9222"
set "EXE=D:\Users\Administrator\AppData\Local\Tabbit\Application\Tabbit.exe"

if not exist "%EXE%" (
  echo [ERROR] Tabbit not found: %EXE%
  exit /b 1
)

echo [1/4] Killing running Tabbit instances ...
taskkill /F /T /IM Tabbit.exe >nul 2>&1
rem The single-instance lock needs a moment to release.
ping -n 4 127.0.0.1 >nul

echo [2/4] Checking port %PORT% ...
set "BUSY="
for /f "tokens=5" %%p in ('netstat -ano ^| findstr ":%PORT%" ^| findstr "LISTENING"') do (
  set "BUSY=1"
  echo   port %PORT% held by PID %%p -- killing it
  taskkill /F /PID %%p >nul 2>&1
)
if defined BUSY ping -n 3 127.0.0.1 >nul

echo [3/4] Starting Tabbit with --remote-debugging-port=%PORT% ...
start "" "%EXE%" --remote-debugging-port=%PORT%

echo [4/4] Waiting for the port to come up ...
set "OK="
for /l %%i in (1,1,20) do (
  if not defined OK (
    ping -n 2 127.0.0.1 >nul
    curl -s -m 2 http://127.0.0.1:%PORT%/json/version >nul 2>&1
    if not errorlevel 1 (
      set "OK=1"
      echo   OK - port %PORT% is ready
      curl -s -m 2 http://127.0.0.1:%PORT%/json/version
      echo.
    )
  )
)
if not defined OK (
  echo   [FAILED] port %PORT% not ready within 20s.
  echo   Check Task Manager that every Tabbit.exe is gone, then retry.
)

echo.
echo Panel: http://127.0.0.1:9123/douyin  (douyin workbench, split from 9100)
