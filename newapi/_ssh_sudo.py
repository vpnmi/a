import os
import shlex
import sys
import paramiko

host = "81.68.81.201"
user = "ubuntu"
password = os.environ.get("SSHPASS", "")
if not password:
    print("Set SSHPASS", file=sys.stderr)
    sys.exit(1)

remote = " ".join(shlex.quote(a) for a in sys.argv[1:])
if not remote:
    print("usage: remote command args", file=sys.stderr)
    sys.exit(1)

inner = f"printf %s\\\\n {shlex.quote(password)} | sudo -S -p '' {remote}"

ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect(host, 22, user, password, timeout=60)
_, stdout, stderr = ssh.exec_command(inner)
out = stdout.read().decode(errors="replace")
err = stderr.read().decode(errors="replace")
print(out, end="")
print(err, end="", file=sys.stderr)
code = stdout.channel.recv_exit_status()
ssh.close()
sys.exit(code)
