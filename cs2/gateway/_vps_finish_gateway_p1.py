"""补 SCP scripts/ + 重 build gateway:p1 + 切到 p1."""
import io, os, sys, time, paramiko
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect("130.94.30.195", username="root", password="Vpn@070809", timeout=30)
sftp = ssh.open_sftp()


def run(label, cmd, timeout=300):
    print(f"\n==== {label} ====")
    _, out, err = ssh.exec_command(cmd, get_pty=True, timeout=timeout)
    print(out.read().decode(errors="replace").rstrip())
    e = err.read().decode(errors="replace")
    if e.strip(): print(f"[err] {e.rstrip()}")


# 1. 创建 scripts/ + SCP generate_codes.py
ssh.exec_command("mkdir -p /opt/gateway-tj/scripts", timeout=5)
sftp.put("c:/Users/li/Desktop/curosr/cs2/gateway/scripts/generate_codes.py",
         "/opt/gateway-tj/scripts/generate_codes.py")
print("[+] scripts/generate_codes.py SCP OK")
sftp.close()

run("查 scripts 在",
    "ls /opt/gateway-tj/scripts/")

# 2. VPS build gateway:p1 (cache 命中除最后 COPY scripts)
run("docker build gateway:p1",
    "cd /opt/gateway-tj && docker build -t gateway:p1 . 2>&1 | tail -10",
    timeout=300)
run("验证 p1 镜像",
    "docker images gateway:p1 --format '{{.ID}} {{.Size}}'")

# 3. 切 gateway 到 p1
run("docker rm + run gateway:p1",
    "docker rm -f aizh-gateway 2>/dev/null; "
    "docker run -d --name aizh-gateway --restart unless-stopped "
    "--network aizhenghe-net -p 127.0.0.1:9000:9000 "
    "--env-file /opt/ai-platform/aizhenghe/.env.gateway "
    "--add-host=host.docker.internal:host-gateway "
    "gateway:p1 2>&1 | tail -3")

import time
time.sleep(6)

# 4. 验证
run("4.1 gateway 状态",
    "docker ps --filter name=aizh-gateway --format '{{.Image}} {{.Status}}'")
run("4.2 gateway 日志 (找 quota_error_sse import)",
    "docker logs aizh-gateway --tail 15 2>&1")
run("4.3 验证 F3 改动: container 内 proxy.py 含 quota_error_sse",
    "docker exec aizh-gateway grep -c 'quota_error_sse' /app/app/routers/proxy.py")
run("4.4 /v1/models 仍 14",
    "curl -s http://127.0.0.1:9000/v1/models "
    "-H 'Authorization: Bearer oA78FKM-GviDeRnOoauaShRZNWnNkljpRUYK8KskPYA' "
    "-H 'X-OpenWebUI-User-Id: t' | python3 -c 'import sys,json; print(\"模型数:\", len(json.load(sys.stdin)[\"data\"]))'")
run("4.5 HTTP 健康",
    "curl -s -o /dev/null -w 'http_code=%{http_code}\\n' https://chat.tejiaapi.com/")
run("4.6 验证 OpenWebUI fork 改动",
    "docker exec aizh-openwebui grep -lr '用激活码注册' /app/build 2>&1 | head -3; "
    "docker exec aizh-openwebui grep -lr 'my.tejiaapi.com' /app/build 2>&1 | head -3")

print("\n" + "=" * 60, flush=True)
print("\n[+] 完成. 测试清单:", flush=True)
print("  1. 无痕窗口 https://chat.tejiaapi.com/auth → 'Sign in' 下方应有 [用激活码注册] 链接", flush=True)
print("  2. 走 /signup 用激活码注册 admin", flush=True)
print("  3. 登录后 → 左下角头像 → 应有 '💰 我的余额 / 充值'", flush=True)
print("  4. (admin 把自己 grok 余额改 0 → 发消息) 应看到 markdown 'Grok 余额不足... 立即前往充值'", flush=True)

ssh.close()
