"""验证 chat 实际场景 (stream=true) 是不是真流式: 看第一个字到达时间 vs 全部完成时间."""
import io, sys, json, time, paramiko
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect("130.94.30.195", username="root", password="Vpn@070809", timeout=30)


body = json.dumps({
    "model": "gemini-2.5-flash",
    "messages": [{"role": "user", "content": "用大概 200 字介绍一下黑洞"}],
    "stream": True,   # ★ 真流式
})
sftp = ssh.open_sftp()
with sftp.open("/tmp/bench_stream.json", "w") as f: f.write(body)
sftp.close()


def run(cmd, timeout=120):
    _, out, _ = ssh.exec_command(cmd, get_pty=True, timeout=timeout)
    return out.read().decode(errors="replace").rstrip()


# 测 chat 实际链路 (gateway → bridge 直连, stream=true)
# curl -w 多个时间戳: time_starttransfer = 拿到第一字节的时间, time_total = 全部完成
USER = "17b5ce81-235d-4285-84c8-1504aa3bf214"
TRUST = "oA78FKM-GviDeRnOoauaShRZNWnNkljpRUYK8KskPYA"

print("==== A. gateway → bridge stream=true (chat 实际链路) — 5 次 ====")
for i in range(5):
    out = run(
        f"curl -s -o /dev/null -w 'first_byte=%{{time_starttransfer}}s total=%{{time_total}}s' "
        f"-X POST -H 'Authorization: Bearer {TRUST}' -H 'X-OpenWebUI-User-Id: {USER}' "
        f"-H 'Content-Type: application/json' -d @/tmp/bench_stream.json --max-time 60 -N "
        f"http://127.0.0.1:9000/v1/chat/completions"
    )
    print(f"  #{i+1}: {out}")
    time.sleep(2)


print("\n==== 数 SSE chunk (看是不是多块) ====")
out = run(
    f"curl -s -X POST -H 'Authorization: Bearer {TRUST}' -H 'X-OpenWebUI-User-Id: {USER}' "
    f"-H 'Content-Type: application/json' -d @/tmp/bench_stream.json --max-time 60 -N "
    f"http://127.0.0.1:9000/v1/chat/completions 2>/dev/null "
    f"| grep -c '^data: '"
)
print(f"  data: chunks 数 = {out}")


print("\n==== 看 gateway 怎么处理 stream (perf 日志找 stream=True) ====")
print(run("docker logs aizh-gateway --since 1m 2>&1 | grep -E '\\[perf\\]|\\[route\\]' | tail -10"))

ssh.close()
