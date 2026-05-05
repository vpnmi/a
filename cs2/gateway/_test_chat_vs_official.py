"""测对比 chat 公网完整链路 vs 直接 Gemini fetch baseline."""
import io, sys, paramiko, json, time
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect("130.94.30.195", username="root", password="Vpn@070809", timeout=30)


def run(cmd, timeout=120):
    _, out, _ = ssh.exec_command(cmd, get_pty=True, timeout=timeout)
    return out.read().decode(errors="replace").rstrip()


# 上传测试脚本
TEST_PY = '''import httpx, time
URL = "http://aizh-gateway:9000/v1/chat/completions"
body = {"model":"gemini-2.5-flash","messages":[{"role":"user","content":"用大概 200 字介绍一下黑洞"}],"stream":True}
hdr = {
    "Authorization": "Bearer oA78FKM-GviDeRnOoauaShRZNWnNkljpRUYK8KskPYA",
    "X-OpenWebUI-User-Id": "17b5ce81-235d-4285-84c8-1504aa3bf214",
    "Content-Type": "application/json",
}
t0 = time.monotonic()
first_byte_ms = None
total_chars = 0
total_chunks = 0
with httpx.stream("POST", URL, headers=hdr, json=body, timeout=httpx.Timeout(60.0, connect=10.0)) as r:
    for raw in r.iter_lines():
        if raw and raw.startswith("data:"):
            ms = int((time.monotonic() - t0) * 1000)
            if first_byte_ms is None:
                first_byte_ms = ms
            total_chunks += 1
            if "[DONE]" not in raw:
                try:
                    j = __import__("json").loads(raw[5:].strip())
                    c = j.get("choices",[{}])[0].get("delta",{}).get("content","")
                    if c: total_chars += len(c)
                except: pass
total_ms = int((time.monotonic() - t0) * 1000)
print(f"  first_byte={first_byte_ms}ms total={total_ms}ms chunks={total_chunks} chars={total_chars}")
'''
sftp = ssh.open_sftp()
with sftp.open("/tmp/test_full.py", "w") as f: f.write(TEST_PY)
sftp.close()


print("=== 测试 1: 内部 bridge page 直接 fetch Gemini (baseline, 等价 Gemini 网页网络层) ===")
for i in range(3):
    out = run("curl -s 'http://127.0.0.1:8080/__benchmark/gemini?q=用大概 200 字介绍一下黑洞' | python3 -c \"import json,sys;d=json.load(sys.stdin);m=d.get('page_metrics',{});print(f'  #{0} ttfb={int(m.get(\\\"firstChunkAt\\\",0))}ms wrb={int(m.get(\\\"firstWrbAt\\\",0))}ms total={int(m.get(\\\"totalMs\\\",0))}ms ok={d.get(\\\"ok\\\")}')\"".replace("{0}", str(i+1)), timeout=60)
    print(out)
    time.sleep(2)


print("\n=== 测试 2: 内网 OpenWebUI → gateway → bridge → Gemini (chat 完整链路, 流式) ===")
for i in range(3):
    out = run("docker cp /tmp/test_full.py aizh-openwebui:/tmp/test_full.py 2>/dev/null; "
              "docker exec aizh-openwebui python3 /tmp/test_full.py 2>&1 | tail -1", timeout=90)
    print(f"  #{i+1}: {out}")
    time.sleep(2)


print("\n=== 测试 3: 公网 chat 完整链路 (从 Windows 客户端往返 cloudflare) — 这是用户实际体验 ===")
print("  (在 Windows 端用 Python httpx 单独测, 见后续)")

ssh.close()
