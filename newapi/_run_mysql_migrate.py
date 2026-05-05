import os
import shlex
import paramiko

SSH_PASS = os.environ["SSHPASS"]
LOCAL_SH = os.path.join(os.path.dirname(__file__), "_mysql_migrate_remote.sh")

with open(LOCAL_SH, "rb") as f:
    body = f.read()

ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect("81.68.81.201", 22, "ubuntu", SSH_PASS, timeout=120)

sftp = ssh.open_sftp()
with sftp.file("/tmp/migrate_mysql.sh", "wb") as rf:
    rf.write(body)
sftp.chmod("/tmp/migrate_mysql.sh", 0o755)
sftp.close()

inner = "bash /tmp/migrate_mysql.sh"
cmd = f"printf '%s\\n' {shlex.quote(SSH_PASS)} | sudo -S -p '' {inner}"
_, stdout, stderr = ssh.exec_command(cmd, timeout=1800)
out = stdout.read().decode(errors="replace")
err = stderr.read().decode(errors="replace")
code = stdout.channel.recv_exit_status()
print(out)
if err.strip():
    print("STDERR:", err[:4000])
print("exit_code:", code)
ssh.close()
raise SystemExit(code)
