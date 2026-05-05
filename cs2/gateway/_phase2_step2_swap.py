"""Phase 2 Step 2: 在 VPS 上 docker load + 切 compose + 重启 + 验证.
前提: step1 上传已完成, /root/_openwebui_tj_v1.tar.gz 和 /root/_gateway_p1.tar.gz 已在 VPS.
"""
import io, sys, time, paramiko
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect("130.94.30.195", username="root", password="Vpn@070809", timeout=30)
ssh.get_transport().set_keepalive(15)

COMPOSE = "/opt/ai-platform/aizhenghe/docker-compose.yml"
TS = str(int(time.time()))


def run(label, cmd, timeout=600):
    print(f"\n==== {label} ====", flush=True)
    print(f"$ {cmd[:280]}{'...' if len(cmd) > 280 else ''}", flush=True)
    _, out, err = ssh.exec_command(cmd, get_pty=True, timeout=timeout)
    o = out.read().decode(errors="replace")
    e = err.read().decode(errors="replace")
    if o.strip(): print(o.rstrip())
    if e.strip(): print(f"[stderr] {e.rstrip()}")
    return o, e


# ---- 备份 compose ----
run("1. 备份 compose", f"cp {COMPOSE} {COMPOSE}.bak.fork.{TS} && ls {COMPOSE}.bak.fork.* | tail -3")

# ---- docker load 两个镜像 ----
run("2.1 确认 tar 文件还在",
    "ls -lh /root/_openwebui_tj_v1.tar.gz /root/_gateway_p1.tar.gz")
run("2.2 docker load openwebui (1.4 GB, 慢, 30-90 秒)",
    "gunzip -c /root/_openwebui_tj_v1.tar.gz | docker load 2>&1 | tail -5", timeout=600)
run("2.3 docker load gateway (70 MB, 秒级)",
    "gunzip -c /root/_gateway_p1.tar.gz | docker load 2>&1 | tail -5", timeout=300)
run("2.4 验证镜像",
    "docker images openwebui-tj gateway --format '{{.Repository}}:{{.Tag}} {{.ID}} {{.Size}}'")

# ---- 改 compose: openwebui image ----
run("3. sed 改 compose openwebui image",
    f"sed -i 's|image: ghcr.io/open-webui/open-webui:main|image: openwebui-tj:v1|' {COMPOSE}")
run("3 verify",
    f"grep 'image: openwebui' {COMPOSE}")

# ---- 重启 gateway (用 docker run, gateway 不在 compose 里) ----
run("4. 重启 gateway 用 p1",
    "docker rm -f aizh-gateway 2>/dev/null; "
    "docker run -d --name aizh-gateway --restart unless-stopped "
    "--network aizhenghe-net -p 127.0.0.1:9000:9000 "
    "--env-file /opt/ai-platform/aizhenghe/.env.gateway "
    "--add-host=host.docker.internal:host-gateway "
    "gateway:p1 2>&1 | tail -3")

# ---- recreate openwebui ----
run("5. recreate openwebui 用 openwebui-tj:v1",
    "cd /opt/ai-platform/aizhenghe && docker compose up -d openwebui 2>&1 | tail -8", timeout=180)

print("\n[+] 等 30s 启动...", flush=True)
time.sleep(30)

# ---- 验证 ----
run("6.1 容器状态",
    "docker ps --filter name=aizh- --format 'table {{.Names}}\\t{{.Image}}\\t{{.Status}}'")
run("6.2 openwebui 日志最后 20 行",
    "docker logs aizh-openwebui --tail 20 2>&1")
run("6.3 gateway 日志最后 10 行",
    "docker logs aizh-gateway --tail 10 2>&1")
run("6.4 HTTP 健康",
    "curl -s -o /dev/null -w 'http_code=%{http_code} time=%{time_total}s\\n' https://chat.tejiaapi.com/")
run("6.5 PG 还活",
    "docker exec aizh-postgres psql -U openwebui -d openwebui -tc 'SELECT count(*) FROM \"user\"' 2>&1")
run("6.6 /v1/models 仍 14",
    "curl -s http://127.0.0.1:9000/v1/models "
    "-H 'Authorization: Bearer oA78FKM-GviDeRnOoauaShRZNWnNkljpRUYK8KskPYA' "
    "-H 'X-OpenWebUI-User-Id: t' | python3 -c 'import sys,json; print(\"模型数:\", len(json.load(sys.stdin)[\"data\"]))'")

# 验证我们的改动是否真的进入镜像了 — 看 build 后的 svelte 编译产物有没有"用激活码注册"字样
run("6.7 验证 fork 改动 - auth 页 'used 激活码注册' 字样在 build 输出里",
    "docker exec aizh-openwebui grep -r '用激活码注册' /app/build 2>&1 | head -3 || echo '<没找到>'")
run("6.8 验证 fork 改动 - UserMenu 余额链接",
    "docker exec aizh-openwebui grep -r 'my.tejiaapi.com' /app/build 2>&1 | head -3 || echo '<没找到>'")

print("\n" + "=" * 60, flush=True)
print("\n[+] 部署完成. 验证清单:", flush=True)
print("  1. 无痕窗口刷 https://chat.tejiaapi.com/auth → 'Sign in' 表单下方有 '还没账号? [用激活码注册]' 链接", flush=True)
print("  2. 走 https://chat.tejiaapi.com/signup 注册第一个 admin", flush=True)
print("  3. 登录后 → 左下角头像 → 应有 '💰 我的余额 / 充值' 链接", flush=True)
print("  4. 选 grok 模型, 余额够发消息正常 / 余额不足看到 markdown 错误带充值链接", flush=True)
print(f"\n[+] 失败回滚: cp {COMPOSE}.bak.fork.{TS} {COMPOSE} && cd /opt/ai-platform/aizhenghe && docker compose up -d openwebui", flush=True)

ssh.close()
