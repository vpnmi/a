"""取消 openwebui-index.html bind-mount, 让容器用新 build 自带的 index.html.
auth-inject.js 不再需要 (svelte 已经改了 signup 链接)."""
import io, sys, time, paramiko
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect("130.94.30.195", username="root", password="Vpn@070809", timeout=30)


def run(label, cmd, timeout=60):
    print(f"\n==== {label} ====")
    _, out, err = ssh.exec_command(cmd, get_pty=True, timeout=timeout)
    print(out.read().decode(errors="replace").rstrip())
    e = err.read().decode(errors="replace")
    if e.strip(): print(f"[err] {e.rstrip()}")


COMPOSE = "/opt/ai-platform/aizhenghe/docker-compose.yml"

# 1. 备份
TS = str(int(time.time()))
run("备份 compose", f"cp {COMPOSE} {COMPOSE}.bak.unmount.{TS}")

# 2. 看当前 openwebui 节的 volumes
run("当前 volumes",
    f"sed -n '/^  openwebui:/,/^  [a-zA-Z]/p' {COMPOSE} | grep -A 4 'volumes:'")

# 3. 删除 bind-mount index.html 那一行
run("删 bind-mount openwebui-index.html",
    f"sed -i '/openwebui-index.html.*\\/app\\/build\\/index.html/d' {COMPOSE} && "
    f"echo '改后 volumes:' && "
    f"sed -n '/^  openwebui:/,/^  [a-zA-Z]/p' {COMPOSE} | grep -A 3 'volumes:'")

# 4. recreate openwebui
run("recreate openwebui",
    "cd /opt/ai-platform/aizhenghe && docker compose up -d openwebui 2>&1 | tail -8",
    timeout=120)

print("\n[+] 等 25s startup...")
time.sleep(25)

# 5. 验证
run("openwebui 状态",
    "docker ps --filter name=aizh-openwebui --format '{{.Image}} {{.Status}}'")

run("HTTP /",
    "curl -s -o /dev/null -w 'http_code=%{http_code} time=%{time_total}s\\n' https://chat.tejiaapi.com/")

# 容器内 index.html 应该是新 build 自带的, 不再含 _tj/auth-inject.js
run("容器内 index.html 是否还有 auth-inject (期望 0)",
    "docker exec aizh-openwebui grep -c 'auth-inject' /app/build/index.html 2>&1")

# 拉一个 chunk 文件看 404 还有没有
run("从外部拉 index.html 看引用的 chunk",
    "curl -s 'https://chat.tejiaapi.com/?bust=$RANDOM' | grep -o '_app/immutable[^\"]*\\.js' | head -5")

ssh.close()
