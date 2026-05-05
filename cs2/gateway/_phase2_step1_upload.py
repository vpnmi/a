"""Phase 2 Step 1: 只 SCP 上传两个镜像 tar 到 VPS, 不动任何容器."""
import io, os, sys, time, paramiko
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect("130.94.30.195", username="root", password="Vpn@070809", timeout=30)
ssh.get_transport().set_keepalive(15)
sftp = ssh.open_sftp()

LOCAL_DIR = "c:/Users/li/Desktop/curosr/cs2/gateway"
FILES = [
    (f"{LOCAL_DIR}/_openwebui_tj_v1.tar.gz", "/root/_openwebui_tj_v1.tar.gz"),
    (f"{LOCAL_DIR}/_gateway_p1.tar.gz",      "/root/_gateway_p1.tar.gz"),
]


def upload(local, remote):
    sz = os.path.getsize(local)
    last_pct = [-5]
    t0 = time.time()
    def cb(transferred, total):
        pct = int(transferred * 100 / total)
        if pct >= last_pct[0] + 5:
            last_pct[0] = pct
            elapsed = time.time() - t0
            speed = transferred / elapsed / 1024 / 1024 if elapsed else 0
            eta = (total - transferred) / (transferred / elapsed) if transferred else 0
            print(f"  [{pct:3d}%] {transferred/1024/1024:.0f}/{total/1024/1024:.0f} MB  {speed:.2f} MB/s  elapsed {elapsed:.0f}s  eta {eta:.0f}s", flush=True)
    print(f"\n[+] {local} -> {remote} ({sz/1024/1024:.0f} MB)", flush=True)
    sftp.put(local, remote, callback=cb)
    print(f"[+] OK {time.time()-t0:.0f}s", flush=True)


for local, remote in FILES:
    upload(local, remote)

print("\n[+] 全部上传完. 远端文件:", flush=True)
_, out, _ = ssh.exec_command("ls -lh /root/_openwebui_tj_v1.tar.gz /root/_gateway_p1.tar.gz", timeout=10)
print(out.read().decode(errors="replace"))

sftp.close()
ssh.close()
