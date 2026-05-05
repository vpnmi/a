"""Deploy chat2api (webtoapi) + new token-manager to VPS with proxy.

Plan:
 1. SFTP upload c:/Users/li/Desktop/curosr/cs2/webtoapi/    -> /opt/webtoapi/
 2. SFTP upload c:/Users/li/Desktop/curosr/cs2/token_manager/ -> /opt/token-manager/
    (skip data/, __pycache__/, test*.txt, *.log, *.db -- keep server side data clean)
 3. Write /opt/webtoapi/.env with proxy URL
 4. Backup current aizh-token-manager /app/data (just in case)
 5. docker build both images
 6. Stop+remove old aizh-token-manager; create chat2api + new token-manager
 7. Verify health-check from token-manager → chat2api
"""
import os, posixpath, paramiko, sys, time

VPS_HOST = "130.94.30.195"
VPS_USER = "root"
VPS_PASS = "Vpn@070809"

LOCAL_WEBTOAPI = r"c:\Users\li\Desktop\curosr\cs2\webtoapi"
LOCAL_TOKENMGR = r"c:\Users\li\Desktop\curosr\cs2\token_manager"

REMOTE_WEBTOAPI = "/opt/webtoapi"
REMOTE_TOKENMGR = "/opt/token-manager"

PROXY_URL = "http://urhbqeio:399xmb4blfbt@82.22.69.218:7425"

# Files / dirs to skip during upload
SKIP_DIRS = {"__pycache__", "data", ".git", ".venv", "venv", "node_modules"}
SKIP_PATTERNS = (".pyc", ".log", ".db")
SKIP_FILES = {"test_result.txt", "test2.txt", "test3.txt", "error_token.txt"}

ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect(VPS_HOST, username=VPS_USER, password=VPS_PASS, timeout=30)
sftp = ssh.open_sftp()

def run(cmd, label=None, must_succeed=True):
    print(f"\n>>> {label or cmd[:80]}")
    _, stdout, stderr = ssh.exec_command(cmd, timeout=600)
    out = stdout.read().decode(errors="ignore")
    err = stderr.read().decode(errors="ignore")
    if out: print(out.rstrip())
    if err.strip(): print("STDERR:", err.rstrip())
    code = stdout.channel.recv_exit_status()
    if must_succeed and code != 0:
        print(f"!!! exit={code}")
    return code, out, err

def ensure_remote_dir(remote_dir):
    parts = remote_dir.strip("/").split("/")
    cur = ""
    for p in parts:
        cur = cur + "/" + p
        try:
            sftp.stat(cur)
        except FileNotFoundError:
            sftp.mkdir(cur)

def upload_tree(local_root, remote_root):
    print(f"\n=== UPLOAD {local_root} → {remote_root} ===")
    ensure_remote_dir(remote_root)
    count = 0
    for dirpath, dirnames, filenames in os.walk(local_root):
        # mutate dirnames in place to skip
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        rel = os.path.relpath(dirpath, local_root).replace("\\", "/")
        rdir = remote_root if rel == "." else posixpath.join(remote_root, rel)
        if rel != ".":
            ensure_remote_dir(rdir)
        for fn in filenames:
            if fn in SKIP_FILES: continue
            if any(fn.endswith(s) for s in SKIP_PATTERNS): continue
            lp = os.path.join(dirpath, fn)
            rp = posixpath.join(rdir, fn)
            sftp.put(lp, rp)
            count += 1
    print(f"  uploaded {count} files")

# Step 1: pre-clean remote dirs (overwrite mode)
run(f"rm -rf {REMOTE_WEBTOAPI} {REMOTE_TOKENMGR} && mkdir -p {REMOTE_WEBTOAPI} {REMOTE_TOKENMGR}", "wipe & mkdir remote dirs")

# Step 2: upload sources
upload_tree(LOCAL_WEBTOAPI, REMOTE_WEBTOAPI)
upload_tree(LOCAL_TOKENMGR, REMOTE_TOKENMGR)

# Step 3: write .env with proxy
env_content = f"""CHATGPT_BASE_URL=https://chatgpt.com
PROXY_URL={PROXY_URL}
AUTHORIZATION=sk-chat2api-001
SCHEDULED_REFRESH=true
RANDOM_TOKEN=true
RETRY_TIMES=1
HISTORY_DISABLED=false
ENABLE_LIMIT=true
OAI_LANGUAGE=zh-CN
"""
with sftp.open(f"{REMOTE_WEBTOAPI}/.env", "w") as f:
    f.write(env_content)
print(f"\n=== wrote {REMOTE_WEBTOAPI}/.env with PROXY_URL ===")

# Step 4: ensure data dirs exist for binds
run(f"mkdir -p {REMOTE_WEBTOAPI}/data {REMOTE_TOKENMGR}/data", "create data dirs")

# Step 5: backup current aizh-token-manager /app/data (best effort)
run(f"docker cp aizh-token-manager:/app/data /opt/token-manager/data_backup_$(date +%s) 2>&1 || true", "backup current /app/data")

# Step 6: docker build (in background to see progress; small enough to wait)
print("\n=== build aizh-chat2api:local ===")
run(f"cd {REMOTE_WEBTOAPI} && docker build -t aizh-chat2api:local . 2>&1 | tail -30", "build chat2api", must_succeed=False)
print("\n=== build aizh-token-manager:v2 ===")
run(f"cd {REMOTE_TOKENMGR} && docker build -t aizh-token-manager:v2 . 2>&1 | tail -30", "build token-manager", must_succeed=False)

# Step 7: stop old token-manager, start fresh chat2api + token-manager
run("docker stop aizh-token-manager 2>&1 || true; docker rm aizh-token-manager 2>&1 || true", "stop+rm old token-manager")
run("docker stop aizh-chat2api 2>&1 || true; docker rm aizh-chat2api 2>&1 || true", "stop+rm any old chat2api (cleanup)")

run(
    "docker run -d --name aizh-chat2api "
    "--network aizhenghe-net "
    "-v /opt/webtoapi/.env:/app/.env:ro "
    "-v /opt/webtoapi/data:/app/data "
    "--restart unless-stopped "
    "aizh-chat2api:local",
    "start aizh-chat2api"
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
    "start aizh-token-manager (new)"
)

# wait a bit for startup
print("\n=== waiting 6s for containers to settle ===")
time.sleep(6)

# Step 8: verify
run("docker ps --format 'table {{.Names}}\t{{.Status}}\t{{.Ports}}' | grep -E 'token|chat2api'", "verify containers running")
run("docker logs --tail 20 aizh-chat2api 2>&1 | tail -25", "chat2api logs")
run("docker logs --tail 20 aizh-token-manager 2>&1 | tail -25", "token-manager logs")
run(
    "docker exec aizh-token-manager python3 -c 'import os,httpx; "
    "url=os.environ[\"CHAT2API_BASE_URL\"]+\"/v1/models\"; "
    "r=httpx.get(url, timeout=8.0); print(\"models endpoint:\",r.status_code,r.text[:200])'",
    "verify token-manager → chat2api connectivity"
)
run(
    "docker exec aizh-chat2api python3 -c 'import os,httpx; "
    "px=os.environ.get(\"PROXY_URL\") or open(\"/app/.env\").read(); "
    "print(\"proxy in env:\",px[:80]); "
    "import httpx; r=httpx.get(\"https://chatgpt.com/api/auth/session\", proxy=\"http://urhbqeio:399xmb4blfbt@82.22.69.218:7425\", timeout=20.0); "
    "print(\"chatgpt via proxy:\",r.status_code,len(r.text))'",
    "verify chat2api can reach chatgpt.com via proxy"
)

ssh.close()
print("\n=== done ===")
