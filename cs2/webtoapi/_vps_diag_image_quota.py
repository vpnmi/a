"""定位: 画图额度不足时 chat2api 给 OpenWebUI 的 content 是什么."""
import paramiko, base64
ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect("130.94.30.195", username="root", password="Vpn@070809", timeout=30)

# 1. 看 chat2api 最近 5 分钟里"画小猫"相关日志
print("=== chat2api 最近 10 分钟 painting 相关日志 ===")
_, stdout, _ = ssh.exec_command(
    "docker logs --since 10m aizh-chat2api 2>&1 | grep -E '画|browser-replay|image task|empty|len=|humanize|free plan|limit|返图|_resolve|payloads' | tail -40",
    timeout=30
)
print(stdout.read().decode(errors='ignore').rstrip())

# 2. 自己复现一次 "画一只小猫" 看实际 content
script = r"""
import requests, json
sk = requests.get('http://aizh-token-manager:5010/api/keys', timeout=5).json()['keys'][0]['key']
print('\n=== 复现: 画一只小猫 ===')
r = requests.post('http://aizh-token-manager:5010/v1/chat/completions',
    headers={'Authorization': f'Bearer {sk}', 'Content-Type': 'application/json'},
    json={'model': 'gpt-5-3', 'messages': [{'role':'user','content':'画一只小猫'}], 'stream': False},
    timeout=180)
print(f'HTTP {r.status_code}')
try:
    d = r.json()
    content = d.get('choices',[{}])[0].get('message',{}).get('content','')
    print(f'content (len={len(content)}): {content!r}')
    print()
    print(f'完整 response (前 800 字):')
    print(json.dumps(d, ensure_ascii=False, indent=2)[:800])
except Exception as e:
    print(f'parse err: {e}')
    print(r.text[:500])
"""
b64 = base64.b64encode(script.encode()).decode()
_, stdout, _ = ssh.exec_command(
    f"docker exec aizh-chat2api sh -c \"echo {b64} | base64 -d > /tmp/diag.py && python /tmp/diag.py 2>&1\"",
    timeout=300
)
print(stdout.read().decode(errors='ignore'))

# 3. 立即看 chat2api 这次画图日志
print("\n=== 这次复现请求的 chat2api 日志 ===")
_, stdout, _ = ssh.exec_command(
    "docker logs --since 1m aizh-chat2api 2>&1 | grep -E '小猫|browser-replay|image task|empty|len=|humanize|free plan|limit|payloads|polling' | tail -30",
    timeout=10
)
print(stdout.read().decode(errors='ignore').rstrip())

ssh.close()
