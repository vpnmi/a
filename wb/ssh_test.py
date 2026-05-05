import paramiko
import socket
import time
import sys

hostname = '130.94.30.195'
username = 'root'
password = 'Vpn@070809'
port = 22

# Custom socket that sends client version first
raw = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
raw.settimeout(30)
raw.connect((hostname, port))

# Small delay to let server settle
time.sleep(0.5)

t = paramiko.Transport(raw)
t.banner_timeout = 30
t.handshake_timeout = 30

try:
    t.start_client(timeout=30)
    print("Transport started")
except Exception as e:
    print(f"start_client failed: {e}")
    sys.exit(1)

try:
    t.auth_password(username, password)
    print("Auth succeeded")
except paramiko.AuthenticationException as e:
    print(f"Auth failed: {e}")
    t.close()
    sys.exit(1)

chan = t.open_session()
chan.exec_command('uname -a && python3 --version && echo DONE')
chan.settimeout(15)

out = b""
while True:
    try:
        chunk = chan.recv(4096)
        if not chunk:
            break
        out += chunk
    except socket.timeout:
        break

print("Output:", out.decode())
t.close()
