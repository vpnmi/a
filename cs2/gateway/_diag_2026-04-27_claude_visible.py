"""排查 claude 模型为什么显示给没开 claude 的用户."""
import io, sys, paramiko
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect("130.94.30.195", username="root", password="Vpn@070809", timeout=30)


def run(label, cmd):
    print(f"\n==== {label} ====")
    _, out, err = ssh.exec_command(cmd, get_pty=True, timeout=30)
    print(out.read().decode(errors="replace").rstrip())


# 1. chat 库里 claude 系列的 model_pricing 是怎么映射的
run("chat.model_pricing 含 claude 的行 (看 platform_code)",
    "MYSQL_PWD=cahttejiaapi mysql -uchat chat -e "
    "\"SELECT model_code, platform_code, type, enabled FROM model_pricing "
    " WHERE model_code LIKE '%claude%' ORDER BY model_code\" 2>&1")

# 2. claude 平台是不是 enabled
run("chat.platforms 表 (看 claude 是否 enabled)",
    "MYSQL_PWD=cahttejiaapi mysql -uchat chat -e "
    "\"SELECT code, display_name, enabled FROM platforms\" 2>&1")

# 3. 用一个用户(没激活 claude 的) 调 /v1/models, 看 gateway 返回有没有 claude
run("用 17b5ce81-... (激活 gemini+grok, 没激活 claude) 调 /v1/models 看是否含 claude",
    "curl -s -H 'Authorization: Bearer oA78FKM-GviDeRnOoauaShRZNWnNkljpRUYK8KskPYA' "
    "-H 'X-OpenWebUI-User-Id: 17b5ce81-235d-4285-84c8-1504aa3bf214' "
    "http://127.0.0.1:9000/v1/models 2>&1 | python3 -c "
    "'import json,sys;d=json.load(sys.stdin);"
    "ids=[m[\"id\"] for m in d[\"data\"]];"
    "claudes=[i for i in ids if \"claude\" in i.lower()];"
    "print(\"模型总数:\",len(ids));"
    "print(\"含 claude 的:\",claudes if claudes else \"无\");"
    "print(\"非 claude 模型示例:\",ids[:5])'")

# 4. OpenWebUI 直接调 newapi 的 /v1/models (绕开 gateway)
run("api.tejiaapi.com newapi 直连返回的 claude (不经 gateway)",
    "curl -s https://api.tejiaapi.com/v1/models 2>&1 | head -c 200")

# 5. OpenWebUI 看它配了几条外部 connection (DB 里查)
run("OpenWebUI 配的所有 OpenAI connections (DB)",
    "docker exec aizh-postgres psql -U openwebui -d openwebui -c "
    "\"SELECT key, value FROM config WHERE key LIKE '%openai%api_base%' OR key LIKE '%openai%api_key%' OR key LIKE '%connection%' LIMIT 30\" 2>&1 | head -50")

ssh.close()
