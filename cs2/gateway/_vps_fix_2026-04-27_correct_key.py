"""修正 gemini 平台的 upstream_key 为当前 bridge admin 里实际存在的 key."""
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


# 用户 admin 实际存在的 key (名字"自己用的", use_count=24)
CORRECT_KEY = "sk-bridge-a1ae434c57fa9f265debd700349af5da904eaa2711e7fc5c66c353b87fe18069"

print("==== 更新 gemini 平台的 upstream_key ====")
run("UPDATE",
    f"MYSQL_PWD=cahttejiaapi mysql -uchat chat -e "
    f"\"UPDATE platforms SET upstream_key='{CORRECT_KEY}' WHERE code='gemini'; "
    f"SELECT code, upstream_url, SUBSTRING(upstream_key, 1, 30) AS key_head, LENGTH(upstream_key) AS key_len FROM platforms\" 2>&1")

print("\n==== 再测一次 gemini 调用 ====")
run("调 gemini-2.5-flash",
    "curl -s -X POST -H 'Authorization: Bearer oA78FKM-GviDeRnOoauaShRZNWnNkljpRUYK8KskPYA' "
    "-H 'X-OpenWebUI-User-Id: 17b5ce81-235d-4285-84c8-1504aa3bf214' "
    "-H 'Content-Type: application/json' "
    "-d '{\"model\":\"gemini-2.5-flash\",\"messages\":[{\"role\":\"user\",\"content\":\"hi 用 5 个字回\"}],\"stream\":false}' "
    "--max-time 60 "
    "http://127.0.0.1:9000/v1/chat/completions | head -c 800", timeout=70)

time.sleep(2)
run("看 [route] + bridge 响应日志",
    "docker logs aizh-gateway --since 30s 2>&1 | tail -20")

ssh.close()
print("\n==== ✅ 完成 ====")
