"""查 OpenWebUI runtime config 看 ENABLE_SIGNUP / ENABLE_LOGIN_FORM 真实值."""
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


run("PG config 表 (OpenWebUI 持久化 config)",
    "docker exec aizh-postgres psql -U openwebui -d openwebui -c "
    "'SELECT id, version, data FROM config' 2>&1")

run("/api/config 公开 (看 features)",
    "curl -s https://chat.tejiaapi.com/api/config 2>&1 | python3 -c 'import sys,json; d=json.load(sys.stdin); print(json.dumps(d.get(\"features\", {}), indent=2, ensure_ascii=False)); print(\"---\"); print(\"onboarding:\", d.get(\"onboarding\")); print(\"name:\", d.get(\"name\"))' 2>&1")

run("PG migratehistory 看 alembic 跑过哪些迁移",
    "docker exec aizh-postgres psql -U openwebui -d openwebui -tc "
    "'SELECT count(*) FROM alembic_version' 2>&1")

ssh.close()
