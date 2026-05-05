"""对比 gemini 调用 3 条路径速度:
  A. gateway → 直连 bridge (P1 改造后, 当前默认)
  B. gateway → newapi → bridge (临时 SET upstream_url=NULL 测)
  C. 直接 bridge (baseline, 无 gateway 包装)

每路径 5 次取样, 用 min/avg 对比.
测完自动还原 gemini.upstream_url 配置.
"""
import io, sys, time, paramiko, json
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect("130.94.30.195", username="root", password="Vpn@070809", timeout=30)


def run(label, cmd, timeout=60):
    _, out, _ = ssh.exec_command(cmd, get_pty=True, timeout=timeout)
    return out.read().decode(errors="replace").rstrip()


# 配置:
USER = "17b5ce81-235d-4285-84c8-1504aa3bf214"  # 激活了 gemini+grok
TRUST = "oA78FKM-GviDeRnOoauaShRZNWnNkljpRUYK8KskPYA"
BRIDGE_KEY = "sk-bridge-a1ae434c57fa9f265debd700349af5da904eaa2711e7fc5c66c353b87fe18069"
PROMPT = '"用大概 200 字介绍一下黑洞"'
N = 5

# 写 body 文件
gateway_body = json.dumps({
    "model": "gemini-2.5-flash",
    "messages": [{"role": "user", "content": "用大概 200 字介绍一下黑洞"}],
    "stream": False,
})
bridge_body = json.dumps({
    "model": "gemini-2.5-flash",
    "messages": [{"role": "user", "content": "用大概 200 字介绍一下黑洞"}],
    "stream": False,
})
sftp = ssh.open_sftp()
with sftp.open("/tmp/bench_gw.json", "w") as f: f.write(gateway_body)
with sftp.open("/tmp/bench_br.json", "w") as f: f.write(bridge_body)
sftp.close()


def bench(label, cmd_template, runs=N):
    print(f"\n==== {label} (N={runs}) ====", flush=True)
    samples = []
    for i in range(runs):
        out = run(f"#{i}", cmd_template, timeout=120)
        # curl -w 输出格式: HTTP=200 time=X.XXXs
        ms = None
        for tok in out.split():
            if tok.startswith("time="):
                ms = float(tok[5:].rstrip("s")) * 1000
        if ms is not None:
            samples.append(int(ms))
            print(f"  run #{i+1}: {int(ms)} ms")
        else:
            print(f"  run #{i+1}: PARSE FAIL: {out[:200]}")
        time.sleep(2)  # 间隔避免 rate limit
    if samples:
        avg = sum(samples) // len(samples)
        mn, mx = min(samples), max(samples)
        print(f"  → min={mn}ms / avg={avg}ms / max={mx}ms")
    return samples


# 0. 当前 gemini 配置确认
print("==== 当前 gemini upstream 配置 ====")
print(run("status",
    "MYSQL_PWD=cahttejiaapi mysql -uchat chat -e "
    "\"SELECT code, upstream_url, (upstream_key IS NOT NULL) AS k FROM platforms WHERE code='gemini'\""))


# A. 当前路径 (gateway → bridge 直连)
A = bench("A. gateway → bridge 直连 (P1 改造后)",
    f"curl -s -o /dev/null -w 'HTTP=%{{http_code}} time=%{{time_total}}s' "
    f"-X POST -H 'Authorization: Bearer {TRUST}' -H 'X-OpenWebUI-User-Id: {USER}' "
    f"-H 'Content-Type: application/json' -d @/tmp/bench_gw.json --max-time 60 "
    f"http://127.0.0.1:9000/v1/chat/completions")


# 切换: 临时让 gemini 走 newapi (清空 upstream_url)
print("\n==== 临时切到 走 newapi 路径 ====")
print(run("clear",
    "MYSQL_PWD=cahttejiaapi mysql -uchat chat -e "
    "\"UPDATE platforms SET upstream_url=NULL WHERE code='gemini'\""))


# B. gateway → newapi → bridge
B = bench("B. gateway → newapi → bridge",
    f"curl -s -o /dev/null -w 'HTTP=%{{http_code}} time=%{{time_total}}s' "
    f"-X POST -H 'Authorization: Bearer {TRUST}' -H 'X-OpenWebUI-User-Id: {USER}' "
    f"-H 'Content-Type: application/json' -d @/tmp/bench_gw.json --max-time 90 "
    f"http://127.0.0.1:9000/v1/chat/completions")


# 还原: gemini 走直连
print("\n==== 还原 gemini → bridge 直连 ====")
print(run("restore",
    "MYSQL_PWD=cahttejiaapi mysql -uchat chat -e "
    "\"UPDATE platforms SET upstream_url='https://gemini-bridge.tejiaapi.com/v1' WHERE code='gemini'\""))


# C. 直接 bridge (baseline, 无 gateway 包装)
C = bench("C. 直接 bridge (无 gateway, baseline)",
    f"curl -s -o /dev/null -w 'HTTP=%{{http_code}} time=%{{time_total}}s' "
    f"-X POST -H 'Authorization: Bearer {BRIDGE_KEY}' "
    f"-H 'Content-Type: application/json' -d @/tmp/bench_br.json --max-time 60 "
    f"https://gemini-bridge.tejiaapi.com/v1/chat/completions")


# 汇总
print("\n" + "=" * 60)
print("==== 速度对比汇总 (单位 ms, 200 字 gemini-2.5-flash) ====")
print("=" * 60)
def stat(samples):
    if not samples: return ("FAIL", "FAIL", "FAIL", "FAIL")
    return (min(samples), sum(samples)//len(samples), max(samples), len(samples))
ma, aa, xa, na = stat(A)
mb, ab, xb, nb = stat(B)
mc, ac, xc, nc = stat(C)
print(f"  A. gateway → bridge 直连:    min={ma:>5}  avg={aa:>5}  max={xa:>5}  N={na}")
print(f"  B. gateway → newapi → bridge: min={mb:>5}  avg={ab:>5}  max={xb:>5}  N={nb}")
print(f"  C. 直接 bridge (baseline):   min={mc:>5}  avg={ac:>5}  max={xc:>5}  N={nc}")
if isinstance(ma, int) and isinstance(mb, int):
    save = mb - ma
    print(f"\n  ★ A 比 B 快 {save} ms (P1 改造直连 bridge 节省)")
if isinstance(ma, int) and isinstance(mc, int):
    overhead = ma - mc
    print(f"  ★ A 比 C (baseline) 慢 {overhead} ms (gateway 自身开销)")

ssh.close()
