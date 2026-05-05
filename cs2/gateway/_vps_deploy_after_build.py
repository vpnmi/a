"""build 完后: 切 compose openwebui image + SCP gateway 源码 + VPS build gateway + 重启 + 验证."""
import io, os, sys, time, paramiko
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect("130.94.30.195", username="root", password="Vpn@070809", timeout=30)
ssh.get_transport().set_keepalive(15)
sftp = ssh.open_sftp()

LOCAL_GATEWAY = "c:/Users/li/Desktop/curosr/cs2/gateway"
COMPOSE = "/opt/ai-platform/aizhenghe/docker-compose.yml"
TS = str(int(time.time()))


def run(label, cmd, timeout=600):
    print(f"\n==== {label} ====", flush=True)
    print(f"$ {cmd[:280]}{'...' if len(cmd) > 280 else ''}", flush=True)
    _, out, err = ssh.exec_command(cmd, get_pty=True, timeout=timeout)
    o = out.read().decode(errors="replace")
    e = err.read().decode(errors="replace")
    if o.strip(): print(o.rstrip())
    if e.strip(): print(f"[stderr] {e.rstrip()}")
    return o, e


# ---- 1. 确认 openwebui-tj:v1 镜像存在 ----
out, _ = run("1. 确认 openwebui-tj:v1 build 出来了",
    "docker images openwebui-tj:v1 --format '{{.ID}} {{.Size}}'")
if not out.strip():
    print("[!] openwebui-tj:v1 不存在! build 失败或还没完. 退出.")
    ssh.close(); sys.exit(1)

# ---- 2. SCP gateway 源码到 VPS ----
import subprocess
print("\n[+] 打包本地 gateway 源码 (排除 _*.py / *.tar.gz / __pycache__)", flush=True)
# 简单做法: 用 paramiko 把单文件传过去, 但目录递归麻烦. 用 tar + scp.
# 这里直接 sftp put 关键文件就够 (gateway 也不大)

# 创建远端目录
ssh.exec_command("mkdir -p /opt/gateway-tj/app/{routers,services,tasks,static}", timeout=10)

# 列出 gateway 关键文件
files_to_send = [
    "Dockerfile",
    "requirements.txt",
    "app/main.py",
    "app/config.py",
    "app/db.py",
    "app/models.py",
    "app/deps.py",
    "app/__init__.py",
    "app/routers/__init__.py",
    "app/routers/proxy.py",
    "app/routers/user.py",
    "app/routers/user_self.py",
    "app/routers/admin.py",
    "app/routers/auth.py",
    "app/services/__init__.py",
    "app/services/quota.py",
    "app/services/redeem.py",
    "app/services/newapi.py",
    "app/tasks/__init__.py",
    "app/tasks/daily_charge.py",
]

# SCP 它们
for rel in files_to_send:
    local_path = f"{LOCAL_GATEWAY}/{rel}"
    remote_path = f"/opt/gateway-tj/{rel}"
    if not os.path.exists(local_path):
        # 没这个文件就跳过 (比如 __init__.py 不一定存在)
        # 创建空 __init__.py
        if rel.endswith("__init__.py"):
            ssh.exec_command(f"touch {remote_path}", timeout=5)
            continue
        print(f"  ! 本地缺 {rel}, 跳过")
        continue
    sftp.put(local_path, remote_path)
print(f"[+] gateway 源码 {len(files_to_send)} 个文件 SCP 完成")

# 静态文件目录
import glob
static_files = glob.glob(f"{LOCAL_GATEWAY}/app/static/*.html") + glob.glob(f"{LOCAL_GATEWAY}/app/static/*.js")
for f in static_files:
    name = os.path.basename(f)
    sftp.put(f, f"/opt/gateway-tj/app/static/{name}")
print(f"[+] static {len(static_files)} 个文件 SCP 完成")

sftp.close()

run("查传过去的 gateway 源码",
    "find /opt/gateway-tj -type f | head -25")

# ---- 3. VPS build gateway:p1 ----
run("3. VPS docker build gateway:p1",
    "cd /opt/gateway-tj && docker build -t gateway:p1 . 2>&1 | tail -10",
    timeout=600)
run("3.1 验证 gateway:p1 存在",
    "docker images gateway:p1 --format '{{.ID}} {{.Size}}'")

# ---- 4. 切 compose openwebui image ----
run("4.1 备份 compose", f"cp {COMPOSE} {COMPOSE}.bak.fork.{TS}")
run("4.2 改 openwebui image",
    f"sed -i 's|image: ghcr.io/open-webui/open-webui:main|image: openwebui-tj:v1|' {COMPOSE} && "
    f"grep 'image: openwebui' {COMPOSE}")

# ---- 5. 重启 gateway 用 p1 ----
run("5. 重启 gateway 用 p1",
    "docker rm -f aizh-gateway 2>/dev/null; "
    "docker run -d --name aizh-gateway --restart unless-stopped "
    "--network aizhenghe-net -p 127.0.0.1:9000:9000 "
    "--env-file /opt/ai-platform/aizhenghe/.env.gateway "
    "--add-host=host.docker.internal:host-gateway "
    "gateway:p1 2>&1 | tail -3")

# ---- 6. recreate openwebui ----
run("6. recreate openwebui (用 openwebui-tj:v1)",
    "cd /opt/ai-platform/aizhenghe && docker compose up -d openwebui 2>&1 | tail -8",
    timeout=180)

print("\n[+] 等 30s 启动...", flush=True)
time.sleep(30)

# ---- 7. 验证 ----
run("7.1 容器状态",
    "docker ps --filter name=aizh- --format 'table {{.Names}}\\t{{.Image}}\\t{{.Status}}'")
run("7.2 openwebui 日志",
    "docker logs aizh-openwebui --tail 20 2>&1")
run("7.3 gateway 日志",
    "docker logs aizh-gateway --tail 10 2>&1")
run("7.4 HTTP",
    "curl -s -o /dev/null -w 'http_code=%{http_code} time=%{time_total}s\\n' https://chat.tejiaapi.com/")
run("7.5 验证 fork 改动 - auth 页 build 输出含'用激活码注册'",
    "docker exec aizh-openwebui grep -r '用激活码注册' /app/build 2>&1 | head -3 || echo '<没找到>'")
run("7.6 验证 fork 改动 - UserMenu build 输出含 my.tejiaapi.com",
    "docker exec aizh-openwebui grep -r 'my.tejiaapi.com' /app/build 2>&1 | head -3 || echo '<没找到>'")

print("\n" + "=" * 60, flush=True)
print("\n[+] ✅ 部署完成. 用户验证:", flush=True)
print("  1. 无痕窗口 https://chat.tejiaapi.com/auth → 'Sign in' 下方有 '还没账号? [用激活码注册]'", flush=True)
print("  2. 走 https://chat.tejiaapi.com/signup 用激活码注册第一个 admin", flush=True)
print("  3. 登录后 → 左下角头像 → '💰 我的余额 / 充值' 链接", flush=True)
print("  4. 余额不足时聊天看到 markdown 错误带 [立即前往充值] 链接", flush=True)
print(f"\n[+] 失败回滚: cp {COMPOSE}.bak.fork.{TS} {COMPOSE} && cd /opt/ai-platform/aizhenghe && docker compose up -d openwebui", flush=True)

ssh.close()
