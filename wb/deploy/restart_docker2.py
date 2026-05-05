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

    async def cmd(c, t=120):
        r = await conn.run(c, check=False, timeout=t)
        return r.stdout.strip(), r.stderr.strip()

    print(">>> Remove exited/dead containers...")
    out, err = await cmd("docker container prune -f 2>&1")
    print(out or err)

    print("\n>>> Restart FastGPT with force-recreate...")
    out, err = await cmd("cd /opt/fastgpt && docker compose up -d --force-recreate 2>&1 | tail -25", 180)
    print(out or err)

    print("\n>>> Restart aizhenghe with force-recreate...")
    out, err = await cmd("cd /opt/ai-platform/aizhenghe && docker compose up -d --force-recreate 2>&1 | tail -25", 180)
    print(out or err)

    print("\n>>> Wait 10s for services to start...")
    await asyncio.sleep(10)

    print("\n=== All running containers ===")
    out, _ = await cmd("docker ps --format 'table {{.Names}}\\t{{.Status}}\\t{{.Ports}}'", 15)
    print(out)

    print("\n=== Port 3088 / 3080 ===")
    out, _ = await cmd("ss -tlnp | grep -E ':3088 |:3080 ' || echo 'not yet'", 10)
    print(out)

    print("\n=== Exited containers remaining ===")
    out, _ = await cmd("docker ps -a --filter status=exited --format '{{.Names}} {{.Status}}' | head -10", 10)
    print(out or "(none - all running!)")

    conn.close()

asyncio.run(main())
