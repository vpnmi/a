# -*- coding: utf-8 -*-
"""Run a remote shell command via paramiko using password auth."""
import sys
import paramiko

HOST = "130.94.30.195"
USER = "root"
PASS = "Vpn@070809"


def run(cmd: str, timeout: int = 60) -> int:
    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    client.connect(HOST, username=USER, password=PASS, timeout=20, allow_agent=False, look_for_keys=False)
    try:
        stdin, stdout, stderr = client.exec_command(cmd, timeout=timeout, get_pty=False)
        out = stdout.read().decode("utf-8", "replace")
        err = stderr.read().decode("utf-8", "replace")
        rc = stdout.channel.recv_exit_status()
        if out:
            sys.stdout.write(out)
        if err:
            sys.stderr.write(err)
        return rc
    finally:
        client.close()


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "uname -a; cat /etc/os-release; whoami"
    timeout = int(sys.argv[2]) if len(sys.argv) > 2 else 60
    sys.exit(run(cmd, timeout=timeout))
