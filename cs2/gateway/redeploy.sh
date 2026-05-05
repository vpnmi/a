#!/bin/bash
# Gateway P0 一键重部署 + 诊断
set -e

IMG_TAR="/root/_gateway_p0fix3.tar.gz"
IMG_TAG="gateway:p0fix3"
HTML="/opt/ai-platform/aizhenghe/data/openwebui-index.html"

echo "==== [1/7] 检查镜像 tar 是否存在 ===="
ls -lh "$IMG_TAR" || { echo "FATAL: $IMG_TAR 不存在, 先 scp 上传"; exit 1; }

echo ""
echo "==== [2/7] docker load 新镜像 ===="
gunzip -c "$IMG_TAR" | docker load

echo ""
echo "==== [3/7] 列出本地 gateway 镜像 ===="
docker images | grep -i gateway || true

echo ""
echo "==== [4/7] 删除旧容器 + 启新容器 ===="
docker rm -f aizh-gateway 2>/dev/null || true
docker run -d --name aizh-gateway --restart unless-stopped \
  --network aizhenghe-net \
  -p 127.0.0.1:9000:9000 \
  --env-file /opt/ai-platform/aizhenghe/.env.gateway \
  --add-host=host.docker.internal:host-gateway \
  "$IMG_TAG"

sleep 3
echo ""
echo "==== [5/7] 容器状态 + 镜像 tag 校验 ===="
docker ps --filter name=aizh-gateway --format "table {{.Names}}\t{{.Image}}\t{{.Status}}"

echo ""
echo "==== [6/7] 校验容器内 auth-inject.js 是否新版 (期望 banner=0) ===="
BANNER_CNT=$(docker exec aizh-gateway grep -c showBanner /app/app/static/auth-inject.js || echo "ERR")
KILL_CNT=$(docker exec aizh-gateway grep -c killBanner /app/app/static/auth-inject.js || echo "ERR")
echo "容器内 showBanner 出现次数 = $BANNER_CNT (应该是 0)"
echo "容器内 killBanner 出现次数 = $KILL_CNT (应该 >=1)"
[ "$BANNER_CNT" = "0" ] && [ "$KILL_CNT" != "0" ] && echo "✅ 镜像内代码是新版" || echo "❌ 镜像不是新版, 检查 IMG_TAR 是不是上传错文件"

echo ""
echo "==== [7/7] 更新 OpenWebUI index.html 的 ?v= 时间戳 (破缓存) ===="
TS=$(date +%s)
if [ -f "$HTML" ]; then
  sed -i "s|/_tj/auth-inject.js?v=[0-9]*|/_tj/auth-inject.js?v=$TS|g" "$HTML"
  echo "新 timestamp: $TS"
  grep "_tj/auth-inject.js" "$HTML" || echo "⚠️ HTML 里没找到 auth-inject.js 引用"
else
  echo "⚠️ $HTML 不存在 - 自定义 HTML 没 bind-mount, 不需要破缓存"
fi

echo ""
echo "==== 完成 ===="
echo ""
echo "🧪 现在外部验证 (本机或浏览器都行):"
echo "   curl -s https://chat.tejiaapi.com/_tj/auth-inject.js?bust=\$RANDOM | grep -c showBanner"
echo "   期望: 0"
echo ""
echo "🧪 模型菜单端 (内网):"
echo "   curl -s http://127.0.0.1:9000/v1/models -H 'Authorization: Bearer oA78FKM-GviDeRnOoauaShRZNWnNkljpRUYK8KskPYA' -H 'X-OpenWebUI-User-Id: anyuser' | python3 -m json.tool | head -30"
echo ""
echo "🧪 浏览器无痕窗口刷新 chat.tejiaapi.com → 横幅应消失"
echo "   如果模型菜单仍空 → 这是 OpenWebUI 的模型权限问题, 加 BYPASS_MODEL_ACCESS_CONTROL=true 给 openwebui 容器"
