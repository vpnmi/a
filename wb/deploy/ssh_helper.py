import asyncio
import asyncssh
import os

HOSTNAME = '130.94.30.195'
USERNAME = 'root'
KEY_PATH = os.path.expandvars(r'%USERPROFILE%\.ssh\bt_server')

async def get_conn():
    return await asyncssh.connect(
        HOSTNAME, port=22, username=USERNAME,
        client_keys=[KEY_PATH],
        known_hosts=None,
        connect_timeout=30,
    )

async def run(cmd, check=False):
    conn = await get_conn()
    r = await conn.run(cmd, check=check)
    conn.close()
    return r.stdout.strip(), r.stderr.strip()
