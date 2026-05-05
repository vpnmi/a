"""替换 my.tejiaapi.com vhost 为纯 301 redirect → https://chat.tejiaapi.com/my."""
import io, sys, time, paramiko
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect("130.94.30.195", username="root", password="Vpn@070809", timeout=30)
sftp = ssh.open_sftp()


def run(label, cmd, timeout=30):
    print(f"\n==== {label} ====")
    _, out, err = ssh.exec_command(cmd, get_pty=True, timeout=timeout)
    print(out.read().decode(errors="replace").rstrip())
    e = err.read().decode(errors="replace")
    if e.strip(): print(f"[err] {e.rstrip()}")


VHOST = "/www/server/panel/vhost/apache/my.tejiaapi.com.conf"

new_content = """# HTTP -> 直接 301 跳到 chat.tejiaapi.com/my
<VirtualHost *:80>
    ServerName my.tejiaapi.com
    Redirect permanent / https://chat.tejiaapi.com/my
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

    Redirect permanent / https://chat.tejiaapi.com/my

    ErrorLog  /www/wwwlogs/my.tejiaapi.com-error.log
    CustomLog /www/wwwlogs/my.tejiaapi.com-access.log combined
</VirtualHost>
"""

# SFTP 写入新 vhost
with sftp.open(VHOST, "w") as f:
    f.write(new_content)
print(f"[+] 写入新 vhost {VHOST}")
sftp.close()

run("验证新 vhost",
    f"cat {VHOST}")

# Apache config 校验
run("apache config check",
    "apachectl configtest 2>&1 | tail -5")

# Reload Apache (graceful, 不打断现有连接)
run("reload Apache",
    "apachectl graceful 2>&1; sleep 1; systemctl is-active apache2 2>&1 || /etc/init.d/httpd status 2>&1 | head -3")

import time
time.sleep(2)

# 验证: 访问 my.tejiaapi.com 应该 301
run("外部访问 my.tejiaapi.com (期望 301 → chat.tejiaapi.com/my)",
    "curl -s -o /dev/null -w 'http_code=%{http_code} location=%{redirect_url}\\n' https://my.tejiaapi.com/")
run("外部访问 my.tejiaapi.com/static/my.html (老 URL, 也应 301)",
    "curl -s -o /dev/null -w 'http_code=%{http_code} location=%{redirect_url}\\n' https://my.tejiaapi.com/static/my.html")
run("访问 chat.tejiaapi.com/my (应 200, my.html 内容)",
    "curl -s -o /dev/null -w 'http_code=%{http_code}\\n' https://chat.tejiaapi.com/my")

ssh.close()
