"""测 gateway 内网路径 SSE chunk 时间分布 (用 Python httpx)."""
import io, sys, paramiko, json
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect("130.94.30.195", username="root", password="Vpn@070809", timeout=30)


# 上传 测试脚本到 VPS, 在 gateway 容器同网内跑
TEST_PY = '''import httpx, time
URL = "http://aizh-gateway:9000/v1/chat/completions"
body = {"model":"gemini-2.5-flash","messages":[{"role":"user","content":"用大概 200 字介绍一下黑洞"}],"stream":True}
hdr = {
    "Authorization": "Bearer oA78FKM-GviDeRnOoauaShRZNWnNkljpRUYK8KskPYA",
    "X-OpenWebUI-User-Id": "17b5ce81-235d-4285-84c8-1504aa3bf214",
    "Content-Type": "application/json",
}
t0 = time.monotonic()
chunks = []
with httpx.stream("POST", URL, headers=hdr, json=body, timeout=httpx.Timeout(60.0, connect=10.0)) as r:
    for raw in r.iter_lines():
        if raw and raw.startswith("data:"):
            ms = int((time.monotonic() - t0) * 1000)
            chunks.append(ms)
            if len(chunks) <= 25:
                print(f"  #{len(chunks):2d} +{ms:5d}ms")
if chunks:
    gaps = [chunks[i] - chunks[i-1] for i in range(1, len(chunks))]
    print(f"\\ntotal: {len(chunks)} chunks, first +{chunks[0]}ms, last +{chunks[-1]}ms, span={chunks[-1]-chunks[0]}ms")
    print(f"avg gap: {sum(gaps)//max(1,len(gaps))}ms, max gap: {max(gaps) if gaps else 0}ms")
'''

sftp = ssh.open_sftp()
with sftp.open("/tmp/test_gw_stream.py", "w") as f: f.write(TEST_PY)
sftp.close()


def run(label, cmd):
    print(f"\n==== {label} ====")
    _, out, _ = ssh.exec_command(cmd, get_pty=True, timeout=120)
    print(out.read().decode(errors="replace").rstrip())


# 在 OpenWebUI 容器里跑 (它跟 gateway 同网, 模拟真实 chat 链路)
run("从 OpenWebUI 容器调 gateway (内网真实链路)",
    "docker cp /tmp/test_gw_stream.py aizh-openwebui:/tmp/test_gw_stream.py 2>&1; "
    "docker exec aizh-openwebui python3 /tmp/test_gw_stream.py 2>&1")

ssh.close()
