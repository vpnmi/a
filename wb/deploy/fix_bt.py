import asyncio, asyncssh, os

KEY_PATH = os.path.expandvars(r'%USERPROFILE%\.ssh\bt_server')

async def main():
    conn = None
    for attempt in range(8):
        try:
            conn = await asyncssh.connect(
                '130.94.30.195', port=22, username='root',
                client_keys=[KEY_PATH], known_hosts=None, connect_timeout=30,
                keepalive_interval=15,
            )
            break
        except Exception as e:
            print(f"  attempt {attempt+1} failed: {e}, retry 15s...")
            await asyncio.sleep(15)
    if not conn:
        print("Cannot connect"); return

    async def cmd(c, t=30):
        r = await conn.run(c, check=False, timeout=t)
        return r.stdout.strip(), r.stderr.strip(), r.returncode

    print("=== Baota panel status ===")
    out, err, _ = await cmd("systemctl status bt 2>&1 | head -15 || bt status 2>&1 | head -10 || echo 'no bt service found'", 20)
    print(out or err)

    print("\n=== BT process ===")
    out, _, _ = await cmd("ps aux | grep -E 'BT|panel|bt_' | grep -v grep | head -10")
    print(out or "(none)")

    print("\n=== Port 35581 ===")
    out, _, _ = await cmd("ss -tlnp | grep 35581 || echo 'not listening'")
    print(out)

    print("\n=== Nginx status ===")
    out, _, _ = await cmd("systemctl status nginx --no-pager | head -6")
    print(out)

    print("\n>>> Restarting Baota panel...")
    out, err, rc = await cmd("bt restart 2>&1 || service bt-panel restart 2>&1 || /etc/init.d/bt restart 2>&1 || systemctl restart bt 2>&1 || echo 'Could not restart via standard methods'", 30)
    print(out or err)

    await asyncio.sleep(5)

    print("\n=== Port 35581 after restart ===")
    out, _, _ = await cmd("ss -tlnp | grep 35581 || echo 'still not listening'")
    print(out)

    print("\n=== BT panel dir ===")
    out, _, _ = await cmd("ls /www/server/panel/ 2>/dev/null | head -5 || echo 'not found'")
    print(out)

    conn.close()

asyncio.run(main())
