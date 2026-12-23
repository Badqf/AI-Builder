@echo off
setlocal
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0stop-web.ps1"
if errorlevel 1 (
  echo.
  echo AI-Builder reported an error while stopping. Read the message above.
  pause
)
endlocal
