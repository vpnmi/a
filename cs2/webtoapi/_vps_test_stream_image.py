"""测 stream=true 画图: 验证流式分支正确 fallback 到旧 path 返回中文提示."""
import paramiko, base64
ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect("130.94.30.195", username="root", password="Vpn@070809", timeout=30)

script = r"""
import requests, json, time
sk = requests.get('http://aizh-token-manager:5010/api/keys', timeout=5).json()['keys'][0]['key']

print('=== stream=True 画图请求 (跟 OpenWebUI 同链路) ===')
t0 = time.time()
first_byte = None
chunks = 0
content = []
err_dump = []
with requests.post('http://aizh-token-manager:5010/v1/chat/completions',
    headers={'Authorization': f'Bearer {sk}', 'Content-Type': 'application/json'},
    json={'model': 'gpt-5-3', 'messages': [{'role':'user','content':'画一只小猫'}], 'stream': True},
    stream=True, timeout=180) as r:
    print(f'HTTP {r.status_code}  Content-Type: {r.headers.get("content-type")}')
    for line in r.iter_lines(decode_unicode=True):
        if not line: continue
        if not line.startswith('data:'):
            err_dump.append(line)
            continue
        body = line[5:].strip()
        if body == '[DONE]':
            print(f'  [DONE] received')
            break
        if first_byte is None:
            first_byte = time.time() - t0
        chunks += 1
        try:
            evt = json.loads(body)
            piece = evt.get('choices',[{}])[0].get('delta',{}).get('content','')
            if piece: content.append(piece)
        except Exception as e:
            err_dump.append(f'parse fail: {body[:200]}')

total = time.time() - t0
full = ''.join(content)
print(f'first_byte: {int(first_byte*1000) if first_byte else "NULL"}ms')
print(f'total: {total:.1f}s')
print(f'chunks: {chunks}')
print(f'content len: {len(full)}')
print(f'\ncontent (前 300):')
print(full[:300])
if err_dump:
    print(f'\n非 SSE 行 (前 5):')
    for l in err_dump[:5]: print(f'  {l[:200]}')
"""
b64 = base64.b64encode(script.encode()).decode()
_, stdout, _ = ssh.exec_command(
    f"docker exec aizh-chat2api sh -c \"echo {b64} | base64 -d > /tmp/t.py && python /tmp/t.py 2>&1\"",
    timeout=300
)
print(stdout.read().decode(errors='ignore'))
ssh.close()
