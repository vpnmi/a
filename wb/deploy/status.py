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
            return conn
        except Exception as e:
            print(f"  attempt {attempt+1}: {e}, retry 15s...")
            await asyncio.sleep(15)
    raise RuntimeError("Cannot connect")

async def cmd(conn, c, t=30):
    r = await conn.run(c, check=False, timeout=t)
    return r.stdout.strip(), r.stderr.strip()

async def main():
    conn = await connect()
    print("Connected!\n")

    out, _ = await cmd(conn, "docker ps --format 'table {{.Names}}\\t{{.Status}}\\t{{.Ports}}'", 25)
    print("[All Running Containers]")
    print(out)

    out, _ = await cmd(conn, "docker ps -a --filter status=exited --format '{{.Names}}'", 10)
    print("\n[Exited containers]")
    print(out or "(none - all running!)")

    out, _ = await cmd(conn, "ss -tlnp | grep -E ':(80|443|3088|3080|3300|35581) ' | awk '{print $4}' | sort", 10)
    print("\n[Key ports]")
    print(out or "(none)")

    conn.close()

asyncio.run(main())
