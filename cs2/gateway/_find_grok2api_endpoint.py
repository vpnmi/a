"""找 grok2api 真正的 image endpoint 路径."""
import io, sys, paramiko
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect("130.94.30.195", username="root", password="Vpn@070809", timeout=30)


def run(label, cmd, timeout=20):
    print(f"\n==== {label} ====")
    _, out, err = ssh.exec_command(cmd, timeout=timeout)
    print(out.read().decode(errors="replace").rstrip())


# OpenAI router 挂载位置
run("openai router 挂载 prefix",
    "docker exec aizh-grok2api grep -nE 'include_router.*openai|openai.router|prefix=' /app/app/main.py /app/app/products/__init__.py 2>&1 | head -20")

# 看 router.py 的 router 实例 prefix
run("openai router.py 头部 (router 实例化)",
    "docker exec aizh-grok2api head -30 /app/app/products/openai/router.py")

# 试三种可能 URL
ID = "d87cf49b-3b07-4ac4-84cd-3e75847a03fc"
run(f"测 /v1/files/image?id={ID[:12]}",
    f"docker exec aizh-gateway curl -s -o /dev/null -w 'http_code=%{{http_code}} size=%{{size_download}}\\n' http://aizh-grok2api:8000/v1/files/image?id={ID}")
run(f"测 /files/image?id={ID[:12]}",
    f"docker exec aizh-gateway curl -s -o /dev/null -w 'http_code=%{{http_code}} size=%{{size_download}}\\n' http://aizh-grok2api:8000/files/image?id={ID}")
run(f"测 /v1/v1/files/image?id={ID[:12]} (旧 URL)",
    f"docker exec aizh-gateway curl -s -o /dev/null -w 'http_code=%{{http_code}} size=%{{size_download}}\\n' http://aizh-grok2api:8000/v1/v1/files/image?id={ID}")

# 直接列 grok2api 所有路由
run("grok2api 所有 GET 路由 (从 OpenAPI)",
    "docker exec aizh-gateway curl -s http://aizh-grok2api:8000/openapi.json 2>&1 | "
    "python3 -c 'import sys,json; d=json.load(sys.stdin); [print(m, p) for p,v in d[\"paths\"].items() for m in v if \"image\" in p.lower() or \"files\" in p.lower()]' 2>&1 | head -10")

ssh.close()
