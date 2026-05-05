"""备份 compose, 加 BYPASS_MODEL_ACCESS_CONTROL=true, 重启 openwebui, 验证."""
import io, sys, time, paramiko
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect("130.94.30.195", username="root", password="Vpn@070809", timeout=30)


def run(label, cmd, timeout=60):
    print(f"\n==== {label} ====", flush=True)
    print(f"$ {cmd}", flush=True)
    _, out, err = ssh.exec_command(cmd, get_pty=True, timeout=timeout)
    o = out.read().decode(errors="replace")
    e = err.read().decode(errors="replace")
    if o.strip(): print(o.rstrip())
    if e.strip(): print(f"[stderr] {e.rstrip()}")
    return o, e


run("1. 备份 compose", "cp /opt/ai-platform/aizhenghe/docker-compose.yml /opt/ai-platform/aizhenghe/docker-compose.yml.bak.$(date +%s) && ls /opt/ai-platform/aizhenghe/*.bak.* | tail -3")

# 检查是否已经存在该 env, 避免重复插入
already, _ = run("2. 检查 BYPASS 是否已存在", "grep -c 'BYPASS_MODEL_ACCESS_CONTROL' /opt/ai-platform/aizhenghe/docker-compose.yml || true")
if already.strip().split()[-1].isdigit() and int(already.strip().split()[-1]) > 0:
    print("[!] 已经存在, 跳过插入", flush=True)
else:
    run("3. 在 ENABLE_OLLAMA_API 后插入 BYPASS env",
        "sed -i '/^      - ENABLE_OLLAMA_API=false/a\\      - BYPASS_MODEL_ACCESS_CONTROL=true' /opt/ai-platform/aizhenghe/docker-compose.yml")

run("4. 验证 compose 里现在能看到这行",
    "grep -B1 -A1 BYPASS_MODEL_ACCESS_CONTROL /opt/ai-platform/aizhenghe/docker-compose.yml")

run("5. docker compose up -d openwebui (重启 openwebui 容器)",
    "cd /opt/ai-platform/aizhenghe && docker compose up -d openwebui 2>&1", timeout=120)

print("\n[+] 等 8s openwebui 启动...", flush=True)
time.sleep(8)

run("6. 验证 openwebui 容器内 env 已生效",
    "docker exec aizh-openwebui env 2>/dev/null | grep -i bypass || echo '<还没生效>'")

run("7. openwebui 容器健康", "docker ps --filter name=aizh-openwebui --format '{{.Names}}\\t{{.Status}}'")

run("8. 模型 API 仍正常", "curl -s http://127.0.0.1:9000/v1/models -H 'Authorization: Bearer oA78FKM-GviDeRnOoauaShRZNWnNkljpRUYK8KskPYA' -H 'X-OpenWebUI-User-Id: t' | python3 -c 'import sys,json; print(\"模型数:\", len(json.load(sys.stdin)[\"data\"]))'")

ssh.close()
print("\n[+] 完成. 让用户用无痕窗口刷 chat.tejiaapi.com 验证模型菜单.", flush=True)
