"""patch VPS Dockerfile 加 NODE_OPTIONS 4GB heap, 重启 build."""
import io, sys, time, paramiko
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect("130.94.30.195", username="root", password="Vpn@070809", timeout=30)


def run(label, cmd, timeout=60):
    print(f"\n==== {label} ====")
    _, out, err = ssh.exec_command(cmd, timeout=timeout)
    print(out.read().decode(errors="replace").rstrip())
    e = err.read().decode(errors="replace")
    if e.strip(): print(f"[err] {e.rstrip()}")


# 1. 看当前 Dockerfile L30-32
run("当前 Dockerfile L30-32",
    "sed -n '30,32p' /opt/owbuild/Dockerfile")

# 2. 取消注释 NODE_OPTIONS, 改 4096 → 6144 (8GB VPS 留 2GB 给 OS)
run("uncomment NODE_OPTIONS 改 6144",
    "sed -i 's|^# ENV NODE_OPTIONS=\"--max-old-space-size=4096\"|ENV NODE_OPTIONS=\"--max-old-space-size=6144\"|' /opt/owbuild/Dockerfile && "
    "sed -n '30,32p' /opt/owbuild/Dockerfile")

# 3. 清旧 build cache (避免缓存的 build 7/7 OOM 直接复用)
# 实际不需要清, docker 会重新 npm run build 因为 ENV 改了 (cache key 变)

# 4. 看老 build 进程是否还活
run("旧 build 进程", "pgrep -af 'docker build' || echo '<no build process>'")

# 5. 启新 build (后台)
run("启新 build",
    "rm -f /tmp/owbuild.log; "
    "cd /opt/owbuild && setsid bash -c '"
    "docker build --build-arg USE_SLIM=true --build-arg BUILD_HASH=tj-v1 -t openwebui-tj:v1 . 2>&1; "
    "echo BUILD_EXIT=$?' "
    "> /tmp/owbuild.log 2>&1 < /dev/null & echo 'launched'; sleep 3; "
    "pgrep -af 'docker build' | head -3")

run("3s 后 - log 头",
    "ls -lh /tmp/owbuild.log; head -10 /tmp/owbuild.log")

print("\n[+] 新 build 启动. 我用 polling 监听.", flush=True)
ssh.close()
