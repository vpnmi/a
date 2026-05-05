"""完整查 grok2api admin 密码 — 看源码 + 全部 env."""
import io, sys, paramiko
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect("130.94.30.195", username="root", password="Vpn@070809", timeout=30)


def run(label, cmd, timeout=20):
    print(f"\n==== {label} ====")
    _, out, err = ssh.exec_command(cmd, timeout=timeout)
    print(out.read().decode(errors="replace").rstrip())


run("grok2api 完整 env",
    "docker exec aizh-grok2api env 2>&1 | sort")

run("grok2api admin login 源码 (找密码验证)",
    "docker exec aizh-grok2api grep -rn -E 'admin.*login|password|ADMIN' /app 2>/dev/null | head -20")

run("grok2api 容器内文件结构",
    "docker exec aizh-grok2api ls /app 2>&1; "
    "docker exec aizh-grok2api find /app -name 'main.py' -o -name 'app.py' -o -name 'routes*' 2>/dev/null | head -10")

ssh.close()
