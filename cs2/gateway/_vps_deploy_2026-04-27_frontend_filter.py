"""部署 P2: 前端 dropdown 按用户激活平台过滤.
  1. SCP 2 个文件: user_self.py (新增 /user/platforms) + auth-inject.js (前端拦截)
  2. docker cp 进容器
  3. restart gateway (Python 重新加载) + 破缓存 (auth-inject.js?v=新时间戳)
  4. 验证
"""
import io, sys, time, paramiko
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect("130.94.30.195", username="root", password="Vpn@070809", timeout=30)
sftp = ssh.open_sftp()


def run(label, cmd, timeout=60):
    print(f"\n==== {label} ====", flush=True)
    _, out, err = ssh.exec_command(cmd, get_pty=True, timeout=timeout)
    print(out.read().decode(errors="replace").rstrip())
    e = err.read().decode(errors="replace").strip()
    if e: print(f"[err] {e}")


LOCAL_BASE = "c:/Users/li/Desktop/curosr/cs2/gateway"
REMOTE_BASE = "/opt/gateway-tj"
files = [
    ("app/routers/user_self.py",       REMOTE_BASE + "/app/routers/user_self.py"),
    ("app/static/auth-inject.js",      REMOTE_BASE + "/app/static/auth-inject.js"),
]

print("==== [1/4] SCP host /opt/gateway-tj ====")
for local, remote in files:
    sftp.put(f"{LOCAL_BASE}/{local}", remote)
    size = sftp.stat(remote).st_size
    print(f"  [+] {local}  ({size} bytes)")
sftp.close()

print("\n==== [2/4] docker cp 进容器 (持久化要后续 rebuild) ====")
docker_cps = [
    ("/opt/gateway-tj/app/routers/user_self.py",  "aizh-gateway:/app/app/routers/user_self.py"),
    ("/opt/gateway-tj/app/static/auth-inject.js", "aizh-gateway:/app/app/static/auth-inject.js"),
]
for src, dst in docker_cps:
    run(f"  cp {src.split('/')[-1]}", f"docker cp {src} {dst}")

run("  容器内 user_self.py 含 /user/platforms (期望 1)",
    "docker exec aizh-gateway grep -c 'user/platforms' /app/app/routers/user_self.py")
run("  容器内 auth-inject.js 含 tj-filter (期望 3+)",
    "docker exec aizh-gateway grep -c 'tj-filter' /app/app/static/auth-inject.js")


print("\n==== [3/4] restart gateway + 破 OpenWebUI auth-inject.js 缓存 ====")
run("  docker restart aizh-gateway", "docker restart aizh-gateway 2>&1")
print("[*] 等 6s 启动...")
time.sleep(6)
run("  状态", "docker ps --filter name=aizh-gateway --format '{{.Status}}'")

# 破缓存: 改 OpenWebUI index.html 里的 ?v= 时间戳
HTML = "/opt/ai-platform/aizhenghe/data/openwebui-index.html"
run("  更新 OpenWebUI index.html ?v= 时间戳",
    f"if [ -f {HTML} ]; then "
    f"  TS=$(date +%s); sed -i \"s|/_tj/auth-inject.js?v=[0-9]*|/_tj/auth-inject.js?v=$TS|g\" {HTML}; "
    f"  echo '新时间戳=' $TS; grep -o '_tj/auth-inject.js?v=[0-9]*' {HTML} | head -1; "
    f"else echo '⚠️ HTML 不在 (没自定义 mount), 用户硬刷浏览器即可'; fi")


print("\n==== [4/4] 验证 ====")
# 先验证 /user/platforms 正常工作
run("user 17b5ce81 (gemini+grok 激活) → 期望 activated=['gemini','grok']",
    "curl -s 'http://127.0.0.1:9000/user/platforms?user_id=17b5ce81-235d-4285-84c8-1504aa3bf214' "
    "| python3 -m json.tool")

run("user brand-new-XYZ (没激活) → 期望 activated=[]",
    "curl -s 'http://127.0.0.1:9000/user/platforms?user_id=brand-new-XYZ-12345' "
    "| python3 -m json.tool")

run("空 user_id → 期望 activated=[]",
    "curl -s 'http://127.0.0.1:9000/user/platforms' "
    "| python3 -m json.tool")

# 公网通联性 (前端要从 chat.tejiaapi.com 跨域调 api.tejiaapi.com)
run("公网 https://api.tejiaapi.com/user/platforms (CORS)",
    "curl -s -I 'https://api.tejiaapi.com/user/platforms?user_id=17b5ce81-235d-4285-84c8-1504aa3bf214' "
    "| head -10")

ssh.close()
print("""
==== ✅ 后端部署完成 ====
浏览器测试:
  1. 硬刷新 https://chat.tejiaapi.com (Ctrl+Shift+R) 让 auth-inject.js 拿新版
  2. 打开浏览器 console (F12) 看日志:
       [tj-filter] model dropdown filter installed
       [tj-filter] user=xxxxxxxx activated= ['gemini', 'grok']
       [tj-filter] /api/models...: 25 → 17 models (hidden: 8 [claude/openai 等])
  3. dropdown 应该不再出现没激活平台的模型
""")
