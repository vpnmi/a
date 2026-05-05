import os
import shlex
import paramiko

p = os.environ["SSHPASS"]
ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect("81.68.81.201", 22, "ubuntu", p, timeout=60)

inner = """
set -e
test -d /data/mysql/aiapi
rm -rf /www/server/data.bak_datadisk
df -h /
echo DONE_RM
"""
cmd = f"printf '%s\\n' {shlex.quote(p)} | sudo -S -p '' bash -lc {shlex.quote(inner.strip())}"
_, o, e = ssh.exec_command(cmd, timeout=600)
print(o.read().decode(errors="replace"))
print(e.read().decode(errors="replace"))
print("code", o.channel.recv_exit_status())
ssh.close()
