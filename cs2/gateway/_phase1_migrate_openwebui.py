"""Phase 1: VPS OpenWebUI 升 0.9.2 + 切 MySQL openwebui 库.

步骤:
  1. 全量备份 (compose, sqlite, 当前 image id)
  2. 检查 openwebui 在 compose 里的位置 (取 awk 插入定位)
  3. docker pull 拉 0.9.2
  4. 在 compose openwebui 节加 DATABASE_URL env + extra_hosts
  5. docker compose up -d openwebui
  6. 等 30s + log + 验证 schema 建好 + http 探活
  7. 失败时打印回滚命令

不删 SQLite (用户选 b 不要老数据但保险), 不动其他 service.
"""
import io, sys, time, paramiko
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect("130.94.30.195", username="root", password="Vpn@070809", timeout=30)


def run(label, cmd, timeout=60, ignore_err=False):
    print(f"\n==== {label} ====", flush=True)
    print(f"$ {cmd[:300]}{'...' if len(cmd) > 300 else ''}", flush=True)
    _, out, err = ssh.exec_command(cmd, get_pty=True, timeout=timeout)
    o = out.read().decode(errors="replace")
    e = err.read().decode(errors="replace")
    if o.strip(): print(o.rstrip())
    if e.strip() and not ignore_err: print(f"[stderr] {e.rstrip()}")
    return o, e


COMPOSE = "/opt/ai-platform/aizhenghe/docker-compose.yml"
SQLITE = "/opt/ai-platform/aizhenghe/data/openwebui/webui.db"
TS = str(int(time.time()))

# ---- 1. 备份 ----
run("1.1 备份 compose", f"cp {COMPOSE} {COMPOSE}.bak.{TS} && ls {COMPOSE}.bak.* | tail -3")
run("1.2 备份 sqlite (即使不要老数据, 保险)", f"cp {SQLITE} {SQLITE}.bak.{TS} 2>&1 && ls -lh {SQLITE}.bak.* | tail -3")
run("1.3 记当前 openwebui image id", "docker inspect aizh-openwebui --format '{{.Image}}' > /tmp/ow_image_before.txt; cat /tmp/ow_image_before.txt")

# ---- 2. 看 compose 里 service 顺序 (用于 sed 定位) ----
run("2.1 看 compose 里所有 service (找 openwebui 的 networks 是第几次)",
    f"grep -nE '^  [a-z][a-zA-Z_-]+:|^    networks:' {COMPOSE}")

# ---- 3. docker pull 0.9.2 ----
run("3.1 pull 最新 main (0.9.2)",
    "docker pull ghcr.io/open-webui/open-webui:main 2>&1 | tail -10", timeout=180)
run("3.2 看本地镜像", "docker images ghcr.io/open-webui/open-webui --format '{{.Repository}}:{{.Tag}} {{.ID}} {{.CreatedAt}}'")

# ---- 4. 改 compose ----
# 4.1 加 DATABASE_URL: sed 在 BYPASS_MODEL_ACCESS_CONTROL 后插入
run("4.1 检查 DATABASE_URL 是否已加",
    f"grep -c 'DATABASE_URL' {COMPOSE} || true")
run("4.2 加 DATABASE_URL env",
    f"grep -q 'DATABASE_URL' {COMPOSE} && echo '<已存在 跳过>' || "
    f"sed -i '/- BYPASS_MODEL_ACCESS_CONTROL=true/a\\      - DATABASE_URL=mysql+pymysql://openwebui:openwebui@host.docker.internal:3306/openwebui' {COMPOSE}")
run("4.3 验证 DATABASE_URL 已加",
    f"grep -B1 -A1 DATABASE_URL {COMPOSE}")

# 4.4 加 extra_hosts: 用 awk 精准定位 openwebui 节的 networks
awk_cmd = (
    'awk \'BEGIN{in_ow=0; done=0} '
    '/^  openwebui:/ {in_ow=1} '
    '/^  [a-zA-Z][a-zA-Z_-]+:[ ]*$/ && !/^  openwebui:/ {in_ow=0} '
    'in_ow && /^    networks:/ && !done { print "    extra_hosts:"; print "      - \\"host.docker.internal:host-gateway\\""; done=1 } '
    '{print}\' '
    f'{COMPOSE} > {COMPOSE}.tmp && mv {COMPOSE}.tmp {COMPOSE}'
)
run("4.5 检查 extra_hosts 是否已加 (openwebui 节)",
    f"awk '/^  openwebui:/,/^  [a-zA-Z]/ {{print}}' {COMPOSE} | grep -c extra_hosts || true")
run("4.6 加 extra_hosts (openwebui 节, 走 awk 状态机)",
    f"awk '/^  openwebui:/,/^  [a-zA-Z]/' {COMPOSE} | grep -q extra_hosts && echo '<已存在 跳过>' || ({awk_cmd} && echo '<已添加>')")
run("4.7 验证 openwebui 节最终长啥样",
    f"awk '/^  openwebui:/,/^  [a-zA-Z][a-zA-Z_-]+:[ ]*$/' {COMPOSE} | head -50")

# ---- 5. docker compose up -d openwebui ----
run("5.1 重启 openwebui (compose recreate)",
    "cd /opt/ai-platform/aizhenghe && docker compose up -d openwebui 2>&1 | tail -15", timeout=120)

# ---- 6. 等启动 + 验证 ----
print("\n[+] 等 25s 让 openwebui 跑 alembic 建表...", flush=True)
time.sleep(25)

run("6.1 容器状态", "docker ps --filter name=aizh-openwebui --format '{{.Names}}\\t{{.Status}}'")
run("6.2 日志最后 30 行 (找错误)",
    "docker logs aizh-openwebui --tail 30 2>&1")
run("6.3 容器内 DATABASE_URL env 生效?",
    "docker exec aizh-openwebui env 2>/dev/null | grep DATABASE_URL || echo '<env 没生效>'")
run("6.4 MySQL openwebui 库当前表数",
    "MYSQL_PWD=openwebui mysql -uopenwebui openwebui -e 'SHOW TABLES' 2>&1 | wc -l")
run("6.5 列出 MySQL openwebui 库的表",
    "MYSQL_PWD=openwebui mysql -uopenwebui openwebui -e 'SHOW TABLES' 2>&1 | head -50")
run("6.6 HTTP 探活 (经 Apache)",
    "curl -s -o /dev/null -w 'http_code=%{http_code} time=%{time_total}s\\n' https://chat.tejiaapi.com/health || true")
run("6.7 内部探活",
    "curl -s -o /dev/null -w 'http_code=%{http_code}\\n' http://127.0.0.1:8080/health 2>&1 || docker exec aizh-openwebui curl -s -o /dev/null -w 'http_code=%{http_code}\\n' http://localhost:8080/health 2>&1")

# ---- 7. 回滚命令打印 ----
print("\n=" * 60, flush=True)
print("\n[+] 如果上面 6.x 任何一步报错, 立刻回滚:", flush=True)
print(f"  cp {COMPOSE}.bak.{TS} {COMPOSE}", flush=True)
print(f"  cd /opt/ai-platform/aizhenghe && docker compose up -d openwebui", flush=True)
print(f"  # SQLite 备份: {SQLITE}.bak.{TS} (没动原文件, 直接重启就回到老状态)", flush=True)
print("\n[+] 完成. 如果一切 OK:", flush=True)
print("  - VPS OpenWebUI 已切 MySQL openwebui 库", flush=True)
print("  - 用户用无痕窗口刷 chat.tejiaapi.com → 应该看到全新登录页 (老 5 个用户消失)", flush=True)
print("  - 注册一个测试用户 → 数据应该写入 MySQL openwebui 库", flush=True)

ssh.close()
