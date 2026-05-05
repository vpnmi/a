"""轮询 VPS build 状态: 每次重新建短 SSH 连接, 避免长 idle 被踢."""
import io, sys, time, paramiko
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

KEYWORDS = ["BUILD_EXIT", "exporting to image", "naming to docker.io",
             "ERROR ", "E: ", "Failed", "exit code", "[build", "[base"]
last_seen = set()
start = time.time()
CHECK_INTERVAL = 60  # 1 分钟一次, 减少连接频率


def fetch_log():
    """新建 SSH, 拉 log, 关. 失败 retry 3 次."""
    for attempt in range(3):
        try:
            ssh = paramiko.SSHClient()
            ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
            ssh.connect("130.94.30.195", username="root", password="Vpn@070809",
                       timeout=15, banner_timeout=15)
            _, out, _ = ssh.exec_command("tail -200 /tmp/owbuild.log", timeout=15)
            data = out.read().decode(errors="replace")
            ssh.close()
            return data
        except Exception as e:
            print(f"  [SSH retry {attempt+1}: {type(e).__name__}]", flush=True)
            time.sleep(5)
    return None


while True:
    elapsed = int(time.time() - start)
    log = fetch_log()
    if log is None:
        print(f"\n[t={elapsed}s] SSH 3 次失败, 5 分钟后再试", flush=True)
        time.sleep(300)
        continue

    new_lines = []
    for line in log.split("\n"):
        if any(k in line for k in KEYWORDS):
            sig = line.strip()[:200]
            if sig and sig not in last_seen:
                last_seen.add(sig)
                new_lines.append(line.rstrip())

    if new_lines:
        print(f"\n--- t={elapsed}s ---", flush=True)
        for ln in new_lines[-10:]:
            print(f"  {ln}", flush=True)
    else:
        print(f"[t={elapsed}s] no new milestone (log {len(log)} bytes)", flush=True)

    if "BUILD_EXIT=0" in log:
        print(f"\n[+] ✅ BUILD SUCCESS (t={elapsed}s)", flush=True)
        sys.exit(0)
    if "BUILD_EXIT=" in log and "BUILD_EXIT=0" not in log:
        print(f"\n[!] ❌ BUILD FAILED (t={elapsed}s)", flush=True)
        # 拉完整 log 末尾
        print("\n--- 末尾 30 行 ---")
        for line in log.split("\n")[-30:]:
            print(line)
        sys.exit(1)

    time.sleep(CHECK_INTERVAL)
