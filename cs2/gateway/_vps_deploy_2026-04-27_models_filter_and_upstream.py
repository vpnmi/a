"""部署 2026-04-27:
  P0: gateway list_models 按用户激活过滤
  P1: platforms 表加 upstream_url + upstream_key, 支持平台直连上游 (绕 newapi)

步骤:
  1. SCP 5 个改动文件 + 1 个新 service 文件
  2. MySQL: ALTER TABLE platforms ADD upstream_url, upstream_key
  3. docker restart aizh-gateway (bind-mount, 代码热加载)
  4. 验证: /v1/models 用户过滤 + 平台 schema + 启动日志
"""
import io
import sys
import time
import paramiko

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect("130.94.30.195", username="root", password="Vpn@070809", timeout=60)
sftp = ssh.open_sftp()


def run(label, cmd, timeout=120):
    print(f"\n==== {label} ====", flush=True)
    _, out, err = ssh.exec_command(cmd, get_pty=True, timeout=timeout)
    text = out.read().decode(errors="replace").rstrip()
    if text:
        print(text)
    e = err.read().decode(errors="replace").strip()
    if e:
        print(f"[err] {e}")


# ============================================================
# 1. SCP 改动文件
# ============================================================
LOCAL_BASE = "c:/Users/li/Desktop/curosr/cs2/gateway"
REMOTE_BASE = "/opt/gateway-tj"
files = [
    ("app/models.py",                  REMOTE_BASE + "/app/models.py"),
    ("app/services/upstream.py",       REMOTE_BASE + "/app/services/upstream.py"),  # 新文件
    ("app/routers/proxy.py",           REMOTE_BASE + "/app/routers/proxy.py"),
    ("app/routers/admin.py",           REMOTE_BASE + "/app/routers/admin.py"),
    ("app/static/admin.html",          REMOTE_BASE + "/app/static/admin.html"),
]
print("==== [1/4] SCP 改动文件 ====", flush=True)
for local, remote in files:
    try:
        sftp.put(f"{LOCAL_BASE}/{local}", remote)
        size = sftp.stat(remote).st_size
        print(f"  [+] {local}  ({size} bytes)")
    except Exception as e:
        print(f"  [!] {local} FAIL: {e}")
        sys.exit(1)


# ============================================================
# 2. SQL migration: ALTER platforms ADD upstream_url + upstream_key
# ============================================================
migration_sql = """
SET FOREIGN_KEY_CHECKS = 0;

-- 检查列是否已存在 (幂等), 不存在则加
SET @col_url := (SELECT COUNT(*) FROM information_schema.COLUMNS
                 WHERE TABLE_SCHEMA='chat' AND TABLE_NAME='platforms' AND COLUMN_NAME='upstream_url');
SET @sql := IF(@col_url = 0,
  'ALTER TABLE platforms ADD COLUMN upstream_url VARCHAR(255) NULL COMMENT ''直连上游 Base URL (绕 newapi). NULL = 走 newapi'' AFTER sort_order',
  'SELECT ''upstream_url 已存在, 跳过'' AS info');
PREPARE s FROM @sql; EXECUTE s; DEALLOCATE PREPARE s;

SET @col_key := (SELECT COUNT(*) FROM information_schema.COLUMNS
                 WHERE TABLE_SCHEMA='chat' AND TABLE_NAME='platforms' AND COLUMN_NAME='upstream_key');
SET @sql := IF(@col_key = 0,
  'ALTER TABLE platforms ADD COLUMN upstream_key VARCHAR(255) NULL COMMENT ''直连上游 Bearer key'' AFTER upstream_url',
  'SELECT ''upstream_key 已存在, 跳过'' AS info');
PREPARE s FROM @sql; EXECUTE s; DEALLOCATE PREPARE s;

SET FOREIGN_KEY_CHECKS = 1;

-- 验证
SELECT code, display_name, upstream_url, (upstream_key IS NOT NULL) AS upstream_key_set FROM platforms;
SELECT 'OK migration done' AS status;
"""

sftp_w = ssh.open_sftp()
remote_sql = REMOTE_BASE + "/_migration_2026-04-27_platforms_upstream.sql"
with sftp_w.open(remote_sql, "w") as f:
    f.write(migration_sql)
sftp_w.close()
sftp.close()

print("\n==== [2/4] 跑 SQL migration ====", flush=True)
run("MySQL ALTER TABLE platforms",
    f"MYSQL_PWD=cahttejiaapi mysql -uchat chat < {remote_sql} 2>&1")


# ============================================================
# 3. docker restart aizh-gateway
# ============================================================
print("\n==== [3/4] 重启 gateway (bind-mount, 代码热加载) ====", flush=True)
run("docker restart aizh-gateway",
    "docker restart aizh-gateway 2>&1")

print("\n[*] 等 6s gateway 起来...", flush=True)
time.sleep(6)

run("gateway 容器状态",
    "docker ps --filter name=aizh-gateway --format '{{.Image}} {{.Status}}'")

run("gateway 启动日志 (找 import error / Traceback)",
    "docker logs aizh-gateway --tail 30 2>&1")


# ============================================================
# 4. 验证
# ============================================================
print("\n==== [4/4] 功能验证 ====", flush=True)

run("schema: platforms 表新增的 upstream_url / upstream_key 列",
    "MYSQL_PWD=cahttejiaapi mysql -uchat chat -e 'DESC platforms' 2>&1 | grep -E 'upstream|Field'")

run("调 /v1/models (没 X-OpenWebUI-User-Id 头, 看 deps 怎么处理)",
    "curl -s -H 'Authorization: Bearer oA78FKM-GviDeRnOoauaShRZNWnNkljpRUYK8KskPYA' "
    "http://127.0.0.1:9000/v1/models | head -c 500")

# 找一个真实激活了某平台的 user_id 测过滤效果
run("找一个真实激活过任何平台的 user_id",
    "MYSQL_PWD=cahttejiaapi mysql -uchat chat -e "
    "\"SELECT user_id, platform, total_recharged_cents FROM user_platform_balance "
    " WHERE total_recharged_cents > 0 LIMIT 3\" 2>&1")

# 不带 user-id 的"匿名"用户 — 看 list_models 返回啥 (按新逻辑应该是空 [])
run("调 /v1/models 用 user_id=test_no_activation (没激活任何平台)",
    "curl -s -H 'Authorization: Bearer oA78FKM-GviDeRnOoauaShRZNWnNkljpRUYK8KskPYA' "
    "-H 'X-OpenWebUI-User-Id: test_no_activation_user' "
    "http://127.0.0.1:9000/v1/models 2>&1")

print("\n==== ✅ 部署完成 ====", flush=True)
print("""
下一步 (在 admin UI 里手动配置 gemini 直连):
  1. 浏览器打开 https://api.tejiaapi.com/admin (或 gateway admin 实际地址)
  2. 套餐管理 → 编辑 gemini 平台
  3. 滚到底部"直连上游"区域:
       upstream_url:  https://gemini-bridge.tejiaapi.com/v1
       upstream_key:  sk-bridge-9ee72e20a4909eb1ec99c0f8dc8cabdbe0a63ffadc17dae738cd26032d82e770
  4. 保存 → 发个 gemini 聊天 → 看 docker logs aizh-gateway | grep '\\[route\\]'
     期望: [route] gemini-2.5-flash → direct upstream https://gemini-bridge.tejiaapi.com/v1
  5. 测速度: 用同一 prompt 对比直连前后, 应该快 1-1.5 秒
""", flush=True)

ssh.close()
