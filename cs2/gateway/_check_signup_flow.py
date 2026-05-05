"""排查刚才 onboarding signup 失败原因, 看 Apache + gateway + openwebui 三处日志."""
import io, sys, paramiko
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect("130.94.30.195", username="root", password="Vpn@070809", timeout=30)


def run(label, cmd, timeout=30):
    print(f"\n==== {label} ====", flush=True)
    _, out, err = ssh.exec_command(cmd, get_pty=True, timeout=timeout)
    print(out.read().decode(errors="replace").rstrip())
    e = err.read().decode(errors="replace")
    if e.strip(): print(f"[err] {e.rstrip()}")


# 1. Apache vhost 当前 signup 屏蔽规则
run("Apache vhost: chat.tejiaapi.com.conf 里 signup 相关",
    "grep -n -i -B2 -A4 'signup\\|auths\\|tejiaapi.com/signup' /www/server/panel/vhost/apache/chat.tejiaapi.com.conf 2>&1 | head -60")

# 2. gateway 最近几条日志, 看有没有 /user/signup
run("gateway 日志最后 30 行 (找 signup/redeem)",
    "docker logs aizh-gateway --tail 30 2>&1 | grep -iE 'signup|redeem|debug|error' | tail -15")

# 3. openwebui 最近的 POST /api/v1/auths/signup 请求
run("openwebui 日志最后 30 行 (找 signup)",
    "docker logs aizh-openwebui --tail 50 2>&1 | grep -E 'signup|signin' | tail -15")

# 4. PG user 表 (是不是其实创建了)
run("PG user 表",
    "docker exec aizh-postgres psql -U openwebui -d openwebui -c "
    "'SELECT id, email, name, role FROM \"user\" ORDER BY created_at DESC LIMIT 5' 2>&1")

# 5. activation_codes 表里那个 GROK-XRP2-NKH6 状态
run("MySQL chat 库 activation_codes (找 GROK-XRP2)",
    "MYSQL_PWD=cahttejiaapi mysql -uchat chat -e "
    "'SELECT code, status, used_by_user_id, used_at FROM activation_codes WHERE code LIKE \"GROK-XRP2%\"' 2>&1")

ssh.close()
