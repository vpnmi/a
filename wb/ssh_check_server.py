import asyncio
import asyncssh

HOSTNAME = '130.94.30.195'
USERNAME = 'root'
PASSWORD = 'Vpn@070809'

async def run_cmd(conn, cmd):
    r = await conn.run(cmd, check=False)
    return r.stdout.strip(), r.stderr.strip()

async def main():
    conn = await asyncssh.connect(
        HOSTNAME, port=22, username=USERNAME, password=PASSWORD,
        known_hosts=None, connect_timeout=30
    )

    cmds = [
        ('OS info', 'cat /etc/os-release | head -5'),
        ('Disk space', 'df -h /'),
        ('Memory', 'free -h'),
        ('Python3', 'python3 --version; which python3'),
        ('pip3', 'pip3 --version 2>/dev/null || echo NOT_INSTALLED'),
        ('nginx', 'nginx -v 2>&1 || echo NOT_INSTALLED'),
        ('apache2', 'apache2 -v 2>&1 || echo NOT_INSTALLED'),
        ('MySQL/MariaDB', 'mysql --version 2>/dev/null || echo NOT_INSTALLED'),
        ('systemd', 'systemctl --version | head -1'),
        ('Existing /www', 'ls /www/wwwroot/ 2>/dev/null || echo EMPTY'),
        ('Existing service', 'systemctl status wb-web.service 2>&1 | head -5 || echo NOT_EXISTS'),
        ('Port 8765', 'ss -tlnp | grep 8765 || echo NOT_LISTENING'),
        ('Port 80/443', 'ss -tlnp | grep -E ":80 |:443 "'),
        ('Web server process', 'ps aux | grep -E "nginx|apache|python" | grep -v grep | head -10'),
    ]

    for label, cmd in cmds:
        out, err = await run_cmd(conn, cmd)
        print(f"\n=== {label} ===")
        if out: print(out)
        if err: print(f"  [err] {err}")

    conn.close()

asyncio.run(main())
