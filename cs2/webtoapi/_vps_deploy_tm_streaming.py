"""部署 token-manager proxy.py 的真流式转发 + 重测."""
import paramiko, time, base64
ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect("130.94.30.195", username="root", password="Vpn@070809", timeout=30)

sftp = ssh.open_sftp()
sftp.put(r"c:\Users\li\Desktop\curosr\cs2\token_manager\routers\proxy.py",
         "/opt/token-manager/routers/proxy.py")
sftp.close()
print("[OK] uploaded proxy.py")

def run(cmd, label=None, timeout=600):
    print(f"\n>>> {label or cmd[:80]}")
    _, stdout, _ = ssh.exec_command(cmd, timeout=timeout)
    print(stdout.read().decode(errors='ignore').rstrip())

run("cd /opt/token-manager && docker build -t aizh-token-manager:v3 . 2>&1 | tail -3", "rebuild")
run("docker stop aizh-token-manager; docker rm aizh-token-manager 2>&1 || true", "stop+rm")
run(
    "docker run -d --name aizh-token-manager --network aizhenghe-net "
    "-p 127.0.0.1:5010:5010 "
    "-v /opt/token-manager/data:/app/data "
    "-v /opt/webtoapi/.env:/srv/webtoapi.env "
    "-v /opt/webtoapi/data:/srv/chat2api_data "
    "-e CHAT2API_BASE_URL=http://aizh-chat2api:5005 "
    "-e CS2_ADMIN_SECRET=cs2_shared_key_change_me "
    "-e CHAT2API_ENV_PATH=/srv/webtoapi.env "
    "-e CHAT2API_DATA_DIR=/srv/chat2api_data "
    "-e DISABLE_CS2_AUTH=true "
    "-e PUBLIC_NEWAPI_BASE=https://api.tejiaapi.com "
    "-e PUBLIC_WEBAPI_BASE=https://webapi.tejiaapi.com "
    "-e GEMINI_API_URL=http://gemini-api:6100 "
    "--restart unless-stopped aizh-token-manager:v3",
    "run new"
)
time.sleep(6)

# 测真流式 — 端到端 (token-manager + chat2api 都改完)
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
    json={'model': 'gpt-5-3', 'messages': [{'role':'user','content':'用500个字介绍一下上海'}], 'stream': True},
    stream=True, timeout=120,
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
print(f'first_byte:  {first_byte*1000:.0f}ms' if first_byte else 'NO first byte')
print(f'total:       {total:.1f}s')
print(f'chunks:      {len(chunks)} 个')
print(f'content len: {len(full)} 字符')
if len(chunks) >= 5:
    intervals = [int((chunks[i][0]-chunks[i-1][0])*1000) for i in range(1, min(15, len(chunks)))]
    print(f'前 chunks 间隔(ms): {intervals}')
print(f'\\n首 100: {full[:100]}')
"""
b64 = base64.b64encode(script.encode()).decode()
_, stdout, _ = ssh.exec_command(
    f"docker exec aizh-chat2api sh -c \"echo {b64} | base64 -d > /tmp/t.py && python /tmp/t.py 2>&1\"",
    timeout=180
)
print("\n>>> 真流式端到端测试")
print(stdout.read().decode(errors='ignore'))
ssh.close()
