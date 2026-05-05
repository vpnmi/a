"""Sync 4-field proxy UI to VPS (template only — Jinja 每请求重读, 不需 rebuild image, restart 即可)."""
import paramiko
ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect("130.94.30.195", username="root", password="Vpn@070809", timeout=30)
sftp = ssh.open_sftp()
sftp.put(r"c:\Users\li\Desktop\curosr\cs2\token_manager\templates\tokens.html",
         "/opt/token-manager/templates/tokens.html")
sftp.close()
print("[OK] tokens.html uploaded")

# 同时还要 cp 到运行中的容器 (因为 rebuild 后镜像里有一份, 容器内是 image 拷贝, /app/templates 不挂载)
_, stdout, stderr = ssh.exec_command(
    "docker cp /opt/token-manager/templates/tokens.html aizh-token-manager:/app/templates/tokens.html && echo OK", timeout=30)
print(stdout.read().decode().rstrip())

# rebuild image so 下次 docker run 也带新模板
_, stdout, _ = ssh.exec_command("cd /opt/token-manager && docker build -t aizh-token-manager:v2 . 2>&1 | tail -5", timeout=600)
print(stdout.read().decode().rstrip())

ssh.close()
print("=== done. 用户硬刷 webapi.tejiaapi.com/tokens 看新 4 字段 UI ===")
