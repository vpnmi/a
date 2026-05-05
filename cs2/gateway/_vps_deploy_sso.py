"""部署 F5 SSO: SCP 3 文件 + VPS rebuild openwebui + rebuild gateway + 重启."""
import io, sys, time, paramiko
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect("130.94.30.195", username="root", password="Vpn@070809", timeout=30)
ssh.get_transport().set_keepalive(15)
sftp = ssh.open_sftp()


def run(label, cmd, timeout=600):
    print(f"\n==== {label} ====")
    _, out, err = ssh.exec_command(cmd, get_pty=True, timeout=timeout)
    print(out.read().decode(errors="replace").rstrip())
    e = err.read().decode(errors="replace")
    if e.strip(): print(f"[err] {e.rstrip()}")


# 1. SCP 3 个改动文件
files = [
    ("c:/Users/li/Desktop/curosr/cs2/open-webui/src/lib/components/layout/Sidebar/UserMenu.svelte",
     "/opt/owbuild/src/lib/components/layout/Sidebar/UserMenu.svelte"),
    ("c:/Users/li/Desktop/curosr/cs2/gateway/app/static/my.html",
     "/opt/gateway-tj/app/static/my.html"),
    ("c:/Users/li/Desktop/curosr/cs2/gateway/app/routers/user_self.py",
     "/opt/gateway-tj/app/routers/user_self.py"),
]
for local, remote in files:
    sftp.put(local, remote)
    print(f"[+] SCP {local.split('/')[-1]} → {remote}")
sftp.close()

run("验证 UserMenu 改动",
    "grep -c 'href=\"/my\"' /opt/owbuild/src/lib/components/layout/Sidebar/UserMenu.svelte")
run("验证 my.html 改动",
    "grep -c 'exchange_owui_token' /opt/gateway-tj/app/static/my.html")
run("验证 gateway endpoint",
    "grep -c 'exchange_owui_token' /opt/gateway-tj/app/routers/user_self.py")

# 2. VPS rebuild openwebui (cache 命中, 只重 npm run build, ~5-10 min)
print("\n[+] 启 openwebui rebuild (cache 命中应该 5-10 分钟)...")
run("rebuild openwebui (后台)",
    "rm -f /tmp/owbuild.log; "
    "setsid bash -c '/tmp/build_owui.sh > /tmp/owbuild.log 2>&1 < /dev/null' < /dev/null > /dev/null 2>&1 & "
    "sleep 2; pgrep -af build_owui.sh | head -2", timeout=20)

# 3. 同时 rebuild gateway (秒级)
run("rebuild gateway:p1",
    "cd /opt/gateway-tj && docker build -t gateway:p1 . 2>&1 | tail -5", timeout=120)

# 4. 切 gateway p1 (recreate 容器)
run("切 gateway 用新 p1",
    "docker rm -f aizh-gateway 2>/dev/null; "
    "docker run -d --name aizh-gateway --restart unless-stopped "
    "--network aizhenghe-net -p 127.0.0.1:9000:9000 "
    "--env-file /opt/ai-platform/aizhenghe/.env.gateway "
    "--add-host=host.docker.internal:host-gateway "
    "gateway:p1 2>&1 | tail -3")

import time
time.sleep(6)
run("gateway 状态",
    "docker ps --filter name=aizh-gateway --format '{{.Image}} {{.Status}}'")
run("验证 gateway 新 endpoint",
    "docker exec aizh-gateway grep -c 'exchange_owui_token' /app/app/routers/user_self.py")

print("\n[+] gateway:p1 已切到新版. openwebui rebuild 在后台跑 (轮询另起).")
print("[+] /my 页面静态部分 (my.html) 已生效, 即使 openwebui 没 rebuild 也能看到")
print("[+] 等 openwebui rebuild 完才会改 UserMenu 链接 (现在还跳 my.tejiaapi.com)")

ssh.close()
