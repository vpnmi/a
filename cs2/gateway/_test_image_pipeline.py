"""测 chat.tejiaapi.com/v1/files/image 链路: 用刚生成的图 id 试."""
import io, sys, paramiko
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect("130.94.30.195", username="root", password="Vpn@070809", timeout=30)


def run(label, cmd, timeout=30):
    print(f"\n==== {label} ====")
    _, out, err = ssh.exec_command(cmd, timeout=timeout)
    print(out.read().decode(errors="replace").rstrip())


# 1. 看 grok2api 本地存了哪些图
run("grok2api 本地存的图",
    "ls -la /opt/ai-platform/aizhenghe/data/grok2api/data/files/ 2>&1; echo '---images---'; "
    "ls -la /opt/ai-platform/aizhenghe/data/grok2api/data/files/images/ 2>&1 | tail -10")

# 2. 用之前测试的 id 直接调 grok2api 内网
ID = "d87cf49b-3b07-4ac4-84cd-3e75847a03fc"
run(f"内网调 grok2api 拉图 id={ID[:12]}...",
    f"docker exec aizh-gateway curl -s -o /dev/null -w 'http_code=%{{http_code}} size=%{{size_download}} ct=%{{content_type}}\\n' "
    f"http://aizh-grok2api:8000/v1/v1/files/image?id={ID}")

run(f"gateway 内网拉",
    f"curl -s -o /dev/null -w 'http_code=%{{http_code}} size=%{{size_download}} ct=%{{content_type}}\\n' "
    f"http://127.0.0.1:9000/v1/files/image?id={ID}")

run(f"外部公网拉",
    f"curl -s -o /dev/null -w 'http_code=%{{http_code}} size=%{{size_download}} ct=%{{content_type}}\\n' "
    f"https://chat.tejiaapi.com/v1/files/image?id={ID}")

# Apache 错误 log (找 /v1/files/ 相关)
run("apache access log 最近 /v1/files/ 请求",
    "tail -30 /www/wwwlogs/chat.tejiaapi.com-access.log 2>/dev/null | grep -E '/v1/files|image' | tail -10 || echo '<no log>'")

run("apache error log",
    "tail -20 /www/wwwlogs/chat.tejiaapi.com-error.log 2>/dev/null | tail -10")

# Apache 当前 vhost ProxyPass 顺序很重要
run("Apache vhost /v1/files/ 配置位置 (在 / 兜底之前?)",
    "grep -nE 'ProxyPass\\s+/' /www/server/panel/vhost/apache/chat.tejiaapi.com.conf | head -10")

ssh.close()
