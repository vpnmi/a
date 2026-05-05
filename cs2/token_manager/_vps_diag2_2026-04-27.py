"""Test if VPS can reach chatgpt.com directly (decides repair direction)."""
import paramiko
ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect("130.94.30.195", username="root", password="Vpn@070809", timeout=30)

def run(cmd, label=None):
    print(f"\n========== {label or cmd[:60]} ==========")
    _, stdout, _ = ssh.exec_command(cmd, timeout=40)
    print(stdout.read().decode(errors="ignore").rstrip())

# 1. Direct curl from host → chatgpt.com (no token, just see if Cloudflare passes us)
run("curl -sS -o /dev/null -w 'host→chatgpt.com /api/auth/session  HTTP=%{http_code}  total=%{time_total}s\\n' --max-time 12 https://chatgpt.com/api/auth/session", "host curl chatgpt.com")
run("curl -sS -o /dev/null -w 'host→chatgpt.com /backend-api/me  HTTP=%{http_code}  total=%{time_total}s\\n' --max-time 12 -H 'Authorization: Bearer fake' https://chatgpt.com/backend-api/me", "host curl backend-api/me")

# 2. From inside the token-manager container
run("docker exec aizh-token-manager python3 -c 'import httpx; r=httpx.get(\"https://chatgpt.com/api/auth/session\", timeout=12.0); print(\"status=\",r.status_code, \"len=\", len(r.text)); print(r.text[:300])' 2>&1", "container python httpx → chatgpt.com")

# 3. ChatGPT current backend-api/me probe (with fake Bearer to see if it returns 401 or Cloudflare HTML)
run("docker exec aizh-token-manager python3 -c 'import httpx; r=httpx.get(\"https://chatgpt.com/backend-api/me\", headers={\"Authorization\":\"Bearer fakeToken\"}, timeout=12.0); print(\"status=\",r.status_code); print(r.text[:300])' 2>&1", "container probe backend-api/me with fake token")

ssh.close()
