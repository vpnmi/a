"""One-shot: docker load + run new-api. SSHPASS + SQL_DSN in environment."""
import os
import shlex
import sys

import paramiko

HOST = "81.68.81.201"
PORT = 22
USER = "ubuntu"
TAR = "/home/ubuntu/my-new-api-linux-amd64.tar"
IMAGE = "my-new-api:latest"
NAME = "new-api"
DATA = "/opt/new-api/data"


def sudo_bash(password: str, script: str) -> str:
    return (
        "printf '%s\\n' "
        + shlex.quote(password)
        + " | sudo -S -p '' bash -lc "
        + shlex.quote(script)
    )


def main() -> int:
    password = os.environ.get("SSHPASS", "")
    sql_dsn = os.environ.get("SQL_DSN", "").strip()
    if not password:
        print("Set SSHPASS", file=sys.stderr)
        return 1
    if not sql_dsn:
        print("Set SQL_DSN", file=sys.stderr)
        return 1

    run_inner = (
        "docker run -d --name "
        + shlex.quote(NAME)
        + " --restart unless-stopped --network host -e "
        + shlex.quote("SQL_DSN=" + sql_dsn)
        + " -v "
        + shlex.quote(DATA + ":/data")
        + " "
        + shlex.quote(IMAGE)
    )

    cmds = [
        f"test -f {shlex.quote(TAR)} && echo TAR_OK || (echo TAR_MISSING; exit 2)",
        sudo_bash(password, f"docker load -i {shlex.quote(TAR)}"),
        sudo_bash(
            password,
            f"(docker stop {shlex.quote(NAME)} 2>/dev/null; docker rm {shlex.quote(NAME)} 2>/dev/null); true",
        ),
        sudo_bash(password, f"mkdir -p {shlex.quote(DATA)}"),
        sudo_bash(password, run_inner),
        sudo_bash(
            password,
            f"docker ps -a --filter name={shlex.quote(NAME)} --format '{{{{.Names}}}} {{{{.Status}}}}'",
        ),
    ]

    ssh = paramiko.SSHClient()
    ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    ssh.connect(HOST, PORT, USER, password, timeout=90)

    for i, cmd in enumerate(cmds):
        _, stdout, stderr = ssh.exec_command(cmd, get_pty=True)
        out = stdout.read().decode(errors="replace")
        err = stderr.read().decode(errors="replace")
        code = stdout.channel.recv_exit_status()
        if i == 0 and code != 0:
            print(out + err, file=sys.stderr)
            ssh.close()
            return code
        if i == 0:
            print("镜像包已找到，正在 docker load …")
            continue
        if out.strip():
            print(out.strip()[:2000])
        if err.strip() and code != 0:
            print(err.strip()[:2000], file=sys.stderr)
        if code != 0:
            ssh.close()
            return code

    ssh.close()
    print("完成。若业务未起来，请 sudo docker logs new-api 查看。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
