"""找 Cloudflare Worker 源码 + wrangler.toml."""
import io, sys, paramiko
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect("130.94.30.195", username="root", password="Vpn@070809", timeout=30)


def run(label, cmd):
    print(f"\n==== {label} ====", flush=True)
    _, out, err = ssh.exec_command(cmd, get_pty=True, timeout=30)
    print(out.read().decode(errors="replace").rstrip()[:5000])


run("找 wrangler.toml + worker 源码",
    "find /root /opt -name 'wrangler.toml' -o -name 'wrangler.jsonc' 2>/dev/null")

run("找 worker.js / worker.ts / src/index 等",
    "find /root /opt -path '*worker*' -name '*.js' -o -path '*worker*' -name '*.ts' -o -name 'index.js' 2>/dev/null | head -20")

run("最近 wrangler 日志最新一条 (看上次部署的 worker 名)",
    "ls -lt /root/.config/.wrangler/logs/ | head -3; "
    "ls -lt /root/.config/.wrangler/logs/ | head -2 | tail -1 | awk '{print $NF}' | xargs -I{} cat /root/.config/.wrangler/logs/{} 2>&1 | head -40")

# 通常 worker 项目目录有 wrangler.toml + src/
run("看 /root 下的 worker 项目",
    "ls /root/ 2>&1; find /root -maxdepth 4 -name 'wrangler*' 2>/dev/null")

ssh.close()
