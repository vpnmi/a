"""测 Grok 图片 URL: 直接拉 / 加 Referer / 加 User-Agent / grok2api 自己拉."""
import io, sys, paramiko
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect("130.94.30.195", username="root", password="Vpn@070809", timeout=30)


def run(label, cmd, timeout=30):
    print(f"\n==== {label} ====")
    _, out, err = ssh.exec_command(cmd, timeout=timeout)
    print(out.read().decode(errors="replace").rstrip())


URL = "https://assets.grok.com/users/abf5a957-3360-42d3-b64c-d4ffacd9a6db/generated/e9f3b5c4-2f87-4eab-ba42-b42e601ac898/image.jpg"

run("直接拉 (期望 403)",
    f"curl -s -o /dev/null -w 'http_code=%{{http_code}}\\n' '{URL}'")

run("加 Referer https://grok.com/",
    f"curl -s -o /dev/null -w 'http_code=%{{http_code}}\\n' "
    f"-H 'Referer: https://grok.com/' '{URL}'")

run("加 Referer + User-Agent",
    f"curl -s -o /dev/null -w 'http_code=%{{http_code}}\\n' "
    f"-H 'Referer: https://grok.com/' "
    f"-H 'User-Agent: Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120 Safari/537.36' '{URL}'")

run("grok2api 容器内 curl 测 (可能携带 session)",
    f"docker exec aizh-grok2api curl -s -o /dev/null -w 'http_code=%{{http_code}}\\n' '{URL}' 2>&1 | head -3")

# 看 grok2api 源码有没有 image proxy
run("grok2api 容器 ls / 找代理 endpoint",
    "docker exec aizh-grok2api find / -name '*.py' -exec grep -l 'image' {} \\; 2>/dev/null | head -5")

# grok2api 的 chat completion 实际返回长啥样 (内网调一次)
run("内网测 grok 画图 (看返回 content 是不是图床 URL)",
    "docker exec aizh-gateway curl -s "
    "-X POST http://aizh-newapi:3000/v1/chat/completions "
    "-H 'Content-Type: application/json' "
    "-H 'Authorization: Bearer sk-f8cWs4JllRv29tSkwjEsPttDyqjDYR5Qhynt0btLeuuh6k3G' "
    "-d '{\"model\":\"grok-imagine-image\",\"messages\":[{\"role\":\"user\",\"content\":\"a small cat\"}],\"stream\":false}' 2>&1 | head -c 800")

ssh.close()
