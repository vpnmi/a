"""部署真流式 + 测时间分布 (first_byte / chunks 间隔)."""
import paramiko, time, base64
ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect("130.94.30.195", username="root", password="Vpn@070809", timeout=30)

sftp = ssh.open_sftp()
sftp.put(r"c:\Users\li\Desktop\curosr\cs2\webtoapi\api\chat2api.py",
         "/opt/webtoapi/api/chat2api.py")
sftp.close()
print("[OK] uploaded chat2api.py")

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

# 测真流式: 用 stream=True, 记录每个 chunk 时间
script = r"""
import requests, time, json
r = requests.get('http://aizh-token-manager:5010/api/keys', timeout=5)
sk = r.json()['keys'][0]['key']
print(f'using key {sk[:24]}...\n')

t0 = time.time()
first_byte = None
chunks = []
content = []
with requests.post(
    'http://aizh-token-manager:5010/v1/chat/completions',
    headers={'Authorization': f'Bearer {sk}', 'Content-Type': 'application/json'},
    json={'model': 'gpt-5-3', 'messages': [{'role':'user','content':'用500个字介绍一下上海'}], 'stream': True},
    stream=True,
    timeout=120,
) as r:
    for line in r.iter_lines(decode_unicode=True):
        if not line: continue
        if not line.startswith('data:'): continue
        body = line[5:].strip()
        if body == '[DONE]':
            break
        if first_byte is None:
            first_byte = time.time() - t0
        try:
            evt = json.loads(body)
            delta = evt['choices'][0]['delta']
            piece = delta.get('content', '')
            if piece:
                chunks.append((time.time() - t0, len(piece)))
                content.append(piece)
        except Exception as e:
            pass

total = time.time() - t0
full = ''.join(content)
print(f'==== 真流式时间分布 ====')
print(f'first_byte:  {first_byte*1000:.0f}ms')
print(f'total:       {total:.1f}s')
print(f'chunks:      {len(chunks)} 个')
if len(chunks) >= 5:
    intervals = [chunks[i][0]-chunks[i-1][0] for i in range(1, min(15, len(chunks)))]
    print(f'前 15 chunks 间隔(ms): {[int(x*1000) for x in intervals]}')
print(f'content 长度: {len(full)} 字符')
print(f'\n首 100: {full[:100]}')
print(f'末 100: {full[-100:]}')
"""
b64 = base64.b64encode(script.encode()).decode()
_, stdout, _ = ssh.exec_command(
    f"docker exec aizh-chat2api sh -c \"echo {b64} | base64 -d > /tmp/t.py && python /tmp/t.py 2>&1\"",
    timeout=180
)
print("\n>>> 测试结果")
print(stdout.read().decode(errors='ignore'))

ssh.close()
