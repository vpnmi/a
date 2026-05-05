"""SSH 又断了, 但 compose 改好了. 重连完成: 看 postgres 是否起, 没起就拉 + 起, 然后切 openwebui."""
import io, sys, time, paramiko
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect("130.94.30.195", username="root", password="Vpn@070809", timeout=30)
ssh.get_transport().set_keepalive(15)


def run(label, cmd, timeout=300):
    print(f"\n==== {label} ====", flush=True)
    print(f"$ {cmd[:280]}{'...' if len(cmd) > 280 else ''}", flush=True)
    _, out, err = ssh.exec_command(cmd, get_pty=True, timeout=timeout)
    o = out.read().decode(errors="replace")
    e = err.read().decode(errors="replace")
    if o.strip(): print(o.rstrip())
    if e.strip(): print(f"[stderr] {e.rstrip()}")
    return o, e


# ---- 看 postgres 状态 ----
out, _ = run("postgres 容器状态", "docker ps -a --filter name=aizh-postgres --format '{{.Names}}\\t{{.Status}}\\t{{.Image}}'")

if "aizh-postgres" not in out:
    # 重新拉 + 起 (image 可能已下载或还没)
    run("docker pull postgres:16-alpine (后台)",
        "docker pull postgres:16-alpine 2>&1 | tail -5", timeout=600)
    run("docker compose up -d postgres",
        "cd /opt/ai-platform/aizhenghe && docker compose up -d postgres 2>&1 | tail -10", timeout=180)
    print("\n[+] 等 15s initdb...", flush=True)
    time.sleep(15)
else:
    print("\n[+] postgres 容器已存在", flush=True)

run("postgres 状态 (新查)",
    "docker ps --filter name=aizh-postgres --format '{{.Names}}\\t{{.Status}}'")
run("postgres 日志最后 15 行",
    "docker logs aizh-postgres --tail 15 2>&1")
run("测从 host 连 PG (psql)",
    "docker exec aizh-postgres psql -U openwebui -d openwebui -c 'SELECT version()' 2>&1 | head -5")

# ---- 5. recreate openwebui ----
run("recreate openwebui (切 PG backend)",
    "cd /opt/ai-platform/aizhenghe && docker compose up -d openwebui 2>&1 | tail -10", timeout=180)

print("\n[+] 等 45s 等 OpenWebUI alembic 在 PG 建 41 张表...", flush=True)
time.sleep(45)

# ---- 6. 全量验证 ----
run("openwebui 状态",
    "docker ps --filter name=aizh-openwebui --format '{{.Names}}\\t{{.Status}}\\t{{.Image}}'")
run("openwebui 日志最后 30 行 (找 ERROR / Started)",
    "docker logs aizh-openwebui --tail 30 2>&1")
run("PG 表数 (期望 30+)",
    "docker exec aizh-postgres psql -U openwebui -d openwebui -tc \"SELECT count(*) FROM information_schema.tables WHERE table_schema='public'\" 2>&1")
run("PG 表列表",
    "docker exec aizh-postgres psql -U openwebui -d openwebui -c '\\dt' 2>&1 | head -55")
run("HTTP 健康",
    "curl -s -o /dev/null -w 'http_code=%{http_code} time=%{time_total}s\\n' https://chat.tejiaapi.com/ 2>&1")
run("env 生效",
    "docker exec aizh-openwebui env 2>/dev/null | grep DATABASE_URL")
run("PG user 表 (期望 0 行, 因新装)",
    "docker exec aizh-postgres psql -U openwebui -d openwebui -tc 'SELECT count(*) FROM \"user\"' 2>&1")

print("\n" + "=" * 60, flush=True)
print("\n[+] 完成. 关键判断:", flush=True)
print("  - http_code = 200 → 服务正常", flush=True)
print("  - 表数 > 30 → alembic 建表成功", flush=True)
print("  - DATABASE_URL env 出现 → 切 PG 成功", flush=True)
print("  - 老 SQLite 备份: /opt/ai-platform/aizhenghe/data/openwebui/webui.db.bak.1777142651", flush=True)
print("\n[+] 用户验证: 无痕窗口刷 chat.tejiaapi.com → 全新登录页 (老 5 用户消失)", flush=True)

ssh.close()
