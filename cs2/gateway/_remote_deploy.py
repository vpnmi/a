"""一次性: SCP 两个文件到 VPS, 然后 SSH 跑 redeploy.sh, 流式打印输出."""
import io
import sys
import time
import paramiko

# Windows 控制台默认 GBK, 强行换 UTF-8 防 emoji 崩
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding="utf-8", errors="replace")

HOST = "130.94.30.195"
USER = "root"
PASS = "Vpn@070809"

LOCAL_TAR = r"c:/Users/li/Desktop/curosr/cs2/gateway/_gateway_p0fix3.tar.gz"
LOCAL_SH  = r"c:/Users/li/Desktop/curosr/cs2/gateway/redeploy.sh"
REMOTE_TAR = "/root/_gateway_p0fix3.tar.gz"
REMOTE_SH  = "/root/redeploy.sh"


def main():
    print(f"[+] 连接 {USER}@{HOST}...", flush=True)
    ssh = paramiko.SSHClient()
    ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    ssh.connect(HOST, username=USER, password=PASS, timeout=30)
    print("[+] SSH 连上", flush=True)

    sftp = ssh.open_sftp()
    for local, remote in [(LOCAL_TAR, REMOTE_TAR), (LOCAL_SH, REMOTE_SH)]:
        t0 = time.time()
        print(f"[+] 上传 {local} -> {remote} ...", flush=True)
        sftp.put(local, remote)
        size = sftp.stat(remote).st_size
        print(f"    OK {size/1024/1024:.1f} MB, {time.time()-t0:.1f}s", flush=True)
    sftp.close()

    print("[+] 跑 bash /root/redeploy.sh ...", flush=True)
    print("=" * 60, flush=True)
    stdin, stdout, stderr = ssh.exec_command("bash /root/redeploy.sh", get_pty=True)
    for line in iter(stdout.readline, ""):
        if not line:
            break
        sys.stdout.write(line)
        sys.stdout.flush()
    rc = stdout.channel.recv_exit_status()
    err = stderr.read().decode(errors="replace")
    if err.strip():
        print("--- STDERR ---", flush=True)
        print(err, flush=True)
    print("=" * 60, flush=True)
    print(f"[+] 远端脚本退出码: {rc}", flush=True)

    ssh.close()
    sys.exit(rc)


if __name__ == "__main__":
    main()
