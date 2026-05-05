import socket

def check_http(port):
    try:
        s = socket.socket()
        s.settimeout(8)
        s.connect(('130.94.30.195', port))
        req = f"GET / HTTP/1.0\r\nHost: 130.94.30.195:{port}\r\n\r\n"
        s.send(req.encode())
        import time; time.sleep(1)
        data = s.recv(512)
        s.close()
        return repr(data[:200])
    except Exception as e:
        return f"Error: {e}"

for port in [8888, 8080, 888, 80, 443]:
    print(f"Port {port}: {check_http(port)}")
