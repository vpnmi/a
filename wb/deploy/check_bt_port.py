import asyncio, asyncssh, os

KEY_PATH = os.path.expandvars(r'%USERPROFILE%\.ssh\bt_server')

async def main():
    for attempt in range(6):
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

    async def cmd(c, t=10):
        r = await conn.run(c, check=False, timeout=t)
        return r.stdout.strip(), r.stderr.strip()

    # Simple nc test - faster than curl
    print("=== TCP test port 35581 ===")
    out, err = await cmd("timeout 3 bash -c 'echo -e \"GET / HTTP/1.0\\r\\n\" > /dev/tcp/127.0.0.1/35581' && echo 'TCP OK' || echo 'TCP FAILED'")
    print(out or err)

    print("\n=== BT Panel processes ===")
    out, _ = await cmd("ps aux | grep -E 'BT-Panel|BT-Task' | grep -v grep")
    print(out or "(none)")

    print("\n=== Recent BT panel errors ===")
    out, _ = await cmd("journalctl -u bt --no-pager -n 15 --since '10 min ago' 2>/dev/null | tail -15 || echo 'no journal'")
    print(out)

    # Check if system nginx is really stopped
    print("\n=== System nginx status ===")
    out, _ = await cmd("systemctl is-active nginx 2>/dev/null && echo 'STILL RUNNING' || echo 'stopped'")
    print(out)

    print("\n=== All listening ports summary ===")
    out, _ = await cmd("ss -tlnp | awk '{print $4, $6}' | grep -v Local")
    print(out)

    conn.close()

asyncio.run(main())
