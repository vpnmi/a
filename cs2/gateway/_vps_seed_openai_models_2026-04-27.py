"""Seed openai models into model_pricing + show user list to decide who gets balance."""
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

# Seed 8 个最常用 openai 模型 (用户可以在 admin "模型管理" tab 后续调启用 / 加更多)
seed_sql = """
INSERT INTO model_pricing (model_code, platform_code, type, display_name, enabled) VALUES
  ('gpt-4o',                'openai', 'text',  'GPT-4o',                  1),
  ('gpt-4o-mini',           'openai', 'text',  'GPT-4o mini',             1),
  ('gpt-4',                 'openai', 'text',  'GPT-4',                   1),
  ('gpt-4-turbo',           'openai', 'text',  'GPT-4 Turbo',             1),
  ('gpt-3.5-turbo',         'openai', 'text',  'GPT-3.5 Turbo',           1),
  ('o1-mini',               'openai', 'text',  'o1 mini (推理)',           1),
  ('o1-preview',            'openai', 'text',  'o1 preview (推理)',        1),
  ('dall-e-3',              'openai', 'image', 'DALL-E 3',                1)
ON DUPLICATE KEY UPDATE enabled=VALUES(enabled), display_name=VALUES(display_name);
"""
run(f"mysql -uchat -pcahttejiaapi chat -e \"{seed_sql.strip()}\"", "seed 8 openai models")

run("mysql -uchat -pcahttejiaapi chat -e \"SELECT model_code, type, display_name, enabled FROM model_pricing WHERE platform_code='openai' ORDER BY enabled DESC, model_code\"",
    "确认插入: openai 现在的模型清单")

# 用户余额查询要单独授权, 这里跳过

ssh.close()
