"""Phase 2 部署: SCP openwebui-tj:v1 + gateway:p1 上 VPS, 切 compose, 重启, 验证.

注意: openwebui 镜像 ~1.5GB, scp 慢. 用进度条 + keep_alive.
"""
import io, os, sys, time, paramiko
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect("130.94.30.195", username="root", password="Vpn@070809", timeout=30)
ssh.get_transport().set_keepalive(15)
sftp = ssh.open_sftp()

LOCAL_DIR = "c:/Users/li/Desktop/curosr/cs2/gateway"
OW_TAR = f"{LOCAL_DIR}/_openwebui_tj_v1.tar.gz"
GW_TAR = f"{LOCAL_DIR}/_gateway_p1.tar.gz"
COMPOSE = "/opt/ai-platform/aizhenghe/docker-compose.yml"


def run(label, cmd, timeout=300):
    print(f"\n==== {label} ====", flush=True)
    print(f"$ {cmd[:280]}{'...' if len(cmd) > 280 else ''}", flush=True)
    _, out, err = ssh.exec_command(cmd, get_pty=True, timeout=timeout)
    o = out.read().decode(errors="replace")
    e = err.read().decode(errors="replace")
    if o.strip(): print(o.rstrip())
    if e.strip(): print(f"[stderr] {e.rstrip()}")
    return o, e


def upload(local, remote):
    sz = os.path.getsize(local)
    last_pct = [-5]
    t0 = time.time()
    def cb(transferred, total):
        pct = int(transferred * 100 / total)
        if pct >= last_pct[0] + 5:
            last_pct[0] = pct
            elapsed = time.time() - t0
            speed = transferred / elapsed / 1024 / 1024 if elapsed else 0
            print(f"  {pct}%  {transferred/1024/1024:.1f}/{total/1024/1024:.1f} MB  {speed:.1f} MB/s  elapsed={elapsed:.0f}s", flush=True)
    print(f"\n[+] SCP {local} ({sz/1024/1024:.1f} MB) -> {remote}", flush=True)
    sftp.put(local, remote, callback=cb)
    print(f"[+] 上传完 耗时 {time.time()-t0:.0f}s", flush=True)


# ---- 1. 备份 compose ----
TS = str(int(time.time()))
run("1. 备份 compose", f"cp {COMPOSE} {COMPOSE}.bak.fork.{TS} && ls {COMPOSE}.bak.fork.* | tail -3")

# ---- 2. SCP openwebui 镜像 + load ----
upload(OW_TAR, "/root/_openwebui_tj_v1.tar.gz")
run("2.1 docker load openwebui",
    "gunzip -c /root/_openwebui_tj_v1.tar.gz | docker load 2>&1 | tail -5", timeout=600)
run("2.2 验证镜像",
    "docker images openwebui-tj --format '{{.Repository}}:{{.Tag}} {{.ID}} {{.Size}}'")

# ---- 3. SCP gateway 镜像 + load ----
upload(GW_TAR, "/root/_gateway_p1.tar.gz")
run("3.1 docker load gateway",
    "gunzip -c /root/_gateway_p1.tar.gz | docker load 2>&1 | tail -5", timeout=300)
run("3.2 验证镜像",
    "docker images gateway --format '{{.Repository}}:{{.Tag}} {{.ID}} {{.Size}}'")

# ---- 4. 改 compose: openwebui image + gateway image ----
run("4.1 改 openwebui image (ghcr → openwebui-tj:v1)",
    f"sed -i 's|image: ghcr.io/open-webui/open-webui:main|image: openwebui-tj:v1|' {COMPOSE} && "
    f"grep -B1 -A0 'openwebui-tj' {COMPOSE} | head -5")

# 注意: gateway 不在 compose 里, 是 docker run 起的. 要么单独 docker run, 要么以后加进 compose.
# 当前: 用 docker rm + docker run gateway:p1 (跟之前 redeploy.sh 一样)
run("4.2 重启 gateway 用 p1",
    "docker rm -f aizh-gateway 2>/dev/null; "
    "docker run -d --name aizh-gateway --restart unless-stopped "
    "--network aizhenghe-net -p 127.0.0.1:9000:9000 "
    "--env-file /opt/ai-platform/aizhenghe/.env.gateway "
    "--add-host=host.docker.internal:host-gateway "
    "gateway:p1 2>&1 | tail -3")

# ---- 5. recreate openwebui ----
run("5.1 recreate openwebui",
    "cd /opt/ai-platform/aizhenghe && docker compose up -d openwebui 2>&1 | tail -8", timeout=180)

print("\n[+] 等 30s 启动...", flush=True)
time.sleep(30)

# ---- 6. 验证 ----
run("6.1 容器全状态",
    "docker ps --filter name=aizh- --format 'table {{.Names}}\\t{{.Image}}\\t{{.Status}}'")
run("6.2 openwebui 日志最后 25 行 (找 ERROR)",
    "docker logs aizh-openwebui --tail 25 2>&1")
run("6.3 gateway 日志最后 15 行",
    "docker logs aizh-gateway --tail 15 2>&1")
run("6.4 HTTP 健康",
    "curl -s -o /dev/null -w 'http_code=%{http_code} time=%{time_total}s\\n' https://chat.tejiaapi.com/")
run("6.5 /v1/models 仍然 14 模型",
    "curl -s http://127.0.0.1:9000/v1/models "
    "-H 'Authorization: Bearer oA78FKM-GviDeRnOoauaShRZNWnNkljpRUYK8KskPYA' "
    "-H 'X-OpenWebUI-User-Id: t' | python3 -c 'import sys,json; print(\"模型数:\", len(json.load(sys.stdin)[\"data\"]))'")
run("6.6 PG 还在",
    "docker exec aizh-postgres psql -U openwebui -d openwebui -tc \"SELECT count(*) FROM information_schema.tables WHERE table_schema='public'\" 2>&1")

print("\n" + "=" * 60, flush=True)
print("\n[+] 部署完成. 用户验证清单:", flush=True)
print("    1. 无痕窗口刷 chat.tejiaapi.com/auth → 'Sign in' 表单", flush=True)
print("       下方应该有 '还没账号? [用激活码注册]' 链接 (跳 /signup)", flush=True)
print("    2. 登录后 → 左下角头像点开 → 应该有 '💰 我的余额 / 充值' 链接 (跳 my.tejiaapi.com)", flush=True)
print("    3. 选 grok 模型发消息 → 余额够: 正常回复 / 余额不足: 看到 markdown 错误带 [立即前往充值] 链接", flush=True)
print("\n[+] 失败回滚:", flush=True)
print(f"    cp {COMPOSE}.bak.fork.{TS} {COMPOSE}", flush=True)
print("    cd /opt/ai-platform/aizhenghe && docker compose up -d openwebui", flush=True)

sftp.close()
ssh.close()
