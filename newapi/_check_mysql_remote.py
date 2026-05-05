import os
import shlex
import paramiko

p = os.environ["SSHPASS"]
ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect("81.68.81.201", 22, "ubuntu", p, timeout=60)

def run(x):
    c = f"printf '%s\\n' {shlex.quote(p)} | sudo -S -p '' bash -lc {shlex.quote(x)}"
    _, o, e = ssh.exec_command(c)
    return o.read().decode(errors="replace") + e.read().decode(errors="replace")

print(
    run(
        "systemctl is-active mysqld; echo ---; grep -E '^datadir|^socket|^innodb|^slow-query' /etc/my.cnf; echo ---; du -sh /data/mysql /www/server/data 2>/dev/null"
    )
)
ssh.close()
