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

    async def cmd(c, t=20):
        r = await conn.run(c, check=False, timeout=t)
        return r.stdout.strip(), r.stderr.strip()

    print("=== Port 35581 & 80 ===")
    out, _ = await cmd("ss -tlnp | grep -E ':35581|:80|:443'")
    print(out or "(nothing)")

    print("\n=== Nginx processes ===")
    out, _ = await cmd("ps aux | grep nginx | grep -v grep")
    print(out or "(none)")

    print("\n=== System nginx config ===")
    out, _ = await cmd("ls /etc/nginx/sites-enabled/ 2>/dev/null")
    print(out or "(empty)")

    print("\n=== Baota nginx ===")
    out, _ = await cmd("ls /www/server/nginx/sbin/ 2>/dev/null && /www/server/nginx/sbin/nginx -v 2>&1 || echo 'no bt-nginx'")
    print(out)

    print("\n>>> FIXING: Stop system nginx, restart Baota nginx...")
    # Stop the apt nginx we accidentally installed (it conflicts with Baota)
    await cmd("systemctl stop nginx 2>/dev/null; systemctl disable nginx 2>/dev/null", 15)
    print("  System nginx stopped.")

    # Restart Baota's own services
    out, _ = await cmd("/etc/init.d/bt restart 2>&1 | tail -5", 30)
    print("  BT restart:", out)

    await asyncio.sleep(4)

    print("\n=== Port status after fix ===")
    out, _ = await cmd("ss -tlnp | grep -E ':35581|:80|:443'")
    print(out or "(still nothing)")

    print("\n=== BT panel status ===")
    out, _ = await cmd("systemctl status bt --no-pager | head -6")
    print(out)

    conn.close()
    print("\nDone. Try refreshing https://bt.tejiaapi.com:35581/kelaiman")

asyncio.run(main())
