"""1. recreate openwebui 用刚 build 完的镜像 (含 /my 链接)
2. 修 Apache RedirectMatch (覆盖所有路径)
3. 验证全链路."""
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


# ---- 1. recreate openwebui (新镜像 ID 跟旧 v1 tag 同, 但 image hash 不同) ----
run("看新 image ID",
    "docker images openwebui-tj:v1 --format '{{.ID}} {{.Size}} {{.CreatedSince}}'")

run("recreate openwebui",
    "cd /opt/ai-platform/aizhenghe && docker compose up -d --force-recreate openwebui 2>&1 | tail -8")

import time
time.sleep(20)

run("openwebui 状态",
    "docker ps --filter name=aizh-openwebui --format '{{.Image}} {{.Status}}'")

# ---- 2. 修 Apache vhost: 用 RedirectMatch 替代 Redirect ----
VHOST = "/www/server/panel/vhost/apache/my.tejiaapi.com.conf"
new_content = """# HTTP -> 直接 301 跳到 chat.tejiaapi.com/my (任何路径都到 /my)
<VirtualHost *:80>
    ServerName my.tejiaapi.com
    RedirectMatch permanent ^.*$ https://chat.tejiaapi.com/my
</VirtualHost>

# HTTPS -> 同样 301 跳同域 chat.tejiaapi.com/my (实现 SSO)
<VirtualHost *:443>
    ServerName my.tejiaapi.com

    SSLEngine on
    SSLCertificateFile    /root/.acme.sh/tejiaapi.com_ecc/fullchain.cer
    SSLCertificateKeyFile /root/.acme.sh/tejiaapi.com_ecc/tejiaapi.com.key
    SSLProtocol           all -SSLv3 -TLSv1 -TLSv1.1
    SSLCipherSuite        ECDHE-ECDSA-AES128-GCM-SHA256:ECDHE-RSA-AES128-GCM-SHA256:ECDHE-ECDSA-AES256-GCM-SHA384:ECDHE-RSA-AES256-GCM-SHA384:ECDHE-ECDSA-CHACHA20-POLY1305:ECDHE-RSA-CHACHA20-POLY1305
    SSLHonorCipherOrder   on

    Header always set Strict-Transport-Security "max-age=15768000"

    RedirectMatch permanent ^.*$ https://chat.tejiaapi.com/my

    ErrorLog  /www/wwwlogs/my.tejiaapi.com-error.log
    CustomLog /www/wwwlogs/my.tejiaapi.com-access.log combined
</VirtualHost>
"""
with sftp.open(VHOST, "w") as f:
    f.write(new_content)
sftp.close()
print(f"[+] 写入新 vhost (RedirectMatch)")

run("apache configtest + graceful",
    "/www/server/apache/bin/apachectl configtest 2>&1 | tail -3; "
    "/www/server/apache/bin/apachectl -k graceful")

time.sleep(2)

# ---- 3. 验证全部 ----
run("test: my.tejiaapi.com/ → 应 301 → chat.tejiaapi.com/my",
    "curl -s -o /dev/null -w 'http_code=%{http_code} → %{redirect_url}\\n' https://my.tejiaapi.com/")

run("test: my.tejiaapi.com/static/my.html → 应 301 → chat.tejiaapi.com/my",
    "curl -s -o /dev/null -w 'http_code=%{http_code} → %{redirect_url}\\n' https://my.tejiaapi.com/static/my.html")

run("test: my.tejiaapi.com/anything → 应 301 → chat.tejiaapi.com/my",
    "curl -s -o /dev/null -w 'http_code=%{http_code} → %{redirect_url}\\n' https://my.tejiaapi.com/foo/bar/baz")

run("test: chat.tejiaapi.com/my → 200 (my.html 真内容)",
    "curl -s -o /dev/null -w 'http_code=%{http_code}\\n' https://chat.tejiaapi.com/my")

run("test: chat.tejiaapi.com/my 返回的 HTML 含 SSO 自动登录 JS",
    "curl -s https://chat.tejiaapi.com/my | grep -c 'exchange_owui_token'")

run("test: 容器 build 输出含 /my (UserMenu 链接已更新)",
    "docker exec aizh-openwebui grep -lr '\"/my\"' /app/build 2>&1 | head -3")

run("HTTP 健康",
    "curl -s -o /dev/null -w 'http_code=%{http_code}\\n' https://chat.tejiaapi.com/")

print("\n" + "=" * 60)
print("\n[+] 完成. 测试:")
print("  1. 浏览器无痕窗口刷 chat.tejiaapi.com 主页")
print("  2. 登录后头像菜单 → 点 '💰 我的余额 / 充值'")
print("  3. 应该 → /my → my.html → 自动 SSO 登录 → 显示余额页, 不要密码")
print("  4. (验证 redirect): 直接访问 my.tejiaapi.com → 自动 301 到 /my → 同样 SSO 自动登录")

ssh.close()
