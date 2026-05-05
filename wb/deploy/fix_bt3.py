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

    async def cmd(c, t=15):
        r = await conn.run(c, check=False, timeout=t)
        return r.stdout.strip(), r.stderr.strip()

    print("=== Docker containers ===")
    out, _ = await cmd("docker ps --format 'table {{.Names}}\\t{{.Image}}\\t{{.Ports}}' 2>/dev/null || echo 'docker not found'")
    print(out)

    print("\n=== Nginx docker config (if any) ===")
    out, _ = await cmd("docker inspect $(docker ps -q --filter 'ancestor=nginx' 2>/dev/null) 2>/dev/null | python3 -c \"import json,sys; d=json.load(sys.stdin); [print(c.get('Name',''), c.get('HostConfig',{}).get('PortBindings','')) for c in d]\" 2>/dev/null || echo 'no nginx container or not running'")
    print(out)

    print("\n=== Check if BT-Panel accessible locally ===")
    out, _ = await cmd("curl -sk -o /dev/null -w '%{http_code}' https://127.0.0.1:35581/kelaiman 2>/dev/null || curl -sk -o /dev/null -w '%{http_code}' http://127.0.0.1:35581/ 2>/dev/null")
    print("HTTP status:", out or "no response")

    print("\n=== Apache (httpd) vhosts ===")
    out, _ = await cmd("apachectl -S 2>&1 | head -20 || httpd -S 2>&1 | head -20 || echo 'no apachectl'")
    print(out)

    print("\n=== BT panel log (last 10 lines) ===")
    out, _ = await cmd("tail -10 /www/server/panel/logs/request.log 2>/dev/null || tail -10 /www/server/panel/logs/error.log 2>/dev/null || echo 'no panel logs'")
    print(out)

    conn.close()

asyncio.run(main())
