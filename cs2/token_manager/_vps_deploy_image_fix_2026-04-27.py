"""Deploy GPT image-fix:
  - chat2api: _cache_url 用 FILE_HOST env
  - chat2api .env: 加 FILE_HOST=https://webapi.tejiaapi.com
  - token-manager: /v1/files/cache/{tok} 无鉴权代理
"""
import paramiko, time

VPS_HOST = "130.94.30.195"
VPS_USER = "root"
VPS_PASS = "Vpn@070809"

ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect(VPS_HOST, username=VPS_USER, password=VPS_PASS, timeout=30)
ssh.get_transport().set_keepalive(15)
sftp = ssh.open_sftp()

# 1. upload changed files
files = [
    (r"c:\Users\li\Desktop\curosr\cs2\webtoapi\api\chat2api.py",        "/opt/webtoapi/api/chat2api.py"),
    (r"c:\Users\li\Desktop\curosr\cs2\token_manager\routers\proxy.py",   "/opt/token-manager/routers/proxy.py"),
]
for lp, rp in files:
    sftp.put(lp, rp)
    print(f"[OK] {lp} -> {rp}")

# 2. patch /opt/webtoapi/.env on VPS to add FILE_HOST
env_content = """CHATGPT_BASE_URL=https://chatgpt.com
FILE_HOST=https://webapi.tejiaapi.com
PROXY_URL=http://urhbqeio:399xmb4blfbt@82.22.69.218:7425
AUTHORIZATION=sk-chat2api-001
SCHEDULED_REFRESH=true
RANDOM_TOKEN=true
RETRY_TIMES=1
HISTORY_DISABLED=false
ENABLE_LIMIT=true
OAI_LANGUAGE=zh-CN
"""
with sftp.open("/opt/webtoapi/.env", "w") as f:
    f.write(env_content)
print("[OK] /opt/webtoapi/.env updated with FILE_HOST")
sftp.close()

def run(cmd, label=None, timeout=600):
    print(f"\n>>> {label or cmd[:80]}")
    _, stdout, stderr = ssh.exec_command(cmd, timeout=timeout)
    print(stdout.read().decode(errors='ignore').rstrip())
    e = stderr.read().decode(errors='ignore').strip()
    if e: print("STDERR:", e)

# 3. rebuild & restart both
run("cd /opt/webtoapi && docker build -t aizh-chat2api:local . 2>&1 | tail -6", "rebuild chat2api")
run("cd /opt/token-manager && docker build -t aizh-token-manager:v3 . 2>&1 | tail -6", "rebuild token-manager")

run("docker stop aizh-chat2api aizh-token-manager 2>&1 || true", "stop both")
run("docker rm aizh-chat2api aizh-token-manager 2>&1 || true", "rm both")

run(
    "docker run -d --name aizh-chat2api --network aizhenghe-net "
    "-v /opt/webtoapi/.env:/app/.env:ro -v /opt/webtoapi/data:/app/data "
    "--restart unless-stopped aizh-chat2api:local",
    "run chat2api"
)
run(
    "docker run -d --name aizh-token-manager --network aizhenghe-net "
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
    "--restart unless-stopped aizh-token-manager:v3",
    "run token-manager"
)
time.sleep(6)

# 4. verify
run("docker logs --tail 5 aizh-chat2api 2>&1 | grep -E 'FILE_HOST|Uvicorn'",
    "chat2api 启动: FILE_HOST 应该显示 https://webapi.tejiaapi.com")
run("docker exec aizh-token-manager python3 -c 'import httpx; r=httpx.get(\"http://127.0.0.1:5010/v1/files/cache/nonexistent_tok\", timeout=5); print(\"unauth /v1/files/cache 应 200/404 (不要 401):\", r.status_code, r.text[:120])'",
    "/v1/files/cache 不鉴权 + 反代到 chat2api 工作")

ssh.close()
print("\n=== done ===")
print("用户: 重新发一条 GPT 画图请求, 浏览器图片应该出来了 (URL 是 https://webapi.tejiaapi.com/v1/files/cache/xxx)")
