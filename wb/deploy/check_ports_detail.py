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

    print("=== FastGPT docker-compose ports section ===")
    out, _ = await cmd("grep -A3 'ports:' /opt/fastgpt/docker-compose.yml 2>/dev/null | head -30")
    print(out)

    print("\n=== aizhenghe docker-compose ports section ===")
    out, _ = await cmd("grep -A3 'ports:' /opt/ai-platform/aizhenghe/docker-compose.yml 2>/dev/null | head -40")
    print(out)

    print("\n=== All current listening ports ===")
    out, _ = await cmd("ss -tlnp | awk 'NR>1{print $4}' | sort -t: -k2 -n", 10)
    print(out)

    print("\n=== Exited containers ===")
    out, _ = await cmd("docker ps -a --filter status=exited --format '{{.Names}}\\t{{.Status}}'", 10)
    print(out or "(none)")

    # Force start remaining failed containers
    print("\n>>> Remove remaining exited containers and restart...")
    out, err = await cmd("docker container prune -f 2>&1", 15)
    print(out)

    # Restart aizhenghe again
    out, err = await cmd("cd /opt/ai-platform/aizhenghe && docker compose up -d 2>&1 | tail -20", 120)
    print(out or err)

    await asyncio.sleep(5)

    print("\n=== Running containers (final) ===")
    out, _ = await cmd("docker ps --format 'table {{.Names}}\\t{{.Status}}\\t{{.Ports}}'", 15)
    print(out)

    conn.close()

asyncio.run(main())
