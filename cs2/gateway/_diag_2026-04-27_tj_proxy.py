"""定位 chat.tejiaapi.com 上 /_tj/* 是怎么转到 gateway 的."""
import io, sys, paramiko
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect("130.94.30.195", username="root", password="Vpn@070809", timeout=30)


def run(label, cmd):
    print(f"\n==== {label} ====")
    _, out, err = ssh.exec_command(cmd, get_pty=True, timeout=30)
    print(out.read().decode(errors="replace").rstrip())


# 1. chat.tejiaapi.com 怎么把 /_tj/* 转到 gateway
run("找含 _tj 的反代配置 (在所有 nginx / docker compose / openwebui middleware 里)",
    "grep -rn '_tj' /opt /etc/nginx 2>/dev/null | grep -v '\\.bak' | head -30")

# 2. OpenWebUI 容器是不是自己有个 middleware 暴露 /_tj/*
run("OpenWebUI 容器内找 _tj proxy 代码",
    "docker exec aizh-openwebui sh -c 'grep -rln _tj /app 2>/dev/null | head -5' 2>&1")

# 3. cloudflared / nginx-proxy-manager
run("cloudflared",
    "ls /etc/cloudflared/ /root/.cloudflared/ 2>&1 | head; find / -name 'config.yml' 2>/dev/null | xargs grep -l 'gateway\\|tunnel' 2>/dev/null | head -5")
run("nginx 服务",
    "systemctl is-active nginx 2>&1; nginx -T 2>/dev/null | head -50")

# 4. 直接测 chat.tejiaapi.com/_tj/* 是不是真的能到 gateway
run("测 https://chat.tejiaapi.com/_tj/auth-inject.js 看头",
    "curl -s -I 'https://chat.tejiaapi.com/_tj/auth-inject.js' 2>&1 | head -10")
run("测 https://chat.tejiaapi.com/_tj/health 是不是 gateway 的",
    "curl -s 'https://chat.tejiaapi.com/_tj/health' 2>&1 | head -3")
# 试 /_tj 加各种 gateway 路径
run("测 /_tj/user/activated-platforms",
    "curl -s 'https://chat.tejiaapi.com/_tj/user/activated-platforms?user_id=17b5ce81-235d-4285-84c8-1504aa3bf214' 2>&1 | head -5")

ssh.close()
