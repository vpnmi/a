set -e

CONFIG="/usr/local/etc/xray/config.json"
SERVER_IP="$(curl -s https://api.ipify.org)"
UUID="$(jq -r '.inbounds[0].settings.clients[0].id' "$CONFIG")"
SHORT_ID="$(jq -r '.inbounds[0].streamSettings.realitySettings.shortIds[0]' "$CONFIG")"
SERVER_NAME="$(jq -r '.inbounds[0].streamSettings.realitySettings.serverNames[0]' "$CONFIG")"

KEYS="$(/usr/local/bin/xray x25519)"
PRIVATE_KEY="$(printf '%s\n' "$KEYS" | awk -F': ' '/PrivateKey:/ {print $2}')"
PUBLIC_KEY="$(printf '%s\n' "$KEYS" | awk -F': ' '/PublicKey\)|PublicKey:/ {print $2}')"

if [ -z "$PRIVATE_KEY" ] || [ -z "$PUBLIC_KEY" ]; then
  echo "failed to parse reality keypair"
  printf '%s\n' "$KEYS"
  exit 1
fi

jq --arg pk "$PRIVATE_KEY" '.inbounds[0].streamSettings.realitySettings.privateKey = $pk' "$CONFIG" > /tmp/xray-config.json
mv /tmp/xray-config.json "$CONFIG"

systemctl restart xray
systemctl is-active xray
ss -lntp | awk 'NR==1 || /:443/'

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

echo "===== FINAL_VLESS_REALITY ====="
cat /root/vless-reality-client.txt
