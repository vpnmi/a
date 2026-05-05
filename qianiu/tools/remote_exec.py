import argparse
import sys
import time

import paramiko


def main() -> int:
    parser = argparse.ArgumentParser(description="Execute a command on a remote host over SSH.")
    parser.add_argument("--host", required=True)
    parser.add_argument("--user", required=True)
    parser.add_argument("--password", required=True)
    parser.add_argument("--cmd")
    parser.add_argument("--cmd-file")
    parser.add_argument("--timeout", type=int, default=600)
    parser.add_argument("--connect-timeout", type=int, default=20)
    parser.add_argument("--auth-timeout", type=int, default=30)
    parser.add_argument("--retries", type=int, default=5)
    parser.add_argument("--retry-delay", type=float, default=2.0)
    args = parser.parse_args()
    if bool(args.cmd) == bool(args.cmd_file):
        parser.error("Provide exactly one of --cmd or --cmd-file.")

    if args.cmd_file:
        with open(args.cmd_file, "r", encoding="utf-8") as f:
            command = f.read()
    else:
        command = args.cmd

    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())

    try:
        last_err = None
        for attempt in range(1, args.retries + 1):
            try:
                client.connect(
                    args.host,
                    username=args.user,
                    password=args.password,
                    timeout=args.connect_timeout,
                    auth_timeout=args.auth_timeout,
                    look_for_keys=False,
                    allow_agent=False,
                )
                last_err = None
                break
            except Exception as exc:  # noqa: BLE001
                last_err = exc
                if attempt < args.retries:
                    time.sleep(args.retry_delay)
                else:
                    raise last_err
        stdin, stdout, stderr = client.exec_command(command, timeout=args.timeout)
        out = stdout.read().decode("utf-8", "ignore")
        err = stderr.read().decode("utf-8", "ignore")
        code = stdout.channel.recv_exit_status()
    finally:
        client.close()

    if out:
        print(out, end="" if out.endswith("\n") else "\n")
    if err:
        print(err, end="" if err.endswith("\n") else "\n", file=sys.stderr)
    print(f"REMOTE_EXIT_CODE={code}")
    return code


if __name__ == "__main__":
    raise SystemExit(main())
