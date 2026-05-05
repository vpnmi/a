"""配 gemini 平台直连 bridge + 验证 P1 路由 (无重建容器, 安全).

容器内代码已经被 docker cp 更新成新版 + restart, 当前运行中.
本脚本只做:
  1. SQL UPDATE platforms 给 gemini 配 upstream_url/key
  2. 触发一次 gemini chat 调用看 [route] 日志
  3. 不动容器
"""
import io, sys, time, paramiko
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect("130.94.30.195", username="root", password="Vpn@070809", timeout=30)


def run(label, cmd, timeout=120):
    print(f"\n==== {label} ====", flush=True)
    _, out, err = ssh.exec_command(cmd, get_pty=True, timeout=timeout)
    print(out.read().decode(errors="replace").rstrip())
    e = err.read().decode(errors="replace").strip()
    if e: print(f"[err] {e}")


# 1. SQL UPDATE
GEMINI_DIRECT_URL = "https://gemini-bridge.tejiaapi.com/v1"
GEMINI_DIRECT_KEY = "sk-bridge-9ee72e20a4909eb1ec99c0f8dc8cabdbe0a63ffadc17dae738cd26032d82e770"

print("==== [1/3] 配 gemini 平台直连 bridge ====")
run("UPDATE platforms",
    f"MYSQL_PWD=cahttejiaapi mysql -uchat chat -e "
    f"\"UPDATE platforms SET upstream_url='{GEMINI_DIRECT_URL}', "
    f"upstream_key='{GEMINI_DIRECT_KEY}' WHERE code='gemini'; "
    f"SELECT code, upstream_url, (upstream_key IS NOT NULL) AS k FROM platforms\" 2>&1")


# 2. 触发 gemini 调用 + 看日志
print("\n==== [2/3] 发 gemini 短聊天 (用激活了 gemini 的真实用户) ====")
run("调 gemini-2.5-flash (model 名是 newapi 配置的)",
    "curl -s -X POST -H 'Authorization: Bearer oA78FKM-GviDeRnOoauaShRZNWnNkljpRUYK8KskPYA' "
    "-H 'X-OpenWebUI-User-Id: 17b5ce81-235d-4285-84c8-1504aa3bf214' "
    "-H 'Content-Type: application/json' "
    "-d '{\"model\":\"gemini-2.5-flash\",\"messages\":[{\"role\":\"user\",\"content\":\"hi\"}],\"stream\":false}' "
    "--max-time 30 "
    "http://127.0.0.1:9000/v1/chat/completions | head -c 600", timeout=45)

print("\n[*] 等 2s 写入日志...")
time.sleep(2)

run("最近 30s gateway 日志 — 找 [route]",
    "docker logs aizh-gateway --since 30s 2>&1 | tail -40")


# 3. 对比: 调 grok 仍走 newapi (期望日志没 [route] 字样)
print("\n==== [3/3] 对比: 调 grok (upstream_url=NULL, 期望走 newapi) ====")
run("调 grok",
    "curl -s -X POST -H 'Authorization: Bearer oA78FKM-GviDeRnOoauaShRZNWnNkljpRUYK8KskPYA' "
    "-H 'X-OpenWebUI-User-Id: 17b5ce81-235d-4285-84c8-1504aa3bf214' "
    "-H 'Content-Type: application/json' "
    "-d '{\"model\":\"grok-4.20-fast\",\"messages\":[{\"role\":\"user\",\"content\":\"hi\"}],\"stream\":false}' "
    "--max-time 30 "
    "http://127.0.0.1:9000/v1/chat/completions | head -c 400", timeout=45)

time.sleep(2)
run("最近 15s 日志 — grok 应该没 [route]",
    "docker logs aizh-gateway --since 15s 2>&1 | tail -25")

ssh.close()
print("""
==== ✅ 完成 ====
查看上面日志:
  - gemini 调用应该出现:  [route] gemini-2.5-flash → direct upstream https://gemini-bridge.tejiaapi.com/v1
  - grok 调用应该没有 [route] 日志 (走 newapi)

接下来:
  - 部署稳定后, rebuild 镜像持久化 (cd /opt/gateway-tj && docker build -t gateway:NEW . + 重新 docker run, 这步用户手动操作)
  - 当前 docker cp 状态在容器存活期生效, 容器一旦被 docker stop+rm+run 会丢
""")
