"""Deploy API Keys feature (sk-webapi-xxx OpenAI 兼容入口) to VPS.
6 changed files: models.py + 2 routers + app.py + tokens.html + new keys.py
"""
import paramiko, time

VPS_HOST = "130.94.30.195"
VPS_USER = "root"
VPS_PASS = "Vpn@070809"

FILES = [
    (r"c:\Users\li\Desktop\curosr\cs2\token_manager\models.py",            "/opt/token-manager/models.py"),
    (r"c:\Users\li\Desktop\curosr\cs2\token_manager\app.py",                "/opt/token-manager/app.py"),
    (r"c:\Users\li\Desktop\curosr\cs2\token_manager\routers\proxy.py",      "/opt/token-manager/routers/proxy.py"),
    (r"c:\Users\li\Desktop\curosr\cs2\token_manager\routers\keys.py",       "/opt/token-manager/routers/keys.py"),
    (r"c:\Users\li\Desktop\curosr\cs2\token_manager\templates\tokens.html", "/opt/token-manager/templates/tokens.html"),
]

ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect(VPS_HOST, username=VPS_USER, password=VPS_PASS, timeout=30)
ssh.get_transport().set_keepalive(15)
sftp = ssh.open_sftp()

print("=== upload 5 files ===")
for lp, rp in FILES:
    sftp.put(lp, rp)
    print(f"  {lp} -> {rp}")
sftp.close()

def run(cmd, label=None, timeout=600):
    print(f"\n>>> {label or cmd[:80]}")
    _, stdout, stderr = ssh.exec_command(cmd, timeout=timeout)
    print(stdout.read().decode(errors='ignore').rstrip())
    e = stderr.read().decode(errors='ignore').strip()
    if e: print("STDERR:", e)

# rebuild + stop+rm+run (image-level changes need rebuild)
run("cd /opt/token-manager && docker build -t aizh-token-manager:v3 . 2>&1 | tail -10", "rebuild aizh-token-manager:v3", timeout=900)
run("docker stop aizh-token-manager 2>&1 || true", "stop")
run("docker rm aizh-token-manager 2>&1 || true", "rm")
run(
    "docker run -d --name aizh-token-manager "
    "--network aizhenghe-net "
    "-p 127.0.0.1:5010:5010 "
    "-v /opt/token-manager/data:/app/data "
    "-v /opt/webtoapi/.env:/srv/webtoapi.env "
    "-v /opt/webtoapi/data:/srv/chat2api_data "
    "-e CHAT2API_BASE_URL=http://aizh-chat2api:5005 "
    "-e CS2_ADMIN_SECRET=cs2_shared_key_change_me "
    "-e CHAT2API_ENV_PATH=/srv/webtoapi.env "
    "-e CHAT2API_DATA_DIR=/srv/chat2api_data "
    "-e DISABLE_CS2_AUTH=true "
    "-e PUBLIC_NEWAPI_BASE=https://api.tejiaapi.com "
    "-e PUBLIC_WEBAPI_BASE=https://webapi.tejiaapi.com "
    "-e GEMINI_API_URL=http://gemini-api:6100 "
    "--restart unless-stopped "
    "aizh-token-manager:v3",
    "run new container"
)
time.sleep(6)

# verify
run("docker logs --tail 8 aizh-token-manager 2>&1 | tail -10", "logs (no errors expected)")
run(
    "docker exec aizh-token-manager python3 -c '"
    "from database import SessionLocal; from models import ApiKey; "
    "db=SessionLocal(); rows=db.query(ApiKey).all(); "
    "print(f\"ApiKey table OK, rows={len(rows)}\")'",
    "verify ApiKey table created"
)
run(
    "docker exec aizh-token-manager python3 -c '"
    "import httpx; r=httpx.get(\"http://127.0.0.1:5010/api/keys\", timeout=5); "
    "print(\"GET /api/keys:\",r.status_code,r.text[:200])'",
    "GET /api/keys works"
)
run(
    "docker exec aizh-token-manager python3 -c '"
    "import httpx; r=httpx.post(\"http://127.0.0.1:5010/v1/chat/completions\", "
    "json={\"model\":\"gpt-4o\",\"messages\":[]}, timeout=5); "
    "print(\"unauth /v1 →\", r.status_code, r.text[:200])'",
    "/v1/* without Bearer → expect 401"
)

ssh.close()
print("\n=== done ===")
print("用户: 硬刷 https://webapi.tejiaapi.com/tokens, 顶部应该看到 'API 接出' 区块.")
