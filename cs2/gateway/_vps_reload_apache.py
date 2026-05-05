"""找宝塔 Apache reload 命令 + 应用."""
import io, sys, paramiko
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect("130.94.30.195", username="root", password="Vpn@070809", timeout=30)


def run(label, cmd, timeout=30):
    print(f"\n==== {label} ====")
    _, out, err = ssh.exec_command(cmd, get_pty=True, timeout=timeout)
    print(out.read().decode(errors="replace").rstrip())
    e = err.read().decode(errors="replace")
    if e.strip(): print(f"[err] {e.rstrip()}")


run("找 apachectl",
    "ls /www/server/apache/bin/apachectl 2>&1; ls /usr/sbin/apachectl 2>&1; "
    "which httpd 2>&1; which apache2 2>&1; find / -name 'apachectl' 2>/dev/null | head -5")

run("看 Apache 主进程二进制",
    "ps aux | grep -E 'httpd|apache' | grep -v grep | head -3")

# 先 configtest 再 graceful
run("configtest + graceful 用宝塔路径",
    "/www/server/apache/bin/apachectl configtest 2>&1 | tail -5; "
    "echo '---'; "
    "/www/server/apache/bin/apachectl -k graceful 2>&1; "
    "echo done")

import time
time.sleep(2)

run("外部访问 my.tejiaapi.com (期望 301 → chat.tejiaapi.com/my)",
    "curl -s -o /dev/null -w 'http_code=%{http_code} location=%{redirect_url}\\n' https://my.tejiaapi.com/")
run("外部访问 my.tejiaapi.com/static/my.html (老 URL)",
    "curl -s -o /dev/null -w 'http_code=%{http_code} location=%{redirect_url}\\n' https://my.tejiaapi.com/static/my.html")

ssh.close()
