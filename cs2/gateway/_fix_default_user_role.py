"""加 DEFAULT_USER_ROLE=user, 重启 openwebui."""
import io, sys, time, paramiko
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect("130.94.30.195", username="root", password="Vpn@070809", timeout=30)


def run(label, cmd, timeout=120):
    print(f"\n==== {label} ====")
    _, out, err = ssh.exec_command(cmd, get_pty=True, timeout=timeout)
    print(out.read().decode(errors="replace").rstrip())
    e = err.read().decode(errors="replace")
    if e.strip(): print(f"[err] {e.rstrip()}")


COMPOSE = "/opt/ai-platform/aizhenghe/docker-compose.yml"

# 加 DEFAULT_USER_ROLE=user env (在 ENABLE_SIGNUP 后插)
run("加 DEFAULT_USER_ROLE=user env",
    f"grep -q 'DEFAULT_USER_ROLE' {COMPOSE} && echo '<已存在>' || "
    f"sed -i '/- ENABLE_SIGNUP=true/a\\      - DEFAULT_USER_ROLE=user' {COMPOSE} && "
    f"grep DEFAULT_USER_ROLE {COMPOSE}")

# recreate openwebui (compose env 改要 recreate, 不是 restart)
run("recreate openwebui",
    "cd /opt/ai-platform/aizhenghe && docker compose up -d openwebui 2>&1 | tail -8")

import time
time.sleep(20)

run("openwebui 状态",
    "docker ps --filter name=aizh-openwebui --format '{{.Status}}'")

run("env 生效",
    "docker exec aizh-openwebui env 2>/dev/null | grep -E 'DEFAULT_USER_ROLE|ENABLE_SIGNUP'")

# 同样 update PG config (有些 OpenWebUI 把 default_user_role 也存 PG)
run("PG config: 看 default_user_role 是否在",
    "docker exec aizh-postgres psql -U openwebui -d openwebui -tc 'SELECT data FROM config' 2>&1")

# 测一次内网 signup 看新用户 role
run("测 signup 看新用户 role (应该 user 不是 pending)",
    "docker exec aizh-gateway curl -s "
    "-X POST http://aizh-openwebui:8080/api/v1/auths/signup "
    "-H 'Content-Type: application/json' "
    "-d '{\"email\":\"diag2@test.com\",\"password\":\"diag1234\",\"name\":\"diag2\"}' 2>&1 | "
    "python3 -c 'import sys,json; d=json.load(sys.stdin); print(\"role:\", d.get(\"role\"))'")

# 清测试用户
run("清测试用户 diag2",
    "docker exec aizh-postgres psql -U openwebui -d openwebui -c "
    "\"DELETE FROM auth WHERE email='diag2@test.com'; DELETE FROM \\\"user\\\" WHERE email='diag2@test.com'\" 2>&1")

# HTTP 健康
run("HTTP",
    "curl -s -o /dev/null -w 'http_code=%{http_code}\\n' https://chat.tejiaapi.com/")

ssh.close()
