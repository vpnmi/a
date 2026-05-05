"""部署逐字 yield + 测."""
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

script = r"""
import requests, time, json
sk = requests.get('http://aizh-token-manager:5010/api/keys', timeout=5).json()['keys'][0]['key']

t0 = time.time()
first_byte = None
chunks = []
content = []
with requests.post(
    'http://aizh-token-manager:5010/v1/chat/completions',
    headers={'Authorization': f'Bearer {sk}', 'Content-Type': 'application/json'},
    json={'model': 'gpt-5-3', 'messages': [{'role':'user','content':'用50个字介绍一下上海'}], 'stream': True},
    stream=True, timeout=180,
) as r:
    for line in r.iter_lines(decode_unicode=True):
        if not line: continue
        if not line.startswith('data:'): continue
        body = line[5:].strip()
        if body == '[DONE]': break
        if first_byte is None: first_byte = time.time() - t0
        try:
            evt = json.loads(body)
            piece = evt['choices'][0]['delta'].get('content', '')
            if piece:
                chunks.append((time.time() - t0, len(piece)))
                content.append(piece)
        except: pass

total = time.time() - t0
full = ''.join(content)
print(f'first_byte:  {int(first_byte*1000)}ms' if first_byte else 'NO first byte')
print(f'total:       {total:.1f}s')
print(f'chunks:      {len(chunks)}')
print(f'content len: {len(full)}')
if chunks:
    sizes = [c[1] for c in chunks]
    print(f'chunks 大小分布: min={min(sizes)} max={max(sizes)} avg={sum(sizes)/len(sizes):.1f}')
if len(chunks) >= 10:
    intervals = [int((chunks[i][0]-chunks[i-1][0])*1000) for i in range(1, 15)]
    print(f'前 15 chunks 间隔(ms): {intervals}')
print(f'\\n首 80: {full[:80]}')
"""
b64 = base64.b64encode(script.encode()).decode()
_, stdout, _ = ssh.exec_command(
    f"docker exec aizh-chat2api sh -c \"echo {b64} | base64 -d > /tmp/t.py && python /tmp/t.py 2>&1\"",
    timeout=180
)
print(stdout.read().decode(errors='ignore'))
ssh.close()
