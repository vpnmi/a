#!/bin/bash
# 一次性远端部署 — 启动 FastGPT,reload Apache,验收
set -u
echo "=== [1/4] docker compose up =="
cd /opt/fastgpt
docker compose up -d 2>&1 | tail -30

echo
echo "=== [2/4] reload Apache =="
/www/server/apache/bin/apachectl graceful 2>&1

echo
echo "=== [3/4] container status =="
sleep 5
docker compose ps --format 'table {{.Service}}\t{{.Status}}' 2>&1 | head -20

echo
echo "=== [4/4] local FastGPT health =="
for i in 1 2 3 4 5 6; do
  rc=$(curl -s -o /dev/null -w "%{http_code}" --max-time 5 http://127.0.0.1:3300/ 2>/dev/null)
  echo "try $i: HTTP $rc"
  if [ "$rc" = "200" ] || [ "$rc" = "302" ] || [ "$rc" = "307" ]; then
    echo ">>> FastGPT 起来了"
    break
  fi
  sleep 5
done

echo
echo "=== bonus: check if BT firewall banned us =="
ipset list 2>/dev/null | grep -E '^Name:|103\.62' | head -10
iptables -L INPUT -n 2>/dev/null | grep -E 'DROP|REJECT' | head -10
