"""One-shot: SCP tarball to server, extract under /opt, sudo docker build. Password from env SSHPASS."""
import os
import shlex
import sys
import time

import paramiko
from scp import SCPClient

HOST = "81.68.81.201"
USER = "ubuntu"
LOCAL_TGZ = os.path.join(os.path.dirname(__file__), "new-api-main.tgz")
REMOTE_TGZ = "/home/ubuntu/new-api-main.tgz"


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")

    password = os.environ.get("SSHPASS", "")
    if not password:
        print("Set environment variable SSHPASS", file=sys.stderr)
        return 1
    if not os.path.isfile(LOCAL_TGZ):
        print("Missing", LOCAL_TGZ, file=sys.stderr)
        return 1

    ssh = paramiko.SSHClient()
    ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    ssh.connect(HOST, 22, USER, password, timeout=60)

    print("Uploading", LOCAL_TGZ, "...")
    with SCPClient(ssh.get_transport()) as scp:
        scp.put(LOCAL_TGZ, REMOTE_TGZ)
    print("Upload done.")

    inner = (
        f"set -e; rm -rf /opt/new-api-main; "
        f"tar xzf {shlex.quote(REMOTE_TGZ)} -C /opt; "
        f"cd /opt/new-api-main && docker build --progress=plain -t my-new-api:latest ."
    )
    remote = f"printf '%s\\n' {shlex.quote(password)} | sudo -S -p '' bash -lc {shlex.quote(inner)}"

    print("Remote docker build (this may take many minutes)...")
    _, stdout, stderr = ssh.exec_command(remote, get_pty=True)
    t0 = time.time()
    while True:
        if stdout.channel.recv_ready():
            sys.stdout.write(stdout.channel.recv(4096).decode(errors="replace"))
            sys.stdout.flush()
        if stderr.channel.recv_stderr_ready():
            sys.stderr.write(stderr.channel.recv_stderr(4096).decode(errors="replace"))
            sys.stderr.flush()
        if stdout.channel.exit_status_ready():
            break
        time.sleep(0.2)
        if time.time() - t0 > 7200:
            print("Timeout 2h", file=sys.stderr)
            return 124

    code = stdout.channel.recv_exit_status()
    if stderr.channel.recv_stderr_ready():
        sys.stderr.write(stderr.channel.recv_stderr(65536).decode(errors="replace"))
    ssh.close()
    print("Exit code:", code)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
