"""Resume deploy: token-manager upload + write .env + build + run + verify.
(webtoapi already uploaded by previous script.)
"""
import os, posixpath, paramiko, time

VPS_HOST = "130.94.30.195"
VPS_USER = "root"
VPS_PASS = "Vpn@070809"
LOCAL_WEBTOAPI = r"c:\Users\li\Desktop\curosr\cs2\webtoapi"
LOCAL_TOKENMGR = r"c:\Users\li\Desktop\curosr\cs2\token_manager"
REMOTE_WEBTOAPI = "/opt/webtoapi"
REMOTE_TOKENMGR = "/opt/token-manager"
PROXY_URL = "http://urhbqeio:399xmb4blfbt@82.22.69.218:7425"

SKIP_DIRS = {"__pycache__", "data", ".git", ".venv", "venv", "node_modules"}
SKIP_PATTERNS = (".pyc", ".log", ".db")
SKIP_FILES = {"test_result.txt", "test2.txt", "test3.txt", "error_token.txt"}

def make_ssh():
    s = paramiko.SSHClient()
    s.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    s.connect(VPS_HOST, username=VPS_USER, password=VPS_PASS, timeout=30,
              banner_timeout=30, auth_timeout=30)
    s.get_transport().set_keepalive(15)
    return s

def run(ssh, cmd, label=None, must_succeed=True, timeout=600):
    print(f"\n>>> {label or cmd[:80]}")
    _, stdout, stderr = ssh.exec_command(cmd, timeout=timeout)
    out = stdout.read().decode(errors="ignore")
    err = stderr.read().decode(errors="ignore")
    if out: print(out.rstrip())
    if err.strip(): print("STDERR:", err.rstrip())
    code = stdout.channel.recv_exit_status()
    if must_succeed and code != 0: print(f"!!! exit={code}")
    return code, out, err

def ensure_remote_dir(sftp, remote_dir):
    parts = remote_dir.strip("/").split("/")
    cur = ""
    for p in parts:
        cur = cur + "/" + p
        try: sftp.stat(cur)
        except FileNotFoundError: sftp.mkdir(cur)

def upload_tree_resilient(local_root, remote_root):
    """Reconnect if dropped mid-upload."""
    print(f"\n=== UPLOAD {local_root} → {remote_root} ===")
    ssh = make_ssh(); sftp = ssh.open_sftp()
    ensure_remote_dir(sftp, remote_root)
    files = []
    for dirpath, dirnames, filenames in os.walk(local_root):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        rel = os.path.relpath(dirpath, local_root).replace("\\", "/")
        rdir = remote_root if rel == "." else posixpath.join(remote_root, rel)
        for fn in filenames:
            if fn in SKIP_FILES: continue
            if any(fn.endswith(s) for s in SKIP_PATTERNS): continue
            files.append((os.path.join(dirpath, fn), posixpath.join(rdir, fn), rdir))
    print(f"  total {len(files)} files")
    seen_dirs = set()
    for i, (lp, rp, rdir) in enumerate(files):
        if rdir not in seen_dirs:
            try: ensure_remote_dir(sftp, rdir)
            except Exception:
                ssh.close(); ssh = make_ssh(); sftp = ssh.open_sftp()
                ensure_remote_dir(sftp, rdir)
            seen_dirs.add(rdir)
        for attempt in range(3):
            try:
                sftp.put(lp, rp); break
            except Exception as e:
                print(f"  retry {i}/{len(files)} {fn} (attempt {attempt+1}): {e}")
                try: sftp.close()
                except: pass
                try: ssh.close()
                except: pass
                time.sleep(2)
                ssh = make_ssh(); sftp = ssh.open_sftp()
        if (i+1) % 20 == 0: print(f"  {i+1}/{len(files)}")
    sftp.close(); ssh.close()
    print(f"  uploaded {len(files)} files")

# Re-upload token_manager (webtoapi already done)
upload_tree_resilient(LOCAL_TOKENMGR, REMOTE_TOKENMGR)

# Now do the rest in a fresh session
ssh = make_ssh()
sftp = ssh.open_sftp()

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

run(ssh, f"mkdir -p {REMOTE_WEBTOAPI}/data {REMOTE_TOKENMGR}/data", "create data dirs")
run(ssh, "ls /opt/webtoapi/ | head -20", "verify webtoapi files present")
run(ssh, "ls /opt/token-manager/ | head -20", "verify token-manager files present")

# best-effort backup of old token_manager data
run(ssh, "docker cp aizh-token-manager:/app/data /opt/token-manager/data_backup_$(date +%s) 2>&1 || true",
    "backup current /app/data")

print("\n=== build aizh-chat2api:local ===")
run(ssh, f"cd {REMOTE_WEBTOAPI} && docker build -t aizh-chat2api:local . 2>&1 | tail -40",
    "build chat2api", must_succeed=False, timeout=900)
print("\n=== build aizh-token-manager:v2 ===")
run(ssh, f"cd {REMOTE_TOKENMGR} && docker build -t aizh-token-manager:v2 . 2>&1 | tail -40",
    "build token-manager", must_succeed=False, timeout=900)

run(ssh, "docker stop aizh-token-manager 2>&1 || true; docker rm aizh-token-manager 2>&1 || true",
    "stop+rm old token-manager")
run(ssh, "docker stop aizh-chat2api 2>&1 || true; docker rm aizh-chat2api 2>&1 || true",
    "stop+rm any old chat2api")

run(ssh,
    "docker run -d --name aizh-chat2api "
    "--network aizhenghe-net "
    "-v /opt/webtoapi/.env:/app/.env:ro "
    "-v /opt/webtoapi/data:/app/data "
    "--restart unless-stopped "
    "aizh-chat2api:local",
    "start aizh-chat2api"
)
run(ssh,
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

print("\n=== waiting 8s for containers to settle ===")
time.sleep(8)

run(ssh, "docker ps --format 'table {{.Names}}\t{{.Status}}\t{{.Ports}}' | grep -E 'token|chat2api'", "containers running")
run(ssh, "docker logs --tail 30 aizh-chat2api 2>&1 | tail -40", "chat2api logs")
run(ssh, "docker logs --tail 30 aizh-token-manager 2>&1 | tail -40", "token-manager logs")
run(ssh,
    "docker exec aizh-token-manager python3 -c "
    "'import os,httpx; "
    "url=os.environ[\"CHAT2API_BASE_URL\"]+\"/v1/models\"; "
    "r=httpx.get(url, timeout=8.0); print(\"models endpoint:\",r.status_code,r.text[:200])'",
    "verify token-manager → chat2api"
)
run(ssh,
    "docker exec aizh-chat2api python3 -c "
    "'import httpx; "
    "r=httpx.get(\"https://chatgpt.com/api/auth/session\", "
    "proxy=\"http://urhbqeio:399xmb4blfbt@82.22.69.218:7425\", "
    "timeout=20.0); "
    "print(\"chatgpt via proxy:\",r.status_code,len(r.text))'",
    "verify chat2api → chatgpt.com via proxy"
)

ssh.close()
print("\n=== done ===")
