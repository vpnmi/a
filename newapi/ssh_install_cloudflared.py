import paramiko

HOST = "81.68.81.201"; PORT = 22; USER = "ubuntu"; PASS = "kuibenhui@070809"

client = paramiko.SSHClient()
client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
client.connect(HOST, port=PORT, username=USER, password=PASS, timeout=15, allow_agent=False, look_for_keys=False)

cmds = [
    ("Check NewAPI port 3000", "sudo ss -tlnp | grep :3000 || echo 'port 3000 NOT listening'"),
    ("Check Docker containers", "sudo docker ps --format 'table {{.Names}}\t{{.Ports}}\t{{.Status}}'"),
    ("Test NewAPI locally on server", "curl -s -o /dev/null -w 'HTTP %{http_code}\\n' http://localhost:3000/"),
    ("Download cloudflared deb", "cd /tmp && wget -q https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-amd64.deb && ls -lh cloudflared-linux-amd64.deb"),
    ("Install cloudflared", "sudo dpkg -i /tmp/cloudflared-linux-amd64.deb"),
    ("Verify cloudflared", "cloudflared --version"),
]

for desc, cmd in cmds:
    print(f"\n=== {desc} ===")
    print(f"$ {cmd}")
    stdin, stdout, stderr = client.exec_command(cmd, timeout=120, get_pty=True)
    out = stdout.read().decode(errors='ignore')
    err = stderr.read().decode(errors='ignore')
    if out: print(out.rstrip())
    if err: print("[stderr]", err.rstrip())

client.close()
print("\n=== DONE ===")
