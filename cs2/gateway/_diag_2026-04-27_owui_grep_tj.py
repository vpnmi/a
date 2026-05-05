"""精准 grep _tj 在 OpenWebUI fork 源码里 (排除 cache 干扰)."""
import io, sys, paramiko
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect("130.94.30.195", username="root", password="Vpn@070809", timeout=30)


def run(label, cmd):
    print(f"\n==== {label} ====", flush=True)
    _, out, err = ssh.exec_command(cmd, get_pty=True, timeout=30)
    print(out.read().decode(errors="replace").rstrip()[:3000])


run("OpenWebUI fork (/opt/owbuild) grep _tj 排除 cache",
    "grep -rn '_tj' /opt/owbuild --include='*.py' --include='*.svelte' --include='*.html' --include='*.js' --include='*.ts' 2>/dev/null | head -30")

run("OpenWebUI fork 找 auth-inject 引用",
    "grep -rn 'auth-inject' /opt/owbuild --include='*.py' --include='*.svelte' --include='*.html' --include='*.js' --include='*.ts' 2>/dev/null | head -10")

# 也许在 backend/open_webui/main.py 加了 mount?
run("/opt/owbuild/backend/ 里找 add_route / mount / static",
    "grep -rn 'auth-inject\\|_tj\\|add_route\\|StaticFiles.*tj' /opt/owbuild/backend/ 2>/dev/null | head -20")

# cloudflare worker?
run("cloudflare worker 配置在 host 上吗",
    "find /root /opt -name '*.toml' -o -name 'wrangler*' 2>/dev/null | head -5")

# 看 OpenWebUI 容器里是否真的有 _tj 路由
run("OpenWebUI 容器内 main.py grep _tj/auth/inject",
    "docker exec aizh-openwebui sh -c 'grep -rn \"_tj\\|auth-inject\" /app/backend/open_webui --include=*.py 2>/dev/null | head -20'")

# cloudflare 的 worker 注册了 fetch handler?
run("是否 chat.tejiaapi.com / 通过 cloudflare worker 暴露",
    "curl -s -I 'https://chat.tejiaapi.com/_tj/auth-inject.js' 2>&1 | grep -E 'cf-|cloudflare|server'")

ssh.close()
