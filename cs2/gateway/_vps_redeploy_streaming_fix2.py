"""部署 gateway aiter_raw 修复 + 立刻验证."""
import io, sys, time, paramiko
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect("130.94.30.195", username="root", password="Vpn@070809", timeout=30)


def run(label, cmd, timeout=120):
    print(f"\n==== {label} ====", flush=True)
    _, out, _ = ssh.exec_command(cmd, get_pty=True, timeout=timeout)
    print(out.read().decode(errors="replace").rstrip())


sftp = ssh.open_sftp()
sftp.put("c:/Users/li/Desktop/curosr/cs2/gateway/app/routers/proxy.py",
         "/opt/gateway-tj/app/routers/proxy.py")
sftp.close()
run("docker cp + restart",
    "docker cp /opt/gateway-tj/app/routers/proxy.py aizh-gateway:/app/app/routers/proxy.py && "
    "docker restart aizh-gateway 2>&1 | tail -3")

time.sleep(6)


# 重测 gateway 内网真实链路
run("从 OpenWebUI 容器调 gateway 重测 chunks 时间分布",
    "docker exec aizh-openwebui python3 /tmp/test_gw_stream.py 2>&1")

ssh.close()
