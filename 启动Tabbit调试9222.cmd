@echo off
rem Restart Tabbit with CDP debug port 9222 (douyin fav-sync needs it)
rem Usage: close Tabbit first, then double-click this file.
tasklist /FI "IMAGENAME eq Tabbit.exe" 2>nul | find /I "Tabbit.exe" >nul
if not errorlevel 1 (
  echo [!] Tabbit is still running. Please close it completely, then run this again.
  pause
  exit /b 1
)
start "" "D:\Users\Administrator\AppData\Local\Tabbit\Application\Tabbit.exe" --remote-debugging-port=9222
echo [OK] Tabbit started with debug port 9222. Now click sync in the panel again.
timeout /t 3 >nul
