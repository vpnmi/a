import paramiko, sys

HOST = "81.68.81.201"
PORT = 22
USER = "ubuntu"
PASS = "kuibenhui@070809"

client = paramiko.SSHClient()
client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
try:
    client.connect(HOST, port=PORT, username=USER, password=PASS, timeout=15, allow_agent=False, look_for_keys=False)
    print("[OK] SSH connected as", USER)
    for cmd in [
        "whoami",
        "uname -a",
        "lsb_release -a 2>/dev/null || cat /etc/os-release",
        "which cloudflared || echo 'cloudflared NOT installed'",
        "sudo -n true 2>&1 || echo 'NEED PASSWORD for sudo'",
        "docker ps 2>&1 | head -5",
    ]:
        print(f"\n$ {cmd}")
        stdin, stdout, stderr = client.exec_command(cmd, timeout=20)
        out = stdout.read().decode(errors='ignore')
        err = stderr.read().decode(errors='ignore')
        if out: print(out.rstrip())
        if err: print("[stderr]", err.rstrip())
finally:
    client.close()
