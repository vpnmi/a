import asyncio, asyncssh, os, sys
sys.path.insert(0, os.path.dirname(__file__))

KEY_PATH = os.path.expandvars(r'%USERPROFILE%\.ssh\bt_server')

async def main():
    conn = await asyncssh.connect(
        '130.94.30.195', port=22, username='root',
        client_keys=[KEY_PATH], known_hosts=None, connect_timeout=30
    )

    async def cmd(c):
        r = await conn.run(c, check=False)
        return r.stdout.strip()

    checks = [
        ('OS', 'cat /etc/os-release | grep PRETTY_NAME'),
        ('Python3', 'python3 --version; which python3'),
        ('pip3', 'pip3 --version 2>/dev/null || echo NOT_INSTALLED'),
        ('nginx', 'which nginx && nginx -v 2>&1 || echo NOT_INSTALLED'),
        ('Apache', 'which apache2 2>/dev/null && apache2 -v 2>&1 | head -1 || echo NOT_INSTALLED'),
        ('MySQL', 'mysql --version 2>/dev/null || echo NOT_INSTALLED'),
        ('Disk /', 'df -h / | tail -1'),
        ('RAM', "free -h | grep Mem"),
        ('/www exists', 'ls /www/wwwroot/ 2>/dev/null || echo "(empty or missing)"'),
        ('wb-web service', 'systemctl status wb-web.service 2>&1 | head -4 || echo NOT_EXISTS'),
        ('Port 80', "ss -tlnp | grep ':80 ' || echo not_listening"),
        ('Port 443', "ss -tlnp | grep ':443 ' || echo not_listening"),
        ('Port 8765', "ss -tlnp | grep '8765' || echo not_listening"),
        ('Running web', 'ps aux | grep -E "python|nginx|apache" | grep -v grep | head -8'),
        ('curl test self', 'curl -s -o /dev/null -w "%{http_code}" http://127.0.0.1/ 2>/dev/null || echo timeout'),
    ]

    for label, c in checks:
        out = await cmd(c)
        print(f"\n[{label}]\n{out}")

    conn.close()

asyncio.run(main())
