"""查 grok2api 后台密码 (从容器 env)."""
import io, sys, paramiko
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect("130.94.30.195", username="root", password="Vpn@070809", timeout=30)


def run(label, cmd, timeout=20):
    print(f"\n==== {label} ====")
    _, out, err = ssh.exec_command(cmd, timeout=timeout)
    print(out.read().decode(errors="replace").rstrip())


run("grok2api 容器 env (找 password / admin / token / secret)",
    "docker exec aizh-grok2api env 2>&1 | grep -iE 'password|admin|token|secret|key' | head -20")

run("compose 里 grok2api 节",
    "grep -A 30 'grok2api:' /opt/ai-platform/aizhenghe/docker-compose.yml | head -35")

run(".env 里相关项",
    "grep -iE 'grok|admin|password' /opt/ai-platform/aizhenghe/.env 2>&1 | head -10")

ssh.close()
