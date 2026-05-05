"""重启 build (上次 npm ci 网络抖动). 在 VPS 后台跑."""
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


# 杀任何还在跑的旧 build (如果有)
run("杀旧 build (如有)",
    "pkill -f 'docker build.*openwebui-tj' 2>/dev/null; "
    "pgrep -af 'docker build' || echo '<none>'")

# 启新 build, setsid 完全脱离
run("启新 build",
    "rm -f /tmp/owbuild.log; "
    "cd /opt/owbuild && setsid bash -c '"
    "docker build --build-arg USE_SLIM=true --build-arg BUILD_HASH=tj-v1 -t openwebui-tj:v1 . 2>&1; "
    "echo BUILD_EXIT=$?' "
    "> /tmp/owbuild.log 2>&1 < /dev/null & disown; echo 'launched'", timeout=10)

# 等 5 秒
import time
time.sleep(5)

run("5s 后 - 进程",
    "pgrep -af 'docker build' | head -3")
run("5s 后 - log 头",
    "ls -lh /tmp/owbuild.log 2>&1; head -10 /tmp/owbuild.log 2>&1")

print("\n[+] 新 build 启动. 用 polling 监听.", flush=True)
ssh.close()
