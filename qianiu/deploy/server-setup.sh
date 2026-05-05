#!/usr/bin/env bash
# 千牛 AI 客服 — FastGPT 一键服务器部署
# 域名: kf.tejiaapi.com (已做泛解析,DNS 直接生效)
# 用法: 上传本脚本到服务器,chmod +x 后跑一次。脚本是 idempotent,能重跑。

set -euo pipefail

# ===================== 配置(可改) =====================
DOMAIN="kf.tejiaapi.com"
LE_EMAIL="admin@tejiaapi.com"          # Let's Encrypt 通知用,改成你常用邮箱
INSTALL_DIR="/opt/fastgpt"
COMPOSE_VERSION="v2.29.7"              # 兼容稳定版
DOCKER_REGISTRY_MIRROR="https://docker.1ms.run"

# Docker 用阿里云镜像源(国内拉镜像快)
ALI_REGISTRY="registry.cn-hangzhou.aliyuncs.com/fastgpt"
ALI_LABRING="registry.cn-hangzhou.aliyuncs.com/labring"

# ===================== 颜色输出 =====================
G=$'\e[32m'; Y=$'\e[33m'; R=$'\e[31m'; B=$'\e[34m'; N=$'\e[0m'
log()  { echo -e "${G}[$(date +%H:%M:%S)] $*${N}"; }
warn() { echo -e "${Y}[WARN] $*${N}"; }
err()  { echo -e "${R}[ERR]  $*${N}" >&2; }
hr()   { echo -e "${B}═══════════════════════════════════════${N}"; }

# ===================== 必备 root =====================
[[ $EUID -ne 0 ]] && { err "需要 root 跑(sudo bash $0)"; exit 1; }

# ===================== Step 1: 系统检测 =====================
hr; log "Step 1/8 — 系统检测"

if [[ -f /etc/os-release ]]; then . /etc/os-release; fi
log "OS: ${PRETTY_NAME:-unknown}"
log "Kernel: $(uname -r)"
log "RAM: $(free -h | awk '/^Mem:/{print $2}')"
log "Disk: $(df -h / | awk 'NR==2{print $4 " free"}')"

# ===================== Step 2: 装 Docker =====================
hr; log "Step 2/8 — Docker"

if ! command -v docker &> /dev/null; then
  log "安装 Docker..."
  curl -fsSL https://get.docker.com -o /tmp/get-docker.sh
  bash /tmp/get-docker.sh --mirror Aliyun
  systemctl enable docker
  systemctl start docker
else
  log "Docker 已装: $(docker --version)"
fi

# 加镜像加速
mkdir -p /etc/docker
cat > /etc/docker/daemon.json <<EOF
{
  "registry-mirrors": [
    "${DOCKER_REGISTRY_MIRROR}",
    "https://docker.m.daocloud.io",
    "https://hub-mirror.c.163.com"
  ],
  "log-driver": "json-file",
  "log-opts": { "max-size": "100m", "max-file": "5" }
}
EOF
systemctl restart docker
sleep 3

if ! docker compose version &> /dev/null; then
  log "装 docker compose plugin..."
  apt-get update -y && apt-get install -y docker-compose-plugin || \
    (curl -fsSL "https://github.com/docker/compose/releases/download/${COMPOSE_VERSION}/docker-compose-linux-x86_64" \
     -o /usr/local/lib/docker/cli-plugins/docker-compose && chmod +x /usr/local/lib/docker/cli-plugins/docker-compose)
fi
log "compose: $(docker compose version)"

# ===================== Step 3: 工作目录 =====================
hr; log "Step 3/8 — 工作目录"
mkdir -p "$INSTALL_DIR"/{pg/data,mongo/data,redis/data,minio/data,fastgpt/data,aiproxy-pg/data}
cd "$INSTALL_DIR"

# 生成强密码(只在首次)
if [[ ! -f .env ]]; then
  log "首次生成强密码..."
  PG_PSW=$(openssl rand -hex 16)
  MONGO_PSW=$(openssl rand -hex 16)
  REDIS_PSW=$(openssl rand -hex 16)
  MINIO_USER="minio$(openssl rand -hex 4)"
  MINIO_PSW=$(openssl rand -hex 24)
  ROOT_PSW=$(openssl rand -hex 12)
  ROOT_KEY=$(openssl rand -hex 24)
  AES_KEY=$(openssl rand -hex 16)
  TOKEN_KEY=$(openssl rand -hex 16)
  FILE_TOKEN_KEY=$(openssl rand -hex 16)
  PLUGIN_TOKEN=$(openssl rand -hex 16)
  CODE_SANDBOX_TOKEN=$(openssl rand -hex 16)
  AIPROXY_TOKEN=$(openssl rand -hex 16)

  cat > .env <<EOF
# 生成于 $(date)。**保管好**,泄露 = 别人控你 KB / API
DOMAIN=${DOMAIN}
PG_PSW=${PG_PSW}
MONGO_PSW=${MONGO_PSW}
REDIS_PSW=${REDIS_PSW}
MINIO_USER=${MINIO_USER}
MINIO_PSW=${MINIO_PSW}
ROOT_PSW=${ROOT_PSW}
ROOT_KEY=${ROOT_KEY}
AES_KEY=${AES_KEY}
TOKEN_KEY=${TOKEN_KEY}
FILE_TOKEN_KEY=${FILE_TOKEN_KEY}
PLUGIN_TOKEN=${PLUGIN_TOKEN}
CODE_SANDBOX_TOKEN=${CODE_SANDBOX_TOKEN}
AIPROXY_TOKEN=${AIPROXY_TOKEN}
EOF
  chmod 600 .env
  log "已写 ${INSTALL_DIR}/.env"
else
  log ".env 已存在,复用旧密码"
fi
. ./.env

# ===================== Step 4: 写 docker-compose.yml =====================
hr; log "Step 4/8 — docker-compose.yml"

cat > docker-compose.yml <<COMPOSE
# FastGPT 完整版 14 容器(全功能保留)
# 仅监听 127.0.0.1,nginx 反代 + Let's Encrypt 提供 HTTPS

x-share-db-config: &x-share-db-config
  MONGODB_URI: mongodb://myusername:\${MONGO_PSW}@fastgpt-mongo:27017/fastgpt?authSource=admin
  DB_MAX_LINK: 100
  REDIS_URL: redis://default:\${REDIS_PSW}@fastgpt-redis:6379
  STORAGE_VENDOR: minio
  STORAGE_REGION: us-east-1
  STORAGE_ACCESS_KEY_ID: \${MINIO_USER}
  STORAGE_SECRET_ACCESS_KEY: \${MINIO_PSW}
  STORAGE_PUBLIC_BUCKET: fastgpt-public
  STORAGE_PRIVATE_BUCKET: fastgpt-private
  STORAGE_EXTERNAL_ENDPOINT: http://fastgpt-minio:9000
  STORAGE_S3_ENDPOINT: http://fastgpt-minio:9000
  STORAGE_S3_FORCE_PATH_STYLE: true
  STORAGE_S3_MAX_RETRIES: 3

x-vec-config: &x-vec-config
  PG_URL: postgresql://username:\${PG_PSW}@fastgpt-pg:5432/postgres
  VECTOR_MAX_PROCESS: 15
  QA_MAX_PROCESS: 15
  HNSW_EF_SEARCH: 100

x-log-config: &x-log-config
  LOG_ENABLE_CONSOLE: true
  LOG_CONSOLE_LEVEL: info

services:
  fastgpt-pg:
    image: ${ALI_REGISTRY}/pgvector:0.8.0-pg15
    container_name: fastgpt-pg
    restart: always
    networks: [data]
    environment:
      POSTGRES_USER: username
      POSTGRES_PASSWORD: \${PG_PSW}
      POSTGRES_DB: postgres
    volumes:
      - ./pg/data:/var/lib/postgresql/data
    healthcheck:
      test: ['CMD','pg_isready','-U','username','-d','postgres']
      interval: 5s
      timeout: 10s
      retries: 10

  fastgpt-mongo:
    image: ${ALI_REGISTRY}/mongo:5.0.32
    container_name: fastgpt-mongo
    restart: always
    networks: [data]
    command: mongod --keyFile /data/mongodb.key --replSet rs0
    environment:
      - MONGO_INITDB_ROOT_USERNAME=myusername
      - MONGO_INITDB_ROOT_PASSWORD=\${MONGO_PSW}
    volumes:
      - ./mongo/data:/data/db
    healthcheck:
      test: ['CMD','mongo','-u','myusername','-p','\${MONGO_PSW}',
              '--authenticationDatabase','admin','--eval',"db.adminCommand('ping')"]
      interval: 10s
      timeout: 5s
      retries: 5
      start_period: 30s
    entrypoint:
      - bash
      - -c
      - |
        openssl rand -base64 128 > /data/mongodb.key
        chmod 400 /data/mongodb.key
        chown 999:999 /data/mongodb.key
        echo 'const isInited = rs.status().ok === 1
        if(!isInited){
          rs.initiate({_id:"rs0",members:[{_id:0,host:"fastgpt-mongo:27017"}]})
        }' > /data/initReplicaSet.js
        exec docker-entrypoint.sh "\$\$@" &
        until mongo -u myusername -p \${MONGO_PSW} --authenticationDatabase admin --eval "print('wait')"; do sleep 2; done
        mongo -u myusername -p \${MONGO_PSW} --authenticationDatabase admin /data/initReplicaSet.js
        wait \$\$!

  fastgpt-redis:
    image: ${ALI_REGISTRY}/redis:7.2-alpine
    container_name: fastgpt-redis
    restart: always
    networks: [data]
    command: redis-server --requirepass \${REDIS_PSW} --maxmemory 512mb --maxmemory-policy allkeys-lru
    volumes:
      - ./redis/data:/data
    healthcheck:
      test: ['CMD','redis-cli','-a','\${REDIS_PSW}','ping']
      interval: 5s
      timeout: 5s
      retries: 5

  fastgpt-minio:
    image: ${ALI_REGISTRY}/minio:RELEASE.2025-09-07T16-13-09Z
    container_name: fastgpt-minio
    restart: always
    networks: [data]
    environment:
      MINIO_ROOT_USER: \${MINIO_USER}
      MINIO_ROOT_PASSWORD: \${MINIO_PSW}
    volumes:
      - ./minio/data:/data
    command: server /data --console-address ":9001"
    healthcheck:
      test: ['CMD','mc','ready','local']
      interval: 10s
      timeout: 10s
      retries: 10
      start_period: 30s

  fastgpt-app:
    image: ${ALI_REGISTRY}/fastgpt:v4.14.15
    container_name: fastgpt-app
    restart: always
    networks: [data]
    ports:
      - "127.0.0.1:3300:3000"   # 仅 localhost(由 nginx 反代到外网)
    depends_on:
      fastgpt-pg: { condition: service_healthy }
      fastgpt-mongo: { condition: service_healthy }
      fastgpt-redis: { condition: service_healthy }
      fastgpt-minio: { condition: service_healthy }
      fastgpt-code-sandbox: { condition: service_healthy }
      fastgpt-plugin: { condition: service_healthy }
    environment:
      <<: [*x-share-db-config, *x-vec-config, *x-log-config]
      HOSTNAME: 0.0.0.0
      FE_DOMAIN: https://${DOMAIN}
      ROOT_KEY: \${ROOT_KEY}
      DEFAULT_ROOT_PSW: \${ROOT_PSW}
      DB_MAX_LINK: 5
      SYNC_INDEX: 1
      TOKEN_KEY: \${TOKEN_KEY}
      FILE_TOKEN_KEY: \${FILE_TOKEN_KEY}
      AES256_SECRET_KEY: \${AES_KEY}
      MULTIPLE_DATA_TO_BASE64: true
      PLUGIN_BASE_URL: http://fastgpt-plugin:3000
      PLUGIN_TOKEN: \${PLUGIN_TOKEN}
      CODE_SANDBOX_URL: http://fastgpt-code-sandbox:3000
      CODE_SANDBOX_TOKEN: \${CODE_SANDBOX_TOKEN}
      AIPROXY_API_ENDPOINT: http://fastgpt-aiproxy:3000
      AIPROXY_API_TOKEN: \${AIPROXY_TOKEN}
    volumes:
      - ./fastgpt/data:/app/data

  fastgpt-code-sandbox:
    image: ${ALI_REGISTRY}/fastgpt-code-sandbox:v4.14.15
    container_name: fastgpt-code-sandbox
    restart: always
    networks: [data]
    environment:
      <<: [*x-log-config]
      LOG_OTEL_SERVICE_NAME: fastgpt-code-sandbox
      SANDBOX_TOKEN: \${CODE_SANDBOX_TOKEN}
      SANDBOX_MAX_TIMEOUT: 60000
      SANDBOX_MAX_MEMORY_MB: 256
      SANDBOX_POOL_SIZE: 5
      CHECK_INTERNAL_IP: false
      SANDBOX_REQUEST_MAX_COUNT: 30
      SANDBOX_REQUEST_TIMEOUT: 60000
      SANDBOX_REQUEST_MAX_RESPONSE_MB: 10
      SANDBOX_REQUEST_MAX_BODY_MB: 5
    healthcheck:
      test: ['CMD','bun','-e',"fetch('http://localhost:3000/health').then((r)=>{if(!r.ok)throw new Error()})"]
      interval: 30s
      timeout: 20s
      retries: 3

  fastgpt-plugin:
    image: ${ALI_REGISTRY}/fastgpt-plugin:v0.6.1
    container_name: fastgpt-plugin
    restart: always
    networks: [data]
    depends_on:
      fastgpt-mongo: { condition: service_healthy }
      fastgpt-minio: { condition: service_healthy }
    environment:
      <<: [*x-share-db-config, *x-log-config]
      AUTH_TOKEN: \${PLUGIN_TOKEN}
      SERVICE_REQUEST_MAX_CONTENT_LENGTH: 10
      MAX_API_SIZE: 10
    healthcheck:
      test: ['CMD','curl','-f','http://localhost:3000/health']
      interval: 30s
      timeout: 20s
      retries: 3

  fastgpt-mcp-server:
    image: ${ALI_REGISTRY}/fastgpt-mcp_server:v4.14.15
    container_name: fastgpt-mcp-server
    restart: always
    networks: [data]
    environment:
      <<: [*x-log-config]
      FASTGPT_ENDPOINT: http://fastgpt-app:3000

  fastgpt-aiproxy:
    image: ${ALI_LABRING}/aiproxy:v0.5.6
    container_name: fastgpt-aiproxy
    restart: unless-stopped
    networks: [data]
    depends_on:
      fastgpt-aiproxy-pg: { condition: service_healthy }
    environment:
      ADMIN_KEY: \${AIPROXY_TOKEN}
      LOG_DETAIL_STORAGE_HOURS: 1
      SQL_DSN: postgres://postgres:aiproxy@fastgpt-aiproxy-pg:5432/aiproxy
      RETRY_TIMES: 3
      BILLING_ENABLED: false
      DISABLE_MODEL_CONFIG: true
    healthcheck:
      test: ['CMD','curl','-f','http://localhost:3000/api/status']
      interval: 5s
      timeout: 5s
      retries: 10

  fastgpt-aiproxy-pg:
    image: ${ALI_REGISTRY}/pgvector:0.8.0-pg15
    container_name: fastgpt-aiproxy-pg
    restart: unless-stopped
    networks: [data]
    environment:
      TZ: Asia/Shanghai
      POSTGRES_USER: postgres
      POSTGRES_DB: aiproxy
      POSTGRES_PASSWORD: aiproxy
    volumes:
      - ./aiproxy-pg/data:/var/lib/postgresql/data
    healthcheck:
      test: ['CMD','pg_isready','-U','postgres','-d','aiproxy']
      interval: 5s
      timeout: 5s
      retries: 10

  # 高级 agent sandbox(给 AI 写代码自动跑用 — 默认你用不上,但留着免影响)
  fastgpt-opensandbox-server:
    image: ${ALI_REGISTRY}/opensandbox-server:v0.1.9
    container_name: fastgpt-opensandbox-server
    restart: always
    networks: [data]
    extra_hosts:
      - 'host.docker.internal:host-gateway'
    volumes:
      - /var/run/docker.sock:/var/run/docker.sock
    environment:
      SANDBOX_CONFIG_PATH: /etc/opensandbox/config.toml
    configs:
      - source: opensandbox-config
        target: /etc/opensandbox/config.toml

  # 这 3 个 image-only,不跑容器(prepull profile)
  opensandbox-execd:
    image: ${ALI_REGISTRY}/opensandbox-execd:v1.0.7
    profiles: [prepull]
  opensandbox-egress:
    image: ${ALI_REGISTRY}/opensandbox-egress:v1.0.3
    profiles: [prepull]
  agent-sandbox:
    image: ${ALI_REGISTRY}/fastgpt-agent-sandbox:v0.1
    profiles: [prepull]

  fastgpt-agent-volume-manager:
    image: ${ALI_REGISTRY}/fastgpt-agent-volume-manager:v0.1
    container_name: fastgpt-agent-volume-manager
    restart: always
    networks: [data]

networks:
  data:
    driver: bridge

configs:
  opensandbox-config:
    content: |
      [server]
      host = "0.0.0.0"
      port = 8090
      log_level = "INFO"
      [runtime]
      type = "docker"
      execd_image = "${ALI_REGISTRY}/opensandbox-execd:v1.0.7"
      [egress]
      image = "${ALI_REGISTRY}/opensandbox-egress:v1.0.3"
COMPOSE

log "compose 写好,${INSTALL_DIR}/docker-compose.yml"

# ===================== Step 5: 拉镜像 + 起服务 =====================
hr; log "Step 5/8 — 拉镜像 + 起 14 容器"

docker compose --profile prepull pull -q || warn "部分镜像拉失败,可能不影响主功能"
docker compose pull
docker compose up -d

log "等服务起来(最长 90s)..."
for i in {1..30}; do
  if curl -fsS http://127.0.0.1:3300 -o /dev/null 2>&1; then
    log "✓ FastGPT @ 127.0.0.1:3300 已起"
    break
  fi
  sleep 3
  echo -n "."
done
echo

# ===================== Step 6: nginx + Let's Encrypt =====================
hr; log "Step 6/8 — nginx + HTTPS"

if ! command -v nginx &> /dev/null; then
  apt-get update -y
  apt-get install -y nginx certbot python3-certbot-nginx
fi

# nginx 站点
cat > /etc/nginx/sites-available/${DOMAIN} <<EONGINX
server {
    listen 80;
    server_name ${DOMAIN};

    client_max_body_size 50M;

    # SSE 流式 + 长连接
    proxy_http_version 1.1;
    proxy_set_header Connection "";
    proxy_buffering off;
    proxy_cache off;
    proxy_read_timeout 600s;
    proxy_send_timeout 600s;

    location / {
        proxy_pass http://127.0.0.1:3300;
        proxy_set_header Host \$host;
        proxy_set_header X-Real-IP \$remote_addr;
        proxy_set_header X-Forwarded-For \$proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto \$scheme;
    }
}
EONGINX

ln -sf /etc/nginx/sites-available/${DOMAIN} /etc/nginx/sites-enabled/${DOMAIN}
[[ -f /etc/nginx/sites-enabled/default ]] && rm /etc/nginx/sites-enabled/default

nginx -t && systemctl reload nginx

# 拿 cert(阻塞,首次 ~30s)
log "向 Let's Encrypt 申请证书 ${DOMAIN}..."
if certbot --nginx -d ${DOMAIN} --non-interactive --agree-tos -m ${LE_EMAIL} --redirect 2>&1 | tail -10; then
  log "✓ HTTPS 证书申请成功,自动 80→443 redirect 已配"
else
  warn "Let's Encrypt 失败 — 检查 DNS 真解到本机 + 80 端口对外开放"
  warn "  你可以稍后手动跑:certbot --nginx -d ${DOMAIN} -m ${LE_EMAIL} --agree-tos"
fi

# ===================== Step 7: 防火墙 =====================
hr; log "Step 7/8 — 防火墙"

if command -v ufw &> /dev/null; then
  ufw allow 22/tcp comment 'ssh'
  ufw allow 80/tcp comment 'http (cert renew)'
  ufw allow 443/tcp comment 'https'
  ufw --force enable
  log "ufw 启用,22/80/443 开"
else
  warn "无 ufw,跳过防火墙(自己用 iptables/security group 处理)"
fi

# ===================== Step 8: 收尾输出 =====================
hr; log "Step 8/8 — 完成,凭证摘要"

cat <<EOL

${G}╔══════════════════════════════════════════════════════════════╗${N}
${G}║              FastGPT 部署完成                                ║${N}
${G}╚══════════════════════════════════════════════════════════════╝${N}

${B}访问地址:${N}
  https://${DOMAIN}                  ← 主站

${B}默认账号(立刻登录改密码):${N}
  用户: root
  密码: ${ROOT_PSW}

${B}所有强密码(已写入 /opt/fastgpt/.env,chmod 600):${N}
  cat /opt/fastgpt/.env

${B}容器状态:${N}
  cd /opt/fastgpt && docker compose ps

${R}═══ 安全 ═══${N}
  1. ${R}立刻 SSH 改 root 密码${N}: passwd
  2. ${R}启用 SSH key auth + 关密码登录${N}:
       echo 'PasswordAuthentication no' >> /etc/ssh/sshd_config
       systemctl restart sshd
  3. .env 含全部 token,${R}严禁泄露${N}

${B}─── sidebar 接入 ───${N}
  本地吸附栏 ⚙ 设置 → AI Provider → 编辑 FastGPT-从玉旗舰店:
  Base URL: https://${DOMAIN}/api/v1
  API Key:  (在 https://${DOMAIN} 应用 → API 访问 重新生成)

EOL
