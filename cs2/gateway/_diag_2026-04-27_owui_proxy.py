"""查 OpenWebUI 容器是怎么 serve /_tj/auth-inject.js 的 + 怎么把更多路径转到 gateway."""
import io, sys, paramiko
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect("130.94.30.195", username="root", password="Vpn@070809", timeout=30)


def run(label, cmd):
    print(f"\n==== {label} ====", flush=True)
    _, out, err = ssh.exec_command(cmd, get_pty=True, timeout=30)
    print(out.read().decode(errors="replace").rstrip()[:3000])


# 1. OpenWebUI 容器的所有 mount
run("OpenWebUI 容器 mounts",
    "docker inspect aizh-openwebui --format '{{json .Mounts}}' 2>&1 | python3 -m json.tool 2>&1 | head -40")

# 2. 容器内有没有 /_tj/auth-inject.js 的实际文件
run("容器内找 auth-inject.js",
    "docker exec aizh-openwebui find / -name 'auth-inject.js' 2>/dev/null | head -5")

# 3. OpenWebUI 容器的 main.py 是否 mount /tj static
run("OpenWebUI main.py 中 _tj 处理 (开放注册时定制了 OpenWebUI fork)",
    "docker exec aizh-openwebui sh -c 'grep -rn _tj /app/backend 2>/dev/null | head -10'")

# 4. nginx (OpenWebUI 容器内置的)
run("OpenWebUI 容器内是否有 nginx",
    "docker exec aizh-openwebui sh -c 'which nginx; ls /etc/nginx/conf.d/ 2>/dev/null; find / -name nginx.conf 2>/dev/null | head -3'")

ssh.close()
