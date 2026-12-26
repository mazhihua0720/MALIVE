#!/usr/bin/env bash
# Malink 总服务器一键部署（Ubuntu 22.04+/Debian 12+，root 运行）
# 一个进程同时提供：信令/更新端口（默认443） + 管理后台端口（默认4443，/admin）
# 用法: bash deploy_central.sh <公网IP> [信令端口默认443] [管理后台端口默认4443]
set -e
IP="${1:?用法: bash deploy_central.sh <公网IP> [信令端口] [管理后台端口]}"
PORT="${2:-443}"
ADMIN_PORT="${3:-4443}"
DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$DIR"

command -v python3 >/dev/null || { apt-get update && apt-get install -y python3 python3-pip openssl; }
python3 -c "import websockets" 2>/dev/null || python3 -m pip install --break-system-packages websockets 2>/dev/null || python3 -m pip install websockets

if [ ! -f cert.pem ]; then
  openssl req -x509 -newkey rsa:2048 -nodes -days 3650 \
    -keyout key.pem -out cert.pem -subj "/CN=Malink Central" \
    -addext "subjectAltName=IP:${IP}" 2>/dev/null
  echo "自签证书已生成（手机首次访问需点一次继续访问）"
fi

mkdir -p pkg
[ -f manifest.json ] || echo '{"version":"0.0.0","page_build":0,"url":"","sha256":"","channel":"stable"}' > manifest.json

if command -v ufw >/dev/null; then
  ufw allow ${PORT}/tcp || true
  ufw allow ${ADMIN_PORT}/tcp || true
  ufw allow 3478/udp || true
fi

cat > /etc/systemd/system/malink-central.service <<EOF
[Unit]
Description=Malink Central (signaling + updates + admin console)
After=network.target
[Service]
WorkingDirectory=${DIR}
ExecStart=/usr/bin/python3 ${DIR}/central.py --port ${PORT} --admin-port ${ADMIN_PORT}
Restart=always
RestartSec=3
[Install]
WantedBy=multi-user.target
EOF
systemctl daemon-reload
systemctl enable --now malink-central
sleep 2
systemctl --no-pager -l status malink-central | head -12
echo "部署完成："
echo "  信令/更新  https://${IP}:${PORT}/   清单 https://${IP}:${PORT}/manifest.json"
echo "  管理后台    https://${IP}:${ADMIN_PORT}/admin   默认账号 admin / malink2026（登录后立即改密码）"
echo "  数据文件    ${DIR}/admin_store.json（管理员/套餐/授权/订单，勿公开）"