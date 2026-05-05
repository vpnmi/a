"""在 VPS git clone open-webui (浅克隆) 准备 build."""
import io, sys, paramiko
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect("130.94.30.195", username="root", password="Vpn@070809", timeout=30)
ssh.get_transport().set_keepalive(15)


def run(label, cmd, timeout=300):
    print(f"\n==== {label} ====", flush=True)
    print(f"$ {cmd[:280]}{'...' if len(cmd) > 280 else ''}", flush=True)
    _, out, err = ssh.exec_command(cmd, get_pty=True, timeout=timeout)
    o = out.read().decode(errors="replace")
    e = err.read().decode(errors="replace")
    if o.strip(): print(o.rstrip())
    if e.strip(): print(f"[stderr] {e.rstrip()}")
    return o, e


# 检查是否已存在
out, _ = run("检查 /opt/owbuild 是否已存在",
    "ls -la /opt/owbuild 2>&1 | head -5")

if "No such file" in out or "cannot access" in out:
    run("git clone open-webui (浅克隆 main)",
        "git clone --depth=1 https://github.com/open-webui/open-webui.git /opt/owbuild 2>&1 | tail -5",
        timeout=300)
else:
    print("[!] /opt/owbuild 已存在, 跳过 clone", flush=True)
    run("更新 (git pull)",
        "cd /opt/owbuild && git fetch --depth=1 origin main 2>&1 | tail -3 && git reset --hard origin/main 2>&1 | tail -3")

run("查 OpenWebUI 版本",
    "head -5 /opt/owbuild/package.json")

run("查源码大小",
    "du -sh /opt/owbuild --exclude=.git 2>&1")

print("\n[+] OpenWebUI 源码就位. 下一步: SCP 我们的 svelte 改动 + docker build.", flush=True)

ssh.close()
