"""等 openwebui starting → healthy, 然后验证."""
import io, sys, time, paramiko
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect("130.94.30.195", username="root", password="Vpn@070809", timeout=30)


def run(label, cmd, timeout=30):
    print(f"\n==== {label} ====")
    _, out, err = ssh.exec_command(cmd, timeout=timeout)
    print(out.read().decode(errors="replace").rstrip())
    e = err.read().decode(errors="replace")
    if e.strip(): print(f"[err] {e.rstrip()}")


# 多等
print("[+] 等 25s 让 openwebui 完全 ready...")
import time
time.sleep(25)

run("容器状态",
    "docker ps --filter name=aizh-openwebui --format '{{.Image}} {{.Status}}'")
run("openwebui 日志最后 30 行",
    "docker logs aizh-openwebui --tail 30 2>&1")
run("HTTP /",
    "curl -s -o /dev/null -w 'http_code=%{http_code} time=%{time_total}s\\n' https://chat.tejiaapi.com/")
run("HTTP /auth (登录页)",
    "curl -s -o /dev/null -w 'http_code=%{http_code}\\n' https://chat.tejiaapi.com/auth")
run("拉 index.html 看引用 chunk",
    "curl -s https://chat.tejiaapi.com/ | grep -oE '_app/immutable[^\"]*\\.js' | head -5")
run("外部直接拉一个 chunk 看是否 200",
    "curl -s -o /dev/null -w 'http_code=%{http_code}\\n' "
    "https://chat.tejiaapi.com/_app/immutable/entry/app.D3CBRM9K.js")

ssh.close()
