"""把 bridge 实际暴露的全部 gemini 模型 (含 3 个 virtual 别名) 同步到 chat.model_pricing.
现状: 库里只有 3 个 → 加完 14 个总共.
保留旧 row (避免破坏 usage_log 引用), INSERT IGNORE 不冲突, UPDATE 已有的 enabled+name.
"""
import io, sys, paramiko
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect("130.94.30.195", username="root", password="Vpn@070809", timeout=30)


def run(label, cmd, timeout=60):
    print(f"\n==== {label} ====", flush=True)
    _, out, err = ssh.exec_command(cmd, get_pty=True, timeout=timeout)
    print(out.read().decode(errors="replace").rstrip())
    e = err.read().decode(errors="replace").strip()
    if e: print(f"[err] {e}")


# bridge 暴露的全部 14 个 gemini model id (从 bridge.js /v1/models endpoint 实测)
# (model_code, display_name, type, sort_order)
GEMINI_MODELS = [
    # Virtual 别名 (顶部显示 — 推荐用户用)
    ("gemini",                                  "Gemini (自动)",         "text",  10),
    ("gemini-fast",                             "Gemini 极速",           "text",  11),
    ("gemini-pro",                              "Gemini Pro",            "text",  12),
    # 真实 text 模型
    ("gemini-2.0-flash",                        "Gemini 2.0 极速",       "text",  20),
    ("gemini-2.5-flash",                        "Gemini 2.5 极速",       "text",  21),
    ("gemini-2.5-flash-preview-04-17",          "Gemini 2.5 极速 0417",  "text",  22),
    ("gemini-2.5-flash-preview-05-20",          "Gemini 2.5 极速 0520",  "text",  23),
    ("gemini-2.5-flash-preview-09-2025",        "Gemini 2.5 极速 0925",  "text",  24),
    ("gemini-3-flash-preview",                  "Gemini 3 极速",         "text",  25),
    ("gemini-advanced",                         "Gemini 高级",           "text",  30),
    # 画图模型
    ("gemini-2.5-flash-image-preview",          "Gemini 2.5 画图",       "image", 40),
    ("gemini-3-pro-image-preview-11-2025",      "Gemini 3 画图 (高级)",  "image", 41),
    # TTS 音频
    ("gemini-2.5-flash-preview-tts",            "Gemini 2.5 音频",       "audio", 50),
    # 兜底
    ("gemini-apps-while-signed-out",            "Gemini 匿名兜底",       "text",  99),
]

# 生成 INSERT...ON DUPLICATE KEY UPDATE SQL (幂等)
sql_lines = [
    "USE chat;",
    "INSERT INTO model_pricing (model_code, platform_code, type, display_name, enabled, sort_order) VALUES",
]
values = []
for code, name, typ, sort in GEMINI_MODELS:
    values.append(f"  ('{code}', 'gemini', '{typ}', '{name}', 1, {sort})")
sql_lines.append(",\n".join(values))
sql_lines.append("ON DUPLICATE KEY UPDATE")
sql_lines.append("  platform_code='gemini', type=VALUES(type), display_name=VALUES(display_name),")
sql_lines.append("  enabled=1, sort_order=VALUES(sort_order);")

# 把已经存在的 'gemini-2.5-flash-image' (跟 bridge 不一致的旧名字) 标 enabled=0 (保留行避日志引用问题)
sql_lines.append(
    "UPDATE model_pricing SET enabled=0, display_name='[旧] Gemini 2.5 画图 (改用 image-preview)' "
    "WHERE model_code='gemini-2.5-flash-image';"
)

# 验证
sql_lines.append(
    "SELECT model_code, display_name, type, enabled, sort_order FROM model_pricing "
    "WHERE platform_code='gemini' ORDER BY sort_order, model_code;"
)

sql_full = "\n".join(sql_lines)

# 写到 VPS 临时文件再跑
sftp = ssh.open_sftp()
remote_sql = "/opt/gateway-tj/_seed_gemini_models_2026-04-27.sql"
with sftp.open(remote_sql, "w") as f:
    f.write(sql_full)
sftp.close()

print("==== [1/2] 跑 SQL ====")
run(f"执行 {remote_sql}",
    f"MYSQL_PWD=cahttejiaapi mysql -uchat chat < {remote_sql} 2>&1")

# 不需要 restart gateway — model_pricing 是每次请求时查 DB, 即时生效
print("\n==== [2/2] 验证 list_models 返回 (用 17b5ce81 激活了 gemini+grok) ====")
run("数 gemini 模型",
    "curl -s -H 'Authorization: Bearer oA78FKM-GviDeRnOoauaShRZNWnNkljpRUYK8KskPYA' "
    "-H 'X-OpenWebUI-User-Id: 17b5ce81-235d-4285-84c8-1504aa3bf214' "
    "http://127.0.0.1:9000/v1/models | python3 -c "
    "'import json,sys;d=json.load(sys.stdin);"
    "geminis=[m for m in d[\"data\"] if m[\"owned_by\"]==\"gemini\"];"
    "print(f\"gemini 模型数={len(geminis)}\");"
    "[print(f\"  {m[\\\"id\\\"]:42} → {m[\\\"name\\\"]}\") for m in geminis]'")

ssh.close()
print("""
==== ✅ ====
现在 chat 站刷新, gemini 系列应该看到 14 个模型 (含 Gemini 自动 / Gemini 极速 / Gemini Pro 等友好别名).
默认建议用户选 "Gemini (自动)" — 自动判断意图 (画图/视频/文本) 选最合适的模型.
""")
