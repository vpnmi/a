"""定位: GPT 回答截断 — 先看 chat2api 最近 5 分钟的请求日志, 找'上海'相关.
然后用 sk-webapi-xxx 直接复现一次, 抓完整 raw 输出对比.
"""
import paramiko, time
ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect("130.94.30.195", username="root", password="Vpn@070809", timeout=30)

def run(cmd, label=None):
    print(f"\n>>> {label or cmd[:80]}")
    _, stdout, _ = ssh.exec_command(cmd, timeout=60)
    print(stdout.read().decode(errors='ignore').rstrip())

# 1. chat2api 最近 5 分钟日志, 找 model + 时长 + 错误
run("docker logs --since 8m aizh-chat2api 2>&1 | grep -E '上海|Request token|Request proxy|model|HTTP|SSE|complete|error|[0-9]+ms' | tail -60",
    "chat2api 最近 8 分钟日志 (找上海相关请求)")

# 2. token-manager 看转发记录
run("docker logs --since 8m aizh-token-manager 2>&1 | grep -E 'completions|key|test|gpt-5' | tail -30",
    "token-manager 最近 8 分钟")

# 3. 直接复现: 用一个 sk-webapi-xxx 调 chat2api 拿 raw 完整输出
import base64
script = r"""
import requests, time
# 拿一个现成 key
r = requests.get('http://aizh-token-manager:5010/api/keys', timeout=5)
keys = r.json()['keys']
sk = keys[0]['key'] if keys else None
if not sk:
    print('!! no key, creating')
    r = requests.post('http://aizh-token-manager:5010/api/keys', json={'name':'truncate-test'}, timeout=5)
    sk = r.json()['key']
print(f'using key: {sk[:24]}...')

# 复现用户请求, 拿完整 non-stream 响应
print('\n=== 复现 "用 500 字介绍一下上海" — non-stream ===')
t0 = time.time()
r = requests.post(
    'http://aizh-token-manager:5010/v1/chat/completions',
    headers={'Authorization': f'Bearer {sk}', 'Content-Type': 'application/json'},
    json={
        'model': 'gpt-5-3',
        'messages': [{'role':'user','content':'用500个字介绍一下上海'}],
        'stream': False,
        'max_tokens': 2000,
    },
    timeout=120,
)
print(f'status={r.status_code}  elapsed={time.time()-t0:.1f}s')
import json as J
try:
    d = r.json()
    content = d.get('choices',[{}])[0].get('message',{}).get('content','')
    print(f'content 长度: {len(content)} 字符')
    print(f'前 100: {content[:100]!r}')
    print(f'后 200: {content[-200:]!r}')
    print('\n=== 完整 content ===')
    print(content)
except Exception as e:
    print(f'parse err: {e}')
    print(r.text[:1000])
"""
b64 = base64.b64encode(script.encode()).decode()
_, stdout, _ = ssh.exec_command(
    f"docker exec aizh-chat2api sh -c \"echo {b64} | base64 -d > /tmp/repro.py && python /tmp/repro.py 2>&1\"",
    timeout=180
)
print("\n>>> 复现请求完整输出")
print(stdout.read().decode(errors='ignore'))

ssh.close()
