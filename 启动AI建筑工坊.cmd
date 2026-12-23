@echo off
setlocal
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0start-web.ps1"
if errorlevel 1 (
  echo.
  echo AI-Builder failed to start. Read the message above.
  pause
)
endlocal
