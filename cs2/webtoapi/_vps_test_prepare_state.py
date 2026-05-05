"""部署 + 测试 client_prepare_state=success 是否解决短答案问题."""
import paramiko, time, base64
ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect("130.94.30.195", username="root", password="Vpn@070809", timeout=30)

# upload
sftp = ssh.open_sftp()
sftp.put(r"c:\Users\li\Desktop\curosr\cs2\webtoapi\api\native_image.py",
         "/opt/webtoapi/api/native_image.py")
sftp.close()
print("[OK] uploaded native_image.py")

def run(cmd, label=None, timeout=600):
    print(f"\n>>> {label or cmd[:80]}")
    _, stdout, _ = ssh.exec_command(cmd, timeout=timeout)
    print(stdout.read().decode(errors='ignore').rstrip())

run("cd /opt/webtoapi && docker build -t aizh-chat2api:local . 2>&1 | tail -4", "rebuild")
run("docker stop aizh-chat2api && docker rm aizh-chat2api 2>&1 || true", "stop+rm")
run(
    "docker run -d --name aizh-chat2api --network aizhenghe-net "
    "-v /opt/webtoapi/.env:/app/.env:ro -v /opt/webtoapi/data:/app/data "
    "--restart unless-stopped aizh-chat2api:local",
    "run new"
)
time.sleep(6)

# 复现测试
script = r"""
import requests, time
r = requests.get('http://aizh-token-manager:5010/api/keys', timeout=5)
sk = r.json()['keys'][0]['key']
print(f'using key {sk[:24]}...\n')

t0 = time.time()
r = requests.post(
    'http://aizh-token-manager:5010/v1/chat/completions',
    headers={'Authorization': f'Bearer {sk}', 'Content-Type': 'application/json'},
    json={
        'model': 'gpt-5-3',
        'messages': [{'role':'user','content':'用500个字介绍一下上海'}],
        'stream': False,
    },
    timeout=120,
)
elapsed = time.time() - t0
d = r.json()
content = d.get('choices',[{}])[0].get('message',{}).get('content','')
print(f'==== HTTP {r.status_code}  elapsed {elapsed:.1f}s ====')
print(f'content 长度: {len(content)} 字符  (期望 >300 表示修好)')
print(f'\n首 200 字: {content[:200]}\n...\n末 200 字: {content[-200:]}\n')
print(f'\nFULL:\n{content}')
"""
b64 = base64.b64encode(script.encode()).decode()
_, stdout, _ = ssh.exec_command(
    f"docker exec aizh-chat2api sh -c \"echo {b64} | base64 -d > /tmp/t.py && python /tmp/t.py 2>&1\"",
    timeout=180
)
print("\n>>> 测试结果")
print(stdout.read().decode(errors='ignore'))
ssh.close()
