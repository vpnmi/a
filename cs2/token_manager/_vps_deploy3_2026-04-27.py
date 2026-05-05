"""Sync per-token proxy changes to VPS:
  - Upload 6 changed files (3 chat2api + 3 token-manager)
  - Rebuild aizh-chat2api + aizh-token-manager images
  - stop+rm+run both containers (restart 不刷镜像层)
  - Verify X-Proxy-Url header still works on VPS
"""
import paramiko, time

VPS_HOST = "130.94.30.195"
VPS_USER = "root"
VPS_PASS = "Vpn@070809"

FILES = [
    (r"c:\Users\li\Desktop\curosr\cs2\webtoapi\chatgpt\ChatService.py", "/opt/webtoapi/chatgpt/ChatService.py"),
    (r"c:\Users\li\Desktop\curosr\cs2\webtoapi\api\chat2api.py",         "/opt/webtoapi/api/chat2api.py"),
    (r"c:\Users\li\Desktop\curosr\cs2\webtoapi\api\native_image.py",     "/opt/webtoapi/api/native_image.py"),
    (r"c:\Users\li\Desktop\curosr\cs2\token_manager\services\health.py",  "/opt/token-manager/services/health.py"),
    (r"c:\Users\li\Desktop\curosr\cs2\token_manager\routers\tokens.py",   "/opt/token-manager/routers/tokens.py"),
    (r"c:\Users\li\Desktop\curosr\cs2\token_manager\routers\proxy.py",    "/opt/token-manager/routers/proxy.py"),
]

ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect(VPS_HOST, username=VPS_USER, password=VPS_PASS, timeout=30)
ssh.get_transport().set_keepalive(15)
sftp = ssh.open_sftp()

def run(cmd, label=None, timeout=600):
    print(f"\n>>> {label or cmd[:80]}")
    _, stdout, stderr = ssh.exec_command(cmd, timeout=timeout)
    o = stdout.read().decode(errors="ignore"); e = stderr.read().decode(errors="ignore")
    if o: print(o.rstrip())
    if e.strip(): print("STDERR:", e.rstrip())
    return stdout.channel.recv_exit_status()

# Step 1: upload files
print("=== upload 6 changed files ===")
for lp, rp in FILES:
    sftp.put(lp, rp)
    print(f"  {lp} -> {rp}")
sftp.close()

# Step 2: rebuild both images on VPS
run("cd /opt/webtoapi && docker build -t aizh-chat2api:local . 2>&1 | tail -10", "rebuild chat2api", timeout=900)
run("cd /opt/token-manager && docker build -t aizh-token-manager:v2 . 2>&1 | tail -10", "rebuild token-manager", timeout=900)

# Step 3: stop + rm + run (restart 不刷镜像层)
run("docker stop aizh-chat2api aizh-token-manager 2>&1 || true", "stop both")
run("docker rm aizh-chat2api aizh-token-manager 2>&1 || true", "rm both")

run(
    "docker run -d --name aizh-chat2api "
    "--network aizhenghe-net "
    "-v /opt/webtoapi/.env:/app/.env:ro "
    "-v /opt/webtoapi/data:/app/data "
    "--restart unless-stopped "
    "aizh-chat2api:local",
    "run aizh-chat2api"
)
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
    "-e GEMINI_API_URL=http://gemini-api:6100 "
    "--restart unless-stopped "
    "aizh-token-manager:v2",
    "run aizh-token-manager"
)

print("\n=== waiting 6s ===")
time.sleep(6)

# Step 4: verify code is in container
run("docker exec aizh-chat2api python -c 'import inspect; from chatgpt.ChatService import ChatService; src=inspect.getsource(ChatService.__init__); print(\"override_proxy_url\" in src)'",
    "verify ChatService has override_proxy_url")

# Step 5: end-to-end X-Proxy-Url test
run(
    "docker exec aizh-token-manager python3 -c '"
    "import httpx; "
    "r=httpx.post(\"http://aizh-chat2api:5005/v1/chat/completions\", "
    "headers={\"Authorization\":\"Bearer fake-token-VPS-A\",\"Content-Type\":\"application/json\",\"X-Proxy-Url\":\"http://VPS-MARKER-PROXY:9999\"}, "
    "json={\"model\":\"gpt-4o\",\"messages\":[{\"role\":\"user\",\"content\":\"hi\"}],\"stream\":False,\"max_tokens\":3}, "
    "timeout=30.0); print(\"status=\",r.status_code)' 2>&1",
    "send fake req with X-Proxy-Url=VPS-MARKER-PROXY"
)
time.sleep(2)
run("docker logs --since 8s aizh-chat2api 2>&1 | grep -E 'fake-token-VPS-A|VPS-MARKER-PROXY|Request proxy|Request token' | head -10",
    "chat2api logs should show: token=fake-token-VPS-A AND proxy=http://VPS-MARKER-PROXY:9999"
)

ssh.close()
print("\n=== done ===")
