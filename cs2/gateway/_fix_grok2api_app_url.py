"""改 grok2api app_url → https://chat.tejiaapi.com, 让生成的图片 URL 浏览器可访问."""
import io, sys, time, paramiko
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect("130.94.30.195", username="root", password="Vpn@070809", timeout=30)


def run(label, cmd, timeout=30):
    print(f"\n==== {label} ====")
    _, out, err = ssh.exec_command(cmd, get_pty=True, timeout=timeout)
    print(out.read().decode(errors="replace").rstrip())
    e = err.read().decode(errors="replace")
    if e.strip(): print(f"[err] {e.rstrip()}")


run("当前 config.toml",
    "docker exec aizh-grok2api cat /app/data/config.toml")

# 改 app_url
run("改 app_url",
    "docker exec aizh-grok2api sed -i 's|app_url = \".*\"|app_url = \"https://chat.tejiaapi.com\"|' /app/data/config.toml; "
    "docker exec aizh-grok2api cat /app/data/config.toml")

# 重启 grok2api
run("重启 grok2api",
    "docker restart aizh-grok2api 2>&1 | tail -3")

import time
time.sleep(8)

run("grok2api 状态",
    "docker ps --filter name=aizh-grok2api --format '{{.Status}}'")

# 测一次画图看输出 image URL 是啥
run("测画图 看 image URL (应该是 https://chat.tejiaapi.com/v1/files/image?id=...)",
    "docker exec aizh-gateway curl -s "
    "-X POST http://aizh-newapi:3000/v1/chat/completions "
    "-H 'Content-Type: application/json' "
    "-H 'Authorization: Bearer sk-f8cWs4JllRv29tSkwjEsPttDyqjDYR5Qhynt0btLeuuh6k3G' "
    "-d '{\"model\":\"grok-imagine-image\",\"messages\":[{\"role\":\"user\",\"content\":\"a cat\"}],\"stream\":false}' 2>&1 | "
    "python3 -c 'import sys,json; d=json.load(sys.stdin); print(d[\"choices\"][0][\"message\"][\"content\"])'")

# 测从外部能拉到生成的图 (用上面返回的 URL 中的 id)
print("\n[+] 用户测试: 用 grok-imagine-image 画图, 应该看到图.")
print("[+] 也试 Grok 4.20 推理 画图 — 看 grok2api 是不是把 assets.grok.com URL 也代理了.")

ssh.close()
