"""等开放服务 ready, 最终验证."""
import io, sys, time, paramiko
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

print("[+] 等 25s ...")
time.sleep(25)

ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect("130.94.30.195", username="root", password="Vpn@070809", timeout=30)


def run(label, cmd):
    print(f"\n==== {label} ====")
    _, out, err = ssh.exec_command(cmd, timeout=20)
    print(out.read().decode(errors="replace").rstrip())


run("openwebui 状态",
    "docker ps --filter name=aizh-openwebui --format '{{.Image}} {{.Status}}'")
run("HTTP /",
    "curl -s -o /dev/null -w 'http_code=%{http_code} time=%{time_total}s\\n' https://chat.tejiaapi.com/")
run("HTTP /my (SSO 入口)",
    "curl -s -o /dev/null -w 'http_code=%{http_code}\\n' https://chat.tejiaapi.com/my")
run("/auth 页含 '用激活码注册'",
    "curl -s https://chat.tejiaapi.com/auth | grep -c '用激活码注册'")

ssh.close()
