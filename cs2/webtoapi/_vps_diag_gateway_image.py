"""测 gateway 转发画图请求时, content 里有没有 ![image](url) markdown."""
import paramiko, base64
ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect("130.94.30.195", username="root", password="Vpn@070809", timeout=30)

script = r"""
import requests, json, time

# gateway trust_token (admin 后台用) - 用来模拟 OpenWebUI 调 gateway
GW_KEY = 'oA78FKM-GviDeRnOoauaShRZNWnNkljpRUYK8KskPYA'

print('=== 测试: 通过 gateway 画图 (跟 OpenWebUI 同链路) ===')
t0 = time.time()
r = requests.post('http://aizh-gateway:9000/v1/chat/completions',
    headers={
        'Authorization': f'Bearer {GW_KEY}',
        'Content-Type': 'application/json',
        # OpenWebUI 通常会传这俩 header 标识用户
        'X-OpenWebUI-User-Id': 'test-user',
        'X-OpenWebUI-User-Email': 'urielgregorygwel@hotmail.com',
    },
    json={'model': 'gpt-5-3', 'messages': [{'role':'user','content':'画一只熊猫'}], 'stream': False},
    timeout=180)
elapsed = time.time() - t0
print(f'gateway 画图耗时 {elapsed:.1f}s status={r.status_code}')
try:
    d = r.json()
    content = d.get('choices',[{}])[0].get('message',{}).get('content','')
    print(f'Content (len={len(content)}):')
    print(content)
    print()
    has_md = '![image]' in content or 'webapi.tejiaapi.com/v1/files/cache' in content
    print(f'has markdown image: {has_md}')
    print()
    print('=== 完整 response JSON (前 1500 字) ===')
    print(json.dumps(d, ensure_ascii=False, indent=2)[:1500])
except Exception as e:
    print(f'parse err: {e}')
    print(r.text[:1000])
"""
b64 = base64.b64encode(script.encode()).decode()
_, stdout, _ = ssh.exec_command(
    f"docker exec aizh-chat2api sh -c \"echo {b64} | base64 -d > /tmp/diag_gw.py && python /tmp/diag_gw.py 2>&1\"",
    timeout=300
)
print(stdout.read().decode(errors='ignore'))
ssh.close()
