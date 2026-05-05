"""部署 v4: 通用激活码.

步骤:
  1. SCP 修改的源码 (models.py, redeem.py, user.py, user_self.py, admin.py, admin.html, my.html)
  2. MySQL 迁移: activation_codes.platform 改 nullable + FK 改 ON DELETE SET NULL
  3. 重启 aizh-gateway 容器 (Python 模块重新加载)
  4. 验证: 平台码原状, 生成 5 张通用码测一下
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


# 1. SCP files
LOCAL_BASE = "c:/Users/li/Desktop/curosr/cs2/gateway"
REMOTE_BASE = "/opt/gateway-tj"
files = [
    ("app/models.py",                  REMOTE_BASE + "/app/models.py"),
    ("app/services/redeem.py",         REMOTE_BASE + "/app/services/redeem.py"),
    ("app/routers/admin.py",           REMOTE_BASE + "/app/routers/admin.py"),
    ("app/routers/user.py",            REMOTE_BASE + "/app/routers/user.py"),
    ("app/routers/user_self.py",       REMOTE_BASE + "/app/routers/user_self.py"),
    ("app/static/admin.html",          REMOTE_BASE + "/app/static/admin.html"),
    ("app/static/my.html",             REMOTE_BASE + "/app/static/my.html"),
]
print("==== SCP files ====")
for local, remote in files:
    sftp.put(f"{LOCAL_BASE}/{local}", remote)
    print(f"  [+] {local} -> {remote}")
sftp.close()

# 2. 迁移 SQL — activation_codes.platform 改 nullable, FK 改 ON DELETE SET NULL
migration_sql = """
SET FOREIGN_KEY_CHECKS = 0;

-- 找当前 FK 名 + 删
SET @fk := (SELECT CONSTRAINT_NAME FROM information_schema.KEY_COLUMN_USAGE
            WHERE TABLE_SCHEMA='chat' AND TABLE_NAME='activation_codes'
              AND COLUMN_NAME='platform' AND REFERENCED_TABLE_NAME='platforms' LIMIT 1);
SET @sql := IF(@fk IS NOT NULL, CONCAT('ALTER TABLE activation_codes DROP FOREIGN KEY ', @fk), 'SELECT ''no fk'' AS info');
PREPARE s FROM @sql; EXECUTE s; DEALLOCATE PREPARE s;

-- 改 nullable (幂等: 已经 NULL 也安全)
ALTER TABLE activation_codes MODIFY platform VARCHAR(32) NULL COMMENT 'NULL=通用码(用户兑换时自选平台), 否则=绑定平台';

-- 重建 FK ON DELETE SET NULL
ALTER TABLE activation_codes
  ADD CONSTRAINT fk_code_platform FOREIGN KEY (platform) REFERENCES platforms(code) ON DELETE SET NULL;

SET FOREIGN_KEY_CHECKS = 1;

-- 验证
SHOW COLUMNS FROM activation_codes LIKE 'platform';
SELECT 'OK universal-codes migration done' AS status;
"""

# 写到临时文件再跑
sftp = ssh.open_sftp()
remote_sql = REMOTE_BASE + "/_migration_v4_universal_codes.sql"
with sftp.open(remote_sql, "w") as f:
    f.write(migration_sql)
sftp.close()

run("跑迁移 SQL",
    f"MYSQL_PWD=cahttejiaapi mysql -uchat chat < {remote_sql} 2>&1")

run("迁移后 platform 列",
    "MYSQL_PWD=cahttejiaapi mysql -uchat chat -e 'DESC activation_codes' 2>&1 | head -20")

# 3. 重启 gateway
run("重启 gateway (代码热加载)",
    "docker restart aizh-gateway 2>&1")

print("[*] 等 6s gateway 起来...", flush=True)
time.sleep(6)

run("gateway 状态",
    "docker ps --filter name=aizh-gateway --format '{{.Image}} {{.Status}}'")

run("gateway 启动日志",
    "docker logs aizh-gateway --tail 12 2>&1")

# 4. 测试通用码 generation + redemption
run("生成 3 张通用码 (¥10 测试)",
    "curl -s -X POST http://127.0.0.1:9000/admin/codes/batch "
    "-H 'Authorization: Bearer AxdgdxoF6bnnC_bv9dozmKf3bhCSgoMtvJiZtC5ZcQI' "
    "-H 'Content-Type: application/json' "
    "-d '{\"platform\":\"_universal\",\"amount_cents\":1000,\"count\":3,\"note\":\"v4 test\"}' "
    "| python3 -m json.tool 2>&1 | head -20")

run("DB 查通用码 (platform IS NULL)",
    "MYSQL_PWD=cahttejiaapi mysql -uchat chat -e "
    "\"SELECT code, platform, amount_cents, status FROM activation_codes "
    " WHERE batch_note='v4 test' ORDER BY generated_at DESC LIMIT 5\" 2>&1")

run("生成 1 张平台绑定码 (grok ¥10) — 仍能用",
    "curl -s -X POST http://127.0.0.1:9000/admin/codes/batch "
    "-H 'Authorization: Bearer AxdgdxoF6bnnC_bv9dozmKf3bhCSgoMtvJiZtC5ZcQI' "
    "-H 'Content-Type: application/json' "
    "-d '{\"platform\":\"grok\",\"amount_cents\":1000,\"count\":1,\"note\":\"v4 test grok\"}' "
    "| python3 -m json.tool 2>&1 | head -10")

run("DB 查 grok 码 (platform=grok)",
    "MYSQL_PWD=cahttejiaapi mysql -uchat chat -e "
    "\"SELECT code, platform, amount_cents FROM activation_codes "
    " WHERE batch_note='v4 test grok' LIMIT 1\" 2>&1")

print("\n" + "=" * 60, flush=True)
print("[+] v4 部署完成. 测试清单:", flush=True)
print("  1. admin.tejiaapi.com → 激活码 → 批量生成 → 类型选 '🌐 通用'", flush=True)
print("  2. 生成的码列表显示 '🌐 通用' 标签 (灰色 dashed)", flush=True)
print("  3. chat.tejiaapi.com/my → 任意平台卡片底部输入通用码 → 激活 → toast 显示 '🌐 通用码激活成功! 绑定到 XXX'", flush=True)
print("  4. 平台码 (GROK-...) 在任何卡片输入仍能用 (按绑定平台扣)", flush=True)
ssh.close()
