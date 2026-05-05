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

    async def cmd(c, t=60):
        r = await conn.run(c, check=False, timeout=t)
        return r.stdout.strip(), r.stderr.strip()

    print(">>> Restarting FastGPT containers...")
    out, err = await cmd("cd /opt/fastgpt && docker compose up -d 2>&1 | tail -20", 120)
    print(out or err)

    print("\n>>> Restarting aizhenghe containers...")
    out, err = await cmd("cd /opt/ai-platform/aizhenghe && docker compose up -d 2>&1 | tail -20", 120)
    print(out or err)

    print("\n>>> Waiting 8s for containers to start...")
    await asyncio.sleep(8)

    print("\n=== Running containers now ===")
    out, _ = await cmd("docker ps --format 'table {{.Names}}\\t{{.Status}}\\t{{.Ports}}' 2>/dev/null", 15)
    print(out)

    print("\n=== Port 3088 / 3080 check ===")
    out, _ = await cmd("ss -tlnp | grep -E ':3088|:3080' || echo 'not yet listening'")
    print(out)

    print("\n=== Test chat.tejiaapi.com locally ===")
    out, _ = await cmd("curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:3088/ 2>/dev/null || echo 'not responding yet'", 10)
    print("Port 3088:", out)
    out, _ = await cmd("curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:3080/ 2>/dev/null || echo 'not responding yet'", 10)
    print("Port 3080:", out)

    conn.close()
    print("\nAll done! Sites should be recovering.")

asyncio.run(main())
