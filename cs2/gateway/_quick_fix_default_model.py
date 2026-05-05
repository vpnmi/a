"""轻改: 把 compose 里 DEFAULT_MODELS 从 claude-sonnet-4-5 (不存在) 改成 grok-4.20-0309 (有效)."""
import io, sys, time, paramiko
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect("130.94.30.195", username="root", password="Vpn@070809", timeout=30)
ssh.get_transport().set_keepalive(15)


def run(label, cmd, timeout=180):
    print(f"\n==== {label} ====", flush=True)
    print(f"$ {cmd[:280]}{'...' if len(cmd) > 280 else ''}", flush=True)
    _, out, err = ssh.exec_command(cmd, get_pty=True, timeout=timeout)
    o = out.read().decode(errors="replace")
    e = err.read().decode(errors="replace")
    if o.strip(): print(o.rstrip())
    if e.strip(): print(f"[stderr] {e.rstrip()}")
    return o, e


COMPOSE = "/opt/ai-platform/aizhenghe/docker-compose.yml"

run("当前 DEFAULT_MODELS",
    f"grep DEFAULT_MODELS {COMPOSE}")

run("改成 grok-4.20-0309",
    f"sed -i 's|DEFAULT_MODELS=claude-sonnet-4-5|DEFAULT_MODELS=grok-4.20-0309|g' {COMPOSE} && grep DEFAULT_MODELS {COMPOSE}")

run("重启 openwebui (env 变化生效)",
    "cd /opt/ai-platform/aizhenghe && docker compose up -d openwebui 2>&1 | tail -10", timeout=120)

print("\n[+] 等 25s startup...", flush=True)
time.sleep(25)

run("openwebui 状态", "docker ps --filter name=aizh-openwebui --format '{{.Status}}'")
run("HTTP 健康", "curl -s -o /dev/null -w 'http_code=%{http_code}\\n' https://chat.tejiaapi.com/")
run("env 生效",
    "docker exec aizh-openwebui env 2>/dev/null | grep -E 'DEFAULT_MODELS|DATABASE_URL'")

print("\n[+] 完成. 新用户注册后默认模型应是 Grok 4.20 标准.", flush=True)

ssh.close()
