"""定位 gateway admin 公网访问入口."""
import io, sys, paramiko
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect("130.94.30.195", username="root", password="Vpn@070809", timeout=30)


def run(label, cmd):
    print(f"\n==== {label} ====", flush=True)
    _, out, err = ssh.exec_command(cmd, get_pty=True, timeout=30)
    print(out.read().decode(errors="replace").rstrip()[:2000])


# 1. gateway admin 路由
run("gateway 容器内 admin 路由 (FastAPI)",
    "docker exec aizh-gateway grep -E 'router.get.*admin|@app.get.*admin' /app/app/main.py /app/app/routers/admin.py 2>/dev/null | head -10")

# 2. admin.html 是怎么返的
run("gateway 容器内 main.py 找 admin.html / StaticFiles mount",
    "docker exec aizh-gateway grep -nE 'admin.html|StaticFiles|static_files' /app/app/main.py 2>/dev/null | head -10")

# 3. 测内网 gateway admin 入口
run("内网 GET /static/admin.html",
    "curl -s -I http://127.0.0.1:9000/static/admin.html 2>&1 | head -5")
run("内网 GET /admin (有些项目挂 /admin)",
    "curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:9000/admin 2>&1")
run("内网 GET /admin/login",
    "curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:9000/admin/login 2>&1")
run("内网 GET /static/login.html",
    "curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:9000/static/login.html 2>&1")

# 4. 公网测 — 看哪条路径暴露了 gateway
for url in ['https://chat.tejiaapi.com/static/admin.html',
            'https://chat.tejiaapi.com/admin/login',
            'https://chat.tejiaapi.com/_tj/admin.html',
            'https://chat.tejiaapi.com/_tj/static/admin.html',
            'https://api.tejiaapi.com/_tj/admin']:
    run(f"公网 {url}",
        f"curl -s -o /dev/null -w 'HTTP %{{http_code}} / type=%{{content_type}}' '{url}' 2>&1")

# 5. 看 admin.html 第一行 (定位是 gateway 的还是别的)
run("gateway admin.html 第一行",
    "head -3 /opt/gateway-tj/app/static/admin.html 2>&1")

ssh.close()
