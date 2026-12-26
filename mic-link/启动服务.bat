@echo off
chcp 65001 >nul 2>nul
set PYTHONUTF8=1
cd /d "%~dp0"
set PY="C:\Users\Administrator\AppData\Local\Doubao\User Data\sandbox_runtime\bases\443d029cf52a32ab98529bf54f395ce1\python\python.exe"
if not exist "%PY%" set PY=python
"%PY%" server.py
pause