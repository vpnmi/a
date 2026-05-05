"""Phase 1 Step 1 续: SSH session 上次在 docker pull 那步断了, 这里继续完成剩下的事.

加了 keepalive 防超时.
不重启容器, 只准备.
"""
import io, sys, paramiko
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect("130.94.30.195", username="root", password="Vpn@070809", timeout=30)
# 关键: 防长操作 session 断
ssh.get_transport().set_keepalive(15)


def run(label, cmd, timeout=600):
    print(f"\n==== {label} ====", flush=True)
    print(f"$ {cmd[:300]}{'...' if len(cmd) > 300 else ''}", flush=True)
    _, out, err = ssh.exec_command(cmd, get_pty=True, timeout=timeout)
    o = out.read().decode(errors="replace")
    e = err.read().decode(errors="replace")
    if o.strip(): print(o.rstrip())
    if e.strip(): print(f"[stderr] {e.rstrip()}")
    return o, e


COMPOSE = "/opt/ai-platform/aizhenghe/docker-compose.yml"

# ---- 看 pull 是否已完成 (再跑一次 pull, 已下载就秒回) ----
run("再次 pull 0.9.2 (确认下载完成, 已有就秒返)",
    "docker pull ghcr.io/open-webui/open-webui:main 2>&1 | tail -5", timeout=600)
run("镜像列表",
    "docker images ghcr.io/open-webui/open-webui --format '{{.Tag}} {{.ID}} {{.CreatedAt}}'")

# ---- 改 compose ----
run("改前: 看 openwebui 节",
    f"awk '/^  openwebui:/,/^  [a-zA-Z][a-zA-Z_-]+:[ ]*$/' {COMPOSE} | head -45")

run("加 DATABASE_URL env",
    f"grep -q 'DATABASE_URL' {COMPOSE} && echo '<已存在 跳过>' || "
    f"(sed -i '/- BYPASS_MODEL_ACCESS_CONTROL=true/a\\      - DATABASE_URL=mysql+pymysql://openwebui:openwebui@host.docker.internal:3306/openwebui' {COMPOSE} && echo '<已加>')")

awk_cmd = (
    'awk \'BEGIN{in_ow=0; done=0} '
    '/^  openwebui:/ {in_ow=1} '
    '/^  [a-zA-Z][a-zA-Z_-]+:[ ]*$/ && !/^  openwebui:/ {in_ow=0} '
    'in_ow && /^    networks:/ && !done { print "    extra_hosts:"; print "      - \\"host.docker.internal:host-gateway\\""; done=1 } '
    '{print}\' '
    f'{COMPOSE} > {COMPOSE}.tmp && mv {COMPOSE}.tmp {COMPOSE}'
)
run("加 extra_hosts (awk 状态机, 仅 openwebui 节)",
    f"awk '/^  openwebui:/,/^  [a-zA-Z][a-zA-Z_-]+:[ ]*$/' {COMPOSE} | grep -q extra_hosts && echo '<已存在 跳过>' || ({awk_cmd} && echo '<已加>')")

run("【REVIEW】改后 openwebui 节",
    f"awk '/^  openwebui:/,/^  [a-zA-Z][a-zA-Z_-]+:[ ]*$/' {COMPOSE}")

# ---- MySQL 凭据 + 网络可达性预检 ----
run("MySQL 凭据 openwebui/openwebui 测可登 + 库为空",
    "MYSQL_PWD=openwebui mysql -uopenwebui openwebui -e 'SELECT \"login OK\" AS test; SHOW TABLES' 2>&1")

run("从 docker 网络测 host.docker.internal:3306 通否",
    "docker run --rm --add-host=host.docker.internal:host-gateway alpine:3 sh -c 'nc -zv host.docker.internal 3306 2>&1' || echo '<nc 不存在 改用 timeout>'",
    timeout=30)

print("\n" + "=" * 60, flush=True)
print("\n[+] STEP 1 完成. 当前生产 OpenWebUI **未重启**, 仍在跑老 SQLite + 老镜像", flush=True)
print("[+] 改后效果在 step2 重启时生效", flush=True)
print("\n[+] 取消改动 (回滚 compose):", flush=True)
print(f"    cp {COMPOSE}.bak.1777142651 {COMPOSE}", flush=True)
print("\n[+] 继续 → 跑 step2 重启 + 验证", flush=True)

ssh.close()
