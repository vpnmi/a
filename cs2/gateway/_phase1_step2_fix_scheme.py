"""紧急修: peewee 不认 mysql+pymysql, 改成 mysql, recreate.

如果还失败 (driver 缺), 立刻回滚 compose.
"""
import io, sys, time, paramiko
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect("130.94.30.195", username="root", password="Vpn@070809", timeout=30)
ssh.get_transport().set_keepalive(15)


def run(label, cmd, timeout=120):
    print(f"\n==== {label} ====", flush=True)
    print(f"$ {cmd[:280]}{'...' if len(cmd) > 280 else ''}", flush=True)
    _, out, err = ssh.exec_command(cmd, get_pty=True, timeout=timeout)
    o = out.read().decode(errors="replace")
    e = err.read().decode(errors="replace")
    if o.strip(): print(o.rstrip())
    if e.strip(): print(f"[stderr] {e.rstrip()}")
    return o, e


COMPOSE = "/opt/ai-platform/aizhenghe/docker-compose.yml"

# 改 scheme: mysql+pymysql -> mysql
run("改 DATABASE_URL scheme",
    f"sed -i 's|mysql+pymysql://|mysql://|g' {COMPOSE} && grep DATABASE_URL {COMPOSE}")

run("recreate openwebui",
    "cd /opt/ai-platform/aizhenghe && docker compose up -d openwebui 2>&1 | tail -10", timeout=120)

print("\n[+] 等 25s 启动...", flush=True)
time.sleep(25)

run("容器状态", "docker ps --filter name=aizh-openwebui --format '{{.Status}}'")
run("日志最后 40 行", "docker logs aizh-openwebui --tail 40 2>&1")
run("env 生效", "docker exec aizh-openwebui env 2>/dev/null | grep -E 'DATABASE_URL' || echo '<容器死了 exec 不到>'")
run("MySQL 表数 (期望 41 左右)",
    "MYSQL_PWD=openwebui mysql -uopenwebui openwebui -e \"SELECT COUNT(*) FROM information_schema.tables WHERE table_schema='openwebui'\" 2>&1")
run("HTTP 健康",
    "curl -s -o /dev/null -w 'http_code=%{http_code}\\n' https://chat.tejiaapi.com/ 2>&1")

print("\n" + "=" * 60, flush=True)
print("\n[+] 如果还是 503 / 容器还在 Restart → 立刻回滚 compose:", flush=True)
print(f"  cp {COMPOSE}.bak.1777142651 {COMPOSE}", flush=True)
print("  cd /opt/ai-platform/aizhenghe && docker compose up -d openwebui", flush=True)
print("  # 老镜像 SHA 1e834205 还在本机, 但 :main 已被 0.9.2 抢, 回滚也是 0.9.2 + SQLite", flush=True)

ssh.close()
