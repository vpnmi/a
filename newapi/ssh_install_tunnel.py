import paramiko

HOST = "81.68.81.201"
USER = "ubuntu"
PASS = "kuibenhui@070809"
TOKEN = "eyJhIjoiY2RjZmJmMDMxODU1N2Q4NDlkYjYzMDYzYTU2OTgwYjIiLCJ0IjoiOTE3MmEwZTMtOTUzOS00ZjBlLWI2NmYtOWI1ZWE2NTliOTU1IiwicyI6IlltSm1NRGd4TVdRdE5EQXlOUzAwTTJJekxUazNNMk10TnpjNVlUTXhNakZsTm1ZMyJ9"

cmds = [
    f"sudo cloudflared service install {TOKEN}",
    "sudo systemctl daemon-reload",
    "sudo systemctl enable --now cloudflared",
    "sleep 4 && sudo systemctl status cloudflared --no-pager -l | head -30",
    "sudo journalctl -u cloudflared -n 40 --no-pager",
    "ss -tnp | grep cloudflared || true",
]

c = paramiko.SSHClient()
c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
c.connect(HOST, 22, USER, PASS, timeout=15, allow_agent=False, look_for_keys=False)
for cmd in cmds:
    print(f"\n=== {cmd[:80]}{'...' if len(cmd)>80 else ''} ===")
    stdin, stdout, stderr = c.exec_command(cmd, timeout=120, get_pty=True)
    out = stdout.read().decode(errors="ignore")
    err = stderr.read().decode(errors="ignore")
    if out:
        print(out.rstrip())
    if err.strip():
        print("[stderr]", err.rstrip())
c.close()
print("\n=== DONE ===")
