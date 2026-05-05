"""排查 list_models 过滤未生效原因."""
import io, sys, paramiko
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect("130.94.30.195", username="root", password="Vpn@070809", timeout=30)


def run(label, cmd):
    print(f"\n==== {label} ====")
    _, out, err = ssh.exec_command(cmd, get_pty=True, timeout=30)
    print(out.read().decode(errors="replace").rstrip())
    e = err.read().decode(errors="replace").strip()
    if e: print(f"[err] {e}")


# 1. 容器内的 proxy.py 是否是新代码 (含 'activated_plats' 关键字)
run("容器内 proxy.py 是否新代码 (期望 grep 命中 1+)",
    "docker exec aizh-gateway grep -c 'activated_plats' /app/app/routers/proxy.py 2>&1")

run("容器内 proxy.py list_models 函数定义",
    "docker exec aizh-gateway grep -A 20 'def list_models' /app/app/routers/proxy.py 2>&1 | head -30")

# 2. test_no_activation_user 在 db 里到底有没有 row
run("查 test_no_activation_user 的 user_platform_balance",
    "MYSQL_PWD=cahttejiaapi mysql -uchat chat -e "
    "\"SELECT * FROM user_platform_balance WHERE user_id = 'test_no_activation_user'\" 2>&1")

# 3. 完全肯定不存在的 user_id (随机 UUID)
run("用 99999999-bbbb-cccc-dddd-000000000000 调 /v1/models",
    "curl -s -H 'Authorization: Bearer oA78FKM-GviDeRnOoauaShRZNWnNkljpRUYK8KskPYA' "
    "-H 'X-OpenWebUI-User-Id: 99999999-bbbb-cccc-dddd-000000000000' "
    "http://127.0.0.1:9000/v1/models 2>&1 | head -c 500")

# 4. 用真实激活了 gemini 的用户调 (期望返回 gemini 模型)
run("用 17b5ce81-... (激活了 gemini+grok) 调 /v1/models",
    "curl -s -H 'Authorization: Bearer oA78FKM-GviDeRnOoauaShRZNWnNkljpRUYK8KskPYA' "
    "-H 'X-OpenWebUI-User-Id: 17b5ce81-235d-4285-84c8-1504aa3bf214' "
    "http://127.0.0.1:9000/v1/models 2>&1 | python3 -c "
    "'import json,sys;d=json.load(sys.stdin);print(\"模型数:\",len(d[\"data\"]),\"分布:\",set(m[\"owned_by\"] for m in d[\"data\"]))' 2>&1")

# 5. 用没激活任何东西的 user 看返回 (期望 0 模型)
run("用 brand-new-uuid-9999 (绝对没激活) 调 /v1/models",
    "curl -s -H 'Authorization: Bearer oA78FKM-GviDeRnOoauaShRZNWnNkljpRUYK8KskPYA' "
    "-H 'X-OpenWebUI-User-Id: brand-new-uuid-9999' "
    "http://127.0.0.1:9000/v1/models 2>&1 | python3 -c "
    "'import json,sys;d=json.load(sys.stdin);print(\"模型数:\",len(d[\"data\"]))' 2>&1")

ssh.close()
