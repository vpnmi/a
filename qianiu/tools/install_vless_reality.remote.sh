set -e
export DEBIAN_FRONTEND=noninteractive

apt-get update -y
apt-get install -y curl unzip jq openssl

bash -c "$(curl -L https://github.com/XTLS/Xray-install/raw/main/install-release.sh)" @ install -u root

UUID="$(/usr/local/bin/xray uuid)"
KEYS="$(/usr/local/bin/xray x25519)"
PRIVATE_KEY="$(printf '%s\n' "$KEYS" | awk '/Private key:/ {print $3}')"
PUBLIC_KEY="$(printf '%s\n' "$KEYS" | awk '/Public key:/ {print $3}')"
SHORT_ID="$(openssl rand -hex 8)"
SERVER_IP="$(curl -s https://api.ipify.org)"
SERVER_NAME="www.cloudflare.com"

cat > /usr/local/etc/xray/config.json <<EOF
{
  "log": {
    "loglevel": "warning"
  },
  "inbounds": [
    {
      "listen": "0.0.0.0",
      "port": 443,
      "protocol": "vless",
      "settings": {
        "clients": [
          {
            "id": "${UUID}",
            "flow": "xtls-rprx-vision"
          }
        ],
        "decryption": "none"
      },
      "streamSettings": {
        "network": "tcp",
        "security": "reality",
        "realitySettings": {
          "show": false,
          "dest": "${SERVER_NAME}:443",
          "xver": 0,
          "serverNames": [
            "${SERVER_NAME}"
          ],
          "privateKey": "${PRIVATE_KEY}",
          "shortIds": [
            "${SHORT_ID}"
          ]
        }
      },
      "sniffing": {
        "enabled": true,
        "destOverride": [
          "http",
          "tls",
          "quic"
        ]
      }
    }
  ],
  "outbounds": [
    {
      "protocol": "freedom",
      "settings": {}
    }
  ]
}
EOF

systemctl daemon-reload
systemctl enable xray
systemctl restart xray
systemctl --no-pager --full status xray

VLESS_URI="vless://${UUID}@${SERVER_IP}:443?encryption=none&flow=xtls-rprx-vision&security=reality&sni=${SERVER_NAME}&fp=chrome&pbk=${PUBLIC_KEY}&sid=${SHORT_ID}&type=tcp&headerType=none#JP-Reality"

cat > /root/vless-reality-client.txt <<EOF
server_ip=${SERVER_IP}
port=443
uuid=${UUID}
flow=xtls-rprx-vision
security=reality
sni=${SERVER_NAME}
public_key=${PUBLIC_KEY}
short_id=${SHORT_ID}
vless_uri=${VLESS_URI}
EOF

echo "===== VLESS_REALITY_RESULT ====="
cat /root/vless-reality-client.txt
echo "===== PORT_CHECK ====="
ss -lntp | awk 'NR==1 || /:443/'
