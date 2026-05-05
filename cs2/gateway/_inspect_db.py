"""查 OpenWebUI / newapi / gateway 各自数据库的实际配置."""
import io, sys, paramiko
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect("130.94.30.195", username="root", password="Vpn@070809", timeout=30)

cmds = [
    ("OpenWebUI 容器 DB env", "docker exec aizh-openwebui env 2>/dev/null | grep -iE 'database|db_|sql|postgres|sqlite|mysql' || echo '<no db env, 默认 SQLite>'"),
    ("OpenWebUI 容器内 SQLite 文件", "docker exec aizh-openwebui ls -lh /app/backend/data/webui.db 2>&1"),
    ("OpenWebUI bind-mount data 目录大小", "du -sh /opt/ai-platform/aizhenghe/data/openwebui 2>&1"),
    ("OpenWebUI SQLite 表数量", "docker exec aizh-openwebui python3 -c 'import sqlite3;c=sqlite3.connect(\"/app/backend/data/webui.db\");r=c.execute(\"SELECT count(*) FROM sqlite_master WHERE type=\\\"table\\\"\").fetchone();print(\"tables:\",r[0])'"),
    ("OpenWebUI 用户表行数", "docker exec aizh-openwebui python3 -c 'import sqlite3;c=sqlite3.connect(\"/app/backend/data/webui.db\");print(\"users:\",c.execute(\"SELECT count(*) FROM user\").fetchone()[0])'"),
    ("MySQL 服务器在哪", "docker ps --filter name=mysql --format '{{.Names}} {{.Image}} {{.Status}}' 2>&1; ss -lntp | grep :3306 2>&1 | head -5"),
    ("MySQL 所有数据库", "MYSQL_PWD=cahttejiaapi mysql -uchat -e 'SHOW DATABASES' 2>&1 || MYSQL_PWD=2eaff668ccc5c05e mysql -uroot -e 'SHOW DATABASES' 2>&1"),
    ("chat 库的表 (gateway)", "MYSQL_PWD=cahttejiaapi mysql -uchat chat -e 'SHOW TABLES' 2>&1"),
    ("aiapi 库的表 (newapi)", "MYSQL_PWD=2eaff668ccc5c05e mysql -uroot aiapi -e 'SHOW TABLES' 2>&1 | head -20"),
    ("Redis", "docker ps --filter name=redis --format '{{.Names}} {{.Image}}' 2>&1"),
    # —— 排查 'No available accounts in Gemini group gemini-pro' ——
    ("newapi channels 全部 (id/name/group/status/models)",
     "MYSQL_PWD=2eaff668ccc5c05e mysql -uroot aiapi -e \"SELECT id,name,\\`group\\`,status,priority,SUBSTRING(models,1,80) AS models_head FROM channels ORDER BY \\`group\\`,id\" 2>&1"),
    ("newapi 含 'gemini' 的 channel 详情 + status 含义",
     "MYSQL_PWD=2eaff668ccc5c05e mysql -uroot aiapi -e \"SELECT id,name,\\`group\\`,status,response_time,test_time,FROM_UNIXTIME(disabled_time) AS disabled_at,used_quota FROM channels WHERE \\`group\\` LIKE '%gemini%' OR name LIKE '%gemini%' OR models LIKE '%gemini%'\" 2>&1"),
    ("newapi abilities 表 — model→group 映射 (含 gemini)",
     "MYSQL_PWD=2eaff668ccc5c05e mysql -uroot aiapi -e \"SELECT \\`group\\`,model,channel_id,enabled,priority FROM abilities WHERE model LIKE '%gemini%' ORDER BY model,\\`group\\`\" 2>&1"),
    ("newapi 最近 30 条日志 (找 'gemini-pro' 失败)",
     "MYSQL_PWD=2eaff668ccc5c05e mysql -uroot aiapi -e \"SELECT id,FROM_UNIXTIME(created_at) AS t,type,model_name,channel_id,SUBSTRING(content,1,160) AS msg FROM logs WHERE model_name LIKE '%gemini%' OR content LIKE '%gemini-pro%' ORDER BY id DESC LIMIT 30\" 2>&1"),
    ("status 字段含义参考",
     "echo 'newapi status: 1=enabled, 2=manually disabled, 3=auto disabled (上游连续失败被自动禁)'"),
]
for label, cmd in cmds:
    print(f"\n==== {label} ====")
    _, out, err = ssh.exec_command(cmd, timeout=20)
    o, e = out.read().decode(errors="replace"), err.read().decode(errors="replace")
    if o.strip(): print(o.rstrip())
    if e.strip(): print(f"[err] {e.rstrip()}")
ssh.close()
