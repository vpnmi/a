set -e

CONFIG="/usr/local/etc/xray/config.json"
NEW_PORT="8443"
SERVER_NAME="www.cloudflare.com"
SERVER_IP="$(curl -s https://api.ipify.org)"

UUID="$(jq -r '.inbounds[0].settings.clients[0].id' "$CONFIG")"

KEYS="$(/usr/local/bin/xray x25519)"
PRIVATE_KEY="$(printf '%s\n' "$KEYS" | awk -F': ' '/PrivateKey:/ {print $2}')"
PUBLIC_KEY="$(printf '%s\n' "$KEYS" | awk -F': ' '/PublicKey\)|PublicKey:/ {print $2}')"
SHORT_ID="$(openssl rand -hex 8)"

if [ -z "$PRIVATE_KEY" ] || [ -z "$PUBLIC_KEY" ]; then
  echo "failed to parse reality keypair"
  printf '%s\n' "$KEYS"
  exit 1
fi

jq \
  --argjson port "$NEW_PORT" \
  --arg sn "$SERVER_NAME" \
  --arg pk "$PRIVATE_KEY" \
  --arg sid "$SHORT_ID" \
  '
  .inbounds[0].port = $port
  | .inbounds[0].streamSettings.realitySettings.dest = ($sn + ":443")
  | .inbounds[0].streamSettings.realitySettings.serverNames = [$sn]
  | .inbounds[0].streamSettings.realitySettings.privateKey = $pk
  | .inbounds[0].streamSettings.realitySettings.shortIds = [$sid]
  ' "$CONFIG" > /tmp/xray-config.json

mv /tmp/xray-config.json "$CONFIG"

if command -v ufw >/dev/null 2>&1; then
  if ufw status | awk 'NR==1{print $2}' | awk '{exit ($1=="active")?0:1}'; then
    ufw allow ${NEW_PORT}/tcp || true
  fi
fi

systemctl restart xray
systemctl is-active xray
ss -lntp | awk 'NR==1 || /:8443/'

VLESS_URI="vless://${UUID}@${SERVER_IP}:${NEW_PORT}?encryption=none&flow=xtls-rprx-vision&security=reality&sni=${SERVER_NAME}&fp=chrome&pbk=${PUBLIC_KEY}&sid=${SHORT_ID}&type=tcp&headerType=none#JP-Reality-8443"

cat > /root/vless-reality-client.txt <<EOF
server_ip=${SERVER_IP}
port=${NEW_PORT}
uuid=${UUID}
flow=xtls-rprx-vision
security=reality
sni=${SERVER_NAME}
public_key=${PUBLIC_KEY}
short_id=${SHORT_ID}
vless_uri=${VLESS_URI}
EOF

echo "===== REPAIRED_VLESS_REALITY ====="
cat /root/vless-reality-client.txt
