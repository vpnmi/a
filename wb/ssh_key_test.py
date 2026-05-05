import asyncio
import asyncssh
import os

HOSTNAME = '130.94.30.195'
USERNAME = 'root'
KEY_PATH = os.path.expandvars(r'%USERPROFILE%\.ssh\bt_server')

async def main():
    try:
        conn = await asyncssh.connect(
            HOSTNAME, port=22, username=USERNAME,
            client_keys=[KEY_PATH],
            known_hosts=None,
            connect_timeout=30,
        )
        result = await conn.run('uname -a && python3 --version && id')
        print("=== SUCCESS (key auth) ===")
        print(result.stdout)
        conn.close()
    except Exception as e:
        print(f"Key auth failed: {type(e).__name__}: {e}")
        # Fallback to password
        print("Trying password auth...")
        try:
            conn = await asyncssh.connect(
                HOSTNAME, port=22, username=USERNAME,
                password='Vpn@070809',
                known_hosts=None,
                connect_timeout=30,
            )
            result = await conn.run('uname -a && id')
            print("=== SUCCESS (password auth) ===")
            print(result.stdout)
            conn.close()
        except Exception as e2:
            print(f"Password auth also failed: {type(e2).__name__}: {e2}")

asyncio.run(main())
