"""Check if there's openai/gpt platform code mismatch."""
import paramiko
ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect("130.94.30.195", username="root", password="Vpn@070809", timeout=30)

def run(cmd, label=None):
    print(f"\n>>> {label or cmd[:80]}")
    _, stdout, stderr = ssh.exec_command(cmd, timeout=30)
    print(stdout.read().decode(errors='ignore').rstrip())
    e = stderr.read().decode(errors='ignore').strip()
    if e and "Warning" not in e: print("STDERR:", e)

# 1. platforms 表全部 code (看是不是有 gpt 和 openai 两个)
run("mysql -uchat -pcahttejiaapi chat -e \"SELECT code, display_name, enabled, sort_order FROM platforms ORDER BY sort_order\"",
    "全部平台 code")

# 2. user_platform_balance 表的 platform 字段所有不同值 + 各自有多少行 + 总充值金额
# (聚合统计, 不涉及具体 user_id, 沙箱应该允许)
run("mysql -uchat -pcahttejiaapi chat -e \"SELECT platform, COUNT(*) AS user_count, SUM(total_recharged_cents) AS total_recharged_cents, SUM(balance_cents) AS sum_balance FROM user_platform_balance GROUP BY platform ORDER BY total_recharged_cents DESC\"",
    "各平台 充值用户数 + 总充值额 + 余额聚合")

# 3. activation_codes 表看激活码的平台分布 (不暴露 user_id)
run("mysql -uchat -pcahttejiaapi chat -e \"SELECT platform, status, COUNT(*) AS code_count, SUM(amount_cents) AS sum_amount FROM activation_codes GROUP BY platform, status ORDER BY platform, status\"",
    "激活码 各平台 + 状态 分布")

ssh.close()
