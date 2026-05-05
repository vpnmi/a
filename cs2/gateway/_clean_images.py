"""清理 VPS 上确认没用的 11 个 docker 镜像 (用户明确授权 '全部')."""
import io, sys, paramiko
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect("130.94.30.195", username="root", password="Vpn@070809", timeout=30)
ssh.get_transport().set_keepalive(15)

TARGETS = [
    "ghcr.io/danny-avila/librechat:latest",
    "ghcr.io/danny-avila/librechat-dev:latest",
    "mysql:8",
    "mongo:6",
    "aizh-clove:latest",
    "yidadaa/chatgpt-next-web:latest",
    "programzmh/chatnio:latest",
    "aizh-gemini-api:v1",
    "aizh-gemini-api:v2",
    "aizh-gemini-api:v3",
    "aizh-gemini-api:v4",
]


def run(label, cmd, timeout=30):
    print(f"\n==== {label} ====")
    _, out, err = ssh.exec_command(cmd, timeout=timeout)
    print(out.read().decode(errors="replace").rstrip())
    e = err.read().decode(errors="replace")
    if e.strip(): print(f"[err] {e.rstrip()}")


run("清理前 disk + docker df",
    "df -h / | tail -1; echo; docker system df 2>&1 | head -3")

for img in TARGETS:
    print(f"\n[+] docker rmi {img}", flush=True)
    _, out, err = ssh.exec_command(f"docker rmi '{img}' 2>&1", timeout=30)
    o = out.read().decode(errors="replace").strip()
    e = err.read().decode(errors="replace").strip()
    msg = (o + "\n" + e).strip()
    if "Untagged" in msg or "Deleted" in msg:
        first = msg.splitlines()[0]
        print(f"  OK {first}")
    elif "is being used by stopped container" in msg or "is using its referenced image" in msg:
        print(f"  SKIP 有容器引用: {msg.splitlines()[0]}")
    elif "No such image" in msg:
        print(f"  SKIP 不存在")
    else:
        print(f"  ? {msg[:200]}")

print("\n")
run("清理后 disk + docker df",
    "df -h / | tail -1; echo; docker system df 2>&1 | head -3")

run("现在还在的镜像 top 15",
    "docker images --format '{{.Repository}}:{{.Tag}}\\t{{.Size}}' | sort -k2 -h -r | head -15")

ssh.close()
