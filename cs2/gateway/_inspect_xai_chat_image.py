"""看 xai_chat.py 怎么处理 image_urls + webui chat.js render image."""
import io, sys, paramiko
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect("130.94.30.195", username="root", password="Vpn@070809", timeout=30)


def run(label, cmd, timeout=30):
    print(f"\n==== {label} ====")
    _, out, err = ssh.exec_command(cmd, timeout=timeout)
    print(out.read().decode(errors="replace").rstrip())


run("xai_chat.py 关键: image_urls 处理 + 输出格式",
    "docker exec aizh-grok2api sed -n '180,260p' /app/app/dataplane/reverse/protocol/xai_chat.py 2>&1")

run("xai_chat.py 360 附近 (image_urls.append + 输出)",
    "docker exec aizh-grok2api sed -n '340,400p' /app/app/dataplane/reverse/protocol/xai_chat.py 2>&1")

run("xai_chat.py 找 'app_url' / 'files/image' 关键",
    "docker exec aizh-grok2api grep -n -E 'app_url|files/image|save_image|file_id' /app/app/dataplane/reverse/protocol/xai_chat.py 2>&1 | head -20")

run("openai/chat.py 关键: image URL 输出逻辑 (180-220)",
    "docker exec aizh-grok2api sed -n '170,220p' /app/app/products/openai/chat.py 2>&1")

run("webui chat.js 找 image 渲染 (assets / src=)",
    "docker exec aizh-grok2api grep -n -E 'assets|<img|image.*src|/v1/files' /app/app/statics/js/webui/chat.js 2>&1 | head -20")

ssh.close()
