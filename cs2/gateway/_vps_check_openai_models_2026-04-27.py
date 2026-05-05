"""Check what's actually in model_pricing for openai."""
import paramiko
ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect("130.94.30.195", username="root", password="Vpn@070809", timeout=30)
_, stdout, _ = ssh.exec_command(
    "mysql -uchat -pcahttejiaapi chat -e \"SELECT model_code, type, display_name, enabled FROM model_pricing WHERE platform_code='openai' ORDER BY type, model_code\"",
    timeout=20)
print(stdout.read().decode(errors='ignore'))
ssh.close()
