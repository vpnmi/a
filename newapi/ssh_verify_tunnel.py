import paramiko

HOST = "81.68.81.201"; USER = "ubuntu"; PASS = "kuibenhui@070809"

cmds = [
    "dig +short api.tejiaapi.com @1.1.1.1",
    "dig +short api.tejiaapi.com @8.8.8.8",
    "dig api.tejiaapi.com @1.1.1.1 +noall +answer",
    "curl -sS -I https://api.tejiaapi.com --max-time 15",
    "curl -sS -o /dev/null -w 'http_code:%{http_code} time:%{time_total}\\n' https://api.tejiaapi.com/v1/models -H 'Authorization: Bearer sk-94_bXjTtyM3Db5uEbQjsiOabbECQOj8iGrCxzHO7Dsg' --max-time 20",
]

c = paramiko.SSHClient(); c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
c.connect(HOST, 22, USER, PASS, timeout=15, allow_agent=False, look_for_keys=False)
for cmd in cmds:
    print(f"\n=== {cmd} ===")
    stdin, stdout, stderr = c.exec_command(cmd, timeout=60, get_pty=True)
    print(stdout.read().decode(errors="ignore").rstrip())
    err = stderr.read().decode(errors="ignore")
    if err.strip(): print("[err]", err.rstrip())
c.close()
