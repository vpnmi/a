"""用 setsid 启 build, 完全脱离 SSH session."""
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


# 写个 build.sh 脚本到 VPS, 用 setsid 起 (完全脱离 session)
sftp = ssh.open_sftp()
build_sh = """#!/bin/bash
cd /opt/owbuild
docker build --build-arg USE_SLIM=true --build-arg BUILD_HASH=tj-v1 -t openwebui-tj:v1 . 2>&1
echo "BUILD_EXIT=$?" >> /tmp/owbuild.log
"""
with sftp.open("/tmp/build_owui.sh", "w") as f:
    f.write(build_sh)
ssh.exec_command("chmod +x /tmp/build_owui.sh", timeout=5)
sftp.close()

run("看脚本",
    "cat /tmp/build_owui.sh")

# 用 setsid 启动, 完全脱离 SSH session, stdout/stderr/stdin 都断开
run("setsid 启 build",
    "rm -f /tmp/owbuild.log; "
    "setsid bash -c '/tmp/build_owui.sh > /tmp/owbuild.log 2>&1 < /dev/null' < /dev/null > /dev/null 2>&1 & "
    "echo 'launched'; "
    "sleep 2; "
    "pgrep -af build_owui.sh")

# 等 5 秒看 log
import time
time.sleep(8)
run("8s 后 - 进程在不在",
    "pgrep -af 'docker build|build_owui.sh' | head -5")
run("8s 后 - log 头",
    "ls -lh /tmp/owbuild.log 2>&1; echo; head -20 /tmp/owbuild.log 2>&1")

ssh.close()
