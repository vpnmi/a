"""SQL update PG config 让 enable_signup=true. 重启 openwebui."""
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


# 1. 先确认 Apache 屏蔽 /api/v1/auths/signup 仍生效
run("Apache vhost: 屏蔽 /api/v1/auths/signup 规则",
    "grep -B1 -A4 'api/v1/auths/signup' /www/server/panel/vhost/apache/chat.tejiaapi.com.conf 2>&1 | head -10")

# 2. PG update config: enable_signup=true (用 jsonb_set)
run("update PG config.data → enable_signup=true",
    "docker exec aizh-postgres psql -U openwebui -d openwebui -c "
    "\"UPDATE config SET data = jsonb_set(data::jsonb, '{ui,enable_signup}', 'true'::jsonb) WHERE id=1\" 2>&1")

run("验证 PG config 更新后",
    "docker exec aizh-postgres psql -U openwebui -d openwebui -c 'SELECT data FROM config' 2>&1")

# 3. 重启 openwebui 让它重读 config (有些 OpenWebUI config 会 cache)
run("重启 openwebui (reload config)",
    "docker restart aizh-openwebui 2>&1 | tail -3", timeout=60)

import time
time.sleep(20)

# 4. 验证 enable_signup 现在 true
run("openwebui /api/config",
    "curl -s https://chat.tejiaapi.com/api/config 2>&1 | python3 -c 'import sys,json; d=json.load(sys.stdin); print(\"enable_signup:\", d.get(\"features\",{}).get(\"enable_signup\"))'")

# 5. 测从 docker 网络内调 signup (绕开 Apache, 模拟 gateway 调用)
run("测内网 signup (gateway 容器调 openwebui)",
    "docker exec aizh-gateway curl -s -w '\\nHTTP %{http_code}\\n' "
    "-X POST http://aizh-openwebui:8080/api/v1/auths/signup "
    "-H 'Content-Type: application/json' "
    "-d '{\"email\":\"diag@test.com\",\"password\":\"diag1234\",\"name\":\"diag\"}' 2>&1 | tail -8")

# 6. 验证刚才的 diag 用户进 PG (然后清掉)
run("PG user 表",
    "docker exec aizh-postgres psql -U openwebui -d openwebui -c "
    "'SELECT id, email, role FROM \"user\" ORDER BY created_at DESC LIMIT 5' 2>&1")

# 清掉测试用户 diag
run("清测试用户 diag@test.com",
    "docker exec aizh-postgres psql -U openwebui -d openwebui -c "
    "\"DELETE FROM auth WHERE email='diag@test.com'; DELETE FROM \\\"user\\\" WHERE email='diag@test.com'\" 2>&1")

# 7. 测外网直接调 OpenWebUI signup → 应被 Apache 拦
run("测外网调 OpenWebUI signup (期望 403, Apache 拦)",
    "curl -s -w '\\nHTTP %{http_code}\\n' "
    "-X POST https://chat.tejiaapi.com/api/v1/auths/signup "
    "-H 'Content-Type: application/json' "
    "-d '{\"email\":\"x@x.com\",\"password\":\"abc12345\",\"name\":\"x\"}' 2>&1 | tail -5")

ssh.close()
