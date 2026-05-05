import os
import shlex
import paramiko

p = os.environ["SSHPASS"]
ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect("81.68.81.201", 22, "ubuntu", p, timeout=60)

inner = """
set -e
systemctl is-active mysqld | grep -q active
test -d /www/server/data && test -d /data/mysql/aiapi
if [ -f /www/server/data/ibdata1 ]; then
  mv /www/server/data /www/server/data.bak_datadisk
  mkdir -p /www/server/data
  chown mysql:mysql /www/server/data
  chmod 711 /www/server/data
  echo RENAMED_OLD_DATA
fi
df -h / /data
"""
cmd = f"printf '%s\\n' {shlex.quote(p)} | sudo -S -p '' bash -lc {shlex.quote(inner.strip())}"
_, o, e = ssh.exec_command(cmd, timeout=120)
print(o.read().decode(errors="replace"))
print(e.read().decode(errors="replace"))
print("code", o.channel.recv_exit_status())
ssh.close()
