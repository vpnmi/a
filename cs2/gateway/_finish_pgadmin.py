"""完成 pgAdmin 部署: 写 vhost + reload Apache + 验证."""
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


run("pgadmin 状态",
    "docker ps --filter name=aizh-pgadmin --format '{{.Names}} {{.Status}}'")

run("内网 5050 测",
    "curl -s -o /dev/null -w 'http_code=%{http_code}\\n' http://127.0.0.1:5050/login")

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

run("vhost 通过 IP 测 (Host header = db.tejiaapi.com)",
    "curl -s -o /dev/null -w 'http_code=%{http_code}\\n' "
    "-H 'Host: db.tejiaapi.com' --resolve db.tejiaapi.com:443:127.0.0.1 -k "
    "https://db.tejiaapi.com/login")

ssh.close()
