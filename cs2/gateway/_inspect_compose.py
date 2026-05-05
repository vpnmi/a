"""读 VPS 上的 docker-compose.yml 看 openwebui 节怎么配的, 不动任何东西."""
import io, sys, paramiko
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect("130.94.30.195", username="root", password="Vpn@070809", timeout=30)

cmds = [
    ("compose 文件路径", "ls /opt/ai-platform/aizhenghe/docker-compose.yml /opt/ai-platform/aizhenghe/compose.yml 2>&1"),
    ("openwebui 服务定义", "awk '/openwebui:/,/^  [a-z]+:/' /opt/ai-platform/aizhenghe/docker-compose.yml 2>&1"),
    ("openwebui 容器现有 env (前 30 行)", "docker exec aizh-openwebui env 2>/dev/null | sort | head -40"),
]
for label, cmd in cmds:
    print(f"\n==== {label} ====")
    print(f"$ {cmd}")
    _, out, err = ssh.exec_command(cmd, timeout=20)
    o, e = out.read().decode(errors="replace"), err.read().decode(errors="replace")
    if o.strip(): print(o.rstrip())
    if e.strip(): print(f"[stderr] {e.rstrip()}")
ssh.close()
