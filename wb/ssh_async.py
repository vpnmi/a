import asyncio
import asyncssh

async def run():
    try:
        conn = await asyncssh.connect(
            '130.94.30.195',
            port=22,
            username='root',
            password='Vpn@070809',
            known_hosts=None,
            connect_timeout=30,
        )
        result = await conn.run('uname -a && python3 --version && id')
        print("=== SUCCESS ===")
        print(result.stdout)
        conn.close()
    except Exception as e:
        print(f"Error: {type(e).__name__}: {e}")

asyncio.run(run())
