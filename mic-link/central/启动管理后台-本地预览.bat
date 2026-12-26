@echo off
chcp 65001 >nul
cd /d "%~dp0"
set PYTHONUTF8=1
set "PY=python"
where python >nul 2>nul || set "PY=C:\Users\Administrator\AppData\Local\Doubao\User Data\sandbox_runtime\bases\443d029cf52a32ab98529bf54f395ce1\python\python.exe"
echo 正在启动 Malink 管理后台本地预览...
echo   管理后台: https://127.0.0.1:8444/admin   账号 admin / malink2026
echo   手机同一 Wi-Fi 打开: https://电脑IP:8444/admin （自签证书点“继续访问”）
echo   信令端口用 18443，不影响正在跑的 8443 生产服务
"%PY%" central.py --port 18443 --admin-port 8444
pause
