import socket

ports = [8888, 7800, 8080, 888, 5000, 3306, 6379]
for port in ports:
    try:
        s = socket.socket()
        s.settimeout(5)
        result = s.connect_ex(('130.94.30.195', port))
        s.close()
        status = "OPEN" if result == 0 else "CLOSED"
        print(f"Port {port}: {status} (code={result})")
    except Exception as e:
        print(f"Port {port}: Error {e}")
