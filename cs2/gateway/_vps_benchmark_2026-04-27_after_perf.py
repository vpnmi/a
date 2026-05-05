"""优化后重跑 benchmark + 看 [perf] 日志各阶段耗时."""
import io, sys, time, paramiko
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect("130.94.30.195", username="root", password="Vpn@070809", timeout=30)


def run(cmd, timeout=120):
    _, out, _ = ssh.exec_command(cmd, get_pty=True, timeout=timeout)
    return out.read().decode(errors="replace").rstrip()


USER = "17b5ce81-235d-4285-84c8-1504aa3bf214"
TRUST = "oA78FKM-GviDeRnOoauaShRZNWnNkljpRUYK8KskPYA"
BRIDGE_KEY = "sk-bridge-a1ae434c57fa9f265debd700349af5da904eaa2711e7fc5c66c353b87fe18069"
N = 5

# 写 body
import json
body_str = json.dumps({
    "model": "gemini-2.5-flash",
    "messages": [{"role": "user", "content": "用大概 200 字介绍一下黑洞"}],
    "stream": False,
})
sftp = ssh.open_sftp()
with sftp.open("/tmp/bench.json", "w") as f: f.write(body_str)
sftp.close()


def bench(label, cmd_template, runs=N):
    print(f"\n==== {label} (N={runs}) ====", flush=True)
    samples = []
    for i in range(runs):
        out = run(cmd_template, timeout=120)
        ms = None
        for tok in out.split():
            if tok.startswith("time="):
                try: ms = float(tok[5:].rstrip("s")) * 1000
                except: pass
        if ms is not None:
            samples.append(int(ms))
            print(f"  #{i+1}: {int(ms)} ms")
        else:
            print(f"  #{i+1}: parse fail: {out[:200]}")
        time.sleep(2)
    if samples:
        mn, avg, mx = min(samples), sum(samples)//len(samples), max(samples)
        print(f"  → min={mn} / avg={avg} / max={mx}")
    return samples


# A. gateway → bridge 直连
A = bench("A. gateway → bridge 直连 (优化后)",
    f"curl -s -o /dev/null -w 'HTTP=%{{http_code}} time=%{{time_total}}s' "
    f"-X POST -H 'Authorization: Bearer {TRUST}' -H 'X-OpenWebUI-User-Id: {USER}' "
    f"-H 'Content-Type: application/json' -d @/tmp/bench.json --max-time 60 "
    f"http://127.0.0.1:9000/v1/chat/completions")

# C. 直接 bridge baseline
C = bench("C. 直接 bridge (baseline, 无 gateway)",
    f"curl -s -o /dev/null -w 'HTTP=%{{http_code}} time=%{{time_total}}s' "
    f"-X POST -H 'Authorization: Bearer {BRIDGE_KEY}' "
    f"-H 'Content-Type: application/json' -d @/tmp/bench.json --max-time 60 "
    f"https://gemini-bridge.tejiaapi.com/v1/chat/completions")


# 看 [perf] 内部分析
print("\n==== gateway 最近 [perf] 日志 (内部各阶段耗时) ====")
print(run("docker logs aizh-gateway --since 3m 2>&1 | grep '\\[perf\\]' | tail -10"))


# 汇总
print("\n" + "=" * 60)
print("==== 优化后对比 ====")
print("=" * 60)
def stat(s):
    if not s: return ("FAIL",) * 4
    return (min(s), sum(s)//len(s), max(s), len(s))
ma, aa, xa, na = stat(A)
mc, ac, xc, nc = stat(C)
print(f"  A. gateway → bridge:  min={ma:>5}  avg={aa:>5}  max={xa:>5}")
print(f"  C. 直接 bridge:       min={mc:>5}  avg={ac:>5}  max={xc:>5}")
if isinstance(ma, int) and isinstance(mc, int):
    print(f"\n  ★ A 比 C 多 {ma-mc} ms (gateway 自身开销)")
print(f"\n  对比之前 (优化前): A min=12145 ms, C min=6962 ms")

ssh.close()
