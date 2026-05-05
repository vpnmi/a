"""Update openai display_name — 一行一条 UPDATE 避开 CASE WHEN 命令行转义."""
import paramiko
ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect("130.94.30.195", username="root", password="Vpn@070809", timeout=30)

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

# 把多条 UPDATE 写到 sql 文件再 < 进 mysql, 避开 -e 命令行转义
sql_lines = [
    f"UPDATE model_pricing SET display_name='{name}' WHERE platform_code='openai' AND model_code='{code}';"
    for code, name in mapping.items()
]
sql_lines.append("SELECT model_code, display_name FROM model_pricing WHERE platform_code='openai' ORDER BY model_code;")
sql_text = "\n".join(sql_lines)

# upload via sftp + run via mysql < file
sftp = ssh.open_sftp()
with sftp.open("/tmp/rename_openai.sql", "w") as f:
    f.write(sql_text)
sftp.close()

_, stdout, stderr = ssh.exec_command(
    "mysql -uchat -pcahttejiaapi chat < /tmp/rename_openai.sql && rm -f /tmp/rename_openai.sql",
    timeout=30
)
print(stdout.read().decode(errors='ignore'))
err = stderr.read().decode(errors='ignore').strip()
if err and "Warning" not in err:
    print("STDERR:", err)
ssh.close()
