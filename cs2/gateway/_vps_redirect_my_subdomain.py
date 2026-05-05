"""改 Apache vhost: my.tejiaapi.com → 301 redirect to https://chat.tejiaapi.com/my."""
import io, sys, time, paramiko
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect("130.94.30.195", username="root", password="Vpn@070809", timeout=30)


def run(label, cmd, timeout=30):
    print(f"\n==== {label} ====")
    _, out, err = ssh.exec_command(cmd, get_pty=True, timeout=timeout)
    print(out.read().decode(errors="replace").rstrip())
    e = err.read().decode(errors="replace")
    if e.strip(): print(f"[err] {e.rstrip()}")


VHOST = "/www/server/panel/vhost/apache/my.tejiaapi.com.conf"
TS = str(int(time.time()))

# 1. 看现 vhost
run("当前 my.tejiaapi.com vhost",
    f"cat {VHOST} 2>&1 | head -50")

# 2. 备份
run("备份",
    f"cp {VHOST} {VHOST}.bak.{TS} && ls {VHOST}.bak.* | tail -3")

ssh.close()
