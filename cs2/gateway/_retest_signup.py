"""等够久, 重测 signup."""
import io, sys, time, paramiko
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

print("[+] 等 30s 让 openwebui 完全 ready...")
time.sleep(30)

ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect("130.94.30.195", username="root", password="Vpn@070809", timeout=30)


def run(label, cmd, timeout=30):
    print(f"\n==== {label} ====")
    _, out, err = ssh.exec_command(cmd, timeout=timeout)
    print(out.read().decode(errors="replace").rstrip())
    e = err.read().decode(errors="replace")
    if e.strip(): print(f"[err] {e.rstrip()}")


run("openwebui 状态",
    "docker ps --filter name=aizh-openwebui --format '{{.Status}}'")

run("HTTP 健康",
    "curl -s -o /dev/null -w 'http_code=%{http_code}\\n' https://chat.tejiaapi.com/")

run("测 signup 看 role",
    "docker exec aizh-gateway curl -s "
    "-X POST http://aizh-openwebui:8080/api/v1/auths/signup "
    "-H 'Content-Type: application/json' "
    "-d '{\"email\":\"diag3@test.com\",\"password\":\"diag1234\",\"name\":\"diag3\"}' 2>&1 | head -c 600")

run("清测试用户",
    "docker exec aizh-postgres psql -U openwebui -d openwebui -c "
    "\"DELETE FROM auth WHERE email='diag3@test.com'; DELETE FROM \\\"user\\\" WHERE email='diag3@test.com'\" 2>&1")

ssh.close()
