import paramiko

HOST = "81.68.81.201"; USER = "ubuntu"; PASS = "kuibenhui@070809"

cmds = [
    "sudo journalctl -u cloudflared -n 60 --no-pager | tail -50",
    "sudo docker logs --since 5m new-api 2>&1 | tail -80",
]

c = paramiko.SSHClient(); c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
c.connect(HOST, 22, USER, PASS, timeout=15, allow_agent=False, look_for_keys=False)
for cmd in cmds:
    print(f"\n=== {cmd} ===")
    stdin, stdout, stderr = c.exec_command(cmd, timeout=60, get_pty=True)
    print(stdout.read().decode(errors="ignore").rstrip())
c.close()
