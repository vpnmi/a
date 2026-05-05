"""看 grok2api 自带 webui 怎么处理图片显示."""
import io, sys, paramiko
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect("130.94.30.195", username="root", password="Vpn@070809", timeout=30)


def run(label, cmd, timeout=20):
    print(f"\n==== {label} ====")
    _, out, err = ssh.exec_command(cmd, timeout=timeout)
    print(out.read().decode(errors="replace").rstrip())


# 看 webui 路由
run("找 webui 路由 / image proxy",
    "docker exec aizh-grok2api find /app -path '*products/web*' -name '*.py' 2>/dev/null | head -10")

run("看 web router (找图片处理)",
    "docker exec aizh-grok2api grep -rn -E 'assets.grok|image.*proxy|files/image|/proxy/' /app/app/products /app/app/platform 2>/dev/null | head -20")

# 看 grok2api 的 chat completion 实现, 找 image url 处理
run("找 image URL 重写 / 代理逻辑",
    "docker exec aizh-grok2api grep -rn -E 'def.*image|image_url|GROK_CDN|assets\\.grok' /app/app 2>/dev/null | head -20")

# 看 webui 前端 (HTML) 怎么显示图
run("webui chat 页面源码 (找 image 渲染)",
    "docker exec aizh-grok2api find /app -name 'chat.html' -o -name '*.svelte' -o -name 'webui*' 2>/dev/null | head -10")

# 直接试用 webui 的 chat completion 看返回啥 (跟前面 newapi 测一样)
run("直接测 grok2api 的 chat.completions (内网, 不经 newapi)",
    "docker exec aizh-grok2api curl 2>&1 | head -3 || "
    "docker exec aizh-gateway curl -s "
    "-X POST http://aizh-grok2api:8000/v1/chat/completions "
    "-H 'Content-Type: application/json' "
    "-d '{\"model\":\"grok-imagine-image\",\"messages\":[{\"role\":\"user\",\"content\":\"a tiny cat\"}],\"stream\":false}' 2>&1 | head -c 800")

ssh.close()
