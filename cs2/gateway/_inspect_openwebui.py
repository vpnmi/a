"""检查 VPS 上跑的 openwebui 镜像版本."""
import io, sys, paramiko
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect("130.94.30.195", username="root", password="Vpn@070809", timeout=30)

cmds = [
    ("openwebui 镜像", "docker ps --filter name=aizh-openwebui --format '{{.Image}}'"),
    ("compose 里 image 字段",
        "grep -A 1 'openwebui:' /opt/ai-platform/aizhenghe/docker-compose.yml | head -10"),
    ("openwebui 版本号",
        "docker exec aizh-openwebui cat /app/package.json 2>/dev/null | python3 -c 'import sys,json;d=json.load(sys.stdin);print(\"name=\",d.get(\"name\"),\"version=\",d.get(\"version\"))' 2>&1 || echo 'no package.json'"),
    ("backend Python 版本",
        "docker exec aizh-openwebui cat /app/backend/open_webui/env.py 2>/dev/null | grep -i version | head -5 || echo 'no env.py'"),
    ("镜像 manifest",
        "docker inspect aizh-openwebui --format '{{.Config.Image}} created:{{.Created}}'"),
]
for label, cmd in cmds:
    print(f"\n==== {label} ====")
    _, out, err = ssh.exec_command(cmd, timeout=15)
    o, e = out.read().decode(errors="replace"), err.read().decode(errors="replace")
    if o.strip(): print(o.rstrip())
    if e.strip(): print(f"[err] {e.rstrip()}")
ssh.close()
