@echo off
REM Double-click launcher for Windows Explorer.
REM Runs Shiel's one-click installer and opens the Setup Wizard in your browser.
setlocal
set "HERE=%~dp0"
if exist "%HERE%install.ps1" (
  powershell -NoProfile -ExecutionPolicy Bypass -File "%HERE%install.ps1"
) else (
  powershell -NoProfile -ExecutionPolicy Bypass -Command "irm https://raw.githubusercontent.com/shiel-app/shiel-app/main/install.ps1 | iex"
)
if errorlevel 1 pause
