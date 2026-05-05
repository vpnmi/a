"""排查 grok 报 'Request URL missing protocol' — 看实际 URL."""
import io, sys, paramiko
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect("130.94.30.195", username="root", password="Vpn@070809", timeout=30)


def run(label, cmd):
    print(f"\n==== {label} ====")
    _, out, err = ssh.exec_command(cmd, get_pty=True, timeout=30)
    print(out.read().decode(errors="replace").rstrip())


run("gateway 最近日志 (找 protocol error)",
    "docker logs aizh-gateway --since 5m 2>&1 | tail -50")

run("当前 platforms 表 (看 grok upstream_url 是否有问题)",
    "MYSQL_PWD=cahttejiaapi mysql -uchat chat -e "
    "\"SELECT code, upstream_url, (upstream_key IS NOT NULL) AS k FROM platforms\" 2>&1")

run("gateway env: NEWAPI_BASE_URL",
    "docker exec aizh-gateway env 2>/dev/null | grep -iE 'newapi|gateway' || echo 'no env'")

ssh.close()
