"""验证 chat 真渐进流式 (chunk 时间分布)."""
import io, sys, paramiko, json
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect("130.94.30.195", username="root", password="Vpn@070809", timeout=30)


def run(cmd, timeout=120):
    _, out, _ = ssh.exec_command(cmd, get_pty=True, timeout=timeout)
    return out.read().decode(errors="replace").rstrip()


TRUST = "oA78FKM-GviDeRnOoauaShRZNWnNkljpRUYK8KskPYA"
USER = "17b5ce81-235d-4285-84c8-1504aa3bf214"
body = json.dumps({
    "model": "gemini-2.5-flash",
    "messages": [{"role": "user", "content": "用大概 200 字介绍一下黑洞"}],
    "stream": True,
})
sftp = ssh.open_sftp()
with sftp.open("/tmp/strtest.json", "w") as f: f.write(body)
sftp.close()

print("==== 实测 chat 流式 chunk 时间分布 ====")
print(run(
    f"START=$(date +%s%3N); "
    f"curl -s -N -X POST -H 'Authorization: Bearer {TRUST}' -H 'X-OpenWebUI-User-Id: {USER}' "
    f"-H 'Content-Type: application/json' -d @/tmp/strtest.json --max-time 30 "
    f"http://127.0.0.1:9000/v1/chat/completions 2>&1 "
    f"| awk -v start=$START 'BEGIN{{cnt=0; mintime=99999; maxtime=0}} "
    f"  /^data:/{{cnt++; "
    f"    cmd=\"date +%s%3N\"; cmd | getline now; close(cmd); "
    f"    ms = now - start; "
    f"    if (cnt <= 25) printf \"  chunk #%2d at +%dms\\n\", cnt, ms; "
    f"    if (ms < mintime && cnt > 1) mintime = ms; if (ms > maxtime) maxtime = ms"
    f"  }} END{{ print \"  total:\", cnt, \"chunks; first->last span:\", maxtime-mintime, \"ms\" }}'"
))

ssh.close()
