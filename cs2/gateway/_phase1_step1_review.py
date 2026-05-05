"""只读: 显示 compose openwebui 节当前内容供 review."""
import io, sys, paramiko
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect("130.94.30.195", username="root", password="Vpn@070809", timeout=30)
ssh.get_transport().set_keepalive(15)


def run(label, cmd, timeout=60):
    print(f"\n==== {label} ====", flush=True)
    _, out, err = ssh.exec_command(cmd, get_pty=True, timeout=timeout)
    print(out.read().decode(errors="replace").rstrip())
    e = err.read().decode(errors="replace")
    if e.strip(): print(f"[err] {e.rstrip()}")


COMPOSE = "/opt/ai-platform/aizhenghe/docker-compose.yml"

run("compose openwebui 节 (改后, 用 sed 范围)",
    f"sed -n '/^  openwebui:/,/^  gemini-alias:/p' {COMPOSE} | head -60")

run("compose 里 DATABASE_URL 那行上下文",
    f"grep -B2 -A2 'DATABASE_URL' {COMPOSE}")

run("compose 里 extra_hosts 那段上下文",
    f"grep -B2 -A2 'extra_hosts' {COMPOSE}")

run("compose 总长度 (改前 7.2K, 改后应该多 2 行 ~ 7.3-7.4K)",
    f"wc -l {COMPOSE}; ls -lh {COMPOSE}")

ssh.close()
