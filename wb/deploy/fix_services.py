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

    # What vhost configs proxy to 3088 / 3080?
    print("=== Vhosts proxying to 3088 ===")
    out, _ = await cmd("grep -r '3088' /www/server/panel/vhost/apache/ 2>/dev/null | head -10")
    print(out or "(none)")

    print("\n=== Vhosts proxying to 3080 ===")
    out, _ = await cmd("grep -r '3080' /www/server/panel/vhost/apache/ 2>/dev/null | head -10")
    print(out or "(none)")

    print("\n=== All services listening now (3000-3999 range) ===")
    out, _ = await cmd("ss -tlnp | grep -E ':(3[0-9]{3}) '")
    print(out or "(nothing in 3000-3999)")

    print("\n=== All services (any port) ===")
    out, _ = await cmd("ss -tlnp | awk 'NR>1{print $4, $6}'")
    print(out)

    print("\n=== Systemd services that may be chat/app ===")
    out, _ = await cmd("systemctl list-units --type=service --state=active 2>/dev/null | grep -v 'systemd\\|dbus\\|network\\|cron\\|rsyslog\\|btmp\\|ssh\\|getty' | head -20")
    print(out)

    print("\n=== Failed services ===")
    out, _ = await cmd("systemctl list-units --type=service --state=failed 2>/dev/null | head -20")
    print(out or "(none failed)")

    print("\n=== pm2 processes ===")
    out, err = await cmd("pm2 list 2>/dev/null || echo 'no pm2'")
    print(out or err)

    print("\n=== node processes ===")
    out, _ = await cmd("ps aux | grep node | grep -v grep | head -10")
    print(out or "(no node)")

    print("\n=== docker-compose files ===")
    out, _ = await cmd("find /root /www /opt /home -name 'docker-compose.yml' -o -name 'docker-compose.yaml' 2>/dev/null | head -10")
    print(out)

    conn.close()

asyncio.run(main())
