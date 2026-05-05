"""部署性能优化:
  1. proxy.py 加 [perf] 内部各阶段耗时日志
  2. upstream.py + newapi.py 全局 httpx client (HTTP/2 + TLS keep-alive)
  3. main.py 启动时预热 TLS 连接
"""
import io, sys, time, paramiko
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect("130.94.30.195", username="root", password="Vpn@070809", timeout=30)
sftp = ssh.open_sftp()


def run(label, cmd, timeout=60):
    print(f"\n==== {label} ====", flush=True)
    _, out, err = ssh.exec_command(cmd, get_pty=True, timeout=timeout)
    print(out.read().decode(errors="replace").rstrip())
    e = err.read().decode(errors="replace").strip()
    if e: print(f"[err] {e}")


LOCAL = "c:/Users/li/Desktop/curosr/cs2/gateway"
files = [
    ("app/main.py",                 "/opt/gateway-tj/app/main.py"),
    ("app/routers/proxy.py",        "/opt/gateway-tj/app/routers/proxy.py"),
    ("app/services/upstream.py",    "/opt/gateway-tj/app/services/upstream.py"),
    ("app/services/newapi.py",      "/opt/gateway-tj/app/services/newapi.py"),
]

print("==== [1/3] SCP + docker cp ====")
for local, remote in files:
    sftp.put(f"{LOCAL}/{local}", remote)
    cont = "aizh-gateway:/app/" + remote.split("/opt/gateway-tj/")[1]
    run(f"  cp {local.split('/')[-1]}", f"docker cp {remote} {cont}")
sftp.close()

# httpx http2 需要 h2 lib (可能没装), 先装
print("\n==== [2/3] 容器内装 h2 (HTTP/2 客户端依赖) ====")
run("pip install h2", "docker exec aizh-gateway pip install h2 2>&1 | tail -5")

print("\n==== [3/3] restart gateway ====")
run("restart", "docker restart aizh-gateway 2>&1")
time.sleep(6)
run("启动日志 (找 prewarming TLS)",
    "docker logs aizh-gateway --tail 25 2>&1 | tail -20")

ssh.close()
print("""
==== ✅ 部署完成 ====
立即重跑 benchmark:
  python _vps_benchmark_2026-04-27_paths.py
应该看到:
  1. perf 日志显示 quota/forward 各阶段毫秒数
  2. forward 时间应该比之前少 200-1500ms (TLS 复用)
  3. 第一次 cold call 仍可能慢 (prewarm 在后台跑, 可能没赶上)
""")
