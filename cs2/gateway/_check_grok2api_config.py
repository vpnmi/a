"""看 grok2api config 文件找 admin password (app_key)."""
import io, sys, paramiko
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect("130.94.30.195", username="root", password="Vpn@070809", timeout=30)


def run(label, cmd, timeout=20):
    print(f"\n==== {label} ====")
    _, out, err = ssh.exec_command(cmd, timeout=timeout)
    print(out.read().decode(errors="replace").rstrip())


run("config.defaults.toml 里 app_key 行",
    "docker exec aizh-grok2api grep -B2 -A2 'app_key\\|password' /app/config.defaults.toml 2>&1 | head -30")

run("data/ 目录里有啥",
    "docker exec aizh-grok2api ls -la /app/data 2>&1 | head -10")

run("data/config.toml (持久化的真配置)",
    "docker exec aizh-grok2api cat /app/data/config.toml 2>&1 | head -40")

run("middleware.py 里 app_key 取值逻辑",
    "docker exec aizh-grok2api sed -n '20,50p' /app/app/platform/auth/middleware.py 2>&1")

ssh.close()
