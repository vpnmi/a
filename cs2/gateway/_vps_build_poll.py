"""定期 (30s) 拉 VPS 上 /tmp/owbuild.log 末尾, 输出新的关键行. 完成 / 失败时退出."""
import io, sys, time, paramiko
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect("130.94.30.195", username="root", password="Vpn@070809", timeout=30)
ssh.get_transport().set_keepalive(30)

KEYWORDS = ["BUILD_EXIT", "exporting to image", "naming to docker.io",
             "ERROR ", "E: ", "Failed", "exit code", "[build", "[base"]
last_seen = set()
start = time.time()

while True:
    _, out, _ = ssh.exec_command("wc -l /tmp/owbuild.log; tail -150 /tmp/owbuild.log", timeout=20)
    o = out.read().decode(errors="replace")
    lines = o.split("\n")
    elapsed = int(time.time() - start)

    new_lines = []
    for line in lines:
        if any(k in line for k in KEYWORDS):
            sig = line.strip()[:200]
            if sig and sig not in last_seen:
                last_seen.add(sig)
                new_lines.append(line.rstrip())

    if new_lines:
        print(f"\n--- t={elapsed}s ---", flush=True)
        for ln in new_lines[-10:]:
            print(f"  {ln}", flush=True)

    # 完成 / 失败检测
    if "BUILD_EXIT=0" in o:
        print(f"\n[+] ✅ BUILD SUCCESS (t={elapsed}s)", flush=True)
        break
    if "BUILD_EXIT=" in o and "BUILD_EXIT=0" not in o:
        print(f"\n[!] ❌ BUILD FAILED (t={elapsed}s)", flush=True)
        # 打印最后 30 行 log
        _, out, _ = ssh.exec_command("tail -30 /tmp/owbuild.log", timeout=10)
        print(out.read().decode(errors="replace"))
        break

    time.sleep(30)

ssh.close()
