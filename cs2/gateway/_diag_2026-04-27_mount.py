"""排查 gateway 容器的 source 是 bind-mount 还是镜像内 copy."""
import io, sys, paramiko
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect("130.94.30.195", username="root", password="Vpn@070809", timeout=30)


def run(label, cmd):
    print(f"\n==== {label} ====")
    _, out, err = ssh.exec_command(cmd, get_pty=True, timeout=30)
    print(out.read().decode(errors="replace").rstrip())


run("docker inspect aizh-gateway 的 Mounts",
    "docker inspect aizh-gateway --format '{{json .Mounts}}' 2>&1 | python3 -m json.tool")

run("host /opt/gateway-tj/app/routers/proxy.py grep activated_plats (期望 1+)",
    "grep -c 'activated_plats' /opt/gateway-tj/app/routers/proxy.py 2>&1")

run("容器内 /app/app/routers/proxy.py 的 mtime + size",
    "docker exec aizh-gateway stat -c '%Y %s %n' /app/app/routers/proxy.py 2>&1")

run("host 文件 mtime + size",
    "stat -c '%Y %s %n' /opt/gateway-tj/app/routers/proxy.py 2>&1")

run("容器内 list_models 函数 grep 旧代码标记",
    "docker exec aizh-gateway grep -c '永远返回所有 enabled' /app/app/routers/proxy.py 2>&1")

run("docker run 命令历史 (从 startup script 找)",
    "ls -la /opt/ai-platform/aizhenghe/ 2>&1 | head -20")

run("找 gateway compose / 启动脚本",
    "find /opt -name 'docker-compose*' -o -name '*.sh' 2>/dev/null | xargs grep -l aizh-gateway 2>/dev/null | head -5")

ssh.close()
