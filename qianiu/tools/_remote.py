"""SSH remote runner used during the FastGPT migration.

Reads connection from env:
  REMOTE_HOST   default 130.94.30.195
  REMOTE_USER   default root
  REMOTE_PORT   default 22
  REMOTE_PASS   required

Usage:
  python tools/_remote.py exec "<bash command>"
  python tools/_remote.py put  <local> <remote>
  python tools/_remote.py get  <remote> <local>
"""
from __future__ import annotations
import os, sys, posixpath, stat
import paramiko

HOST = os.environ.get("REMOTE_HOST", "130.94.30.195")
USER = os.environ.get("REMOTE_USER", "root")
PORT = int(os.environ.get("REMOTE_PORT", "22"))
PASS = os.environ.get("REMOTE_PASS")
if not PASS:
    sys.stderr.write("REMOTE_PASS env var is required\n")
    sys.exit(2)


def _client() -> paramiko.SSHClient:
    c = paramiko.SSHClient()
    c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    c.connect(HOST, port=PORT, username=USER, password=PASS,
              timeout=20, banner_timeout=20, auth_timeout=20,
              allow_agent=False, look_for_keys=False)
    return c


def cmd_exec(command: str) -> int:
    c = _client()
    try:
        chan = c.get_transport().open_session()
        chan.get_pty()  # so commands like docker work even if they probe tty
        chan.exec_command(command)
        # stream output
        out = b""
        err = b""
        while True:
            if chan.recv_ready():
                data = chan.recv(65536)
                out += data
                sys.stdout.buffer.write(data)
                sys.stdout.buffer.flush()
            if chan.recv_stderr_ready():
                data = chan.recv_stderr(65536)
                err += data
                sys.stderr.buffer.write(data)
                sys.stderr.buffer.flush()
            if chan.exit_status_ready() and not chan.recv_ready() and not chan.recv_stderr_ready():
                break
        rc = chan.recv_exit_status()
        return rc
    finally:
        c.close()


def cmd_put(local: str, remote: str) -> int:
    c = _client()
    try:
        sftp = c.open_sftp()
        sftp.put(local, remote)
        print(f"put {local} -> {remote}")
        return 0
    finally:
        c.close()


def cmd_get(remote: str, local: str) -> int:
    c = _client()
    try:
        sftp = c.open_sftp()
        sftp.get(remote, local)
        print(f"get {remote} -> {local}")
        return 0
    finally:
        c.close()


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print(__doc__)
        return 2
    op = argv[1]
    if op == "exec" and len(argv) == 3:
        return cmd_exec(argv[2])
    if op == "put" and len(argv) == 4:
        return cmd_put(argv[2], argv[3])
    if op == "get" and len(argv) == 4:
        return cmd_get(argv[2], argv[3])
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
