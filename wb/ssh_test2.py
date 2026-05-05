import paramiko
import socket
import time
import threading

hostname = '130.94.30.195'
username = 'root'
password = 'Vpn@070809'

# Patch paramiko to use older version string to avoid server filtering
paramiko.Transport._preferred_ciphers = (
    'aes128-ctr', 'aes192-ctr', 'aes256-ctr',
    'aes128-cbc', '3des-cbc',
)

client = paramiko.SSHClient()
client.set_missing_host_key_policy(paramiko.AutoAddPolicy())

errors = []

def connect():
    try:
        client.connect(
            hostname,
            port=22,
            username=username,
            password=password,
            timeout=30,
            banner_timeout=60,
            auth_timeout=30,
            look_for_keys=False,
            allow_agent=False,
        )
        stdin, stdout, stderr = client.exec_command('uname -a && python3 --version && whoami')
        out = stdout.read().decode()
        err = stderr.read().decode()
        print("=== SUCCESS ===")
        print("stdout:", out)
        print("stderr:", err)
        client.close()
    except Exception as e:
        errors.append(e)
        print(f"Error: {type(e).__name__}: {e}")

t = threading.Thread(target=connect)
t.start()
t.join(timeout=45)

if t.is_alive():
    print("Connection timed out after 45s")
elif errors:
    print("Failed:", errors[-1])
