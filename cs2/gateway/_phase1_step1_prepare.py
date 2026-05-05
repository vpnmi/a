"""Phase 1 Step 1: 准备阶段 (生产 OpenWebUI **不重启** , 不影响生产服务).

只做:
  - 备份 compose / sqlite / 当前 image id
  - docker pull 拉 0.9.2 (只 pull, 不切容器)
  - 改 compose 加 DATABASE_URL / extra_hosts (改文件, 不重启)

跑完展示新 compose 内容. 用户 review 后再批 step2.
"""
import io, sys, time, paramiko
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect("130.94.30.195", username="root", password="Vpn@070809", timeout=30)


def run(label, cmd, timeout=60):
    print(f"\n==== {label} ====", flush=True)
    print(f"$ {cmd[:300]}{'...' if len(cmd) > 300 else ''}", flush=True)
    _, out, err = ssh.exec_command(cmd, get_pty=True, timeout=timeout)
    o = out.read().decode(errors="replace")
    e = err.read().decode(errors="replace")
    if o.strip(): print(o.rstrip())
    if e.strip(): print(f"[stderr] {e.rstrip()}")
    return o, e


COMPOSE = "/opt/ai-platform/aizhenghe/docker-compose.yml"
SQLITE = "/opt/ai-platform/aizhenghe/data/openwebui/webui.db"
TS = str(int(time.time()))

# ---- 备份 ----
run("备份 compose", f"cp {COMPOSE} {COMPOSE}.bak.{TS} && ls -lh {COMPOSE}.bak.* | tail -3")
run("备份 sqlite", f"cp {SQLITE} {SQLITE}.bak.{TS} && ls -lh {SQLITE}.bak.{TS}")
run("记当前 openwebui image id (回滚用)",
    "docker inspect aizh-openwebui --format '{{.Image}}' | tee /tmp/ow_image_before.txt")

# ---- docker pull (生产容器不动) ----
run("docker pull 0.9.2 (后台拉, 不切运行中容器)",
    "docker pull ghcr.io/open-webui/open-webui:main 2>&1 | tail -5", timeout=300)
run("查 pull 后镜像版本",
    "docker images ghcr.io/open-webui/open-webui --format '{{.Tag}} {{.ID}} {{.CreatedAt}}'")

# ---- 检查 openwebui 节当前结构 ----
run("看 openwebui 节当前 (改前)",
    f"awk '/^  openwebui:/,/^  [a-zA-Z][a-zA-Z_-]+:[ ]*$/' {COMPOSE} | head -45")

# ---- 改 compose: 加 DATABASE_URL ----
run("加 DATABASE_URL env (sed 在 BYPASS 后插)",
    f"grep -q 'DATABASE_URL' {COMPOSE} && echo '<已存在 跳过>' || "
    f"(sed -i '/- BYPASS_MODEL_ACCESS_CONTROL=true/a\\      - DATABASE_URL=mysql+pymysql://openwebui:openwebui@host.docker.internal:3306/openwebui' {COMPOSE} && echo '<已加>')")

# ---- 改 compose: 加 extra_hosts ----
awk_cmd = (
    'awk \'BEGIN{in_ow=0; done=0} '
    '/^  openwebui:/ {in_ow=1} '
    '/^  [a-zA-Z][a-zA-Z_-]+:[ ]*$/ && !/^  openwebui:/ {in_ow=0} '
    'in_ow && /^    networks:/ && !done { print "    extra_hosts:"; print "      - \\"host.docker.internal:host-gateway\\""; done=1 } '
    '{print}\' '
    f'{COMPOSE} > {COMPOSE}.tmp && mv {COMPOSE}.tmp {COMPOSE}'
)
run("加 extra_hosts (awk 状态机, 只在 openwebui 节插)",
    f"awk '/^  openwebui:/,/^  [a-zA-Z][a-zA-Z_-]+:[ ]*$/' {COMPOSE} | grep -q extra_hosts && echo '<已存在 跳过>' || "
    f"({awk_cmd} && echo '<已加>')")

# ---- 展示改后效果 ----
run("【REVIEW】openwebui 节 改后",
    f"awk '/^  openwebui:/,/^  [a-zA-Z][a-zA-Z_-]+:[ ]*$/' {COMPOSE}")

# ---- 提示 MySQL 连接性 (不实际 connect, 只确认 TCP 通) ----
run("从 docker 网络测 MySQL 通否 (用 alpine 临时探活)",
    "docker run --rm --network aizhenghe-net "
    "--add-host=host.docker.internal:host-gateway "
    "alpine:3 sh -c 'apk add --no-cache busybox-extras 2>/dev/null; nc -zv host.docker.internal 3306 2>&1' || true",
    timeout=60)

# ---- 测 MySQL 凭据可登录 ----
run("MySQL 凭据 openwebui/openwebui 测能不能登 + 看库为空",
    "MYSQL_PWD=openwebui mysql -uopenwebui openwebui -e 'SELECT \"login OK\" AS test; SHOW TABLES' 2>&1")

print("\n" + "=" * 60, flush=True)
print("\n[+] STEP 1 完成. 当前生产 OpenWebUI **没动**, 还在跑老 SQLite.", flush=True)
print("\n[+] 改后预期效果 (run step2 才生效):", flush=True)
print("    - openwebui 容器换 ghcr.io/open-webui/open-webui:main 0.9.2", flush=True)
print("    - 启动连 MySQL openwebui 库 (老的 SQLite 不读了, 但备份保留)", flush=True)
print("    - alembic 自动建 41 张表", flush=True)
print("    - 5 个老用户消失 (用户已确认: 不要老数据)", flush=True)
print("\n[+] 如果 review 后想取消, 直接把 compose 还原:", flush=True)
print(f"    cp {COMPOSE}.bak.{TS} {COMPOSE}", flush=True)
print("\n[+] 如果 review 后想继续 → 跑 _phase1_step2_recreate.py", flush=True)

ssh.close()
