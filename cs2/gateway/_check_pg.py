"""检查 PG + OpenWebUI 当前 DB 状态: 表数, 用户数, chat 数."""
import io, sys, paramiko
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect("130.94.30.195", username="root", password="Vpn@070809", timeout=30)
ssh.get_transport().set_keepalive(15)


def run(label, cmd, timeout=30):
    print(f"\n==== {label} ====", flush=True)
    _, out, err = ssh.exec_command(cmd, get_pty=True, timeout=timeout)
    print(out.read().decode(errors="replace").rstrip())
    e = err.read().decode(errors="replace")
    if e.strip(): print(f"[err] {e.rstrip()}")


run("aizh-postgres 容器状态",
    "docker ps --filter name=aizh-postgres --format '{{.Names}}  {{.Status}}  {{.Image}}'")

run("aizh-openwebui 容器 + DATABASE_URL env",
    "docker ps --filter name=aizh-openwebui --format '{{.Names}}  {{.Status}}'; "
    "docker exec aizh-openwebui env 2>/dev/null | grep DATABASE_URL || echo '<env no>'")

run("PG openwebui 库总表数",
    "docker exec aizh-postgres psql -U openwebui -d openwebui -tc \"SELECT count(*) FROM information_schema.tables WHERE table_schema='public'\" 2>&1")

run("PG user 表行数 + 最近注册的几个",
    "docker exec aizh-postgres psql -U openwebui -d openwebui -c "
    "'SELECT id, email, name, role, to_timestamp(created_at) AS created FROM \"user\" ORDER BY created_at DESC LIMIT 10' 2>&1")

run("PG chat 表行数",
    "docker exec aizh-postgres psql -U openwebui -d openwebui -tc 'SELECT count(*) FROM chat' 2>&1")

run("PG auth 表行数",
    "docker exec aizh-postgres psql -U openwebui -d openwebui -tc 'SELECT count(*) FROM auth' 2>&1")

run("HTTP 健康", "curl -s -o /dev/null -w 'http_code=%{http_code} time=%{time_total}s\\n' https://chat.tejiaapi.com/")

run("/v1/models 仍 14",
    "curl -s http://127.0.0.1:9000/v1/models "
    "-H 'Authorization: Bearer oA78FKM-GviDeRnOoauaShRZNWnNkljpRUYK8KskPYA' "
    "-H 'X-OpenWebUI-User-Id: t' | python3 -c 'import sys,json; print(\"模型数:\", len(json.load(sys.stdin)[\"data\"]))'")

ssh.close()
