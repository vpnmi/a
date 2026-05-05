"""Update openai display_name to match chatgpt.com official titles."""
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

# 跟 chatgpt.com 的 model.title 字段一对一对齐
mapping = {
    'gpt-5':              'GPT-5',
    'gpt-5-1':            'GPT-5.1',
    'gpt-5-2':            'GPT-5.2',
    'gpt-5-3':            'GPT-5.3',
    'gpt-5-mini':         'GPT-5-mini',
    'gpt-5-3-mini':       'GPT-5.3 Mini',
    'gpt-5-2-instant':    'GPT-5.2 Instant',
    'gpt-5-3-instant':    'GPT-5.3 Instant',
    'gpt-5-2-thinking':   'GPT-5.2 Thinking',
    'gpt-5-4-thinking':   'GPT-5.4 Thinking',
    'gpt-5-5-thinking':   'GPT-5.5 Thinking',
    'gpt-5-4-t-mini':     'GPT-5.4 Thinking Mini',
    'o3':                 'o3',
    'research':           'Deep Research',
    'agent-mode':         'Agent',
}
sql_parts = ", ".join([
    f"WHEN '{k}' THEN '{v}'" for k, v in mapping.items()
])
sql = (
    f"UPDATE model_pricing SET display_name = CASE model_code {sql_parts} ELSE display_name END "
    f"WHERE platform_code='openai'"
)
run(f'mysql -uchat -pcahttejiaapi chat -e "{sql}"', "UPDATE display_name 跟 chatgpt.com title 对齐")
run("mysql -uchat -pcahttejiaapi chat -e \"SELECT model_code, display_name, enabled FROM model_pricing WHERE platform_code='openai' ORDER BY model_code\"",
    "AFTER 验证")

ssh.close()
