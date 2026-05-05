"""End-to-end verify: real chat2api → chatgpt.com via proxy."""
import paramiko
ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect("130.94.30.195", username="root", password="Vpn@070809", timeout=30)

def run(cmd, label=None):
    print(f"\n>>> {label or cmd[:80]}")
    _, stdout, stderr = ssh.exec_command(cmd, timeout=60)
    print(stdout.read().decode(errors="ignore").rstrip())
    e = stderr.read().decode(errors="ignore").strip()
    if e: print("STDERR:", e)

# Install curl in chat2api container, test proxy → chatgpt
run("docker exec aizh-chat2api sh -c 'apt-get install -y curl >/dev/null 2>&1; which curl'", "ensure curl in chat2api")
run(
    "docker exec aizh-chat2api curl -sS -o /dev/null -w 'via container proxy → chatgpt.com /api/auth/session  HTTP=%{http_code}  total=%{time_total}s  remote_ip=%{remote_ip}\\n' "
    "--max-time 25 -x http://urhbqeio:399xmb4blfbt@82.22.69.218:7425 "
    "https://chatgpt.com/api/auth/session",
    "PROXY TEST: chat2api → chatgpt.com via proxy"
)
# Compare: same call WITHOUT proxy from container (should still 403 = baseline confirm IP block)
run(
    "docker exec aizh-chat2api curl -sS -o /dev/null -w 'NO proxy → chatgpt.com  HTTP=%{http_code}  total=%{time_total}s  remote_ip=%{remote_ip}\\n' "
    "--max-time 15 https://chatgpt.com/api/auth/session",
    "BASELINE: chat2api → chatgpt.com without proxy (expect 403)"
)
# E2E: full token-manager → chat2api → chatgpt path with a fake token
run(
    "docker exec aizh-token-manager python3 -c '"
    "import httpx,os; "
    "url=os.environ[\"CHAT2API_BASE_URL\"]+\"/v1/chat/completions\"; "
    "r=httpx.post(url, headers={\"Authorization\":\"Bearer fake-bad-token\",\"Content-Type\":\"application/json\"}, "
    "json={\"model\":\"gpt-4o-mini\",\"messages\":[{\"role\":\"user\",\"content\":\"hi\"}],\"stream\":False,\"max_tokens\":5}, "
    "timeout=30.0); "
    "print(\"E2E with fake token →\",r.status_code); print(r.text[:400])'",
    "E2E test: token-manager → chat2api → chatgpt with fake token (should reach chatgpt + return 401)"
)
ssh.close()
