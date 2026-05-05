"""清理 grok 平台误填的 upstream_url='admin' (应为 NULL, 走 newapi)."""
import io, sys, paramiko
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect("130.94.30.195", username="root", password="Vpn@070809", timeout=30)


def run(label, cmd):
    print(f"\n==== {label} ====")
    _, out, _ = ssh.exec_command(cmd, get_pty=True, timeout=30)
    print(out.read().decode(errors="replace").rstrip())


run("清理 grok 误填的 upstream_url 和 upstream_key",
    "MYSQL_PWD=cahttejiaapi mysql -uchat chat -e "
    "\"UPDATE platforms SET upstream_url=NULL, upstream_key=NULL WHERE code='grok'; "
    "SELECT code, upstream_url, (upstream_key IS NOT NULL) AS k FROM platforms\" 2>&1")

# 顺便加一个 URL 格式校验, 防止以后再误填
print("\n[*] 后续修复: admin.py update_platform 加 URL 校验 (后面单独提交)")

ssh.close()
