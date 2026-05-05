"""
Use raw Python socket to manually complete SSH connection by pre-negotiating
the banner, then handing off to paramiko via a monkey-patched socket.
"""
import socket
import time
import io
import paramiko

hostname = '130.94.30.195'
port = 22
username = 'root'
password = 'Vpn@070809'

# Step 1: connect and exchange banners manually
sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
sock.settimeout(20)
sock.connect((hostname, port))
print(f"TCP connected to {hostname}:{port}")

# Send our SSH version string
our_version = b'SSH-2.0-OpenSSH_8.9\r\n'
sock.send(our_version)
print(f"Sent version: {our_version}")

# Read server banner
time.sleep(0.5)
banner_data = b''
while True:
    try:
        sock.settimeout(3)
        chunk = sock.recv(4096)
        if not chunk:
            break
        banner_data += chunk
        # Check if we have the banner line
        if b'\r\n' in banner_data or b'\n' in banner_data:
            # Read initial banner - may include KEX init
            break
    except socket.timeout:
        break

print(f"Got from server: {len(banner_data)} bytes")
first_line = banner_data.split(b'\n')[0]
print(f"Banner line: {first_line}")

# Extract the banner line and the remaining data
lines = banner_data.split(b'\r\n', 1)
server_banner = lines[0].decode('utf-8', errors='replace').strip()
remaining = lines[1] if len(lines) > 1 else b''
print(f"Server banner: {server_banner}")
print(f"Remaining KEX data: {len(remaining)} bytes")

# Now create a paramiko transport but with pre-consumed banner
# We need to feed the remaining data back to paramiko
class PreloadedSocket:
    """Wraps a socket with pre-buffered data already received."""
    def __init__(self, real_sock, preloaded):
        self._sock = real_sock
        self._buf = preloaded

    def recv(self, n):
        if self._buf:
            chunk = self._buf[:n]
            self._buf = self._buf[n:]
            return chunk
        return self._sock.recv(n)

    def send(self, data):
        return self._sock.send(data)

    def sendall(self, data):
        return self._sock.sendall(data)

    def settimeout(self, t):
        self._sock.settimeout(t)

    def fileno(self):
        return self._sock.fileno()

    def close(self):
        self._sock.close()

wrapped = PreloadedSocket(sock, remaining)

# Create paramiko transport with already-negotiated banner
t = paramiko.Transport(wrapped)
t.local_version = 'SSH-2.0-OpenSSH_8.9'
t._remote_version = server_banner
t.banner_timeout = 30

# Manually set the remote version to skip banner reading
# Patch the _check_banner method to skip it
original_check_banner = t._check_banner
def skip_banner(self_=None):
    pass
import types
t._check_banner = types.MethodType(lambda self_: None, t)

try:
    t.start_client(timeout=30)
    print("Transport started successfully")
except Exception as e:
    print(f"start_client error: {e}")
    import traceback; traceback.print_exc()
    sock.close()
    exit(1)

try:
    t.auth_password(username, password)
    print("Authentication successful!")
except Exception as e:
    print(f"Auth error: {e}")
    t.close()
    exit(1)

chan = t.open_session()
chan.exec_command('uname -a && id && python3 --version && echo "SSH_OK"')
chan.settimeout(15)

output = b''
while True:
    try:
        d = chan.recv(4096)
        if not d:
            break
        output += d
    except socket.timeout:
        break

print("=== Remote output ===")
print(output.decode())
t.close()
