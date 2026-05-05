"""紧急回滚: OpenWebUI 0.9.2 不支持 MySQL, 立刻回到 SQLite + 0.9.2."""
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
SQLITE = "/opt/ai-platform/aizhenghe/data/openwebui/webui.db"
TS = "1777142651"

# ---- 回滚 compose (去 DATABASE_URL + extra_hosts) ----
run("回滚 compose", f"cp {COMPOSE}.bak.{TS} {COMPOSE} && grep -c DATABASE_URL {COMPOSE} && echo '<上面应该 0>'")

# ---- 恢复 SQLite (防 0.9.2 改了 schema 改坏) ----
# 现在 sqlite 文件应该没动 (容器启动失败前, alembic 没机会跑), 但保险用备份覆盖
run("恢复 SQLite 备份 (保险)", f"cp {SQLITE}.bak.{TS} {SQLITE} && ls -lh {SQLITE}")

# ---- 重启 ----
run("recreate openwebui (回到 SQLite, 镜像还是 0.9.2)",
    "cd /opt/ai-platform/aizhenghe && docker compose up -d openwebui 2>&1 | tail -10", timeout=120)

print("\n[+] 等 25s...", flush=True)
time.sleep(25)

run("容器状态", "docker ps --filter name=aizh-openwebui --format '{{.Status}}'")
run("日志最后 20 行 (找错误 / startup complete)",
    "docker logs aizh-openwebui --tail 20 2>&1")
run("HTTP 健康", "curl -s -o /dev/null -w 'http_code=%{http_code} time=%{time_total}s\\n' https://chat.tejiaapi.com/ 2>&1")
run("验证 SQLite 数据完好 (5 个老用户应该还在)",
    "docker exec aizh-openwebui python3 -c 'import sqlite3;c=sqlite3.connect(\"/app/backend/data/webui.db\");print(\"users:\",c.execute(\"SELECT COUNT(*) FROM user\").fetchone()[0])' 2>&1")

print("\n" + "=" * 60, flush=True)
print("\n[+] 回滚完成 (理论上).", flush=True)
print("[+] 当前架构: OpenWebUI 0.9.2 + SQLite (跟回滚前差异: 镜像从 0.9.1 变成 0.9.2, alembic 可能升过 schema)", flush=True)
print("[+] MySQL openwebui 库还在 (空), 可以保留备用", flush=True)

ssh.close()
