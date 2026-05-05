"""定位 gateway 在公网的真实入口."""
import io, sys, paramiko
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect("130.94.30.195", username="root", password="Vpn@070809", timeout=30)


def run(label, cmd):
    print(f"\n==== {label} ====")
    _, out, err = ssh.exec_command(cmd, get_pty=True, timeout=30)
    print(out.read().decode(errors="replace").rstrip())


# 1. nginx 配置文件位置 + content
run("找 nginx 配置文件",
    "find /etc/nginx /opt -name '*.conf' 2>/dev/null | xargs grep -l 'aizh-gateway\\|location.*gateway\\|9000' 2>/dev/null | head -5")

run("反代到 gateway:9000 的 nginx 块",
    "grep -rn -B2 -A5 'aizh-gateway:9000\\|proxy_pass.*9000' /etc/nginx /opt 2>/dev/null | head -50")

run("api.tejiaapi.com 的 server 块",
    "find /etc/nginx -name '*.conf' 2>/dev/null | xargs grep -l api.tejiaapi.com 2>/dev/null | xargs cat 2>/dev/null | head -100")

# 2. 看 docker-compose 容器映射
run("aizh-gateway 端口映射",
    "docker port aizh-gateway 2>&1; docker inspect aizh-gateway --format '{{range $p,$c := .NetworkSettings.Ports}}{{$p}} {{$c}}{{println}}{{end}}' 2>&1")

# 3. 测哪些路径走 gateway
for path in ["/admin/api/me", "/auth/me", "/user/me", "/v1/models"]:
    run(f"测 https://api.tejiaapi.com{path} 看响应来自哪 (查 server header / 特征)",
        f"curl -s -i 'https://api.tejiaapi.com{path}' 2>&1 | head -8")

# 4. cloudflared tunnel? 看看 gateway 是否有自己的子域名
run("cloudflared 配置 (找 gateway hostname)",
    "find /root /etc -name 'config.yml' 2>/dev/null | xargs grep -l 'gateway\\|hostname' 2>/dev/null | head -3")
run("cloudflared running tunnels",
    "cat /root/.cloudflared/config.yml 2>&1 | head -30")

ssh.close()
