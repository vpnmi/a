"""找出 chat.tejiaapi.com 上 /_tj/auth-inject.js 的反代/路由规则到底在哪."""
import io, sys, paramiko
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect("130.94.30.195", username="root", password="Vpn@070809", timeout=30)


def run(label, cmd):
    print(f"\n==== {label} ====", flush=True)
    _, out, err = ssh.exec_command(cmd, get_pty=True, timeout=30)
    print(out.read().decode(errors="replace").rstrip()[:3000])


# 1. cloudflare worker / page rules?  看 chat.tejiaapi.com 的 server header
run("HEAD chat.tejiaapi.com 看 server",
    "curl -s -I 'https://chat.tejiaapi.com/' 2>&1 | head -10")
run("HEAD chat.tejiaapi.com/_tj/auth-inject.js 看 server",
    "curl -s -I 'https://chat.tejiaapi.com/_tj/auth-inject.js' 2>&1 | head -10")

# 2. nginx (host 上)
run("nginx config 是否有 _tj location",
    "find /etc/nginx -type f 2>/dev/null | xargs grep -l '_tj' 2>/dev/null | head -3")

# 3. 看 owbuild — 用户提到自定义的 OpenWebUI fork (openwebui-tj:v1)
run("OpenWebUI fork 源码里的 _tj",
    "find /opt -path '*openwebui*' -o -path '*owbuild*' 2>/dev/null | xargs grep -rln '_tj' 2>/dev/null | head -10")

run("/opt/owbuild/ 目录",
    "ls /opt/owbuild/ 2>&1 | head -10")

# 4. 通过容器 process 找 fork 路由的代码
run("OpenWebUI 容器 grep _tj 在 site-packages 全路径",
    "docker exec aizh-openwebui sh -c 'grep -rln _tj /app/backend/open_webui/ 2>/dev/null | head -10'")

ssh.close()
