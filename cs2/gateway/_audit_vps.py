"""审计 VPS: 所有容器, 资源占用, 哪些可清."""
import io, sys, paramiko
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect("130.94.30.195", username="root", password="Vpn@070809", timeout=30)


def run(label, cmd, timeout=30):
    print(f"\n==== {label} ====")
    _, out, err = ssh.exec_command(cmd, timeout=timeout)
    print(out.read().decode(errors="replace").rstrip())
    e = err.read().decode(errors="replace")
    if e.strip(): print(f"[err] {e.rstrip()}")


run("所有容器 (running + stopped)",
    "docker ps -a --format 'table {{.Names}}\\t{{.Image}}\\t{{.Status}}\\t{{.Size}}'")

run("各容器实时内存 + CPU",
    "docker stats --no-stream --format 'table {{.Name}}\\t{{.MemUsage}}\\t{{.MemPerc}}\\t{{.CPUPerc}}'")

run("所有镜像 (按大小排)",
    "docker images --format '{{.Repository}}:{{.Tag}}\\t{{.Size}}\\t{{.CreatedSince}}' | sort -k2 -h -r | head -25")

run("Dangling 镜像 (可直接清)",
    "docker images -f dangling=true 2>&1 | head -10; echo; "
    "echo 'Dangling 总大小:'; "
    "docker images -f dangling=true -q | xargs -r docker inspect --format='{{.Size}}' 2>&1 | awk '{s+=$1} END {print s/1024/1024 \" MB\"}'")

run("Build cache 占用",
    "docker system df -v 2>&1 | head -5")

run("Apache 占内存?",
    "ps aux --sort=-%mem | head -10")

run("MySQL 内存占用",
    "ps aux | grep mysql | grep -v grep | head -3")

run("宝塔进程",
    "ps aux | grep -E 'BT-Panel|bt|宝塔' | grep -v grep | head -10")

run("非 aizh- 容器 (我们用不到的)",
    "docker ps -a --format '{{.Names}}' | grep -v '^aizh-' | head -10")

run("磁盘各目录占用",
    "du -sh /opt/* 2>/dev/null | sort -h -r | head -10")

ssh.close()
