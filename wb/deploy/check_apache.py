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

    async def cmd(c, t=15):
        r = await conn.run(c, check=False, timeout=t)
        return r.stdout.strip(), r.stderr.strip()

    print("=== Apache config test ===")
    out, err = await cmd("/www/server/apache/bin/httpd -t 2>&1")
    print(out or err)

    print("\n=== Apache virtual hosts ===")
    out, err = await cmd("/www/server/apache/bin/httpd -S 2>&1 | head -40")
    print(out or err)

    print("\n=== Apache error log (last 30 lines) ===")
    out, _ = await cmd("tail -30 /www/wwwlogs/apache_error_log 2>/dev/null || find /www/wwwlogs/ -name '*error*' -exec tail -10 {} \\; 2>/dev/null | head -30")
    print(out or "(no error log)")

    print("\n=== Apache access log test - chat.tejiaapi.com ===")
    out, _ = await cmd("tail -5 /www/wwwlogs/chat.tejiaapi.com.log 2>/dev/null || echo 'no chat log'")
    print(out)

    print("\n=== curl test sites ===")
    out, _ = await cmd("curl -s -o /dev/null -w 'chat.tejiaapi.com: %{http_code}\\n' http://chat.tejiaapi.com/ 2>/dev/null || echo 'curl failed'")
    print(out)

    print("\n=== /etc/nginx/nginx.conf check (may conflict) ===")
    out, _ = await cmd("cat /etc/nginx/nginx.conf 2>/dev/null | grep -E 'listen|include' | head -20 || echo 'no system nginx.conf'")
    print(out)

    print("\n=== Sites in /www/wwwroot ===")
    out, _ = await cmd("ls /www/wwwroot/")
    print(out)

    print("\n=== Apache conf.d / vhosts ===")
    out, _ = await cmd("ls /www/server/apache/conf/vhost/ 2>/dev/null | head -20 || ls /www/server/apache/conf.d/ 2>/dev/null | head -20")
    print(out)

    conn.close()

asyncio.run(main())
