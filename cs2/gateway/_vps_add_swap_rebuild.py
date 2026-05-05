"""加 4GB swap (临时, 不写 fstab) + 减小 NODE_OPTIONS 双保险 + 重启 build."""
import io, sys, time, paramiko
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect("130.94.30.195", username="root", password="Vpn@070809", timeout=30)


def run(label, cmd, timeout=120):
    print(f"\n==== {label} ====")
    _, out, err = ssh.exec_command(cmd, get_pty=True, timeout=timeout)
    print(out.read().decode(errors="replace").rstrip())
    e = err.read().decode(errors="replace")
    if e.strip(): print(f"[err] {e.rstrip()}")


run("当前资源",
    "free -h; echo; nproc; echo; df -h / | tail -1")

# 1. 加 4GB swap (临时, 系统重启后失效, 不动 fstab)
run("加 4GB swap",
    "swapon --show 2>&1 | head -3; "
    "if [ ! -f /swapfile ]; then "
    "  fallocate -l 4G /swapfile && chmod 600 /swapfile && mkswap /swapfile && swapon /swapfile && echo '<已加 4GB swap>'; "
    "else "
    "  echo '<swapfile 已存在>'; swapon /swapfile 2>/dev/null || true; "
    "fi; "
    "swapon --show", timeout=30)

run("加完后资源",
    "free -h")

# 2. 减小 NODE_OPTIONS 到 4096 (vite 通常 2-3GB 够, 留余量给 buildkit/docker 等)
run("调整 Dockerfile NODE_OPTIONS 6144→4096",
    "sed -i 's|--max-old-space-size=6144|--max-old-space-size=4096|' /opt/owbuild/Dockerfile && "
    "grep NODE_OPTIONS /opt/owbuild/Dockerfile")

# 3. 杀任何残留 build
run("杀残留 build",
    "pkill -9 -f 'docker build|build_owui' 2>/dev/null; "
    "sleep 2; pgrep -af 'docker build|build_owui' || echo '<all clean>'")

# 4. 启新 build
run("启新 build (后台)",
    "rm -f /tmp/owbuild.log; "
    "setsid bash -c '/tmp/build_owui.sh > /tmp/owbuild.log 2>&1 < /dev/null' < /dev/null > /dev/null 2>&1 & "
    "sleep 3; "
    "pgrep -af 'docker build' | head -3", timeout=15)

import time
time.sleep(5)
run("启动后 log 头",
    "ls -lh /tmp/owbuild.log; head -10 /tmp/owbuild.log")

ssh.close()
