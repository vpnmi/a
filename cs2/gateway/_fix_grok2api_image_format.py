"""加 features.image_format=local_md 到 grok2api config, 让它下载所有图存本地."""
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


# 看 defaults 怎么定义 image_format
run("config.defaults.toml 里 image_format / features",
    "docker exec aizh-grok2api grep -B2 -A5 -E 'image_format|\\[features\\]' /app/config.defaults.toml 2>&1 | head -30")

run("当前 config.toml",
    "docker exec aizh-grok2api cat /app/data/config.toml")

# 写入新 config.toml (加 features.image_format)
new_toml = '''[app]
app_key = "asd123asd"
webui_enabled = true
app_url = "https://chat.tejiaapi.com"

[features]
image_format = "local_md"
'''

run("写入新 config.toml (加 features.image_format)",
    f"cat > /opt/ai-platform/aizhenghe/data/grok2api/data/config.toml << 'EOF'\n{new_toml}EOF\n"
    "echo '<written>'; "
    "docker exec aizh-grok2api cat /app/data/config.toml")

run("重启 grok2api",
    "docker restart aizh-grok2api 2>&1 | tail -3")

import time
time.sleep(8)

run("grok2api 状态",
    "docker ps --filter name=aizh-grok2api --format '{{.Status}}'")

# 测 chat 画图 (Grok 4.20 标准)
run("测 Grok 4.20 chat 画图 (期望返回 chat.tejiaapi.com URL)",
    "docker exec aizh-gateway curl -s "
    "-X POST http://aizh-newapi:3000/v1/chat/completions "
    "-H 'Content-Type: application/json' "
    "-H 'Authorization: Bearer sk-f8cWs4JllRv29tSkwjEsPttDyqjDYR5Qhynt0btLeuuh6k3G' "
    "-d '{\"model\":\"grok-4.20-0309\",\"messages\":[{\"role\":\"user\",\"content\":\"画一只老虎\"}],\"stream\":false}' "
    "--max-time 60 2>&1 | "
    "python3 -c 'import sys,json; d=json.load(sys.stdin); c=d[\"choices\"][0][\"message\"][\"content\"]; print(c[:600])'")

ssh.close()
