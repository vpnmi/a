"""SCP 修过的 proxy.py + rebuild gateway:p3 + restart."""
import io, sys, time, paramiko
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect("130.94.30.195", username="root", password="Vpn@070809", timeout=30)
sftp = ssh.open_sftp()
sftp.put("c:/Users/li/Desktop/curosr/cs2/gateway/app/routers/proxy.py",
         "/opt/gateway-tj/app/routers/proxy.py")
sftp.close()


def run(label, cmd, timeout=180):
    print(f"\n==== {label} ====")
    _, out, err = ssh.exec_command(cmd, get_pty=True, timeout=timeout)
    print(out.read().decode(errors="replace").rstrip())


run("build gateway:p3",
    "cd /opt/gateway-tj && docker build -t gateway:p3 . 2>&1 | tail -5")

run("重启 gateway 用 p3",
    "docker rm -f aizh-gateway 2>/dev/null; "
    "docker run -d --name aizh-gateway --restart unless-stopped "
    "--network aizhenghe-net -p 127.0.0.1:9000:9000 "
    "--env-file /opt/ai-platform/aizhenghe/.env.gateway "
    "--add-host=host.docker.internal:host-gateway "
    "gateway:p3 2>&1 | tail -3")

import time
time.sleep(5)

run("gateway 状态",
    "docker ps --filter name=aizh-gateway --format '{{.Image}} {{.Status}}'")

# 测端到端
ID = "d87cf49b-3b07-4ac4-84cd-3e75847a03fc"
run(f"测公网拉图 (期望 200 + 303580 bytes)",
    f"curl -s -o /dev/null -w 'http_code=%{{http_code}} size=%{{size_download}} ct=%{{content_type}}\\n' "
    f"https://chat.tejiaapi.com/v1/files/image?id={ID}")

ssh.close()
