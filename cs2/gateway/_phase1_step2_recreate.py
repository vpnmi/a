"""Phase 1 Step 2: recreate aizh-openwebui 用 0.9.2 + MySQL backend.

预期: 服务中断 ~1 分钟. 第一次启动 alembic 在 MySQL openwebui 库建 ~41 张表.
"""
import io, sys, time, paramiko
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect("130.94.30.195", username="root", password="Vpn@070809", timeout=30)
ssh.get_transport().set_keepalive(15)


def run(label, cmd, timeout=120):
    print(f"\n==== {label} ====", flush=True)
    print(f"$ {cmd[:300]}{'...' if len(cmd) > 300 else ''}", flush=True)
    _, out, err = ssh.exec_command(cmd, get_pty=True, timeout=timeout)
    o = out.read().decode(errors="replace")
    e = err.read().decode(errors="replace")
    if o.strip(): print(o.rstrip())
    if e.strip(): print(f"[stderr] {e.rstrip()}")
    return o, e


# ---- 1. recreate ----
run("recreate openwebui (用新 :main = 0.9.2 + 新 env)",
    "cd /opt/ai-platform/aizhenghe && docker compose up -d openwebui 2>&1 | tail -15", timeout=180)

# ---- 2. 等启动 ----
print("\n[+] 等 35s 让 OpenWebUI 启动 + alembic 建表...", flush=True)
time.sleep(35)

# ---- 3. 容器状态 ----
run("容器状态",
    "docker ps --filter name=aizh-openwebui --format '{{.Names}}\\t{{.Image}}\\t{{.Status}}'")

# ---- 4. 看日志 (alembic 跑情况) ----
run("OpenWebUI 启动日志 (找 alembic / startup complete / error)",
    "docker logs aizh-openwebui --tail 60 2>&1")

# ---- 5. env 生效检查 ----
run("容器内 DATABASE_URL env",
    "docker exec aizh-openwebui env 2>/dev/null | grep -E 'DATABASE_URL|BYPASS' || echo '<env 没生效>'")

# ---- 6. MySQL 表数 ----
run("MySQL openwebui 库表数 (期望 ~41)",
    "MYSQL_PWD=openwebui mysql -uopenwebui openwebui -e 'SHOW TABLES' 2>&1 | tail -50")
run("openwebui 库总表数",
    "MYSQL_PWD=openwebui mysql -uopenwebui openwebui -e \"SELECT COUNT(*) AS table_count FROM information_schema.tables WHERE table_schema='openwebui'\" 2>&1")

# ---- 7. 用户表 (应该是空的, 因为新装) ----
run("user 表行数 (期望 0)",
    "MYSQL_PWD=openwebui mysql -uopenwebui openwebui -e 'SELECT COUNT(*) AS users FROM user' 2>&1")

# ---- 8. HTTP 探活 ----
run("内部探活: docker network 直连容器",
    "docker exec aizh-openwebui curl -s -o /dev/null -w 'http_code=%{http_code} time=%{time_total}s\\n' http://localhost:8080/health 2>&1")

run("外部探活: 经 Cloudflare + Apache",
    "curl -s -o /dev/null -w 'http_code=%{http_code} time=%{time_total}s\\n' https://chat.tejiaapi.com/ 2>&1")

print("\n" + "=" * 60, flush=True)
print("\n[+] STEP 2 完成.", flush=True)
print("\n[+] 如果 6/7/8 都正常 → 切换成功:", flush=True)
print("    - 用无痕窗口刷 chat.tejiaapi.com → 全新 OpenWebUI 登录页 (老 5 用户消失)", flush=True)
print("    - 走 /signup 注册一个新用户 → 数据写入 MySQL openwebui 库", flush=True)
print("    - 看 MySQL: SELECT * FROM user; 应该看到刚注册的用户", flush=True)
print("\n[+] 如果失败 → 回滚:", flush=True)
print("    cp /opt/ai-platform/aizhenghe/docker-compose.yml.bak.1777142651 /opt/ai-platform/aizhenghe/docker-compose.yml", flush=True)
print("    cd /opt/ai-platform/aizhenghe && docker compose up -d openwebui", flush=True)
print("    # 注意: :main 已是 0.9.2, 老 0.9.1 镜像 SHA 1e834205... 仍在本机, 必要时 docker tag 它回 :main", flush=True)

ssh.close()
