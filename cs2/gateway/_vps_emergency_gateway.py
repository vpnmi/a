"""急救 gateway: 用旧 p0fix3 镜像先把容器拉起来, 再修 p1 build."""
import io, sys, time, paramiko
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect("130.94.30.195", username="root", password="Vpn@070809", timeout=30)


def run(label, cmd, timeout=60):
    print(f"\n==== {label} ====")
    _, out, err = ssh.exec_command(cmd, get_pty=True, timeout=timeout)
    print(out.read().decode(errors="replace").rstrip())
    e = err.read().decode(errors="replace")
    if e.strip(): print(f"[err] {e.rstrip()}")


# 1. 看现状
run("现状: gateway 容器在不在",
    "docker ps -a --filter name=aizh-gateway --format '{{.Names}} {{.Status}}'")

# 2. 旧 gateway:p0fix3 镜像在不在
run("p0fix3 镜像",
    "docker images gateway:p0fix3 --format '{{.ID}} {{.Size}}'")

# 3. 用 p0fix3 立刻拉起 gateway
run("急救: 用 p0fix3 启 gateway",
    "docker rm -f aizh-gateway 2>/dev/null; "
    "docker run -d --name aizh-gateway --restart unless-stopped "
    "--network aizhenghe-net -p 127.0.0.1:9000:9000 "
    "--env-file /opt/ai-platform/aizhenghe/.env.gateway "
    "--add-host=host.docker.internal:host-gateway "
    "gateway:p0fix3 2>&1 | tail -3")

import time
time.sleep(5)

run("gateway 状态",
    "docker ps --filter name=aizh-gateway --format '{{.Status}} {{.Image}}'")
run("gateway /health",
    "curl -s http://127.0.0.1:9000/health")
run("HTTP 健康",
    "curl -s -o /dev/null -w 'http_code=%{http_code}\\n' https://chat.tejiaapi.com/")

ssh.close()
