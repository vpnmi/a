"""验证 VPS 升级生效 + 服务全活. 升级后 VPS 可能重启, 自动重试."""
import io, sys, time, paramiko
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())

for attempt in range(30):
    try:
        print(f"[+] 尝试 SSH (第 {attempt+1} 次)...", flush=True)
        ssh.connect("130.94.30.195", username="root", password="Vpn@070809", timeout=10)
        print(f"[+] SSH 连上!", flush=True)
        break
    except Exception as e:
        print(f"    {type(e).__name__}: {str(e)[:80]}", flush=True)
        if attempt == 29:
            print("[!] 30 次重试失败, 退出"); sys.exit(1)
        time.sleep(10)


def run(label, cmd):
    print(f"\n==== {label} ====")
    _, out, err = ssh.exec_command(cmd, timeout=15)
    print(out.read().decode(errors="replace").rstrip())
    e = err.read().decode(errors="replace")
    if e.strip(): print(f"[err] {e.rstrip()}")


run("CPU + 内存", "nproc; echo; free -h")
run("磁盘", "df -h / | tail -1")
run("所有容器状态",
    "docker ps -a --format 'table {{.Names}}\\t{{.Status}}'")
run("HTTP 健康",
    "curl -s -o /dev/null -w 'http_code=%{http_code} time=%{time_total}s\\n' https://chat.tejiaapi.com/")
run("Gateway / PG / MySQL 都活",
    "curl -s http://127.0.0.1:9000/health; echo; "
    "docker exec aizh-postgres psql -U openwebui -d openwebui -tc 'SELECT 1' 2>&1; "
    "MYSQL_PWD=cahttejiaapi mysql -uchat chat -e 'SELECT 1' 2>&1 | tail -3")

ssh.close()
