import asyncio, asyncssh, os

KEY_PATH = os.path.expandvars(r'%USERPROFILE%\.ssh\bt_server')

async def connect():
    for attempt in range(15):
        try:
            conn = await asyncssh.connect(
                '130.94.30.195', port=22, username='root',
                client_keys=[KEY_PATH], known_hosts=None,
                connect_timeout=30, keepalive_interval=10,
            )
            print(f"Connected (attempt {attempt+1})")
            return conn
        except Exception as e:
            print(f"  attempt {attempt+1}: {e}, retry 15s...")
            await asyncio.sleep(15)
    raise RuntimeError("Cannot connect")

async def cmd(conn, c, t=120):
    r = await conn.run(c, check=False, timeout=t)
    return r.stdout.strip(), r.stderr.strip()

async def main():
    # Fix aizhenghe conflict
    print("\n[1/3] Fix aizh-token-manager conflict + restart aizhenghe...")
    conn = await connect()
    out, err = await cmd(conn, "docker rm -f aizh-token-manager 2>&1 && docker container prune -f 2>&1 | tail -2", 30)
    print(out or err)
    conn.close()

    await asyncio.sleep(3)

    conn = await connect()
    out, err = await cmd(conn, "cd /opt/ai-platform/aizhenghe && docker compose up -d 2>&1 | tail -20", 180)
    print(out or err)
    conn.close()

    await asyncio.sleep(5)

    # clove
    print("\n[2/3] clove...")
    conn = await connect()
    out, err = await cmd(conn, "cd /opt/ai-platform/clove && docker compose up -d 2>&1 | tail -10", 120)
    print("clove:", out or err)
    conn.close()

    await asyncio.sleep(3)

    # webtoapi
    print("\n[3/3] webtoapi...")
    conn = await connect()
    out, err = await cmd(conn, "cd /opt/webtoapi && docker compose up -d 2>&1 | tail -10", 120)
    print("webtoapi:", out or err)
    conn.close()

    print("\nWaiting 15s...")
    await asyncio.sleep(15)

    # Final status
    print("\n=== FINAL STATUS ===")
    conn = await connect()

    print("\n[All containers]")
    out, _ = await cmd(conn, "docker ps --format 'table {{.Names}}\\t{{.Status}}\\t{{.Ports}}'", 20)
    print(out)

    print("\n[Exited containers]")
    out, _ = await cmd(conn, "docker ps -a --filter status=exited --format '{{.Names}}\\t{{.Status}}'", 10)
    print(out or "(none!)")

    print("\n[Ports 3088 / 3080 / 3300]")
    out, _ = await cmd(conn, "ss -tlnp | grep -E ':(3088|3080|3300) ' | awk '{print $4}'", 10)
    print(out or "not listening yet")

    print("\n[Apache]")
    out, _ = await cmd(conn, "systemctl is-active httpd", 10)
    print(out)

    conn.close()
    print("\nAll done!")

asyncio.run(main())
