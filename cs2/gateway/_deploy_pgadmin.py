"""部署 pgAdmin: docker run + Apache vhost db.tejiaapi.com → 5050."""
import io, sys, time, paramiko
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect("130.94.30.195", username="root", password="Vpn@070809", timeout=30)
sftp = ssh.open_sftp()


def run(label, cmd, timeout=180):
    print(f"\n==== {label} ====")
    _, out, err = ssh.exec_command(cmd, get_pty=True, timeout=timeout)
    print(out.read().decode(errors="replace").rstrip())
    e = err.read().decode(errors="replace")
    if e.strip(): print(f"[err] {e.rstrip()}")


# 1. 起 pgadmin4 容器, 监听 127.0.0.1:5050 (内网, 让 Apache 反代)
run("起 pgadmin4",
    "docker rm -f aizh-pgadmin 2>/dev/null; "
    "mkdir -p /opt/ai-platform/aizhenghe/data/pgadmin; "
    "chown 5050:5050 /opt/ai-platform/aizhenghe/data/pgadmin; "
    "docker run -d --name aizh-pgadmin --restart unless-stopped "
    "--network aizhenghe-net "
    "-p 127.0.0.1:5050:80 "
    "-e PGADMIN_DEFAULT_EMAIL=admin@tejiaapi.com "
    "-e PGADMIN_DEFAULT_PASSWORD=asd123asd "
    "-e PGADMIN_CONFIG_SERVER_MODE=True "
    "-e PGADMIN_LISTEN_PORT=80 "
    "-v /opt/ai-platform/aizhenghe/data/pgadmin:/var/lib/pgadmin "
    "dpage/pgadmin4:latest 2>&1 | tail -3")

import time
time.sleep(15)

run("pgadmin 状态",
    "docker ps --filter name=aizh-pgadmin --format '{{.Names}} {{.Status}}'")

# 2. 加 Apache vhost db.tejiaapi.com
VHOST = "/www/server/panel/vhost/apache/db.tejiaapi.com.conf"
new_vhost = """<VirtualHost *:80>
    ServerName db.tejiaapi.com
    Redirect permanent / https://db.tejiaapi.com/
</VirtualHost>

<VirtualHost *:443>
    ServerName db.tejiaapi.com

    SSLEngine on
    SSLCertificateFile    /root/.acme.sh/tejiaapi.com_ecc/fullchain.cer
    SSLCertificateKeyFile /root/.acme.sh/tejiaapi.com_ecc/tejiaapi.com.key
    SSLProtocol           all -SSLv3 -TLSv1 -TLSv1.1
    SSLCipherSuite        ECDHE-ECDSA-AES128-GCM-SHA256:ECDHE-RSA-AES128-GCM-SHA256:ECDHE-ECDSA-AES256-GCM-SHA384:ECDHE-RSA-AES256-GCM-SHA384:ECDHE-ECDSA-CHACHA20-POLY1305:ECDHE-RSA-CHACHA20-POLY1305
    SSLHonorCipherOrder   on

    Header always set Strict-Transport-Security "max-age=15768000"

    ProxyPreserveHost On
    ProxyRequests Off
    SetEnv proxy-sendchunked 1

    ProxyPass        / http://127.0.0.1:5050/ timeout=300 connectiontimeout=30 keepalive=On
    ProxyPassReverse / http://127.0.0.1:5050/

    RequestHeader set X-Forwarded-Proto "https"
    RequestHeader set X-Real-IP "%{REMOTE_ADDR}s"

    ErrorLog  /www/wwwlogs/db.tejiaapi.com-error.log
    CustomLog /www/wwwlogs/db.tejiaapi.com-access.log combined
</VirtualHost>
"""
with sftp.open(VHOST, "w") as f:
    f.write(new_vhost)
sftp.close()
print(f"\n[+] 写入 vhost {VHOST}")

run("apache configtest + graceful",
    "/www/server/apache/bin/apachectl configtest 2>&1 | tail -3; "
    "/www/server/apache/bin/apachectl -k graceful")

time.sleep(2)

# 3. 测内网拉
run("内网测 pgadmin (期望 200/302)",
    "curl -s -o /dev/null -w 'http_code=%{http_code}\\n' http://127.0.0.1:5050/")

print("\n" + "=" * 60)
print("\n[+] pgAdmin 部署完毕. 完成最后一步:")
print("\n📌 Cloudflare DNS 加一条记录:")
print("   名称: db")
print("   类型: A")
print("   IPv4: 130.94.30.195")
print("   代理状态: 橙色云 (默认) 或 灰色 (DNS Only)")
print("\n📌 加完 DNS 等 1-2 分钟生效, 访问:")
print("   https://db.tejiaapi.com")
print("   登录: admin@tejiaapi.com / asd123asd")
print("\n📌 pgAdmin 里手动添加 PG server (因为容器隔离不能自动):")
print("   General → Name: openwebui-pg")
print("   Connection → Host: aizh-postgres  (因为 pgadmin 在同 docker network)")
print("   Port: 5432")
print("   Maintenance database: openwebui")
print("   Username: openwebui")
print("   Password: openwebui")

ssh.close()
