"""触发新画图 + 立即测 URL + 看 chat2api 缓存."""
import paramiko, base64
ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect("130.94.30.195", username="root", password="Vpn@070809", timeout=30)

script = r"""
import requests, json, re, time
sk = requests.get('http://aizh-token-manager:5010/api/keys', timeout=5).json()['keys'][0]['key']

# 1. 画图
print('=== STEP 1: 触发画图 (画一只熊猫) ===')
t0 = time.time()
r = requests.post('http://aizh-token-manager:5010/v1/chat/completions',
    headers={'Authorization': f'Bearer {sk}', 'Content-Type': 'application/json'},
    json={'model': 'gpt-5-3', 'messages': [{'role':'user','content':'画一只熊猫'}], 'stream': False},
    timeout=180)
print(f'画图耗时 {time.time()-t0:.1f}s status={r.status_code}')
content = r.json()['choices'][0]['message']['content']
print(f'返回 content (len={len(content)}):')
print(content)
print()

# 2. 提取所有图片 URL
urls = re.findall(r'!\[image\]\((https?://[^\)]+)\)', content)
print(f'=== STEP 2: 提取到 {len(urls)} 个图片 URL ===')
for u in urls:
    print(f'  {u}')
print()

# 3. 测试每个 URL 通过 token-manager 公网入口能不能拿到 (模拟浏览器)
# 把 webapi.tejiaapi.com 替换成内网地址 (因为容器内访问公网要走代理)
print('=== STEP 3: 测每个 URL 通过 token-manager 取字节 ===')
for u in urls:
    # 把 https://webapi.tejiaapi.com 换成内网容器调用
    inner_u = u.replace('https://webapi.tejiaapi.com', 'http://aizh-token-manager:5010')
    try:
        r = requests.get(inner_u, timeout=10)
        ct = r.headers.get('content-type', '')
        print(f'  {inner_u}')
        print(f'    HTTP {r.status_code}  Content-Type: {ct}  Bytes: {len(r.content)}')
        if r.status_code != 200:
            print(f'    BODY: {r.text[:300]}')
    except Exception as e:
        print(f'  ERR {e}')
print()

# 4. 测 chat2api 内部直接拿
print('=== STEP 4: chat2api 内部直拿 (绕开 token-manager) ===')
for u in urls:
    inner_u = u.replace('https://webapi.tejiaapi.com', 'http://aizh-chat2api:5005')
    try:
        r = requests.get(inner_u, timeout=10)
        print(f'  {inner_u}  HTTP {r.status_code}  Bytes: {len(r.content)}')
        if r.status_code != 200:
            print(f'    BODY: {r.text[:200]}')
    except Exception as e:
        print(f'  ERR {e}')
"""
b64 = base64.b64encode(script.encode()).decode()
_, stdout, _ = ssh.exec_command(
    f"docker exec aizh-chat2api sh -c \"echo {b64} | base64 -d > /tmp/diag.py && python /tmp/diag.py 2>&1\"",
    timeout=300
)
print(stdout.read().decode(errors='ignore'))

# 顺便看 token-manager 日志看请求落没落到
_, stdout, _ = ssh.exec_command("docker logs --tail 20 aizh-token-manager 2>&1 | grep -E 'files/cache|GET' | tail -10", timeout=10)
print("\n>>> token-manager 最近 GET 日志")
print(stdout.read().decode(errors='ignore'))

ssh.close()
