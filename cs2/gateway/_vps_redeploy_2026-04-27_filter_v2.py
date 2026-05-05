"""修正路径冲突: /user/platforms → /user/activated-platforms.
重新 SCP + docker cp + restart + 验证 (内网 + 公网)."""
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


# 1. SCP 2 个改了的文件
LOCAL_BASE = "c:/Users/li/Desktop/curosr/cs2/gateway"
files = [
    ("app/routers/user_self.py",       "/opt/gateway-tj/app/routers/user_self.py"),
    ("app/static/auth-inject.js",      "/opt/gateway-tj/app/static/auth-inject.js"),
]
print("==== [1/3] SCP + docker cp ====")
for local, remote in files:
    sftp.put(f"{LOCAL_BASE}/{local}", remote)
    cont_path = "aizh-gateway:/app/" + remote.split("/opt/gateway-tj/")[1]
    run(f"  docker cp {local.split('/')[-1]}", f"docker cp {remote} {cont_path}")
sftp.close()

# 2. restart + 破缓存
print("\n==== [2/3] restart + 破缓存 ====")
run("docker restart", "docker restart aizh-gateway 2>&1")
time.sleep(6)

HTML = "/opt/ai-platform/aizhenghe/data/openwebui-index.html"
run("更新 index.html ?v= 时间戳",
    f"if [ -f {HTML} ]; then "
    f"  TS=$(date +%s); sed -i \"s|/_tj/auth-inject.js?v=[0-9]*|/_tj/auth-inject.js?v=$TS|g\" {HTML}; "
    f"  echo '新 TS=' $TS; grep -o '_tj/auth-inject.js?v=[0-9]*' {HTML} | head -1; "
    f"fi")

# 3. 验证: 内网 + 公网, 两种 user_id
print("\n==== [3/3] 验证 /user/activated-platforms ====")
run("内网 17b5ce81 (gemini+grok 激活)",
    "curl -s 'http://127.0.0.1:9000/user/activated-platforms?user_id=17b5ce81-235d-4285-84c8-1504aa3bf214' "
    "| python3 -m json.tool")

run("内网 brand-new-XYZ (没激活)",
    "curl -s 'http://127.0.0.1:9000/user/activated-platforms?user_id=brand-new-XYZ-12345' "
    "| python3 -m json.tool")

run("公网 https://api.tejiaapi.com (CORS + nginx 路由)",
    "curl -s 'https://api.tejiaapi.com/user/activated-platforms?user_id=17b5ce81-235d-4285-84c8-1504aa3bf214' "
    "| python3 -m json.tool 2>&1 | head -20")

run("公网 OPTIONS preflight (浏览器跨域要先发的)",
    "curl -s -I -X OPTIONS 'https://api.tejiaapi.com/user/activated-platforms' "
    "-H 'Origin: https://chat.tejiaapi.com' "
    "-H 'Access-Control-Request-Method: GET' 2>&1 | head -10")

ssh.close()
print("""
==== ✅ ====
浏览器测试:
  Ctrl+Shift+R 硬刷新 chat.tejiaapi.com
  F12 console 看:
    [tj-filter] model dropdown filter installed
    [tj-filter] user=xxx activated= ['gemini', 'grok']
    [tj-filter] /api/.../models: N → M models (hidden: K)
""")
