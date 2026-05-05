"""部署 grok image proxy:
1. SCP 改过的 proxy.py 到 gateway 源码
2. VPS docker build gateway:p2
3. 重启 gateway
4. 改 Apache chat.tejiaapi.com vhost 加 /v1/files/ ProxyPass → gateway
5. apache reload
6. 测一次 grok-imagine-image 看图能加载."""
import io, sys, time, paramiko
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect("130.94.30.195", username="root", password="Vpn@070809", timeout=30)
sftp = ssh.open_sftp()


def run(label, cmd, timeout=120):
    print(f"\n==== {label} ====")
    _, out, err = ssh.exec_command(cmd, get_pty=True, timeout=timeout)
    print(out.read().decode(errors="replace").rstrip())
    e = err.read().decode(errors="replace")
    if e.strip(): print(f"[err] {e.rstrip()}")


# ---- 1. SCP gateway proxy.py ----
sftp.put("c:/Users/li/Desktop/curosr/cs2/gateway/app/routers/proxy.py",
         "/opt/gateway-tj/app/routers/proxy.py")
sftp.close()
print("[+] proxy.py SCP OK")

run("验证 proxy.py 有 grok image proxy",
    "grep -c 'proxy_grok_image\\|GROK_IMG_INTERNAL' /opt/gateway-tj/app/routers/proxy.py")

# ---- 2. VPS rebuild gateway:p2 (用新 tag, 留 p1 备用) ----
run("docker build gateway:p2",
    "cd /opt/gateway-tj && docker build -t gateway:p2 . 2>&1 | tail -5", timeout=120)

# ---- 3. 重启 gateway ----
run("重启 gateway 用 p2",
    "docker rm -f aizh-gateway 2>/dev/null; "
    "docker run -d --name aizh-gateway --restart unless-stopped "
    "--network aizhenghe-net -p 127.0.0.1:9000:9000 "
    "--env-file /opt/ai-platform/aizhenghe/.env.gateway "
    "--add-host=host.docker.internal:host-gateway "
    "gateway:p2 2>&1 | tail -3")

import time
time.sleep(5)

run("gateway 状态",
    "docker ps --filter name=aizh-gateway --format '{{.Image}} {{.Status}}'")

run("测 gateway 新 endpoint /v1/files/image (用假 id 应该 502 / grok2api 报错)",
    "curl -s -o /dev/null -w 'http_code=%{http_code}\\n' "
    "http://127.0.0.1:9000/v1/files/image?id=invalid-test")

# ---- 4. 改 Apache chat.tejiaapi.com vhost 加 /v1/files/ ProxyPass ----
run("看当前 chat vhost ProxyPass 配置",
    "grep -nE 'ProxyPass\\s+/' /www/server/panel/vhost/apache/chat.tejiaapi.com.conf | head -10")

# 在 ProxyPass / 兜底前面插入 /v1/files/
run("加 /v1/files/ ProxyPass 到 chat vhost",
    "grep -q '/v1/files/' /www/server/panel/vhost/apache/chat.tejiaapi.com.conf && echo '<已存在>' || "
    "sed -i '/ProxyPass        \\/ http:\\/\\/127.0.0.1:3088\\//i\\    ProxyPass        /v1/files/    http://127.0.0.1:9000/v1/files/\\n    ProxyPassReverse /v1/files/    http://127.0.0.1:9000/v1/files/\\n' "
    "/www/server/panel/vhost/apache/chat.tejiaapi.com.conf && echo '<已加>'")

run("验证",
    "grep -B1 -A1 '/v1/files/' /www/server/panel/vhost/apache/chat.tejiaapi.com.conf | head -10")

run("apache configtest + graceful",
    "/www/server/apache/bin/apachectl configtest 2>&1 | tail -3; "
    "/www/server/apache/bin/apachectl -k graceful")

time.sleep(2)

# ---- 5. 验证全链路 ----
run("test: chat.tejiaapi.com/v1/files/image?id=invalid 应到 gateway 不到 openwebui",
    "curl -s -o /dev/null -w 'http_code=%{http_code}\\n' "
    "https://chat.tejiaapi.com/v1/files/image?id=invalid-test")

run("HTTP 整体健康",
    "curl -s -o /dev/null -w 'http_code=%{http_code}\\n' https://chat.tejiaapi.com/")

print("\n[+] 完成. 现在用 grok-imagine-image 模型画图, 图片应能在 chat 显示.")
print("[+] 注意: Grok 4.20 推理 模型画图给的是 assets.grok.com 真实 CDN URL, 仍有 hotlink protection,")
print("    我们没 grok session 代理不了. 这种情况要求用户用 grok-imagine-image 这个专门画图模型.")

ssh.close()
