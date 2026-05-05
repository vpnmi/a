"""SCP 拉 compose, 本地 Python 注入 postgres service block, SCP 推回, 再启动."""
import io, sys, time, paramiko
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect("130.94.30.195", username="root", password="Vpn@070809", timeout=30)
ssh.get_transport().set_keepalive(15)
sftp = ssh.open_sftp()

REMOTE_COMPOSE = "/opt/ai-platform/aizhenghe/docker-compose.yml"
LOCAL_BAK = "c:/Users/li/Desktop/curosr/cs2/gateway/_compose_remote.yml.bak"
LOCAL_FIXED = "c:/Users/li/Desktop/curosr/cs2/gateway/_compose_remote.yml.fixed"

POSTGRES_BLOCK = """  postgres:
    image: postgres:16-alpine
    container_name: aizh-postgres
    restart: unless-stopped
    environment:
      - POSTGRES_DB=openwebui
      - POSTGRES_USER=openwebui
      - POSTGRES_PASSWORD=openwebui
    volumes:
      - ./data/postgres:/var/lib/postgresql/data
    networks:
      - aizhenghe-net
    healthcheck:
      test: ["CMD-SHELL", "pg_isready -U openwebui -d openwebui"]
      interval: 5s
      timeout: 3s
      retries: 10

"""


def run(label, cmd, timeout=120):
    print(f"\n==== {label} ====", flush=True)
    print(f"$ {cmd[:280]}{'...' if len(cmd) > 280 else ''}", flush=True)
    _, out, err = ssh.exec_command(cmd, get_pty=True, timeout=timeout)
    o = out.read().decode(errors="replace")
    e = err.read().decode(errors="replace")
    if o.strip(): print(o.rstrip())
    if e.strip(): print(f"[stderr] {e.rstrip()}")
    return o, e


# ---- 1. SCP 拉 compose ----
print(f"\n[+] SCP 拉 compose 到 {LOCAL_BAK}", flush=True)
sftp.get(REMOTE_COMPOSE, LOCAL_BAK)
with open(LOCAL_BAK, "r", encoding="utf-8") as f:
    content = f.read()
print(f"    长度: {len(content)} bytes")

# ---- 2. 本地修改 ----
if "  postgres:" in content:
    print("[!] postgres service 已在 compose 里, 跳过插入")
else:
    # 在 top-level "networks:" 之前插入 postgres service
    target = "\nnetworks:\n"
    if target not in content:
        print("[!] 找不到 top-level 'networks:', 失败"); sys.exit(1)
    # 在 networks: 之前插入 (notice: networks: 必须是 top-level, 即顶格)
    new_content = content.replace(target, "\n" + POSTGRES_BLOCK + "networks:\n", 1)
    with open(LOCAL_FIXED, "w", encoding="utf-8") as f:
        f.write(new_content)
    print(f"[+] 已写到 {LOCAL_FIXED}, 长度: {len(new_content)} bytes (差: +{len(new_content)-len(content)})")

    # 上传
    print("[+] SCP 推回 compose")
    sftp.put(LOCAL_FIXED, REMOTE_COMPOSE)

# ---- 3. 验证 ----
run("3.1 验证 compose 里 postgres 节",
    f"grep -A 16 '^  postgres:' {REMOTE_COMPOSE}")
run("3.2 验证 compose 整体语法 (compose config dry-run)",
    "cd /opt/ai-platform/aizhenghe && docker compose config --quiet 2>&1 && echo '<语法 OK>'")

# ---- 4. 启 postgres ----
run("4.1 启动 postgres",
    "cd /opt/ai-platform/aizhenghe && docker compose up -d postgres 2>&1 | tail -10", timeout=180)

print("\n[+] 等 12s 等 postgres initdb...", flush=True)
time.sleep(12)

run("4.2 postgres 状态", "docker ps --filter name=aizh-postgres --format '{{.Names}}\\t{{.Status}}'")
run("4.3 postgres 日志", "docker logs aizh-postgres --tail 15 2>&1")
run("4.4 测连接", "docker exec aizh-postgres psql -U openwebui -d openwebui -c 'SELECT version();' 2>&1 | head -5")

# ---- 5. recreate openwebui 用 PG ----
run("5.1 recreate openwebui",
    "cd /opt/ai-platform/aizhenghe && docker compose up -d openwebui 2>&1 | tail -10", timeout=180)

print("\n[+] 等 40s 等 alembic 在 PG 建表...", flush=True)
time.sleep(40)

run("6.1 openwebui 状态", "docker ps --filter name=aizh-openwebui --format '{{.Names}}\\t{{.Status}}'")
run("6.2 openwebui 日志最后 25 行 (找 ERROR)",
    "docker logs aizh-openwebui --tail 25 2>&1")
run("6.3 PG 表数",
    "docker exec aizh-postgres psql -U openwebui -d openwebui -c \"SELECT count(*) FROM information_schema.tables WHERE table_schema='public'\" 2>&1")
run("6.4 PG 表列表",
    "docker exec aizh-postgres psql -U openwebui -d openwebui -c '\\dt' 2>&1 | head -50")
run("6.5 HTTP",
    "curl -s -o /dev/null -w 'http_code=%{http_code}\\n' https://chat.tejiaapi.com/ 2>&1")
run("6.6 env 生效", "docker exec aizh-openwebui env 2>/dev/null | grep DATABASE_URL")

print("\n" + "=" * 60, flush=True)
print("\n[+] 完成. 如果 6.5=200 + 6.3 数 > 30 → ✅ PG 切换成功", flush=True)
print("[+] 用无痕窗口刷 chat.tejiaapi.com → 全新登录页 (老 5 用户消失)", flush=True)

sftp.close()
ssh.close()
