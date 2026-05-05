"""部署: admin.html 加'模型管理' tab. 只 SCP + docker cp + 不需 restart (静态文件)."""
import io, sys, paramiko
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect("130.94.30.195", username="root", password="Vpn@070809", timeout=30)
sftp = ssh.open_sftp()


def run(label, cmd):
    print(f"\n==== {label} ====", flush=True)
    _, out, err = ssh.exec_command(cmd, get_pty=True, timeout=30)
    print(out.read().decode(errors="replace").rstrip())


sftp.put("c:/Users/li/Desktop/curosr/cs2/gateway/app/static/admin.html",
         "/opt/gateway-tj/app/static/admin.html")
sz = sftp.stat("/opt/gateway-tj/app/static/admin.html").st_size
print(f"[+] SCP admin.html ({sz} bytes)")
sftp.close()

run("docker cp", "docker cp /opt/gateway-tj/app/static/admin.html aizh-gateway:/app/app/static/admin.html")
run("容器内 admin.html size", "docker exec aizh-gateway stat -c '%s' /app/app/static/admin.html")
run("容器内 含 renderModelsTab (期望 4+)",
    "docker exec aizh-gateway grep -c renderModelsTab /app/app/static/admin.html")

# 静态文件不用 restart, 浏览器硬刷即可
ssh.close()
print("""
==== ✅ 完成 ====
浏览器: https://admin.tejiaapi.com/static/admin.html → 硬刷 (Ctrl+Shift+R)
顶部 nav 应该出现 "模型管理" tab → 点进去看完整 47 个模型 + 启用切换 + 编辑 + 删
""")
