"""诊断 signup 失败 'You do not have permission to access this resource'."""
import io, sys, paramiko
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect("130.94.30.195", username="root", password="Vpn@070809", timeout=30)


def run(label, cmd, timeout=20):
    print(f"\n==== {label} ====")
    _, out, err = ssh.exec_command(cmd, timeout=timeout)
    print(out.read().decode(errors="replace").rstrip())
    e = err.read().decode(errors="replace")
    if e.strip(): print(f"[err] {e.rstrip()}")


run("openwebui 最近 signup 相关日志",
    "docker logs aizh-openwebui --tail 100 2>&1 | grep -iE 'signup|permission|auth' | tail -20")

run("PG user 表行数 + 最近的几个",
    "docker exec aizh-postgres psql -U openwebui -d openwebui -c "
    "'SELECT COUNT(*) FROM \"user\"' 2>&1; "
    "docker exec aizh-postgres psql -U openwebui -d openwebui -c "
    "'SELECT id, email, role FROM \"user\" LIMIT 10' 2>&1")

run("PG auth 表行数",
    "docker exec aizh-postgres psql -U openwebui -d openwebui -tc "
    "'SELECT COUNT(*) FROM auth' 2>&1")

run("openwebui 容器 ENABLE_SIGNUP / DEFAULT_USER_ROLE / WEBUI_AUTH",
    "docker exec aizh-openwebui env 2>/dev/null | grep -E 'SIGNUP|USER_ROLE|WEBUI_AUTH|ONBOARDING' | head -10")

run("gateway 最近 /user/signup 日志",
    "docker logs aizh-gateway --tail 50 2>&1 | tail -30")

run("查 OpenWebUI signup 端点直接调",
    "curl -s -w '\\nHTTP %{http_code}\\n' -X POST http://aizh-openwebui:8080/api/v1/auths/signup "
    "-H 'Content-Type: application/json' "
    "-d '{\"email\":\"diag@test.com\",\"password\":\"abc12345\",\"name\":\"diag\"}' 2>&1 | head -10 || "
    "docker exec aizh-gateway curl -s -w '\\nHTTP %{http_code}\\n' -X POST http://aizh-openwebui:8080/api/v1/auths/signup "
    "-H 'Content-Type: application/json' "
    "-d '{\"email\":\"diag@test.com\",\"password\":\"abc12345\",\"name\":\"diag\"}' 2>&1 | head -10")

ssh.close()
