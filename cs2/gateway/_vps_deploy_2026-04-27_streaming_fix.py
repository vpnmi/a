"""部署 gateway aiter_bytes 修复 + 验证 chat 真渐进流式."""
import io, sys, time, paramiko
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect("130.94.30.195", username="root", password="Vpn@070809", timeout=30)


def run(label, cmd, timeout=120):
    print(f"\n==== {label} ====", flush=True)
    _, out, _ = ssh.exec_command(cmd, get_pty=True, timeout=timeout)
    print(out.read().decode(errors="replace").rstrip())


sftp = ssh.open_sftp()
sftp.put("c:/Users/li/Desktop/curosr/cs2/gateway/app/routers/proxy.py",
         "/opt/gateway-tj/app/routers/proxy.py")
sftp.close()
run("docker cp proxy.py", "docker cp /opt/gateway-tj/app/routers/proxy.py aizh-gateway:/app/app/routers/proxy.py")
run("restart gateway", "docker restart aizh-gateway 2>&1 | tail -3")
time.sleep(6)


# 真验证: 用 curl --no-buffer 接收 SSE, 记录每个 chunk 到达的时刻
print("\n==== 验证: 每个 SSE chunk 实际到达时刻 ====")
TRUST = "oA78FKM-GviDeRnOoauaShRZNWnNkljpRUYK8KskPYA"
USER = "17b5ce81-235d-4285-84c8-1504aa3bf214"
import json
body = json.dumps({
    "model": "gemini-2.5-flash",
    "messages": [{"role": "user", "content": "用大概 200 字介绍一下黑洞"}],
    "stream": True,
})
sftp = ssh.open_sftp()
with sftp.open("/tmp/strtest.json", "w") as f: f.write(body)
sftp.close()

# 用 awk 给每行加时间戳
run("chat 流式实测 (每行 chunk 到达时刻, ms since start)",
    f"START=$(date +%s%3N); "
    f"curl -s -N -X POST -H 'Authorization: Bearer {TRUST}' -H 'X-OpenWebUI-User-Id: {USER}' "
    f"-H 'Content-Type: application/json' -d @/tmp/strtest.json --max-time 30 -N "
    f"http://127.0.0.1:9000/v1/chat/completions 2>&1 "
    f"| awk -v start=$START 'BEGIN{{cnt=0}} /^data:/{{cnt++; "
    f"  cmd=\"date +%s%3N\"; cmd | getline now; close(cmd); "
    f"  ms = now - start; "
    f"  if (cnt <= 20 || cnt % 5 == 0) printf \"  chunk #%d at +%dms\\n\", cnt, ms}} END{{print \"  total:\", cnt, \"chunks\"}}'")

ssh.close()
