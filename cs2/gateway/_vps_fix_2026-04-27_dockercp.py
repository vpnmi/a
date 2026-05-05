"""紧急修复: 容器没 bind-mount, docker cp 5 个文件进容器 + restart 让代码生效.
注意: 这只在容器存活期生效, 容器被 stop+rm 后还需 rebuild 镜像持久化.
"""
import io, sys, time, paramiko
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect("130.94.30.195", username="root", password="Vpn@070809", timeout=30)


def run(label, cmd, timeout=60):
    print(f"\n==== {label} ====")
    _, out, err = ssh.exec_command(cmd, get_pty=True, timeout=timeout)
    print(out.read().decode(errors="replace").rstrip())
    e = err.read().decode(errors="replace").strip()
    if e: print(f"[err] {e}")


# 1. docker cp 5 个文件 (host /opt/gateway-tj → 容器 /app)
files_to_cp = [
    ("/opt/gateway-tj/app/models.py",                "aizh-gateway:/app/app/models.py"),
    ("/opt/gateway-tj/app/services/upstream.py",     "aizh-gateway:/app/app/services/upstream.py"),
    ("/opt/gateway-tj/app/routers/proxy.py",         "aizh-gateway:/app/app/routers/proxy.py"),
    ("/opt/gateway-tj/app/routers/admin.py",         "aizh-gateway:/app/app/routers/admin.py"),
    ("/opt/gateway-tj/app/static/admin.html",        "aizh-gateway:/app/app/static/admin.html"),
]
print("==== [1/3] docker cp 5 个文件进容器 ====")
for src, dst in files_to_cp:
    run(f"  cp {src.split('/')[-1]}", f"docker cp {src} {dst} 2>&1")

# 2. 容器内 verify 文件大小一致
print("\n==== [2/3] 容器内 verify (期望 size 跟 host 一致) ====")
run("  proxy.py size",  "docker exec aizh-gateway stat -c '%s %n' /app/app/routers/proxy.py")
run("  upstream.py size","docker exec aizh-gateway stat -c '%s %n' /app/app/services/upstream.py")
run("  models.py size",  "docker exec aizh-gateway stat -c '%s %n' /app/app/models.py")
run("  proxy.py 含 activated_plats", "docker exec aizh-gateway grep -c activated_plats /app/app/routers/proxy.py")

# 3. restart 让 Python 重新加载
print("\n==== [3/3] restart aizh-gateway (Python 模块重新加载) ====")
run("  restart", "docker restart aizh-gateway 2>&1")
print("[*] 等 6s 启动...")
time.sleep(6)
run("  状态", "docker ps --filter name=aizh-gateway --format '{{.Status}}'")
run("  最近日志", "docker logs aizh-gateway --tail 10 2>&1")

# 4. 立即验证: 用绝对没激活的 user 调 → 期望 0 模型
print("\n==== 立即验证 ====")
run("用 brand-new-uuid-XYZ (没激活) 调 /v1/models",
    "curl -s -H 'Authorization: Bearer oA78FKM-GviDeRnOoauaShRZNWnNkljpRUYK8KskPYA' "
    "-H 'X-OpenWebUI-User-Id: brand-new-uuid-XYZ-12345' "
    "http://127.0.0.1:9000/v1/models 2>&1 | python3 -c "
    "'import json,sys;d=json.load(sys.stdin);print(\"模型数:\",len(d[\"data\"]))' 2>&1")

run("用 17b5ce81-... (激活了 gemini+grok) 调 /v1/models",
    "curl -s -H 'Authorization: Bearer oA78FKM-GviDeRnOoauaShRZNWnNkljpRUYK8KskPYA' "
    "-H 'X-OpenWebUI-User-Id: 17b5ce81-235d-4285-84c8-1504aa3bf214' "
    "http://127.0.0.1:9000/v1/models 2>&1 | python3 -c "
    "'import json,sys;d=json.load(sys.stdin);print(\"模型数:\",len(d[\"data\"]),\"分布:\",sorted(set(m[\"owned_by\"] for m in d[\"data\"])))' 2>&1")

run("用 00aa2409-... (只激活了 grok) 调 /v1/models",
    "curl -s -H 'Authorization: Bearer oA78FKM-GviDeRnOoauaShRZNWnNkljpRUYK8KskPYA' "
    "-H 'X-OpenWebUI-User-Id: 00aa2409-1cdb-4f9b-8cf6-a3bc91304e57' "
    "http://127.0.0.1:9000/v1/models 2>&1 | python3 -c "
    "'import json,sys;d=json.load(sys.stdin);print(\"模型数:\",len(d[\"data\"]),\"分布:\",sorted(set(m[\"owned_by\"] for m in d[\"data\"])))' 2>&1")

ssh.close()
print("""
==== 注意: 这只是当场修复 ====
docker cp 在容器存活期生效, 容器被 docker stop + rm + run (不是 restart) 会丢.
要持久化, 后续要 rebuild 镜像 (cd /opt/gateway-tj && docker build).
""")
