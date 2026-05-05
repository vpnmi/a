"""把 grok2api admin 密码改成 asd123asd."""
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


# 看 data 目录在 host 上哪 (bind-mount?)
run("看 grok2api volumes 找 data 在 host 上的路径",
    "docker inspect aizh-grok2api --format '{{range .Mounts}}{{.Source}} → {{.Destination}}{{println}}{{end}}'")

# 备份 + 改密码 (容器内 toml 文件)
run("备份 + sed 改 app_key",
    "docker exec aizh-grok2api cp /app/data/config.toml /app/data/config.toml.bak.$(date +%s) 2>&1; "
    "docker exec aizh-grok2api sed -i 's/app_key = \".*\"/app_key = \"asd123asd\"/' /app/data/config.toml; "
    "docker exec aizh-grok2api cat /app/data/config.toml")

# 重启容器让配置生效
run("重启 grok2api",
    "docker restart aizh-grok2api 2>&1 | tail -3")

import time
time.sleep(8)

run("grok2api 状态",
    "docker ps --filter name=aizh-grok2api --format '{{.Status}}'")

run("HTTP 整体健康",
    "curl -s -o /dev/null -w 'http_code=%{http_code}\\n' https://chat.tejiaapi.com/")

print("\n[+] grok2api admin 密码已改成: asd123asd")
print("[+] 登录: https://xai.tejiaapi.com/admin/login")

ssh.close()
