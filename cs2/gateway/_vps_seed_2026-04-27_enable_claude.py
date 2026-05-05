"""启用 claude 平台所有模型 (从 NULL/disabled 改成 claude/enabled, 加友好 display_name)."""
import io, sys, paramiko
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect("130.94.30.195", username="root", password="Vpn@070809", timeout=30)


def run(label, cmd, timeout=60):
    print(f"\n==== {label} ====", flush=True)
    _, out, err = ssh.exec_command(cmd, get_pty=True, timeout=timeout)
    print(out.read().decode(errors="replace").rstrip())


# Claude 模型友好命名 + 排序
CLAUDE_MODELS = [
    # (model_code, display_name, sort_order)
    ("claude-opus-4-7-web",                "Claude Opus 4.7",            10),
    ("claude-opus-4-7-web-thinking",       "Claude Opus 4.7 思考",       11),
    ("claude-opus-4-7",                    "Claude Opus 4.7 (API)",      12),
    ("claude-opus-4-6",                    "Claude Opus 4.6",            20),
    ("claude-opus-4-6-web",                "Claude Opus 4.6 Web",        21),
    ("claude-opus-4-6-web-thinking",       "Claude Opus 4.6 思考",       22),
    ("claude-opus-4-6-web-1M",             "Claude Opus 4.6 1M",         23),
    ("claude-opus-4-5-web",                "Claude Opus 4.5",            30),
    ("claude-sonnet-4-6",                  "Claude Sonnet 4.6",          40),
    ("claude-sonnet-4-6-web",              "Claude Sonnet 4.6 Web",      41),
    ("claude-sonnet-4-6-web-thinking",     "Claude Sonnet 4.6 思考",     42),
    ("claude-sonnet-4-6-web-1M",           "Claude Sonnet 4.6 1M",       43),
    ("claude-sonnet-4-5",                  "Claude Sonnet 4.5",          50),
    ("claude-sonnet-4-5-web",              "Claude Sonnet 4.5 Web",      51),
    ("claude-haiku-4-5",                   "Claude Haiku 4.5 (快速)",    60),
]

sql_lines = ["USE chat;"]
for code, name, sort in CLAUDE_MODELS:
    sql_lines.append(
        f"UPDATE model_pricing SET platform_code='claude', enabled=1, "
        f"display_name='{name}', sort_order={sort} WHERE model_code='{code}';"
    )
# 验证
sql_lines.append(
    "SELECT model_code, display_name, type, enabled, sort_order "
    "FROM model_pricing WHERE platform_code='claude' ORDER BY sort_order;"
)

sftp = ssh.open_sftp()
remote_sql = "/opt/gateway-tj/_seed_claude_2026-04-27.sql"
with sftp.open(remote_sql, "w") as f:
    f.write("\n".join(sql_lines))
sftp.close()

run("跑 SQL 启用 claude 模型",
    f"MYSQL_PWD=cahttejiaapi mysql -uchat chat < {remote_sql} 2>&1")

# 验证 list_models 返回
print("\n==== 验证 ====")
run("用激活了 claude 的用户调 /v1/models, 看 claude 数",
    "MYSQL_PWD=cahttejiaapi mysql -uchat chat -e "
    "\"SELECT user_id FROM user_platform_balance WHERE platform='claude' AND total_recharged_cents>0 LIMIT 1\" -B -N 2>/dev/null "
    "| head -1 | xargs -I{} curl -s "
    "-H 'Authorization: Bearer oA78FKM-GviDeRnOoauaShRZNWnNkljpRUYK8KskPYA' "
    "-H 'X-OpenWebUI-User-Id: {}' "
    "http://127.0.0.1:9000/v1/models | python3 -c "
    "'import json,sys;d=json.load(sys.stdin);"
    "claudes=[m[\"id\"] for m in d[\"data\"] if m[\"owned_by\"]==\"claude\"];"
    "print(f\"claude 模型数={len(claudes)}\");"
    "[print(\"  \"+i) for i in claudes[:20]]'")

ssh.close()
print("\n==== ✅ 完成 ====")
print("用户刷新 chat.tejiaapi.com (Ctrl+Shift+R), dropdown 立即看到 claude 模型.")
