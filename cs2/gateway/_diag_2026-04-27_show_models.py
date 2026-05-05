"""列出 gateway 当前管理的所有模型 (model_pricing 表) 给用户看清."""
import io, sys, paramiko
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect("130.94.30.195", username="root", password="Vpn@070809", timeout=30)


def run(label, cmd):
    print(f"\n==== {label} ====", flush=True)
    _, out, err = ssh.exec_command(cmd, get_pty=True, timeout=30)
    print(out.read().decode(errors="replace").rstrip())


run("gateway 管理的全部模型 (按平台分组)",
    "MYSQL_PWD=cahttejiaapi mysql -uchat chat -e "
    "\"SELECT platform_code AS '平台', COUNT(*) AS '总数', SUM(enabled) AS '启用' "
    " FROM model_pricing GROUP BY platform_code ORDER BY platform_code\" 2>&1")

run("启用模型完整列表 (= 用户激活该平台后能看到的)",
    "MYSQL_PWD=cahttejiaapi mysql -uchat chat -e "
    "\"SELECT platform_code AS '平台', model_code AS '模型ID', display_name AS '显示名', type AS '类型' "
    " FROM model_pricing WHERE enabled=1 ORDER BY platform_code, sort_order, model_code\" 2>&1")

run("平台 → upstream 配置 (gemini 已配直连)",
    "MYSQL_PWD=cahttejiaapi mysql -uchat chat -e "
    "\"SELECT code AS '平台', display_name AS '名', upstream_url AS '直连URL (空=走newapi)', "
    " (upstream_key IS NOT NULL) AS '配了Key' FROM platforms ORDER BY sort_order\" 2>&1")

ssh.close()
