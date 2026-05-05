"""部署 v2: 文本日限额按模型 + 平台/模型 admin CRUD + sync 上游模型.

步骤:
  1. SCP 修改的源码 (models.py, quota.py, admin.py, user.py, admin.html, my.html)
  2. SCP 数据库迁移 SQL 到 VPS
  3. 在 VPS 跑迁移 (MySQL chat 库)
  4. VPS docker build gateway:p9
  5. 切 gateway 容器到 p9
  6. 验证 (容器状态 / /admin/platforms / /v1/models / 现存模型 daily_text_limit)

执行: python _vps_deploy_v2_per_model_quota.py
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


def run(label, cmd, timeout=600, check_err=True):
    print(f"\n==== {label} ====", flush=True)
    _, out, err = ssh.exec_command(cmd, get_pty=True, timeout=timeout)
    out_text = out.read().decode(errors="replace").rstrip()
    if out_text:
        print(out_text, flush=True)
    e = err.read().decode(errors="replace").strip()
    if e and check_err:
        print(f"[err] {e}", flush=True)


# --------------------------------------------------------------
# 1. SCP modified source files
# --------------------------------------------------------------
LOCAL_BASE = "c:/Users/li/Desktop/curosr/cs2/gateway"
REMOTE_BASE = "/opt/gateway-tj"

files = [
    ("app/models.py",                  REMOTE_BASE + "/app/models.py"),
    ("app/services/quota.py",          REMOTE_BASE + "/app/services/quota.py"),
    ("app/routers/admin.py",           REMOTE_BASE + "/app/routers/admin.py"),
    ("app/routers/user.py",            REMOTE_BASE + "/app/routers/user.py"),
    ("app/static/admin.html",          REMOTE_BASE + "/app/static/admin.html"),
    ("app/static/my.html",             REMOTE_BASE + "/app/static/my.html"),
    ("_migration_v2_per_model_text_limit.sql",
                                       REMOTE_BASE + "/_migration_v2_per_model_text_limit.sql"),
]
print("==== SCP files ====")
for local, remote in files:
    sftp.put(f"{LOCAL_BASE}/{local}", remote)
    print(f"  [+] {local} -> {remote}")
sftp.close()

# --------------------------------------------------------------
# 2. MySQL 迁移 (宝塔本机 :3306, 用户 chat / pwd cahttejiaapi, 库 chat)
# --------------------------------------------------------------
# 宝塔 MySQL 在 host 上, 不是 docker 内. 直接在 VPS host 跑 mysql client.
run("迁移前 platforms 列",
    "MYSQL_PWD=cahttejiaapi mysql -uchat chat -e 'DESC platforms' 2>&1 | head -20")

run("迁移前 model_pricing 列",
    "MYSQL_PWD=cahttejiaapi mysql -uchat chat -e 'DESC model_pricing' 2>&1 | head -20")

run("跑 v2 迁移 SQL",
    f"MYSQL_PWD=cahttejiaapi mysql -uchat chat < {REMOTE_BASE}/_migration_v2_per_model_text_limit.sql 2>&1 | tail -40")

run("迁移后 platforms 列",
    "MYSQL_PWD=cahttejiaapi mysql -uchat chat -e 'DESC platforms' 2>&1 | head -20")

run("迁移后 model_pricing 列",
    "MYSQL_PWD=cahttejiaapi mysql -uchat chat -e 'DESC model_pricing' 2>&1 | head -20")

run("text 模型当前 limit",
    "MYSQL_PWD=cahttejiaapi mysql -uchat chat -e \""
    "SELECT model_code, platform_code, type, daily_text_limit, enabled "
    "FROM model_pricing WHERE type='text' ORDER BY platform_code, model_code\" 2>&1")

# --------------------------------------------------------------
# 3. VPS build gateway:p9
# --------------------------------------------------------------
run("docker build gateway:p9",
    f"cd {REMOTE_BASE} && docker build -t gateway:p9 . 2>&1 | tail -8",
    timeout=600)

run("验证 p9 镜像",
    "docker images gateway:p9 --format '{{.ID}} {{.Size}} {{.CreatedSince}}'")

# --------------------------------------------------------------
# 4. 切 gateway 到 p9
# --------------------------------------------------------------
run("docker rm + run gateway:p9",
    "docker rm -f aizh-gateway 2>/dev/null; "
    "docker run -d --name aizh-gateway --restart unless-stopped "
    "--network aizhenghe-net -p 127.0.0.1:9000:9000 "
    "--env-file /opt/ai-platform/aizhenghe/.env.gateway "
    "--add-host=host.docker.internal:host-gateway "
    "gateway:p9 2>&1 | tail -3")

print("[*] 等 6s gateway 起来...", flush=True)
time.sleep(6)

# --------------------------------------------------------------
# 5. 验证
# --------------------------------------------------------------
run("5.1 gateway 状态",
    "docker ps --filter name=aizh-gateway --format '{{.Image}} {{.Status}}'")

run("5.2 gateway 启动日志 (lifespan/scheduler)",
    "docker logs aizh-gateway --tail 20 2>&1")

run("5.3 /health",
    "curl -s -o /dev/null -w 'http_code=%{http_code}\\n' http://127.0.0.1:9000/health")

run("5.4 /v1/models (应 14, 跟以前一样)",
    "curl -s http://127.0.0.1:9000/v1/models "
    "-H 'Authorization: Bearer oA78FKM-GviDeRnOoauaShRZNWnNkljpRUYK8KskPYA' "
    "-H 'X-OpenWebUI-User-Id: deploy_test' "
    "| python3 -c 'import sys,json; d=json.load(sys.stdin); "
    "print(\"模型数:\", len(d[\"data\"])); "
    "print(\"前 3:\", [m[\"id\"] for m in d[\"data\"][:3]])'")

run("5.5 /admin/platforms (新端点)",
    "curl -s http://127.0.0.1:9000/admin/platforms "
    "-H 'Authorization: Bearer AxdgdxoF6bnnC_bv9dozmKf3bhCSgoMtvJiZtC5ZcQI' "
    "| python3 -m json.tool 2>&1 | head -40")

run("5.6 /admin/models (新端点)",
    "curl -s http://127.0.0.1:9000/admin/models "
    "-H 'Authorization: Bearer AxdgdxoF6bnnC_bv9dozmKf3bhCSgoMtvJiZtC5ZcQI' "
    "| python3 -c 'import sys,json; d=json.load(sys.stdin); "
    "print(\"模型数:\", len(d[\"models\"])); "
    "print(\"text 模型 + limit:\", "
    "[(m[\"model_code\"], m[\"daily_text_limit\"]) for m in d[\"models\"] if m[\"type\"]==\"text\"][:5])'")

run("5.7 /me 输出 (用 deploy_test user)",
    "curl -s http://127.0.0.1:9000/me "
    "-H 'Authorization: Bearer oA78FKM-GviDeRnOoauaShRZNWnNkljpRUYK8KskPYA' "
    "-H 'X-OpenWebUI-User-Id: deploy_test' "
    "| python3 -c 'import sys,json; d=json.load(sys.stdin); "
    "p = d[\"platforms\"][0] if d[\"platforms\"] else {}; "
    "print(\"platform:\", p.get(\"platform\")); "
    "print(\"limits:\", p.get(\"limits\")); "
    "print(\"models 数:\", len(p.get(\"models\", []))); "
    "print(\"sample text model:\", next((m for m in p.get(\"models\", []) if m[\"type\"]==\"text\"), None))'")

print("\n" + "=" * 60, flush=True)
print("[+] 部署完成. 检查清单:", flush=True)
print("  1. 浏览器开 https://admin.tejiaapi.com → 套餐管理", flush=True)
print("     - 应该看到平台分组卡片 (Grok 等)", flush=True)
print("     - 卡片头显示月租/日费/图片/视频限额, 模型表显示文本日限额", flush=True)
print("     - 编辑/删除/+加模型/同步上游 按钮都可用", flush=True)
print("  2. 点 '同步上游模型' → 应 upsert 上游 newapi 全模型", flush=True)
print("  3. 浏览器开 https://chat.tejiaapi.com/my → 平台卡片下半应有'文本模型每日额度'徽章列表", flush=True)
print("  4. 老用户聊天功能应正常 (退一下 / 进 grok 模型试一发)", flush=True)
ssh.close()
