@echo off
chcp 65001 >nul 2>nul
set PYTHONUTF8=1
set PYTHONIOENCODING=utf-8
where pwsh >nul 2>nul
if %errorlevel%==0 (
  pwsh -NoProfile -ExecutionPolicy Bypass -File "%~dp0install_client.ps1"
) else (
  powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0install_client.ps1"
)
if errorlevel 1 pause