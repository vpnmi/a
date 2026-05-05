"""SCP 我们改的 2 个 svelte 文件覆盖 VPS 的 fresh clone, 然后 VPS docker build."""
import io, sys, time, paramiko
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect("130.94.30.195", username="root", password="Vpn@070809", timeout=30)
ssh.get_transport().set_keepalive(15)
sftp = ssh.open_sftp()

LOCAL_OW = "c:/Users/li/Desktop/curosr/cs2/open-webui"
REMOTE_OW = "/opt/owbuild"
CHANGES = [
    "src/routes/auth/+page.svelte",
    "src/lib/components/layout/Sidebar/UserMenu.svelte",
]


def run(label, cmd, timeout=300):
    print(f"\n==== {label} ====", flush=True)
    print(f"$ {cmd[:280]}{'...' if len(cmd) > 280 else ''}", flush=True)
    _, out, err = ssh.exec_command(cmd, get_pty=True, timeout=timeout)
    o = out.read().decode(errors="replace")
    e = err.read().decode(errors="replace")
    if o.strip(): print(o.rstrip())
    if e.strip(): print(f"[stderr] {e.rstrip()}")
    return o, e


# ---- 1. SCP 我们的改动 ----
for f in CHANGES:
    local = f"{LOCAL_OW}/{f}"
    remote = f"{REMOTE_OW}/{f}"
    import os
    sz = os.path.getsize(local)
    print(f"\n[+] SCP {f} ({sz} bytes)", flush=True)
    sftp.put(local, remote)
    print(f"    OK", flush=True)

sftp.close()

# ---- 2. 验证改动确实落到 VPS 上 ----
run("验证 - auth/+page.svelte 含'用激活码注册'",
    f"grep -c '用激活码注册' {REMOTE_OW}/src/routes/auth/+page.svelte")
run("验证 - UserMenu.svelte 含 'my.tejiaapi.com'",
    f"grep -c 'my.tejiaapi.com' {REMOTE_OW}/src/lib/components/layout/Sidebar/UserMenu.svelte")

print("\n[+] 改动到位. 开始 VPS docker build (后台跑, ~15-30 分钟).", flush=True)
print("[+] build 命令: cd /opt/owbuild && docker build --build-arg USE_SLIM=true --build-arg BUILD_HASH=tj-v1 -t openwebui-tj:v1 . 2>&1 | tee /tmp/owbuild.log", flush=True)
print("[+] 启动 build (nohup 后台)...", flush=True)

# 后台启动 build
run("启动 build (后台)",
    "cd /opt/owbuild && nohup bash -c "
    "'docker build --build-arg USE_SLIM=true --build-arg BUILD_HASH=tj-v1 -t openwebui-tj:v1 . 2>&1' "
    "> /tmp/owbuild.log 2>&1 & echo $!")

# 等 5 秒看是不是真的起来
import time
time.sleep(5)
run("看 build 进程",
    "ps aux | grep -E 'docker build|buildx' | grep -v grep | head -3")
run("log 头几行",
    "head -10 /tmp/owbuild.log")

print("\n[+] Build 在 VPS 后台跑. 监控命令:", flush=True)
print("    ssh root@130.94.30.195 'tail -f /tmp/owbuild.log'", flush=True)
print("[+] 我会用单独脚本 polling 状态.", flush=True)

ssh.close()
