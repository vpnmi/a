"""看 grok2api webui chat.html 怎么渲染 assets.grok.com 图片."""
import io, sys, paramiko
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect("130.94.30.195", username="root", password="Vpn@070809", timeout=30)


def run(label, cmd, timeout=30):
    print(f"\n==== {label} ====")
    _, out, err = ssh.exec_command(cmd, timeout=timeout)
    print(out.read().decode(errors="replace").rstrip())


# webui 路由
run("webui 路由列表",
    "docker exec aizh-grok2api find /app/app/products/web/webui -name '*.py' -exec grep -l 'router' {} \\; 2>/dev/null | head -5; "
    "docker exec aizh-grok2api cat /app/app/products/web/webui/__init__.py 2>&1 | head -40")

run("webui chat.py (找 image 处理)",
    "docker exec aizh-grok2api cat /app/app/products/web/webui/chat.py 2>&1 | head -80")

# 看 chat.html 静态文件
run("chat.html 找 assets.grok 处理",
    "docker exec aizh-grok2api grep -nE 'assets\\.grok|files/image|image.*src|proxy' /app/app/statics/webui/chat.html 2>&1 | head -20")

# 看 webui js
run("webui js 文件",
    "docker exec aizh-grok2api ls /app/app/statics/js/webui 2>&1; "
    "docker exec aizh-grok2api grep -lE 'assets\\.grok|files/image' /app/app/statics/js/webui/* 2>/dev/null | head -5")

# 关键: webui 怎么获取 chat completions, 它的 image 显示策略?
run("webui chat.html 完整内容头 100 行",
    "docker exec aizh-grok2api head -100 /app/app/statics/webui/chat.html 2>&1")

ssh.close()
