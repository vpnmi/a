"""部署 v3: user_profiles 表 + email 显示.

步骤:
  1. SCP 修改的源码 (models.py, deps.py, admin.py, admin.html)
  2. CREATE TABLE user_profiles 在 MySQL chat
  3. 从 PG aizh-postgres "user" 表拉所有 (id, email) 回填到 MySQL user_profiles
  4. VPS docker build gateway:p10
  5. 切 gateway 容器到 p10
  6. 验证 (容器状态 / /admin/users 含 email 字段)

执行: python _vps_deploy_v3_user_profiles.py
"""
import io
import sys
import time
import paramiko

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect("130.94.30.195", username="root", password="Vpn@070809", timeout=30)
sftp = ssh.open_sftp()


def run(label, cmd, timeout=600):
    print(f"\n==== {label} ====", flush=True)
    _, out, err = ssh.exec_command(cmd, get_pty=True, timeout=timeout)
    out_text = out.read().decode(errors="replace").rstrip()
    if out_text:
        print(out_text, flush=True)
    e = err.read().decode(errors="replace").strip()
    if e:
        print(f"[err] {e}", flush=True)


# 1. SCP modified source files
LOCAL_BASE = "c:/Users/li/Desktop/curosr/cs2/gateway"
REMOTE_BASE = "/opt/gateway-tj"

files = [
    ("app/models.py",          REMOTE_BASE + "/app/models.py"),
    ("app/deps.py",            REMOTE_BASE + "/app/deps.py"),
    ("app/routers/admin.py",   REMOTE_BASE + "/app/routers/admin.py"),
    ("app/static/admin.html",  REMOTE_BASE + "/app/static/admin.html"),
]
print("==== SCP files ====")
for local, remote in files:
    sftp.put(f"{LOCAL_BASE}/{local}", remote)
    print(f"  [+] {local} -> {remote}")
sftp.close()

# 2. CREATE TABLE user_profiles (幂等)
run("CREATE TABLE user_profiles",
    "MYSQL_PWD=cahttejiaapi mysql -uchat chat -e \""
    "CREATE TABLE IF NOT EXISTS user_profiles ("
    "  user_id VARCHAR(64) NOT NULL,"
    "  email VARCHAR(255) NULL,"
    "  last_seen_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,"
    "  created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,"
    "  PRIMARY KEY (user_id),"
    "  KEY idx_email (email)"
    ") ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='用户画像缓存'\" 2>&1")

run("验证 user_profiles 列",
    "MYSQL_PWD=cahttejiaapi mysql -uchat chat -e 'DESC user_profiles' 2>&1")

# 3. PG → MySQL 回填
# 从 docker exec aizh-postgres 拉 (id, email) 用 \t 分隔, 然后 INSERT IGNORE
run("PG 用户数",
    "docker exec aizh-postgres psql -U openwebui -d openwebui -t -c "
    "\"SELECT COUNT(*) FROM \\\"user\\\"\" 2>&1")

# 用 -A (no align) -F E'\t' (tab sep) -t (no header), 然后 awk 转成 INSERT 语句
# user table: id (uuid), email
print("\n==== 回填 PG → MySQL ====", flush=True)
backfill_cmd = (
    "docker exec aizh-postgres psql -U openwebui -d openwebui -A -F '|' -t "
    "-c \"SELECT id, email FROM \\\"user\\\" WHERE email IS NOT NULL\" 2>/dev/null "
    "| while IFS='|' read -r uid email; do "
    "  if [ -n \"$uid\" ] && [ -n \"$email\" ]; then "
    "    MYSQL_PWD=cahttejiaapi mysql -uchat chat -e "
    "      \"INSERT INTO user_profiles (user_id, email) VALUES ('$uid', '$email') "
    "       ON DUPLICATE KEY UPDATE email = VALUES(email)\" 2>/dev/null; "
    "  fi; "
    "done; echo done"
)
run("backfill", backfill_cmd, timeout=120)

run("回填后 user_profiles 行数",
    "MYSQL_PWD=cahttejiaapi mysql -uchat chat -e 'SELECT COUNT(*) FROM user_profiles' 2>&1")

run("回填后 sample (前 5)",
    "MYSQL_PWD=cahttejiaapi mysql -uchat chat -e "
    "'SELECT user_id, email FROM user_profiles ORDER BY created_at DESC LIMIT 5' 2>&1")

run("有余额的用户中, 多少有 email",
    "MYSQL_PWD=cahttejiaapi mysql -uchat chat -e "
    "\"SELECT COUNT(DISTINCT b.user_id) AS users_with_balance, "
    "        COUNT(DISTINCT p.user_id) AS users_with_email "
    " FROM user_platform_balance b "
    " LEFT JOIN user_profiles p ON p.user_id = b.user_id\" 2>&1")

# 4. build gateway:p10
run("docker build gateway:p10",
    f"cd {REMOTE_BASE} && docker build -t gateway:p10 . 2>&1 | tail -8",
    timeout=600)

run("gateway:p10 镜像",
    "docker images gateway:p10 --format '{{.ID}} {{.Size}} {{.CreatedSince}}'")

# 5. 切到 p10
run("docker rm + run gateway:p10",
    "docker rm -f aizh-gateway 2>/dev/null; "
    "docker run -d --name aizh-gateway --restart unless-stopped "
    "--network aizhenghe-net -p 127.0.0.1:9000:9000 "
    "--env-file /opt/ai-platform/aizhenghe/.env.gateway "
    "--add-host=host.docker.internal:host-gateway "
    "gateway:p10 2>&1 | tail -3")

print("[*] 等 6s gateway 起来...", flush=True)
time.sleep(6)

# 6. 验证
run("gateway 状态",
    "docker ps --filter name=aizh-gateway --format '{{.Image}} {{.Status}}'")

run("gateway 启动日志",
    "docker logs aizh-gateway --tail 12 2>&1")

run("/health",
    "curl -s -o /dev/null -w 'http_code=%{http_code}\\n' http://127.0.0.1:9000/health")

run("/admin/users 第一页 (含 email)",
    "curl -s 'http://127.0.0.1:9000/admin/users?limit=5' "
    "-H 'Authorization: Bearer AxdgdxoF6bnnC_bv9dozmKf3bhCSgoMtvJiZtC5ZcQI' "
    "| python3 -c 'import sys,json; d=json.load(sys.stdin); "
    "print(\"total:\", d[\"total\"]); "
    "[print(it[\"user_id\"][:8] + \"...\", \"email=\" + str(it.get(\"email\")), \"bal=\" + str(it[\"balance_cents\"])) "
    " for it in d[\"items\"][:10]]'")

run("/admin/users 邮箱搜索 (gmail)",
    "curl -s 'http://127.0.0.1:9000/admin/users?q=gmail&limit=5' "
    "-H 'Authorization: Bearer AxdgdxoF6bnnC_bv9dozmKf3bhCSgoMtvJiZtC5ZcQI' "
    "| python3 -c 'import sys,json; d=json.load(sys.stdin); "
    "print(\"total:\", d[\"total\"]); "
    "[print(it.get(\"email\"), it[\"user_id\"][:8] + \"...\") for it in d[\"items\"]]'")

print("\n" + "=" * 60, flush=True)
print("[+] 部署完成 (v3 user_profiles).", flush=True)
print("  浏览器开 https://admin.tejiaapi.com → 用户 tab", flush=True)
print("  应该看到: 邮箱 | UserID 截断 | 余额 | 充值 | 消费 | 最后活跃 | 操作", flush=True)
print("  可输入邮箱/uid 模糊搜索. 点详情看完整信息.", flush=True)
ssh.close()
