"""部署画图意图 fallback + 验证."""
import paramiko, time, base64
ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect("130.94.30.195", username="root", password="Vpn@070809", timeout=30)
sftp = ssh.open_sftp()
sftp.put(r"c:\Users\li\Desktop\curosr\cs2\webtoapi\api\chat2api.py", "/opt/webtoapi/api/chat2api.py")
sftp.close()
print("[OK] uploaded")

def run(cmd, label=None, timeout=600):
    print(f"\n>>> {label or cmd[:80]}")
    _, stdout, _ = ssh.exec_command(cmd, timeout=timeout)
    print(stdout.read().decode(errors='ignore').rstrip())

run("cd /opt/webtoapi && docker build -t aizh-chat2api:local . 2>&1 | tail -3", "rebuild")
run("docker stop aizh-chat2api; docker rm aizh-chat2api 2>&1 || true", "stop+rm")
run(
    "docker run -d --name aizh-chat2api --network aizhenghe-net "
    "-v /opt/webtoapi/.env:/app/.env:ro -v /opt/webtoapi/data:/app/data "
    "--restart unless-stopped aizh-chat2api:local",
    "run new"
)
time.sleep(6)

# 测 1: 画图请求 (走旧 path, 应该返图)
script_img = r"""
import requests, json, time
sk = requests.get('http://aizh-token-manager:5010/api/keys', timeout=5).json()['keys'][0]['key']
print('=== 测试 1: 画图请求 (期望: 有图片 markdown) ===')
t0 = time.time()
r = requests.post('http://aizh-token-manager:5010/v1/chat/completions',
    headers={'Authorization': f'Bearer {sk}', 'Content-Type': 'application/json'},
    json={'model': 'gpt-5-3', 'messages': [{'role':'user','content':'画一只可爱的小猫'}], 'stream': False},
    timeout=180)
elapsed = time.time() - t0
content = r.json()['choices'][0]['message']['content']
has_img = '![image]' in content or 'webapi.tejiaapi.com/v1/files/cache' in content
print(f'status={r.status_code} elapsed={elapsed:.1f}s len={len(content)} has_image={has_img}')
print(f'前 200 字: {content[:200]}')
print(f'后 200 字: ...{content[-200:]}')
print()
print('=== 测试 2: 文字请求 (走真流式, 应该 first_byte<100ms) ===')
t0 = time.time()
first_byte = None
chunks = 0
with requests.post('http://aizh-token-manager:5010/v1/chat/completions',
    headers={'Authorization': f'Bearer {sk}', 'Content-Type': 'application/json'},
    json={'model': 'gpt-5-3', 'messages': [{'role':'user','content':'你好,简单介绍下自己30个字'}], 'stream': True},
    stream=True, timeout=60) as r:
    for line in r.iter_lines(decode_unicode=True):
        if line and line.startswith('data:') and line[5:].strip() not in ('','[DONE]'):
            if first_byte is None: first_byte = time.time() - t0
            chunks += 1
total = time.time() - t0
print(f'first_byte={int(first_byte*1000) if first_byte else "NULL"}ms total={total:.1f}s chunks={chunks}')
"""
b64 = base64.b64encode(script_img.encode()).decode()
_, stdout, _ = ssh.exec_command(
    f"docker exec aizh-chat2api sh -c \"echo {b64} | base64 -d > /tmp/t.py && python /tmp/t.py 2>&1\"",
    timeout=300
)
print(stdout.read().decode(errors='ignore'))
ssh.close()
