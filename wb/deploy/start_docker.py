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
    # Step 1: prune + start fastgpt
    print("\n[1/4] Prune + FastGPT...")
    conn = await connect()
    out, err = await cmd(conn, "docker container prune -f 2>&1 && cd /opt/fastgpt && docker compose up -d 2>&1 | tail -15", 180)
    print(out or err)
    conn.close()

    await asyncio.sleep(5)

    # Step 2: aizhenghe
    print("\n[2/4] aizhenghe containers...")
    conn = await connect()
    out, err = await cmd(conn, "cd /opt/ai-platform/aizhenghe && docker compose up -d 2>&1 | tail -15", 180)
    print(out or err)
    conn.close()

    await asyncio.sleep(5)

    # Step 3: clove + webtoapi
    print("\n[3/4] clove + webtoapi...")
    conn = await connect()
    out, err = await cmd(conn, "cd /opt/ai-platform/clove && docker compose up -d 2>&1 | tail -5", 60)
    print("clove:", out or err)
    out, err = await cmd(conn, "cd /opt/webtoapi && docker compose up -d 2>&1 | tail -5", 60)
    print("webtoapi:", out or err)
    conn.close()

    print("\nWaiting 15s for all services...")
    await asyncio.sleep(15)

    # Step 4: final status
    print("\n[4/4] Final status...")
    conn = await connect()
    out, _ = await cmd(conn, "docker ps --format 'table {{.Names}}\\t{{.Status}}\\t{{.Ports}}'", 15)
    print("\n[Running containers]")
    print(out)

    out, _ = await cmd(conn, "docker ps -a --filter status=exited --format '{{.Names}}\\t{{.Status}}' 2>/dev/null", 10)
    print("\n[Exited containers]")
    print(out or "(none - all running!)")

    out, _ = await cmd(conn, "ss -tlnp | awk 'NR>1{print $4}' | sort -t: -k2 -n | uniq", 10)
    print("\n[Listening ports]")
    print(out)
    conn.close()

    print("\nDone.")

asyncio.run(main())
