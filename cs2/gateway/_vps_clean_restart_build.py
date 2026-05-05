"""杀所有 docker build 进程, 干净重启一个."""
import io, sys, time, paramiko
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect("130.94.30.195", username="root", password="Vpn@070809", timeout=30)


def run(label, cmd, timeout=20):
    print(f"\n==== {label} ====")
    _, out, err = ssh.exec_command(cmd, timeout=timeout)
    print(out.read().decode(errors="replace").rstrip())
    e = err.read().decode(errors="replace")
    if e.strip(): print(f"[err] {e.rstrip()}")


run("当前所有 build 进程",
    "pgrep -af 'docker build|build_owui' | head -10")

run("杀全部 docker build + build_owui 进程",
    "pkill -9 -f 'docker build' 2>/dev/null; "
    "pkill -9 -f 'build_owui' 2>/dev/null; "
    "sleep 2; "
    "pgrep -af 'docker build|build_owui' | head -3 || echo '<all killed>'")

# 等 buildkit 后台清理
import time
time.sleep(3)

run("再启一个干净的 build (用 build_owui.sh)",
    "rm -f /tmp/owbuild.log; "
    "setsid bash -c '/tmp/build_owui.sh > /tmp/owbuild.log 2>&1 < /dev/null' < /dev/null > /dev/null 2>&1 & "
    "echo 'launched'; sleep 3; "
    "pgrep -af 'docker build|build_owui' | head -3")

time.sleep(5)
run("8s 后 - 进度",
    "ls -lh /tmp/owbuild.log 2>&1; tail -10 /tmp/owbuild.log 2>&1")

ssh.close()
