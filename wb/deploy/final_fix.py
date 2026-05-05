import asyncio, asyncssh, os

KEY_PATH = os.path.expandvars(r'%USERPROFILE%\.ssh\bt_server')

async def main():
    for attempt in range(10):
        try:
            conn = await asyncssh.connect(
                '130.94.30.195', port=22, username='root',
                client_keys=[KEY_PATH], known_hosts=None,
                connect_timeout=30, keepalive_interval=10,
            )
            print(f"Connected on attempt {attempt+1}")
            break
        except Exception as e:
            print(f"  attempt {attempt+1}: {e}, retry 15s...")
            await asyncio.sleep(15)

    async def cmd(c, t=30):
        r = await conn.run(c, check=False, timeout=t)
        return r.stdout.strip(), r.stderr.strip()

    # Get port config for gateway and openwebui
    print("=== aizh-gateway & aizh-openwebui port config ===")
    out, _ = await cmd(
        "grep -B5 -A5 'gateway\\|openwebui\\|newapi' /opt/ai-platform/aizhenghe/docker-compose.yml "
        "2>/dev/null | grep -E 'container_name|ports|\\-.*:' | head -30"
    )
    print(out or "(not found)")

    # Check what containers are stopped
    print("\n=== Exited containers ===")
    out, _ = await cmd("docker ps -a --filter status=exited --format 'table {{.Names}}\\t{{.Status}}'")
    print(out or "(none)")

    # Remove and restart
    print("\n>>> Prune + restart aizhenghe...")
    await cmd("docker container prune -f 2>&1", 15)
    out, err = await cmd(
        "cd /opt/ai-platform/aizhenghe && docker compose up -d 2>&1 | tail -15",
        120
    )
    print(out or err)

    await asyncio.sleep(8)

    print("\n=== All running containers ===")
    out, _ = await cmd(
        "docker ps --format 'table {{.Names}}\\t{{.Status}}\\t{{.Ports}}'",
        15
    )
    print(out)

    print("\n=== Port 3088 / 3080 / 3300 now ===")
    out, _ = await cmd("ss -tlnp | grep -E ':(3088|3080|3300) '", 10)
    print(out or "none of these ports listening")

    conn.close()

asyncio.run(main())
