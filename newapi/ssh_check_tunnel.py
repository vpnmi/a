import paramiko

HOST = "81.68.81.201"
USER = "ubuntu"
PASS = "kuibenhui@070809"

cmds = [
    "systemctl is-active cloudflared || true",
    "systemctl status cloudflared --no-pager -l | head -50",
    "journalctl -u cloudflared -n 50 --no-pager",
    "curl -sS -o /dev/null -w 'local_newapi_http:%{http_code}\\n' http://127.0.0.1:3000/",
]

c = paramiko.SSHClient()
c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
c.connect(HOST, 22, USER, PASS, timeout=15, allow_agent=False, look_for_keys=False)
for cmd in cmds:
    print(f"\n=== {cmd} ===")
    stdin, stdout, stderr = c.exec_command(cmd, timeout=60, get_pty=True)
    out = stdout.read().decode(errors="ignore")
    err = stderr.read().decode(errors="ignore")
    if out:
        print(out.rstrip())
    if err.strip():
        print("[stderr]", err.rstrip())
c.close()
