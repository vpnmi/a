"""看 docker build 是否在跑."""
import io, sys, paramiko
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect("130.94.30.195", username="root", password="Vpn@070809", timeout=30)


def run(label, cmd, timeout=20):
    print(f"\n==== {label} ====")
    _, out, err = ssh.exec_command(cmd, timeout=timeout)
    print(out.read().decode(errors="replace").rstrip())
    e = err.read().decode(errors="replace")
    if e.strip(): print(f"[err] {e.rstrip()}")


run("docker build 进程", "pgrep -af 'docker build|build_owui' || echo '<none>'")
run("/tmp/owbuild.log 大小 + 末尾",
    "ls -lh /tmp/owbuild.log 2>&1; echo; tail -10 /tmp/owbuild.log 2>&1")
run("openwebui-tj:v1 镜像是否已存在",
    "docker images openwebui-tj:v1 --format '{{.ID}} {{.Size}} {{.CreatedSince}}' || echo '<none>'")

ssh.close()
