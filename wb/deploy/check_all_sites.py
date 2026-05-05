import asyncio, asyncssh, os

KEY_PATH = os.path.expandvars(r'%USERPROFILE%\.ssh\bt_server')

async def main():
    for attempt in range(8):
        try:
            conn = await asyncssh.connect(
                '130.94.30.195', port=22, username='root',
                client_keys=[KEY_PATH], known_hosts=None,
                connect_timeout=30, keepalive_interval=10,
            )
            break
        except Exception as e:
            print(f"  attempt {attempt+1}: {e}, retry 15s...")
            await asyncio.sleep(15)

    async def cmd(c, t=15):
        r = await conn.run(c, check=False, timeout=t)
        return r.stdout.strip(), r.stderr.strip()

    print("=== Apache status ===")
    out, err = await cmd("systemctl status httpd 2>/dev/null || systemctl status apache2 2>/dev/null || apachectl status 2>/dev/null | head -10")
    print(out or err)

    print("\n=== Ports 80/443 ===")
    out, _ = await cmd("ss -tlnp | grep -E ':80 |:443 '")
    print(out or "(nothing on 80/443!)")

    print("\n=== System nginx status ===")
    out, _ = await cmd("systemctl is-active nginx 2>/dev/null; systemctl status nginx --no-pager 2>/dev/null | head -5")
    print(out)

    print("\n=== Apache config test ===")
    out, err = await cmd("apachectl configtest 2>&1 || httpd -t 2>&1")
    print(out or err)

    print("\n=== Apache error log (last 20) ===")
    out, _ = await cmd("tail -20 /www/wwwlogs/apache_error_log 2>/dev/null || tail -20 /var/log/apache2/error.log 2>/dev/null || tail -20 /etc/httpd/logs/error_log 2>/dev/null || echo 'no apache log found'", 10)
    print(out)

    print("\n=== Apache vhosts ===")
    out, _ = await cmd("apachectl -S 2>&1 | head -30 || httpd -S 2>&1 | head -30")
    print(out)

    print("\n=== Docker containers status ===")
    out, _ = await cmd("docker ps --format 'table {{.Names}}\\t{{.Status}}\\t{{.Ports}}' 2>/dev/null | head -20")
    print(out)

    conn.close()

asyncio.run(main())
