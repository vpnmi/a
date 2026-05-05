"""Phase 1 重做: 上 PostgreSQL.

步骤:
  A. 备份 compose
  B. 在 compose 末尾 networks: 之前插入 postgres service
  C. openwebui 节加 DATABASE_URL env + depends_on postgres
  D. docker compose up -d postgres + 等 healthy
  E. docker compose up -d openwebui + 等 alembic
  F. 验证

不动 SQLite (备份还在), 失败可回滚.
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
TS = str(int(time.time()))

# ---- A. 备份 ----
run("A.1 备份 compose", f"cp {COMPOSE} {COMPOSE}.bak.pg.{TS} && ls {COMPOSE}.bak.pg.* | tail -3")

# ---- B. 在 compose 末尾 networks: 之前插入 postgres service ----
# 我们 compose 里 top-level "networks:" 在末尾, 在它前面插
postgres_block = """  postgres:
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
      test: [\\"CMD-SHELL\\", \\"pg_isready -U openwebui -d openwebui\\"]
      interval: 5s
      timeout: 3s
      retries: 10

"""

# 用 awk 把 postgres block 插到 top-level "networks:" (顶格) 行之前
awk_insert = (
    f"awk '/^networks:/ && !done {{ printf \"%s\", \"{postgres_block}\"; done=1 }} {{print}}' {COMPOSE} "
    f"> {COMPOSE}.tmp && mv {COMPOSE}.tmp {COMPOSE}"
)

run("B.1 检查 postgres service 是否已存在",
    f"grep -c '^  postgres:' {COMPOSE} || true")
run("B.2 插入 postgres service block",
    f"grep -q '^  postgres:' {COMPOSE} && echo '<已存在 跳过>' || ({awk_insert} && echo '<已加>')")
run("B.3 验证 postgres 节",
    f"grep -A 18 '^  postgres:' {COMPOSE}")

# ---- C. openwebui 节加 DATABASE_URL + depends_on postgres ----
run("C.1 加 DATABASE_URL env (postgresql://)",
    f"grep -q 'DATABASE_URL' {COMPOSE} && echo '<已存在 跳过>' || "
    f"sed -i '/- BYPASS_MODEL_ACCESS_CONTROL=true/a\\      - DATABASE_URL=postgresql://openwebui:openwebui@aizh-postgres:5432/openwebui' {COMPOSE}")

# depends_on 加 postgres: 用 awk 找到 openwebui 的 depends_on 块
awk_depends = (
    f"awk 'BEGIN{{in_ow=0;in_dep=0;done=0}} "
    f"/^  openwebui:/ {{in_ow=1}} "
    f"/^  [a-zA-Z][a-zA-Z_-]+:[ ]*$/ && !/^  openwebui:/ {{in_ow=0}} "
    f"in_ow && /^    depends_on:/ {{in_dep=1; print; next}} "
    f"in_dep && /^      - / {{print; next}} "
    f"in_dep && !/^      - / && !done {{print \"      - postgres\"; done=1; in_dep=0}} "
    f"{{print}}' {COMPOSE} > {COMPOSE}.tmp && mv {COMPOSE}.tmp {COMPOSE}"
)
run("C.2 加 depends_on postgres",
    f"awk '/^  openwebui:/,/^  [a-zA-Z][a-zA-Z_-]+:[ ]*$/' {COMPOSE} | grep -A3 'depends_on' | grep -q postgres && echo '<已存在>' || ({awk_depends} && echo '<已加>')")

run("C.3 验证 openwebui 改后 (前 25 行)",
    f"sed -n '/^  openwebui:/,/^  gemini-alias:/p' {COMPOSE} | head -25")

# ---- D. docker compose up -d postgres ----
run("D.1 启动 postgres",
    "cd /opt/ai-platform/aizhenghe && docker compose up -d postgres 2>&1 | tail -10", timeout=180)

print("\n[+] 等 15s 等 postgres 健康 + initdb...", flush=True)
time.sleep(15)

run("D.2 postgres 状态",
    "docker ps --filter name=aizh-postgres --format '{{.Names}}\\t{{.Status}}'")
run("D.3 postgres 日志 (找 ready)",
    "docker logs aizh-postgres --tail 20 2>&1 | tail -10")
run("D.4 测从外部能 connect",
    "docker exec aizh-postgres psql -U openwebui -d openwebui -c 'SELECT version();' 2>&1")

# ---- E. docker compose up -d openwebui ----
run("E.1 重启 openwebui (切 PG)",
    "cd /opt/ai-platform/aizhenghe && docker compose up -d openwebui 2>&1 | tail -10", timeout=180)

print("\n[+] 等 40s 等 OpenWebUI alembic 在 PG 建表...", flush=True)
time.sleep(40)

# ---- F. 验证 ----
run("F.1 openwebui 状态",
    "docker ps --filter name=aizh-openwebui --format '{{.Names}}\\t{{.Status}}'")
run("F.2 openwebui 日志最后 30 行",
    "docker logs aizh-openwebui --tail 30 2>&1")
run("F.3 PG openwebui 库表数",
    "docker exec aizh-postgres psql -U openwebui -d openwebui -c \"SELECT count(*) FROM information_schema.tables WHERE table_schema='public'\" 2>&1")
run("F.4 PG 表列表",
    "docker exec aizh-postgres psql -U openwebui -d openwebui -c '\\dt' 2>&1 | head -50")
run("F.5 HTTP 健康",
    "curl -s -o /dev/null -w 'http_code=%{http_code} time=%{time_total}s\\n' https://chat.tejiaapi.com/ 2>&1")
run("F.6 openwebui env 生效",
    "docker exec aizh-openwebui env 2>/dev/null | grep DATABASE_URL || echo '<env 没生效>'")

print("\n" + "=" * 60, flush=True)
print("\n[+] 完成. 如果 F.5 是 200 + F.3 表数 > 30 → 切换成功.", flush=True)
print("[+] 用无痕窗口刷 chat.tejiaapi.com → 应看到全新登录页 (老 5 用户消失, PG 是空的)", flush=True)
print("[+] 老 SQLite 备份在 /opt/ai-platform/aizhenghe/data/openwebui/webui.db.bak.1777142651", flush=True)
print("\n[+] 失败回滚:", flush=True)
print(f"  cp {COMPOSE}.bak.pg.{TS} {COMPOSE}", flush=True)
print(f"  cd /opt/ai-platform/aizhenghe && docker compose stop postgres && docker compose up -d openwebui", flush=True)

ssh.close()
