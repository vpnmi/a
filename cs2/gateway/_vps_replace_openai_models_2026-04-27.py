"""Replace fake openai models with 15 real ChatGPT model IDs.

DELETE 之前 INSERT 的 8 个过时 id (gpt-4o, gpt-4, gpt-3.5-turbo, o1-mini, o1-preview, etc)
INSERT 真测过的 15 个 ChatGPT 真 model id (gpt-5 系列 / o3 / research / agent-mode)
"""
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

# 0. 看现有字段 (确认 INSERT 字段够不够)
run("mysql -uchat -pcahttejiaapi chat -e 'DESCRIBE model_pricing'", "model_pricing schema")

# 1. 先看现有 openai 模型
run("mysql -uchat -pcahttejiaapi chat -e \"SELECT model_code, type, display_name, enabled FROM model_pricing WHERE platform_code='openai' ORDER BY model_code\"",
    "BEFORE: 现有 openai 模型")

# 2. DELETE 全部现有 openai 模型 (含我之前 INSERT 的 8 个过时 id)
run("mysql -uchat -pcahttejiaapi chat -e \"DELETE FROM model_pricing WHERE platform_code='openai'\"",
    "DELETE 现有 openai 模型 (清空)")

# 3. INSERT 15 个真测过的 ChatGPT model id
sql = """
INSERT INTO model_pricing (model_code, platform_code, type, display_name, enabled) VALUES
  ('gpt-5',              'openai', 'text', 'GPT-5',                  1),
  ('gpt-5-1',            'openai', 'text', 'GPT-5 (v1)',             1),
  ('gpt-5-2',            'openai', 'text', 'GPT-5 (v2 稳定)',         1),
  ('gpt-5-3',            'openai', 'text', 'GPT-5 (智能路由)',         1),
  ('gpt-5-mini',         'openai', 'text', 'GPT-5 mini',             1),
  ('gpt-5-3-mini',       'openai', 'text', 'GPT-5 mini (v3)',        1),
  ('gpt-5-2-instant',    'openai', 'text', 'GPT-5 v2 极速',           1),
  ('gpt-5-3-instant',    'openai', 'text', 'GPT-5 v3 极速',           1),
  ('gpt-5-2-thinking',   'openai', 'text', 'GPT-5 v2 推理',           1),
  ('gpt-5-4-thinking',   'openai', 'text', 'GPT-5 v4 推理 (高)',       1),
  ('gpt-5-5-thinking',   'openai', 'text', 'GPT-5 v5 推理 (顶)',       1),
  ('gpt-5-4-t-mini',     'openai', 'text', 'GPT-5 mini 推理',         1),
  ('o3',                 'openai', 'text', 'o3 推理',                 1),
  ('research',           'openai', 'text', 'Deep Research 深度研究',   1),
  ('agent-mode',         'openai', 'text', 'Agent 模式',              1)
"""
run(f"mysql -uchat -pcahttejiaapi chat -e \"{sql.strip()}\"", "INSERT 15 个真 model")

# 4. 验证
run("mysql -uchat -pcahttejiaapi chat -e \"SELECT model_code, display_name, enabled FROM model_pricing WHERE platform_code='openai' ORDER BY model_code\"",
    "AFTER: 现在的 openai 模型 (应该是 15 个真 id)")

ssh.close()
