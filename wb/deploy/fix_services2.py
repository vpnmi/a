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

    print("=== FastGPT docker-compose (port mappings) ===")
    out, _ = await cmd("grep -E 'ports|image|container_name' /opt/fastgpt/docker-compose.yml 2>/dev/null | head -30")
    print(out or "(not found)")

    print("\n=== aizhenghe docker-compose (port mappings) ===")
    out, _ = await cmd("grep -E 'ports|image|container_name' /opt/ai-platform/aizhenghe/docker-compose.yml 2>/dev/null | head -30")
    print(out or "(not found)")

    print("\n=== owbuild docker-compose ===")
    out, _ = await cmd("grep -E 'ports|image|container_name' /opt/owbuild/docker-compose.yaml 2>/dev/null | head -20")
    print(out or "(not found)")

    print("\n=== webtoapi docker-compose ===")
    out, _ = await cmd("grep -E 'ports|image|container_name' /opt/webtoapi/docker-compose.yml 2>/dev/null | head -20")
    print(out or "(not found)")

    print("\n=== All stopped/exited Docker containers ===")
    out, _ = await cmd("docker ps -a --filter status=exited --filter status=created --format 'table {{.Names}}\\t{{.Status}}\\t{{.Image}}' 2>/dev/null | head -20")
    print(out or "(none)")

    print("\n=== pgsql service error ===")
    out, _ = await cmd("systemctl status pgsql --no-pager 2>&1 | head -15")
    print(out)

    # Try to restart pgsql
    print("\n>>> Restarting pgsql service...")
    out, err = await cmd("systemctl start pgsql 2>&1 || service pgsql start 2>&1 || /etc/init.d/pgsql start 2>&1", 20)
    print(out or err or "(no output)")

    await asyncio.sleep(3)
    out, _ = await cmd("systemctl is-active pgsql 2>/dev/null")
    print("pgsql status:", out)

    conn.close()

asyncio.run(main())
