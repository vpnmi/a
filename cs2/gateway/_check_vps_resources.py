"""看 VPS 资源够不够 docker build 一个 6GB OpenWebUI 镜像."""
import io, sys, paramiko
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect("130.94.30.195", username="root", password="Vpn@070809", timeout=30)


def run(label, cmd):
    print(f"\n==== {label} ====")
    _, out, err = ssh.exec_command(cmd, timeout=20)
    print(out.read().decode(errors="replace").rstrip())
    e = err.read().decode(errors="replace")
    if e.strip(): print(f"[err] {e.rstrip()}")


run("CPU + 内存", "free -h; echo; nproc")
run("磁盘 (root + /opt)", "df -h / /opt 2>&1 | head -5")
run("docker 状态 + cache 占用", "docker system df 2>&1")
run("git 是否装了", "which git && git --version")
run("npm 测试速度: pull 一个小包 metadata", "time curl -s https://registry.npmjs.org/svelte | head -c 100; echo")
run("github 测试速度", "time curl -s -o /dev/null -w 'http_code=%{http_code} time=%{time_total}s\\n' https://github.com/open-webui/open-webui/archive/refs/heads/main.tar.gz")

ssh.close()
