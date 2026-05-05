"""完成 redeploy.sh 没跑完的 [7/7] 步: 更新 HTML timestamp, 然后跑两个验证 curl."""
import io
import sys
import paramiko

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding="utf-8", errors="replace")

ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect("130.94.30.195", username="root", password="Vpn@070809", timeout=30)

CMDS = [
    ("HTML 路径检查", "ls -la /opt/ai-platform/aizhenghe/data/openwebui-index.html 2>&1 || echo 'FILE NOT FOUND'"),
    ("HTML 当前 script 引用", "grep -o '_tj/auth-inject.js[^\"]*' /opt/ai-platform/aizhenghe/data/openwebui-index.html 2>&1 || echo 'NO SCRIPT REF'"),
    ("更新 timestamp",
        "TS=$(date +%s); "
        "sed -i \"s|/_tj/auth-inject.js?v=[0-9]*|/_tj/auth-inject.js?v=$TS|g\" /opt/ai-platform/aizhenghe/data/openwebui-index.html; "
        "echo \"new TS=$TS\"; "
        "grep -o '_tj/auth-inject.js[^\"]*' /opt/ai-platform/aizhenghe/data/openwebui-index.html"),
    ("验证 - 服务端脚本是否新版 (期望 0)",
        "curl -s 'https://chat.tejiaapi.com/_tj/auth-inject.js?bust=$RANDOM' | grep -c showBanner"),
    ("验证 - 服务端脚本含 killBanner (期望 >=1)",
        "curl -s 'https://chat.tejiaapi.com/_tj/auth-inject.js?bust=$RANDOM' | grep -c killBanner"),
    ("验证 - /v1/models 返回模型数 (期望 14)",
        "curl -s http://127.0.0.1:9000/v1/models "
        "-H 'Authorization: Bearer oA78FKM-GviDeRnOoauaShRZNWnNkljpRUYK8KskPYA' "
        "-H 'X-OpenWebUI-User-Id: anyuser' | python3 -c 'import sys,json; d=json.load(sys.stdin); print(\"模型数:\", len(d[\"data\"])); [print(\" \",m[\"id\"]) for m in d[\"data\"][:5]]'"),
    ("Gateway 容器健康", "curl -s http://127.0.0.1:9000/health"),
    ("OpenWebUI 容器是否有 BYPASS_MODEL_ACCESS_CONTROL env",
        "docker exec aizh-openwebui env 2>/dev/null | grep -i bypass || echo '<no bypass env set>'"),
]

for label, cmd in CMDS:
    print(f"\n==== {label} ====", flush=True)
    print(f"$ {cmd}", flush=True)
    stdin, stdout, stderr = ssh.exec_command(cmd, get_pty=True, timeout=30)
    out = stdout.read().decode(errors="replace")
    err = stderr.read().decode(errors="replace")
    if out.strip():
        print(out.rstrip(), flush=True)
    if err.strip():
        print(f"[stderr] {err.rstrip()}", flush=True)

ssh.close()
print("\n[+] 完成", flush=True)
